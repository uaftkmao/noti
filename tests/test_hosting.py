import json
import os
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

from noticehub import hosting as ho


class FakeSettings:
    def __init__(self, data_dir="D:/data", env_file=None, groups=()):
        self.data_dir = Path(data_dir)
        self.env_file = Path(env_file) if env_file else None
        self.group_whitelist = tuple(groups)
        self.hosting_auto_on_start = False
        self.autostart = False
        self.floatball_enabled = False


class _FakeKey:
    def __init__(self, store, name):
        self.store = store
        self.name = name

    def __enter__(self):
        return self.store

    def __exit__(self, *exc):
        return False


class FakeWinreg:
    HKEY_CURRENT_USER = object()
    KEY_READ = 1
    KEY_SET_VALUE = 2
    REG_SZ = 1

    def __init__(self):
        self.values = {}

    def OpenKey(self, hive, path, reserved=0, access=0):
        return _FakeKey(self.values, path)

    def QueryValueEx(self, key, name):
        if name not in key:
            raise FileNotFoundError(name)
        return key[name], 1

    def SetValueEx(self, key, name, reserved, kind, value):
        key[name] = value

    def DeleteValue(self, key, name):
        if name not in key:
            raise FileNotFoundError(name)
        del key[name]


class FakeEngine:
    def __init__(self, installed=True, running=False, phase="stopped", online=False):
        self._installed = installed
        self._running = running
        self._phase = phase
        self._online = online
        self.launch_calls = 0
        self.stop_calls = 0

    def installed(self, settings):
        return self._installed

    def is_running(self, settings):
        return self._running

    def launch(self, settings):
        self.launch_calls += 1
        self._running = True
        self._phase = "waiting_qq"
        return {"ok": True, "pid": 123, "waiting_for_login": True, "error": None}

    def stop(self, settings, fast=False):
        self.stop_calls += 1
        self._running = False
        self._phase = "stopped"
        return {"ok": True, "stopped": [123], "already_stopped": False, "error": None}

    def status(self, settings):
        return {
            "phase": self._phase,
            "running": self._running,
            "online": self._online,
            "uin": "10001" if self._online else "",
            "qq_exe": "D:/QQ/QQ.exe",
            "qq_running": True,
        }


class HostingTests(unittest.TestCase):
    def test_set_autostart_writes_and_removes_value(self):
        fake = FakeWinreg()
        with mock.patch.object(ho, "_winreg", return_value=fake), mock.patch.object(ho.os, "name", "nt"):
            result = ho.set_autostart(True, target="C:/app/python.exe")
            self.assertTrue(result["ok"], result)
            self.assertIn(ho.AUTOSTART_NAME, fake.values)
            result = ho.set_autostart(False)
            self.assertTrue(result["ok"], result)
            self.assertNotIn(ho.AUTOSTART_NAME, fake.values)

    def test_save_prefs_only_rewrites_its_own_lines(self):
        with tempfile.TemporaryDirectory() as tmp:
            env = Path(tmp) / ".env"
            env.write_text("KEEP=yes\nNOTICEHUB_AUTOSTART=0\n", encoding="utf-8")
            settings = FakeSettings(env_file=env)
            with mock.patch.object(ho, "set_autostart", return_value={"ok": True}):
                result = ho.save_prefs(settings, {"autostart": True, "floatball_enabled": True})
            self.assertTrue(result["ok"], result)
            text = env.read_text(encoding="utf-8")
            self.assertIn("KEEP=yes", text)
            self.assertIn("NOTICEHUB_AUTOSTART=1", text)
            self.assertIn("NOTICEHUB_FLOATBALL_ENABLED=1", text)
            self.assertTrue(settings.autostart)
            self.assertTrue(settings.floatball_enabled)

    def test_save_prefs_rejects_unknown_keys(self):
        settings = FakeSettings(env_file="D:/data/.env")
        self.assertFalse(ho.save_prefs(settings, {"quit_qq": True})["ok"])

    def test_prefs_reports_engine_neutral_switches(self):
        settings = FakeSettings()
        settings.hosting_auto_on_start = True
        self.assertEqual(
            ho.prefs(settings),
            {"auto_on_start": True, "autostart": False, "floatball_enabled": False},
        )

    def test_hosting_status_maps_engine_phase(self):
        settings = FakeSettings()
        engine = FakeEngine(running=True, phase="waiting_qq")
        with mock.patch.object(ho, "_snowluma", return_value=engine):
            status = ho.hosting_status(settings)
        self.assertEqual(status["engine_phase"], "waiting_qq")
        self.assertTrue(status["engine_running"])
        self.assertFalse(status["engine_online"])
        self.assertTrue(status["user_qq_running"])

    def test_hosting_status_reports_engine_probe_failure(self):
        """引擎探测炸了要如实报错，不能装作一切正常。"""

        class Broken:
            def status(self, settings):
                raise RuntimeError("端口探测炸了")

        with mock.patch.object(ho, "_snowluma", return_value=Broken()):
            status = ho.hosting_status(FakeSettings())
        self.assertFalse(status["ok"])
        self.assertIn("端口探测炸了", status["error"])
        self.assertEqual(status["engine_phase"], "unknown")

    def test_hosting_status_survives_settings_without_data_dir(self):
        """状态读取不能因为调用方给了个残缺 settings 就把界面拖崩。"""
        settings = type("Minimal", (), {"group_whitelist": ()})()
        with mock.patch.object(ho, "_snowluma", return_value=FakeEngine()):
            status = ho.hosting_status(settings)
        self.assertFalse(status["hosting_active"])

    def test_start_refuses_when_engine_missing(self):
        settings = FakeSettings()
        engine = FakeEngine(installed=False)
        with mock.patch.object(ho, "_snowluma", return_value=engine):
            result = ho.start(settings)
        self.assertFalse(result["ok"])
        self.assertIn("安装", result["error"])
        self.assertEqual(engine.launch_calls, 0)

    def test_start_skips_launch_when_already_running(self):
        settings = FakeSettings()
        engine = FakeEngine(running=True, phase="waiting_qq")
        with mock.patch.object(ho, "_snowluma", return_value=engine):
            result = ho.start(settings)
        self.assertTrue(result["ok"])
        self.assertTrue(result["already_running"])
        self.assertEqual(engine.launch_calls, 0)

    def test_start_launches_and_writes_state(self):
        with tempfile.TemporaryDirectory() as tmp:
            settings = FakeSettings(data_dir=tmp)
            engine = FakeEngine(running=False)
            with mock.patch.object(ho, "_snowluma", return_value=engine):
                result = ho.start(settings, uin="10001")
            self.assertTrue(result["ok"], result)
            self.assertEqual(engine.launch_calls, 1)
            state = json.loads((Path(tmp) / "hosting.json").read_text(encoding="utf-8"))
            self.assertTrue(state["active"])
            self.assertEqual(state["uin"], "10001")

    def test_concurrent_start_launches_only_once(self):
        settings = FakeSettings()
        engine = FakeEngine(running=False)
        with mock.patch.object(ho, "_snowluma", return_value=engine):
            results = []

            def worker():
                results.append(ho.start(settings))

            threads = [threading.Thread(target=worker) for _ in range(2)]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join()
        self.assertEqual(engine.launch_calls, 1)

    def test_stop_is_idempotent_and_clears_state(self):
        with tempfile.TemporaryDirectory() as tmp:
            settings = FakeSettings(data_dir=tmp)
            ho._write_state(settings, {"active": True, "since": "2026-01-01T00:00:00"})
            engine = FakeEngine(running=True, phase="online", online=True)
            with mock.patch.object(ho, "_snowluma", return_value=engine):
                result = ho.stop(settings)
            self.assertTrue(result["ok"], result)
            self.assertEqual(engine.stop_calls, 1)
            state = json.loads((Path(tmp) / "hosting.json").read_text(encoding="utf-8"))
            self.assertFalse(state["active"])

    def test_write_state_warns_when_blocked(self):
        with tempfile.TemporaryDirectory() as tmp:
            settings = FakeSettings(data_dir=tmp)
            with mock.patch.object(ho.Path, "replace", side_effect=OSError("busy")):
                with self.assertLogs("noticehub.hosting", level="WARNING") as logs:
                    ho._write_state(settings, {"active": True})
            self.assertTrue(any("写托管状态失败" in line for line in logs.output))


if __name__ == "__main__":
    unittest.main()
