"""一键接入电脑微信：后台提取密钥 + 两个 HTTP 接口。

锁的行为：提取成功才写 .env 并开启微信；任何一步失败都把原因、下一步和分类带回页面；
密钥原文绝不出现在快照或 HTTP 响应里；同一时刻只跑一个后台任务。
"""

from __future__ import annotations

import json
import os
import tempfile
import threading
import time
import types
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest import mock

from noticehub import webapp
from noticehub.application import wechat_connect
from noticehub.application.wechat_connect import WechatConnectRunner
from noticehub.config import Settings
from noticehub.store import Store
from noticehub.webapp import TaskWebServer
from noticehub.wechat_receiver import WechatScanError, scan_error_hint


class _FakeServer:
    def __init__(self, settings: Settings, reload_error: Exception | None = None) -> None:
        self.settings = settings
        self.reloads = 0
        self.reload_error = reload_error

    def reload_wechat(self) -> None:
        self.reloads += 1
        if self.reload_error is not None:
            raise self.reload_error


def _simulate_windows(case: unittest.TestCase) -> None:
    """一键接入只在 Windows 上生效；非 Windows runner 模拟 Windows 分支，拒绝路径由专门用例覆盖。"""
    patcher = mock.patch.object(
        wechat_connect, "os", types.SimpleNamespace(name="nt", environ=os.environ)
    )
    patcher.start()
    case.addCleanup(patcher.stop)


class _RunnerCase(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.env_path = self.root / ".env"
        self.env_path.write_text(
            "# 用户备注\nNOTICEHUB_WEB_PORT=8766\nNOTICEHUB_WECHAT_ENABLED=0\n",
            encoding="utf-8",
        )
        self.settings = Settings(
            web_host="127.0.0.1",
            web_port=8766,
            web_token="secret",
            data_dir=self.root / "data",
            env_file=self.env_path,
            wechat_enabled=False,
            wechat_key="",
        )
        self.server = _FakeServer(self.settings)
        self.storage = self.root / "xwechat_files" / "wxid_abc" / "db_storage"
        self.storage.mkdir(parents=True)
        self.key = bytes(range(32))
        self.key_hex = self.key.hex()
        env_patcher = mock.patch.dict(os.environ, {}, clear=False)
        env_patcher.start()
        self.addCleanup(env_patcher.stop)
        _simulate_windows(self)
        logger_patcher = mock.patch.object(wechat_connect, "LOGGER", mock.Mock())
        logger_patcher.start()
        self.addCleanup(logger_patcher.stop)
        self.clear_cache = self._patch("clear_storage_cache", return_value=None)
        self.locate = self._patch("locate_storage", return_value=self.storage)
        self.find_pids = self._patch("find_pids", return_value=[4321])
        self.resolve = self._patch("resolve_key", return_value=self.key)
        self._patch("storage_unavailable_hint", return_value="")
        self._patch("last_key_failure", return_value={})

    def _patch(self, name: str, **kwargs: object) -> mock.MagicMock:
        patcher = mock.patch.object(wechat_connect, name, **kwargs)
        mocked = patcher.start()
        self.addCleanup(patcher.stop)
        return mocked

    def _run(self) -> tuple[dict, WechatConnectRunner]:
        runner = WechatConnectRunner(self.server)
        runner.start()
        return runner.wait(5), runner

    def _env_text(self) -> str:
        return self.env_path.read_text(encoding="utf-8")


class WechatConnectSuccessTests(_RunnerCase):
    def test_success_writes_key_enables_wechat_and_reloads_reader(self) -> None:
        snap, runner = self._run()
        self.assertEqual(snap["state"], "succeeded")
        self.assertTrue(snap["key_saved"])
        self.assertEqual(snap["error"], "")
        self.assertEqual(snap["error_category"], "")
        text = self._env_text()
        self.assertIn("NOTICEHUB_WECHAT_KEY=" + self.key_hex, text)
        self.assertIn("NOTICEHUB_WECHAT_ENABLED=1", text)
        self.assertNotIn("NOTICEHUB_WECHAT_ENABLED=0", text)
        self.assertIn("NOTICEHUB_WEB_PORT=8766", text)
        self.assertIn("# 用户备注", text)
        self.assertTrue(any(p.name.startswith(".env.bak-") for p in self.root.iterdir()), "改 .env 前要先备份")
        self.assertEqual(self.settings.wechat_key, self.key_hex)
        self.assertTrue(self.settings.wechat_enabled)
        self.assertEqual(self.server.reloads, 1)
        self.assertEqual(os.environ.get("NOTICEHUB_WECHAT_KEY"), self.key_hex)
        self.assertEqual(os.environ.get("NOTICEHUB_WECHAT_ENABLED"), "1")
        self.clear_cache.assert_called_once()
        self.assertEqual(self.locate.call_args.args[0], None)
        self.find_pids.assert_called_once()
        # 密钥原文不能进快照（接口就是把它原样交给页面的）。
        self.assertNotIn(self.key_hex, json.dumps(snap, ensure_ascii=False))
        self.assertNotIn(self.key_hex, repr(snap))
        self.assertEqual(
            set(snap),
            {"state", "stage", "detail", "error", "hint", "error_category", "key_saved", "started_at", "finished_at"},
        )

    def test_resolve_key_is_called_for_scan_with_progress_and_configured_dir(self) -> None:
        self.settings.wechat_dir = str(self.root / "xwechat_files")
        seen: dict[str, object] = {}

        def fake_resolve(storage, **kwargs):
            seen["storage"] = storage
            seen["kwargs"] = kwargs
            progress = kwargs.get("progress")
            self.assertTrue(callable(progress), "必须把进度回调交给提取流程")
            progress("扫描微信进程内存 1/2，已读 12 MB")
            seen["during"] = runner.snapshot()
            return self.key

        self.resolve.side_effect = fake_resolve
        runner = WechatConnectRunner(self.server)
        runner.start()
        snap = runner.wait(5)
        self.assertEqual(snap["state"], "succeeded")
        self.assertEqual(seen["storage"], self.storage)
        self.assertEqual(self.locate.call_args.args[0], self.settings.wechat_dir)
        self.assertTrue(seen["kwargs"]["allow_scan_with_manual"])
        during = seen["during"]
        self.assertEqual(during["state"], "running")
        self.assertEqual(during["stage"], "正在扫描微信进程内存…")
        self.assertIn("已读 12 MB", during["detail"])

    def test_repeated_connect_keeps_single_key_line_and_overwrites_value(self) -> None:
        self.env_path.write_text(
            "NOTICEHUB_WEB_PORT=8766\nNOTICEHUB_WECHAT_KEY=%s\nNOTICEHUB_WECHAT_KEY=%s\n" % ("a" * 64, "b" * 64),
            encoding="utf-8",
        )
        snap, runner = self._run()
        self.assertEqual(snap["state"], "succeeded")
        text = self._env_text()
        self.assertEqual(text.count("NOTICEHUB_WECHAT_KEY="), 1)
        self.assertIn("NOTICEHUB_WECHAT_KEY=" + self.key_hex, text)
        # 接入完成后再点一次「重新接入」：重新开一轮，不是直接回放上一轮结果。
        self.resolve.return_value = bytes([9]) * 32
        second = runner.start()
        self.assertFalse(second.get("already_running", False))
        final = runner.wait(5)
        self.assertEqual(final["state"], "succeeded")
        self.assertEqual(self.resolve.call_count, 2)
        self.assertIn("NOTICEHUB_WECHAT_KEY=" + (bytes([9]) * 32).hex(), self._env_text())

    def test_reload_failure_does_not_turn_saved_key_into_failed_connect(self) -> None:
        self.server.reload_error = RuntimeError("reader restart failed")
        snap, _runner = self._run()
        self.assertEqual(snap["state"], "succeeded")
        self.assertTrue(snap["key_saved"])
        self.assertTrue(self.settings.wechat_enabled)
        self.assertIn("NOTICEHUB_WECHAT_KEY=" + self.key_hex, self._env_text())

    def test_server_without_reload_hook_still_succeeds(self) -> None:
        class _BareServer:
            settings = self.settings

        runner = WechatConnectRunner(_BareServer())
        runner.start()
        snap = runner.wait(5)
        self.assertEqual(snap["state"], "succeeded")
        self.assertEqual(self.settings.wechat_key, self.key_hex)


class WechatConnectSingleFlightTests(_RunnerCase):
    def test_second_start_while_running_is_rejected_without_starting_another_scan(self) -> None:
        entered = threading.Event()
        release = threading.Event()

        def slow_resolve(*_args, **_kwargs):
            entered.set()
            release.wait(5)
            return self.key

        self.resolve.side_effect = slow_resolve
        runner = WechatConnectRunner(self.server)
        first = runner.start()
        self.assertTrue(entered.wait(3), "后台任务没有开始扫描")
        try:
            second = runner.start()
            self.assertTrue(second.get("already_running"))
            self.assertEqual(second["state"], "running")
            self.assertEqual(second["started_at"], first["started_at"])
            self.assertEqual(self.resolve.call_count, 1)
        finally:
            release.set()
        snap = runner.wait(5)
        self.assertEqual(snap["state"], "succeeded")
        self.assertEqual(self.resolve.call_count, 1)


class WechatConnectFailureTests(_RunnerCase):
    def test_missing_env_file_fails_fast_before_any_scan(self) -> None:
        self.settings.env_file = None
        snap, _runner = self._run()
        self.assertEqual(snap["state"], "failed")
        self.assertEqual(snap["error_category"], "env_write_failed")
        self.assertIn("找不到 .env 文件路径", snap["error"])
        self.assertEqual(snap["hint"], "确认小诺安装目录里的 .env 可写，再重试。")
        self.locate.assert_not_called()
        self.resolve.assert_not_called()
        self.assertEqual(self.server.reloads, 0)

    def test_storage_missing_reports_dir_hint_and_touches_nothing(self) -> None:
        self.locate.return_value = None
        self._patch("storage_unavailable_hint", return_value="没找到微信数据目录（已试过 A、B）")
        before = self._env_text()
        snap, _runner = self._run()
        self.assertEqual(snap["state"], "failed")
        self.assertEqual(snap["error_category"], "storage_missing")
        self.assertIn("没有找到微信本地数据目录", snap["error"])
        self.assertEqual(snap["hint"], "没找到微信数据目录（已试过 A、B）")
        self.find_pids.assert_not_called()
        self.resolve.assert_not_called()
        self.assertEqual(self._env_text(), before)
        self.assertEqual(self.settings.wechat_key, "")
        self.assertFalse(self.settings.wechat_enabled)
        self.assertEqual(self.server.reloads, 0)

    def test_wechat_not_running_reports_reason_and_next_step(self) -> None:
        reason = "检测到的是 WeChat.exe（微信 3.x），本功能只支持微信 4.0（Weixin.exe）：请升级到微信 4.x 后重试"
        self.find_pids.side_effect = RuntimeError(reason)
        before = self._env_text()
        snap, _runner = self._run()
        self.assertEqual(snap["state"], "failed")
        self.assertEqual(snap["error_category"], "not_logged_in")
        self.assertEqual(snap["error"], reason)
        self.assertIn("打开并登录微信", snap["hint"])
        self.assertIn("一键接入电脑微信", snap["hint"])
        self.resolve.assert_not_called()
        self.assertEqual(self._env_text(), before)
        self.assertEqual(self.server.reloads, 0)

    def test_scan_error_category_is_preserved_and_mapped_to_hint(self) -> None:
        self.resolve.side_effect = WechatScanError("扫到 2 个候选密钥，但都解不开 message_0.db", "candidates_unmatched")
        before = self._env_text()
        snap, _runner = self._run()
        self.assertEqual(snap["state"], "failed")
        self.assertEqual(snap["error_category"], "candidates_unmatched")
        self.assertEqual(snap["error"], "扫到 2 个候选密钥，但都解不开 message_0.db")
        self.assertEqual(snap["hint"], scan_error_hint("candidates_unmatched"))
        self.assertIn("微信数据库密钥", snap["hint"])
        self.assertEqual(self._env_text(), before)
        self.assertEqual(self.server.reloads, 0)

    def test_no_key_falls_back_to_last_failure_reason_and_hint(self) -> None:
        self.resolve.return_value = None
        reason = "扫完微信进程内存没有找到任何候选密钥：微信可能刚启动、还没写库"
        self._patch("last_key_failure", return_value={"message": reason, "category": "no_candidates"})
        before = self._env_text()
        snap, _runner = self._run()
        self.assertEqual(snap["state"], "failed")
        self.assertEqual(snap["error_category"], "no_candidates")
        self.assertIn(reason, snap["error"])
        self.assertEqual(snap["hint"], scan_error_hint("no_candidates"))
        self.assertIn("别关微信", snap["hint"])
        self.assertEqual(self._env_text(), before)
        self.assertEqual(self.settings.wechat_key, "")

    def test_bad_manual_key_says_which_step_and_how_to_fix(self) -> None:
        message = "NOTICEHUB_WECHAT_KEY 填的密钥解不开当前微信数据库：确认它是这台机器上当前登录账号的 32 字节 raw key"
        self.resolve.side_effect = ValueError(message)
        before = self._env_text()
        snap, _runner = self._run()
        self.assertEqual(snap["state"], "failed")
        self.assertEqual(snap["error_category"], "bad_manual_key")
        self.assertEqual(snap["error"], message)
        self.assertIn("清空", snap["hint"])
        self.assertIn("旧密钥", snap["hint"])
        self.assertEqual(self._env_text(), before)

    def test_wrong_key_length_is_not_written(self) -> None:
        self.resolve.return_value = b"\x01\x02"
        before = self._env_text()
        snap, _runner = self._run()
        self.assertEqual(snap["state"], "failed")
        self.assertIn("32 字节", snap["error"])
        self.assertEqual(self._env_text(), before)
        self.assertEqual(self.settings.wechat_key, "")
        self.assertEqual(self.server.reloads, 0)

    def test_env_write_failure_keeps_state_unsaved(self) -> None:
        self._patch("_upsert_env_key", side_effect=OSError("磁盘只读"))
        before = self._env_text()
        snap, _runner = self._run()
        self.assertEqual(snap["state"], "failed")
        self.assertEqual(snap["error_category"], "env_write_failed")
        self.assertIn("磁盘只读", snap["error"])
        self.assertIn(".env 可写", snap["hint"])
        self.assertEqual(self._env_text(), before)
        self.assertEqual(self.settings.wechat_key, "")
        self.assertEqual(self.server.reloads, 0)

    def test_enable_flag_write_failure_is_not_reported_as_success(self) -> None:
        failure = {"ok": False, "updated": [], "added": [], "error": "磁盘只读"}
        self._patch("update_env_file", return_value=failure)
        snap, _runner = self._run()
        self.assertEqual(snap["state"], "failed")
        self.assertEqual(snap["error_category"], "env_write_failed")
        self.assertIn("磁盘只读", snap["error"])
        self.assertEqual(self.settings.wechat_key, "")
        self.assertFalse(self.settings.wechat_enabled)
        self.assertEqual(self.server.reloads, 0)

    def test_unexpected_exception_becomes_readable_failure_not_stuck_running(self) -> None:
        self.resolve.side_effect = RuntimeError("boom")
        snap, _runner = self._run()
        self.assertEqual(snap["state"], "failed")
        self.assertEqual(snap["error_category"], "other")
        self.assertTrue(snap["error"].startswith("接入出错：boom"))
        self.assertIn("反馈给开发者", snap["hint"])
        self.assertFalse(snap["key_saved"])
        self.assertEqual(self.server.reloads, 0)

    def test_non_windows_reports_unsupported_with_hint(self) -> None:
        patcher = mock.patch.object(wechat_connect, "os", types.SimpleNamespace(name="posix"))
        patcher.start()
        self.addCleanup(patcher.stop)
        snap, _runner = self._run()
        self.assertEqual(snap["state"], "failed")
        self.assertEqual(snap["error_category"], "unsupported")
        self.assertIn("Windows", snap["error"])
        self.assertIn("Windows", snap["hint"])
        self.locate.assert_not_called()
        self.resolve.assert_not_called()

    def test_start_failure_when_thread_cannot_start_is_reported(self) -> None:
        runner = WechatConnectRunner(self.server)
        with mock.patch.object(wechat_connect.threading, "Thread", side_effect=RuntimeError("can't start new thread")):
            job = runner.start()
        self.assertEqual(job["state"], "failed")
        self.assertIn("没能启动接入任务", job["error"])
        self.assertIn("重启小诺", job["hint"])
        self.assertEqual(runner.wait(1)["state"], "failed")


class WechatConnectHttpTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.env_path = self.root / ".env"
        self.env_path.write_text("NOTICEHUB_WEB_PORT=8766\nNOTICEHUB_WECHAT_ENABLED=0\n", encoding="utf-8")
        self.settings = Settings(
            web_host="127.0.0.1",
            web_port=0,
            web_token="secret",
            data_dir=self.root / "data",
            env_file=self.env_path,
            wechat_enabled=False,
            wechat_key="",
        )
        self.store = Store(self.root / "connect.sqlite3")
        self.server = TaskWebServer(self.settings, self.store)
        self.assertTrue(self.server.start())
        self.addCleanup(self.server.stop)
        assert self.server.server is not None
        self.base = "http://127.0.0.1:%d" % self.server.server.server_address[1]
        env_patcher = mock.patch.dict(os.environ, {}, clear=False)
        env_patcher.start()
        self.addCleanup(env_patcher.stop)
        _simulate_windows(self)
        logger_patcher = mock.patch.object(wechat_connect, "LOGGER", mock.Mock())
        logger_patcher.start()
        self.addCleanup(logger_patcher.stop)
        self.storage = self.root / "xwechat_files" / "wxid_abc" / "db_storage"
        self.storage.mkdir(parents=True)
        self.key = bytes(range(32))
        self.key_hex = self.key.hex()

    def _http(self):
        return self.server.server

    def _request(self, method: str, path: str, payload: dict | None = None, token: str | None = "secret") -> tuple[int, str]:
        headers = {"X-Token": token} if token else {}
        data = None
        if method == "POST":
            data = json.dumps(payload if payload is not None else {}).encode("utf-8")
            headers["Content-Type"] = "application/json"
        request = urllib.request.Request(self.base + path, data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(request, timeout=10) as response:
                return response.status, response.read().decode("utf-8")
        except urllib.error.HTTPError as error:
            try:
                return error.code, error.read().decode("utf-8")
            finally:
                error.close()

    def test_routes_require_token(self) -> None:
        status, _body = self._request("GET", "/api/wechat/connect/status", token=None)
        self.assertEqual(status, 401)
        status, _body = self._request("POST", "/api/wechat/connect", token=None)
        self.assertEqual(status, 401)

    def test_idle_status_shape(self) -> None:
        status, raw = self._request("GET", "/api/wechat/connect/status")
        self.assertEqual(status, 200)
        body = json.loads(raw)
        self.assertTrue(body["ok"])
        self.assertEqual(body["job"]["state"], "idle")
        self.assertFalse(body["job"]["key_saved"])
        self.assertNotIn("key", body["job"])

    def test_connect_runs_in_background_and_status_reports_success_without_key(self) -> None:
        patchers = [
            mock.patch.object(wechat_connect, "clear_storage_cache", return_value=None),
            mock.patch.object(wechat_connect, "locate_storage", return_value=self.storage),
            mock.patch.object(wechat_connect, "find_pids", return_value=[4321]),
            mock.patch.object(wechat_connect, "resolve_key", return_value=self.key),
            mock.patch.object(wechat_connect, "storage_unavailable_hint", return_value=""),
        ]
        for patcher in patchers:
            patcher.start()
            self.addCleanup(patcher.stop)

        status, raw_post = self._request("POST", "/api/wechat/connect", payload={})
        self.assertEqual(status, 200)
        posted = json.loads(raw_post)
        self.assertTrue(posted["ok"])
        self.assertTrue(posted["started"])
        self.assertFalse(posted["already_running"])
        self.assertIn(posted["job"]["state"], ("running", "succeeded"))
        self.assertNotIn("already_running", posted["job"])

        bodies = [raw_post]
        deadline = time.monotonic() + 5
        job: dict = {}
        while time.monotonic() < deadline:
            _status, raw_get = self._request("GET", "/api/wechat/connect/status")
            bodies.append(raw_get)
            job = json.loads(raw_get)["job"]
            if job["state"] in ("succeeded", "failed"):
                break
            time.sleep(0.05)
        self.assertEqual(job["state"], "succeeded", "job=%r" % (job,))
        self.assertTrue(job["key_saved"])
        self.assertEqual(self.settings.wechat_key, self.key_hex)
        self.assertTrue(self.settings.wechat_enabled)
        env_text = self.env_path.read_text(encoding="utf-8")
        self.assertIn("NOTICEHUB_WECHAT_KEY=" + self.key_hex, env_text)
        self.assertIn("NOTICEHUB_WECHAT_ENABLED=1", env_text)
        self.assertNotIn("NOTICEHUB_WECHAT_ENABLED=0", env_text)
        for raw in bodies:
            self.assertNotIn(self.key_hex, raw, "密钥原文不能出现在任何接口响应里")

    def test_connect_reports_already_running(self) -> None:
        job = {
            "state": "running", "stage": "正在扫描微信进程内存…", "detail": "", "error": "",
            "hint": "", "error_category": "", "started_at": "2026-12-21 10:00:00", "finished_at": "",
            "key_saved": False,
        }

        class _FakeRunner:
            calls = 0

            def snapshot(self) -> dict:
                return dict(job)

            def start(self) -> dict:
                type(self).calls += 1
                return {**job, "already_running": True}

        self._http().wechat_connect_runner = _FakeRunner()
        status, raw = self._request("POST", "/api/wechat/connect", payload={})
        self.assertEqual(status, 200)
        body = json.loads(raw)
        self.assertTrue(body["ok"])
        self.assertFalse(body["started"])
        self.assertTrue(body["already_running"])
        self.assertEqual(body["job"]["state"], "running")
        self.assertNotIn("already_running", body["job"])
        self.assertEqual(_FakeRunner.calls, 1)

    def test_connect_reports_start_failure(self) -> None:
        class _BoomRunner:
            def snapshot(self) -> dict:
                return {"state": "failed", "stage": "", "detail": "", "error": "", "hint": "",
                        "error_category": "", "started_at": "", "finished_at": "", "key_saved": False}

            def start(self) -> dict:
                raise RuntimeError("can't start new thread")

        self._http().wechat_connect_runner = _BoomRunner()
        status, raw = self._request("POST", "/api/wechat/connect", payload={})
        self.assertEqual(status, 200)
        body = json.loads(raw)
        self.assertFalse(body["ok"])
        self.assertIn("接入任务没有启动：", body["error"])
        self.assertIn("can't start new thread", body["error"])
        self.assertEqual(body["job"]["state"], "failed")

    def test_missing_runner_degrades_with_readable_error(self) -> None:
        self._http().wechat_connect_runner = None
        status, raw = self._request("GET", "/api/wechat/connect/status")
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(raw), {"ok": False, "error": "一键接入暂不可用", "job": None})
        status, raw = self._request("POST", "/api/wechat/connect", payload={})
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(raw), {"ok": False, "error": "一键接入暂不可用"})


if __name__ == "__main__":
    unittest.main()
