# -*- coding: utf-8 -*-
"""企业微信机器人编排：回调 → 事件 → ChatEngine → 加密回复 / 主动提醒。"""

from __future__ import annotations

import datetime as dt
import json
import logging
from pathlib import Path
from typing import Any, Mapping

from noticehub.chat.engine import ChatEngine
from noticehub.chat.knowledge import KnowledgeBase, LocalEmbedder
from noticehub.chat.llm import ChatLLM

from .client import WeComAIResponder, WeComAppClient, WeComGroupWebhook
from .crypto import WeComCrypto, WeComCryptoError, parse_encrypted_json, parse_message_json
from .longconn import WeComLongConnection
from .models import WeComEvent, normalize_ai_bot_event
from .store import WeComStore

LOGGER = logging.getLogger(__name__)
TZ = dt.timezone(dt.timedelta(hours=8))


class WeComService:
    def __init__(
        self,
        settings: Any,
        *,
        data_dir: Path | None = None,
        llm: ChatLLM | None = None,
        embedder: LocalEmbedder | None = None,
    ) -> None:
        self.settings = settings
        self.data_dir = Path(data_dir or getattr(settings, "data_dir", Path.cwd() / "data"))
        self.store = WeComStore(self.data_dir / "digest.sqlite3")
        self.embedder = embedder or LocalEmbedder(
            str(getattr(settings, "wecom_embedding_model", "") or "BAAI/bge-small-zh-v1.5"),
            cache_dir=self.data_dir / "models",
        )
        self.kb = KnowledgeBase(self.store, self.embedder)
        self.llm = llm or ChatLLM(
            endpoint=str(getattr(settings, "dashscope_endpoint", "") or ""),
            api_key=str(getattr(settings, "dashscope_api_key", "") or ""),
            model=str(getattr(settings, "dashscope_model", "") or "deepseek-chat"),
            # 企微回调有超时；聊天链路别等满默认 60 秒。
            timeout=max(10, min(25, int(getattr(settings, "llm_timeout", 60) or 60))),
        )
        # 预算参数来自配置（管理页可调）；测试里的假 settings 没有这个属性的按默认值走。
        budget = getattr(settings, "wecom_budget", None)
        if not isinstance(budget, dict):
            budget = {}
        self.engine = ChatEngine(
            self.store,
            self.llm,
            self.kb,
            bot_name=str(getattr(settings, "wecom_ai_bot_name", "") or "小助手"),
            wake_words=tuple(getattr(settings, "wecom_wake_words", ()) or ("小助手", "群务通")),
            context_messages=int(budget.get("context_messages", 10)),
            memory_private=int(budget.get("memory_private", 6)),
            memory_group=int(budget.get("memory_group", 8)),
            kb_chunks=int(budget.get("kb_chunks", 4)),
            kb_chunk_chars=int(budget.get("kb_chunk_chars", 500)),
            max_tokens=int(budget.get("max_tokens", 800)),
            tool_rounds=int(budget.get("tool_rounds", 3)),
        )
        self.responder: WeComAIResponder | None = None
        token = str(getattr(settings, "wecom_ai_token", "") or "").strip()
        aes_key = str(getattr(settings, "wecom_ai_aes_key", "") or "").strip()
        if token and aes_key:
            self.responder = WeComAIResponder(token, aes_key, bot_name=self.engine.bot_name)
        bot_id = str(getattr(settings, "wecom_bot_id", "") or "").strip()
        bot_secret = str(getattr(settings, "wecom_bot_secret", "") or "").strip()
        self.longconn: WeComLongConnection | None = None
        if bot_id and bot_secret:
            self.longconn = WeComLongConnection(bot_id, bot_secret, self.engine)
        self.app_client = WeComAppClient(
            str(getattr(settings, "wecom_corp_id", "") or ""),
            str(getattr(settings, "wecom_secret", "") or ""),
            str(getattr(settings, "wecom_agent_id", "") or ""),
        )
        self.group_webhook = WeComGroupWebhook(str(getattr(settings, "wecom_webhook_url", "") or ""))
        self.last_error = ""

    @property
    def enabled(self) -> bool:
        return bool(getattr(self.settings, "wecom_ai_enabled", False))

    def start_channels(self) -> None:
        """按配置拉起长连接；回调模式由 HTTP 路由直接处理，不需要额外启动。"""
        if self.longconn is not None and self.longconn.ready:
            self.longconn.start()

    def stop_channels(self) -> None:
        if self.longconn is not None:
            self.longconn.stop()

    def test_longconn(self, bot_id: str = "", secret: str = "") -> dict[str, Any]:
        """用给定凭证（留空则用当前配置）做一次真实认证，用于管理页测试连接。"""
        bot_id = (bot_id or str(getattr(self.settings, "wecom_bot_id", "") or "")).strip()
        secret = (secret or str(getattr(self.settings, "wecom_bot_secret", "") or "")).strip()
        return WeComLongConnection.test_credentials(bot_id, secret)

    def reload_budget(self) -> None:
        """把上下文/检索预算重新灌进引擎（改完立即生效，不用重启、不断长连接）。"""
        budget = getattr(self.settings, "wecom_budget", None)
        if not isinstance(budget, dict):
            return
        self.engine.context_messages = int(budget.get("context_messages", 10))
        self.engine.memory_private = int(budget.get("memory_private", 6))
        self.engine.memory_group = int(budget.get("memory_group", 8))
        self.engine.kb_chunks = int(budget.get("kb_chunks", 4))
        self.engine.kb_chunk_chars = int(budget.get("kb_chunk_chars", 500))
        self.engine.max_tokens = int(budget.get("max_tokens", 800))
        self.engine.tool_rounds = int(budget.get("tool_rounds", 3))

    def verify_url(self, query: Mapping[str, list[str]]) -> tuple[int, str]:
        if self.responder is None:
            return 400, "wecom ai not configured"
        params = {key: (values[0] if values else "") for key, values in query.items()}
        try:
            return 200, self.responder.crypto.verify_url(
                params.get("msg_signature", ""),
                params.get("timestamp", ""),
                params.get("nonce", ""),
                params.get("echostr", ""),
            )
        except WeComCryptoError as error:
            self.last_error = str(error)
            return 400, "verify fail"

    def handle_callback(self, query: Mapping[str, list[str]], body: bytes) -> tuple[int, str]:
        if self.responder is None:
            return 400, "wecom ai not configured"
        params = {key: (values[0] if values else "") for key, values in query.items()}
        try:
            encrypt = parse_encrypted_json(body)
            plain = self.responder.crypto.decrypt(
                encrypt,
                params.get("msg_signature", ""),
                params.get("timestamp", ""),
                params.get("nonce", ""),
            )
            message_data = parse_message_json(plain)
        except WeComCryptoError as error:
            self.last_error = str(error)
            return 400, "decrypt fail"
        event = normalize_ai_bot_event(
            message_data,
            bot_name=self.engine.bot_name,
        )
        if event is None:
            return 200, "success"
        allowed_users = set(getattr(self.settings, "wecom_allowed_users", ()) or ())
        allowed_groups = set(getattr(self.settings, "wecom_allowed_groups", ()) or ())
        if allowed_users and event.user_id not in allowed_users:
            return 200, "success"
        if event.is_group and allowed_groups and event.chat_id not in allowed_groups:
            return 200, "success"
        if event.is_group and not self.engine._should_answer_group(event):
            return 200, "success"
        try:
            reply = self.engine.handle(event)
        except Exception as error:  # noqa: BLE001 - 不能让企微看到 500 后无限重试
            self.last_error = str(error)
            LOGGER.exception("企业微信消息处理失败")
            reply = "刚才处理失败了，稍后再试。"
        if not reply:
            return 200, "success"
        return 200, self.responder.reply(
            event,
            reply,
            timestamp=params.get("timestamp", ""),
            nonce=params.get("nonce", ""),
        )

    def send_due_reminders(self, now: dt.datetime | None = None) -> list[dict[str, Any]]:
        moment = (now or dt.datetime.now()).replace(microsecond=0).isoformat()
        outcomes: list[dict[str, Any]] = []
        for task in self.store.due_reminders(moment):
            source = str(task.get("source") or "")
            content = str(task.get("summary") or "待办提醒")
            deadline = str(task.get("deadline") or "")
            if deadline:
                content += f"（截止 {deadline}）"
            result = {"task_id": task.get("id"), "ok": False, "error": ""}
            try:
                if source.startswith("wecom-group:"):
                    chat_id = source.split(":", 1)[1]
                    if self.longconn is not None and self.longconn.alive:
                        # 长连接能直接推进群会话，优先用；失败再走 Webhook / 应用群聊。
                        self.longconn.send_text(chat_id, content)
                    elif "group" in str(task.get("remind_channels") or "") and self.group_webhook.ready:
                        self.group_webhook.send_text(content)
                    elif self.app_client.ready:
                        try:
                            self.app_client.send_appchat(chat_id, content)
                        except Exception:
                            if not self.group_webhook.ready:
                                raise
                            self.group_webhook.send_text(content)
                    else:
                        raise RuntimeError("群提醒通道未配置")
                else:
                    user_id = source.split(":", 1)[1] if ":" in source else source
                    if self.longconn is not None and self.longconn.alive:
                        self.longconn.send_text(user_id, content)
                    elif self.app_client.ready:
                        self.app_client.send_text(user_id, content)
                    else:
                        raise RuntimeError("自建应用未配置，长连接也不在线，无法私聊提醒")
                self.store.mark_reminder_sent(int(task["id"]))
                result["ok"] = True
                self.last_error = ""
            except Exception as error:  # noqa: BLE001
                result["error"] = str(error)[:200]
                self.last_error = result["error"]
                LOGGER.warning("提醒发送失败 task=%s: %s", task.get("id"), error)
            outcomes.append(result)
        return outcomes

    def status(self) -> dict[str, Any]:
        return {
            "enabled": self.enabled,
            "ai_configured": self.responder is not None,
            "mode": str(getattr(self.settings, "wecom_effective_mode", "callback") or "callback"),
            "longconn_ready": self.longconn is not None,
            "longconn": dict(self.longconn.status) if self.longconn is not None else {},
            "budget": dict(getattr(self.settings, "wecom_budget", {}) or {}),
            "app_configured": self.app_client.ready,
            "group_webhook_configured": self.group_webhook.ready,
            "llm_configured": self.llm.available,
            "embedding_available": self.embedder._model is not None,
            "embedding_error": self.embedder.error,
            "last_error": self.last_error,
            "callback_path": "/wecom/ai/callback",
        }

    def test_chat(self, text: str, *, user_id: str = "test_user", chat_id: str = "") -> str:
        event = WeComEvent(
            msg_id="test",
            user_id=user_id,
            chat_id=chat_id or user_id,
            chat_type="group" if chat_id else "private",
            text=text,
            msg_type="text",
            raw={},
            is_group=bool(chat_id),
            mentioned=True,
            stream_id="test_stream",
        )
        return self.engine.handle(event) or ""
