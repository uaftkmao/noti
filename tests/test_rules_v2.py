# -*- coding: utf-8 -*-
"""rules_v2 分层算法的动态测试：用真实样本片段验证时间、对象、合并与分流。"""

from __future__ import annotations

import datetime as dt
import json
import unittest
from pathlib import Path

from noticehub.domain import rules_v2 as r

TZ = dt.timezone(dt.timedelta(hours=8))
USER = r.UserProfile(
    grade="2024",
    college="工商管理学院",
    class_name="工商242",
    roles=("团员", "入党积极分子", "学员"),
)


def msg(text: str, *, group_id: str = "387277659", name: str = "工商242通知群（新）",
        ts: str = "2026-11-15T10:00:00+08:00", sender: str = "殷梓瑜", role: str = "admin",
        message_id: str = "", segments=None) -> dict:
    return {
        "group_id": group_id,
        "group_name": name,
        "text": text,
        "ts": ts,
        "sender_name": sender,
        "sender_id": "1",
        "role": role,
        "message_id": message_id or text[:8],
        "segments": segments or [],
    }


class DeadlineTests(unittest.TestCase):
    def test_absolute_deadline(self):
        base = dt.datetime(2026, 11, 15, 10, 0, tzinfo=TZ)
        deadline = r.extract_deadline("请务必于11月18日（周三）下午16：00前填写此链接。", base)
        self.assertEqual(deadline.value, dt.datetime(2026, 11, 18, 16, 0, tzinfo=TZ))
        self.assertEqual(deadline.precision, "minute")
        self.assertEqual(deadline.kind, "submit")

    def test_relative_hours(self):
        base = dt.datetime(2026, 11, 13, 22, 42, tzinfo=TZ)
        deadline = r.extract_deadline("若公示有问题，请于文件发出12h内反馈。", base)
        self.assertEqual(deadline.value, dt.datetime(2026, 11, 14, 10, 42, tzinfo=TZ))

    def test_event_start_is_not_deadline(self):
        base = dt.datetime(2026, 11, 15, 10, 0, tzinfo=TZ)
        deadline = r.extract_deadline("党校第三课将于11月20日（周五）晚上18:30在910会议室召开。", base)
        self.assertIsNone(deadline.value)
        start, _ = r.extract_event_start("党校第三课将于11月20日（周五）晚上18:30在910会议室召开。", base)
        self.assertEqual(start, dt.datetime(2026, 11, 20, 18, 30, tzinfo=TZ))

    def test_unresolved_relative_event(self):
        deadline = r.extract_deadline("心得于下次党课开始前交给组长。", dt.datetime(2026, 11, 15, tzinfo=TZ))
        self.assertIsNone(deadline.value)
        self.assertTrue(deadline.unresolved)

    def test_time_only_deadline_uses_message_date(self):
        base = dt.datetime(2026, 11, 2, 10, 11, tzinfo=TZ)
        deadline = r.extract_deadline("有需要的同志可以在14：00之前填写在线表格。", base)
        self.assertEqual(deadline.value, dt.datetime(2026, 11, 2, 14, 0, tzinfo=TZ))


class AudienceTests(unittest.TestCase):
    def test_grade_mismatch_is_unrelated(self):
        event = r.Event(event_id="x", category="material", title="x", action="填写",
                        audience=["2025级"], action_class="mandatory")
        self.assertEqual(r.relevance_of(event, USER)[0], "unrelated")

    def test_role_unknown_needs_review(self):
        event = r.Event(event_id="x", category="material", title="x", action="填写",
                        audience=["体委"], action_class="mandatory")
        self.assertEqual(r.relevance_of(event, USER)[0], "unknown")
        self.assertEqual(r.final_class(event), "B")

    def test_generic_audience_beats_role(self):
        event = r.Event(event_id="x", category="material", title="x", action="填写",
                        audience=["各位同学", "体委"], action_class="mandatory")
        event.relevance, _ = r.relevance_of(event, USER)
        self.assertEqual(event.relevance, "related")
        self.assertEqual(r.final_class(event), "A")

    def test_optional_with_strict_eligibility_is_b(self):
        event = r.Event(event_id="x", category="volunteer", title="志愿者", action="报名",
                        action_class="optional", relevance="related", eligibility_strict=True)
        self.assertEqual(r.final_class(event), "B")

    def test_optional_role_only_is_c(self):
        event = r.Event(event_id="x", category="volunteer", title="青委活动", action="参加",
                        action_class="optional", relevance="unknown", audience=["青委"])
        self.assertEqual(r.final_class(event), "C")


class EventAggregationTests(unittest.TestCase):
    def test_deadline_update_merges_into_one_event(self):
        rows = [
            msg("请各体委通知到位：体测成绩有问题的同学请务必于10月28日（周三）下午17：00前填写此链接。",
                ts="2026-10-27T12:07:00+08:00", message_id="m1"),
            msg("请各位体育委员通知到位：体测成绩有问题的同学请务必于11月13日下午17：00前填写此链接。",
                ts="2026-11-12T18:31:00+08:00", message_id="m2"),
            msg("请各体委通知到位：体测成绩有问题的同学请务必于11月18日（周三）下午16：00前填写此链接。",
                ts="2026-11-15T20:18:00+08:00", message_id="m3"),
        ]
        events, _ = r.analyse(rows, USER, now=dt.datetime(2026, 11, 22, 18, 0, tzinfo=TZ))
        self.assertEqual(len(events), 1)
        event = events[0]
        self.assertEqual(event.deadline.value, dt.datetime(2026, 11, 18, 16, 0, tzinfo=TZ))
        self.assertEqual(len(event.source_ids), 3)
        self.assertEqual(event.status, "updated")

    def test_cancel_marks_event_cancelled(self):
        rows = [
            msg("请全体同学于11月20日18:00前提交材料。", ts="2026-11-15T10:00:00+08:00", message_id="m1"),
            msg("通知：本次材料收集取消，无需提交。", ts="2026-11-16T10:00:00+08:00", message_id="m2"),
        ]
        events, _ = r.analyse(rows, USER, now=dt.datetime(2026, 11, 22, 18, 0, tzinfo=TZ))
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0].status, "cancelled")
        # 用户偏好：与本人相关的取消通知属于「必须知悉」，不是直接过滤。
        self.assertEqual(r.final_class(events[0]), "D")

    def test_volunteer_stays_optional_even_if_urgent(self):
        rows = [msg("【志愿者招募】现招募5名志愿者，明天18:00截止，欢迎报名。",
                     ts="2026-11-20T10:00:00+08:00", message_id="m1")]
        events, _ = r.analyse(rows, USER, now=dt.datetime(2026, 11, 20, 12, 0, tzinfo=TZ))
        self.assertEqual(len(events), 1)
        self.assertEqual(r.final_class(events[0]), "C")

    def test_short_reminder_is_review_not_must_do(self):
        rows = [msg("还有5位团员，请尽快填写。", ts="2026-11-15T10:00:00+08:00", message_id="m1")]
        events, _ = r.analyse(rows, USER, now=dt.datetime(2026, 11, 15, 12, 0, tzinfo=TZ))
        self.assertEqual(len(events), 1)
        self.assertEqual(r.final_class(events[0]), "B")


class SampleReplayTests(unittest.TestCase):
    """有真实样本时做一次回放，防止规则改动把 A 类放大或把事件合并打散。"""

    def test_sample_replay_shapes(self):
        path = Path(__file__).resolve().parents[2] / "_artifacts" / "qq-samples-rulesv2" / "watched_messages.jsonl"
        if not path.is_file():
            self.skipTest("样本不存在")
        rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
        user = r.UserProfile(grade="2024", college="工商管理学院", roles=("团员", "入党积极分子", "学员"))
        now = r.parse_ts(rows[-1]["ts"])
        events, profiles = r.analyse(rows, user, now=now)
        self.assertGreater(len(events), 100)
        self.assertLess(len(events), len(rows))
        self.assertEqual(profiles["599288673"].role, "community")
        self.assertEqual(profiles["387277659"].role, "notice")
        classes = [r.final_class(event) for event in events]
        self.assertGreater(classes.count("A"), 0)
        # A 类不能占绝对多数：全体 9877 条消息里大量是闲聊/知悉型。
        self.assertLess(classes.count("A") / len(events), 0.35)


if __name__ == "__main__":
    unittest.main()
