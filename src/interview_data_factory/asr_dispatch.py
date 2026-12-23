"""Bound loopback HTTP connections while keeping one model on one worker."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from http.server import HTTPServer
from socketserver import ThreadingMixIn
from threading import BoundedSemaphore, Lock
from time import perf_counter
from typing import Callable, TypeVar


T = TypeVar("T")


class QueueFull(Exception):
    """The request was not submitted to the inference worker."""


class BoundedASRServer(ThreadingMixIn, HTTPServer):
    """Read small requests concurrently. Never call the model concurrently.

    Admission is atomic after reading a bounded request body. Work queued by
    the executor cannot exceed one running request plus max_waiting. Extra
    HTTP slots let a health check or a rejection complete during inference.
    """

    daemon_threads = False
    block_on_close = True
    request_queue_size = 16

    def __init__(self, address, handler, max_waiting: int):
        if type(max_waiting) is not int or not 0 <= max_waiting <= 8:
            raise ValueError("Expected zero to eight waiting slots")
        self._connections = BoundedSemaphore(max_waiting + 5)
        self._admission = Lock()
        self._capacity = max_waiting + 1
        self._inflight = self._rejected = 0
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
            return {"active": int(self._inflight > 0), "waiting": max(0, self._inflight - 1),
                    "max_waiting": self._capacity - 1, "rejected": self._rejected}

    def dispatch(self, work: Callable[[float], T], *, require_idle: bool = False) -> T:
        def execute() -> T:
            try:
                return work((perf_counter() - entered) * 1000)
            finally:
                with self._admission:
                    self._inflight -= 1

        with self._admission:
            if self._inflight >= self._capacity or (require_idle and self._inflight):
                self._rejected = min(2**31 - 1, self._rejected + 1)
                raise QueueFull
            entered = perf_counter()
            self._inflight += 1
            try:
                future = self._inference.submit(execute)
            except BaseException:
                self._inflight -= 1
                raise
        return future.result()

    def server_close(self):
        # Join HTTP handlers before stopping their shared inference worker.
        try:
            super().server_close()
        finally:
            self._inference.shutdown(wait=True)
