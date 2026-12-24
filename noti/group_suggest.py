"""Suggest which groups to subscribe to, using the configured LLM with deterministic keyword fallback."""
from __future__ import annotations

import copy
import hashlib
import ipaddress
import json
import threading
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from typing import Any
from urllib.parse import urlsplit

from .group_names import clean_group_name, display_group_name, first_valid_name, valid_group_name
from .llm_json import parse_json

ALGORITHM_VERSION = 2
_CACHE_TTL = 600.0
LLM_BATCH_SIZE = 12
LLM_BATCH_WORKERS = 4
LLM_BUDGET_CAP_SECONDS = 120.0
_cache_lock = threading.Lock()
_model_probe: dict[str, tuple[float, str]] = {}
_result_cache: dict[tuple[Any, ...], tuple[float, dict[str, Any]]] = {}

CATEGORIES = ("course", "activity", "market", "chat", "other")
SUGGESTED_CATEGORIES = frozenset({"course", "activity"})
STRONG_WEIGHT = 3.0
WEAK_WEIGHT = 1.0
SAMPLE_STRONG_WEIGHT = 1.0
SAMPLE_WEAK_WEIGHT = 0.5
SAMPLE_CAP = 2.0
SUGGEST_THRESHOLD = 3.0
SUGGEST_MARGIN = 2.0

STRONG_KEYWORDS: dict[str, tuple[str, ...]] = {
    "course": (
        "课程", "教务", "作业", "考试", "选课", "成绩", "实验", "论文",
        "教学", "补考", "重修", "毕设", "答辩", "教材",
    ),
    "activity": (
        "社团", "协会", "活动", "讲座", "比赛", "招新", "志愿", "竞赛", "演出", "晚会",
    ),
    "market": ("二手", "闲置", "交易", "买卖", "出物", "转让", "拼单"),
    "chat": ("闲聊", "聊天", "水群", "摸鱼", "灌水"),
}
WEAK_KEYWORDS: dict[str, tuple[str, ...]] = {
    "course": ("学院", "年级", "班级", "专业", "学习"),
    "activity": (),
    "market": (),
    "chat": ("交流", "群聊"),
}
_CATEGORY_LABELS = {
    "course": "课程/教学",
    "activity": "社团/活动",
    "market": "二手/交易",
    "chat": "聊天交流",
    "other": "未识别",
}
_EVIDENCE_FIELDS = ("alias", "remark", "group_remark", "group_name", "name", "title")
_DISPLAY_FIELDS = ("name", "group_name", "title", "alias", "remark", "group_remark")
_FINGERPRINT_FIELDS = tuple(dict.fromkeys(_DISPLAY_FIELDS + _EVIDENCE_FIELDS))


def _clear_caches() -> None:
    """Reset process-local caches; intended for tests and controlled reloads."""
    with _cache_lock:
        _model_probe.clear()
        _result_cache.clear()


def _local_probe_allowed(settings: Any) -> bool:
    """本机、私网或单标签 Ollama 端点才探测 /api/tags；云端 OpenAI 兼容端点直接跳过。"""
    backend = str(getattr(settings, "llm_backend", "auto") or "auto").lower()
    if backend == "ollama":
        return True
    try:
        host = (urlsplit(str(getattr(settings, "dashscope_endpoint", "") or "")).hostname or "").lower()
    except ValueError:
        return False
    if not host:
        return False
    if host == "localhost" or host.endswith(".localhost"):
        return True
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        return "." not in host
    return address.is_loopback or address.is_private or address.is_link_local


def _local_model(settings: Any) -> str:
    endpoint = str(getattr(settings, "dashscope_endpoint", "") or "")
    fallback = str(getattr(settings, "dashscope_model", "") or "")
    if not _local_probe_allowed(settings):
        return fallback
    now = time.monotonic()
    with _cache_lock:
        cached = _model_probe.get(endpoint)
        if cached and now - cached[0] < _CACHE_TTL:
            return cached[1]
        if cached:
            _model_probe.pop(endpoint, None)
    try:
        tags_url = endpoint.split("/v1/", 1)[0].rstrip("/") + "/api/tags"
        request = urllib.request.Request(tags_url, method="GET")
        with urllib.request.urlopen(request, timeout=min(int(getattr(settings, "llm_timeout", 60) or 60), 10)) as response:
            models = json.loads(response.read().decode()).get("models", [])
        names = [str(item.get("name") or item.get("model") or "") for item in models if isinstance(item, dict)]
        small = next((name for name in names if "qwen3.5" in name.lower() and "9b" in name.lower()), "")
        selected = small or fallback
    except Exception:
        return fallback
    with _cache_lock:
        _model_probe[endpoint] = (now, selected)
    return selected


def _group_id(group: Any) -> str:
    if not isinstance(group, dict):
        return ""
    return str(group.get("group_id") or group.get("id") or group.get("cid") or "").strip()


def _valid_name_fields(group: dict[str, Any]) -> list[str]:
    gid = _group_id(group)
    names: list[str] = []
    for field in _EVIDENCE_FIELDS:
        valid = valid_group_name(group.get(field), group_id=gid)
        if valid and valid not in names:
            names.append(valid)
    return names


def _primary_name(group: dict[str, Any]) -> str:
    gid = _group_id(group)
    return first_valid_name(*(group.get(field) for field in _DISPLAY_FIELDS), group_id=gid)


def _display_name(group: dict[str, Any]) -> str:
    gid = _group_id(group)
    return display_group_name(
        *(group.get(field) for field in _DISPLAY_FIELDS), group_id=gid, fallback="未命名群聊"
    )


def _samples_for(group: dict[str, Any], sample: dict[str, list[str]] | None) -> list[str]:
    gid = _group_id(group)
    values: list[str] = []
    if isinstance(sample, dict):
        raw = sample.get(gid)
        if isinstance(raw, (list, tuple)):
            values.extend(str(item) for item in raw if item is not None)
    extra = group.get("sample")
    if isinstance(extra, (list, tuple)):
        values.extend(str(item) for item in extra if item is not None)
    return [item for item in values if item.strip()]


def _matched(text: str, words: tuple[str, ...]) -> list[str]:
    return [word for word in words if word in text]


def _classify_group(
    group: dict[str, Any], sample: dict[str, list[str]] | None = None
) -> dict[str, Any]:
    gid = _group_id(group)
    names = _valid_name_fields(group)
    name_text = " ".join(names).casefold()
    sample_text = " ".join(_samples_for(group, sample)).casefold()
    scores = {category: 0.0 for category in CATEGORIES[:-1]}
    name_hits: dict[str, list[str]] = {}
    sample_hits: dict[str, list[str]] = {}
    for category in CATEGORIES[:-1]:
        strong = _matched(name_text, STRONG_KEYWORDS.get(category, ()))
        weak = _matched(name_text, WEAK_KEYWORDS.get(category, ()))
        name_hits[category] = strong + weak
        scores[category] += STRONG_WEIGHT * len(strong) + WEAK_WEIGHT * len(weak)
        s_strong = _matched(sample_text, STRONG_KEYWORDS.get(category, ()))
        s_weak = _matched(sample_text, WEAK_KEYWORDS.get(category, ()))
        sample_hits[category] = s_strong + s_weak
        bonus = min(
            SAMPLE_CAP,
            SAMPLE_STRONG_WEIGHT * len(s_strong) + SAMPLE_WEAK_WEIGHT * len(s_weak),
        )
        scores[category] += bonus
    category = "other"
    best_score = 0.0
    for candidate in CATEGORIES[:-1]:
        if scores[candidate] > best_score:
            best_score = scores[candidate]
            category = candidate
    if best_score < SUGGEST_THRESHOLD:
        category = "other"
    second_score = max(
        (scores[candidate] for candidate in CATEGORIES[:-1] if candidate != category),
        default=0.0,
    )
    suggested = (
        category in SUGGESTED_CATEGORIES
        and best_score >= SUGGEST_THRESHOLD
        and (best_score - second_score) >= SUGGEST_MARGIN
    )
    if category == "other":
        reason = "未识别明显主题"
    else:
        label = _CATEGORY_LABELS[category]
        parts: list[str] = []
        if name_hits.get(category):
            parts.append(f"{label}关键词")
        if sample_hits.get(category):
            parts.append(f"样本支持：{label}")
        if not parts:
            parts.append(f"{label}相关")
        if category in SUGGESTED_CATEGORIES and not suggested:
            parts.append("证据不足")
        reason = "；".join(parts)
    return {
        "group_id": gid,
        "name": _display_name(group),
        "category": category,
        "suggested": suggested,
        "reason": reason,
    }


def _heuristic(
    groups: list[dict[str, Any]], error: str = "", sample: dict[str, list[str]] | None = None
) -> dict[str, Any]:
    output = [_classify_group(group, sample) for group in groups if isinstance(group, dict)]
    return _result(output, "heuristic", error)


def _result(items: list[dict[str, Any]], source: str, error: str = "") -> dict[str, Any]:
    counts = {category: 0 for category in CATEGORIES}
    for item in items:
        category = str(item.get("category") or "other")
        if category in counts:
            counts[category] += 1
    return {"ok": True, "source": source, "groups": items, "counts": counts, "error": error}


def _prompt_group(group: dict[str, Any], sample: dict[str, list[str]] | None) -> dict[str, Any]:
    gid = _group_id(group)
    name = _primary_name(group) or "未命名群聊"
    entry: dict[str, Any] = {
        "group_id": gid,
        "name": name,
        "sample": _samples_for(group, sample)[:3],
    }
    for field in ("alias", "remark", "group_remark"):
        value = valid_group_name(group.get(field), group_id=gid)
        if value and value != name and value not in entry.values():
            entry[field] = value
    return entry


def _classify_llm_batch(
    settings: Any,
    header: str,
    batch: list[dict[str, Any]],
    sample: dict[str, list[str]] | None,
    model: str,
    deadline: float,
    timeout_limit: float,
) -> list[Any]:
    prompt = header + json.dumps({"groups": [_prompt_group(group, sample) for group in batch]}, ensure_ascii=False)
    last_error: Exception | None = None
    for _attempt in range(2):
        remaining = deadline - time.monotonic()
        if remaining <= 0.5:
            raise TimeoutError("群组分类超过总时限")
        try:
            request = urllib.request.Request(
                settings.dashscope_endpoint,
                data=json.dumps({
                    "model": model,
                    "messages": [{"role": "user", "content": prompt}],
                    "temperature": 0,
                    "reasoning_effort": "none",
                    "max_tokens": 900,
                }, ensure_ascii=False).encode(),
                headers={
                    "Authorization": "Bearer " + str(settings.dashscope_api_key),
                    "Content-Type": "application/json",
                },
                method="POST",
            )
            with urllib.request.urlopen(request, timeout=max(1.0, min(timeout_limit, remaining))) as response:
                body = json.loads(response.read().decode())
            message = body["choices"][0]["message"]
            content = message.get("content") or message.get("thinking") or ""
            parsed = parse_json(content)
            raw_batch = parsed.get("groups") if isinstance(parsed, dict) else parsed
            if not isinstance(raw_batch, list):
                raise ValueError("LLM 返回缺少 groups")
            return raw_batch
        except Exception as exc:  # noqa: BLE001
            last_error = exc
    raise last_error if last_error is not None else RuntimeError("LLM 批次失败")


def _llm(settings: Any, groups: list[dict[str, Any]], sample: dict[str, list[str]] | None) -> list[dict[str, Any]]:
    import qq_digest
    prompt = {"groups": [_prompt_group(group, sample) for group in groups]}
    instruction = ('仅输出严格 JSON 对象 {"groups":[{"group_id":"","category":"course|activity|market|chat|other","reason":""}]}。'
                   '只按群名和样本分类，不要猜测；course/activity 建议订阅。输入：' + json.dumps(prompt, ensure_ascii=False))
    backend = str(getattr(settings, "llm_backend", "auto") or "auto").lower()
    codebuddy_error = ""
    data = None
    if backend in {"auto", "codebuddy"}:
        schema = {"type": "object", "properties": {"groups": {"type": "array", "items": {"type": "object"}}}, "required": ["groups"]}
        try:
            data = qq_digest.run_codebuddy(instruction, json.dumps(schema, ensure_ascii=False), cli=getattr(settings, "codebuddy_cli", ""), timeout=settings.llm_timeout)
            if not isinstance(data, dict) or not isinstance(data.get("groups"), list):
                raise ValueError("CodeBuddy 返回缺少 groups")
        except Exception as exc:
            if backend == "codebuddy":
                raise
            codebuddy_error = f"CodeBuddy: {exc}"
            data = None
    if backend not in {"codebuddy"} and data is None:
        model = settings.dashscope_model if backend == "openai" else _local_model(settings)
        batches = [groups[index:index + LLM_BATCH_SIZE] for index in range(0, len(groups), LLM_BATCH_SIZE)] or [[]]
        header = instruction.split("输入：", 1)[0] + "输入："
        timeout_limit = float(getattr(settings, "llm_timeout", 60) or 60)
        deadline = time.monotonic() + max(1.0, min(timeout_limit, LLM_BUDGET_CAP_SECONDS))
        merged: list[Any] = []
        try:
            workers = min(LLM_BATCH_WORKERS, len(batches))
            if workers <= 1:
                for batch in batches:
                    merged.extend(_classify_llm_batch(
                        settings, header, batch, sample, model, deadline, timeout_limit))
            else:
                with ThreadPoolExecutor(max_workers=workers, thread_name_prefix="group-suggest") as pool:
                    futures = [
                        pool.submit(_classify_llm_batch, settings, header, batch, sample, model, deadline, timeout_limit)
                        for batch in batches
                    ]
                    try:
                        for future in futures:
                            merged.extend(future.result())
                    except Exception:
                        for future in futures:
                            future.cancel()
                        raise
            data = {"groups": merged}
        except Exception as exc:  # noqa: BLE001
            raise RuntimeError(f"{codebuddy_error}; AI 分类: {exc}" if codebuddy_error else f"AI 分类: {exc}") from exc
    raw = data.get("groups") if isinstance(data, dict) else None
    if not isinstance(raw, list):
        raise ValueError("LLM 返回缺少 groups")
    by_id = {_group_id(group): group for group in groups if isinstance(group, dict)}
    classified: dict[str, tuple[str, str]] = {}
    for item in raw:
        if not isinstance(item, dict):
            raise ValueError("LLM 返回非法群分类")
        gid = str(item.get("group_id") or "").strip()
        category = str(item.get("category") or "other").lower()
        if not gid or gid not in by_id or category not in CATEGORIES:
            raise ValueError("LLM 返回非法群分类")
        if gid in classified:
            raise ValueError("LLM 返回重复群分类")
        classified[gid] = (category, str(item.get("reason") or "LLM 分类"))
    if len(classified) != len(by_id) or len(raw) != len(groups):
        raise ValueError("LLM 未覆盖全部群")
    result = []
    for group in groups:
        gid = _group_id(group)
        category, reason = classified[gid]
        result.append({
            "group_id": gid,
            "name": _display_name(group),
            "category": category,
            "suggested": category in SUGGESTED_CATEGORIES,
            "reason": reason,
        })
    return result


def _llm_ready(settings: Any) -> bool:
    """唯一的「AI 分类要不要跑」判据，两个入口都用它。

    只看总开关：显式指定的后端（本机 ollama、自建 OpenAI 兼容端点、codebuddy）
    不一定需要 key，不该在这里替用户判断「跑不了」。真跑不通由调用结果说话，
    失败会退回关键词分类并在 ``error`` 里写原因。
    """
    return bool(getattr(settings, "llm_enabled", False))


def _fingerprint(groups: list[dict[str, Any]], sample: dict[str, list[str]] | None) -> str:
    entries = []
    for group in groups:
        if not isinstance(group, dict):
            continue
        gid = _group_id(group)
        names = [
            "" if group.get(field) is None else clean_group_name(group.get(field)) or str(group.get(field))
            for field in _FINGERPRINT_FIELDS
        ]
        entries.append([gid, names, _samples_for(group, sample)])
    entries.sort(key=lambda item: item[0])
    blob = json.dumps(entries, ensure_ascii=False, separators=(",", ":"), default=str)
    return hashlib.sha256(blob.encode("utf-8", "replace")).hexdigest()


def _reorder_cached(result: dict[str, Any], groups: list[dict[str, Any]]) -> dict[str, Any]:
    items = result.get("groups")
    if not isinstance(items, list):
        return result
    by_id: dict[str, dict[str, Any]] = {}
    for item in items:
        if isinstance(item, dict):
            by_id.setdefault(str(item.get("group_id") or ""), item)
    if len(by_id) != len(groups):
        return result
    ordered: list[dict[str, Any]] = []
    for group in groups:
        if not isinstance(group, dict):
            continue
        gid = _group_id(group)
        item = by_id.get(gid)
        if item is None:
            return result
        copied = dict(item)
        copied["name"] = _display_name(group)
        if copied.get("group_id") != gid:
            copied["group_id"] = gid
        ordered.append(copied)
    reordered = dict(result)
    reordered["groups"] = ordered
    return reordered


def suggest(settings: Any, groups: list[dict], *, sample: dict[str, list[str]] | None = None, cache_namespace: str = "qq") -> dict:
    groups = list(groups or [])
    if not _llm_ready(settings):
        return _heuristic(groups, "LLM 未启用", sample)
    backend = str(getattr(settings, "llm_backend", "auto") or "auto").lower()
    model = str(getattr(settings, "dashscope_model", "") or "")
    if backend not in {"codebuddy", "openai"}:
        model = _local_model(settings)
    key = (
        str(cache_namespace),
        backend,
        model,
        ALGORITHM_VERSION,
        _fingerprint(groups, sample),
    )
    now = time.monotonic()
    with _cache_lock:
        cached = _result_cache.get(key)
        if cached and now - cached[0] < _CACHE_TTL:
            return _reorder_cached(copy.deepcopy(cached[1]), groups)
        if cached:
            _result_cache.pop(key, None)
    try:
        result = _result(_llm(settings, groups, sample), "llm", "")
        with _cache_lock:
            _result_cache[key] = (now, copy.deepcopy(result))
            while len(_result_cache) > 8:
                oldest = min(_result_cache, key=lambda item: _result_cache[item][0])
                _result_cache.pop(oldest, None)
        return result
    except Exception as exc:  # LLM is optional; group selection must never fail.
        return _heuristic(groups, str(exc), sample)


def _source_groups(source: str, groups: list[dict[str, Any]]) -> list[dict[str, Any]]:
    if source not in {"wechat", "dingtalk"}:
        raise ValueError("不支持的群组来源")
    normalized: list[dict[str, Any]] = []
    for group in groups or []:
        if not isinstance(group, dict):
            continue
        if source == "dingtalk":
            gid = str(group.get("cid") or group.get("group_id") or group.get("id") or "")
            primary = (
                group.get("title")
                if group.get("title") is not None
                else (group.get("group_name") or group.get("name") or "")
            )
        else:
            gid = str(group.get("id") or group.get("group_id") or "")
            primary = (
                group.get("name")
                if group.get("name") is not None
                else (group.get("group_name") or "")
            )
        item: dict[str, Any] = {
            "group_id": gid,
            "group_name": "" if primary is None else str(primary),
        }
        for field in ("name", "alias", "remark", "group_remark"):
            if field in group and group.get(field) is not None:
                item[field] = str(group.get(field))
        normalized.append(item)
    return normalized


def heuristic_for_source(
    source: str,
    groups: list[dict[str, Any]],
    *,
    sample: dict[str, list[str]] | None = None,
) -> dict[str, Any]:
    result = _heuristic(_source_groups(source, groups), "", sample)
    for item in result["groups"]:
        item["source"] = "heuristic"
    return result


def suggest_for_source(
    settings: Any,
    source: str,
    groups: list[dict[str, Any]],
    *,
    sample: dict[str, list[str]] | None = None,
) -> dict[str, Any]:
    """Classify one external source's groups in one shared suggestion pass."""
    normalized = _source_groups(source, list(groups or []))
    if not normalized:
        return _result([], "heuristic")
    if not _llm_ready(settings):
        result = _heuristic(normalized, "LLM 未配置，按群名关键词分类", sample)
    else:
        result = suggest(settings, normalized, sample=sample, cache_namespace=source)
    algorithm = str(result.get("source") or "heuristic")
    for item in result["groups"]:
        item["source"] = algorithm
    return result
