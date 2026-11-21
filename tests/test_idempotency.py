from __future__ import annotations

import threading
import time
import unittest

from noticehub.idempotency import CachedResponse, IdempotencyRegistry


def _response(text: bytes = b"ok") -> CachedResponse:
    return CachedResponse(200, text, "application/json", "no-store", ())


class IdempotencyRegistryTests(unittest.TestCase):
    def test_completed_request_replays_without_new_execution(self) -> None:
        registry = IdempotencyRegistry()
        identity = ("127.0.0.1", "/api/write", "request-123")
        self.assertEqual(registry.claim(identity, wait_seconds=0), ("execute", None))
        response = _response()
        registry.complete(identity, response)
        self.assertEqual(registry.claim(identity, wait_seconds=0), ("replay", response))

    def test_concurrent_duplicate_waits_for_first_response(self) -> None:
        registry = IdempotencyRegistry()
        identity = ("127.0.0.1", "/api/write", "request-456")
        self.assertEqual(registry.claim(identity, wait_seconds=0), ("execute", None))
        observed: list[tuple[str, CachedResponse | None]] = []
        waiter = threading.Thread(
            target=lambda: observed.append(registry.claim(identity, wait_seconds=2)),
            daemon=True,
        )
        waiter.start()
        time.sleep(0.05)
        self.assertTrue(waiter.is_alive(), "重复请求应该等待首请求，不能并行执行副作用")
        response = _response(b"first")
        registry.complete(identity, response)
        waiter.join(1)
        self.assertEqual(observed, [("replay", response)])

    def test_aborted_owner_releases_key_for_waiter(self) -> None:
        registry = IdempotencyRegistry()
        identity = ("127.0.0.1", "/api/write", "request-789")
        self.assertEqual(registry.claim(identity, wait_seconds=0), ("execute", None))
        observed: list[tuple[str, CachedResponse | None]] = []
        waiter = threading.Thread(
            target=lambda: observed.append(registry.claim(identity, wait_seconds=2)),
            daemon=True,
        )
        waiter.start()
        time.sleep(0.05)
        registry.abort(identity)
        waiter.join(1)
        self.assertEqual(observed, [("execute", None)])

    def test_expired_and_over_capacity_entries_are_not_replayed(self) -> None:
        now = [10.0]
        registry = IdempotencyRegistry(
            ttl_seconds=1,
            max_entries=1,
            clock=lambda: now[0],
        )
        first = ("127.0.0.1", "/api/write", "request-first")
        second = ("127.0.0.1", "/api/write", "request-second")
        registry.claim(first, wait_seconds=0)
        registry.complete(first, _response(b"first"))
        registry.claim(second, wait_seconds=0)
        registry.complete(second, _response(b"second"))
        self.assertEqual(registry.claim(first, wait_seconds=0), ("execute", None))
        registry.abort(first)
        now[0] += 2
        self.assertEqual(registry.claim(second, wait_seconds=0), ("execute", None))


if __name__ == "__main__":
    unittest.main()
