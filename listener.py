import asyncio
import logging
import threading

from background.event_dispatcher import dispatch_tiktok_event
from utils.config import (
    OFFLINE_POLL_INTERVAL,
    RECONNECT_DELAY,
    SIGN_API_KEY,
    TIKTOK_UNIQUE_ID,
)
from utils.settings import get_setting

logger = logging.getLogger(__name__)


def normalize_unique_id(raw_username):
    """Clean and normalize a TikTok username (always prefixed with '@' when non-empty)."""
    cleaned = str(raw_username or "").strip().lstrip("@").strip()
    return f"@{cleaned}" if cleaned else ""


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


def normalize_like_event(event):
    """Convert a TikTokLive LikeEvent into the internal 'like' event dict."""
    user_data = _extract_user_fields(event)
    try:
        like_count = int(getattr(event, "count", None) or getattr(event, "like_count", 1) or 1)
    except (TypeError, ValueError):
        like_count = 1
    try:
        total_likes = int(getattr(event, "total", None) or getattr(event, "total_like_count", 0) or 0)
    except (TypeError, ValueError):
        total_likes = 0
    return {
        "event": "like",
        "data": {
            **user_data,
            "likeCount": max(1, like_count),
            "totalLikeCount": max(0, total_likes),
        },
    }


def _emit_and_dispatch(socketio, payload):
    """Broadcast raw normalized event to Socket.IO overlays and enqueue for background processors."""
    socketio.emit("tiktok_event", payload)
    dispatch_tiktok_event(payload)


def _create_tiktok_client(unique_id, socketio, on_status=None, on_event=None):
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
        LikeEvent,
    )

    if SIGN_API_KEY:
        WebDefaults.tiktok_sign_api_key = SIGN_API_KEY

    client = TikTokLiveClient(unique_id=unique_id)

    def _handle(payload):
        if on_event:
            on_event(payload.get("event"))
        _emit_and_dispatch(socketio, payload)

    @client.on(ConnectEvent)
    async def on_connect(event: ConnectEvent):
        room_id = getattr(event, "room_id", "unknown")
        logger.info("Connected to TikTok LIVE for %s (room_id=%s)", unique_id, room_id)
        if on_status:
            on_status("CONNECTED", f"LIVE on {unique_id} (Room {room_id})")

    @client.on(DisconnectEvent)
    async def on_disconnect(_: DisconnectEvent):
        logger.info("Disconnected from TikTok LIVE for %s", unique_id)
        if on_status:
            on_status("DISCONNECTED", f"Disconnected from {unique_id}")

    @client.on(CommentEvent)
    async def on_comment(event: CommentEvent):
        _handle(normalize_comment_event(event))

    @client.on(EmoteChatEvent)
    async def on_emote_chat(event: EmoteChatEvent):
        _handle(normalize_emote_chat_event(event))

    @client.on(GiftEvent)
    async def on_gift(event: GiftEvent):
        _handle(normalize_gift_event(event))

    @client.on(FollowEvent)
    async def on_follow(event: FollowEvent):
        _handle(normalize_follow_event(event))

    @client.on(JoinEvent)
    async def on_join(event: JoinEvent):
        _handle(normalize_join_event(event))

    @client.on(LikeEvent)
    async def on_like(event: LikeEvent):
        _handle(normalize_like_event(event))

    return client


async def _sleep_or_stop(seconds, stop_event):
    """Sleep up to `seconds`, waking up early if stop_event is set."""
    if stop_event is None:
        await asyncio.sleep(seconds)
        return
    elapsed = 0.0
    step = 0.25
    while elapsed < seconds and not stop_event.is_set():
        await asyncio.sleep(min(step, seconds - elapsed))
        elapsed += step


async def listen(socketio, unique_id=None, stop_event=None, on_status=None, on_event=None, on_client=None):
    """Keep Flask always online while polling/connecting to TikTok LIVE in the background."""
    target_id = normalize_unique_id(unique_id or TIKTOK_UNIQUE_ID)
    if not target_id:
        logger.error("TIKTOK_UNIQUE_ID is not configured; TikTok listener will not start.")
        if on_status:
            on_status("ERROR", "Username is empty")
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
            if on_status:
                on_status("ERROR", "TikTokLive package not installed")
            return

    if not SIGN_API_KEY:
        logger.info(
            "SIGN_API_KEY is not set; using EulerStream community rate limits. "
            "Set SIGN_API_KEY in .env for dedicated free-tier limits."
        )

    was_offline = False

    while stop_event is None or not stop_event.is_set():
        client = None
        try:
            if on_status and not was_offline:
                on_status("CHECKING", f"Checking live status for {target_id}...")

            client = _create_tiktok_client(target_id, socketio, on_status=on_status, on_event=on_event)
            if on_client:
                on_client(client, asyncio.get_running_loop())

            if not await client.is_live():
                poll_interval = get_setting("offline_poll_interval", OFFLINE_POLL_INTERVAL)
                if not was_offline:
                    logger.info(
                        "%s is currently offline. Polling every %ss (web server & overlays stay online)...",
                        target_id,
                        poll_interval,
                    )
                    was_offline = True
                if on_status:
                    on_status("OFFLINE", f"{target_id} is offline — polling every {poll_interval}s")
                await _sleep_or_stop(poll_interval, stop_event)
                continue

            was_offline = False
            logger.info("%s is LIVE! Connecting to TikTok Webcast...", target_id)
            if on_status:
                on_status("CONNECTING", f"Connecting to {target_id}...")
            await client.connect()
        except UserOfflineError:
            if stop_event is not None and stop_event.is_set():
                break
            poll_interval = get_setting("offline_poll_interval", OFFLINE_POLL_INTERVAL)
            if not was_offline:
                logger.info(
                    "%s went offline. Polling again in %ss...",
                    target_id,
                    poll_interval,
                )
                was_offline = True
            if on_status:
                on_status("OFFLINE", f"{target_id} went offline — retrying in {poll_interval}s")
            await _sleep_or_stop(poll_interval, stop_event)
        except asyncio.CancelledError:
            break
        except Exception as exc:
            if stop_event is not None and stop_event.is_set():
                break
            logger.warning(
                "TikTokLive listener error for %s (%s). Retrying in %ss...",
                target_id,
                exc,
                RECONNECT_DELAY,
            )
            if on_status:
                on_status("ERROR", f"Error: {exc} (retrying in {RECONNECT_DELAY}s)")
            await _sleep_or_stop(RECONNECT_DELAY, stop_event)
        finally:
            if on_client:
                on_client(None, None)
            if client is not None and getattr(client, "connected", False):
                try:
                    await client.disconnect()
                except Exception:
                    pass


class TikTokListenerController:
    """Thread-safe controller to start, stop, monitor, and switch usernames for the TikTokLive listener."""

    def __init__(self, socketio, unique_id=None, on_state_change=None):
        self._socketio = socketio
        self._lock = threading.Lock()
        self._unique_id = normalize_unique_id(unique_id or get_setting("tiktok_unique_id", TIKTOK_UNIQUE_ID))
        self._status = "IDLE"
        self._detail = "Ready — click START to listen"
        self._running = False
        self._stop_event = None
        self._thread = None
        self._active_client = None
        self._active_loop = None
        self._on_state_change = on_state_change
        self._stats = {"chat": 0, "gift": 0, "follow": 0, "member": 0, "like": 0}

    def _notify(self):
        if self._on_state_change:
            try:
                self._on_state_change(self.get_state())
            except Exception:
                logger.exception("Error in listener state change callback")

    def _set_status(self, status, detail):
        with self._lock:
            self._status = status
            self._detail = detail
        self._notify()

    def _record_event(self, event_name):
        if event_name not in self._stats:
            return
        with self._lock:
            self._stats[event_name] += 1
        self._notify()

    def _set_active_client(self, client, loop):
        with self._lock:
            self._active_client = client
            self._active_loop = loop

    def get_state(self):
        with self._lock:
            return {
                "unique_id": self._unique_id,
                "status": self._status,
                "detail": self._detail,
                "running": self._running,
                "stats": dict(self._stats),
            }

    def set_username(self, new_username):
        """Update target username. Returns (ok, normalized_username_or_error)."""
        normalized = normalize_unique_id(new_username)
        if not normalized:
            return False, "Username cannot be empty."

        with self._lock:
            changed = normalized != self._unique_id
            was_running = self._running
            self._unique_id = normalized

        if changed:
            logger.info("[LISTENER] Target username changed to %s", normalized)
            if was_running:
                self.stop()
                self.start(normalized)
            else:
                self._set_status("IDLE", f"Ready for {normalized} — click START to listen")
        return True, normalized

    def start(self, unique_id=None):
        """Start listening to TikTok LIVE in a background daemon thread."""
        with self._lock:
            if unique_id is not None:
                normalized = normalize_unique_id(unique_id)
                if not normalized:
                    return False, "Username cannot be empty."
                self._unique_id = normalized

            if not self._unique_id:
                return False, "Username cannot be empty."

            if self._running:
                return False, f"Already listening to {self._unique_id}."

            target_id = self._unique_id
            stop_event = threading.Event()
            self._stop_event = stop_event
            self._running = True
            self._status = "STARTING"
            self._detail = f"Starting listener for {target_id}..."

        self._notify()
        logger.info("[LISTENER] Starting TikTokLive listener for %s...", target_id)

        def _runner():
            try:
                asyncio.run(
                    listen(
                        self._socketio,
                        unique_id=target_id,
                        stop_event=stop_event,
                        on_status=self._set_status,
                        on_event=self._record_event,
                        on_client=self._set_active_client,
                    )
                )
            finally:
                with self._lock:
                    if self._stop_event is stop_event:
                        self._running = False
                        self._active_client = None
                        self._active_loop = None
                        if self._status not in ("ERROR",):
                            self._status = "STOPPED"
                            self._detail = f"Stopped ({self._unique_id})"
                self._notify()

        thread = threading.Thread(
            target=_runner,
            name=f"tiktok-live-{target_id.lstrip('@')}",
            daemon=True,
        )
        with self._lock:
            self._thread = thread
        thread.start()
        return True, f"Started listener for {target_id}"

    def stop(self):
        """Stop the active TikTok LIVE listener cleanly."""
        with self._lock:
            if not self._running:
                return False
            stop_event = self._stop_event
            client = self._active_client
            loop = self._active_loop
            thread = self._thread
            self._status = "STOPPING"
            self._detail = f"Stopping listener for {self._unique_id}..."

        self._notify()
        logger.info("[LISTENER] Stopping TikTokLive listener...")

        if stop_event:
            stop_event.set()

        if client is not None and loop is not None and loop.is_running():
            try:
                asyncio.run_coroutine_threadsafe(client.disconnect(), loop)
            except Exception:
                pass

        if thread is not None and thread.is_alive() and thread is not threading.current_thread():
            thread.join(timeout=3.0)

        with self._lock:
            self._running = False
            self._status = "STOPPED"
            self._detail = f"Stopped ({self._unique_id})"
        self._notify()
        return True


def run_tiktok_listener(socketio, unique_id=None):
    asyncio.run(listen(socketio, unique_id=unique_id))


# Backwards-compatible alias
run_tikfinity_listener = run_tiktok_listener
