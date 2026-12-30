"""Fan-out of status and log updates to connected dashboards."""

from __future__ import annotations

import asyncio
import threading
import uuid

CLIENT_QUEUE = 400


class Client:
    def __init__(self):
        self.queue: asyncio.Queue = asyncio.Queue(maxsize=CLIENT_QUEUE)
        self.watching: str | None = None


class Hub:
    """Any thread may publish; delivery happens on the event loop.

    Every event carries a sequence number and the engine's epoch. A client
    that falls behind is told to reload a snapshot instead of slowing anyone.
    """

    def __init__(self):
        self.epoch = uuid.uuid4().hex[:12]
        self.loop: asyncio.AbstractEventLoop | None = None
        self._lock = threading.Lock()
        self._seq = 0
        self._clients: set[Client] = set()

    @property
    def seq(self) -> int:
        with self._lock:
            return self._seq

    @property
    def count(self) -> int:
        return len(self._clients)

    def watched(self, project_id: str) -> bool:
        return any(c.watching == project_id for c in tuple(self._clients))

    def join(self) -> Client:
        client = Client()
        self._clients.add(client)
        return client

    def leave(self, client: Client) -> None:
        self._clients.discard(client)

    def publish(self, kind: str, data: dict, watch: str | None = None) -> None:
        """Send to everyone, or only to dashboards watching one project."""
        with self._lock:
            self._seq += 1
            event = {"seq": self._seq, "epoch": self.epoch, "type": kind, "data": data}
            if self.loop and self._clients:
                try:
                    self.loop.call_soon_threadsafe(self._deliver, event, watch)
                except RuntimeError:
                    pass  # the loop is closing

    def _deliver(self, event: dict, watch: str | None) -> None:
        for client in tuple(self._clients):
            if watch and client.watching != watch:
                continue
            if client.queue.full():
                while not client.queue.empty():
                    client.queue.get_nowait()
                client.queue.put_nowait({"seq": event["seq"], "epoch": self.epoch, "type": "resync", "data": {}})
            else:
                client.queue.put_nowait(event)
