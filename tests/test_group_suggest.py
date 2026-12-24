from __future__ import annotations
import json
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest import mock
from noti.config import Settings
from noti.group_suggest import _clear_caches, _llm_ready, suggest, suggest_for_source
from noti.store import Store
from noti.webapp import TaskWebServer

GROUPS = [{"group_id": "1", "group_name": "计算机课程群"}, {"group_id": "2", "group_name": "二手交易群"}]

class GroupSuggestTest(unittest.TestCase):
    def setUp(self):
        _clear_caches()
        self.settings = Settings(llm_enabled=True, llm_backend="codebuddy", llm_timeout=1)

    def test_llm_valid_json(self):
        with mock.patch("qq_digest.run_codebuddy", return_value={"groups": [{"group_id":"1","category":"course","reason":"课程"},{"group_id":"2","category":"market","reason":"交易"}]}):
            result = suggest(self.settings, GROUPS)
        self.assertEqual(result["source"], "llm"); self.assertTrue(result["groups"][0]["suggested"]); self.assertEqual(result["counts"]["market"], 1)

    def test_codebuddy_schema_is_json_string(self):
        captured = {}
        def fake(prompt, schema, *, cli="", timeout=60):
            captured["schema"] = schema
            return {"groups": [{"group_id":"1","category":"course","reason":"课程"},{"group_id":"2","category":"market","reason":"交易"}]}
        with mock.patch("qq_digest.run_codebuddy", side_effect=fake):
            result = suggest(self.settings, GROUPS)
        self.assertEqual(result["source"], "llm")
        self.assertIsInstance(captured["schema"], str)
        self.assertIsInstance(json.loads(captured["schema"]), dict)

    def test_auto_falls_back_to_local_model(self):
        class Response:
            def __enter__(self): return self
            def __exit__(self, *args): pass
            def read(self): return json.dumps({"choices": [{"message": {"content": json.dumps({"groups": [{"group_id":"1","category":"course","reason":"课程"},{"group_id":"2","category":"market","reason":"交易"}]})}}]}).encode()
        settings = Settings(llm_enabled=True, llm_backend="auto", llm_timeout=1)
        with mock.patch("qq_digest.run_codebuddy", side_effect=RuntimeError("429")), mock.patch("urllib.request.urlopen", return_value=Response()):
            result = suggest(settings, GROUPS)
        self.assertEqual(result["source"], "llm")
        self.assertEqual(result["counts"]["course"], 1)

    def test_ollama_json_fence_is_parsed(self):
        class Response:
            def __enter__(self): return self
            def __exit__(self, *args): pass
            def read(self): return '{"choices":[{"message":{"content":"```json\\n{\\"groups\\":[{\\"group_id\\":\\"1\\",\\"category\\":\\"course\\",\\"reason\\":\\"课程\\"},{\\"group_id\\":\\"2\\",\\"category\\":\\"market\\",\\"reason\\":\\"交易\\"}]}\\n```"}}]}'.encode()
        settings = Settings(llm_enabled=True, llm_backend="ollama", llm_timeout=1)
        with mock.patch("urllib.request.urlopen", return_value=Response()):
            result = suggest(settings, GROUPS)
        self.assertEqual(result["source"], "llm"); self.assertEqual(result["counts"]["course"], 1)

    def test_llm_ready_follows_enabled_switch_only(self):
        """两个入口只问总开关，后端是否需要 key 由调用结果说话，不在这里替用户判断。"""
        class Stub:
            llm_enabled = True
        class Off:
            llm_enabled = False
        self.assertTrue(_llm_ready(Stub()))
        self.assertFalse(_llm_ready(Off()))
        self.assertTrue(_llm_ready(Settings(llm_enabled=True, llm_backend="ollama")))
        self.assertTrue(_llm_ready(Settings(llm_enabled=True, llm_backend="openai")))

    def test_ollama_requests_are_batched(self):
        calls = []
        class Response:
            def __init__(self, ids): self.ids = ids
            def __enter__(self): return self
            def __exit__(self, *args): pass
            def read(self): return json.dumps({"choices":[{"message":{"content":json.dumps({"groups":[{"group_id":gid,"category":"course","reason":"课程"} for gid in self.ids]})}}]}).encode()
        def fake_urlopen(request, timeout=0):
            body = json.loads(request.data.decode()); calls.append(body)
            ids = [item["group_id"] for item in json.loads(body["messages"][0]["content"].split("输入：", 1)[1])["groups"]]
            return Response(ids)
        groups = [{"group_id": str(10001 + i), "group_name": "课程群" + str(i)} for i in range(13)]
        settings = Settings(llm_enabled=True, llm_backend="ollama", llm_timeout=1)
        with mock.patch("urllib.request.urlopen", side_effect=fake_urlopen):
            result = suggest(settings, groups)
        self.assertGreaterEqual(len(calls), 2); self.assertEqual(len(result["groups"]), 13)

    def test_cloud_auto_backend_skips_local_probe_and_uses_configured_model(self):
        calls = []

        class Response:
            def __enter__(self): return self
            def __exit__(self, *args): pass
            def read(self):
                return json.dumps({"choices": [{"message": {"content": json.dumps({"groups": [
                    {"group_id": "1", "category": "course", "reason": "课程"},
                    {"group_id": "2", "category": "market", "reason": "交易"},
                ]})}}]}).encode()

        def fake_urlopen(request, timeout=0):
            calls.append((request.full_url, request.data is None,
                          json.loads(request.data.decode()).get("model") if request.data else ""))
            if request.data is None:
                raise OSError("云端 OpenAI 兼容端点不应探测 /api/tags")
            return Response()

        settings = Settings(
            llm_enabled=True, llm_backend="auto", dashscope_model="deepseek-flash",
            dashscope_endpoint="https://api.deepseek.com/chat/completions",
            dashscope_api_key="key", llm_timeout=30,
        )
        with mock.patch("qq_digest.run_codebuddy", side_effect=RuntimeError("no cli")), \
             mock.patch("urllib.request.urlopen", side_effect=fake_urlopen):
            result = suggest(settings, GROUPS)
        self.assertEqual(result["source"], "llm")
        self.assertEqual(calls, [("https://api.deepseek.com/chat/completions", False, "deepseek-flash")])
        self.assertEqual(result["counts"]["course"], 1)

    def test_auto_backend_probes_single_label_host_and_uses_small_model(self):
        calls = []

        class Response:
            def __init__(self, body): self.body = body
            def __enter__(self): return self
            def __exit__(self, *args): pass
            def read(self): return json.dumps(self.body, ensure_ascii=False).encode()

        def fake_urlopen(request, timeout=0):
            if request.data is None:
                calls.append(("tags", request.full_url, ""))
                return Response({"models": [{"name": "qwen3.5:9b"}]})
            body = json.loads(request.data.decode())
            calls.append(("chat", request.full_url, body.get("model")))
            prompt = json.loads(body["messages"][0]["content"].split("输入：", 1)[1])
            return Response({"choices": [{"message": {"content": json.dumps({"groups": [
                {"group_id": item["group_id"], "category": "other", "reason": "其他"} for item in prompt["groups"]
            ]})}}]})

        settings = Settings(
            llm_enabled=True, llm_backend="auto", dashscope_model="35b",
            dashscope_endpoint="http://llm/v1/chat/completions", llm_timeout=10,
        )
        with mock.patch("qq_digest.run_codebuddy", side_effect=RuntimeError("no cli")), \
             mock.patch("urllib.request.urlopen", side_effect=fake_urlopen):
            result = suggest(settings, GROUPS)
        self.assertEqual(result["source"], "llm")
        self.assertEqual(calls, [
            ("tags", "http://llm/api/tags", ""),
            ("chat", "http://llm/v1/chat/completions", "qwen3.5:9b"),
        ])

    def test_llm_batches_run_in_parallel(self):
        barrier = threading.Barrier(2, timeout=2.0)

        class Response:
            def __init__(self, ids): self.ids = ids
            def __enter__(self): return self
            def __exit__(self, *args): pass
            def read(self):
                return json.dumps({"choices": [{"message": {"content": json.dumps({"groups": [
                    {"group_id": gid, "category": "course", "reason": "课程"} for gid in self.ids
                ]})}}]}).encode()

        def fake_urlopen(request, timeout=0):
            body = json.loads(request.data.decode())
            ids = [item["group_id"] for item in json.loads(body["messages"][0]["content"].split("输入：", 1)[1])["groups"]]
            barrier.wait()
            return Response(ids)

        groups = [{"group_id": str(20001 + i), "group_name": "课程群" + str(i)} for i in range(13)]
        settings = Settings(llm_enabled=True, llm_backend="openai", dashscope_api_key="key", llm_timeout=10)
        with mock.patch("urllib.request.urlopen", side_effect=fake_urlopen):
            result = suggest(settings, groups)
        self.assertEqual(result["source"], "llm")
        self.assertEqual([item["group_id"] for item in result["groups"]], [group["group_id"] for group in groups])

    def test_failed_llm_batch_falls_back_for_all_groups(self):
        attempts = []

        class Response:
            def __init__(self, ids): self.ids = ids
            def __enter__(self): return self
            def __exit__(self, *args): pass
            def read(self):
                return json.dumps({"choices": [{"message": {"content": json.dumps({"groups": [
                    {"group_id": gid, "category": "course", "reason": "课程"} for gid in self.ids
                ]})}}]}).encode()

        def fake_urlopen(request, timeout=0):
            body = json.loads(request.data.decode())
            ids = [item["group_id"] for item in json.loads(body["messages"][0]["content"].split("输入：", 1)[1])["groups"]]
            attempts.append(ids)
            if "20013" in ids:
                raise OSError("upstream down")
            return Response(ids)

        groups = [{"group_id": str(20001 + i), "group_name": "课程群" + str(i)} for i in range(13)]
        settings = Settings(llm_enabled=True, llm_backend="openai", dashscope_api_key="key", llm_timeout=10)
        with mock.patch("urllib.request.urlopen", side_effect=fake_urlopen):
            result = suggest(settings, groups)
        self.assertEqual(result["source"], "heuristic")
        self.assertEqual(len(result["groups"]), 13)
        self.assertIn("upstream down", result["error"])
        self.assertTrue(any("20013" in ids for ids in attempts))

    def test_local_prefers_small_model_from_tags(self):
        calls = []
        class Response:
            def __init__(self, payload): self.payload = payload
            def __enter__(self): return self
            def __exit__(self, *args): pass
            def read(self): return json.dumps(self.payload).encode()
        def fake_urlopen(request, timeout=0):
            if request.data is None:
                return Response({"models": [{"name": "qwen3.5:9b"}, {"name": "other"}]})
            body = json.loads(request.data.decode()); calls.append(body)
            return Response({"choices": [{"message": {"content": json.dumps({"groups": [{"group_id": "1", "category": "course", "reason": "课程"}, {"group_id": "2", "category": "market", "reason": "交易"}]})}}]})
        settings = Settings(llm_enabled=True, llm_backend="ollama", llm_timeout=1)
        with mock.patch("urllib.request.urlopen", side_effect=fake_urlopen):
            result = suggest(settings, GROUPS)
        self.assertEqual(result["source"], "llm")
        self.assertEqual(calls[0]["model"], "qwen3.5:9b")

    def test_local_tags_failure_uses_configured_model(self):
        calls = []
        class Response:
            def __enter__(self): return self
            def __exit__(self, *args): pass
            def read(self): return json.dumps({"choices": [{"message": {"content": json.dumps({"groups": [{"group_id": "1", "category": "course", "reason": "课程"}, {"group_id": "2", "category": "market", "reason": "交易"}]})}}]}).encode()
        def fake_urlopen(request, timeout=0):
            if request.data is None:
                raise OSError("tags unavailable")
            calls.append(json.loads(request.data.decode()))
            return Response()
        settings = Settings(llm_enabled=True, llm_backend="ollama", llm_timeout=1, dashscope_model="configured-model")
        with mock.patch("urllib.request.urlopen", side_effect=fake_urlopen):
            result = suggest(settings, GROUPS)
        self.assertEqual(result["source"], "llm")
        self.assertEqual(calls[0]["model"], "configured-model")

    def test_openai_backend_uses_configured_model_without_local_probe(self):
        probes = []
        calls = []
        class Response:
            def __init__(self, payload): self.payload = payload
            def __enter__(self): return self
            def __exit__(self, *args): pass
            def read(self): return json.dumps(self.payload).encode()
        def fake_urlopen(request, timeout=0):
            if request.data is None:
                probes.append(request.full_url)
                return Response({"models": [{"name": "qwen3.5:9b"}]})
            calls.append(json.loads(request.data.decode()))
            return Response({"choices": [{"message": {"content": json.dumps({"groups": [{"group_id": "1", "category": "course", "reason": "课程"}, {"group_id": "2", "category": "market", "reason": "交易"}]})}}]})
        settings = Settings(llm_enabled=True, llm_backend="openai", llm_timeout=1, dashscope_model="cloud-model")
        with mock.patch("urllib.request.urlopen", side_effect=fake_urlopen):
            result = suggest(settings, GROUPS)
        self.assertEqual(result["source"], "llm")
        self.assertEqual(calls[0]["model"], "cloud-model")
        self.assertEqual(probes, [], "openai 后端不应探测本机 Ollama 的 /api/tags")

    def test_result_cache_skips_second_llm_request(self):
        calls = []
        class Response:
            def __enter__(self): return self
            def __exit__(self, *args): pass
            def read(self): return json.dumps({"choices": [{"message": {"content": json.dumps({"groups": [{"group_id": "1", "category": "course", "reason": "课程"}, {"group_id": "2", "category": "market", "reason": "交易"}]})}}]}).encode()
        def fake_urlopen(request, timeout=0):
            if request.data is None:
                return Response({"models": []})
            calls.append(request)
            return Response()
        settings = Settings(llm_enabled=True, llm_backend="ollama", llm_timeout=1)
        with mock.patch("urllib.request.urlopen", side_effect=fake_urlopen):
            first = suggest(settings, GROUPS)
            second = suggest(settings, GROUPS)
        self.assertEqual(first, second)
        self.assertEqual(len(calls), 1)

    def test_llm_exception_falls_back(self):
        with mock.patch("qq_digest.run_codebuddy", side_effect=TimeoutError("timeout")):
            result = suggest(self.settings, GROUPS)
        self.assertEqual(result["source"], "heuristic"); self.assertEqual(result["groups"][0]["category"], "course"); self.assertTrue(result["groups"][0]["suggested"])

    def test_llm_garbage_falls_back(self):
        with mock.patch("qq_digest.run_codebuddy", return_value="garbage"):
            result = suggest(self.settings, GROUPS)
        self.assertEqual(result["source"], "heuristic"); self.assertEqual(len(result["groups"]), 2)

    def test_external_groups_fall_back_to_heuristics_without_llm(self):
        settings = Settings(llm_enabled=True, llm_backend="openai", dashscope_api_key="")
        with mock.patch("urllib.request.urlopen", side_effect=AssertionError("no configured key must not make requests")):
            result = suggest_for_source(settings, "wechat", [
                {"id": "course-1", "name": "教务课程通知群"},
                {"id": "activity-1", "name": "社团活动群"},
            ])
        self.assertEqual(result["source"], "heuristic")
        self.assertEqual([item["source"] for item in result["groups"]], ["heuristic", "heuristic"])
        self.assertTrue(all(item["suggested"] for item in result["groups"]))

    def test_external_dingtalk_groups_use_one_suggestion_result(self):
        settings = Settings(llm_enabled=True, llm_backend="codebuddy", llm_timeout=1)
        groups = [{"cid": "dt1", "title": "课程通知群"}, {"cid": "dt2", "title": "闲聊群"}]
        with mock.patch("noti.group_suggest._llm", return_value=[
            {"group_id": "dt1", "category": "course", "name": "课程通知群", "suggested": True, "reason": "教学安排"},
            {"group_id": "dt2", "category": "chat", "name": "闲聊群", "suggested": False, "reason": "聊天交流"},
        ]) as classify:
            result = suggest_for_source(settings, "dingtalk", groups)
        classify.assert_called_once()
        self.assertEqual(result["source"], "llm")
        self.assertEqual([item["source"] for item in result["groups"]], ["llm", "llm"])
        self.assertEqual(result["groups"][0]["group_id"], "dt1")

    def test_heuristic_keywords_threshold_and_admin_notice(self):
        settings = Settings(llm_enabled=False)
        groups = [
            {"group_id": "act", "group_name": "活动通知群"},
            {"group_id": "admin", "group_name": "行政通知群"},
            {"group_id": "edu", "group_name": "教务通知群"},
            {"group_id": "weak", "group_name": "学院通知群"},
            {"group_id": "chat", "group_name": "闲聊群"},
            {"group_id": "market", "group_name": "二手交易群"},
            {"group_id": "tie", "group_name": "课程活动群"},
        ]
        result = suggest(settings, groups)
        self.assertEqual(result["source"], "heuristic")
        by_id = {item["group_id"]: item for item in result["groups"]}
        self.assertEqual([item["group_id"] for item in result["groups"]],
                         ["act", "admin", "edu", "weak", "chat", "market", "tie"])
        self.assertEqual(by_id["act"]["category"], "activity")
        self.assertTrue(by_id["act"]["suggested"])
        self.assertIn("活动", by_id["act"]["reason"])
        self.assertEqual(by_id["admin"]["category"], "other")
        self.assertFalse(by_id["admin"]["suggested"])
        self.assertEqual(by_id["edu"]["category"], "course")
        self.assertTrue(by_id["edu"]["suggested"])
        self.assertIn("课程", by_id["edu"]["reason"])
        self.assertFalse(by_id["weak"]["suggested"])
        self.assertEqual(by_id["weak"]["category"], "other")
        self.assertEqual(by_id["chat"]["category"], "chat")
        self.assertFalse(by_id["chat"]["suggested"])
        self.assertEqual(by_id["market"]["category"], "market")
        self.assertFalse(by_id["market"]["suggested"])
        # 同分按固定类序取 course，但领先不足 2 分，不建议订阅。
        self.assertEqual(by_id["tie"]["category"], "course")
        self.assertFalse(by_id["tie"]["suggested"])

    def test_heuristic_sample_bonus_is_bounded_and_supportive(self):
        settings = Settings(llm_enabled=False)
        result = suggest(
            settings,
            [
                {"group_id": "g1", "group_name": "学习交流群"},
                {"group_id": "g2", "group_name": "通知群"},
            ],
            sample={"g1": ["课程作业提醒", "考试安排"], "g2": ["课程作业"]},
        )
        by_id = {item["group_id"]: item for item in result["groups"]}
        self.assertEqual(by_id["g1"]["category"], "course")
        self.assertTrue(by_id["g1"]["suggested"])
        self.assertIn("样本支持", by_id["g1"]["reason"])
        # 样本单独最多 2 分，达不到 3 分门槛，不能只凭样本建议。
        self.assertEqual(by_id["g2"]["category"], "other")
        self.assertFalse(by_id["g2"]["suggested"])

    def test_llm_results_are_reordered_to_input_order(self):
        groups = [
            {"group_id": "1", "group_name": "计算机课程群"},
            {"group_id": "2", "group_name": "二手交易群"},
        ]
        raw = [
            {"group_id": "2", "category": "market", "reason": "交易"},
            {"group_id": "1", "category": "course", "reason": "课程"},
        ]
        with mock.patch("qq_digest.run_codebuddy", return_value={"groups": raw}):
            result = suggest(self.settings, groups)
        self.assertEqual(result["source"], "llm")
        self.assertEqual([item["group_id"] for item in result["groups"]], ["1", "2"])
        self.assertEqual([item["category"] for item in result["groups"]], ["course", "market"])
        self.assertEqual(result["counts"]["course"], 1)

    def test_llm_missing_or_duplicate_groups_fall_back_in_input_order(self):
        groups = [
            {"group_id": "1", "group_name": "计算机课程群"},
            {"group_id": "2", "group_name": "二手交易群"},
        ]
        for raw in (
            [{"group_id": "1", "category": "course", "reason": "课程"}],
            [
                {"group_id": "1", "category": "course", "reason": "课程"},
                {"group_id": "1", "category": "activity", "reason": "活动"},
            ],
            [{"group_id": "9", "category": "course", "reason": "不存在"}],
        ):
            with self.subTest(raw=raw), mock.patch("qq_digest.run_codebuddy", return_value={"groups": raw}):
                result = suggest(self.settings, groups)
            self.assertEqual(result["source"], "heuristic")
            self.assertEqual([item["group_id"] for item in result["groups"]], ["1", "2"])
            self.assertEqual(result["groups"][0]["category"], "course")
            self.assertEqual(result["groups"][1]["category"], "market")

    def test_result_cache_invalidates_on_name_alias_remark_sample_and_deep_copies(self):
        calls = []

        def fake(prompt, schema, *, cli="", timeout=60):
            calls.append(prompt)
            payload = json.loads(prompt.split("输入：", 1)[1])
            return {"groups": [
                {"group_id": group["group_id"], "category": "course", "reason": "课程"}
                for group in payload["groups"]
            ]}

        groups = [{"group_id": "1", "group_name": "课程群"}]
        with mock.patch("qq_digest.run_codebuddy", side_effect=fake):
            first = suggest(self.settings, groups)
            second = suggest(self.settings, groups)
            self.assertEqual(len(calls), 1)
            self.assertEqual(first, second)
            second["groups"][0]["category"] = "chat"
            third = suggest(self.settings, groups)
            self.assertEqual(third["groups"][0]["category"], "course")
            self.assertIsNot(third["groups"][0], second["groups"][0])
            suggest(self.settings, [{"group_id": "1", "group_name": "课程群", "alias": "社团"}])
            self.assertEqual(len(calls), 2)
            suggest(self.settings, [{
                "group_id": "1", "group_name": "课程群", "alias": "社团", "remark": "二手"
            }])
            self.assertEqual(len(calls), 3)
            suggest(self.settings, groups, sample={"1": ["课程作业"]})
            self.assertEqual(len(calls), 4)
            suggest(self.settings, groups, sample={"1": ["课程作业", "考试安排"]})
            self.assertEqual(len(calls), 5)

    def test_external_sources_keep_order_and_use_alias_remark_for_classification(self):
        settings = Settings(llm_enabled=False)
        result = suggest_for_source(settings, "wechat", [
            {"id": "123456@chatroom", "name": "123456@chatroom", "alias": "", "remark": ""},
            {"id": "wxid_a", "name": "课程通知群", "alias": "社团活动", "remark": ""},
            {"id": "wxid_b", "name": "通知群", "alias": "", "remark": "二手闲置"},
        ])
        self.assertEqual(result["source"], "heuristic")
        self.assertEqual(
            [item["group_id"] for item in result["groups"]],
            ["123456@chatroom", "wxid_a", "wxid_b"],
        )
        self.assertEqual(
            [item["category"] for item in result["groups"]],
            ["other", "activity", "market"],
        )
        self.assertEqual(
            [item["suggested"] for item in result["groups"]],
            [False, True, False],
        )
        self.assertEqual(result["groups"][0]["name"], "未命名群聊（尾号 3456）")
        self.assertNotIn("123456@chatroom", result["groups"][0]["name"])
        self.assertEqual(result["groups"][1]["name"], "课程通知群")
        self.assertEqual([item["source"] for item in result["groups"]], ["heuristic"] * 3)

        ding = suggest_for_source(settings, "dingtalk", [
            {"cid": "d2", "title": "123456", "remark": "社团招新"},
            {"cid": "d1", "title": "教务通知群"},
        ])
        self.assertEqual([item["group_id"] for item in ding["groups"]], ["d2", "d1"])
        self.assertEqual([item["category"] for item in ding["groups"]], ["activity", "course"])
        self.assertEqual([item["suggested"] for item in ding["groups"]], [True, True])
        self.assertEqual(ding["groups"][0]["name"], "社团招新")

    def test_http_requires_token(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = Store(Path(tmp) / "x.sqlite3")
            server = TaskWebServer(Settings(web_host="127.0.0.1", web_port=0, web_token="secret"), store)
            self.assertTrue(server.start()); self.addCleanup(server.stop)
            port = server.server.server_address[1]
            request = urllib.request.Request(f"http://127.0.0.1:{port}/api/groups/suggest")
            with self.assertRaises(urllib.error.HTTPError) as caught:
                urllib.request.urlopen(request, timeout=5)
            self.assertEqual(caught.exception.code, 401)

if __name__ == "__main__":
    unittest.main()
