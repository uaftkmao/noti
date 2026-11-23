# -*- coding: utf-8 -*-
"""规则 v2 接入摘要链后的形状测试。"""

from __future__ import annotations

import datetime as dt
import unittest

from noticehub.config import Settings
from noticehub.summarizer import build_digest
from noticehub.timeutil import iso

NOW = dt.datetime(2026, 11, 15, 10, 0, 0)
GROUP = "学院通知群"


def record(msg_id: str, content: str, *, sender: str = "辅导员", minutes_ago: int = 0) -> dict:
    stamp = iso(NOW - dt.timedelta(minutes=minutes_ago))
    return {
        "msg_id": msg_id,
        "ts": stamp,
        "received_at": stamp,
        "content": content,
        "sender_name": sender,
        "group_name": GROUP,
        "sender_id": "u1",
        "group_id": "g1",
        "source": "qqbot",
        "event": "GROUP_MESSAGE_CREATE",
    }


class RulesV2DigestTests(unittest.TestCase):
    def settings(self, **over):
        base = {
            "group_whitelist": ("g1",),
            "group_aliases": {"g1": GROUP},
            "rules_v2_enabled": True,
            "max_items": 30,
        }
        base.update(over)
        return Settings(**base)

    def test_v2_digest_has_sections_and_one_line(self):
        records = [
            record("m1", "请全体同学于11月20日18:00前提交材料。"),
            record("m2", "【志愿者招募】欢迎报名，明天18:00截止。"),
            record("m3", "【公示】本学期卫生检查结果已上传，可查阅。"),
            record("m4", "哈哈哈哈"),
        ]
        digest = build_digest(self.settings(), records, now=NOW)
        self.assertIn("A 必须处理", digest.body)
        self.assertIn("学院通知群的辅导员发了", digest.body)
        self.assertIn("志愿者", digest.body)
        self.assertEqual(digest.message_count, 4)
        self.assertEqual(len(digest.message_ids), 4)
        classes = {item["event_class"] for item in digest.items}
        self.assertIn("A", classes)
        self.assertIn("C", classes)
        # C 可选活动不建待办：item.action 必须为空。
        optional = next(item for item in digest.items if item["event_class"] == "C")
        self.assertEqual(optional["action"], "")

    def test_v2_digest_mentions_updated_deadline(self):
        records = [
            record("m1", "请全体同学于11月18日16:00前提交材料。", minutes_ago=60),
            record("m2", "通知：截止时间延期到11月20日18:00。", minutes_ago=10),
        ]
        digest = build_digest(self.settings(), records, now=NOW)
        self.assertIn("有更新", digest.body)
        self.assertIn("11-20 18:00", digest.body)


if __name__ == "__main__":
    unittest.main()
