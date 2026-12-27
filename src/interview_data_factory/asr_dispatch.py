"""Bound loopback HTTP connections while keeping one model on one worker."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from http.server import HTTPServer
from socketserver import ThreadingMixIn
from threading import BoundedSemaphore, Condition
from time import perf_counter
from typing import Callable, TypeVar


T = TypeVar("T")
QUEUE_TIMEOUT_HEADER = "X-ASR-Queue-Timeout-Ms"
MAX_QUEUE_TIMEOUT_MS = 2**31 - 1


class QueueFull(Exception):
    """The request was not submitted to the inference worker."""


class QueueExpired(Exception):
    """The caller ran out of time before inference started."""


class BoundedASRServer(ThreadingMixIn, HTTPServer):
    """Read small requests concurrently. Never call the model concurrently.

    Admission is atomic after reading a bounded request body. The FIFO holds
    at most one running request plus max_waiting other requests. Extra
    HTTP slots let a health check or a rejection complete during inference.
    """

    daemon_threads = False
    block_on_close = True
    request_queue_size = 16

    def __init__(self, address, handler, max_waiting: int):
        if type(max_waiting) is not int or not 0 <= max_waiting <= 8:
            raise ValueError("Expected zero to eight waiting slots")
        self._connections = BoundedSemaphore(max_waiting + 5)
        self._admission = Condition()
        self._tickets: list[object] = []
        self._capacity = max_waiting + 1
        self._expired = self._rejected = 0
        self._inference = ThreadPoolExecutor(max_workers=1, thread_name_prefix="asr-model")
        super().__init__(address, handler)

    def process_request(self, request, client_address):
        # Connection pressure (including incomplete uploads) must not spawn
        # unbounded threads or block shutdown. No HTTP body has been read yet.
        if not self._connections.acquire(blocking=False):
            self.shutdown_request(request)
            return
        try:
            super().process_request(request, client_address)
        except BaseException:
            self._connections.release()
            raise

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            self._connections.release()

    def snapshot(self) -> dict[str, int]:
        with self._admission:
            return {"active": int(bool(self._tickets)), "waiting": max(0, len(self._tickets) - 1),
                    "max_waiting": self._capacity - 1, "rejected": self._rejected, "expired": self._expired}

    def dispatch(self, work: Callable[[float], T], *, require_idle: bool = False,
                 deadline: float | None = None) -> T:
        """A deadline only limits waiting. Never interrupt a running model call."""
        def execute() -> T:
            started = perf_counter()
            # The worker might not have been scheduled immediately after admission.
            if deadline is not None and started >= deadline:
                raise QueueExpired
            return work((started - entered) * 1000)

        ticket = object()
        with self._admission:
            if len(self._tickets) >= self._capacity or (require_idle and self._tickets):
                self._rejected = min(2**31 - 1, self._rejected + 1)
                raise QueueFull
            entered = perf_counter()
            self._tickets.append(ticket)

        expired = False
        try:
            # Wait in the bounded HTTP handlers. Only the head is submitted to
            # the executor, so timed-out requests cannot accumulate in its queue.
            with self._admission:
                remaining = None if deadline is None else max(0.0, deadline - perf_counter())
                if remaining == 0 or not self._admission.wait_for(lambda: self._tickets[0] is ticket, remaining):
                    raise QueueExpired
            return self._inference.submit(execute).result()
        except QueueExpired:
            expired = True
            raise
        finally:
            with self._admission:
                self._tickets.remove(ticket)
                if expired:
                    self._expired = min(2**31 - 1, self._expired + 1)
                self._admission.notify_all()

    def server_close(self):
        # Join HTTP handlers before stopping their shared inference worker.
        try:
            super().server_close()
        finally:
            self._inference.shutdown(wait=True)
