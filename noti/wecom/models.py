# -*- coding: utf-8 -*-
"""企业微信智能机器人回调 → 内部统一消息。"""

from __future__ import annotations

import dataclasses
import time
import uuid
from typing import Any, Mapping


@dataclasses.dataclass
class WeComEvent:
    msg_id: str
    user_id: str
    chat_id: str
    chat_type: str          # private / group
    text: str
    msg_type: str
    raw: dict[str, Any]
    timestamp: int = dataclasses.field(default_factory=lambda: int(time.time()))
    stream_id: str = ""
    is_group: bool = False
    mentioned: bool = False

    @property
    def session_key(self) -> str:
        if self.is_group:
            return f"wecom:group:{self.chat_id}:{self.user_id}"
        return f"wecom:private:{self.user_id}"


def _text_of(message_data: Mapping[str, Any]) -> str:
    msgtype = str(message_data.get("msgtype") or "")
    if msgtype == "text":
        return str((message_data.get("text") or {}).get("content") or "").strip()
    if msgtype == "mixed":
        parts = []
        for item in message_data.get("mixed", {}).get("msg_item") or []:
            if isinstance(item, Mapping) and str(item.get("msgtype")) == "text":
                parts.append(str((item.get("text") or {}).get("content") or ""))
        return " ".join(part for part in parts if part).strip()
    return ""


def normalize_ai_bot_event(
    message_data: Mapping[str, Any],
    *,
    bot_name: str = "",
    default_stream_id: str = "",
) -> WeComEvent | None:
    """企业微信智能机器人 JSON → WeComEvent；非文本消息返回 None。"""
    msgtype = str(message_data.get("msgtype") or "")
    if msgtype not in {"text", "mixed"}:
        return None
    text = _text_of(message_data)
    if not text:
        return None
    sender = message_data.get("from") if isinstance(message_data.get("from"), Mapping) else {}
    user_id = str(sender.get("userid") or sender.get("alias") or "").strip()
    if not user_id:
        return None
    chat_type = str(message_data.get("chattype") or "single").lower()
    is_group = chat_type == "group"
    chat_id = str(message_data.get("chatid") or message_data.get("conversation_id") or user_id)
    mentioned = True
    if is_group and bot_name:
        mentioned = f"@{bot_name}" in text
        text = text.replace(f"@{bot_name}", "").strip()
    msg_id = str(message_data.get("msgid") or message_data.get("msg_id") or uuid.uuid4().hex)
    stream_id = default_stream_id or f"{chat_id}_{uuid.uuid4().hex[:10]}"
    raw_time = message_data.get("msgtime") or message_data.get("create_time")
    try:
        timestamp = int(raw_time) if raw_time else int(time.time())
    except (TypeError, ValueError):
        timestamp = int(time.time())
    return WeComEvent(
        msg_id=msg_id,
        user_id=user_id,
        chat_id=chat_id,
        chat_type="group" if is_group else "private",
        text=text,
        msg_type=msgtype,
        raw=dict(message_data),
        timestamp=timestamp,
        stream_id=stream_id,
        is_group=is_group,
        mentioned=mentioned,
    )
