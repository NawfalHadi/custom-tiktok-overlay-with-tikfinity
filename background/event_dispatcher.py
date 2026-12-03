import logging
import queue
import threading

from background.gift_process import process_gift_event
from background.like_process import process_like_event
from background.message_process import process_message_event
from background.point_process import process_point_event

logger = logging.getLogger(__name__)

_event_queue = queue.Queue(maxsize=2000)
_started = False
_start_lock = threading.Lock()


def handle_tiktok_event_sync(event_payload):
    """Run all TikTok event processors in deterministic order (registration -> gift -> points)."""
    if not isinstance(event_payload, dict):
        return
    process_message_event(event_payload)
    process_gift_event(event_payload)
    process_like_event(event_payload)
    process_point_event(event_payload)


def dispatch_tiktok_event(event_payload):
    """Enqueue a TikTok event for asynchronous in-process handling."""
    try:
        _event_queue.put_nowait(event_payload)
    except queue.Full:
        logger.warning("TikTok event queue is full; dropping event '%s'.", event_payload.get("event"))


def _dispatcher_loop():
    while True:
        event_payload = _event_queue.get()
        try:
            handle_tiktok_event_sync(event_payload)
        except Exception:
            logger.exception("Unhandled error while processing TikTok event")
        finally:
            _event_queue.task_done()


def start_event_dispatcher():
    """Start the single in-process TikTok event worker thread (idempotent)."""
    global _started
    with _start_lock:
        if _started:
            return
        threading.Thread(target=_dispatcher_loop, name="tiktok-event-dispatcher", daemon=True).start()
        _started = True
        logger.info("In-process TikTok event dispatcher started.")
