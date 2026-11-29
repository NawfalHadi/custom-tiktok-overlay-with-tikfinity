import asyncio
import json
import logging

import websockets

from background.event_dispatcher import dispatch_tiktok_event
from utils.config import RECONNECT_DELAY, TIKFINITY_WS_URL

logger = logging.getLogger(__name__)


async def listen(socketio):
    while True:
        try:
            async with websockets.connect(TIKFINITY_WS_URL) as websocket:
                logger.info("Connected to TikFinity at %s", TIKFINITY_WS_URL)
                async for message in websocket:
                    data = json.loads(message)
                    socketio.emit("tiktok_event", data)
                    dispatch_tiktok_event(data)
        except Exception as exc:
            logger.warning(
                "Error connecting to TikFinity (%s). Retrying in %ss...",
                exc,
                RECONNECT_DELAY,
            )
            await asyncio.sleep(RECONNECT_DELAY)


def run_tikfinity_listener(socketio):
    asyncio.run(listen(socketio))
