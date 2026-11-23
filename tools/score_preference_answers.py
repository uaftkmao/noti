#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""读取填好的偏好问卷，对比当前算法，输出校准报告和建议参数。

用法：
    python tools/score_preference_answers.py \
        --questionnaire _artifacts/preference-questionnaire/questionnaire.json \
        --answers _artifacts/preference-questionnaire/answers.json \
        --out _artifacts/preference-questionnaire/calibration
"""

from __future__ import annotations

import argparse
import datetime as dt
import difflib
import json
import re
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any, Mapping

TZ = dt.timezone(dt.timedelta(hours=8))

CLASSES = ("A", "B", "C", "D", "E")
SHOW_VALUES = ("必须看到", "折叠可查", "不想看到", "仅统计")


def load_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def normalize_class(value: Any) -> str:
    text = str(value or "").strip().upper()
    match = re.match(r"([A-E])", text)
    return match.group(1) if match else ""


def parse_deadline(value: Any) -> dt.datetime | None:
    text = str(value or "").strip()
    if not text or text in {"未写明", "无", "没有", "none", "None"}:
        return None
    text = text.replace("年", "-").replace("月", "-").replace("日", " ")
    text = text.replace("/", "-").replace("：", ":")
    for pattern in (
        r"(?P<y>\d{4})-(?P<m>\d{1,2})-(?P<d>\d{1,2})\s*(?P<h>\d{1,2})?:?(?P<mi>\d{1,2})?",
        r"(?P<m>\d{1,2})-(?P<d>\d{1,2})\s*(?P<h>\d{1,2})?:?(?P<mi>\d{1,2})?",
    ):
        match = re.search(pattern, text)
        if not match:
            continue
        year = int(match.groupdict().get("y") or 2026)
        month = int(match.group("m"))
        day = int(match.group("d"))
        hour = int(match.groupdict().get("h") or 23)
        minute = int(match.groupdict().get("mi") or 59)
        try:
            return dt.datetime(year, month, day, hour, minute, tzinfo=TZ)
        except ValueError:
            return None
    return None


def compare_deadline(predicted: Any, answered: Any) -> tuple[str, str]:
    user_text = str(answered or "").strip()
    if user_text in {"不确定", "不知道", "?"}:
        return "unknown", "用户不确定"
    predicted_value = parse_deadline(predicted)
    user_value = parse_deadline(user_text)
    if user_value is None and not predicted_value:
        return "match", "两边都未写明"
    if user_value is None and predicted_value:
        return "mismatch", f"算法写了 {predicted}，用户认为未写明"
    if user_value and not predicted_value:
        return "mismatch", f"算法未写，用户给了 {user_text}"
    if abs((user_value - predicted_value).total_seconds()) <= 60:
        return "match", "分钟级一致"
    if user_value.date() == predicted_value.date():
        return "approx", "同一天但时刻不同"
    return "mismatch", f"{predicted} vs {user_text}"


def similarity(left: str, right: str) -> float:
    left = re.sub(r"\s+", "", str(left or ""))
    right = re.sub(r"\s+", "", str(right or ""))
    if not left or not right:
        return 0.0
    return difflib.SequenceMatcher(None, left, right).ratio()


def consistency(show: str, cls: str) -> str:
    show = str(show or "").strip()
    if not show or not cls:
        return ""
    # D 也可以是「必须看到」：取消通知、安全提醒不需要行动，但必须让用户知道。
    if show == "必须看到" and cls in {"A", "B", "D"}:
        return ""
    # B 是「需要核验」，既可以置顶，也可以折叠后让用户自己判断。
    if show == "折叠可查" and cls in {"B", "C", "D"}:
        return ""
    if show in {"不想看到", "仅统计"} and cls == "E":
        return ""
    if show == "仅统计" and cls == "D":
        return ""
    return f"show={show} 与 class={cls} 不一致"


def item_table(questionnaire: Mapping[str, Any], answers: Mapping[str, Any]) -> tuple[list[dict], dict]:
    items = questionnaire.get("items") or []
    answer_items = answers.get("items") or {}
    rows: list[dict] = []
    stats: dict[str, Any] = {
        "total": len(items),
        "answered": 0,
        "class_pairs": Counter(),
        "show_counts": Counter(),
        "deadline": Counter(),
        "relation": Counter(),
        "inconsistent": 0,
        "false_negative": [],
        "false_positive": [],
        "deadline_issues": [],
        "action_low": [],
        "merge_cases": [],
        "summary_examples": [],
    }
    for item in items:
        qid = str(item.get("id") or "")
        answer = answer_items.get(qid) or {}
        if not isinstance(answer, Mapping):
            continue
        if not any(str(answer.get(key) or "").strip() for key in (
            "show", "class", "summary", "action", "deadline", "audience", "relation", "reason"
        )):
            continue
        user_class = normalize_class(answer.get("class"))
        predicted = (item.get("current_algorithm") or {}).get("class", "")
        show = str(answer.get("show") or "").strip()
        relation = str(answer.get("relation") or "").strip()
        user_deadline = answer.get("deadline")
        pred_deadline = (item.get("current_algorithm") or {}).get("deadline") or ""
        pred_start = (item.get("current_algorithm") or {}).get("event_start") or ""
        if not pred_deadline and pred_start and parse_deadline(user_deadline):
            # 用户把「活动开始时间」当成需要记住的时间；只要时刻一致就算对。
            pred_deadline = pred_start
        deadline_state, deadline_note = compare_deadline(pred_deadline, user_deadline)
        action = str(answer.get("action") or "").strip()
        pred_action = str((item.get("current_algorithm") or {}).get("action") or "")
        action_score = similarity(action, pred_action) if action and pred_action else 0.0
        urgency = answer.get("urgency")
        summary = str(answer.get("summary") or "").strip()

        stats["answered"] += 1
        stats["class_pairs"][(predicted, user_class)] += 1
        stats["show_counts"][show or "未填"] += 1
        stats["deadline"][deadline_state] += 1
        stats["relation"][relation or "未填"] += 1
        note = consistency(show, user_class)
        if note:
            stats["inconsistent"] += 1
        if user_class in {"A", "B"} and predicted in {"C", "D", "E"}:
            stats["false_negative"].append((qid, item.get("focus"), predicted, user_class))
        if predicted in {"A", "B"} and user_class in {"C", "D", "E"}:
            stats["false_positive"].append((qid, item.get("focus"), predicted, user_class))
        if deadline_state == "mismatch":
            stats["deadline_issues"].append((qid, item.get("focus"), pred_deadline, user_deadline, deadline_note))
        if action and pred_action and action_score < 0.35:
            stats["action_low"].append((qid, item.get("focus"), pred_action, action, round(action_score, 2)))
        if relation in {"合并到上一条", "覆盖上一条"}:
            stats["merge_cases"].append((qid, item.get("focus"), relation, item.get("message_ids")))
        if summary and summary not in {"不用总结", "无"}:
            stats["summary_examples"].append((qid, item.get("focus"), summary))

        rows.append({
            "id": qid,
            "focus": item.get("focus"),
            "predicted": predicted,
            "user_class": user_class,
            "show": show,
            "deadline": deadline_state,
            "deadline_note": deadline_note,
            "action_similarity": round(action_score, 2),
            "relation": relation,
            "urgency": urgency,
            "note": note,
        })
    return rows, stats


def suggestions(stats: Mapping[str, Any]) -> dict[str, Any]:
    """把答案转成可执行的调参方向，不直接改代码。"""
    output: dict[str, Any] = {
        "routing": [],
        "classification": [],
        "deadline": [],
        "merging": [],
        "summary": [],
    }
    fn = stats["false_negative"]
    fp = stats["false_positive"]
    if fn:
        output["routing"].append(
            {
                "issue": "漏报",
                "count": len(fn),
                "examples": [row[0] for row in fn[:5]],
                "action": "降低对应类别/来源的阈值，或把这类条件词从 optional 改为 mandatory。",
            }
        )
    if fp:
        output["routing"].append(
            {
                "issue": "误报",
                "count": len(fp),
                "examples": [row[0] for row in fp[:5]],
                "action": "提高对应类别阈值；补充自愿/活动/知悉特征；对角色专属对象默认进 B 而不是 A。",
            }
        )
    if stats["inconsistent"]:
        output["classification"].append(
            {
                "issue": "show 与 class 不一致",
                "count": stats["inconsistent"],
                "action": "先统一「想看到」和「必须处理」的定义；如果用户只想折叠查看，应归 C/D 而不是 A。",
            }
        )
    if stats["deadline_issues"]:
        output["deadline"].append(
            {
                "issue": "截止时间不一致",
                "count": len(stats["deadline_issues"]),
                "examples": [
                    {"id": row[0], "focus": row[1], "predicted": row[2], "user": row[3], "note": row[4]}
                    for row in stats["deadline_issues"][:8]
                ],
                "action": "把用户写法加入时间词表；相对时间必须用消息发送时间做基准；活动开始时间不得当截止。",
            }
        )
    if stats["merge_cases"]:
        output["merging"].append(
            {
                "issue": "用户希望合并/覆盖",
                "count": len(stats["merge_cases"]),
                "examples": [row[0] for row in stats["merge_cases"][:8]],
                "action": "降低同主题事件相似度阈值；同一发送者 24 小时内同主题默认合并；保留最新截止时间并记录变更。",
            }
        )
    if stats["action_low"]:
        output["summary"].append(
            {
                "issue": "动作描述与用户期望差异大",
                "count": len(stats["action_low"]),
                "examples": [
                    {"id": row[0], "focus": row[1], "predicted": row[2], "user": row[3]}
                    for row in stats["action_low"][:8]
                ],
                "action": "动作抽取改为「动词+对象」；摘要模板优先使用用户写法的结构。",
            }
        )
    if stats["summary_examples"]:
        output["summary"].append(
            {
                "issue": "用户期望的摘要样例",
                "count": len(stats["summary_examples"]),
                "examples": [{"id": row[0], "focus": row[1], "summary": row[2]} for row in stats["summary_examples"][:10]],
                "action": "把高频结构固化成模板/提示词；不要只让模型自由发挥。",
            }
        )
    return output


def render_report(rows: list[dict], stats: Mapping[str, Any], suggest: Mapping[str, Any]) -> str:
    lines = ["# 通知偏好问卷校准报告", ""]
    lines.append(f"已回答：{stats['answered']} / {stats['total']}")
    if stats["answered"] < stats["total"]:
        lines.append("")
        lines.append(f"> 还有 {stats['total'] - stats['answered']} 题未填，结论只覆盖已答部分。")
    lines.append("")
    lines.append("## 分类混淆矩阵")
    lines.append("")
    lines.append("| 算法 \\ 你 | A | B | C | D | E |")
    lines.append("|---|---:|---:|---:|---:|---:|")
    for predicted in CLASSES:
        counts = [stats["class_pairs"].get((predicted, user), 0) for user in CLASSES]
        lines.append(f"| {predicted} | " + " | ".join(str(value) for value in counts) + " |")
    lines.append("")
    lines.append("## 逐题对照")
    lines.append("")
    lines.append("| 题 | 场景 | 算法 | 你 | show | 截止 | 动作相似度 | 关系 | 紧急度 | 备注 |")
    lines.append("|---|---|---|---|---|---|---:|---|---:|---|")
    for row in rows:
        lines.append(
            f"| {row['id']} | {row['focus']} | {row['predicted']} | {row['user_class']} | {row['show']} | "
            f"{row['deadline']} | {row['action_similarity']} | {row['relation']} | {row['urgency'] or ''} | {row['note']} |"
        )
    lines.append("")
    lines.append("## 主要问题")
    lines.append("")
    if stats["false_negative"]:
        lines.append("### 漏报（你认为 A/B，算法给了 C/D/E）")
        for qid, focus, predicted, user in stats["false_negative"]:
            lines.append(f"- {qid} {focus}：算法 {predicted} → 你 {user}")
        lines.append("")
    if stats["false_positive"]:
        lines.append("### 误报（算法给了 A/B，你认为 C/D/E）")
        for qid, focus, predicted, user in stats["false_positive"]:
            lines.append(f"- {qid} {focus}：算法 {predicted} → 你 {user}")
        lines.append("")
    if stats["deadline_issues"]:
        lines.append("### 截止时间不一致")
        for qid, focus, predicted, user, note in stats["deadline_issues"]:
            lines.append(f"- {qid} {focus}：算法 `{predicted or '未写明'}` / 你 `{user or '未写明'}`（{note}）")
        lines.append("")
    lines.append("## 调参建议")
    lines.append("")
    for section, items in suggest.items():
        if not items:
            continue
        lines.append(f"### {section}")
        for item in items:
            lines.append(f"- **{item['issue']}（{item['count']}）**：{item['action']}")
            if item.get("examples"):
                lines.append(f"  - 例子：{', '.join(str(x) for x in item['examples'][:5])}")
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="偏好问卷校准")
    parser.add_argument("--questionnaire", required=True)
    parser.add_argument("--answers", required=True)
    parser.add_argument("--out", default="")
    args = parser.parse_args(argv)
    questionnaire = load_json(Path(args.questionnaire))
    answers = load_json(Path(args.answers))
    out = Path(args.out) if args.out else Path(args.answers).parent / "calibration"
    out.mkdir(parents=True, exist_ok=True)

    rows, stats = item_table(questionnaire, answers)
    suggest = suggestions(stats)
    (out / "calibration_report.md").write_text(render_report(rows, stats, suggest), encoding="utf-8")
    (out / "suggested_params.json").write_text(
        json.dumps(
            {
                "answered": stats["answered"],
                "total": stats["total"],
                "suggestions": suggest,
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    print(f"answered {stats['answered']}/{stats['total']} -> {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
