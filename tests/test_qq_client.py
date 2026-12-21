import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from noticehub import qq_client


class TasklistParsingTests(unittest.TestCase):
    def setUp(self) -> None:
        qq_client.clear_probe_cache()
        self.addCleanup(qq_client.clear_probe_cache)

    def test_tasklist_rows_parses_csv_and_caches(self) -> None:
        raw = b'"QQ.exe","1234","Console","1","10,000 K"\r\n"node.exe","99","Console","1","1 K"\r\n'
        with mock.patch.object(qq_client, "_run_probe", return_value=raw) as probe:
            first = qq_client.tasklist_rows()
            second = qq_client.tasklist_rows()
        self.assertEqual(first, [{"name": "QQ.exe", "pid": "1234"}, {"name": "node.exe", "pid": "99"}])
        self.assertEqual(second, first)
        self.assertEqual(probe.call_count, 1, "10 秒内第二次应命中缓存")

    def test_named_pids_is_case_insensitive(self) -> None:
        with mock.patch.object(qq_client, "tasklist_rows", return_value=[
            {"name": "QQ.exe", "pid": "1"}, {"name": "qq.exe", "pid": "2"}, {"name": "other.exe", "pid": "3"},
        ]):
            self.assertEqual(qq_client.named_pids("qq.exe"), [1, 2])

    def test_clear_probe_cache_forces_a_fresh_probe(self) -> None:
        raw = b'"QQ.exe","1","Console","1","1 K"\r\n'
        with mock.patch.object(qq_client, "_run_probe", return_value=raw) as probe:
            qq_client.tasklist_rows()
            qq_client.clear_probe_cache()
            qq_client.tasklist_rows()
        self.assertEqual(probe.call_count, 2)


class MatchingPidsTests(unittest.TestCase):
    def test_requires_the_process_to_exist(self) -> None:
        with mock.patch.object(qq_client, "named_pids", return_value=[]), \
             mock.patch.object(qq_client, "process_details") as details:
            self.assertEqual(qq_client.matching_pids("node.exe", "e:/engine"), [])
        details.assert_not_called()

    def test_matches_name_and_command_line(self) -> None:
        rows = [
            {"Name": "node.exe", "ProcessId": 10, "CommandLine": "node E:/engine/index.mjs"},
            {"Name": "node.exe", "ProcessId": 11, "CommandLine": "node C:/other/index.mjs"},
            {"Name": "other.exe", "ProcessId": 12, "CommandLine": "node E:/engine/index.mjs"},
        ]
        with mock.patch.object(qq_client, "named_pids", return_value=[10, 11]), \
             mock.patch.object(qq_client, "process_details", return_value=rows):
            self.assertEqual(qq_client.matching_pids("node.exe", "e:/ENGINE"), [10])

    def test_empty_needle_never_matches(self) -> None:
        self.assertEqual(qq_client.matching_pids("node.exe", ""), [])


class KillTests(unittest.TestCase):
    def test_kill_pids_only_touches_the_given_pids(self) -> None:
        with mock.patch.object(qq_client.subprocess, "run") as run:
            qq_client.kill_pids([7, 8])
        self.assertEqual([call.args[0] for call in run.call_args_list],
                         [["taskkill.exe", "/PID", "7", "/T", "/F"],
                          ["taskkill.exe", "/PID", "8", "/T", "/F"]])


class QqPathTests(unittest.TestCase):
    def test_registry_value_parsing(self) -> None:
        self.assertEqual(str(qq_client._path_from_registry_value('"C:/QQ/QQ.exe",0')),
                         str(Path("C:/QQ/QQ.exe")))
        self.assertEqual(str(qq_client._path_from_registry_value("C:/QQ")),
                         str(Path("C:/QQ") / "QQ.exe"))

    def test_env_override_wins(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            exe = Path(tmp) / "QQ.exe"
            exe.write_bytes(b"stub")
            with mock.patch.dict(os.environ, {"NOTICEHUB_QQ_EXE": str(exe)}), \
                 mock.patch.object(qq_client, "registry_qq_exe", return_value=None), \
                 mock.patch.object(qq_client, "running_qq_exe", return_value=None):
                self.assertEqual(qq_client.find_qq_exe(), exe.resolve())

    def test_launch_qq_reports_oserror(self) -> None:
        with mock.patch.object(qq_client.subprocess, "Popen", side_effect=OSError("nope")):
            result = qq_client.launch_qq(Path("C:/QQ/QQ.exe"))
        self.assertFalse(result["ok"])
        self.assertIn("启动 QQ 失败", result["error"])


if __name__ == "__main__":
    unittest.main()
