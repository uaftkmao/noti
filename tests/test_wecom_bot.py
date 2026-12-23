# -*- coding: utf-8 -*-
"""企业微信机器人：加密、存储、知识库、聊天引擎与回调。"""

from __future__ import annotations

import datetime as dt
import json
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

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
        "wecom_ai_bot_name": "小诺",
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
                "text": {"content": "@小诺 我明天有什么待办"},
                "from": {"userid": "u1"},
                "chattype": "group",
                "chatid": "g1",
                "msgid": "m1",
            },
            bot_name="小诺",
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
        self.engine = ChatEngine(self.store, self.llm, self.kb, bot_name="小诺")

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

    def _seed_structured_notices(self):
        payload = [
            {
                "event_id": "EV_must", "event_class": "A", "bucket": "must", "bucket_label": "必看",
                "title": "提交材料", "summary": "辅导员发了：请全体同学提交材料",
                "content": "请全体同学于11月20日18:00前提交材料。", "notice_action": "提交材料",
                "action": "提交材料", "audience": "全体同学",
                "deadline_iso": "2026-11-20T18:00+08:00", "group": "学院通知群", "sender": "辅导员",
                "msg_id": "m1", "event": {"event_id": "EV_must", "deadline": "2026-11-20T18:00+08:00", "status": "active"},
            },
            {
                "event_id": "EV_opt", "event_class": "C", "bucket": "optional", "bucket_label": "可选参加",
                "title": "志愿者招募", "summary": "招募志愿者", "content": "欢迎报名参加志愿者",
                "notice_action": "报名", "action": "", "audience": "全体同学",
                "group": "学院通知群", "sender": "辅导员", "msg_id": "m2",
                "event": {"event_id": "EV_opt", "status": "active"},
            },
        ]
        Store(self.db).insert_digest(
            kind="window", window_start="2026-11-15T10:00:00", window_end="2026-11-15T10:00:00",
            body="【通知汇总】2026-11-15 10:00\n1. 提交材料", payload=payload,
            message_count=2, llm_used=False,
        )

    def test_notice_commands_and_tools_use_structured_digest(self):
        self._seed_structured_notices()
        reply = self.engine.handle(self.event("/notices"))
        self.assertIn("必看", reply or "")
        self.assertIn("提交材料", reply or "")
        self.assertIn("可选参加", reply or "")
        self.assertIn("志愿者招募", reply or "")
        must = self.engine.handle(self.event("/must"))
        self.assertIn("提交材料", must or "")
        self.assertNotIn("志愿者招募", must or "")
        events = self.engine._tool(self.event("x"), "get_notices", {"bucket": "must", "limit": 5})
        self.assertEqual([event["event_id"] for event in events], ["EV_must"])
        hits = self.engine._tool(self.event("x"), "search_notices", {"query": "志愿者"})
        self.assertTrue(hits)
        self.assertEqual(hits[0]["event_id"], "EV_opt")
        self.engine.handle(self.event("你好"))
        system_prompt = self.llm.calls[-1][0]["content"]
        self.assertIn("最近必看通知", system_prompt)
        self.assertIn("提交材料", system_prompt)

    def test_notice_commands_fall_back_to_classified_inbox_before_first_digest(self):
        store = Store(self.db)
        store.insert_message(
            msg_id="inbox-1", group_id="g1", group_name="学院通知群",
            sender_name="辅导员", content="请全体同学于11月20日18:00前提交材料。",
            received_at="2026-11-15T10:00:00+08:00",
        )
        store.save_mark(
            "inbox-1", "notice", reason="必须处理", method="rules-v3", extra={
                "bucket": "must", "event_class": "A", "category": "urgent",
                "action": "提交材料", "summary": "请全体同学提交材料",
                "audience": "全体同学", "deadline": "2026-11-20T18:00:00+08:00",
                "details": ["截止：2026-11-20 18:00"], "confidence": 0.9,
                "event_id": "EV_inbox",
            },
        )
        reply = self.engine.handle(self.event("/must"))
        self.assertIn("提交材料", reply or "")
        events = self.engine._tool(self.event("x"), "get_notices", {"bucket": "must"})
        self.assertEqual(events[0]["event_id"], "EV_inbox")
        self.assertEqual(events[0]["deadline"], "2026-11-20T18:00:00+08:00")

    def test_sync_notices_indexes_structured_events_instead_of_raw_messages(self):
        self._seed_structured_notices()
        Store(self.db).insert_message(
            msg_id="raw-chat", group_id="g1", group_name="学院通知群",
            content="这是一条很长很长的闲聊消息不应该被索引进知识库",
        )
        added = self.kb.sync_notices("u1")
        self.assertGreaterEqual(added, 2)
        hits = self.kb.search("u1", "提交材料")
        self.assertTrue(hits)
        self.assertTrue(any("分类：必看" in hit["content"] for hit in hits), hits)
        self.assertFalse(any("很长很长的闲聊" in hit["content"] for hit in hits), hits)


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


class WeComServiceCreationLockTests(unittest.TestCase):
    def test_concurrent_first_request_constructs_service_once(self):
        from noticehub import webapp

        created = []

        class SlowService:
            def __init__(self, settings):
                time.sleep(0.1)
                self.settings = settings
                created.append(self)

        server = SimpleNamespace(settings=object())
        handler = SimpleNamespace(server=server)
        start = threading.Barrier(4)
        results = []

        def call():
            start.wait()
            results.append(webapp._Handler._wecom_service(handler))

        threads = [threading.Thread(target=call) for _ in range(4)]
        with mock.patch("noticehub.wecom.service.WeComService", SlowService):
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join(timeout=5)
        self.assertEqual(len(created), 1)
        self.assertTrue(all(result is created[0] for result in results))
        self.assertIs(server.wecom_service, created[0])


if __name__ == "__main__":
    unittest.main()
