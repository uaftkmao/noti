from __future__ import annotations

import json
import sqlite3
import tempfile
import unittest
import urllib.request
from pathlib import Path
from unittest import mock

from noti import webapp
from noti.config import Settings
from noti.group_names import (
    clean_group_name,
    display_group_name,
    first_valid_name,
    is_id_like_name,
    trusted_group_name,
    valid_group_name,
)
from noti.store import Store
from noti.webapp import TaskWebServer


class CleanGroupNameTests(unittest.TestCase):
    def test_decodes_bytes_and_rejects_invalid_utf8(self):
        self.assertEqual(clean_group_name("课程群".encode("utf-8")), "课程群")
        self.assertEqual(clean_group_name(b"\xff\xfe"), "")

    def test_strips_controls_zero_width_bidi_and_normalises_whitespace(self):
        raw = "  \u200b课\x00程\x1f群\u202e  A\tB\ufeff  "
        self.assertEqual(clean_group_name(raw), "课程群 A B")

    def test_unicode_nfc_and_replacement_char_is_dirty(self):
        self.assertEqual(clean_group_name("Cafe\u0301"), "Caf\u00e9")
        self.assertEqual(clean_group_name("课程\ufffd群"), "")

    def test_none_and_blank(self):
        for value in (None, "", "   ", "\u200b\u200c", "\x00\x01"):
            with self.subTest(value=value):
                self.assertEqual(clean_group_name(value), "")


class IdLikeNameTests(unittest.TestCase):
    def test_id_like_values_are_rejected(self):
        for name in (
            "",
            "123456",
            "1234",
            "1234@chatroom",
            "abc@im.chatroom",
            "wxid_abc123",
            "0123456789abcdef",
            "null",
            "Undefined",
            "NONE",
            "NaN",
            "!!!",
            "😀😀",
        ):
            with self.subTest(name=name):
                self.assertTrue(is_id_like_name(name), name)

    def test_name_equal_to_group_id_is_id_like(self):
        self.assertTrue(is_id_like_name("1051550372", group_id="1051550372"))
        self.assertTrue(is_id_like_name(" g1 ", group_id="g1"))

    def test_readable_names_pass(self):
        for name in ("课程通知群", "计科2301班群", "904实验室", "A1班", "交流群"):
            with self.subTest(name=name):
                self.assertFalse(is_id_like_name(name, group_id="999999"))
                self.assertEqual(valid_group_name(name, group_id="999999"), name)

    def test_valid_group_name_cleans_and_rejects_dirty(self):
        self.assertEqual(valid_group_name("  课程群\u200b "), "课程群")
        self.assertEqual(valid_group_name("123456", group_id="123456"), "")
        self.assertEqual(first_valid_name("123456", "课程群"), "课程群")


class TrustedGroupNameTests(unittest.TestCase):
    def test_trusted_source_keeps_digit_emoji_and_other_scripts(self):
        for name in ("2023", "😀😀", "クラス連絡", "동아리방"):
            with self.subTest(name=name):
                self.assertEqual(trusted_group_name(name, group_id="g1@chatroom"), name)

    def test_trusted_source_still_rejects_internal_ids(self):
        for name in ("", "g1@chatroom", "wxid_abc", "0123456789abcdef", "null"):
            with self.subTest(name=name):
                self.assertEqual(trusted_group_name(name, group_id="g1@chatroom"), "")


class DisplayGroupNameTests(unittest.TestCase):
    def test_priority_and_fallback_tail(self):
        self.assertEqual(
            display_group_name("备注群", "原始群", group_id="123456789"),
            "备注群",
        )
        self.assertEqual(
            display_group_name("\ufffd", "原始群", group_id="123456789"),
            "原始群",
        )
        self.assertEqual(
            display_group_name("", None, group_id="123456789"),
            "未命名群聊（尾号 6789）",
        )
        self.assertEqual(
            display_group_name("123456@chatroom", group_id="123456@chatroom"),
            "未命名群聊（尾号 3456）",
        )
        self.assertEqual(
            display_group_name("wxid_abc12345", group_id="wxid_abc12345"),
            "未命名群聊（尾号 2345）",
        )
        self.assertEqual(
            display_group_name("12", group_id="12"),
            "未命名群聊（尾号 12）",
        )
        self.assertEqual(display_group_name("", group_id=""), "未命名群聊")
        self.assertEqual(
            display_group_name("", group_id="123456789", fallback="未命名课程"),
            "未命名课程（尾号 6789）",
        )

    def test_never_returns_bare_group_id(self):
        name = display_group_name("123456789", "123456789", group_id="123456789")
        self.assertEqual(name, "未命名群聊（尾号 6789）")
        self.assertNotIn("123456789", name)


class StoreGroupNameMigrationTests(unittest.TestCase):
    def _legacy_db(self, path: Path) -> None:
        connection = sqlite3.connect(str(path))
        connection.executescript(
            """
            CREATE TABLE group_names (
                group_id TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            INSERT INTO group_names (group_id, name, updated_at)
            VALUES ('g1', '旧群一', '2026-01-01 00:00:00'),
                   ('g2', '旧群二', '2026-01-02 00:00:00');
            """
        )
        connection.commit()
        connection.close()

    def test_legacy_table_migrates_to_source_dimension_and_keeps_rows(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "legacy.sqlite3"
            self._legacy_db(path)
            store = Store(path)
            connection = sqlite3.connect(str(path))
            try:
                columns = {
                    str(row[1]) for row in connection.execute("PRAGMA table_info(group_names)")
                }
                tables = {
                    row[0]
                    for row in connection.execute(
                        "SELECT name FROM sqlite_master WHERE type='table'"
                    )
                }
            finally:
                connection.close()
            self.assertIn("source", columns)
            self.assertNotIn("group_names_legacy", tables)
            self.assertEqual(
                store.group_names_for_source("qq"),
                {"g1": "旧群一", "g2": "旧群二"},
            )
            self.assertEqual(store.group_names_for_source("wechat"), {})

    def test_migration_is_idempotent_on_reopen(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "legacy.sqlite3"
            self._legacy_db(path)
            Store(path)
            store = Store(path)
            self.assertEqual(
                store.group_names_for_source("qq"),
                {"g1": "旧群一", "g2": "旧群二"},
            )

    def test_remember_group_names_is_isolated_by_source_and_rejects_dirty(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = Store(Path(tmp) / "x.sqlite3")
            self.assertEqual(store.remember_group_names({"g1": "课程群", "g2": "  二手群 "}), 2)
            self.assertEqual(
                store.remember_group_names({"g1": "微信课程群", "g3": "社团群"}, source="wechat"),
                2,
            )
            self.assertEqual(store.group_names_for_source("qq"), {"g1": "课程群", "g2": "二手群"})
            self.assertEqual(
                store.group_names_for_source("wechat"),
                {"g1": "微信课程群", "g3": "社团群"},
            )
            self.assertEqual(store.group_names_for_source("dingtalk"), {})
            self.assertEqual(
                store.remember_group_names({
                    "g9": "123456",
                    "g8": "\ufffd坏名",
                    "g7": "wxid_abc",
                    "g6": "!!!",
                }),
                0,
            )
            self.assertEqual(store.group_names_for_source("qq"), {"g1": "课程群", "g2": "二手群"})

    def test_source_helper_merges_matching_message_source(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = Store(Path(tmp) / "x.sqlite3")
            store.insert_message(msg_id="q1", source="qqbot", group_id="qg", group_name="QQ群", content="通知", ts="2026-01-01 10:00:00")
            store.insert_message(msg_id="w1", source="wechat", group_id="wg", group_name="微信群", content="通知", ts="2026-01-01 10:00:00")
            store.insert_message(msg_id="d1", source="dingtalk", group_id="dg", group_name="钉钉群", content="通知", ts="2026-01-01 10:00:00")
            store.remember_group_names({"wxcache": "微信缓存群"}, source="wechat")
            self.assertEqual(
                store.group_names_for_source("qq"),
                {"qg": "QQ群"},
            )
            self.assertEqual(
                store.group_names_for_source("wechat"),
                {"wg": "微信群", "wxcache": "微信缓存群"},
            )
            self.assertEqual(store.group_names_for_source("dingtalk"), {"dg": "钉钉群"})
            # 全来源的旧接口仍可读到所有来源的名字。
            all_names = store.group_names()
            for gid, name in (("qg", "QQ群"), ("wg", "微信群"), ("dg", "钉钉群"), ("wxcache", "微信缓存群")):
                self.assertEqual(all_names[gid], name)


class QQBackendRouteTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.store = Store(Path(self.tmp.name) / "api.sqlite3")
        self.settings = Settings(
            web_host="127.0.0.1",
            web_port=0,
            web_token="secret",
            data_dir=Path(self.tmp.name),
            group_whitelist=("111111",),
            qq_pinned_groups=("222222",),
            llm_enabled=False,
        )
        self.server = TaskWebServer(self.settings, self.store)
        self.assertTrue(self.server.start())
        self.addCleanup(self.server.stop)
        self.base = f"http://127.0.0.1:{self.server.server.server_address[1]}"

    def _get(self, path: str) -> dict:
        request = urllib.request.Request(self.base + path, headers={"X-Token": "secret"})
        with urllib.request.urlopen(request, timeout=5) as response:
            return json.loads(response.read().decode("utf-8"))

    def _engine_payload(self) -> list[dict]:
        return [
            {"group_id": "333333", "group_name": " 群\u200b名\x00 ", "remark": "\ufffd坏备注", "member_count": 8},
            {"group_id": "111111", "group_name": "原始名", "remark": "备注课程群", "member_count": 10},
            {"group_id": "222222", "group_name": "222222", "remark": "", "member_count": 5},
        ]

    def test_engine_groups_keep_engine_order_and_expose_source_index_and_clean_names(self):
        response = {"data": self._engine_payload()}
        with mock.patch.object(webapp.snowluma_admin, "api_call", return_value=response):
            data = self._get("/api/engine/groups")
        self.assertTrue(data["ok"])
        self.assertEqual([row["group_id"] for row in data["groups"]], ["333333", "111111", "222222"])
        self.assertEqual([row["source_index"] for row in data["groups"]], [0, 1, 2])
        first, second, third = data["groups"]
        self.assertEqual(first["name"], "群名")
        self.assertEqual(first["remark"], "")
        self.assertEqual(first["group_name"], "群名")
        self.assertFalse(first["pinned"])
        self.assertEqual(second["name"], "备注课程群")
        self.assertEqual(second["remark"], "备注课程群")
        self.assertEqual(second["group_name"], "原始名")
        self.assertTrue(second["selected"])
        self.assertFalse(second["pinned"])
        self.assertEqual(third["name"], "未命名群聊（尾号 2222）")
        self.assertNotEqual(third["name"], "222222")
        # 置顶只来自手动配置，不因活跃度/引擎字段自动注入。
        self.assertTrue(third["pinned"])
        self.assertTrue(third["manual_pinned"])
        self.assertFalse(third["selected"])
        self.assertEqual(data["pinned_groups"], ["222222"])
        self.assertEqual(data["selected_groups"], ["111111"])
        self.assertEqual(
            self.store.group_names_for_source("qq"),
            {"333333": "群名", "111111": "备注课程群"},
        )

    def test_groups_suggest_preserves_order_uses_remark_and_never_uses_id_as_name(self):
        response = {"data": [
            {"group_id": "1003", "group_name": "课程通知群", "member_count": 3},
            {"group_id": "1001", "group_name": "通知群", "remark": "社团活动群", "member_count": 3},
            {"group_id": "1002", "group_name": "1002", "member_count": 3},
        ]}
        with mock.patch.object(webapp.snowluma_admin, "api_call", return_value=response):
            data = self._get("/api/groups/suggest")
        self.assertTrue(data["ok"])
        self.assertEqual(data["source"], "heuristic")
        self.assertEqual([item["group_id"] for item in data["groups"]], ["1003", "1001", "1002"])
        self.assertEqual([item["category"] for item in data["groups"]], ["course", "activity", "other"])
        self.assertEqual([item["suggested"] for item in data["groups"]], [True, True, False])
        self.assertEqual(data["groups"][0]["name"], "课程通知群")
        self.assertEqual(data["groups"][1]["name"], "社团活动群")
        self.assertEqual(data["groups"][2]["name"], "未命名群聊（尾号 1002）")
        self.assertEqual(data["groups"][1]["group_remark"], "社团活动群")
        self.assertEqual(data["counts"]["course"], 1)
        self.assertEqual(data["counts"]["activity"], 1)
        self.assertEqual(data["counts"]["other"], 1)
        self.assertEqual(
            self.store.group_names_for_source("qq"),
            {"1003": "课程通知群", "1001": "社团活动群"},
        )


if __name__ == "__main__":
    unittest.main()
