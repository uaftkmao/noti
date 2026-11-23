#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""从真实通知样本生成「偏好问卷」：让用户直接写出希望怎样被总结/是否想看到。

输出：
    questionnaire.json   机器可读题干 + 当前算法判断
    questionnaire.md     人可直接填写的 Markdown 问卷
    answers.template.json 答案模板

用法：
    python tools/build_preference_questionnaire.py \
        --input _artifacts/qq-samples-rulesv2/watched_messages.jsonl \
        --out _artifacts/preference-questionnaire
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import re
import sys
from pathlib import Path
from typing import Any, Sequence

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from noticehub.domain import rules_v2  # noqa: E402

TZ = dt.timezone(dt.timedelta(hours=8))

# 25 个题干：覆盖 A/B/C/D/E、条件型、相对时间、角色对象、附件、取消、重复/更新。
CASES: list[dict[str, Any]] = [
    {"id": "Q01", "focus": "条件型 + 角色对象", "message_ids": ["2036542196"]},
    {"id": "Q02", "focus": "长文作业 + 明确截止", "message_ids": ["391613069"]},
    {"id": "Q03", "focus": "志愿者招募（可选）", "message_ids": ["1838024299"]},
    {"id": "Q04", "focus": "公示 + 12h 反馈时限", "message_ids": ["1204995751"]},
    {"id": "Q05", "focus": "条件型（需要销假）", "message_ids": ["299380237"]},
    {"id": "Q06", "focus": "可选讲座", "message_ids": ["760412077"]},
    {"id": "Q07", "focus": "统计冲突 + 组长回复", "message_ids": ["601069736"]},
    {"id": "Q08", "focus": "短提醒（不完整上下文）", "message_ids": ["399878944"]},
    {"id": "Q09", "focus": "纯附件", "message_ids": ["2070426613"]},
    {"id": "Q10", "focus": "取消类通知", "message_ids": ["604469651"]},
    {"id": "Q11", "focus": "对象是新生 + 高年级感兴趣", "message_ids": ["889771110"]},
    {"id": "Q12", "focus": "角色是青委", "message_ids": ["1549105261"]},
    {"id": "Q13", "focus": "相对时间：今天 20:00", "message_ids": ["273252106"]},
    {"id": "Q14", "focus": "相对事件时间：下次党课开始前", "message_ids": ["1103059983"]},
    {"id": "Q15", "focus": "长文多动作 + 多时间", "message_ids": ["681570499"]},
    {"id": "Q16", "focus": "纯附件（公示 PDF）", "message_ids": ["1485106085"]},
    {"id": "Q17", "focus": "信息型：教材费结算", "message_ids": ["1610976440"]},
    {"id": "Q18", "focus": "强制缴费 + 截图提交", "message_ids": ["1036755634"]},
    {"id": "Q19", "focus": "可选活动报名", "message_ids": ["1060982906"]},
    {"id": "Q20", "focus": "可选招聘会", "message_ids": ["713600100"]},
    {"id": "Q21", "focus": "班会要求（无截止）", "message_ids": ["2013057174"]},
    {"id": "Q22", "focus": "条件报名（训练营）", "message_ids": ["1070632785"]},
    {"id": "Q23", "focus": "合并转发占位", "message_ids": ["1053215385"]},
    {"id": "Q24", "focus": "图片占位", "message_ids": ["616101142"]},
    {
        "id": "Q25",
        "focus": "同一事件的 4 次提醒/更新",
        "message_ids": ["1812779722", "1024709952", "1114453020", "764813623"],
        "thread_question": "这 4 条应该算几条事件？最终截止时间以哪条为准？中间哪些只是提醒？",
    },
    {
        "id": "Q26",
        "focus": "同一事件的延期/再次提醒",
        "message_ids": ["659918755", "1315258999", "1661243585", "1106787237"],
        "thread_question": "这 4 条应该算几条事件？时间从 11-09 改到 11-13，应该合并更新还是分开？",
    },
]

GLOBAL_QUESTIONS = [
    ("G1", "每天你最希望看到几条通知？", "例如：3 条以内 / 5-10 条 / 全部"),
    ("G2", "你更怕漏掉必须做的事，还是更怕被无关通知打扰？", "A 更怕漏 / B 更怕烦 / C 两者平衡"),
    ("G3", "截止前多久提醒你？", "例如：提前 1 天 / 提前 3 小时 / 只在逾期后"),
    ("G4", "你希望摘要多长？", "A 一句话 / B 三行以内 / C 保留完整原文"),
    ("G5", "摘要里必须保留哪些信息？", "例如：谁发的 / 截止时间 / 要做什么 / 原文链接"),
    ("G6", "是否希望显示「适用性待确认」？", "A 希望 / B 不希望，直接归到可选 / C 单独一栏"),
    ("G7", "重复通知你希望怎么处理？", "A 合并成一条 / B 保留最新一条 / C 每条都看"),
    ("G8", "你希望 AI 改写摘要，还是只做原文摘录？", "A 改写 / B 只摘录 / C 改写但保留原文"),
]


def load_rows(path: Path) -> dict[str, dict[str, Any]]:
    rows: dict[str, dict[str, Any]] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        row = json.loads(line)
        rows[str(row.get("message_id") or "")] = row
    return rows


def current_predictions(rows: Sequence[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    user = rules_v2.UserProfile(
        grade="2024",
        college="工商管理学院",
        class_name="工商242",
        roles=("团员", "入党积极分子", "学员"),
    )
    now = rules_v2.parse_ts(rows[-1].get("ts")) if rows else dt.datetime.now(TZ)
    events, _ = rules_v2.analyse(rows, user, now=now)
    by_message: dict[str, dict[str, Any]] = {}
    for event in events:
        payload = {
            "event_id": event.event_id,
            "class": rules_v2.final_class(event),
            "category": event.category,
            "action": event.action,
            "action_class": event.action_class,
            "relevance": event.relevance,
            "deadline": event.deadline.value.isoformat(timespec="minutes") if event.deadline.value else "",
            "deadline_kind": event.deadline.kind,
            "deadline_unresolved": event.deadline.unresolved,
            "event_start": event.event_start.isoformat(timespec="minutes") if event.event_start else "",
            "audience": event.audience,
            "confidence": event.confidence,
            "needs_review": event.needs_review,
            "status": event.status,
            "reason": "；".join(event.reasons[-3:]),
        }
        for message_id in event.source_ids:
            by_message[str(message_id)] = payload
    return by_message


def _trim(text: str, limit: int = 900) -> str:
    text = str(text or "").strip()
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def _context(rows: Sequence[dict[str, Any]], index: int, span: int = 2) -> list[dict[str, Any]]:
    start = max(0, index - span)
    end = min(len(rows), index + span + 1)
    return [
        {
            "message_id": str(row.get("message_id") or ""),
            "ts": str(row.get("ts") or ""),
            "sender": str(row.get("sender_name") or ""),
            "text": _trim(str(row.get("text") or ""), 240),
        }
        for row in rows[start:end]
    ]


def build(input_path: Path, out: Path) -> None:
    all_rows = []
    for line in input_path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            all_rows.append(json.loads(line))
    by_id = load_rows(input_path)
    predictions = current_predictions([row for row in all_rows if str(row.get("group_id")) != "599288673"])
    index_by_id = {str(row.get("message_id") or ""): index for index, row in enumerate(all_rows)}

    items: list[dict[str, Any]] = []
    missing: list[str] = []
    for case in CASES:
        messages = [by_id.get(str(mid)) for mid in case["message_ids"]]
        messages = [message for message in messages if message]
        if not messages:
            missing.extend(case["message_ids"])
            continue
        first = messages[0]
        text = str(first.get("text") or "")
        segments = first.get("segments") or []
        pure_attachment = bool(segments) and all(
            str(segment.get("type") or "") in {"file", "image", "video", "record"} for segment in segments
        ) and not re.sub(r"\[(?:文件|图片|视频|语音|合并转发)[^\]]*\]", "", text).strip()
        current = predictions.get(str(first.get("message_id")), {})
        if pure_attachment:
            current = {
                "class": "E",
                "category": "attachment",
                "action": "纯附件",
                "action_class": "info",
                "relevance": "related",
                "deadline": "",
                "event_start": "",
                "confidence": 0.0,
                "needs_review": False,
                "status": "active",
                "reason": "无正文；默认忽略，或作为父事件的补充证据",
            }
        item = {
            "id": case["id"],
            "focus": case["focus"],
            "message_ids": [str(message.get("message_id")) for message in messages],
            "source": {
                "group_id": str(first.get("group_id") or ""),
                "group_name": str(first.get("group_name") or ""),
                "sender": str(first.get("sender_name") or ""),
                "ts": str(first.get("ts") or ""),
            },
            "stem": _trim(str(first.get("text") or ""), 900),
            "thread": [
                {
                    "message_id": str(message.get("message_id") or ""),
                    "ts": str(message.get("ts") or ""),
                    "sender": str(message.get("sender_name") or ""),
                    "text": _trim(str(message.get("text") or ""), 500),
                }
                for message in messages
            ],
            "context": _context(all_rows, index_by_id.get(str(first.get("message_id")), 0)),
            "current_algorithm": current,
            "thread_predictions": [
                predictions.get(str(message.get("message_id")), {}) for message in messages
            ],
        }
        if case.get("thread_question"):
            item["thread_question"] = case["thread_question"]
        items.append(item)

    payload = {
        "version": "preference-v1",
        "created_at": dt.datetime.now(TZ).isoformat(timespec="seconds"),
        "instructions": {
            "goal": "用真实通知做题干，写出你希望它被怎样总结、是否想看到、归到哪类。",
            "how_to_answer": "每题 1-3 分钟；不确定就写「不确定」。先答 Q01-Q12，再按时间答完。",
            "answer_file": "answers.template.json 复制成 answers.json 后填写。",
        },
        "global_questions": [
            {"id": gid, "question": question, "hint": hint}
            for gid, question, hint in GLOBAL_QUESTIONS
        ],
        "items": items,
        "missing_message_ids": missing,
    }
    out.mkdir(parents=True, exist_ok=True)
    (out / "questionnaire.json").write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    (out / "questionnaire.md").write_text(render_markdown(payload), encoding="utf-8")
    short_payload = dict(payload)
    short_payload["items"] = payload["items"][:12]
    short_payload["instructions"] = dict(payload["instructions"])
    short_payload["instructions"]["goal"] = "精简版：先答 Q01-Q12，确认口径后再答完整版。"
    (out / "questionnaire-short.md").write_text(render_markdown(short_payload), encoding="utf-8")
    (out / "answers.template.json").write_text(
        json.dumps(answer_template(payload), ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(f"items: {len(items)} -> {out}")
    if missing:
        print("missing:", ", ".join(missing))


def answer_template(payload: dict[str, Any]) -> dict[str, Any]:
    return {
        "version": payload["version"],
        "answered_by": "",
        "profile": {
            "grade": "2024",
            "college": "工商管理学院",
            "class_name": "工商242",
            "roles": ["团员", "入党积极分子", "学员"],
        },
        "global": {question["id"]: "" for question in payload["global_questions"]},
        "items": {
            item["id"]: {
                "show": "",
                "class": "",
                "summary": "",
                "action": "",
                "deadline": "",
                "audience": "",
                "relation": "",
                "urgency": None,
                "reason": "",
            }
            for item in payload["items"]
        },
    }


def render_markdown(payload: dict[str, Any]) -> str:
    lines = [
        "# 通知偏好问卷 v1",
        "",
        "> 目的：用真实通知做题干，写出你希望它被怎样总结、是否想看到、归到哪类。",
        "> 答案会直接用于调整分类阈值、事件合并、截止时间抽取和摘要模板。",
        "",
        "## 怎么填",
        "",
        "1. 复制 `answers.template.json` 为 `answers.json`，按题号填写；也可以直接在下面每题后面写。",
        "2. 每题 1-3 分钟；不确定就写「不确定」。",
        "3. 先答 Q01-Q12，再按时间答完。",
        "",
        "### 每题字段说明",
        "",
        "| 字段 | 填法 |",
        "|---|---|",
        "| show | `必须看到` / `折叠可查` / `不想看到` / `仅统计` |",
        "| class | `A必须处理` / `B待核验` / `C可选参与` / `D仅知悉` / `E忽略` |",
        "| summary | 用你希望看到的原话写一句；没有就写「不用总结」 |",
        "| action | 你要做什么；没有就写「无」 |",
        "| deadline | `YYYY-MM-DD HH:MM`、`未写明`、`不确定` |",
        "| audience | 这条到底面向谁；你是否符合 |",
        "| relation | `新建` / `合并到上一条` / `覆盖上一条` / `忽略` |",
        "| urgency | 1-5，1=可有可无，5=今天必须处理 |",
        "| reason | 为什么这样归；一句话 |",
        "",
        "## 全局问题",
        "",
    ]
    for question in payload["global_questions"]:
        lines.append(f"- **{question['id']}** {question['question']}")
        lines.append(f"  - 提示：{question['hint']}")
        lines.append("  - 你的回答：")
    lines.append("")
    lines.append("---")
    lines.append("")

    for item in payload["items"]:
        lines.append(f"## {item['id']} {item['focus']}")
        lines.append("")
        source = item["source"]
        lines.append(f"来源：{source['group_name']} · {source['sender']} · `{source['ts'][:16]}`")
        lines.append("")
        if len(item.get("thread") or []) > 1:
            lines.append("**同一事件的多条消息（按时间）：**")
            lines.append("")
            for index, message in enumerate(item["thread"], 1):
                lines.append(f"{index}. `{message['ts'][:16]}` **{message['sender']}**：{message['text']}")
                lines.append("")
            if item.get("thread_question"):
                lines.append(f"> {item['thread_question']}")
                lines.append("")
        else:
            lines.append("**原文：**")
            lines.append("")
            lines.append("> " + item["stem"].replace("\n", "  \n> "))
            lines.append("")

        current = item.get("current_algorithm") or {}
        if current:
            lines.append(
                "当前算法：**{cls}**｜{action_class}｜{relevance}｜截止：{deadline}｜置信度：{confidence}".format(
                    cls=current.get("class", "?"),
                    action_class=current.get("action_class", "?"),
                    relevance=current.get("relevance", "?"),
                    deadline=current.get("deadline") or "未写明",
                    confidence=current.get("confidence", "?"),
                )
            )
            if current.get("reason"):
                lines.append(f"当前理由：{current['reason']}")
            lines.append("")

        lines.extend([
            "请回答：",
            "",
            "- **show**：必须看到 / 折叠可查 / 不想看到 / 仅统计",
            "- **class**：A必须处理 / B待核验 / C可选参与 / D仅知悉 / E忽略",
            "- **summary**：你希望它被总结成什么？",
            "- **action**：你要做什么？没有就写「无」。",
            "- **deadline**：YYYY-MM-DD HH:MM / 未写明 / 不确定",
            "- **audience**：面向谁？你是否符合？",
            "- **relation**：新建 / 合并到上一条 / 覆盖上一条 / 忽略",
            "- **urgency**：1-5",
            "- **reason**：为什么？",
            "",
            "你的回答：",
            "",
            "```text",
            "show:",
            "class:",
            "summary:",
            "action:",
            "deadline:",
            "audience:",
            "relation:",
            "urgency:",
            "reason:",
            "```",
            "",
            "---",
            "",
        ])
    return "\n".join(lines).rstrip() + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="生成通知偏好问卷")
    parser.add_argument("--input", required=True)
    parser.add_argument("--out", default="")
    args = parser.parse_args(argv)
    source = Path(args.input)
    out = Path(args.out) if args.out else source.parent / "preference-questionnaire"
    build(source, out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
