"""群名清洗、ID 形态识别与可读兜底（QQ/微信/钉钉/学习通共用）。"""

from __future__ import annotations

import re
import unicodedata
from typing import Any

_CONTROL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f]")
_ZERO_WIDTH_RE = re.compile(r"[\u200b-\u200f\ufeff]")
_BIDI_RE = re.compile(r"[\u202a-\u202e\u2066-\u2069\u061c]")
_WHITESPACE_RE = re.compile(r"\s+")
_HEX_RE = re.compile(r"^[0-9a-fA-F]{16,}$")
_CHATROOM_ID_RE = re.compile(r"@[a-z0-9._-]*chatroom$")
_ID_LIKE_WORDS = frozenset({"null", "undefined", "none", "nan"})


def clean_group_name(value: Any) -> str:
    """把数据库/接口里的原始群名归一成可展示文本；乱码或不可解码返回空串。"""
    if value is None:
        return ""
    if isinstance(value, (bytes, bytearray, memoryview)):
        try:
            text = bytes(value).decode("utf-8")
        except UnicodeDecodeError:
            return ""
    else:
        text = str(value)
    if "\ufffd" in text:
        return ""
    text = unicodedata.normalize("NFC", text)
    text = _CONTROL_RE.sub("", text)
    text = _ZERO_WIDTH_RE.sub("", text)
    text = _BIDI_RE.sub("", text)
    text = unicodedata.normalize("NFC", text)
    text = _WHITESPACE_RE.sub(" ", text).strip()
    if "\ufffd" in text:
        return ""
    return text


def is_id_like_name(name: Any, group_id: Any = "") -> bool:
    """名字是不是空、群号、内部 ID 或毫无可读字符的占位。"""
    cleaned = clean_group_name(name)
    if not cleaned:
        return True
    gid = clean_group_name(group_id)
    if gid and cleaned.casefold() == gid.casefold():
        return True
    lowered = cleaned.casefold()
    if _CHATROOM_ID_RE.search(lowered):
        return True
    if lowered.startswith("wxid_"):
        return True
    if cleaned.isdigit() and len(cleaned) >= 4:
        return True
    if _HEX_RE.fullmatch(cleaned):
        return True
    if lowered in _ID_LIKE_WORDS:
        return True
    if not any(ch.isalnum() for ch in cleaned):
        return True
    return False


def valid_group_name(value: Any, group_id: Any = "") -> str:
    """清洗后仍是可读名字就返回它，否则返回空串。"""
    cleaned = clean_group_name(value)
    if not cleaned or is_id_like_name(cleaned, group_id=group_id):
        return ""
    return cleaned


def trusted_group_name(value: Any, group_id: Any = "") -> str:
    """可信来源（微信 contact.nick_name/remark）的群名。

    这类字段本身就是群名，不是拿 ID 冒充的名字，所以纯数字（「2023」）、
    纯 emoji、日韩文等真实群名要保留；只拒绝真正像内部 ID 的形态。
    """
    cleaned = clean_group_name(value)
    if not cleaned:
        return ""
    gid = clean_group_name(group_id)
    if gid and cleaned.casefold() == gid.casefold():
        return ""
    lowered = cleaned.casefold()
    if _CHATROOM_ID_RE.search(lowered) or lowered.startswith("wxid_"):
        return ""
    if _HEX_RE.fullmatch(cleaned) or lowered in _ID_LIKE_WORDS:
        return ""
    return cleaned


def first_valid_name(*candidates: Any, group_id: Any = "") -> str:
    """按传入顺序取第一个清洗后有效的可读名字。"""
    for candidate in candidates:
        cleaned = clean_group_name(candidate)
        if cleaned and not is_id_like_name(cleaned, group_id=group_id):
            return cleaned
    return ""


def _group_tail(group_id: Any) -> str:
    raw = clean_group_name(group_id)
    if not raw:
        return ""
    base = raw.rsplit("@", 1)[0] if "@" in raw else raw
    chars = [ch for ch in base if ch.isalnum()]
    if not chars:
        return ""
    return "".join(chars[-4:])


def display_group_name(*candidates: Any, group_id: Any = "", fallback: str = "未命名群聊") -> str:
    """选第一个有效可读名；都无效时用「兜底名（尾号 XXXX）」，绝不暴露完整群号。"""
    name = first_valid_name(*candidates, group_id=group_id)
    if name:
        return name
    label = clean_group_name(fallback) or "未命名群聊"
    tail = _group_tail(group_id)
    if not tail:
        return label
    return f"{label}（尾号 {tail}）"
