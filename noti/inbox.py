"""Classify stored messages into notice, suspect, or noise and promote them.

判定以 rules_v2（内置规则 v3）的事件抽取为准：每条消息先抽成结构化事件，
再映射到 notice/suspect/noise 与「必看 / 可选参加 / 了解知悉 / 已过滤」分类。
LLM 只在必要时兜底：规则认定是聊天时可由 LLM 捞回，规则已认定的通知不被 LLM 降级。
"""
from __future__ import annotations
import datetime as dt
import json
import re
import logging
import urllib.request
from types import SimpleNamespace
from typing import Any
from .domain import rules_v2
from .llm_json import parse_json
from .summarizer import is_notice_item, is_quiet_group_item
from .group_suggest import _local_model

LOGGER = logging.getLogger(__name__)


def _heuristic(row, settings):
    item = dict(row)
    item["message"] = SimpleNamespace(text=str(row.get("content", "")))
    if is_notice_item(item, settings): return "notice", "已有通知判定命中"
    if is_quiet_group_item(item, settings) or len(str(row.get("content", "")).strip()) < 5: return "noise", "安静群或短闲聊"
    return "suspect", "疑似通知，需人工确认"


def _rules_user(settings):
    roles = getattr(settings, "self_roles", ()) or ()
    if isinstance(roles, str):
        roles = tuple(item.strip() for item in roles.replace("、", ",").replace("，", ",").split(",") if item.strip())
    grade = str(getattr(settings, "self_grade", "") or "").strip()
    grade_match = re.search(r"20\d{2}", grade)
    return rules_v2.UserProfile(
        grade=grade_match.group(0) if grade_match else grade.removesuffix("级"),
        college=str(getattr(settings, "self_college", "") or "").strip(),
        class_name=str(getattr(settings, "self_class_name", "") or "").strip(),
        roles=tuple(str(role).strip() for role in roles if str(role).strip()),
    )


def _rule_message(row):
    return {
        "message_id": str(row.get("msg_id") or row.get("message_id") or ""),
        "group_id": str(row.get("group_id") or ""),
        "group_name": str(row.get("group_name") or ""),
        "sender_id": str(row.get("sender_id") or ""),
        "sender_name": str(row.get("sender_name") or ""),
        "role": str(row.get("role") or ""),
        "ts": str(row.get("ts") or row.get("received_at") or ""),
        "text": str(row.get("content") or row.get("text") or ""),
        "segments": row.get("segments") or [],
    }


def _deadline_wall_iso(value):
    if value is None:
        return ""
    if value.tzinfo is not None:
        value = value.astimezone(rules_v2.TZ).replace(tzinfo=None)
    return value.isoformat(timespec="seconds")


def _rules_extra(event, now):
    event_class = rules_v2.final_class(event)
    details = [f"如果你是{label}：{text}" for label, text in rules_v2._role_variants(event)]
    if event.eligibility:
        details.append("要求：" + "；".join(event.eligibility[:4]))
    if event.materials:
        details.append("需带：" + "、".join(event.materials[:4]))
    if event.links:
        details.append("链接：" + " ".join(event.links[:2]))
    if event.venue:
        details.append("地点：" + event.venue)
    if event.issuer:
        details.append("发布：" + event.issuer)
    if event.updates:
        details.append("变更：" + "；".join(event.updates[-2:]))
    return {
        "bucket": rules_v2.bucket_of(event_class),
        "event_class": event_class,
        "category": event.category,
        "action": event.action[:200],
        "summary": rules_v2.one_line(event, now),
        "audience": "、".join(event.audience[:10]),
        "deadline": _deadline_wall_iso(event.deadline.value),
        "details": details[:12],
        "confidence": event.confidence,
        "event_id": event.event_id,
    }


def _classify_row(row, settings):
    """返回 (verdict, reason, extra, event)；event 为 None 表示规则认定是闲聊/无事件。"""
    message = _rule_message(row)
    stamp = rules_v2.parse_ts(message["ts"]) or rules_v2.parse_ts(row.get("received_at")) or dt.datetime.now(rules_v2.TZ)
    event, _features, profile = rules_v2.analyse_message(message, _rules_user(settings), now=stamp)
    if event is None:
        group_name = str(row.get("group_name") or "").strip()
        if profile.role in ("community", "social") and len(group_name) > 2 and group_name != str(row.get("group_id") or ""):
            return "noise", "闲聊/技术群，未识别为通知", {}, None
        verdict, reason = _heuristic(row, settings)
        return verdict, reason, {}, None
    event_class = rules_v2.final_class(event)
    # verdict 与 bucket 对齐：E 已过滤 -> noise；B 待核验 -> suspect；
    # A 必看 / C 可选 / D 知悉 -> notice。
    if event_class == "E":
        verdict = "noise"
    elif event_class == "B" and (event.relevance == "unknown" or event.needs_review):
        verdict = "suspect"
    else:
        verdict = "notice"
    reason = "；".join(item for item in event.reasons[-3:] if item) or rules_v2.bucket_label(event_class)
    return verdict, reason, _rules_extra(event, stamp), event


def _call(client, settings, rows):
    prompt = "将消息分类为 notice/suspect/noise，返回 JSON 数组，每项含 msg_id,verdict,reason。\n" + json.dumps([{"msg_id":r["msg_id"],"content":r["content"]} for r in rows], ensure_ascii=False)
    if client: return client(prompt)
    backend = str(getattr(settings, "llm_backend", "auto") or "auto").strip().lower()
    if backend not in {"auto", "ollama", "openai", "codebuddy"}:
        raise RuntimeError(f"不支持的 LLM backend: {backend}")
    # 保险：auto 且 LLM 关着时绝不去起 codebuddy CLI（起不来会一直等到超时）。
    # 显式选 codebuddy 的用户意图明确，仍按原逻辑走；其它 backend 与以前一致。
    try_codebuddy = backend == "codebuddy" or (
        backend == "auto" and bool(getattr(settings, "llm_enabled", False))
    )
    if try_codebuddy:
        import qq_digest
        schema = getattr(qq_digest, "_CODEBUDDY_SCHEMA", '{"type":"array"}')
        try:
            data = qq_digest.run_codebuddy(
                prompt,
                schema,
                cli=str(getattr(settings, "codebuddy_cli", "") or ""),
                timeout=int(getattr(settings, "llm_timeout", 120) or 120),
            )
        except RuntimeError:
            if backend == "codebuddy":
                raise
        else:
            if isinstance(data, dict) and isinstance(data.get("items"), list):
                data = data["items"]
            return json.dumps(data, ensure_ascii=False) if isinstance(data, (dict, list)) else str(data)
    model = _local_model(settings) if backend == "ollama" else settings.dashscope_model
    body = {"model": model, "messages": [{"role": "user", "content": prompt}], "temperature": 0, "reasoning_effort": "none", "max_tokens": max(900, len(rows) * 140)}
    headers = {"Content-Type": "application/json"}
    key = str(getattr(settings, "dashscope_api_key", "") or "")
    if key: headers["Authorization"] = "Bearer " + key
    request = urllib.request.Request(settings.dashscope_endpoint, data=json.dumps(body).encode(), headers=headers)
    with urllib.request.urlopen(request, timeout=float(getattr(settings, "llm_timeout", 120))) as response:
        message = json.loads(response.read())["choices"][0]["message"]
        return message.get("content") or message.get("thinking") or ""


def classify_messages(settings, store, *, since=None, until=None, groups=None, limit=1000, client=None, progress=None, cancel=None, use_llm=None):
    """notice=确定有事项/时间/要求；suspect=像通知但信息不全；noise=不是通知。

    ``llm_enabled`` 为假时整段跳过 LLM：不问 codebuddy、不发 HTTP，直接规则判定。
    否则 ``llm_backend=auto`` 会先去起 codebuddy CLI，CLI 起不来就卡到 llm_timeout
    （默认 120s）× 每批 2 次重试，用户看到的是「正在启动」几百秒不动。
    显式传 ``client`` 属于调用方点名要用，照旧执行；``use_llm=False`` 可强制只跑规则。
    """
    rows=store.unmarked_messages(since=since, until=until, groups=groups, limit=limit); counts={"notice":0,"suspect":0,"noise":0}; methods=[]
    if use_llm is None:
        llm_flag = bool(getattr(settings, "llm_enabled", False))
    else:
        llm_flag = bool(use_llm)
    use_llm_enabled = client is not None or llm_flag
    llm_error = ""

    def _method() -> str:
        if methods and all(x == "heuristic" for x in methods): return "heuristic"
        if methods and all(x == "llm" for x in methods): return "llm"
        return "mixed" if methods else "heuristic"

    def _cancelled() -> dict:
        # 已落库的保留；不报错，由调用方把状态标成 cancelled。
        return {"ok":True,"cancelled":True,"classified":sum(counts.values()),"counts":counts,"method":_method(),"error":"","llm_error":llm_error}

    for start in range(0,len(rows),20):
        if cancel and cancel(): return _cancelled()
        batch=rows[start:start+20]; parsed=None
        if use_llm_enabled:
            for _ in range(2):
                if cancel and cancel(): return _cancelled()
                try: parsed=parse_json(_call(client,settings,batch), expect="array"); break
                except Exception as exc:
                    LOGGER.warning("LLM 判定第 %d 批失败，本批回退关键词判定：%s", start//20+1, exc)
                    if not llm_error: llm_error = str(exc) or exc.__class__.__name__
        results = []
        if parsed is None:
            methods.append("heuristic")
            for row in batch:
                verdict, reason, extra, _event = _classify_row(row, settings)
                results.append((str(row["msg_id"]), verdict, reason, extra))
        else:
            ids = {str(r["msg_id"]) for r in batch}
            by_id = {str(x.get("msg_id")): x for x in parsed if str(x.get("msg_id", "")) in ids}
            missing = [r for r in batch if str(r["msg_id"]) not in by_id]
            for offset in range(0, len(missing), 8):
                retry_batch = missing[offset:offset + 8]
                if not retry_batch: break
                if cancel and cancel(): break  # 停掉本批补齐；本批已拿到的结果照常落库
                try:
                    retry = parse_json(_call(client, settings, retry_batch), expect="array")
                    retry_ids = {str(r["msg_id"]) for r in retry_batch}
                    by_id.update({str(x.get("msg_id")): x for x in retry if str(x.get("msg_id", "")) in retry_ids})
                except Exception as exc:
                    LOGGER.warning("LLM 判定第 %d 批补齐失败，回退关键词判定：%s", start//20+1, exc)
                    if not llm_error: llm_error = str(exc) or exc.__class__.__name__
            methods.append("llm" if len(by_id) == len(batch) else "mixed")
            for row in batch:
                item = by_id.get(str(row["msg_id"]))
                rule_verdict, rule_reason, extra, event = _classify_row(row, settings)
                if item is not None:
                    llm_verdict = str(item.get("verdict", "suspect"))
                    llm_reason = str(item.get("reason", ""))
                    if event is not None:
                        # 规则已抽出完整事件：以规则分类为准；LLM 只在「疑似」时补充确认。
                        verdict, reason = rule_verdict, rule_reason
                        if rule_verdict == "suspect" and llm_verdict == "notice":
                            verdict, reason = "notice", (llm_reason or rule_reason)
                    else:
                        verdict, reason = llm_verdict, llm_reason
                else:
                    verdict, reason = rule_verdict, rule_reason
                results.append((str(row["msg_id"]), verdict, reason, extra))
        for msg_id, verdict, reason, extra in results:
            if verdict not in counts: verdict="suspect"
            store.save_mark(msg_id,verdict,reason,methods[-1],extra=extra); counts[verdict]+=1
        if progress: progress(len(batch),len(rows))
    return {"ok":True,"classified":sum(counts.values()),"counts":counts,"method":_method(),"error":"","llm_error":llm_error}

def promote(settings, store, msg_id, *, title=None, due=None):
    # 收件箱默认把纯占位符噪声藏起来，但「把这条转成待办」是用户明确点的，
    # 所以这里要连噪声一起找，否则会莫名其妙报「消息不存在或未分类」。
    items=store.inbox_items(limit=100000,q=None,include_noise=True); row=next((x for x in items if x["msg_id"]==str(msg_id)),None)
    if not row: return {"ok":False,"task_id":None,"error":"消息不存在或未分类"}
    existing=store.inbox_items(limit=1000,include_noise=True); old=next((x for x in existing if x["msg_id"]==str(msg_id) and x.get("task_id")),None)
    if old: return {"ok":True,"task_id":old["task_id"],"error":""}
    event_class = str(row.get("event_class") or "")
    category = "urgent" if event_class == "A" else "action" if event_class == "B" else "info"
    importance = 5 if event_class == "A" else 4 if event_class == "B" else 3
    deadline = due if due is not None else str(row.get("deadline") or "")
    # ponytail: 与 service._sync_tasks 保持同一 task_key（裸 msg_id），否则同一条消息
    # 先被自动建任务、再 promote 会生成第二条任务。
    task_id=store.upsert_task(
        task_key=str(msg_id),
        summary=title or str(row.get("summary") or "") or row["content"],
        action=str(row.get("action") or ""),
        audience=str(row.get("audience") or ""),
        details=list(row.get("details") or []) if isinstance(row.get("details"), list) else [],
        category=category,
        importance=importance,
        deadline=deadline,
        groups=[row["group_name"]],
        sender=row["sender_name"],
        evidence=str(row.get("summary") or "") or row["content"],
        confidence=float(row.get("confidence") or 0.0),
        source="inbox",
    )
    store.save_mark(msg_id,row["verdict"],row["reason"],row["method"],task_id)
    return {"ok":bool(task_id),"task_id":task_id,"error":"" if task_id else "任务创建失败"}
