"""进程内 POST 幂等键注册表。

客户端在连接中止后可以用同一个 ``Idempotency-Key`` 重试：首个请求已经完成时
直接重放响应；仍在执行时等待它结束。缓存有时限和容量上限，服务重启后自然清空。
"""

from __future__ import annotations

import threading
import time
from collections import OrderedDict
from dataclasses import dataclass
from typing import Callable


@dataclass(frozen=True)
class CachedResponse:
    status: int
    body: bytes
    content_type: str
    cache_control: str | None
    extra_headers: tuple[tuple[str, str], ...]


class IdempotencyRegistry:
    """协调同一幂等键的首个执行者、等待者与短期响应缓存。"""

    def __init__(
        self,
        *,
        ttl_seconds: float = 120.0,
        max_entries: int = 256,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.ttl_seconds = max(1.0, float(ttl_seconds))
        self.max_entries = max(1, int(max_entries))
        self._clock = clock
        self._lock = threading.Lock()
        self._entries: OrderedDict[tuple[str, str, str], tuple[float, CachedResponse]] = OrderedDict()
        self._inflight: dict[tuple[str, str, str], threading.Event] = {}

    def _prune_locked(self, now: float) -> None:
        expired = [identity for identity, (deadline, _response) in self._entries.items() if deadline <= now]
        for identity in expired:
            self._entries.pop(identity, None)
        while len(self._entries) > self.max_entries:
            self._entries.popitem(last=False)

    def claim(
        self,
        identity: tuple[str, str, str],
        *,
        wait_seconds: float,
    ) -> tuple[str, CachedResponse | None]:
        """返回 ``execute``、``replay`` 或 ``busy``。

        同键请求正在执行时先等；首请求异常退出会释放键，等待者随后接管执行。
        """
        deadline = self._clock() + max(0.0, float(wait_seconds))
        while True:
            with self._lock:
                now = self._clock()
                self._prune_locked(now)
                cached = self._entries.get(identity)
                if cached is not None:
                    self._entries.move_to_end(identity)
                    return "replay", cached[1]
                event = self._inflight.get(identity)
                if event is None:
                    self._inflight[identity] = threading.Event()
                    return "execute", None
            remaining = deadline - self._clock()
            if remaining <= 0 or not event.wait(remaining):
                return "busy", None

    def complete(self, identity: tuple[str, str, str], response: CachedResponse) -> None:
        with self._lock:
            self._entries[identity] = (self._clock() + self.ttl_seconds, response)
            self._entries.move_to_end(identity)
            self._prune_locked(self._clock())
            event = self._inflight.pop(identity, None)
            if event is not None:
                event.set()

    def abort(self, identity: tuple[str, str, str]) -> None:
        """首请求没形成响应时释放键，让等待者可以重新执行。"""
        with self._lock:
            event = self._inflight.pop(identity, None)
            if event is not None:
                event.set()
