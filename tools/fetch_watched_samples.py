#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""把「关注源」（NOTICEHUB_GROUPS 里的 QQ 群）最近的历史消息抓成本地样本。

只走 NapCat 的 OneBot HTTP 接口，不碰数据库、不改运行中的服务。

    python tools/fetch_watched_samples.py --max-per-group 2000 --since-days 90

输出：
    <out>/watched_messages.jsonl   一条消息一行，字段已归一化
    <out>/watched_messages.md      按群、按时间排好的可读样本
    <out>/watched_groups.json      群号 / 群名 / 抓到条数 / 时间范围

设计约束：
    * 分页用 `message_seq` + `reverseOrder=True` 往前翻，直到空页 / 时间早于窗口 / 达到上限。
    * 时间统一输出 +08:00 ISO 字符串；原文另存 raw_message，便于复核 CQ 码。
    * token 只从 .env 读取，不写进任何输出文件。
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import re
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Iterable

TZ = dt.timezone(dt.timedelta(hours=8))

_CQ_RE = re.compile(r"\[CQ:([a-zA-Z0-9_.-]+)((?:,[^\]]*)?)\]")

# CQ 码里常见类型 → 可读占位符。未知类型保留 [类型] 方便回查。
_CQ_LABEL = {
    "at": "@{qq}",
    "image": "[图片]",
    "face": "[表情]",
    "reply": "[回复]",
    "file": "[文件:{file}]",
    "record": "[语音]",
    "video": "[视频]",
    "forward": "[合并转发]",
    "json": "[卡片]",
    "xml": "[卡片]",
    "mface": "[表情]",
    "dice": "[骰子]",
    "rps": "[猜拳]",
    "poke": "[戳一戳]",
    "markdown": "[markdown]",
}


def read_env(path: Path) -> dict[str, str]:
    env: dict[str, str] = {}
    if not path.is_file():
        return env
    for raw in path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        env[key.strip()] = value.strip().strip('"').strip("'")
    return env


class OneBot:
    def __init__(self, base: str, token: str, timeout: float = 30.0) -> None:
        self.base = base.rstrip("/")
        self.token = token
        self.timeout = timeout

    def call(self, action: str, payload: dict[str, Any] | None = None) -> Any:
        body = json.dumps(payload or {}, ensure_ascii=False).encode("utf-8")
        request = urllib.request.Request(
            f"{self.base}/{action}",
            data=body,
            headers={
                "Content-Type": "application/json",
                "Authorization": f"Bearer {self.token}",
            },
        )
        with urllib.request.urlopen(request, timeout=self.timeout) as response:
            data = json.loads(response.read().decode("utf-8", errors="replace"))
        if data.get("retcode") not in (0, None):
            raise RuntimeError(f"{action} 失败: {data.get('retcode')} {data.get('message') or data.get('wording') or ''}")
        return data.get("data")


def cq_to_text(raw: str) -> str:
    def repl(match: re.Match[str]) -> str:
        kind = match.group(1)
        params = dict(
            item.split("=", 1) for item in match.group(2).lstrip(",").split(",") if "=" in item
        )
        template = _CQ_LABEL.get(kind, f"[{kind}]")
        try:
            return template.format(**params)
        except (KeyError, IndexError):
            return template.replace("{qq}", params.get("qq", ""))

    text = _CQ_RE.sub(repl, raw or "")
    text = text.replace("&#91;", "[").replace("&#93;", "]").replace("&#44;", ",")
    text = text.replace("&amp;", "&").replace("&lt;", "<").replace("&gt;", ">")
    return re.sub(r"[ \t]+", " ", text).strip()


def iso_time(epoch: Any) -> str:
    try:
        return dt.datetime.fromtimestamp(int(epoch), TZ).isoformat(timespec="seconds")
    except (TypeError, ValueError, OSError):
        return ""


def sender_of(message: dict[str, Any]) -> tuple[str, str]:
    sender = message.get("sender") or {}
    name = str(sender.get("card") or sender.get("nickname") or "").strip()
    return str(sender.get("user_id") or message.get("user_id") or ""), name


def segment_summary(message: dict[str, Any]) -> list[dict[str, Any]]:
    segments = message.get("message")
    if not isinstance(segments, list):
        return []
    result: list[dict[str, Any]] = []
    for segment in segments:
        if not isinstance(segment, dict):
            continue
        kind = str(segment.get("type") or "")
        data = segment.get("data") if isinstance(segment.get("data"), dict) else {}
        keep = {"type": kind}
        for key in ("file", "file_id", "file_size", "url", "qq", "text"):
            value = data.get(key)
            if value:
                keep[key] = str(value)[:400]
        result.append(keep)
    return result


def normalize(message: dict[str, Any], group_id: str, group_name: str) -> dict[str, Any]:
    raw = str(message.get("raw_message") or "")
    sender_id, sender_name = sender_of(message)
    return {
        "platform": "QQ",
        "group_id": str(message.get("group_id") or group_id),
        "group_name": str(message.get("group_name") or group_name),
        "message_id": str(message.get("message_id") or ""),
        "message_seq": str(message.get("message_seq") or ""),
        "ts": iso_time(message.get("time")),
        "sender_id": sender_id,
        "sender_name": sender_name,
        "role": str((message.get("sender") or {}).get("role") or ""),
        "text": cq_to_text(raw),
        "raw_message": raw,
        "segments": segment_summary(message),
        "source": "napcat",
    }


def fetch_group(
    bot: OneBot,
    group_id: str,
    group_name: str,
    *,
    max_messages: int,
    since: dt.datetime | None,
    page_size: int,
    pause: float,
) -> list[dict[str, Any]]:
    """先按 max_messages 一次性要；NapCat 单次能返回上万条。

    只有「恰好拿满」且还想要更多时才回翻。`message_seq` 是消息 id 不是连续序号，
    回翻遇到「消息不存在」是常态，直接停止，不把整组判失败。
    """

    def take(messages: Iterable[Any]) -> int:
        added = 0
        for message in messages:
            if not isinstance(message, dict):
                continue
            key = str(message.get("message_id") or message.get("message_seq") or "")
            if not key or key in seen:
                continue
            epoch = message.get("time")
            if since is not None and isinstance(epoch, (int, float)):
                if dt.datetime.fromtimestamp(int(epoch), TZ) < since:
                    continue
            seen.add(key)
            rows.append(normalize(message, group_id, group_name))
            added += 1
        return added

    rows: list[dict[str, Any]] = []
    seen: set[str] = set()
    try:
        page = bot.call("get_group_msg_history", {"group_id": int(group_id), "count": max_messages}) or []
    except RuntimeError as error:
        # 空群 / 无权限时 NapCat 会报「消息undefined不存在」，按空历史处理。
        print(f"    （无历史：{error}）")
        return []
    messages = page.get("messages") if isinstance(page, dict) else page
    take(messages or [])
    exhausted = len(messages or []) < max_messages

    # 回翻兜底：只在一页拿满、仍有额度时尝试。
    seq: int | None = None
    while not exhausted and messages and len(rows) < max_messages:
        oldest = messages[0] if isinstance(messages, list) and messages else None
        candidate = oldest.get("message_seq") if isinstance(oldest, dict) else None
        if candidate in (None, seq):
            break
        seq = int(candidate)
        try:
            page = bot.call(
                "get_group_msg_history",
                {"group_id": int(group_id), "count": min(page_size, max_messages - len(rows)),
                 "message_seq": seq, "reverseOrder": True},
            ) or []
        except RuntimeError:
            break
        messages = page.get("messages") if isinstance(page, dict) else page
        if not take(messages or []):
            break
        if pause:
            time.sleep(pause)
    rows.sort(key=lambda row: row["ts"])
    return rows[-max_messages:]


def write_markdown(path: Path, rows: Iterable[dict[str, Any]]) -> None:
    groups: dict[str, list[dict[str, Any]]] = {}
    for row in rows:
        groups.setdefault(row["group_name"] or row["group_id"], []).append(row)
    lines = ["# 关注源消息样本", ""]
    for name, items in sorted(groups.items(), key=lambda pair: -len(pair[1])):
        lines.append(f"## {name}（{items[0]['group_id']}）· {len(items)} 条")
        lines.append("")
        for row in items:
            stamp = row["ts"][5:16].replace("T", " ")
            who = row["sender_name"] or row["sender_id"]
            text = row["text"].replace("\n", " ⏎ ")
            if len(text) > 300:
                text = text[:299] + "…"
            lines.append(f"- `{stamp}` **{who}**：{text}")
        lines.append("")
    path.write_text("\n".join(lines), encoding="utf-8")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="抓取关注群最近历史消息，生成规则设计样本")
    parser.add_argument("--env", default=str(Path(__file__).resolve().parents[1] / ".env"))
    parser.add_argument("--out", default="")
    parser.add_argument("--max-per-group", type=int, default=2000)
    parser.add_argument("--since-days", type=int, default=0, help="0 表示不按时间截断，只按条数")
    parser.add_argument("--page-size", type=int, default=100)
    parser.add_argument("--pause", type=float, default=0.3)
    parser.add_argument("--groups", default="", help="覆盖 NOTICEHUB_GROUPS，逗号分隔")
    args = parser.parse_args(argv)

    env = read_env(Path(args.env))
    base = env.get("QQ_DIGEST_NAPCAT_API_URL") or "http://127.0.0.1:3001"
    token = env.get("QQ_DIGEST_ONEBOT_TOKEN") or ""
    groups = [item.strip() for item in (args.groups or env.get("NOTICEHUB_GROUPS", "")).split(",") if item.strip()]
    if not groups:
        print("没有关注群：NOTICEHUB_GROUPS 为空", file=sys.stderr)
        return 2

    stamp = dt.datetime.now(TZ).strftime("%Y%m%d_%H%M%S")
    out = Path(args.out) if args.out else Path(__file__).resolve().parents[2] / "_artifacts" / f"qq-samples-{stamp}"
    out.mkdir(parents=True, exist_ok=True)
    since = dt.datetime.now(TZ) - dt.timedelta(days=args.since_days) if args.since_days > 0 else None

    bot = OneBot(base, token)
    try:
        listing = bot.call("get_group_list") or []
    except (urllib.error.URLError, RuntimeError) as error:
        print(f"连不上 NapCat：{error}", file=sys.stderr)
        return 3
    names = {str(item.get("group_id")): str(item.get("group_name") or "") for item in listing if isinstance(item, dict)}

    all_rows: list[dict[str, Any]] = []
    summary: list[dict[str, Any]] = []
    for group_id in groups:
        name = names.get(group_id, group_id)
        print(f"[+] {name}（{group_id}）…", flush=True)
        try:
            rows = fetch_group(
                bot,
                group_id,
                name,
                max_messages=args.max_per_group,
                since=since,
                page_size=args.page_size,
                pause=args.pause,
            )
        except (urllib.error.URLError, RuntimeError) as error:
            print(f"    ! 失败：{error}", file=sys.stderr)
            summary.append({"group_id": group_id, "group_name": name, "count": 0, "error": str(error)})
            continue
        all_rows.extend(rows)
        summary.append(
            {
                "group_id": group_id,
                "group_name": name,
                "count": len(rows),
                "first": rows[0]["ts"] if rows else "",
                "last": rows[-1]["ts"] if rows else "",
            }
        )
        print(f"    {len(rows)} 条")

    all_rows.sort(key=lambda row: (row["group_id"], row["ts"]))
    with (out / "watched_messages.jsonl").open("w", encoding="utf-8") as handle:
        for row in all_rows:
            handle.write(json.dumps(row, ensure_ascii=False) + "\n")
    write_markdown(out / "watched_messages.md", all_rows)
    (out / "watched_groups.json").write_text(
        json.dumps({"generated_at": dt.datetime.now(TZ).isoformat(timespec="seconds"), "groups": summary}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    print(f"\n共 {len(all_rows)} 条 → {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
