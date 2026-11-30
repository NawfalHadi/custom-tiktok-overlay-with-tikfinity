import asyncio
import logging

from background.event_dispatcher import dispatch_tiktok_event
from utils.config import (
    OFFLINE_POLL_INTERVAL,
    RECONNECT_DELAY,
    SIGN_API_KEY,
    TIKTOK_UNIQUE_ID,
)

logger = logging.getLogger(__name__)


def _first_url(image_obj):
    """Extract the first URL from a TikTokLive ImageModel (m_urls / urls / url_list)."""
    if not image_obj:
        return ""
    if isinstance(image_obj, str):
        return image_obj
    for attr in ("m_urls", "urls", "url_list"):
        urls = getattr(image_obj, attr, None)
        if urls:
            for url in urls:
                if isinstance(url, str) and url.strip():
                    return url.strip()
    return ""


def _extract_user_fields(event):
    """Extract normalized user fields from a TikTokLive event."""
    user = getattr(event, "user", None) or getattr(event, "user_info", None)
    if user is None:
        return {
            "uniqueId": "User",
            "nickname": "User",
            "profilePictureUrl": "",
            "isModerator": False,
            "isSubscriber": False,
            "topGifterRank": 0,
            "gifterLevel": 0,
        }

    unique_id = (
        getattr(user, "unique_id", None)
        or getattr(user, "username", None)
        or getattr(user, "nick_name", None)
        or getattr(user, "nickname", None)
        or "User"
    )
    nickname = (
        getattr(user, "nick_name", None)
        or getattr(user, "nickname", None)
        or unique_id
    )
    avatar_url = (
        _first_url(getattr(user, "avatar_thumb", None))
        or _first_url(getattr(user, "avatar_medium", None))
        or _first_url(getattr(user, "avatar_large", None))
        or str(getattr(user, "profile_picture_url", "") or "")
    )

    user_attr = getattr(user, "user_attr", None)
    is_mod = bool(
        getattr(user, "is_moderator", False)
        or getattr(user_attr, "is_admin", False)
    )
    is_sub = bool(
        getattr(user, "is_subscriber", False)
        or getattr(user, "is_subscribe", False)
    )

    top_gifter_rank = int(getattr(user, "top_vip_no", 0) or 0)
    gifter_level = int(getattr(user, "gifter_level", 0) or 0)

    # Extract gifter level from badge_list if not exposed directly
    if not gifter_level:
        for badge in getattr(user, "badge_list", None) or []:
            scene_type = getattr(badge, "badge_scene", None) or getattr(badge, "badge_scene_type", None)
            if scene_type == 8:
                privilege = getattr(badge, "privilege_log_extra", None)
                lvl = getattr(badge, "level", None) or getattr(privilege, "level", None)
                if lvl:
                    try:
                        gifter_level = int(lvl)
                    except (TypeError, ValueError):
                        pass

    return {
        "uniqueId": str(unique_id),
        "nickname": str(nickname),
        "profilePictureUrl": avatar_url,
        "isModerator": is_mod,
        "isSubscriber": is_sub,
        "topGifterRank": top_gifter_rank,
        "gifterLevel": gifter_level,
    }


def _extract_user_identity(event):
    identity = getattr(event, "user_identity", None)
    if identity is None:
        return {}
    return {
        "isAnchor": bool(getattr(identity, "is_anchor", False)),
        "isModeratorOfAnchor": bool(getattr(identity, "is_moderator_of_anchor", False)),
        "isSubscriberOfAnchor": bool(getattr(identity, "is_subscriber_of_anchor", False)),
        "isGiftGiverOfAnchor": bool(getattr(identity, "is_gift_giver_of_anchor", False)),
    }


def _extract_emotes(event):
    """Normalize TikTokLive chat emotes into the format expected by message_process.build_emotes()."""
    raw_emotes = (
        getattr(event, "emotes", None)
        or getattr(event, "emote_list", None)
        or []
    )
    normalized = []
    for item in raw_emotes:
        emote_obj = getattr(item, "emote", None) or item
        image_obj = getattr(emote_obj, "image", None)
        image_url = _first_url(image_obj) or str(getattr(emote_obj, "image_url", "") or "")
        if not image_url:
            continue
        place = (
            getattr(item, "place_in_comment", None)
            if getattr(item, "place_in_comment", None) is not None
            else getattr(item, "index", 0)
        )
        try:
            pos = int(place or 0)
        except (TypeError, ValueError):
            pos = 0
        normalized.append({
            "placeInComment": pos,
            "emote": {"image": {"imageUrl": image_url}},
        })
    return normalized


def normalize_comment_event(event):
    """Convert a TikTokLive CommentEvent into the internal 'chat' event dict."""
    user_data = _extract_user_fields(event)
    comment_text = str(
        getattr(event, "comment", None)
        if getattr(event, "comment", None) is not None
        else (getattr(event, "content", None) or "")
    )
    return {
        "event": "chat",
        "data": {
            **user_data,
            "comment": comment_text,
            "emotes": _extract_emotes(event),
            "userIdentity": _extract_user_identity(event),
        },
    }


def normalize_emote_chat_event(event):
    """Convert a TikTokLive EmoteChatEvent into the internal 'chat' event dict."""
    user_data = _extract_user_fields(event)
    emotes = _extract_emotes(event)
    return {
        "event": "chat",
        "data": {
            **user_data,
            "comment": "",
            "emotes": emotes,
            "userIdentity": _extract_user_identity(event),
        },
    }


def normalize_gift_event(event):
    """Convert a TikTokLive GiftEvent into the internal 'gift' event dict."""
    user_data = _extract_user_fields(event)
    gift = getattr(event, "gift", None) or getattr(event, "m_gift", None)

    gift_id = getattr(gift, "id", None) if gift is not None else getattr(event, "gift_id", None)
    gift_name = (getattr(gift, "name", None) if gift is not None else None) or "Special Gift"
    try:
        diamond_count = int(getattr(gift, "diamond_count", 0) or 0)
    except (TypeError, ValueError):
        diamond_count = 0

    try:
        repeat_count = int(getattr(event, "repeat_count", 1) or 1)
    except (TypeError, ValueError):
        repeat_count = 1

    gift_type = getattr(gift, "type", None) if gift is not None else None
    if gift_type is None and gift is not None:
        gift_type = 1 if getattr(gift, "streakable", False) else 0

    streaking = getattr(event, "streaking", None)
    if streaking is not None:
        repeat_end = not bool(streaking)
    else:
        raw_repeat_end = getattr(event, "repeat_end", None)
        repeat_end = True if raw_repeat_end is None else bool(raw_repeat_end)

    gift_icon_url = _first_url(getattr(gift, "image", None)) if gift is not None else ""

    return {
        "event": "gift",
        "data": {
            **user_data,
            "giftId": gift_id,
            "giftName": str(gift_name),
            "diamondCount": diamond_count,
            "repeatCount": max(1, repeat_count),
            "giftType": gift_type,
            "repeatEnd": repeat_end,
            "giftPictureUrl": gift_icon_url,
        },
    }


def normalize_follow_event(event):
    """Convert a TikTokLive FollowEvent into the internal 'follow' event dict."""
    return {
        "event": "follow",
        "data": _extract_user_fields(event),
    }


def normalize_join_event(event):
    """Convert a TikTokLive JoinEvent into the internal 'member' event dict."""
    return {
        "event": "member",
        "data": _extract_user_fields(event),
    }


def _emit_and_dispatch(socketio, payload):
    """Broadcast raw normalized event to Socket.IO overlays and enqueue for background processors."""
    socketio.emit("tiktok_event", payload)
    dispatch_tiktok_event(payload)


def _create_tiktok_client(unique_id, socketio):
    """Create and configure a TikTokLiveClient with all event handlers bound."""
    from TikTokLive import TikTokLiveClient
    from TikTokLive.client.web.web_settings import WebDefaults
    from TikTokLive.events import (
        CommentEvent,
        ConnectEvent,
        DisconnectEvent,
        EmoteChatEvent,
        FollowEvent,
        GiftEvent,
        JoinEvent,
    )

    if SIGN_API_KEY:
        WebDefaults.tiktok_sign_api_key = SIGN_API_KEY

    client = TikTokLiveClient(unique_id=unique_id)

    @client.on(ConnectEvent)
    async def on_connect(event: ConnectEvent):
        logger.info("Connected to TikTok LIVE for %s (room_id=%s)", unique_id, getattr(event, "room_id", "unknown"))

    @client.on(DisconnectEvent)
    async def on_disconnect(_: DisconnectEvent):
        logger.info("Disconnected from TikTok LIVE for %s", unique_id)

    @client.on(CommentEvent)
    async def on_comment(event: CommentEvent):
        _emit_and_dispatch(socketio, normalize_comment_event(event))

    @client.on(EmoteChatEvent)
    async def on_emote_chat(event: EmoteChatEvent):
        _emit_and_dispatch(socketio, normalize_emote_chat_event(event))

    @client.on(GiftEvent)
    async def on_gift(event: GiftEvent):
        _emit_and_dispatch(socketio, normalize_gift_event(event))

    @client.on(FollowEvent)
    async def on_follow(event: FollowEvent):
        _emit_and_dispatch(socketio, normalize_follow_event(event))

    @client.on(JoinEvent)
    async def on_join(event: JoinEvent):
        _emit_and_dispatch(socketio, normalize_join_event(event))

    return client


async def listen(socketio, unique_id=None):
    """Keep Flask always online while polling/connecting to TikTok LIVE in the background."""
    target_id = (unique_id or TIKTOK_UNIQUE_ID or "").strip()
    if not target_id:
        logger.error("TIKTOK_UNIQUE_ID is not configured; TikTok listener will not start.")
        return

    try:
        from TikTokLive.client.errors import UserOfflineError
    except ImportError:
        try:
            from TikTokLive.errors import UserOfflineError
        except ImportError:
            logger.error(
                "TikTokLive is not installed. Run 'pip install -r requirements.txt' to enable live events."
            )
            return

    if not SIGN_API_KEY:
        logger.info(
            "SIGN_API_KEY is not set; using EulerStream community rate limits. "
            "Set SIGN_API_KEY in .env for dedicated free-tier limits."
        )

    was_offline = False

    while True:
        client = None
        try:
            client = _create_tiktok_client(target_id, socketio)

            if not await client.is_live():
                if not was_offline:
                    logger.info(
                        "%s is currently offline. Polling every %ss (web server & overlays stay online)...",
                        target_id,
                        OFFLINE_POLL_INTERVAL,
                    )
                    was_offline = True
                await asyncio.sleep(OFFLINE_POLL_INTERVAL)
                continue

            was_offline = False
            logger.info("%s is LIVE! Connecting to TikTok Webcast...", target_id)
            await client.connect()
        except UserOfflineError:
            if not was_offline:
                logger.info(
                    "%s went offline. Polling again in %ss...",
                    target_id,
                    OFFLINE_POLL_INTERVAL,
                )
                was_offline = True
            await asyncio.sleep(OFFLINE_POLL_INTERVAL)
        except Exception as exc:
            logger.warning(
                "TikTokLive listener error for %s (%s). Retrying in %ss...",
                target_id,
                exc,
                RECONNECT_DELAY,
            )
            await asyncio.sleep(RECONNECT_DELAY)
        finally:
            if client is not None and getattr(client, "connected", False):
                try:
                    await client.disconnect()
                except Exception:
                    pass


def run_tiktok_listener(socketio, unique_id=None):
    asyncio.run(listen(socketio, unique_id=unique_id))


# Backwards-compatible alias
run_tikfinity_listener = run_tiktok_listener
