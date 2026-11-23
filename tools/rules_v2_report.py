#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""用 rules_v2 跑一遍样本，输出事件 JSON、汇总报告和分类统计。

    python tools/rules_v2_report.py --input _artifacts/qq-samples-rulesv2/watched_messages.jsonl \
        --out _artifacts/rules-v2-report

样例只读，不改原文件。
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from noticehub.domain import rules_v2  # noqa: E402


def load_rows(path: Path) -> list[dict]:
    rows = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line:
            rows.append(json.loads(line))
    return rows


def event_to_dict(event: rules_v2.Event) -> dict:
    data = {
        "event_id": event.event_id,
        "class": rules_v2.final_class(event),
        "priority": event.priority,
        "category": event.category,
        "title": event.title,
        "action": event.action,
        "audience": event.audience,
        "eligibility": event.eligibility,
        "action_class": event.action_class,
        "relevance": event.relevance,
        "status": event.status,
        "deadline": event.deadline.value.isoformat(timespec="minutes") if event.deadline.value else "",
        "deadline_kind": event.deadline.kind,
        "deadline_precision": event.deadline.precision,
        "deadline_text": event.deadline.text,
        "deadline_unresolved": event.deadline.unresolved,
        "event_start": event.event_start.isoformat(timespec="minutes") if event.event_start else "",
        "venue": event.venue,
        "updates": event.updates,
        "groups": event.groups,
        "senders": event.senders,
        "source_ids": event.source_ids,
        "first_ts": event.first_ts,
        "last_ts": event.last_ts,
        "confidence": event.confidence,
        "needs_review": event.needs_review,
        "reasons": event.reasons,
        "evidence": event.evidence,
    }
    return data


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="rules_v2 样本回放")
    parser.add_argument("--input", required=True)
    parser.add_argument("--out", default="")
    parser.add_argument("--grade", default="2024")
    parser.add_argument("--college", default="工商管理学院")
    parser.add_argument("--class-name", default="工商242")
    parser.add_argument("--roles", default="团员,入党积极分子,学员")
    parser.add_argument(
        "--exclude-groups",
        default="599288673",
        help="排除的群号，逗号分隔；默认排除 skp 游戏群（599288673）",
    )
    parser.add_argument("--include-groups", default="", help="只分析这些群号，逗号分隔")
    parser.add_argument("--ai", action="store_true", help="用 AI 审核规则层拿不准的事件（会真实调用模型）")
    parser.add_argument("--ai-dry-run", action="store_true", help="只计算会发送哪些事件、多少 token，不调用模型")
    parser.add_argument("--env", default="", help="读取 .env 以获取 LLM 配置")
    parser.add_argument("--now", default="", help="回放基准时间，ISO；默认取样本最后一条时间")
    args = parser.parse_args(argv)

    source = Path(args.input)
    rows = load_rows(source)
    excluded = {item.strip() for item in args.exclude_groups.split(",") if item.strip()}
    included = {item.strip() for item in args.include_groups.split(",") if item.strip()}
    if included:
        rows = [row for row in rows if str(row.get("group_id") or "") in included]
    elif excluded:
        rows = [row for row in rows if str(row.get("group_id") or "") not in excluded]
    if not rows:
        print("样本为空", file=sys.stderr)
        return 2
    out = Path(args.out) if args.out else source.parent / "rules-v2-report"
    out.mkdir(parents=True, exist_ok=True)

    user = rules_v2.UserProfile(
        grade=args.grade,
        college=args.college,
        class_name=args.class_name,
        roles=tuple(item.strip() for item in args.roles.split(",") if item.strip()),
    )
    now = rules_v2.parse_ts(args.now) if args.now else rules_v2.parse_ts(rows[-1].get("ts"))
    events, profiles = rules_v2.analyse(rows, user, now=now)

    ai_stats = None
    if args.ai or args.ai_dry_run:
        from types import SimpleNamespace

        if args.env:
            from noticehub.config import Settings

            settings = Settings.from_env(env_file=Path(args.env))
        else:
            settings = SimpleNamespace(
                dashscope_model="qwen-plus",
                dashscope_endpoint="",
                dashscope_api_key="",
                llm_backend="auto",
                llm_timeout=60,
                llm_ai_max_items=12,
                llm_ai_max_calls=1,
                llm_ai_prompt_chars=6000,
                llm_ai_cache_hours=72,
                data_dir=out,
            )
        from noticehub.domain import ai_policy

        events, stats = ai_policy.refine_events(events, settings, dry_run=args.ai_dry_run)
        ai_stats = stats.as_dict()
        print("AI 路由：", json.dumps(ai_stats, ensure_ascii=False))

    payload = [event_to_dict(event) for event in events]
    (out / "events.json").write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    text = rules_v2.render_report(events, now=now)
    (out / "report.md").write_text(text, encoding="utf-8")

    classes = {key: 0 for key in ("A", "B", "C", "D", "E")}
    for item in payload:
        classes[item["class"]] += 1
    stats = {
        "messages": len(rows),
        "events": len(payload),
        "classes": classes,
        "with_deadline": sum(1 for item in payload if item["deadline"]),
        "deadline_unresolved": sum(1 for item in payload if item["deadline_unresolved"]),
        "needs_review": sum(1 for item in payload if item["needs_review"]),
        "updated_events": sum(1 for item in payload if item["status"] == "updated"),
        "cancelled_events": sum(1 for item in payload if item["status"] == "cancelled"),
        "sources": [
            {"group_id": profile.group_id, "name": profile.name, "role": profile.role,
             "messages": profile.message_count, "notice_prior": profile.notice_prior}
            for profile in sorted(profiles.values(), key=lambda item: -item.message_count)
        ],
    }
    (out / "stats.json").write_text(json.dumps(stats, ensure_ascii=False, indent=2), encoding="utf-8")
    if ai_stats is not None:
        (out / "ai_stats.json").write_text(json.dumps(ai_stats, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(stats, ensure_ascii=False, indent=2))
    print(f"\nreport: {out / 'report.md'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
