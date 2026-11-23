# -*- coding: utf-8 -*-
"""AI 接入策略：路由、预算、缓存、证据校验和旧摘要兼容。"""

from __future__ import annotations

import datetime as dt
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from noticehub.domain import ai_policy, rules_v2

TZ = dt.timezone(dt.timedelta(hours=8))


def _settings(**over):
    base = dict(
        dashscope_model="deepseek-flash",
        llm_fast_model="deepseek-flash",
        dashscope_endpoint="http://127.0.0.1:9/v1/chat/completions",
        dashscope_api_key="test",
        llm_backend="openai",
        llm_timeout=5,
        llm_ai_max_items=20,
        llm_ai_max_calls=2,
        llm_ai_prompt_chars=9000,
        llm_ai_cache_hours=72,
    )
    base.update(over)
    return SimpleNamespace(**base)


def _event(**over):
    base = dict(
        event_id="EV_1",
        category="material",
        title="体测反馈",
        action="填写体测反馈表",
        audience=["2024级"],
        action_class="unknown",
        relevance="related",
        deadline=rules_v2.Deadline(dt.datetime(2026, 11, 18, 16, 0, tzinfo=TZ), "feedback", "11月18日16:00前", "minute"),
        first_ts="2026-11-15T10:00:00+08:00",
        last_ts="2026-11-15T10:00:00+08:00",
        evidence="请全体2024级同学于11月18日16:00前填写体测反馈表。",
        confidence=0.45,
        needs_review=True,
        status="active",
    )
    base.update(over)
    return rules_v2.Event(**base)


class AiPolicyTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.cache_path = Path(self.tmp.name) / "ai_cache.sqlite3"

    def tearDown(self):
        self.tmp.cleanup()

    def test_confident_a_is_not_sent(self):
        event = _event(action_class="mandatory", confidence=0.92, needs_review=False)
        event.deadline = rules_v2.Deadline(dt.datetime(2026, 11, 18, 16, 0, tzinfo=TZ), "submit", "", "minute")
        stats = ai_policy.refine_events([event], _settings(), cache=ai_policy.AiCache(self.cache_path), dry_run=True)[1]
        self.assertEqual(stats.candidates, 0)
        self.assertEqual(stats.calls, 0)

    def test_unknown_event_is_sent_and_patch_applied(self):
        event = _event()
        calls = []

        def complete(prompt, **kwargs):
            calls.append(prompt)
            return json.dumps({"items": [{
                "id": "EV_1",
                "action": "填写体测反馈表",
                "action_class": "mandatory",
                "relevance": "related",
                "deadline": "2026-11-18T16:00+08:00",
                "deadline_kind": "feedback",
                "audience": ["2024级"],
                "confidence": 0.9,
                "evidence_span": "请全体2024级同学于11月18日16:00前填写体测反馈表",
                "reason": "明确对象+任务+截止",
            }]}, ensure_ascii=False)

        events, stats = ai_policy.refine_events(
            [event], _settings(), complete=complete, cache=ai_policy.AiCache(self.cache_path)
        )
        self.assertEqual(len(calls), 1)
        self.assertEqual(stats.candidates, 1)
        self.assertEqual(stats.applied, 1)
        self.assertEqual(events[0].action_class, "mandatory")
        self.assertEqual(events[0].deadline.value, dt.datetime(2026, 11, 18, 16, 0, tzinfo=TZ))

    def test_forged_evidence_is_rejected(self):
        event = _event()

        def complete(prompt, **kwargs):
            return json.dumps({"items": [{
                "id": "EV_1",
                "action_class": "optional",
                "relevance": "related",
                "deadline": "2026-11-20T16:00+08:00",
                "confidence": 0.9,
                "evidence_span": "原文里根本没有这句话",
                "reason": "伪造",
            }]}, ensure_ascii=False)

        events, stats = ai_policy.refine_events(
            [event], _settings(), complete=complete, cache=ai_policy.AiCache(self.cache_path)
        )
        self.assertEqual(stats.rejected, 1)
        self.assertEqual(events[0].action_class, "unknown")
        self.assertEqual(events[0].deadline.value, dt.datetime(2026, 11, 18, 16, 0, tzinfo=TZ))

    def test_cache_skips_second_model_call(self):
        calls = []

        def complete(prompt, **kwargs):
            calls.append(prompt)
            return json.dumps({"items": [{
                "id": "EV_1",
                "action_class": "mandatory",
                "relevance": "related",
                "confidence": 0.9,
                "evidence_span": "请全体2024级同学于11月18日16:00前填写体测反馈表",
                "reason": "ok",
            }]}, ensure_ascii=False)

        cache = ai_policy.AiCache(self.cache_path)
        ai_policy.refine_events([_event()], _settings(), complete=complete, cache=cache)
        _, stats = ai_policy.refine_events([_event()], _settings(), complete=complete, cache=cache)
        self.assertEqual(len(calls), 1)
        self.assertEqual(stats.cache_hits, 1)
        self.assertEqual(stats.calls, 0)

    def test_dry_run_reports_prompt_without_call(self):
        events = [_event(event_id=f"EV_{index}", evidence=f"第{index}条：请于11月18日16:00前填写材料。") for index in range(5)]
        _, stats = ai_policy.refine_events(
            events, _settings(), cache=ai_policy.AiCache(self.cache_path), dry_run=True
        )
        self.assertEqual(stats.calls, 0)
        self.assertGreaterEqual(stats.batches, 1)
        self.assertGreater(stats.prompt_chars, 0)
        self.assertGreater(stats.estimated_tokens, 0)

    def test_item_refine_keeps_message_and_updates_summary(self):
        item = {
            "msg_id": "m1",
            "message": SimpleNamespace(text="请各班班长今天18:00前提交材料"),
            "summary": "提交材料",
            "action": "提交材料",
            "category": "info",
            "confidence": 0.4,
        }

        def complete(prompt, **kwargs):
            return json.dumps({"items": [{
                "id": "m1",
                "summary": "各班班长今天18:00前提交材料",
                "action": "提交材料",
                "category": "action",
                "confidence": 0.9,
                "evidence_span": "请各班班长今天18:00前提交材料",
                "reason": "明确任务",
            }]}, ensure_ascii=False)

        output, stats = ai_policy.refine_items(
            [item], _settings(), complete=complete, cache=ai_policy.AiCache(self.cache_path)
        )
        self.assertEqual(stats.applied, 1)
        self.assertEqual(output[0]["category"], "action")
        self.assertIs(output[0]["message"], item["message"])

    def test_summarizer_smart_routing_skips_old_path(self):
        from noticehub import summarizer

        settings = SimpleNamespace(
            llm_enabled=True,
            llm_backend="openai",
            dashscope_api_key="test",
            llm_smart_routing=True,
        )
        item = {"msg_id": "m1", "message": SimpleNamespace(text="请提交材料"), "category": "action"}
        stats = ai_policy.AiStats(calls=1, sent=1, applied=1)
        with mock.patch(
            "noticehub.domain.ai_policy.refine_items", return_value=([item], stats)
        ) as refine, mock.patch(
            "noticehub.summarizer.qq_digest.refine_with_dashscope"
        ) as old:
            output, used, error, retryable = summarizer._refine_with_model([item], settings)
        refine.assert_called_once()
        old.assert_not_called()
        self.assertTrue(used)
        self.assertEqual(error, "")
        self.assertFalse(retryable)
        self.assertEqual(output[0]["msg_id"], "m1")


if __name__ == "__main__":
    unittest.main()
