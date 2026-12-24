# -*- coding: utf-8 -*-
"""OpenAI 兼容 Chat 客户端（DeepSeek / 其它兼容端点），支持 tool calls。"""

from __future__ import annotations

import json
import logging
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import Any, Mapping, Sequence

LOGGER = logging.getLogger(__name__)


@dataclass
class ChatResult:
    content: str = ""
    tool_calls: list[dict[str, Any]] | None = None
    raw: dict[str, Any] | None = None


class ChatLLM:
    def __init__(
        self,
        *,
        endpoint: str,
        api_key: str,
        model: str,
        timeout: int = 60,
    ) -> None:
        self.endpoint = str(endpoint or "").strip()
        self.api_key = str(api_key or "").strip()
        self.model = str(model or "deepseek-chat").strip()
        self.timeout = max(10, int(timeout))

    @property
    def available(self) -> bool:
        return bool(self.endpoint and self.model and self.api_key)

    def chat(
        self,
        messages: Sequence[Mapping[str, Any]],
        *,
        tools: Sequence[Mapping[str, Any]] | None = None,
        max_tokens: int = 800,
        temperature: float = 0.3,
    ) -> ChatResult:
        if not self.available:
            raise RuntimeError("聊天模型未配置")
        body: dict[str, Any] = {
            "model": self.model,
            "messages": list(messages),
            "temperature": temperature,
            "max_tokens": max_tokens,
        }
        if tools:
            body["tools"] = list(tools)
            body["tool_choice"] = "auto"
        headers = {
            "Content-Type": "application/json",
            "Authorization": f"Bearer {self.api_key}",
        }
        try:
            payload = self._post(body, headers)
        except urllib.error.HTTPError as error:
            # 有些兼容端点不认 tools；去掉工具再试一次。
            if error.code == 400 and tools:
                body.pop("tools", None)
                body.pop("tool_choice", None)
                payload = self._post(body, headers)
            else:
                raise
        message = ((payload.get("choices") or [{}])[0].get("message") or {})
        return ChatResult(
            content=str(message.get("content") or ""),
            tool_calls=message.get("tool_calls") if isinstance(message.get("tool_calls"), list) else None,
            raw=payload,
        )

    def _post(self, body: dict[str, Any], headers: dict[str, str]) -> dict[str, Any]:
        request = urllib.request.Request(
            self.endpoint,
            data=json.dumps(body, ensure_ascii=False).encode("utf-8"),
            headers=headers,
            method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                return json.loads(response.read().decode("utf-8", "replace"))
        except urllib.error.HTTPError:
            raise
        except urllib.error.URLError as error:
            raise RuntimeError(f"聊天模型请求失败：{error}") from error
