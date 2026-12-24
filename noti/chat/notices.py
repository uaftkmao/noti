# -*- coding: utf-8 -*-
"""聊天机器人读取最近推送/收件箱的同一份结构化通知（规则 v3 事件）。"""

from __future__ import annotations

import json
import sqlite3
from typing import Any, Mapping

BUCKET_ORDER = ("must", "optional", "info", "filtered")
BUCKET_TITLES = {"must": "必看", "optional": "可选参加", "info": "了解知悉", "filtered": "已过滤"}
CLASS_TITLES = {"A": "必须处理", "B": "需要核验", "C": "可选参加", "D": "了解知悉", "E": "已过滤"}


def _payload_items(raw: Any) -> list[dict[str, Any]]:
    try:
        data = json.loads(raw or "[]") if isinstance(raw, (str, bytes)) else raw
    except (TypeError, ValueError):
        return []
    if not isinstance(data, list):
        return []
    return [item for item in data if isinstance(item, dict)]


def _event_from_entry(entry: Mapping[str, Any], *, digest_id: int, created_at: str) -> dict[str, Any]:
    raw = entry.get("event") if isinstance(entry.get("event"), Mapping) else {}
    event_class = str(entry.get("event_class") or "")
    bucket = str(entry.get("bucket") or "")
    if not bucket:
        bucket = {"A": "must", "B": "must", "C": "optional", "D": "info", "E": "filtered"}.get(event_class, "info")
    return {
        "event_id": str(entry.get("event_id") or raw.get("event_id") or ""),
        "event_class": event_class,
        "bucket": bucket,
        "bucket_label": BUCKET_TITLES.get(bucket, str(entry.get("bucket_label") or "通知")),
        "title": str(entry.get("title") or raw.get("title") or entry.get("summary") or ""),
        "summary": str(entry.get("summary") or ""),
        "content": str(entry.get("content") or raw.get("content") or entry.get("summary") or ""),
        "action": str(entry.get("action") or ""),
        "notice_action": str(entry.get("notice_action") or raw.get("action") or ""),
        "audience": str(entry.get("audience") or ""),
        "audience_list": list(entry.get("audience_list") or raw.get("audience") or []),
        "eligibility": list(entry.get("eligibility") or raw.get("eligibility") or []),
        "details": list(entry.get("details") or []),
        "materials": list(entry.get("materials") or raw.get("materials") or []),
        "links": list(entry.get("links") or raw.get("links") or []),
        "deadline": str(entry.get("deadline_iso") or raw.get("deadline") or ""),
        "event_start": str(entry.get("event_start") or raw.get("event_start") or ""),
        "venue": str(entry.get("venue") or raw.get("venue") or ""),
        "issuer": str(entry.get("issuer") or raw.get("issuer") or ""),
        "status": str(entry.get("event_status") or raw.get("status") or "active"),
        "needs_review": bool(entry.get("needs_review") or raw.get("needs_review")),
        "group": str(entry.get("group") or ""),
        "sender": str(entry.get("sender") or ""),
        "msg_id": str(entry.get("msg_id") or ""),
        "evidence": str(entry.get("evidence") or raw.get("evidence") or ""),
        "digest_id": digest_id,
        "created_at": created_at,
    }


def _inbox_events(store: Any, *, limit: int = 80) -> list[dict[str, Any]]:
    """还没生成摘要时退回收件箱的规则分类，保证机器人始终有同一份通知可查。"""
    connection = store._connect()
    try:
        rows = connection.execute(
            "SELECT m.msg_id, m.group_id, m.group_name, m.sender_name, m.content, m.received_at,"
            " k.bucket, k.event_class, k.category, k.action, k.summary, k.audience,"
            " k.deadline, k.details, k.confidence, k.event_id"
            " FROM messages AS m JOIN inbox_marks AS k ON k.msg_id = m.msg_id"
            " WHERE k.bucket <> '' ORDER BY m.received_at DESC LIMIT ?",
            (max(1, int(limit)),),
        ).fetchall()
    finally:
        connection.close()
    events: list[dict[str, Any]] = []
    for row in rows:
        def value(key: str, default: Any = "") -> Any:
            try:
                item = row[key]
            except (IndexError, KeyError):
                return default
            return default if item is None else item

        details_raw = value("details", "[]")
        try:
            details = json.loads(details_raw) if isinstance(details_raw, str) else list(details_raw or [])
        except (TypeError, ValueError):
            details = []
        bucket = str(value("bucket"))
        if bucket not in BUCKET_TITLES:
            continue
        audience = str(value("audience"))
        events.append({
            "event_id": str(value("event_id")),
            "event_class": str(value("event_class")),
            "bucket": bucket,
            "bucket_label": BUCKET_TITLES.get(bucket, "通知"),
            "title": str(value("summary") or value("content")),
            "summary": str(value("summary")),
            "content": str(value("content")),
            "action": str(value("action")),
            "notice_action": str(value("action")),
            "audience": audience,
            "audience_list": [part for part in audience.split("、") if part],
            "eligibility": [],
            "details": details if isinstance(details, list) else [],
            "materials": [],
            "links": [],
            "deadline": str(value("deadline")),
            "event_start": "",
            "venue": "",
            "issuer": "",
            "status": "active",
            "needs_review": str(value("event_class")) == "B",
            "group": str(value("group_name") or value("group_id")),
            "sender": str(value("sender_name")),
            "msg_id": str(value("msg_id")),
            "evidence": str(value("content")),
            "digest_id": 0,
            "created_at": str(value("received_at")),
        })
    return events


def _read_recent_events(store: Any, *, digest_limit: int = 40) -> list[dict[str, Any]]:
    connection = store._connect()
    try:
        rows = connection.execute(
            "SELECT id, kind, created_at, payload FROM digests ORDER BY id DESC LIMIT ?",
            (max(1, int(digest_limit)),),
        ).fetchall()
    finally:
        connection.close()
    events: list[dict[str, Any]] = []
    seen: set[str] = set()
    for row in rows:
        digest_id = int(row[0] if not isinstance(row, sqlite3.Row) else row["id"])
        created_at = str(row[2] if not isinstance(row, sqlite3.Row) else row["created_at"] or "")
        payload = row[3] if not isinstance(row, sqlite3.Row) else row["payload"]
        for entry in _payload_items(payload):
            if not entry.get("event_class"):
                continue
            event = _event_from_entry(entry, digest_id=digest_id, created_at=created_at)
            key = event["event_id"] or "|".join(event["msg_id"] and [event["msg_id"]] or [event["summary"][:40]])
            if not key or key in seen:
                continue
            seen.add(key)
            events.append(event)
    if not events:
        events = _inbox_events(store)
    order = {name: index for index, name in enumerate(BUCKET_ORDER)}
    events.sort(key=lambda item: (order.get(item["bucket"], 9), -int(item.get("digest_id") or 0)))
    return events


def recent_events(store: Any, *, bucket: str = "", limit: int = 12) -> list[dict[str, Any]]:
    selected_bucket = str(bucket or "").strip().lower()
    if selected_bucket == "all":
        selected_bucket = ""
    events = _read_recent_events(store)
    if selected_bucket:
        events = [event for event in events if event["bucket"] == selected_bucket]
    else:
        events = [event for event in events if event["bucket"] != "filtered"]
    return events[: max(1, int(limit or 12))]


def latest_must_see(store: Any, *, limit: int = 3) -> list[dict[str, Any]]:
    return recent_events(store, bucket="must", limit=limit)


def _deadline_text(value: str) -> str:
    text = str(value or "").strip()
    if not text:
        return ""
    return text.replace("T", " ")[:16]


def event_brief(event: Mapping[str, Any]) -> str:
    title = str(event.get("title") or event.get("content") or event.get("summary") or "通知").strip()
    bits = [title]
    if event.get("deadline"):
        bits.append("截止 " + _deadline_text(str(event["deadline"])))
    if event.get("audience"):
        bits.append("对象 " + str(event["audience"]))
    if event.get("group"):
        bits.append(str(event["group"]))
    return "｜".join(bits)


def event_detail(event: Mapping[str, Any]) -> str:
    title = str(event.get("title") or event.get("content") or "通知").strip()
    lines = [f"【{event.get('bucket_label') or '通知'}】{title}"]
    content = str(event.get("content") or "").strip()
    if content and content != title:
        lines.append("内容：" + content)
    action = str(event.get("notice_action") or event.get("action") or "").strip()
    if action and action not in {title, content}:
        lines.append("要做：" + action)
    if event.get("deadline"):
        lines.append("截止：" + _deadline_text(str(event["deadline"])))
    if event.get("event_start"):
        lines.append("时间：" + _deadline_text(str(event["event_start"])))
    if event.get("venue"):
        lines.append("地点：" + str(event["venue"]))
    if event.get("audience"):
        lines.append("对象：" + str(event["audience"]))
    if event.get("issuer"):
        lines.append("发布：" + str(event["issuer"]))
    if event.get("materials"):
        lines.append("需带：" + "、".join(str(item) for item in event["materials"][:4]))
    if event.get("eligibility"):
        lines.append("要求：" + "；".join(str(item) for item in event["eligibility"][:3]))
    if event.get("links"):
        lines.append("链接：" + " ".join(str(item) for item in event["links"][:2]))
    if event.get("status") == "cancelled":
        lines.append("状态：已取消")
    return "\n".join(lines)


def render_notices(store: Any, *, bucket: str = "", limit: int = 12) -> str:
    selected = str(bucket or "").strip().lower()
    if selected == "all":
        selected = ""
    events = recent_events(store, bucket=selected, limit=limit)
    if not events:
        if selected:
            return f"最近没有「{BUCKET_TITLES.get(selected, selected)}」类别的通知。"
        return "最近还没有整理好的通知。等下一次推送或收件箱提取后，可以直接问我。"
    groups: dict[str, list[dict[str, Any]]] = {}
    for event in events:
        groups.setdefault(event["bucket"], []).append(event)
    lines: list[str] = []
    if selected:
        lines.append(f"最近{BUCKET_TITLES.get(selected, selected)}通知（{len(events)} 条）：")
    else:
        counts = " · ".join(
            f"{BUCKET_TITLES[key]} {len(groups.get(key, []))}"
            for key in ("must", "optional", "info")
            if groups.get(key)
        )
        lines.append("最近通知（" + counts + "）：")
    for key in BUCKET_ORDER:
        items = groups.get(key) or []
        if not items:
            continue
        lines.append("")
        lines.append(f"【{BUCKET_TITLES[key]}】")
        for index, event in enumerate(items, 1):
            lines.append(f"{index}. {event_brief(event)}")
    return "\n".join(lines)


def search_events(store: Any, query: str, *, bucket: str = "", limit: int = 6) -> list[dict[str, Any]]:
    text = str(query or "").strip().lower()
    selected = str(bucket or "").strip().lower()
    if selected == "all":
        selected = ""
    events = _read_recent_events(store)
    if selected:
        events = [event for event in events if event["bucket"] == selected]
    if not text:
        return events[: max(1, int(limit or 6))]
    terms = [term for term in text.split() if term]
    grams = {text[index:index + 2] for index in range(max(0, len(text) - 1)) if text[index:index + 2].strip()}
    scored: list[tuple[int, int, dict[str, Any]]] = []
    for index, event in enumerate(events):
        hay = " ".join(
            str(event.get(key) or "")
            for key in ("title", "summary", "content", "notice_action", "audience", "eligibility", "venue", "group", "sender", "evidence")
        ).lower()
        score = sum(3 for term in terms if term in hay)
        score += sum(1 for gram in grams if gram in hay)
        if score > 0:
            scored.append((score, -index, event))
    scored.sort(key=lambda pair: (pair[0], pair[1]), reverse=True)
    return [event for _score, _index, event in scored[: max(1, int(limit or 6))]]
