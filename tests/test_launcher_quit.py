"""退出流程（`_quit_steps`）的回归：顺序、单步失败要继续、托管收尾有总预算。

2026-10-31 的事故：托管活着时退出，`_quit_steps` 把托管收尾放在最前面，30 秒硬兜底
被撑爆，用户点了退出等 40 秒还被强杀；而且服务子进程直到硬兜底才被带走（服务日志还在写）。
所以这里既要锁顺序，也要锁「一步炸了继续退」。
"""

from __future__ import annotations

import importlib.util
import json
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

_SPEC = importlib.util.spec_from_file_location(
    "packaging_launcher_quit", Path(__file__).parents[1] / "packaging" / "launcher.py"
)
launcher = importlib.util.module_from_spec(_SPEC)
assert _SPEC.loader is not None
_SPEC.loader.exec_module(launcher)

from noticehub import hosting  # noqa: E402


class QuitStepsOrderTests(unittest.TestCase):
    def _app(self, calls: list[str]) -> SimpleNamespace:
        app = object.__new__(launcher.TrayHost)
        app._log_watchdog = lambda message: calls.append("log:" + message)
        app._stop_watchdog = lambda: calls.append("watchdog")
        app._stop_service_child = lambda: calls.append("service")
        app.icon = SimpleNamespace(stop=lambda: calls.append("icon"))
        app.floatball = SimpleNamespace(stop=lambda: calls.append("floatball"))
        app.settings = SimpleNamespace()
        return app

    def test_quit_stops_service_and_icon_before_hosting_teardown(self):
        calls: list[str] = []
        app = self._app(calls)
        with patch.object(hosting, "hosting_status", return_value={"hosting_active": True}), \
                patch.object(hosting, "stop", side_effect=lambda *a, **k: calls.append("hosting")):
            launcher.TrayHost._quit_steps(app)
        self.assertEqual(calls, ["watchdog", "service", "icon", "floatball", "hosting"])

    def test_quit_skips_hosting_when_not_active(self):
        calls: list[str] = []
        app = self._app(calls)
        with patch.object(hosting, "hosting_status", return_value={"hosting_active": False}), \
                patch.object(hosting, "stop", side_effect=AssertionError("没托管不该停")):
            launcher.TrayHost._quit_steps(app)
        self.assertNotIn("hosting", calls)
        self.assertEqual(calls[:3], ["watchdog", "service", "icon"])

    def test_failed_step_does_not_block_the_rest(self):
        calls: list[str] = []
        app = self._app(calls)

        def boom() -> None:
            calls.append("icon-raise")
            raise RuntimeError("图标线程卡死")

        app.icon = SimpleNamespace(stop=boom)
        with patch.object(hosting, "hosting_status", return_value={"hosting_active": True}), \
                patch.object(hosting, "stop", side_effect=lambda *a, **k: calls.append("hosting")):
            launcher.TrayHost._quit_steps(app)
        # 图标炸了，浮窗与托管收尾照样要走到，并且留一条日志
        self.assertIn("floatball", calls)
        self.assertIn("hosting", calls)
        self.assertTrue(any(item.startswith("log:退出时关托盘图标出错") for item in calls), calls)

    def test_hosting_teardown_gets_exit_budget(self):
        """托管收尾必须带 quitting=True 和 5 秒预算，不许再用「点结束托管」那条慢路径。"""
        app = self._app([])
        seen: dict[str, object] = {}

        def fake_stop(settings, **kwargs):
            seen.update(kwargs)
            return {"ok": True}

        with patch.object(hosting, "hosting_status", return_value={"hosting_active": True}), \
                patch.object(hosting, "stop", side_effect=fake_stop):
            launcher.TrayHost._quit_steps(app)
        self.assertIs(seen.get("quitting"), True)
        self.assertEqual(seen.get("budget"), launcher.QUIT_TEARDOWN_BUDGET_SECONDS)
        self.assertLessEqual(launcher.QUIT_TEARDOWN_BUDGET_SECONDS, 5.0)


class ManualExitFlagTests(unittest.TestCase):
    """「用户主动退出」标记：退出时写、正常启动清、看门狗拉起的不许清。"""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.flag = Path(self.tmp.name) / "manual-exit.flag"
        patcher = patch.dict(os.environ, {"NOTICEHUB_MANUAL_EXIT_FLAG": str(self.flag)})
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_flag_path_honours_override(self):
        self.assertEqual(launcher._manual_exit_flag_path(), self.flag)

    def test_quit_marks_manual_exit_before_teardown(self):
        """托盘点退出 = 明确表示别再拉起：标记要先落盘，写失败也不能拦住退出。"""
        calls: list[str] = []
        app = object.__new__(launcher.TrayHost)
        app.root = Path(self.tmp.name)
        # on_quit 一进门就 self.busy = True，而 busy 是 property，背后读 self._busy。
        # 这里绕过 __init__ 构造实例，必须自己补上 _busy，否则 setter 会 AttributeError。
        app._busy = False
        app._busy_since = 0.0

        real_mark = launcher._mark_manual_exit

        def record_mark(root):
            real_mark(root)
            calls.append("mark")

        flag_path = self.flag

        def record_teardown(host) -> None:
            # 拆服务这一刻，标记必须已经真的在盘上，而不只是「记了一笔」。
            calls.append("teardown")
            self.assertTrue(flag_path.exists(), "拆服务之前标记必须已落盘")

        class InlineThread:
            """把退出线程同步跑完，顺序断言才不会和后台线程抢时间。"""

            def __init__(self, target=None, daemon=None):
                self._target = target

            def start(self) -> None:
                self._target()

        with patch.object(launcher, "_mark_manual_exit", record_mark), \
                patch.object(launcher.TrayHost, "_quit_steps", record_teardown), \
                patch.object(launcher.os, "_exit", lambda code: calls.append("exit%d" % code)), \
                patch.object(launcher.threading, "Thread", InlineThread), \
                patch.object(launcher.threading, "Timer") as timer:
            timer.return_value.start = lambda: None
            launcher.TrayHost.on_quit(app)
        self.assertIn("mark", calls)
        self.assertLess(calls.index("mark"), calls.index("teardown"), calls)

    def test_mark_writes_file_and_clear_removes_it(self):
        root = Path(self.tmp.name)
        launcher._mark_manual_exit(root)
        self.assertTrue(self.flag.exists(), "退出时必须留下标记")
        launcher._clear_manual_exit(root)
        self.assertFalse(self.flag.exists())

    def test_clear_is_silent_when_flag_absent(self):
        root = Path(self.tmp.name)
        launcher._clear_manual_exit(root)  # 不该抛
        self.assertFalse(self.flag.exists())

    def test_from_watchdog_start_does_not_clear_flag(self):
        """看门狗自己拉起的实例不能抹掉标记，否则下一轮又会拉起。

        安装/更新脚本的 ``--quit`` 同理：那是脚本让托盘退出，不是用户改主意。
        """
        exe = "QQ-Notice-Hub.exe"
        self.assertFalse(launcher._should_clear_manual_exit([exe, "--from-watchdog", "--no-browser"]))
        self.assertFalse(launcher._should_clear_manual_exit([exe, "--quit"]))
        self.assertTrue(launcher._should_clear_manual_exit([exe]))
        self.assertTrue(launcher._should_clear_manual_exit([exe, "--no-browser"]))



class HostingStopTests(unittest.TestCase):
    """结束托管 = 停止引擎；不再有「退出电脑版 QQ / 开回 QQ」那套。"""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.settings = SimpleNamespace(data_dir=Path(self.tmp.name))
        self.calls: list[dict] = []

        class Engine:
            def stop(self, settings, fast=False):
                self_calls.append({"fast": fast})
                return {"ok": True, "stopped": [], "already_stopped": True, "error": None}

        self_calls = self.calls
        self.engine = Engine()

    def test_quitting_uses_the_fast_path(self):
        with patch.object(hosting, "_snowluma", return_value=self.engine):
            hosting.stop(self.settings, quitting=True, budget=5.0)
        self.assertEqual(self.calls, [{"fast": True}])

    def test_normal_stop_uses_the_accurate_path(self):
        with patch.object(hosting, "_snowluma", return_value=self.engine):
            hosting.stop(self.settings)
        self.assertEqual(self.calls, [{"fast": False}])

    def test_stop_failure_is_surfaced_and_state_is_cleared(self):
        class Failing:
            def stop(self, settings, fast=False):
                return {"ok": False, "stopped": [11], "already_stopped": False, "error": "没停干净：进程 11 还在"}

        with patch.object(hosting, "_snowluma", return_value=Failing()):
            result = hosting.stop(self.settings)
        self.assertFalse(result["ok"])
        self.assertIn("11", result["error"])
        state = json.loads((Path(self.tmp.name) / "hosting.json").read_text(encoding="utf-8"))
        self.assertFalse(state["active"])


if __name__ == "__main__":
    unittest.main()
