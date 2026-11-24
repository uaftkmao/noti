# -*- coding: utf-8 -*-
"""企业微信机器人：加密、存储、知识库、聊天引擎与回调。"""

from __future__ import annotations

import datetime as dt
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from noticehub.chat.engine import ChatEngine
from noticehub.chat.knowledge import KnowledgeBase
from noticehub.chat.llm import ChatResult
from noticehub.store import Store
from noticehub.wecom.crypto import WeComCrypto
from noticehub.wecom.models import WeComEvent, normalize_ai_bot_event
from noticehub.wecom.service import WeComService
from noticehub.wecom.store import WeComStore

TZ = dt.timezone(dt.timedelta(hours=8))
TOKEN = "test-token"
AES_KEY = "abcdefghijklmnopqrstuvwxyz0123456789ABCDEFG"  # 43 chars


class FakeLLM:
    available = True

    def __init__(self, reply: str = "收到，我帮你处理。") -> None:
        self.reply = reply
        self.calls = []

    def chat(self, messages, **kwargs):
        self.calls.append(messages)
        return ChatResult(content=self.reply)


class NoEmbedder:
    available = False
    error = "test disabled"

    def embed(self, texts):
        return None


def _settings(**over):
    base = {
        "data_dir": Path(tempfile.gettempdir()) / "noticehub-wecom-test",
        "wecom_ai_enabled": True,
        "wecom_ai_token": TOKEN,
        "wecom_ai_aes_key": AES_KEY,
        "wecom_ai_bot_name": "小助手",
        "wecom_corp_id": "",
        "wecom_agent_id": "",
        "wecom_secret": "",
        "wecom_webhook_url": "",
        "dashscope_endpoint": "http://127.0.0.1:9/chat",
        "dashscope_api_key": "test",
        "dashscope_model": "deepseek-chat",
        "llm_timeout": 5,
    }
    base.update(over)
    return SimpleNamespace(**base)


class WeComCryptoTests(unittest.TestCase):
    def test_verify_and_decrypt(self):
        crypto = WeComCrypto(TOKEN, AES_KEY, receive_id="corp")
        plain = json.dumps({"msgtype": "text", "text": {"content": "你好"}}, ensure_ascii=False)
        encrypt = crypto.encrypt(plain, timestamp="1700000000", nonce="abc")
        signature = crypto.signature("1700000000", "abc", encrypt)
        self.assertEqual(crypto.decrypt(encrypt, signature, "1700000000", "abc"), plain)
        self.assertEqual(
            WeComCrypto(TOKEN, AES_KEY, receive_id="corp").verify_url(signature, "1700000000", "abc", encrypt),
            plain,
        )

    def test_bad_signature_rejected(self):
        crypto = WeComCrypto(TOKEN, AES_KEY, receive_id="corp")
        encrypt = crypto.encrypt("{}", timestamp="1", nonce="n")
        with self.assertRaises(Exception):
            crypto.decrypt(encrypt, "bad", "1", "n")

    def test_normalize_group_mention(self):
        event = normalize_ai_bot_event(
            {
                "msgtype": "text",
                "text": {"content": "@小助手 我明天有什么待办"},
                "from": {"userid": "u1"},
                "chattype": "group",
                "chatid": "g1",
                "msgid": "m1",
            },
            bot_name="小助手",
        )
        self.assertIsNotNone(event)
        assert event is not None
        self.assertTrue(event.is_group)
        self.assertTrue(event.mentioned)
        self.assertEqual(event.text, "我明天有什么待办")


class WeComLongConnTests(unittest.TestCase):
    """长连接：模式判定与状态结构，不真的联网。"""

    def test_effective_mode(self):
        from unittest.mock import MagicMock

        from noticehub.config import Settings

        settings = Settings()
        settings.wecom_mode = "auto"
        self.assertEqual(settings.wecom_effective_mode, "callback")
        settings.wecom_bot_id = "aib1"
        settings.wecom_bot_secret = "sec"
        self.assertEqual(settings.wecom_effective_mode, "longconn")
        settings.wecom_mode = "callback"
        self.assertEqual(settings.wecom_effective_mode, "callback")
        self.assertTrue(settings.wecom_longconn_ready)

    def test_status_shape(self):
        from unittest.mock import MagicMock

        from noticehub.wecom.longconn import WeComLongConnection

        conn = WeComLongConnection("aib1", "sec", MagicMock())
        self.assertTrue(conn.ready)
        self.assertFalse(conn.alive)
        self.assertEqual(conn.status["state"], "idle")
        conn_empty = WeComLongConnection("", "", MagicMock())
        self.assertFalse(conn_empty.ready)
        self.assertFalse(conn_empty.start())


class WeComStoreTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = Path(self.tmp.name) / "digest.sqlite3"
        Store(self.db)
        self.store = WeComStore(self.db)

    def tearDown(self):
        self.tmp.cleanup()

    def test_persona_and_memory(self):
        self.store.set_persona("u1", "你是一个简洁的助手")
        self.assertEqual(self.store.get_persona("u1")["system_prompt"], "你是一个简洁的助手")
        memory_id = self.store.add_memory("u1", "称呼", "老板")
        self.assertGreater(memory_id, 0)
        self.assertEqual(self.store.search_memories("u1", "称呼")[0]["value"], "老板")
        self.assertEqual(self.store.clear_memories("u1"), 1)

    def test_kb_add_search_and_delete(self):
        kb = KnowledgeBase(self.store, embedder=NoEmbedder())
        result = kb.add_text("u1", "体测规定", "体测不合格需要参加补测，补测时间在每学期第 16 周。")
        self.assertGreater(result["chunks"], 0)
        hits = kb.search("u1", "体测不合格")
        self.assertTrue(hits)
        self.assertIn("补测", hits[0]["content"])
        self.assertEqual(self.store.delete_document(result["id"], "u1"), 1)

    def test_tasks_and_reminders(self):
        task = self.store.create_task("u1", "交材料", deadline="2026-11-23T15:00", remind_at="2026-11-23T14:00")
        self.assertGreater(task["id"], 0)
        self.assertEqual(len(self.store.list_tasks("u1")), 1)
        self.assertEqual(len(self.store.due_reminders("2026-11-23T15:00")), 1)
        self.store.mark_reminder_sent(task["id"])
        self.assertEqual(len(self.store.due_reminders("2026-11-23T16:00")), 0)


class ChatEngineTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = Path(self.tmp.name) / "digest.sqlite3"
        Store(self.db)
        self.store = WeComStore(self.db)
        self.kb = KnowledgeBase(self.store, embedder=NoEmbedder())
        self.llm = FakeLLM("明天下午三点交材料，别忘了。")
        self.engine = ChatEngine(self.store, self.llm, self.kb, bot_name="小助手")

    def tearDown(self):
        self.tmp.cleanup()

    def event(self, text: str, *, group: bool = False) -> WeComEvent:
        return WeComEvent(
            msg_id="m1",
            user_id="u1",
            chat_id="g1" if group else "u1",
            chat_type="group" if group else "private",
            text=text,
            msg_type="text",
            raw={},
            is_group=group,
            mentioned=True,
            stream_id="s1",
        )

    def test_private_chat_uses_llm(self):
        reply = self.engine.handle(self.event("你好"))
        self.assertIn("明天下午", reply or "")
        self.assertTrue(self.llm.calls)

    def test_group_without_mention_is_ignored(self):
        event = self.event("普通聊天", group=True)
        event.mentioned = False
        self.assertIsNone(self.engine.handle(event))

    def test_command_creates_reminder(self):
        reply = self.engine.handle(self.event("提醒我明天下午3点交材料"))
        self.assertIn("记下了", reply or "")
        self.assertEqual(len(self.store.list_tasks("u1")), 1)

    def test_persona_command(self):
        reply = self.engine.handle(self.event("/persona 你是一个严肃的助手"))
        self.assertIn("人设已更新", reply or "")
        self.assertEqual(self.store.get_persona("u1")["system_prompt"], "你是一个严肃的助手")


class WeComServiceCallbackTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = Path(self.tmp.name) / "digest.sqlite3"
        Store(self.db)
        self.service = WeComService(
            _settings(data_dir=Path(self.tmp.name)),
            data_dir=Path(self.tmp.name),
            llm=FakeLLM("收到，我帮你处理。"),
            embedder=NoEmbedder(),
        )

    def tearDown(self):
        self.tmp.cleanup()

    def test_get_verify(self):
        crypto = WeComCrypto(TOKEN, AES_KEY, receive_id="")
        echo = crypto.encrypt("verified", timestamp="1", nonce="n")
        sig = crypto.signature("1", "n", echo)
        status, body = self.service.verify_url(
            {"msg_signature": [sig], "timestamp": ["1"], "nonce": ["n"], "echostr": [echo]}
        )
        self.assertEqual(status, 200)
        self.assertEqual(body, "verified")

    def test_post_message_returns_encrypted_stream(self):
        crypto = WeComCrypto(TOKEN, AES_KEY, receive_id="")
        plain = json.dumps(
            {
                "msgtype": "text",
                "text": {"content": "你好"},
                "from": {"userid": "u1"},
                "chattype": "single",
                "msgid": "m1",
            },
            ensure_ascii=False,
        )
        encrypt = crypto.encrypt(plain, timestamp="1", nonce="n")
        sig = crypto.signature("1", "n", encrypt)
        status, body = self.service.handle_callback(
            {"msg_signature": [sig], "timestamp": ["1"], "nonce": ["n"]},
            json.dumps({"encrypt": encrypt}).encode(),
        )
        self.assertEqual(status, 200)
        payload = json.loads(body)
        decrypted = crypto.decrypt(payload["encrypt"], payload["msgsignature"], payload["timestamp"], payload["nonce"])
        stream = json.loads(decrypted)
        self.assertEqual(stream["msgtype"], "stream")
        self.assertTrue(stream["stream"]["finish"])
        self.assertIn("收到", stream["stream"]["content"])


if __name__ == "__main__":
    unittest.main()
