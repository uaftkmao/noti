from __future__ import annotations

import json
import tempfile
import unittest
import urllib.request
from pathlib import Path

from noti.application.subscriptions import merge_pinned_groups, save_subscriptions
from noti.config import Settings
from noti.store import Store
from noti.webapp import TaskWebServer


class SubscriptionsPinTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.env_path = self.root / ".env"
        self.env_path.write_text(
            "NOTI_GROUPS=old1,old2\n"
            "NOTI_GROUP_ALIASES=old1=旧群\n"
            "NOTI_QQ_PINNED_GROUPS=9,3\n"
            "KEEP=yes\n",
            encoding="utf-8",
        )
        self.settings = Settings(
            web_host="127.0.0.1",
            web_port=0,
            web_token="secret",
            data_dir=self.root / "data",
            env_file=self.env_path,
            group_whitelist=("old1", "old2"),
            group_aliases={"old1": "旧群"},
            qq_pinned_groups=("9", "3"),
        )
        self.store = Store(self.root / "api.sqlite3")
        self.server = TaskWebServer(self.settings, self.store)
        self.assertTrue(self.server.start())
        self.addCleanup(self.server.stop)
        self.base = f"http://127.0.0.1:{self.server.server.server_address[1]}"

    def _post(self, payload: dict) -> dict:
        request = urllib.request.Request(
            self.base + "/api/subscriptions",
            data=json.dumps(payload).encode("utf-8"),
            headers={"X-Token": "secret", "Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(request, timeout=5) as response:
            return json.loads(response.read().decode("utf-8"))

    def test_save_groups_auto_pins_existing_order_plus_new_groups(self) -> None:
        result = self._post({
            "groups": ["3", "g1", "9", "g2", "g1"],
            "aliases": {"g1": "群一", "g2": "群二"},
        })
        self.assertTrue(result["ok"], result)
        self.assertTrue(result["applied"])
        self.assertEqual(result["pinned"], ["9", "3", "g1", "g2"])
        self.assertEqual(self.settings.qq_pinned_groups, ("9", "3", "g1", "g2"))
        self.assertEqual(self.settings.group_whitelist, ("3", "g1", "9", "g2", "g1"))
        self.assertEqual(self.settings.group_aliases, {"g1": "群一", "g2": "群二"})
        text = self.env_path.read_text(encoding="utf-8")
        self.assertIn("NOTI_QQ_PINNED_GROUPS=9,3,g1,g2", text)
        self.assertIn("NOTI_GROUPS=3,g1,9,g2,g1", text)
        self.assertIn("NOTI_GROUP_ALIASES=g1=群一,g2=群二", text)
        self.assertIn("KEEP=yes", text)

    def test_saving_groups_again_appends_only_new_pins_without_duplicates(self) -> None:
        first = self._post({"groups": ["g1", "g2"]})
        self.assertEqual(first["pinned"], ["9", "3", "g1", "g2"])
        second = self._post({"groups": ["g2", "g3", "g1"]})
        self.assertEqual(second["pinned"], ["9", "3", "g1", "g2", "g3"])
        self.assertEqual(self.settings.qq_pinned_groups, ("9", "3", "g1", "g2", "g3"))
        text = self.env_path.read_text(encoding="utf-8")
        self.assertIn("NOTI_QQ_PINNED_GROUPS=9,3,g1,g2,g3", text)
        self.assertIn("NOTI_GROUPS=g2,g3,g1", text)

    def test_explicit_pinned_only_changes_pins_and_keeps_subscriptions(self) -> None:
        result = self._post({"pinned": ["5", "5", "7"]})
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["pinned"], ["5", "7"])
        self.assertEqual(self.settings.qq_pinned_groups, ("5", "7"))
        self.assertEqual(self.settings.group_whitelist, ("old1", "old2"))
        self.assertEqual(self.settings.group_aliases, {"old1": "旧群"})
        text = self.env_path.read_text(encoding="utf-8")
        self.assertIn("NOTI_QQ_PINNED_GROUPS=5,7", text)
        self.assertIn("NOTI_GROUPS=old1,old2", text)
        self.assertIn("NOTI_GROUP_ALIASES=old1=旧群", text)

    def test_empty_groups_clears_subscription_but_keeps_existing_pins(self) -> None:
        first = self._post({"groups": ["g1"]})
        self.assertEqual(first["pinned"], ["9", "3", "g1"])
        cleared = self._post({"groups": []})
        self.assertTrue(cleared["ok"], cleared)
        self.assertEqual(cleared["groups"], [])
        self.assertEqual(cleared["pinned"], ["9", "3", "g1"])
        self.assertEqual(self.settings.group_whitelist, ())
        self.assertEqual(self.settings.qq_pinned_groups, ("9", "3", "g1"))
        text = self.env_path.read_text(encoding="utf-8")
        self.assertIn("NOTI_QQ_PINNED_GROUPS=9,3,g1", text)
        self.assertIn("NOTI_GROUPS=", [line.strip() for line in text.splitlines()])
        # 清空订阅后再订阅新群：已有置顶仍在，新群继续追加。
        again = self._post({"groups": ["g2", "g3"]})
        self.assertEqual(again["pinned"], ["9", "3", "g1", "g2", "g3"])

    def test_qq_groups_flow_writes_pins_and_env(self) -> None:
        result = self._post({
            "groups": ["qq1", "qq2"],
            "aliases": {"qq1": "一班通知群"},
        })
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["groups"], ["qq1", "qq2"])
        self.assertEqual(result["pinned"], ["9", "3", "qq1", "qq2"])
        self.assertEqual(self.settings.qq_pinned_groups, ("9", "3", "qq1", "qq2"))
        text = self.env_path.read_text(encoding="utf-8")
        self.assertIn("NOTI_QQ_PINNED_GROUPS=9,3,qq1,qq2", text)
        self.assertIn("NOTI_GROUPS=qq1,qq2", text)
        self.assertIn("NOTI_GROUP_ALIASES=qq1=一班通知群", text)

    def test_merge_helper_preserves_existing_order_and_dedupes(self) -> None:
        self.assertEqual(merge_pinned_groups(("9", "3"), ["3", "g1", "9", "g2"]),
                         ["9", "3", "g1", "g2"])
        self.assertEqual(merge_pinned_groups(None, []), [])
        self.assertEqual(merge_pinned_groups(("9",), []), ["9"])

    def test_save_subscriptions_without_pinned_keeps_existing_pins(self) -> None:
        updates = {}

        def fake_write(path, values):
            updates.update(values)
            return {"ok": True, "updated": [], "added": [], "error": None}

        result = save_subscriptions(
            self.settings, ["g1"], {"g1": "群一"}, write=fake_write
        )
        self.assertTrue(result["ok"])
        self.assertNotIn("NOTI_QQ_PINNED_GROUPS", updates)
        self.assertEqual(self.settings.qq_pinned_groups, ("9", "3"))


if __name__ == "__main__":
    unittest.main()
