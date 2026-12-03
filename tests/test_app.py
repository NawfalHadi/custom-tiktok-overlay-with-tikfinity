import hashlib
import hmac
import json
from pathlib import Path
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import utils.config as config
import utils.db as db_utils
from background.event_dispatcher import handle_tiktok_event_sync
from background.message_process import (
    register_comment_listener,
    unregister_comment_listener,
)
from background.gift_process import (
    detect_gift,
    log_and_calculate_streak,
    process_gift_event,
    reset_streaks,
)
from background.like_process import (
    award_top_likers_rewards,
    get_top_likers,
    reset_daily_likes,
)
from background.point_process import gift_tier, handle_daily_checkin
from controller.alert_controller import calculate_message_cost, deduct_points
from controller.auth_controller import (
    authenticate_user,
    create_pending_registration,
    verify_code_from_tiktok,
)
from datas.init import initialize_database
from listener import (
    TikTokListenerController,
    normalize_comment_event,
    normalize_emote_chat_event,
    normalize_follow_event,
    normalize_gift_event,
    normalize_join_event,
    normalize_like_event,
    normalize_unique_id,
)
from main import create_app
from utils.db import get_leaderboards
from utils.settings import reset_settings, update_settings


class ProjectRefactorTestCase(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmpdir.name) / "test_viewers.db"
        initialize_database(db_path=self.db_path)

        # Point utils.db and utils.config at the isolated test database
        self.db_patcher = patch.object(db_utils, "DB_PATH", self.db_path)
        self.cfg_patcher = patch.object(config, "DB_PATH", self.db_path)
        self.db_patcher.start()
        self.cfg_patcher.start()

        reset_streaks()
        reset_daily_likes()
        reset_settings(persist=False)
        self.app = create_app(init_db=False)
        self.app.config["TESTING"] = True
        self.client = self.app.test_client()

    def tearDown(self):
        self.db_patcher.stop()
        self.cfg_patcher.stop()
        self.tmpdir.cleanup()

    def test_message_cost_and_atomic_deduct(self):
        self.assertEqual(calculate_message_cost("hello world"), 500)
        self.assertEqual(calculate_message_cost(" ".join(["word"] * 11)), 1000)

        with db_utils.db_connection() as conn:
            vid = db_utils.create_viewer(conn, "tester", "")
            db_utils.add_points(conn, vid, 600)

        ok, remaining = deduct_points(vid, 500)
        self.assertTrue(ok)
        self.assertEqual(remaining, 100)

        ok2, remaining2 = deduct_points(vid, 500)
        self.assertFalse(ok2)
        self.assertEqual(remaining2, 100)

    def test_cumulative_daily_streak_and_reset(self):
        # Cumulative throughout the day (does not expire after 5 seconds)
        self.assertEqual(log_and_calculate_streak("alice", 1, 1, day="2026-12-02", target_coins=5), 1)
        self.assertEqual(log_and_calculate_streak("alice", 1, 1, day="2026-12-02", target_coins=5), 2)
        self.assertEqual(log_and_calculate_streak("alice", 3, 1, day="2026-12-02", target_coins=5), 5)
        # Reached 5 -> resets to 0, next gift starts counting from 1 again
        self.assertEqual(log_and_calculate_streak("alice", 1, 1, day="2026-12-02", target_coins=5), 1)
        # New calendar day starts fresh at 0
        self.assertEqual(log_and_calculate_streak("alice", 2, 1, day="2026-12-03", target_coins=5), 2)

    def test_gift_tier_and_first_time_gifter_points(self):
        self.assertEqual(gift_tier(1), ("small gift", 1.0))
        self.assertEqual(gift_tier(10), ("medium gift", 1.15))
        self.assertEqual(gift_tier(25), ("large gift", 1.2))
        self.assertEqual(gift_tier(100), ("special gift", 1.4))

        # First-time gifter should be created and awarded points without race loss
        handle_tiktok_event_sync({
            "event": "gift",
            "data": {
                "uniqueId": "FirstGifter",
                "diamondCount": 10,
                "repeatCount": 1,
                "giftName": "Rosa",
                "profilePictureUrl": "https://example.com/a.png",
            },
        })

        with db_utils.db_connection() as conn:
            detail = db_utils.find_viewer_detail(conn, "firstgifter")
            self.assertIsNotNone(detail)
            # 10 coins * 50 * 1.0 (non-member) * 1.15 (medium) = 575
            self.assertEqual(detail[3], 575)

        boards = get_leaderboards()
        self.assertEqual(boards["all_time"][0]["username"], "FirstGifter")
        self.assertEqual(boards["today"][0]["username"], "FirstGifter")
        self.assertEqual(boards["today"][0]["points"], 575)

    def test_daily_checkin_once_per_day(self):
        with db_utils.db_connection() as conn:
            db_utils.create_viewer(conn, "dailyuser", "")
        self.assertTrue(handle_daily_checkin("dailyuser"))
        self.assertFalse(handle_daily_checkin("dailyuser"))

    def test_auth_registration_and_verification_flow(self):
        code = create_pending_registration("Hero@Example.com", "secret123")
        self.assertEqual(len(code), 6)

        verified = verify_code_from_tiktok("HeroTT", code, profile_url="https://example.com/h.png")
        self.assertTrue(verified)

        # Re-using the same code must fail
        self.assertFalse(verify_code_from_tiktok("HeroTT", code))

        # Viewer must have a tb_stats row and authenticate case-insensitively
        user = authenticate_user("hero@example.com", "secret123")
        self.assertIsNotNone(user)
        self.assertEqual(user["username"], "HeroTT")
        self.assertEqual(user["points"], 0)

        # Wrong password fails
        self.assertIsNone(authenticate_user("hero@example.com", "wrongpass"))

    def test_expired_pending_registration_rejected(self):
        code = create_pending_registration("late@example.com", "secret123")
        with db_utils.db_connection() as conn:
            conn.execute(
                "UPDATE tb_pending_registrations SET expires_at = ? WHERE verify_code = ?",
                (int(time.time()) - 10, code),
            )
        self.assertFalse(verify_code_from_tiktok("LateUser", code))

    def test_admin_routes_require_auth_and_strip_password(self):
        with db_utils.db_connection() as conn:
            vid = db_utils.create_viewer(conn, "secretviewer", "")
            conn.execute(
                "UPDATE tb_viewers SET email = ?, password = ? WHERE id = ?",
                ("secret@example.com", "hashed_pw_value", vid),
            )

        # Unauthenticated requests blocked (and dead internal routes return 404)
        self.assertEqual(self.client.get("/api/admin/viewers").status_code, 401)
        self.assertEqual(self.client.get("/admin/control").status_code, 302)
        self.assertEqual(self.client.post("/api/fake-trigger", json={}).status_code, 401)
        self.assertEqual(self.client.post("/api/upeti/toggle", json={}).status_code, 401)
        self.assertEqual(self.client.post("/breaktriger", json={}).status_code, 401)
        self.assertEqual(self.client.post("/api/members/1/announce", json={}).status_code, 401)
        self.assertEqual(self.client.post("/api/gift-event", json={}).status_code, 404)
        self.assertEqual(self.client.post("/api/trigger/points", json={}).status_code, 404)

        # Logged-in Admin succeeds and never receives password hashes
        with self.client.session_transaction() as sess:
            sess["user_id"] = vid
            sess["username"] = "secretviewer"
            sess["id_role"] = 1

        resp = self.client.get("/api/admin/viewers?page=0&per_page=999")
        self.assertEqual(resp.status_code, 200)
        payload = resp.get_json()
        self.assertEqual(payload["pagination"]["page"], 1)
        self.assertEqual(payload["pagination"]["per_page"], 100)
        self.assertNotIn("password", payload["data"][0])

        # Dev tools stay disabled unless ENABLE_DEV_TOOLS=1
        with patch("routes.controls_routes.ENABLE_DEV_TOOLS", False):
            self.assertEqual(self.client.post("/api/fake-trigger", json={"event": "chat"}).status_code, 403)

    def test_saweria_webhook_hmac_and_string_amount(self):
        body = json.dumps({"donator_name": "Sultan", "amount": "50000", "message": "GG"}).encode("utf-8")
        key = "test_stream_key"
        valid_sig = hmac.new(key.encode("utf-8"), body, hashlib.sha256).hexdigest()

        with patch("routes.webhook_routes.SAWERIA_STREAM_KEY", key):
            bad_resp = self.client.post(
                "/api/saweria/webhook",
                data=body,
                content_type="application/json",
                headers={"Saweria-Callback-Signature": "bad_sig"},
            )
            self.assertEqual(bad_resp.status_code, 401)

            ok_resp = self.client.post(
                "/api/saweria/webhook",
                data=body,
                content_type="application/json",
                headers={"Saweria-Callback-Signature": valid_sig},
            )
            self.assertEqual(ok_resp.status_code, 200)

    def test_detect_gift_and_jar_gift_emission(self):
        # Non-gift and malformed payloads return None
        self.assertIsNone(detect_gift({"event": "chat", "data": {}}))
        self.assertIsNone(detect_gift({"event": "gift", "data": {"diamondCount": "bad"}}))

        # Streakable gift mid-combo (repeatEnd=False) does not emit jar_gift yet
        mid_combo = {
            "event": "gift",
            "data": {
                "uniqueId": "ComboUser",
                "giftName": "Rose",
                "diamondCount": 1,
                "repeatCount": 3,
                "giftType": 1,
                "repeatEnd": False,
            },
        }
        parsed_mid = detect_gift(mid_combo)
        self.assertIsNotNone(parsed_mid)
        self.assertFalse(parsed_mid["is_combo_end"])
        self.assertEqual(parsed_mid["coins"], 3)

        with patch("background.gift_process.socketio.emit") as mock_emit:
            process_gift_event(mid_combo)
            jar_calls = [c for c in mock_emit.call_args_list if c.args[0] == "jar_gift"]
            self.assertEqual(len(jar_calls), 0)

        # Finalized streakable gift (repeatEnd=True) emits jar_gift with total coins
        end_combo = {
            "event": "gift",
            "data": {
                "uniqueId": "ComboUser",
                "giftName": "Rose",
                "diamondCount": 2,
                "repeatCount": 5,
                "giftType": 1,
                "repeatEnd": True,
                "profilePictureUrl": "https://example.com/u.png",
            },
        }
        with patch("background.gift_process.socketio.emit") as mock_emit:
            process_gift_event(end_combo)
            jar_calls = [c for c in mock_emit.call_args_list if c.args[0] == "jar_gift"]
            self.assertEqual(len(jar_calls), 1)
            self.assertEqual(jar_calls[0].args[1], {
                "username": "ComboUser",
                "coins": 10,
                "todayCoins": 10,
                "giftName": "Rose",
                "repeatCount": 5,
                "avatarUrl": "https://example.com/u.png",
            })

    def test_jar_hud_route(self):
        resp = self.client.get("/jar-hud")
        self.assertEqual(resp.status_code, 200)
        self.assertIn(b"jar_gift", resp.data)

    def test_tiktoklive_event_normalization_and_pipeline(self):
        fake_user = SimpleNamespace(
            unique_id="KnightBuyer",
            nick_name="Knight Buyer",
            avatar_thumb=SimpleNamespace(m_urls=["https://example.com/knight.png"]),
            is_moderator=True,
            is_subscriber=False,
            top_vip_no=2,
            gifter_level=5,
        )

        # CommentEvent with emotes & user_identity
        comment_event = SimpleNamespace(
            user=fake_user,
            comment="Halo !join",
            emotes=[
                SimpleNamespace(
                    place_in_comment=5,
                    emote=SimpleNamespace(
                        image=SimpleNamespace(m_urls=["https://example.com/emote.webp"])
                    ),
                )
            ],
            user_identity=SimpleNamespace(
                is_anchor=False,
                is_moderator_of_anchor=True,
                is_subscriber_of_anchor=True,
                is_gift_giver_of_anchor=True,
            ),
        )
        normalized_chat = normalize_comment_event(comment_event)
        self.assertEqual(normalized_chat["event"], "chat")
        self.assertEqual(normalized_chat["data"]["uniqueId"], "KnightBuyer")
        self.assertEqual(normalized_chat["data"]["profilePictureUrl"], "https://example.com/knight.png")
        self.assertEqual(normalized_chat["data"]["emotes"][0]["placeInComment"], 5)
        self.assertEqual(
            normalized_chat["data"]["emotes"][0]["emote"]["image"]["imageUrl"],
            "https://example.com/emote.webp",
        )
        self.assertTrue(normalized_chat["data"]["userIdentity"]["isModeratorOfAnchor"])

        # EmoteChatEvent
        emote_only = SimpleNamespace(
            user=fake_user,
            emote_list=[
                SimpleNamespace(
                    image=SimpleNamespace(m_urls=["https://example.com/sub.webp"])
                )
            ],
        )
        normalized_emote = normalize_emote_chat_event(emote_only)
        self.assertEqual(normalized_emote["event"], "chat")
        self.assertEqual(len(normalized_emote["data"]["emotes"]), 1)

        # GiftEvent (Heart Me member gift 7934, streaking=False -> repeatEnd=True)
        heart_me_event = SimpleNamespace(
            user=fake_user,
            gift=SimpleNamespace(
                id=7934,
                name="Heart Me",
                diamond_count=1,
                type=4,
                image=SimpleNamespace(m_urls=["https://example.com/heart.png"]),
            ),
            repeat_count=1,
            streaking=False,
        )
        normalized_gift = normalize_gift_event(heart_me_event)
        self.assertEqual(normalized_gift["event"], "gift")
        self.assertEqual(normalized_gift["data"]["giftId"], 7934)
        self.assertTrue(normalized_gift["data"]["repeatEnd"])

        # Flow through full in-process pipeline: registers viewer, adds member, awards points
        handle_tiktok_event_sync(normalized_gift)
        with db_utils.db_connection() as conn:
            viewer = db_utils.find_viewer(conn, "KnightBuyer")
            self.assertIsNotNone(viewer)
            self.assertTrue(viewer[2])  # is_member == True

        # FollowEvent & JoinEvent
        self.assertEqual(normalize_follow_event(SimpleNamespace(user=fake_user))["event"], "follow")
        self.assertEqual(normalize_join_event(SimpleNamespace(user=fake_user))["event"], "member")

    def test_listener_controller_username_and_state(self):
        self.assertEqual(normalize_unique_id("buergerteriyaki"), "@buergerteriyaki")
        self.assertEqual(normalize_unique_id("  @@buergerteriyaki  "), "@buergerteriyaki")
        self.assertEqual(normalize_unique_id("   "), "")

        states = []
        controller = TikTokListenerController(
            socketio=None,
            unique_id="buergerteriyaki",
            on_state_change=states.append,
        )
        initial = controller.get_state()
        self.assertEqual(initial["unique_id"], "@buergerteriyaki")
        self.assertEqual(initial["status"], "IDLE")
        self.assertFalse(initial["running"])

        ok_empty, _ = controller.set_username("   ")
        self.assertFalse(ok_empty)

        ok_change, normalized = controller.set_username("new_streamer")
        self.assertTrue(ok_change)
        self.assertEqual(normalized, "@new_streamer")
        self.assertEqual(controller.get_state()["unique_id"], "@new_streamer")
        self.assertTrue(len(states) >= 1)

    def test_inprocess_comment_listener_receives_chat_payload(self):
        received = []
        register_comment_listener(received.append)
        try:
            handle_tiktok_event_sync({
                "event": "chat",
                "data": {
                    "uniqueId": "ChatTester",
                    "comment": "Semangat bang!",
                    "profilePictureUrl": "https://example.com/c.png",
                    "isModerator": True,
                },
            })
        finally:
            unregister_comment_listener(received.append)

        self.assertEqual(len(received), 1)
        self.assertEqual(received[0]["username"], "ChatTester")
        self.assertEqual(received[0]["message"], "Semangat bang!")
        self.assertIn("MOD", received[0]["badges"])
        self.assertRegex(received[0]["time"], r"^\d{2}:\d{2}$")

    def test_daily_likers_top5_and_top3_rewards_for_joined_viewers(self):
        # Register only #1 and #3 via !join (tb_viewers); #2 has NOT !join'ed
        with db_utils.db_connection() as conn:
            db_utils.create_viewer(conn, "LikerOne", "")
            db_utils.create_viewer(conn, "LikerThree", "")

        sample_likers = [
            ("LikerOne", 120),
            ("LikerTwoUnjoined", 90),
            ("LikerThree", 60),
            ("LikerFour", 40),
            ("LikerFive", 20),
            ("LikerSix", 5),
        ]
        for uname, cnt in sample_likers:
            like_evt = SimpleNamespace(
                user=SimpleNamespace(
                    unique_id=uname,
                    nick_name=uname,
                    avatar_thumb=SimpleNamespace(m_urls=[f"https://example.com/{uname}.png"]),
                ),
                count=cnt,
                total=1000,
            )
            handle_tiktok_event_sync(normalize_like_event(like_evt))

        # Only Top 5 returned
        top5 = get_top_likers(limit=5)
        self.assertEqual(len(top5), 5)
        self.assertEqual([x["username"] for x in top5], [
            "LikerOne", "LikerTwoUnjoined", "LikerThree", "LikerFour", "LikerFive"
        ])

        # Route & API work
        self.assertEqual(self.client.get("/likers-hud").status_code, 200)
        api_res = self.client.get("/api/likers").get_json()
        self.assertEqual(len(api_res["likers"]), 5)
        self.assertEqual(api_res["rewards"], [500, 250, 100])

        # Award Top 3: #1 gets 500, #2 skipped (no !join), #3 gets 100
        payout = award_top_likers_rewards()
        self.assertFalse(payout["already_awarded"])
        self.assertEqual(len(payout["awarded"]), 2)
        self.assertEqual(len(payout["skipped"]), 1)
        self.assertEqual(payout["skipped"][0]["username"], "LikerTwoUnjoined")

        with db_utils.db_connection() as conn:
            self.assertEqual(db_utils.find_viewer_detail(conn, "LikerOne")[3], 500)
            self.assertEqual(db_utils.find_viewer_detail(conn, "LikerThree")[3], 100)

        # Second award on the same day is blocked against double-paying
        second = award_top_likers_rewards()
        self.assertTrue(second["already_awarded"])

    def test_runtime_settings_persistence_and_public_api(self):
        settings_file = Path(self.tmpdir.name) / "settings.json"
        saved = update_settings(
            {
                "streak_target_coins": 12,
                "jar_target_coins": 250,
                "jar_challenge_text": "Pushup 10x!",
                "liker_reward_1": 1000,
            },
            persist=True,
            path=settings_file,
        )
        self.assertTrue(settings_file.exists())
        self.assertEqual(saved["streak_target_coins"], 12)
        self.assertEqual(saved["jar_target_coins"], 250)

        resp = self.client.get("/api/settings")
        self.assertEqual(resp.status_code, 200)
        pub = resp.get_json()
        self.assertEqual(pub["streak_target_coins"], 12)
        self.assertEqual(pub["jar_target_coins"], 250)
        self.assertEqual(pub["jar_challenge_text"], "Pushup 10x!")
        self.assertEqual(pub["liker_rewards"], [1000, 250, 100])


if __name__ == "__main__":
    unittest.main()
