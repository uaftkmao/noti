# -*- coding: utf-8 -*-
"""企业微信智能机器人响应、自建应用主动消息、群 Webhook 兜底。"""

from __future__ import annotations

import json
import logging
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

from .crypto import WeComCrypto
from .models import WeComEvent

LOGGER = logging.getLogger(__name__)


class WeComAIResponder:
    def __init__(self, token: str, encoding_aes_key: str, *, bot_name: str = "") -> None:
        self.crypto = WeComCrypto(token, encoding_aes_key, receive_id="")
        self.bot_name = bot_name

    def reply(self, event: WeComEvent, content: str, *, timestamp: str = "", nonce: str = "") -> str:
        stream = {
            "msgtype": "stream",
            "stream": {
                "id": event.stream_id or f"{event.chat_id}_{int(time.time()*1000)}",
                "finish": True,
                "content": content,
            },
        }
        return self.crypto.encrypt_response(json.dumps(stream, ensure_ascii=False), timestamp=timestamp, nonce=nonce)


class WeComAppClient:
    """自建应用主动私聊；只做提醒兜底，不参与入站会话。"""

    def __init__(self, corp_id: str, secret: str, agent_id: str, *, timeout: int = 15) -> None:
        self.corp_id = str(corp_id or "").strip()
        self.secret = str(secret or "").strip()
        self.agent_id = str(agent_id or "").strip()
        self.timeout = timeout
        self._token = ""
        self._expires_at = 0.0

    @property
    def ready(self) -> bool:
        return bool(self.corp_id and self.secret and self.agent_id)

    def _access_token(self) -> str:
        if self._token and time.time() < self._expires_at:
            return self._token
        query = urllib.parse.urlencode({"corpid": self.corp_id, "corpsecret": self.secret})
        url = f"https://qyapi.weixin.qq.com/cgi-bin/gettoken?{query}"
        with urllib.request.urlopen(url, timeout=self.timeout) as response:
            payload = json.loads(response.read().decode("utf-8", "replace"))
        if int(payload.get("errcode") or 0) != 0:
            raise RuntimeError(f"企业微信 gettoken 失败：{payload.get('errmsg')}")
        self._token = str(payload.get("access_token") or "")
        self._expires_at = time.time() + max(60, int(payload.get("expires_in") or 7200) - 120)
        return self._token

    def _post(self, action: str, body: dict[str, Any]) -> dict[str, Any]:
        token = self._access_token()
        url = f"https://qyapi.weixin.qq.com/cgi-bin/{action}?access_token={urllib.parse.quote(token)}"
        request = urllib.request.Request(
            url,
            data=json.dumps(body, ensure_ascii=False).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(request, timeout=self.timeout) as response:
            payload = json.loads(response.read().decode("utf-8", "replace"))
        if int(payload.get("errcode") or 0) != 0:
            raise RuntimeError(f"企业微信 {action} 失败：{payload.get('errmsg')}")
        return payload

    def send_text(self, user_id: str, content: str) -> dict[str, Any]:
        if not self.ready:
            raise RuntimeError("自建应用未配置")
        return self._post(
            "message/send",
            {
                "touser": str(user_id),
                "msgtype": "text",
                "agentid": int(self.agent_id),
                "text": {"content": content[:2048]},
            },
        )

    def send_appchat(self, chat_id: str, content: str) -> dict[str, Any]:
        if not self.ready:
            raise RuntimeError("自建应用未配置")
        return self._post(
            "appchat/send",
            {
                "chatid": str(chat_id),
                "msgtype": "text",
                "text": {"content": content[:2048]},
            },
        )


class WeComGroupWebhook:
    def __init__(self, url: str, *, timeout: int = 15) -> None:
        self.url = str(url or "").strip()
        self.timeout = timeout

    @property
    def ready(self) -> bool:
        return bool(self.url)

    def send_text(self, content: str) -> dict[str, Any]:
        if not self.ready:
            raise RuntimeError("群 Webhook 未配置")
        body = {"msgtype": "text", "text": {"content": content[:2000]}}
        request = urllib.request.Request(
            self.url,
            data=json.dumps(body, ensure_ascii=False).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(request, timeout=self.timeout) as response:
            payload = json.loads(response.read().decode("utf-8", "replace"))
        if int(payload.get("errcode") or 0) != 0:
            raise RuntimeError(f"企业微信群 Webhook 失败：{payload.get('errmsg')}")
        return payload
