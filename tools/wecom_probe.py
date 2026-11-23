# -*- coding: utf-8 -*-
"""企业微信机器人本地实测探针。

不连企业微信、不占公网，本地把「加密回调 → 验签 → 解密 → 引擎 → 加密回复」
这条链路完整跑一遍，用来确认代码和配置是否真的能用。

两种模式：

    direct（默认）：进程内直接调 WeComService.handle_callback。
                    不启动 HTTP 服务，测的是验签/解密/人设/记忆/待办/模型这条逻辑链。
                    没配企业微信 Token/AESKey 时会自动生成一对临时密钥，只在本进程生效。

    http：打本机已经跑起来的服务 /wecom/ai/callback。
                    测的是真实的 HTTP 路由、免鉴权、服务端配置。要求服务端 .env 里
                    已经填好 NOTICEHUB_WECOM_AI_TOKEN / NOTICEHUB_WECOM_AI_AES_KEY。

用法：

    .\\.venv\\Scripts\\python.exe tools\\wecom_probe.py
    .\\.venv\\Scripts\\python.exe tools\\wecom_probe.py --text "我有什么待办"
    .\\.venv\\Scripts\\python.exe tools\\wecom_probe.py --isolated
    .\\.venv\\Scripts\\python.exe tools\\wecom_probe.py --http --port 8766

退出码：全部场景通过 = 0，有失败 = 1。
"""

from __future__ import annotations

import argparse
import base64
import datetime as dt
import json
import os
import secrets
import sys
import tempfile
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Mapping

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

TZ = dt.timezone(dt.timedelta(hours=8))


def _new_aes_key() -> str:
    """腾讯生成 EncodingAESKey 的方式：32 字节随机 → base64 → 去掉 '='，正好 43 位。"""
    return base64.b64encode(os.urandom(32)).decode("ascii").rstrip("=")


def _message(
    *,
    user: str,
    content: str,
    chat_type: str = "single",
    chat_id: str = "",
    msg_id: str = "",
) -> dict[str, Any]:
    return {
        "msgtype": "text",
        "text": {"content": content},
        "from": {"userid": user},
        "msgid": msg_id or secrets.token_hex(8),
        "msgtime": int(dt.datetime.now(TZ).timestamp()),
        "chattype": chat_type,
        "chatid": chat_id or user,
    }


def _scene_plan(text: str) -> list[dict[str, Any]]:
    """默认覆盖：私聊命令、私聊自然语言、群聊 @、群聊不 @、签名错误、GET 验签。"""
    return [
        {"name": "GET 验签 echostr", "kind": "verify"},
        {"name": "私聊 /help", "kind": "post", "message": _message(user="u_test", content="/help")},
        {"name": "私聊 /tasks", "kind": "post", "message": _message(user="u_test", content="/tasks")},
        {
            "name": "私聊 建提醒",
            "kind": "post",
            "message": _message(user="u_test", content="提醒我明天下午3点交材料"),
        },
        {"name": "私聊 自然语言", "kind": "post", "message": _message(user="u_test", content=text)},
        {
            "name": "群聊 @机器人 /tasks",
            "kind": "post",
            "message": _message(
                user="u_test",
                content="@小助手 /tasks",
                chat_type="group",
                chat_id="g_test",
            ),
        },
        {
            "name": "群聊 未 @（应沉默）",
            "kind": "post",
            "expect_silent": True,
            "message": _message(
                user="u_test",
                content="今天天气不错",
                chat_type="group",
                chat_id="g_test",
            ),
        },
        {"name": "签名错误（应拒绝）", "kind": "bad_signature"},
        {"name": "知识库 上传+检索", "kind": "kb"},
    ]


class Probe:
    def __init__(self, crypto, call, *, label: str, service=None) -> None:
        self.crypto = crypto
        self.call = call
        self.label = label
        self.service = service
        self.failures = 0

    # ------------------------------------------------------------------ 编解码
    def _envelope(self, plain: str) -> tuple[str, dict[str, str]]:
        timestamp = str(int(dt.datetime.now().timestamp()))
        nonce = secrets.token_hex(8)
        encrypt = self.crypto.encrypt(plain, timestamp=timestamp, nonce=nonce)
        query = {
            "msg_signature": self.crypto.signature(timestamp, nonce, encrypt),
            "timestamp": timestamp,
            "nonce": nonce,
        }
        return encrypt, query

    def _decode_reply(self, body: str) -> str:
        text = (body or "").strip()
        if not text or text == "success":
            return ""
        try:
            payload = json.loads(text)
        except json.JSONDecodeError:
            return text
        encrypt = str(payload.get("encrypt") or "")
        if not encrypt:
            return text
        plain = self.crypto.decrypt(
            encrypt,
            str(payload.get("msgsignature") or ""),
            str(payload.get("timestamp") or ""),
            str(payload.get("nonce") or ""),
        )
        try:
            envelope = json.loads(plain)
        except json.JSONDecodeError:
            return plain
        stream = envelope.get("stream") if isinstance(envelope, Mapping) else None
        if isinstance(stream, Mapping):
            return str(stream.get("content") or "")
        return plain

    # ------------------------------------------------------------------ 场景
    def run(self, scenes: list[dict[str, Any]]) -> int:
        print(f"\n=== 探针模式：{self.label} ===\n")
        for scene in scenes:
            self._run_scene(scene)
        print()
        if self.failures:
            print(f"结果：{self.failures} 个场景失败。")
        else:
            print("结果：全部场景通过。")
        return 0 if self.failures == 0 else 1

    def _run_scene(self, scene: Mapping[str, Any]) -> None:
        name = str(scene["name"])
        kind = str(scene["kind"])
        try:
            if kind == "verify":
                self._scene_verify(name)
            elif kind == "post":
                self._scene_post(name, dict(scene["message"]), bool(scene.get("expect_silent")))
            elif kind == "bad_signature":
                self._scene_bad_signature(name)
            elif kind == "kb":
                self._scene_kb(name)
            else:
                raise AssertionError(f"未知场景类型 {kind}")
        except AssertionError as error:
            self.failures += 1
            print(f"[FAIL] {name}\n       {error}")
        except Exception as error:  # noqa: BLE001 - 探针不吞异常，但要让后面的场景继续跑
            self.failures += 1
            print(f"[FAIL] {name}\n       {type(error).__name__}: {error}")

    def _scene_verify(self, name: str) -> None:
        echo = f"echo-{secrets.token_hex(4)}"
        encrypt, query = self._envelope(echo)
        query["echostr"] = encrypt
        status, body = self.call.get(query)
        assert status == 200, f"HTTP {status}：{body[:200]}"
        assert body.strip() == echo, f"echostr 回显不符：{body[:120]!r}"
        print(f"[ OK ] {name} → HTTP 200，明文回显 {echo}")

    def _scene_post(self, name: str, message: dict[str, Any], silent: bool) -> None:
        encrypt, query = self._envelope(json.dumps(message, ensure_ascii=False))
        status, body = self.call.post(query, json.dumps({"encrypt": encrypt}).encode("utf-8"))
        assert status == 200, f"HTTP {status}：{body[:200]}"
        reply = self._decode_reply(body)
        if silent:
            assert not reply, f"本该沉默，却回了：{reply[:200]}"
            print(f"[ OK ] {name} → 已沉默")
            return
        assert reply, "没有任何回复内容"
        # 「刚才处理失败了」是引擎内部异常兜底，不是有效回复，必须判失败。
        assert "刚才处理失败了" not in reply, f"引擎内部异常：{reply[:200]}"
        preview = reply.replace("\n", " | ")[:160]
        print(f"[ OK ] {name} → {preview}")

    def _scene_bad_signature(self, name: str) -> None:
        plain = json.dumps(_message(user="u_test", content="/help"), ensure_ascii=False)
        encrypt, query = self._envelope(plain)
        query["msg_signature"] = "0" * 40
        status, body = self.call.post(query, json.dumps({"encrypt": encrypt}).encode("utf-8"))
        assert status == 400, f"错误签名应当 400，实际 {status}：{body[:120]!r}"
        print(f"[ OK ] {name} → HTTP 400 {body.strip()[:60]}")

    def _scene_kb(self, name: str) -> None:
        if self.service is None:
            print(f"[SKIP] {name} → HTTP 模式拿不到服务实例，知识库请用 --serve 或 direct 模式测")
            return
        kb = self.service.kb
        text = (
            "差旅报销制度：出差产生的交通费和住宿费需要提供发票原件，"
            "并在行程结束后 30 天内提交给财务审核。"
        )
        added = kb.add_text("u_test", "差旅报销制度（探针）", text, source_type="probe")
        hits = kb.search("u_test", "报销发票要多久内提交", limit=3)
        assert hits, "知识库检索没有命中，切块或 FTS 可能没建好"
        top = hits[0]
        assert "报销" in top["content"] or "发票" in top["content"], f"首条命中不相关：{top['content'][:80]}"
        embedded = "向量" if added.get("embedded") else "纯 FTS（嵌入不可用）"
        print(
            f"[ OK ] {name} → 切块 {added.get('chunks')}，"
            f"命中 {len(hits)} 条，首条《{top['source']}》，{embedded}"
        )


class DirectCall:
    def __init__(self, service) -> None:
        self.service = service

    def get(self, query: Mapping[str, str]) -> tuple[int, str]:
        return self.service.verify_url({key: [value] for key, value in query.items()})

    def post(self, query: Mapping[str, str], body: bytes) -> tuple[int, str]:
        return self.service.handle_callback({key: [value] for key, value in query.items()}, body)


class HttpCall:
    def __init__(self, base: str) -> None:
        self.base = base.rstrip("/")

    def get(self, query: Mapping[str, str]) -> tuple[int, str]:
        url = f"{self.base}/wecom/ai/callback?{urllib.parse.urlencode(dict(query))}"
        request = urllib.request.Request(url, method="GET")
        try:
            with urllib.request.urlopen(request, timeout=30) as response:
                return response.status, response.read().decode("utf-8", "replace")
        except urllib.error.HTTPError as error:
            return error.code, error.read().decode("utf-8", "replace")

    def post(self, query: Mapping[str, str], body: bytes) -> tuple[int, str]:
        url = f"{self.base}/wecom/ai/callback?{urllib.parse.urlencode(dict(query))}"
        request = urllib.request.Request(
            url,
            data=body,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=60) as response:
                return response.status, response.read().decode("utf-8", "replace")
        except urllib.error.HTTPError as error:
            return error.code, error.read().decode("utf-8", "replace")


def _build_direct(token: str, aes_key: str, *, isolated: bool, env_file: Path):
    from noticehub.config import Settings
    from noticehub.chat.knowledge import LocalEmbedder
    from noticehub.wecom.service import WeComService

    settings = Settings.from_env(env_file=env_file)
    settings.wecom_ai_enabled = True
    settings.wecom_ai_token = token
    settings.wecom_ai_aes_key = aes_key
    data_dir = Path(tempfile.mkdtemp(prefix="noticehub-probe-")) if isolated else None
    if data_dir is not None:
        # 隔离模式只隔离业务数据；嵌入模型是只读缓存，继续用主 data/models，
        # 否则每跑一次探针都要重下 90MB 模型。
        embedder = LocalEmbedder(
            str(getattr(settings, "wecom_embedding_model", "") or "BAAI/bge-small-zh-v1.5"),
            cache_dir=PROJECT_ROOT / "data" / "models",
        )
        service = WeComService(settings, data_dir=data_dir, embedder=embedder)
    else:
        service = WeComService(settings, data_dir=data_dir)
    return service, settings


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="企业微信机器人本地实测探针")
    parser.add_argument("--http", action="store_true", help="打本机已运行的服务，而不是进程内直调")
    parser.add_argument("--serve", action="store_true", help="临时起一个待办台，用真实 HTTP 链路打自己")
    parser.add_argument("--port", type=int, default=0, help="HTTP 模式端口，默认读配置 web_port")
    parser.add_argument("--base-url", default="", help="HTTP 模式完整基地址，优先于 --port")
    parser.add_argument("--text", default="你好", help="私聊自然语言场景发的内容")
    parser.add_argument(
        "--env",
        default="",
        help="配置文件路径，默认项目根 .env；可指向生产 .env 借用模型配置（自动隔离数据目录）",
    )
    parser.add_argument("--token", default="", help="覆盖 Token（不传则读 .env；仍为空则生成临时值）")
    parser.add_argument("--aes-key", default="", help="覆盖 EncodingAESKey（43 位）")
    parser.add_argument("--isolated", action="store_true", help="direct 模式用临时 data 目录，不碰真实库")
    args = parser.parse_args(argv)

    from noticehub.config import Settings
    from noticehub.wecom.crypto import WeComCrypto

    env_file = Path(args.env).expanduser() if args.env else PROJECT_ROOT / ".env"
    base_settings = Settings.from_env(env_file=env_file)
    token = args.token or str(base_settings.wecom_ai_token or "")
    aes_key = args.aes_key or str(base_settings.wecom_ai_aes_key or "")

    if args.env and not args.isolated and not args.http:
        print("提示：指定了 --env 但没加 --isolated，为避免写进生产库，本次自动隔离数据目录。")
        args.isolated = True

    generated = False
    if not args.http:
        if not token:
            token = f"probe-{secrets.token_hex(6)}"
            generated = True
        if not aes_key:
            aes_key = _new_aes_key()
            generated = True

    if args.http and args.serve:
        print("--http 与 --serve 只能选一个。")
        return 2

    if args.http:
        if not token or not aes_key:
            print(
                "HTTP 模式要求服务端 .env 已配置 NOTICEHUB_WECOM_AI_TOKEN / "
                "NOTICEHUB_WECOM_AI_AES_KEY，并用 --token/--aes-key 传入同一对值。"
            )
            return 2
        base = args.base_url or f"http://127.0.0.1:{args.port or base_settings.web_port}"
        crypto = WeComCrypto(token, aes_key, receive_id="")
        probe = Probe(crypto, HttpCall(base), label=f"HTTP → {base}")
        data_dir_label = "服务端自管"
    elif args.serve:
        import socket

        from noticehub.store import Store
        from noticehub.webapp import TaskWebServer

        service, settings = _build_direct(token, aes_key, isolated=args.isolated, env_file=env_file)
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = int(sock.getsockname()[1])
        settings.web_host = "127.0.0.1"
        settings.web_port = port
        web = TaskWebServer(settings, Store(service.data_dir / "digest.sqlite3"))
        web.wecom_service = service
        if not web.start():
            print(f"待办台起不来（127.0.0.1:{port}）")
            return 3
        crypto = service.responder.crypto if service.responder else WeComCrypto(token, aes_key)
        probe = Probe(
            crypto,
            HttpCall(f"http://127.0.0.1:{port}"),
            label=f"临时服务 HTTP → 127.0.0.1:{port}",
            service=service,
        )
        data_dir_label = str(service.data_dir)
    else:
        service, settings = _build_direct(token, aes_key, isolated=args.isolated, env_file=env_file)
        crypto = service.responder.crypto if service.responder else WeComCrypto(token, aes_key)
        probe = Probe(crypto, DirectCall(service), label="进程内直调 WeComService", service=service)
        data_dir_label = str(service.data_dir)

    if generated:
        print("提示：未找到企业微信 Token/AESKey，本次使用临时密钥，仅验证链路。")
        print(f"      临时 Token={token}")
        print(f"      临时 AESKey={aes_key}")

    has_model = bool(getattr(base_settings, "dashscope_api_key", ""))
    print(f"模型：{'已配置' if has_model else '未配置（自然语言会走兜底提示）'}")
    print(f"数据目录：{data_dir_label}")

    try:
        return probe.run(_scene_plan(args.text))
    finally:
        if args.serve:
            web.stop()


if __name__ == "__main__":
    raise SystemExit(main())
