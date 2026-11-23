# -*- coding: utf-8 -*-
"""AI 接入策略：只把「规则层拿不准的事件」送给模型，并压小提示词、做缓存和校验。

目标：
1. 降成本：本地规则先判，只有低置信/冲突/条件型事件才走 AI；按预算分批，单次最多 N 条。
2. 提智商：输入是事件卡片而不是原始长消息；要求模型引用原文证据，禁止新增事实。
3. 可回退：模型输出逐字段校验，伪造证据/乱改类别/编时间一律拒绝，保留本地判断。

不直接依赖具体数据库；缓存用独立的 SQLite 文件，调用方传 settings 即可。
"""

from __future__ import annotations

import dataclasses
import datetime as dt
import hashlib
import json
import math
import os
import re
import sqlite3
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping, Sequence

from noticehub.llm_json import parse_json
from noticehub.retry import LLMRequestError, call_with_retries, llm_should_retry

PROMPT_VERSION = "ai-policy-v1"
TZ = dt.timezone(dt.timedelta(hours=8))

CATEGORIES = frozenset({
    "homework", "exam", "meeting", "volunteer", "material", "fee",
    "survey", "activity", "announcement", "other",
})
ACTION_CLASSES = frozenset({"mandatory", "optional", "info", "unknown"})
RELEVANCES = frozenset({"related", "unrelated", "unknown"})
DEADLINE_KINDS = frozenset({"submit", "register", "feedback", "attend", "unknown"})

SYSTEM_PROMPT = """你是校园通知事件审核器。输入是规则层已经抽取好的事件卡片，每张卡包含 id、原文、本地草稿。

你的任务只有四个：
1. 修正 action（用户要做什么）。
2. 修正 action_class：mandatory=必须做；optional=自愿参加/招募/竞赛/征稿；info=仅知悉；unknown=证据不足。
3. 修正 relevance：related=与本人相关；unrelated=明确不适用；unknown=缺信息，需人工确认。
4. 修正 deadline 和 deadline_kind，但只能引用原文里出现的时间。

硬约束：
- 不得新增原文没有的时间、地点、对象、链接、金额。
- 原文没写截止时间就返回空字符串，不要按「活动时间」补截止。
- 只有出现明确指令（请/务必/必须/须/需/要求/按时）且出现任务动词（提交/填写/报名/参加/缴费/确认/上传/领取/签到）时，才能判 mandatory。
- 出现「自愿/欢迎/招募/有意向/想参加/征稿/知识竞赛/可获得」且没有「必须参加/务必参加/不得缺席」时，判 optional。
- 只写「各体委/青委/支书/组长」而无法确认本人身份时，relevance 判 unknown，不要猜 related。
- 每个修改都必须给出 evidence_span，必须是原文的连续片段；否则不要改。
- 不确定就保留草稿，confidence 低于 0.6 的修改不会被采纳。
- 用户偏好：更怕漏报，不确定时保留 B/related，不要轻易判 E/unrelated；摘要最终要一句话，保留群名、发送者、截止时间、地点和链接。

只输出 JSON，不要解释。格式：
{"items":[{"id":"...","action":"...","action_class":"mandatory|optional|info|unknown","relevance":"related|unrelated|unknown","deadline":"YYYY-MM-DDTHH:MM+08:00 或 空串","deadline_kind":"submit|register|feedback|attend|unknown","audience":["..."],"confidence":0.0,"evidence_span":"...","reason":"..."}]}
"""

# 少量 few-shot 只给边界，不给长文，控制 token。
FEW_SHOT = """示例：
输入卡：{"id":"E1","text":"请全体2024级同学于11月18日16:00前填写体测反馈表。","draft":{"category":"material","action_class":"unknown","relevance":"related","deadline":""}}
输出：{"items":[{"id":"E1","action":"填写体测反馈表","action_class":"mandatory","relevance":"related","deadline":"2026-11-18T16:00+08:00","deadline_kind":"feedback","audience":["2024级","全体"],"confidence":0.92,"evidence_span":"请全体2024级同学于11月18日16:00前填写体测反馈表","reason":"明确对象+任务动词+截止时间"}]}

输入卡：{"id":"E2","text":"现招募5名志愿者，明天18:00截止，欢迎报名。","draft":{"category":"volunteer","action_class":"mandatory","relevance":"related","deadline":""}}
输出：{"items":[{"id":"E2","action":"报名志愿者","action_class":"optional","relevance":"related","deadline":"2026-11-23T18:00+08:00","deadline_kind":"register","audience":[],"confidence":0.9,"evidence_span":"现招募5名志愿者，明天18:00截止，欢迎报名","reason":"招募+欢迎报名，属于自愿参与"}]}

输入卡：{"id":"E3","text":"请各体委通知到位：体测问题反馈于11月18日16:00前填写。","draft":{"category":"material","action_class":"mandatory","relevance":"related","deadline":""}}
输出：{"items":[{"id":"E3","action":"通知本班同学填写体测反馈","action_class":"mandatory","relevance":"unknown","deadline":"2026-11-18T16:00+08:00","deadline_kind":"feedback","audience":["体委"],"confidence":0.86,"evidence_span":"请各体委通知到位","reason":"对象是体委，本人身份未知"}]}
"""


@dataclasses.dataclass
class AiBudget:
    max_items: int = 12
    max_calls: int = 1
    max_prompt_chars: int = 6000
    max_tokens: int = 1200
    min_confidence: float = 0.72
    cache_ttl_hours: int = 72
    timeout: int = 60
    temperature: float = 0.0


@dataclasses.dataclass
class AiStats:
    total: int = 0
    candidates: int = 0
    sent: int = 0
    cache_hits: int = 0
    batches: int = 0
    calls: int = 0
    skipped_confident: int = 0
    skipped_budget: int = 0
    applied: int = 0
    rejected: int = 0
    prompt_chars: int = 0
    estimated_tokens: int = 0
    model: str = ""
    error: str = ""

    def as_dict(self) -> dict[str, Any]:
        return dataclasses.asdict(self)


def estimate_tokens(text: str) -> int:
    """中文按 1.6 字/token，其它按 4 字符/token，故意偏保守。"""
    cjk = len(re.findall(r"[\u4e00-\u9fff]", text or ""))
    other = max(0, len(text or "") - cjk)
    return int(math.ceil(cjk / 1.6 + other / 4))


def _norm(text: str) -> str:
    return re.sub(r"\s+", "", str(text or "")).lower()


def _parse_dt(value: Any) -> dt.datetime | None:
    if isinstance(value, dt.datetime):
        return value if value.tzinfo else value.replace(tzinfo=TZ)
    text = str(value or "").strip()
    if not text:
        return None
    try:
        parsed = dt.datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=TZ)


def _jsonable(value: Any) -> Any:
    """把 datetime 等对象转成可写缓存的 JSON 值。"""
    if isinstance(value, dt.datetime):
        return value.isoformat(timespec="minutes")
    if isinstance(value, Mapping):
        return {str(key): _jsonable(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_jsonable(item) for item in value]
    return value


def _event_class(event: Any) -> str:
    try:
        from .rules_v2 import final_class

        return final_class(event)
    except Exception:
        return "B"


def event_card(event: Any) -> dict[str, Any]:
    """把事件压成模型真正需要的字段，不传完整 300 字原文。"""
    deadline = getattr(getattr(event, "deadline", None), "value", None)
    return {
        "id": str(getattr(event, "event_id", "")),
        "text": str(getattr(event, "evidence", ""))[:140],
        "draft": {
            "category": str(getattr(event, "category", "")),
            "action": str(getattr(event, "action", ""))[:80],
            "action_class": str(getattr(event, "action_class", "")),
            "relevance": str(getattr(event, "relevance", "")),
            "deadline": deadline.isoformat(timespec="minutes") if isinstance(deadline, dt.datetime) else "",
            "deadline_kind": str(getattr(getattr(event, "deadline", None), "kind", "")),
            "audience": list(getattr(event, "audience", []) or [])[:6],
            "confidence": float(getattr(event, "confidence", 0.5) or 0.5),
        },
        "hints": _hints(event),
    }


def _hints(event: Any) -> list[str]:
    hints: list[str] = []
    if getattr(event, "needs_review", False):
        hints.append("规则层标记待核验")
    if getattr(event, "status", "") == "updated":
        hints.append("有更新")
    if getattr(getattr(event, "deadline", None), "unresolved", ""):
        hints.append("时间未落地")
    if getattr(event, "relevance", "") == "unknown":
        hints.append("适用性未知")
    if getattr(event, "action_class", "") == "unknown":
        hints.append("行动性质未知")
    return hints[:4]


def needs_ai_event(event: Any, budget: AiBudget | None = None) -> bool:
    """规则层越确定，越不花 AI 的钱。"""
    budget = budget or AiBudget()
    if getattr(event, "status", "") == "cancelled":
        return False
    if getattr(event, "relevance", "") == "unrelated":
        return False
    cls = _event_class(event)
    # C/D/E 不送：可选活动和纯知悉内容，AI 改了也不会进 A 类。
    if cls not in {"A", "B"}:
        return False
    confidence = float(getattr(event, "confidence", 0.5) or 0.5)
    action_class = str(getattr(event, "action_class", ""))
    relevance = str(getattr(event, "relevance", ""))
    category = str(getattr(event, "category", ""))
    deadline = getattr(event, "deadline", None)
    unresolved = bool(getattr(deadline, "unresolved", ""))

    if cls == "A":
        # A 只在「时间没落地 / 置信度偏低 / 归到 other」时复核，避免为确定事项付费。
        return unresolved or confidence < 0.6 or category in {"other", "attachment"}

    # B：优先处理「可能漏掉必须做」的歧义；可选活动且对象未知的直接跳过。
    if action_class == "unknown":
        return True
    if relevance == "unknown" and action_class in {"mandatory", "unknown"}:
        return True
    if unresolved:
        return True
    if category in {"other", "attachment"} and confidence < 0.7:
        return True
    if action_class == "mandatory" and confidence < 0.8:
        return True
    return False


def _value_score(event: Any, now: dt.datetime) -> float:
    """同样 20 个名额，优先送「可能改变最终分类」的事件。"""
    cls = _event_class(event)
    score = 60.0 if cls == "B" else 40.0
    if getattr(event, "relevance", "") == "unknown":
        score += 20
    if getattr(event, "action_class", "") == "unknown":
        score += 15
    if getattr(getattr(event, "deadline", None), "unresolved", ""):
        score += 15
    if getattr(event, "category", "") in {"other", "attachment"}:
        score += 8
    try:
        from .rules_v2 import priority_of

        score += priority_of(event, now) / 20.0
    except Exception:
        pass
    return score


def build_prompt(cards: Sequence[Mapping[str, Any]]) -> str:
    payload = json.dumps(list(cards), ensure_ascii=False, separators=(",", ":"))
    return SYSTEM_PROMPT + "\n" + FEW_SHOT + "\n待审核事件：\n" + payload


def _pack_batches(cards: Sequence[Mapping[str, Any]], budget: AiBudget) -> list[list[Mapping[str, Any]]]:
    overhead = len(SYSTEM_PROMPT) + len(FEW_SHOT) + 200
    batches: list[list[Mapping[str, Any]]] = []
    current: list[Mapping[str, Any]] = []
    used = overhead
    for card in cards:
        chunk = len(json.dumps(card, ensure_ascii=False))
        if current and used + chunk > budget.max_prompt_chars:
            batches.append(current)
            current = []
            used = overhead
        current.append(card)
        used += chunk
    if current:
        batches.append(current)
    return batches[: max(1, budget.max_calls)]


class AiCache:
    """按「卡片内容 + 模型 + 提示词版本」缓存补丁，跨进程可用。"""

    def __init__(self, path: Path, ttl_hours: int = 72) -> None:
        self.path = Path(path)
        self.ttl = dt.timedelta(hours=max(1, ttl_hours))
        self.path.parent.mkdir(parents=True, exist_ok=True)
        connection = self._connect()
        try:
            connection.execute(
                "CREATE TABLE IF NOT EXISTS ai_cache (key TEXT PRIMARY KEY, value TEXT NOT NULL, created_at TEXT NOT NULL)"
            )
            connection.commit()
        finally:
            connection.close()

    def _connect(self) -> sqlite3.Connection:
        return sqlite3.connect(self.path, timeout=5)

    @staticmethod
    def key(card: Mapping[str, Any], model: str) -> str:
        payload = json.dumps({"v": PROMPT_VERSION, "model": model, "card": card}, ensure_ascii=False, sort_keys=True)
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()

    def get(self, key: str) -> dict[str, Any] | None:
        connection = self._connect()
        try:
            row = connection.execute("SELECT value, created_at FROM ai_cache WHERE key = ?", (key,)).fetchone()
        finally:
            connection.close()
        if not row:
            return None
        try:
            created = dt.datetime.fromisoformat(row[1])
        except ValueError:
            return None
        if dt.datetime.now(TZ) - created > self.ttl:
            return None
        try:
            value = json.loads(row[0])
        except json.JSONDecodeError:
            return None
        return value if isinstance(value, dict) else None

    def set(self, key: str, patch: Mapping[str, Any]) -> None:
        connection = self._connect()
        try:
            connection.execute(
                "INSERT OR REPLACE INTO ai_cache (key, value, created_at) VALUES (?, ?, ?)",
                (
                    key,
                    json.dumps(_jsonable(dict(patch)), ensure_ascii=False),
                    dt.datetime.now(TZ).isoformat(timespec="seconds"),
                ),
            )
            connection.commit()
        finally:
            connection.close()


def _validate_event_patch(event: Any, patch: Mapping[str, Any], model_confidence: float) -> tuple[dict[str, Any], str]:
    """只保留能被原文支撑的字段；返回（干净补丁, 拒绝原因）。"""
    text = str(getattr(event, "evidence", ""))
    span = str(patch.get("evidence_span") or "").strip()
    if not span:
        return {}, "缺少 evidence_span"
    if _norm(span) not in _norm(text):
        return {}, "evidence_span 不在原文中"

    clean: dict[str, Any] = {}
    category = str(patch.get("category") or "").strip()
    if category in CATEGORIES:
        clean["category"] = category
    action_class = str(patch.get("action_class") or "").strip()
    if action_class in ACTION_CLASSES:
        old = str(getattr(event, "action_class", ""))
        if old != action_class:
            if action_class == "optional" and not _has_any(text, ("自愿", "欢迎", "招募", "有意向", "想参加", "征稿", "知识竞赛", "可获得", "即可")):
                return {}, "改成 optional 但原文没有自愿/招募证据"
            if action_class == "mandatory" and (action_class == "mandatory") and not (
                _has_any(text, ("请", "务必", "必须", "须", "需", "要求", "按时")) and _has_task(text)
            ):
                return {}, "改成 mandatory 但原文没有明确指令+任务动词"
        clean["action_class"] = action_class

    relevance = str(patch.get("relevance") or "").strip()
    if relevance in RELEVANCES:
        if relevance == "unrelated" and not _has_any(text, ("2025级", "2026级", "其他学院", "研究生", "专科生", "非本院")):
            return {}, "改成 unrelated 但原文没有排除性对象"
        clean["relevance"] = relevance

    raw_deadline = str(patch.get("deadline") or "").strip()
    if raw_deadline:
        deadline = _parse_dt(raw_deadline)
        if deadline is None:
            return {}, "deadline 不是合法 ISO 时间"
        if not _has_time_evidence(text, span):
            return {}, "deadline 在原文找不到对应时间"
        clean["deadline"] = deadline
        kind = str(patch.get("deadline_kind") or "").strip()
        if kind in DEADLINE_KINDS:
            clean["deadline_kind"] = kind

    action = str(patch.get("action") or "").strip()
    if action and len(action) <= 80:
        clean["action"] = action

    audience = patch.get("audience")
    if isinstance(audience, list):
        values = [str(item).strip() for item in audience if str(item).strip()][:6]
        if values:
            clean["audience"] = values

    confidence = float(patch.get("confidence") or model_confidence or 0.0)
    clean["confidence"] = round(max(0.0, min(0.95, confidence)), 2)
    clean["reason"] = str(patch.get("reason") or "AI 审核")[:120]
    clean["evidence_span"] = span[:120]
    return clean, ""


def _has_any(text: str, words: Iterable[str]) -> bool:
    return any(word in text for word in words)


def _has_task(text: str) -> bool:
    try:
        from .rules_v2 import TASK_VERBS

        return any(verb in text for verb in TASK_VERBS)
    except Exception:
        return _has_any(text, ("提交", "填写", "报名", "参加", "缴费", "确认", "上传", "领取", "签到"))


def _has_time_evidence(text: str, span: str) -> bool:
    target = span or text
    return bool(re.search(r"\d{1,2}\s*月\s*\d{1,2}\s*日|\d{4}[-/]\d{1,2}[-/]\d{1,2}|\d{1,2}\s*[:：]\s*\d{2}|\d{1,2}\s*点", target))


def apply_event_patch(event: Any, patch: Mapping[str, Any]) -> None:
    from .rules_v2 import Deadline

    if "category" in patch:
        event.category = patch["category"]
    if "action_class" in patch:
        event.action_class = patch["action_class"]
    if "relevance" in patch:
        event.relevance = patch["relevance"]
    if "action" in patch:
        event.action = patch["action"]
    if "audience" in patch:
        event.audience = list(patch["audience"])
    if "deadline" in patch:
        event.deadline = Deadline(
            patch["deadline"],
            str(patch.get("deadline_kind") or "submit"),
            str(patch.get("evidence_span") or ""),
            "minute",
        )
    event.confidence = float(patch.get("confidence") or event.confidence)
    event.needs_review = (
        event.relevance != "related"
        or event.action_class == "unknown"
        or bool(getattr(getattr(event, "deadline", None), "unresolved", ""))
    )
    reason = str(patch.get("reason") or "").strip()
    if reason:
        event.reasons.append("AI：" + reason)


def _complete_http(
    prompt: str,
    *,
    settings: Any,
    model: str,
    max_tokens: int,
    timeout: int,
) -> str:
    endpoint = str(getattr(settings, "dashscope_endpoint", "") or "").strip()
    if not endpoint:
        endpoint = "https://dashscope.aliyuncs.com/compatible-mode/v1/chat/completions"
    api_key = str(getattr(settings, "dashscope_api_key", "") or "").strip()
    body: dict[str, Any] = {
        "model": model,
        "temperature": 0.0,
        "max_tokens": max_tokens,
        "messages": [{"role": "user", "content": prompt}],
    }
    local = "127.0.0.1" in endpoint or "localhost" in endpoint
    if local:
        body["think"] = False
        body["reasoning_effort"] = "none"
    else:
        body["response_format"] = {"type": "json_object"}
    headers = {"Content-Type": "application/json"}
    if api_key:
        headers["Authorization"] = "Bearer " + api_key

    def once() -> str:
        try:
            request = urllib.request.Request(
                endpoint,
                data=json.dumps(body, ensure_ascii=False).encode("utf-8"),
                headers=headers,
                method="POST",
            )
            with urllib.request.urlopen(request, timeout=timeout) as response:
                payload = json.loads(response.read().decode("utf-8", "replace"))
            return str(payload["choices"][0]["message"]["content"])
        except urllib.error.HTTPError as error:
            # 有些兼容端点不认 response_format；去掉再试一次。
            if error.code == 400 and "response_format" in body:
                body.pop("response_format", None)
                raise LLMRequestError("模型不认 response_format，重试", status=0) from error
            raise LLMRequestError(f"LLM HTTP {error.code}", status=error.code) from error
        except urllib.error.URLError as error:
            raise LLMRequestError(f"LLM 网络错误: {error}") from error
        except (KeyError, IndexError, TypeError) as error:
            raise LLMRequestError("LLM 返回结构不认识") from error

    return str(call_with_retries(once, retries=1, backoff=1.0, should_retry=llm_should_retry, label="AI 事件审核"))


def _complete_codebuddy(prompt: str, *, settings: Any, timeout: int) -> str:
    import qq_digest

    schema = {"type": "object", "properties": {"items": {"type": "array"}}, "required": ["items"]}
    data = qq_digest.run_codebuddy(
        prompt,
        json.dumps(schema, ensure_ascii=False),
        cli=str(getattr(settings, "codebuddy_cli", "") or ""),
        timeout=timeout,
    )
    return json.dumps(data, ensure_ascii=False)


def _default_complete(settings: Any) -> Callable[..., str]:
    backend = str(getattr(settings, "llm_backend", "auto") or "auto").lower()
    if backend in {"codebuddy", "cli"}:
        return lambda prompt, **kw: _complete_codebuddy(prompt, settings=settings, timeout=kw.get("timeout", 60))
    return lambda prompt, **kw: _complete_http(prompt, settings=settings, **kw)


def _cache_path(settings: Any) -> Path:
    data_dir = getattr(settings, "data_dir", None)
    if data_dir:
        return Path(data_dir) / "ai_cache.sqlite3"
    return Path.cwd() / "data" / "ai_cache.sqlite3"


def refine_events(
    events: Sequence[Any],
    settings: Any,
    *,
    complete: Callable[..., str] | None = None,
    cache: AiCache | None = None,
    budget: AiBudget | None = None,
    dry_run: bool = False,
) -> tuple[list[Any], AiStats]:
    """只审核规则层拿不准的事件；返回（事件, 统计）。失败保留本地判断。"""
    budget = budget or AiBudget(
        max_items=max(1, int(getattr(settings, "llm_ai_max_items", 20) or 20)),
        max_calls=max(1, int(getattr(settings, "llm_ai_max_calls", 2) or 2)),
        max_prompt_chars=max(2000, int(getattr(settings, "llm_ai_prompt_chars", 9000) or 9000)),
        cache_ttl_hours=max(1, int(getattr(settings, "llm_ai_cache_hours", 72) or 72)),
        timeout=max(10, int(getattr(settings, "llm_timeout", 60) or 60)),
    )
    stats = AiStats(total=len(events))
    model = str(getattr(settings, "llm_fast_model", "") or getattr(settings, "dashscope_model", "qwen-plus"))
    stats.model = model

    candidates: list[Any] = []
    for event in events:
        if needs_ai_event(event, budget):
            candidates.append(event)
        else:
            stats.skipped_confident += 1
    stats.candidates = len(candidates)
    if not candidates:
        return list(events), stats

    # 先送「最可能改变分类」的事件；预算外的留在本地。
    now = dt.datetime.now(TZ)
    candidates.sort(key=lambda event: _value_score(event, now), reverse=True)
    if len(candidates) > budget.max_items:
        stats.skipped_budget = len(candidates) - budget.max_items
        candidates = candidates[: budget.max_items]

    cache = cache or AiCache(_cache_path(settings), budget.cache_ttl_hours)
    pending: list[Any] = []
    for event in candidates:
        key = AiCache.key(event_card(event), model)
        cached = cache.get(key)
        if cached:
            patched, _reason = _validate_event_patch(event, cached, float(cached.get("confidence") or 0.8))
            if patched:
                apply_event_patch(event, patched)
                stats.cache_hits += 1
                stats.applied += 1
                continue
        pending.append(event)

    if dry_run or not pending:
        cards = [event_card(event) for event in pending]
        batches = _pack_batches(cards, budget)
        stats.batches = len(batches)
        stats.prompt_chars = len(build_prompt(batches[0])) if batches else 0
        stats.estimated_tokens = estimate_tokens(build_prompt(batches[0])) if batches else 0
        return list(events), stats

    caller = complete or _default_complete(settings)
    cards_by_id = {str(getattr(event, "event_id", "")): event for event in pending}
    batches = _pack_batches([event_card(event) for event in pending], budget)
    stats.batches = len(batches)
    for batch in batches:
        prompt = build_prompt(batch)
        stats.prompt_chars += len(prompt)
        stats.estimated_tokens += estimate_tokens(prompt)
        stats.calls += 1
        try:
            raw = caller(prompt, model=model, max_tokens=min(2000, 120 + 90 * len(batch)), timeout=budget.timeout)
            payload = parse_json(raw, expect="object")
            items = payload.get("items") if isinstance(payload, Mapping) else None
            if not isinstance(items, list):
                raise ValueError("模型输出缺少 items")
        except Exception as error:  # noqa: BLE001 - AI 失败不能拖垮日报
            stats.error = str(error)[:200]
            continue
        by_id = {str(item.get("id") or ""): item for item in items if isinstance(item, Mapping)}
        for card in batch:
            event_id = str(card.get("id") or "")
            event = cards_by_id.get(event_id)
            patch = by_id.get(event_id)
            if event is None or patch is None:
                stats.rejected += 1
                continue
            clean, reason = _validate_event_patch(event, patch, float(patch.get("confidence") or 0.0))
            if not clean:
                stats.rejected += 1
                continue
            if float(clean.get("confidence") or 0.0) < 0.6:
                stats.rejected += 1
                continue
            apply_event_patch(event, clean)
            cache.set(AiCache.key(card, model), clean)
            stats.applied += 1
    stats.sent = len(pending)
    return list(events), stats


# --------------------------------------------------------------------------
# 旧摘要 items 的兼容路径
# --------------------------------------------------------------------------


def item_card(item: Mapping[str, Any]) -> dict[str, Any]:
    message = item.get("message")
    text = str(getattr(message, "text", "") or item.get("text") or item.get("summary") or "")
    deadline = item.get("deadline_dt") or item.get("deadline")
    return {
        "id": str(item.get("msg_id") or item.get("event_id") or hashlib.sha1(text.encode()).hexdigest()[:10]),
        "text": text[:200],
        "draft": {
            "summary": str(item.get("summary") or "")[:80],
            "action": str(item.get("action") or "")[:80],
            "category": str(item.get("category") or "info"),
            "deadline": deadline.isoformat(timespec="minutes") if isinstance(deadline, dt.datetime) else "",
            "confidence": float(item.get("confidence") or 0.5),
        },
    }


def needs_ai_item(item: Mapping[str, Any], budget: AiBudget | None = None) -> bool:
    budget = budget or AiBudget()
    category = str(item.get("category") or "info")
    confidence = float(item.get("confidence") or 0.5)
    if category == "info" and confidence >= 0.75:
        return False
    if category in {"urgent", "action"} and confidence >= 0.82:
        return False
    return bool(
        item.get("needs_review")
        or category in {"info", "academic"}
        or confidence < budget.min_confidence
        or not item.get("deadline_dt")
    )


def apply_item_patch(item: Mapping[str, Any], patch: Mapping[str, Any]) -> dict[str, Any]:
    updated = dict(item)
    for key in ("summary", "action", "category"):
        value = patch.get(key)
        if isinstance(value, str) and value.strip():
            updated[key] = value.strip()[:160]
    if patch.get("deadline"):
        deadline = _parse_dt(patch["deadline"])
        if deadline:
            updated["deadline"] = deadline
            updated["deadline_dt"] = deadline
    if patch.get("audience"):
        updated["audience"] = list(patch["audience"])
    if patch.get("confidence"):
        updated["confidence"] = float(patch["confidence"])
    return updated


def refine_items(
    items: Sequence[Mapping[str, Any]],
    settings: Any,
    *,
    complete: Callable[..., str] | None = None,
    cache: AiCache | None = None,
    budget: AiBudget | None = None,
) -> tuple[list[dict[str, Any]], AiStats]:
    """旧摘要链的兼容入口：只改文案/类别/截止，不碰消息本体。"""
    budget = budget or AiBudget(
        max_items=max(1, int(getattr(settings, "llm_ai_max_items", 20) or 20)),
        max_calls=max(1, int(getattr(settings, "llm_ai_max_calls", 2) or 2)),
        max_prompt_chars=max(2000, int(getattr(settings, "llm_ai_prompt_chars", 9000) or 9000)),
        cache_ttl_hours=max(1, int(getattr(settings, "llm_ai_cache_hours", 72) or 72)),
        timeout=max(10, int(getattr(settings, "llm_timeout", 60) or 60)),
    )
    stats = AiStats(total=len(items))
    model = str(getattr(settings, "llm_fast_model", "") or getattr(settings, "dashscope_model", "qwen-plus"))
    stats.model = model
    candidates = [item for item in items if needs_ai_item(item, budget)]
    stats.candidates = len(candidates)
    if not candidates:
        return list(items), stats
    if len(candidates) > budget.max_items:
        stats.skipped_budget = len(candidates) - budget.max_items
        candidates = candidates[: budget.max_items]

    cache = cache or AiCache(_cache_path(settings), budget.cache_ttl_hours)
    pending: list[Mapping[str, Any]] = []
    patched_items: dict[str, dict[str, Any]] = {}
    for item in candidates:
        card = item_card(item)
        cached = cache.get(AiCache.key(card, model))
        if cached:
            patched_items[card["id"]] = apply_item_patch(item, cached)
            stats.cache_hits += 1
            stats.applied += 1
        else:
            pending.append(item)

    if pending:
        caller = complete or _default_complete(settings)
        cards = [item_card(item) for item in pending]
        batches = _pack_batches(cards, budget)
        stats.batches = len(batches)
        by_id = {item_card(item)["id"]: item for item in pending}
        for batch in batches:
            prompt = build_prompt(batch)
            stats.prompt_chars += len(prompt)
            stats.estimated_tokens += estimate_tokens(prompt)
            stats.calls += 1
            try:
                raw = caller(prompt, model=model, max_tokens=min(2000, 120 + 90 * len(batch)), timeout=budget.timeout)
                payload = parse_json(raw, expect="object")
                rows = payload.get("items") if isinstance(payload, Mapping) else None
                if not isinstance(rows, list):
                    raise ValueError("模型输出缺少 items")
            except Exception as error:  # noqa: BLE001
                stats.error = str(error)[:200]
                continue
            model_by_id = {str(row.get("id") or ""): row for row in rows if isinstance(row, Mapping)}
            for card in batch:
                item = by_id.get(card["id"])
                patch = model_by_id.get(card["id"])
                if item is None or patch is None:
                    stats.rejected += 1
                    continue
                span = str(patch.get("evidence_span") or "")
                if span and _norm(span) not in _norm(str(card.get("text") or "")):
                    stats.rejected += 1
                    continue
                if patch.get("deadline") and not _has_time_evidence(str(card.get("text") or ""), span):
                    patch = {k: v for k, v in patch.items() if k not in {"deadline", "deadline_kind"}}
                patched_items[card["id"]] = apply_item_patch(item, patch)
                cache.set(AiCache.key(card, model), patch)
                stats.applied += 1
        stats.sent = len(pending)

    output: list[dict[str, Any]] = []
    for item in items:
        key = item_card(item)["id"]
        output.append(patched_items.get(key, dict(item)))
    return output, stats
