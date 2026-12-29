"""把一条收件箱消息提升成待办。分类和落库仍由传入的 promote 完成。"""

from __future__ import annotations

from typing import Any, Callable

from noti.domain.time import parse_iso


def promote_inbox_item(
    msg_id: Any,
    title: Any = None,
    due: Any = None,
    *,
    promote: Callable[..., dict[str, Any]],
) -> dict[str, Any]:
    """msg_id 必填且不超过 256。title 不超过 500。due 为 ISO 或空。"""
    text = str(msg_id or "").strip()
    if not text or len(text) > 256:
        raise ValueError("消息编号无效")
    if title is not None and (not isinstance(title, str) or len(title) > 500):
        raise ValueError("待办标题最多 500 个字符")
    if due is not None and due != "" and not isinstance(due, str):
        raise ValueError("截止时间格式无效")
    if due and parse_iso(due) is None:
        raise ValueError("截止时间格式无效")
    result = promote(text, title=title, due=due)
    return {
        "ok": bool(result.get("ok")),
        "task_id": result.get("task_id"),
        "error": str(result.get("error") or ""),
    }


def set_inbox_starred(
    store: Any,
    msg_id: Any,
    starred: Any,
    *,
    promote: Callable[..., dict[str, Any]],
) -> dict[str, Any]:
    """收件箱星标：加星时无对应待办就先建待办再加星；取消只去星，不删待办/通知。

    星标状态只存待办的 starred 一处，通知行经 inbox_items 联表读同一份，
    双向一致；不自动标已读（已读与星标是两件事）。
    """
    text = str(msg_id or "").strip()
    if not text or len(text) > 256:
        raise ValueError("消息编号无效")
    if type(starred) is not bool:
        raise ValueError("starred 必须是 true 或 false")
    if starred:
        result = promote(text, title=None, due=None)
        task_id = result.get("task_id")
        if not result.get("ok") or not task_id:
            return {
                "ok": False,
                "task_id": None,
                "starred": False,
                "error": str(result.get("error") or "待办未创建"),
            }
        starred_result = store.set_task_starred(int(task_id), True)
        return {
            "ok": bool(starred_result.get("ok")),
            "task_id": int(task_id),
            "starred": bool(starred_result.get("starred")),
            "error": str(starred_result.get("error") or ""),
        }
    linked = store.inbox_linked_task(text)
    if linked is None:
        return {"ok": True, "task_id": None, "starred": False, "error": ""}
    cleared = store.set_task_starred(int(linked["id"]), False)
    return {
        "ok": bool(cleared.get("ok")),
        "task_id": int(linked["id"]),
        "starred": bool(cleared.get("starred")),
        "error": str(cleared.get("error") or ""),
    }
