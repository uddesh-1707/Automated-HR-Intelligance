"""In-process hub that pushes new notifications to open WebSocket connections.

Service code is synchronous and runs in FastAPI's threadpool, while WebSockets live on the event loop. ``publish``
is safe to call from any thread: it hands the message to the loop with ``call_soon_threadsafe``. When no loop is
registered (tests, scripts) or the user has no open connection, it does nothing; the bell also polls, so a missed
push only delays the badge.

One hub per process. With several API workers a push reaches only connections on the same worker; the others pick
the notification up on their next poll.
"""

import asyncio
import logging
from collections import defaultdict

logger = logging.getLogger(__name__)

QUEUE_LIMIT = 100  # a slow client drops pushes instead of growing memory; it refetches on the next poll


class NotificationHub:
    def __init__(self) -> None:
        self._loop: asyncio.AbstractEventLoop | None = None
        self._queues: dict[str, set[asyncio.Queue]] = defaultdict(set)

    def register(self, user_id: str) -> asyncio.Queue:
        """Call from the event loop when a WebSocket is authenticated."""
        self._loop = asyncio.get_running_loop()
        queue: asyncio.Queue = asyncio.Queue(maxsize=QUEUE_LIMIT)
        self._queues[user_id].add(queue)
        return queue

    def unregister(self, user_id: str, queue: asyncio.Queue) -> None:
        queues = self._queues.get(user_id)
        if queues is not None:
            queues.discard(queue)
            if not queues:
                del self._queues[user_id]

    def connection_count(self, user_id: str) -> int:
        return len(self._queues.get(user_id, ()))

    def publish(self, user_id: str, message: dict) -> None:
        loop = self._loop
        if loop is None or loop.is_closed() or user_id not in self._queues:
            return
        try:
            loop.call_soon_threadsafe(self._deliver, user_id, message)
        except RuntimeError:  # the loop closed between the check and the call
            logger.debug("Notification push skipped: event loop closed")

    def _deliver(self, user_id: str, message: dict) -> None:
        for queue in list(self._queues.get(user_id, ())):
            try:
                queue.put_nowait(message)
            except asyncio.QueueFull:
                logger.debug("Notification push dropped for a slow connection")


hub = NotificationHub()
