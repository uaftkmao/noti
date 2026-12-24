"""保存群订阅。缺行时由 update_env_file 补上，不因为全新 .env 没有这两行而失败。"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Callable, Mapping, Sequence


def merge_pinned_groups(
    existing: Sequence[Any] | None, groups: Sequence[Any]
) -> list[str]:
    """保留已有置顶顺序，再把本次订阅的群按顺序追加进去（去重）。"""
    merged: list[str] = []
    for source in (existing or (), groups or ()):
        for item in source:
            value = str(item).strip()
            if value and value not in merged:
                merged.append(value)
    return merged


def save_subscriptions(
    settings: Any,
    groups: Sequence[Any],
    aliases: Mapping[Any, Any],
    *,
    write: Callable[..., dict[str, Any]],
    pinned: Sequence[Any] | None = None,
) -> dict[str, Any]:
    selected = [str(item).strip() for item in groups if str(item).strip()]
    names = {str(key): str(value) for key, value in aliases.items() if str(key).strip()}
    env_path = Path(settings.env_file or Path.cwd() / ".env")
    updates = {
        "NOTI_GROUPS": ",".join(selected),
        "NOTI_GROUP_ALIASES": ",".join(key + "=" + value for key, value in names.items()),
    }
    pinned_clean: list[str] | None = None
    if pinned is not None:
        pinned_clean = list(dict.fromkeys(str(item).strip() for item in pinned if str(item).strip()))
        updates["NOTI_QQ_PINNED_GROUPS"] = ",".join(pinned_clean)
    result = write(env_path, updates)
    if not result.get("ok"):
        return {"ok": False, "groups": selected, "applied": False, "error": result.get("error") or ".env 写入失败"}
    settings.group_whitelist = tuple(selected)
    settings.group_aliases = names
    if pinned_clean is not None:
        settings.qq_pinned_groups = tuple(pinned_clean)
    return {"ok": True, "groups": selected, "applied": True}
