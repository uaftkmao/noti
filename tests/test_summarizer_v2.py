# -*- coding: utf-8 -*-
"""规则 v2 接入摘要链后的形状测试。"""

from __future__ import annotations

import datetime as dt
import unittest

from noti.config import Settings
from noti.summarizer import build_digest
from noti.timeutil import iso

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
        # 3.3：必看显示原文，来源单独一行，不再拼「群的发送者发了：」前缀。
        self.assertIn("请全体同学于11月20日18:00前提交材料。", digest.body)
        self.assertIn("学院通知群 · 辅导员", digest.body)
        self.assertNotIn("发了：", digest.body)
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

    def test_v3_digest_exposes_buckets_and_structured_payload(self):
        records = [
            record("t1", "请全体同学于11月20日18:00前提交材料。", minutes_ago=30),
            record("t2", "【志愿者招募】现招募5名志愿者，明天18:00截止，欢迎报名。", minutes_ago=20),
            record("t3", "【公示】本学期卫生检查结果已上传，可查阅。", minutes_ago=10),
            record("t4", "哈哈哈哈", minutes_ago=5),
        ]
        digest = build_digest(self.settings(), records, now=NOW)
        self.assertEqual(digest.algorithm, "rules-v3.4")
        buckets = {item["bucket"] for item in digest.items}
        self.assertTrue({"must", "optional", "info"}.issubset(buckets), buckets)
        payload = digest.payload()
        self.assertTrue(all("event_class" in entry and "event" in entry for entry in payload))
        self.assertEqual({entry["bucket"] for entry in payload}, buckets)
        optional = next(entry for entry in payload if entry["bucket"] == "optional")
        self.assertEqual(optional["action"], "", "可选活动不产生可执行待办动作")
        self.assertTrue(optional["notice_action"], "但原文动作/标题仍保留给详情展示")

    def test_v3_history_suppresses_repeat_and_surfaces_update(self):
        first_records = [record("h1", "请全体同学于11月20日18:00前提交材料。", minutes_ago=120)]
        first = build_digest(self.settings(), first_records, now=NOW)
        self.assertEqual(len(first.items), 1)
        history = first.payload()

        repeat = build_digest(
            self.settings(),
            [record("h2", "请全体同学于11月20日18:00前提交材料。", minutes_ago=10)],
            now=NOW,
            history=history,
        )
        self.assertEqual(repeat.items, [], "同一事件重复提醒不再重复推送")

        updated = build_digest(
            self.settings(),
            [record("h3", "通知：材料提交截止时间延期到11月22日18:00。", minutes_ago=5)],
            now=NOW,
            history=history,
        )
        self.assertEqual(len(updated.items), 1, updated.body)
        self.assertEqual(updated.items[0]["event_status"], "updated")
        self.assertIn("11-22 18:00", updated.body)


if __name__ == "__main__":
    unittest.main()
