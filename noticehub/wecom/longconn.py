# -*- coding: utf-8 -*-
"""企业微信智能机器人长连接通道。

复用 third_party/wecom_aibot_sdk（上游 MIT，见该目录 SOURCE.md）：
    WSS wss://openws.work.weixin.qq.com
    认证帧 aibot_subscribe（bot_id + secret）
    收消息 aibot_msg_callback → message.text / message.mixed / message.voice
    回复   aibot_respond_msg（stream）

不需要公网回调地址，适合没有固定域名的部署。
"""

from __future__ import annotations

import asyncio
import datetime as dt
import logging
import re
import threading
import time
from typing import Any

from noticehub.chat.engine import ChatEngine
from noticehub.third_party.wecom_aibot_sdk import (
    WSClient,
    WSClientOptions,
    generate_req_id,
)

from .models import normalize_ai_bot_event

LOGGER = logging.getLogger(__name__)
TZ = dt.timezone(dt.timedelta(hours=8))


class _StatusLogger:
    """把 SDK 的关键日志映射成连接状态。

    SDK 认证失败只打日志、不派发事件，不映射的话管理页会一直停在「连接中」，
    用户看不出是密钥不对。
    """

    def __init__(self, status: dict[str, Any]) -> None:
        self._status = status
        self._log = logging.getLogger("wecom_aibot_sdk")

    def _record(self, message: str) -> None:
        text = str(message)
        low = text.lower()
        if "authentication failed" in low or "invalid bot_id" in low:
            self._status["state"] = "error"
            self._status["error"] = text[:200]
        elif "authenticated successfully" in low:
            self._status["state"] = "online"
            self._status["error"] = ""

    def debug(self, message: str, *args: Any) -> None:
        self._record(message)
        self._log.debug(message, *args)

    def info(self, message: str, *args: Any) -> None:
        self._record(message)
        self._log.info(message, *args)

    def warn(self, message: str, *args: Any) -> None:
        self._record(message)
        self._log.warning(message, *args)

    def error(self, message: str, *args: Any) -> None:
        self._record(message)
        self._log.error(message, *args)


class WeComLongConnection:
    """把长连接收到的消息灌进 ChatEngine，再把回复流式写回。"""

    def __init__(self, bot_id: str, secret: str, engine: ChatEngine) -> None:
        self.bot_id = str(bot_id or "").strip()
        self.secret = str(secret or "").strip()
        self.engine = engine
        self.status: dict[str, Any] = {
            "state": "idle",          # idle / connecting / online / error / stopped
            "error": "",
            "messages": 0,
            "last_message_at": "",
            "reconnects": 0,
        }
        self._thread: threading.Thread | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._stop = threading.Event()
        self.client: WSClient | None = None

    @property
    def ready(self) -> bool:
        return bool(self.bot_id and self.secret)

    @property
    def alive(self) -> bool:
        return bool(self._thread and self._thread.is_alive())

    @staticmethod
    def test_credentials(bot_id: str, secret: str, *, timeout: float = 10.0) -> dict[str, Any]:
        """用给定凭证做一次真实认证，不常驻。管理页「测试连接」走这里。

        认证帧与正式连接完全一致；成功返回 ok，失败带企微原始错误（如 853000）。
        """
        bot_id = str(bot_id or "").strip()
        secret = str(secret or "").strip()
        if not bot_id or not secret:
            return {"ok": False, "error": "机器人 ID 和密钥都要填"}
        status: dict[str, Any] = {"state": "connecting", "error": ""}
        deadline = time.time() + max(3.0, float(timeout))

        async def _run() -> None:
            options = WSClientOptions(
                bot_id=bot_id,
                secret=secret,
                max_reconnect_attempts=1,
                logger=_StatusLogger(status),
            )
            client = WSClient(options)
            try:
                await client.connect_async()
                while time.time() < deadline and status.get("state") not in {"online", "error"}:
                    await asyncio.sleep(0.3)
            finally:
                try:
                    await client.disconnect()
                except Exception:  # noqa: BLE001 - 测试连接断开失败无所谓
                    pass

        try:
            asyncio.run(_run())
        except Exception as error:  # noqa: BLE001 - 网络/依赖异常都算测试失败
            return {"ok": False, "error": str(error)[:200]}
        if status.get("state") == "online":
            return {"ok": True, "error": ""}
        return {"ok": False, "error": str(status.get("error") or "认证超时，检查网络或凭证")[:200]}

    # ------------------------------------------------------------------ 生命周期
    def start(self) -> bool:
        if not self.ready:
            return False
        if self.alive:
            return True
        self._stop.clear()
        self.status["state"] = "connecting"
        self._thread = threading.Thread(target=self._run, name="wecom-longconn", daemon=True)
        self._thread.start()
        return True

    def stop(self) -> None:
        self._stop.set()
        loop, client = self._loop, self.client
        if loop is not None and client is not None and loop.is_running():
            try:
                asyncio.run_coroutine_threadsafe(client.disconnect(), loop)
            except Exception:  # noqa: BLE001 - 关闭失败不影响退出
                LOGGER.debug("长连接关闭请求失败", exc_info=True)

    def send_text(self, chat_id: str, content: str, *, timeout: float = 15.0) -> dict[str, Any]:
        """从任意线程主动发一条消息（aibot_send_msg）。

        私聊传 userid，群聊传 chatid；发不出去直接抛异常，由调用方决定回退通道。
        """
        if not chat_id:
            raise RuntimeError("缺少接收方")
        loop, client = self._loop, self.client
        if loop is None or client is None or not loop.is_running():
            raise RuntimeError("长连接未就绪")
        body = {"msgtype": "markdown", "markdown": {"content": str(content)}}
        future = asyncio.run_coroutine_threadsafe(client.send_message(chat_id, body), loop)
        frame = future.result(timeout=timeout)
        errcode = getattr(frame, "errcode", None)
        if errcode not in (0, None):
            raise RuntimeError(f"主动发送被拒：errcode={errcode} {getattr(frame, 'errmsg', '')}")
        return {"ok": True}

    def _run(self) -> None:
        loop = asyncio.new_event_loop()
        self._loop = loop
        asyncio.set_event_loop(loop)
        try:
            loop.run_until_complete(self._main())
        except Exception as error:  # noqa: BLE001 - 线程不能把异常带崩进程
            self.status["state"] = "error"
            self.status["error"] = str(error)[:200]
            LOGGER.exception("企业微信长连接异常退出")
        finally:
            try:
                loop.close()
            except Exception:  # noqa: BLE001
                pass
            self._loop = None

    # ------------------------------------------------------------------ 主循环
    async def _main(self) -> None:
        options = WSClientOptions(
            bot_id=self.bot_id,
            secret=self.secret,
            max_reconnect_attempts=-1,   # 断线一直重连
            heartbeat_interval=30000,
            logger=_StatusLogger(self.status),
        )
        self.client = WSClient(options)
        self.client.on("message.text", self._on_frame)
        self.client.on("message.mixed", self._on_frame)
        self.client.on("message.voice", self._on_frame)
        self.client.on("authenticated", self._on_authenticated)
        self.client.on("disconnected", self._on_disconnected)
        self.client.on("reconnecting", self._on_reconnecting)
        await self.client.connect_async()
        while not self._stop.is_set():
            await asyncio.sleep(0.5)
        await self.client.disconnect()
        self.status["state"] = "stopped"

    # ------------------------------------------------------------------ 事件
    async def _on_authenticated(self, _frame: Any) -> None:
        self.status["state"] = "online"
        self.status["error"] = ""
        LOGGER.info("企业微信长连接已认证：bot=%s", self.bot_id[:8])

    async def _on_disconnected(self, frame: Any) -> None:
        reason = str((getattr(frame, "body", "") or "")[:120])
        self.status["state"] = "reconnecting"
        self.status["error"] = reason
        LOGGER.warning("企业微信长连接断开：%s", reason)

    async def _on_reconnecting(self, frame: Any) -> None:
        body = getattr(frame, "body", None) or {}
        attempt = int(body.get("attempt") or 0) if isinstance(body, dict) else 0
        self.status["state"] = "reconnecting"
        self.status["reconnects"] = attempt

    async def _on_frame(self, frame: Any) -> None:
        body = getattr(frame, "body", None) or {}
        if not isinstance(body, dict):
            return
        try:
            event = normalize_ai_bot_event(body, bot_name=self.engine.bot_name)
        except Exception:  # noqa: BLE001 - 单条消息解析失败不拖垮连接
            LOGGER.warning("长连接消息解析失败", exc_info=True)
            return
        if event is None:
            return
        if event.is_group:
            # 长连接模式下企微只把「@机器人」的群消息推过来，平台已经做过过滤；
            # 这里不再按字面量找「@机器人名」——@ 可能被平台渲染成结构化字段，
            # 按文本匹配会把正常提问误丢。私聊不需要判断。
            event.mentioned = True
            # @ 后面可能跟窄空格或零宽字符，command 匹配前统一清掉开头的 @token。
            if event.text.startswith("@"):
                event.text = re.sub(r"^@[^\s\u2005\u200b]*[\s\u2005\u200b]*", "", event.text).strip()
            LOGGER.info(
                "群消息到达：chat=%s… user=%s 字数=%d",
                (event.chat_id or "")[:8],
                event.user_id,
                len(event.text),
            )
        if event.is_group and not self.engine._should_answer_group(event):  # noqa: SLF001
            return
        loop = asyncio.get_running_loop()
        try:
            # ChatEngine 里有同步的 DeepSeek 调用，放到线程池，别堵收包循环。
            reply = await loop.run_in_executor(None, self.engine.handle, event)
        except Exception as error:  # noqa: BLE001
            LOGGER.exception("长连接处理消息失败")
            self.status["error"] = str(error)[:200]
            reply = "刚才处理失败了，稍后再试。"
        if not reply:
            return
        try:
            await self.client.reply_stream(  # type: ignore[union-attr]
                frame,
                generate_req_id("stream"),
                reply,
                finish=True,
            )
        except Exception as error:  # noqa: BLE001 - 回复失败只记录
            LOGGER.warning("长连接回复失败：%s", error)
            self.status["error"] = str(error)[:200]
            return
        self.status["messages"] = int(self.status.get("messages") or 0) + 1
        self.status["last_message_at"] = dt.datetime.now(TZ).isoformat(timespec="seconds")
