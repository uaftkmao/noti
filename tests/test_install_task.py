"""计划任务脚本的静态契约（不真注册任务）。

SnowLuma 是独立守护进程，由小诺自己启动/停止；计划任务只负责把小诺拉起来，
不再注册引擎任务或看门狗。这里锁的是「只注册 NoticeHub」与新脚本的静态形状。
"""

import os
import shutil
import subprocess
import unittest
from pathlib import Path
from unittest import mock

from noticehub import version

ROOT = Path(__file__).parents[1]
BANNED = ("NapCat", "napcat", "watchdog-task.ps1", "NapCat-QQ-Watchdog")


def _powershell_runner():
    """解析能跑 install-task.ps1 的解释器：Windows PowerShell 优先，其次跨平台的 pwsh。"""
    return shutil.which("powershell") or shutil.which("pwsh")


def _can_run_powershell() -> bool:
    """install-task.ps1 依赖 New-ScheduledTask / schtasks，只有 Windows 能真跑。"""
    return os.name == "nt" and _powershell_runner() is not None


def read(name: str) -> str:
    return (ROOT / name).read_text(encoding="utf-8")


def read_bytes(name: str) -> bytes:
    return (ROOT / name).read_bytes()


class InstallTaskTests(unittest.TestCase):
    def setUp(self):
        self.source = read("install-task.ps1")

    def test_only_the_service_task_is_registered(self):
        self.assertIn("Name = 'NoticeHub'", self.source)
        for word in BANNED:
            self.assertNotIn(word, self.source, f"install-task.ps1 不该再出现 {word}")

    def test_task_starts_at_logon_and_is_idempotent(self):
        self.assertIn("New-ScheduledTaskTrigger -AtLogOn", self.source)
        self.assertIn("-Force", self.source)

    def test_parameters_no_longer_take_an_engine_path(self):
        self.assertIn("[string]$InstallDir", self.source)
        self.assertNotIn("$NapCatExecutable", self.source)
        self.assertNotIn("$watchdogScript", self.source)

    def test_firewall_rule_uses_current_name_and_profile_and_cleans_legacy(self):
        self.assertIn('$firewallRuleName = "小诺 $webPort"', self.source)
        self.assertIn("profile=private,domain remoteip=localsubnet", self.source)
        self.assertIn('$legacyRuleName = "群务台 $webPort"', self.source)
        self.assertIn('netsh advfirewall firewall delete rule name="$legacyRuleName"', self.source)

    @unittest.skipUnless(_can_run_powershell(), "install-task.ps1 只在 Windows 上可跑")
    def test_whatif_prints_the_single_task(self):
        result = subprocess.run(
            [
                _powershell_runner(), "-NoProfile", "-ExecutionPolicy", "Bypass",
                "-File", str(ROOT / "install-task.ps1"), "-WhatIf",
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=120,
        )
        output = result.stdout + result.stderr
        self.assertIn("task=NoticeHub", output)
        self.assertNotIn("NapCat", output)
        self.assertNotIn("Watchdog", output)


class UninstallAndStatusTests(unittest.TestCase):
    def test_uninstall_removes_the_service_task_and_legacy_name(self):
        source = read("uninstall-task.ps1")
        self.assertIn("'NoticeHub'", source)
        self.assertIn("'QQ-Live-Digest'", source)
        for word in BANNED:
            self.assertNotIn(word, source, f"uninstall-task.ps1 不该再出现 {word}")

    def test_status_checks_engine_ports_and_api(self):
        source = read("status.ps1")
        self.assertIn("Port = 3000", source)
        self.assertIn("Port = 5099", source)
        self.assertIn("get_login_info", source)
        for word in BANNED:
            self.assertNotIn(word, source, f"status.ps1 不该再出现 {word}")


class WikiTests(unittest.TestCase):
    def test_install_page_documents_the_single_task(self):
        source = read("docs/wiki/install.md")
        self.assertIn("NoticeHub", source)
        self.assertIn("不会再注册任何引擎任务", source)

    def test_use_page_says_the_engine_follows_your_qq(self):
        source = read("docs/wiki/use.md")
        self.assertIn("开始托管 = 启动引擎", source)
        self.assertIn("不会关掉你的 QQ", source)

    def test_changelog_documents_current_batch(self):
        """本批改动必须出现在用户能翻到的地方：未发布或当前版本小节。"""
        source = read("docs/wiki/changelog.md")
        sections = {}
        for chunk in source.split("\n## ")[1:]:
            heading = chunk.split("\n", 1)[0].strip()
            sections[heading] = chunk
        candidates = [
            name for name in sections
            if name == "未发布" or name.startswith(version.APP_VERSION)
        ]
        self.assertTrue(candidates, "changelog 里既没有「未发布」也没有当前版本小节")
        for needle in ("SnowLuma", "引擎"):
            if not any(needle in sections[name] for name in candidates):
                self.fail(f"本批改动 {needle} 既没进未发布、也没进当前版本小节（{', '.join(candidates)}）")


class SkipOnNonWindowsTests(unittest.TestCase):
    """锁住「CI 的 Linux job 上这些用例会跳过」：跳过是有意的，不是掩盖。"""

    def test_cannot_run_powershell_on_posix(self):
        with mock.patch.object(os, "name", "posix"):
            self.assertFalse(_can_run_powershell())
            with mock.patch.object(shutil, "which", return_value="/usr/bin/pwsh"):
                self.assertFalse(_can_run_powershell())

    def test_can_run_powershell_only_when_interpreter_exists(self):
        with mock.patch.object(os, "name", "nt"):
            with mock.patch.object(shutil, "which", return_value=None):
                self.assertFalse(_can_run_powershell())
            with mock.patch.object(shutil, "which", return_value="powershell.exe"):
                self.assertTrue(_can_run_powershell())


class ScriptEncodingTests(unittest.TestCase):
    def test_scripts_keep_utf8_bom(self):
        """PS 5.1 读无 BOM 的脚本会按 ANSI 解码，中文一多就语法崩。"""
        for name in ("install-task.ps1", "status.ps1", "packaging/build.ps1"):
            with self.subTest(script=name):
                data = read_bytes(name)
                self.assertEqual(data[:3], b"\xef\xbb\xbf", f"{name} 丢了 UTF-8 BOM")


if __name__ == "__main__":
    unittest.main()
