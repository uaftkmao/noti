import json
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

from noticehub import snowluma_admin as sa
from noticehub.config import Settings


def make_settings(root: Path) -> Settings:
    return Settings(
        web_host="127.0.0.1",
        web_port=0,
        group_whitelist=("g1",),
        data_dir=root / "data",
        log_dir=root / "logs",
        snowluma_api_url="http://127.0.0.1:3000",
        snowluma_api_token="secret-token",
        snowluma_webui_port=5099,
    )


def make_package(path: Path, *, version: str = "2.4.2", entry: bool = True, extra: dict | None = None) -> Path:
    with zipfile.ZipFile(path, "w") as archive:
        if entry:
            archive.writestr("index.mjs", "console.log('engine');\n")
        if version:
            archive.writestr("release.json", json.dumps({"version": version}))
        for name, data in (extra or {}).items():
            archive.writestr(name, data)
    return path


class InstallTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.settings = make_settings(self.root)

    def test_install_local_package_extracts_and_reports_version(self) -> None:
        package = make_package(self.root / "engine.zip")
        result = sa.install(self.settings, package=package)
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["version"], "2.4.2")
        self.assertTrue(sa.installed(self.settings))
        self.assertEqual(sa.version(self.settings), "2.4.2")

    def test_install_rejects_package_without_entry(self) -> None:
        package = make_package(self.root / "bad.zip", entry=False)
        result = sa.install(self.settings, package=package)
        self.assertFalse(result["ok"])
        self.assertIn("index.mjs", result["error"])

    def test_install_rejects_package_without_version(self) -> None:
        package = make_package(self.root / "noversion.zip", version="")
        result = sa.install(self.settings, package=package)
        self.assertFalse(result["ok"])
        self.assertIn("版本号", result["error"])

    def test_install_rejects_zip_slip(self) -> None:
        package = make_package(self.root / "slip.zip", extra={"../escaped.txt": "x"})
        result = sa.install(self.settings, package=package)
        self.assertFalse(result["ok"])
        self.assertIn("越界路径", result["error"])
        self.assertFalse((self.root / "escaped.txt").exists())

    def test_install_without_any_package_explains_the_fix(self) -> None:
        with mock.patch.object(sa, "_iter_package_candidates", return_value=iter(())):
            result = sa.install(self.settings)
        self.assertFalse(result["ok"])
        self.assertIn("NOTICEHUB_SNOWLUMA_PACKAGE", result["error"])

    def test_reinstall_replaces_the_old_directory(self) -> None:
        first = make_package(self.root / "a.zip", version="1.0.0")
        self.assertTrue(sa.install(self.settings, package=first)["ok"])
        second = make_package(self.root / "b.zip", version="2.0.0")
        result = sa.install(self.settings, package=second)
        self.assertTrue(result["ok"], result)
        self.assertEqual(sa.version(self.settings), "2.0.0")
        leftovers = [p.name for p in sa.engine_dir(self.settings).parent.iterdir()
                     if ".old-" in p.name]
        self.assertEqual(leftovers, [], "旧目录应被删掉")

    def test_install_uses_package_beside_the_executable(self) -> None:
        """打包版把安装包放在 exe 旁边的 engine-package 目录，不走环境变量。"""
        package_dir = self.root / "engine-package"
        package_dir.mkdir()
        package = make_package(package_dir / "SnowLuma-win-x64.zip")
        with mock.patch.object(sa, "BUNDLED_PACKAGE", self.root / "missing.zip"), \
                mock.patch.object(sa.sys, "executable", str(self.root / "QQ-Notice-Hub.exe")):
            result = sa.install(self.settings)
        self.assertTrue(result["ok"], result)
        self.assertEqual(sa.version(self.settings), "2.4.2")
        self.assertTrue(package.is_file())

    def test_bundled_install_runs_on_first_start_and_is_idempotent(self) -> None:
        """安装包随程序附带时，首次启动直接装好；第二次不再重装。"""
        package = make_package(self.root / "bundled.zip")
        with mock.patch.object(sa, "BUNDLED_PACKAGE", package):
            first = sa.install_bundled_if_missing(self.settings)
            second = sa.install_bundled_if_missing(self.settings)
        self.assertTrue(first["ok"], first)
        self.assertFalse(first.get("already"))
        self.assertTrue(first.get("config_ok"), first)
        self.assertTrue(second["ok"])
        self.assertTrue(second["already"])
        self.assertTrue((sa.config_dir(self.settings) / "onebot.json").is_file())

    def test_bundled_install_reports_missing_package_without_touching_install(self) -> None:
        with mock.patch.object(sa, "BUNDLED_PACKAGE", self.root / "missing.zip"), \
                mock.patch.object(sa.sys, "executable", str(self.root / "QQ-Notice-Hub.exe")):
            result = sa.install_bundled_if_missing(self.settings)
        self.assertFalse(result["ok"])
        self.assertIn("随程序附带", result["error"])
        self.assertFalse(sa.installed(self.settings))

    def test_ensure_config_writes_http_server_and_client_with_shared_token(self) -> None:
        package = make_package(self.root / "engine.zip")
        self.assertTrue(sa.install(self.settings, package=package)["ok"])
        result = sa.ensure_config(self.settings)
        self.assertTrue(result["ok"], result)
        runtime = json.loads((sa.config_dir(self.settings) / "runtime.json").read_text(encoding="utf-8"))
        self.assertEqual(runtime["webuiPort"], 5099)
        self.assertEqual(runtime["webuiHost"], "127.0.0.1")
        self.assertTrue(runtime["hookAutoLoad"])
        onebot = json.loads((sa.config_dir(self.settings) / "onebot.json").read_text(encoding="utf-8"))
        server = onebot["networks"]["httpServers"][0]
        client = onebot["networks"]["httpClients"][0]
        self.assertEqual(server["port"], 3000)
        self.assertEqual(server["accessToken"], "secret-token")
        self.assertEqual(client["url"], "http://127.0.0.1:8765/onebot/event")
        self.assertEqual(client["accessToken"], "secret-token")


class StatusTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.settings = make_settings(self.root)

    def _status(self, **patches) -> dict:
        base = {"running_pids": [], "_port_open": False, "probe_api": False, "api_call": {}}
        base.update(patches)
        with mock.patch.object(sa, "running_pids", return_value=base["running_pids"]), \
             mock.patch.object(sa, "_port_open", return_value=base["_port_open"]), \
             mock.patch.object(sa, "probe_api", return_value=base["probe_api"]), \
             mock.patch.object(sa, "api_call", return_value=base["api_call"]), \
             mock.patch.object(sa.qq_client, "find_qq_exe", return_value=None), \
             mock.patch.object(sa.qq_client, "named_pids", return_value=[]):
            return sa.status(self.settings)

    def test_not_installed(self) -> None:
        self.assertEqual(self._status()["phase"], "not_installed")

    def test_stopped(self) -> None:
        (self.settings.data_dir / "engine" / "snowluma").mkdir(parents=True)
        (sa.entry_path(self.settings)).write_text("x", encoding="utf-8")
        self.assertEqual(self._status()["phase"], "stopped")

    def test_starting_when_process_but_port_closed(self) -> None:
        (self.settings.data_dir / "engine" / "snowluma").mkdir(parents=True)
        sa.entry_path(self.settings).write_text("x", encoding="utf-8")
        self.assertEqual(self._status(running_pids=[1])["phase"], "starting")

    def test_waiting_qq_when_port_open_but_not_logged_in(self) -> None:
        (self.settings.data_dir / "engine" / "snowluma").mkdir(parents=True)
        sa.entry_path(self.settings).write_text("x", encoding="utf-8")
        status = self._status(running_pids=[1], _port_open=True, probe_api=True,
                              api_call={"ok": True, "data": {"user_id": 0}})
        self.assertEqual(status["phase"], "waiting_qq")

    def test_online_carries_account(self) -> None:
        (self.settings.data_dir / "engine" / "snowluma").mkdir(parents=True)
        sa.entry_path(self.settings).write_text("x", encoding="utf-8")
        status = self._status(running_pids=[1], _port_open=True, probe_api=True,
                              api_call={"ok": True, "data": {"user_id": 10001, "nickname": "me"}})
        self.assertEqual(status["phase"], "online")
        self.assertTrue(status["online"])
        self.assertEqual(status["uin"], "10001")
        self.assertEqual(status["nickname"], "me")


class LifecycleTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.settings = make_settings(self.root)
        package = make_package(self.root / "engine.zip")
        self.assertTrue(sa.install(self.settings, package=package)["ok"])
        (sa.engine_dir(self.settings) / "node.exe").write_bytes(b"stub")

    class _Proc:
        pid = 4321

        def __init__(self, exit_code=None):
            self._exit = exit_code

        def poll(self):
            return self._exit

    def test_launch_succeeds_only_when_port_answers(self) -> None:
        with mock.patch.object(sa, "is_running", return_value=False), \
             mock.patch.object(sa, "ensure_config", return_value={"ok": True}), \
             mock.patch.object(sa.subprocess, "Popen", return_value=self._Proc()), \
             mock.patch.object(sa, "_port_open", side_effect=[False, True]), \
             mock.patch.object(sa, "probe_api", return_value=False), \
             mock.patch.object(sa.time, "sleep"):
            result = sa.launch(self.settings, wait_seconds=2)
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["pid"], 4321)
        self.assertTrue(result["engine_up"])
        self.assertTrue(result["waiting_for_login"])

    def test_launch_waits_out_a_dying_previous_process(self) -> None:
        """重启时旧进程还没退干净：要等它退出后正常拉起，不能报「已在跑」。"""
        with mock.patch.object(sa, "is_running", return_value=True), \
             mock.patch.object(sa, "running_pids", side_effect=[[111], [], []]), \
             mock.patch.object(sa, "ensure_config", return_value={"ok": True}), \
             mock.patch.object(sa.subprocess, "Popen", return_value=self._Proc()), \
             mock.patch.object(sa, "_port_open", side_effect=[False, False, True]), \
             mock.patch.object(sa, "probe_api", return_value=False), \
             mock.patch.object(sa.time, "sleep"):
            result = sa.launch(self.settings, wait_seconds=2)
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["pid"], 4321)

    def test_launch_reports_immediate_exit(self) -> None:
        with mock.patch.object(sa, "is_running", return_value=False), \
             mock.patch.object(sa, "ensure_config", return_value={"ok": True}), \
             mock.patch.object(sa.subprocess, "Popen", return_value=self._Proc(exit_code=1)), \
             mock.patch.object(sa, "_tail", return_value="boom"):
            result = sa.launch(self.settings, wait_seconds=2)
        self.assertFalse(result["ok"])
        self.assertIn("立刻退出", result["error"])
        self.assertIn("boom", result["error"])

    def test_stop_refuses_to_claim_success_while_pids_remain(self) -> None:
        with mock.patch.object(sa, "running_pids", return_value=[11]), \
             mock.patch.object(sa.qq_client, "kill_pids"), \
             mock.patch.object(sa.time, "sleep"):
            result = sa.stop(self.settings)
        self.assertFalse(result["ok"])
        self.assertIn("11", result["error"])

    def test_stop_retries_kill_when_child_process_lags(self) -> None:
        """父进程退了、注入子进程还在：要再杀一次并等到真的消失。"""
        calls = {"n": 0}

        def fake_running_pids(settings):
            calls["n"] += 1
            return [11] if calls["n"] <= 11 else []

        with mock.patch.object(sa, "running_pids", side_effect=fake_running_pids), \
             mock.patch.object(sa.qq_client, "kill_pids") as kill, \
             mock.patch.object(sa.time, "sleep"):
            result = sa.stop(self.settings)
        self.assertTrue(result["ok"], result)
        self.assertEqual(kill.call_count, 2)

    def test_stop_is_idempotent(self) -> None:
        with mock.patch.object(sa, "running_pids", return_value=[]):
            result = sa.stop(self.settings)
        self.assertTrue(result["ok"])
        self.assertTrue(result["already_stopped"])


if __name__ == "__main__":
    unittest.main()
