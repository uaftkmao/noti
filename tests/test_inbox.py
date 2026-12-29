import json
import os
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
from pathlib import Path
from types import SimpleNamespace
from noti.llm_json import parse_json
from noti.store import Store
from noti.inbox import classify_messages, promote, _call
from noti import inbox, group_suggest

class InboxTests(unittest.TestCase):
    def test_parse_fenced_object(self): self.assertEqual(parse_json('thinking...```json\n{"a":1}\n```'), {"a":1})
    def test_llm_request_budget_and_timeout(self):
        settings=SimpleNamespace(llm_backend="ollama",dashscope_endpoint="http://llm",dashscope_model="m",llm_timeout=7,dashscope_api_key="k")
        class Response:
            def __enter__(self): return self
            def __exit__(self,*args): pass
            def read(self): return json.dumps({"choices":[{"message":{"content":"[]"}}]}).encode()
        seen={}
        def fake(request, timeout): seen.update(body=json.loads(request.data),timeout=timeout,headers=dict(request.headers)); return Response()
        with patch("noti.inbox.urllib.request.urlopen", fake): _call(None,settings,[{"msg_id":str(i),"content":"x"} for i in range(20)])
        self.assertEqual(seen["body"]["reasoning_effort"],"none"); self.assertGreaterEqual(seen["body"]["max_tokens"],900); self.assertEqual(seen["timeout"],7); self.assertIn("Authorization",seen["headers"])
    def test_parse_array(self): self.assertEqual(parse_json('prefix [{"x":1}] suffix', expect="array"), [{"x":1}])
    def test_parse_invalid(self):
        with self.assertRaises(ValueError): parse_json("no json")
    def _setup(self):
        td=tempfile.TemporaryDirectory(); s=Store(Path(td.name)/"data.db"); settings=SimpleNamespace(dashscope_endpoint="",dashscope_model="",data_dir=Path(td.name),is_quiet_group=lambda group_id: False,is_quiet_group_name=lambda name: False)
        for i,text in enumerate(["周三3-4节交作业","明天开会","哈哈"]): s.insert_message(msg_id=str(i),group_id="g",content=text,group_name="G")
        return td,s,settings
    def test_inbox_items_preserve_message_source(self):
        td, s, settings = self._setup()
        try:
            s.insert_message(
                msg_id="onebot:g:attach:0123456789abcdef",
                group_id="g",
                content="图片附件",
                source="onebot-attachment",
                event="GROUP_ATTACHMENT",
            )
            s.save_mark("onebot:g:attach:0123456789abcdef", "notice")
            item = s.inbox_items(limit=20)[0]
            self.assertEqual(item["source"], "onebot-attachment")
            self.assertEqual(item["event"], "GROUP_ATTACHMENT")
        finally:
            td.cleanup()

    def test_inbox_star_creates_task_once_and_unstar_keeps_both(self):
        from noti.application.inbox_item import set_inbox_starred
        td, s, settings = self._setup()
        try:
            s.save_mark("0", "notice", extra={"summary": "交作业"})
            promote_fn = lambda msg_id, title, due: promote(settings, s, msg_id, title=title, due=due)
            first = set_inbox_starred(s, "0", True, promote=promote_fn)
            self.assertTrue(first["ok"]); self.assertTrue(first["starred"])
            task_id = first["task_id"]
            self.assertTrue(s.get_task(task_id)["starred"])
            item = next(x for x in s.inbox_items(limit=20) if x["msg_id"] == "0")
            self.assertTrue(item["starred"]); self.assertEqual(item["task_id"], task_id)
            # 再标一次不重复建待办
            again = set_inbox_starred(s, "0", True, promote=promote_fn)
            self.assertEqual(again["task_id"], task_id)
            self.assertEqual(len([t for t in s.list_tasks() if t["task_key"] == "0"]), 1)
            # 取消星标只去星，待办和通知都在
            cleared = set_inbox_starred(s, "0", False, promote=promote_fn)
            self.assertTrue(cleared["ok"]); self.assertFalse(cleared["starred"])
            self.assertIsNotNone(s.get_task(task_id))
            self.assertFalse(s.get_task(task_id)["starred"])
            item = next(x for x in s.inbox_items(limit=20) if x["msg_id"] == "0")
            self.assertFalse(item["starred"])
            # 没对应待办时取消星标不建待办
            noop = set_inbox_starred(s, "1", False, promote=promote_fn)
            self.assertTrue(noop["ok"]); self.assertIsNone(noop["task_id"])
            with self.assertRaises(ValueError):
                set_inbox_starred(s, "0", 1, promote=promote_fn)
        finally:
            td.cleanup()

    def test_heuristic_has_all_three_verdicts(self):
        td,s,settings=self._setup()
        try:
            s.insert_message(msg_id="n",group_id="g",content="周三3-4节交作业，截止10月10日23:59前提交到学习通")
            s.insert_message(msg_id="q",group_id="g",content="那个事怎么样")
            s.insert_message(msg_id="z",group_id="g",content="哈哈哈")
            classify_messages(settings,s,client=lambda _: (_ for _ in ()).throw(OSError("offline")))
            got={x["msg_id"]:x["verdict"] for x in s.inbox_items(limit=20)}
            self.assertEqual(got["n"],"notice"); self.assertEqual(got["q"],"suspect"); self.assertEqual(got["z"],"noise")
        finally: td.cleanup()

    def test_heuristic_fallback_and_unmarked(self):
        td,s,settings=self._setup()
        try:
            r=classify_messages(settings,s,client=lambda _: (_ for _ in ()).throw(OSError("x"))); self.assertEqual(r["method"],"heuristic"); self.assertEqual(r["classified"],3); self.assertEqual(len(s.unmarked_messages()),0)
        finally: td.cleanup()
    def test_batching(self):
        td,s,settings=self._setup(); [s.insert_message(msg_id=f"x{i}",group_id="g",content="通知内容很长" ) for i in range(25)]
        calls=[]
        try:
            r=classify_messages(settings,s,client=lambda p: calls.append(p) or json.dumps([{"msg_id":x["msg_id"],"verdict":"suspect","reason":"r"} for x in []])); self.assertGreaterEqual(len(calls),2)
        finally: td.cleanup()
    def test_partial_llm_results_cover_batch_and_reject_forgery(self):
        td,s,settings=self._setup()
        try:
            def partial(_): return json.dumps([{"msg_id":"0","verdict":"notice","reason":"ok"},{"msg_id":"fake","verdict":"notice","reason":"bad"}])
            r=classify_messages(settings,s,client=partial)
            self.assertEqual(r["method"],"mixed")
            self.assertEqual(len(s.unmarked_messages()),0)
            notices = {item["msg_id"]: item for item in s.inbox_items(limit=20, verdict="notice")}
            self.assertIn("0", notices, "LLM 返回的合法 msg_id 必须落库")
            self.assertNotIn("fake", notices, "伪造的批次外 msg_id 必须被拒绝")
            self.assertIsNone(notices["0"]["task_id"])
        finally: td.cleanup()

    def test_missing_ids_are_retried_as_llm(self):
        td,s,settings=self._setup(); calls=[]
        try:
            def client(_):
                calls.append(1); return json.dumps(([{"msg_id":"0","verdict":"notice","reason":"first"}] if len(calls)==1 else [{"msg_id":str(i),"verdict":"notice","reason":"retry"} for i in ("1","2")]))
            r=classify_messages(settings,s,client=client); self.assertEqual(r["method"],"llm"); self.assertEqual(len(calls),2); self.assertEqual({x["method"] for x in s.inbox_items()}, {"llm"})
        finally: td.cleanup()

    def test_codebuddy_backend_uses_cli_without_endpoint(self):
        settings=SimpleNamespace(llm_backend="codebuddy",llm_timeout=7,codebuddy_cli="fake-cli",dashscope_endpoint="http://must-not-use",dashscope_model="m")
        rows=[{"msg_id":"1","content":"通知"}]
        with patch("qq_digest.run_codebuddy", return_value={"items":[{"msg_id":"1","verdict":"notice","reason":"CLI"}]}) as cli, patch.object(inbox.urllib.request, "urlopen", side_effect=AssertionError("endpoint used")):
            result = _call(None, settings, rows)
        self.assertEqual(json.loads(result)[0]["reason"], "CLI")
        cli.assert_called_once()

    def test_auto_cli_failure_falls_back_to_endpoint(self):
        settings=SimpleNamespace(llm_backend="auto",llm_timeout=7,codebuddy_cli="fake",dashscope_endpoint="http://llm",dashscope_model="m",dashscope_api_key="")
        class R:
            def __enter__(self): return self
            def __exit__(self,*a): pass
            def read(self): return json.dumps({"choices":[{"message":{"content":json.dumps([{"msg_id":"1","verdict":"notice","reason":"endpoint"}])}}]}).encode()
        with patch("qq_digest.run_codebuddy", side_effect=RuntimeError("CLI down")), patch.object(inbox.urllib.request, "urlopen", return_value=R()) as endpoint:
            result = _call(None, settings, [{"msg_id":"1","content":"通知"}])
        self.assertEqual(json.loads(result)[0]["reason"], "endpoint")
        endpoint.assert_called_once()

    def test_codebuddy_failure_never_falls_back(self):
        settings=SimpleNamespace(llm_backend="codebuddy",llm_timeout=7,codebuddy_cli="fake",dashscope_endpoint="http://must-not-use",dashscope_model="m")
        with patch("qq_digest.run_codebuddy", side_effect=RuntimeError("CLI down")), patch.object(inbox.urllib.request, "urlopen", side_effect=AssertionError("endpoint used")):
            with self.assertRaisesRegex(RuntimeError, "CLI down"):
                _call(None, settings, [{"msg_id":"1","content":"通知"}])

    def test_auto_cli_success_skips_endpoint(self):
        settings=SimpleNamespace(llm_enabled=True,llm_backend="auto",llm_timeout=7,codebuddy_cli="fake",dashscope_endpoint="http://must-not-use",dashscope_model="m")
        with patch("qq_digest.run_codebuddy", return_value=[{"msg_id":"1","verdict":"notice","reason":"CLI"}]) as cli, patch.object(inbox.urllib.request, "urlopen", side_effect=AssertionError("endpoint used")):
            result = _call(None, settings, [{"msg_id":"1","content":"通知"}])
        self.assertEqual(json.loads(result)[0]["reason"], "CLI")
        cli.assert_called_once()

    def test_ollama_backend_uses_endpoint(self):
        settings=SimpleNamespace(llm_backend="ollama",dashscope_endpoint="http://llm/v1/chat/completions",dashscope_model="35b",llm_timeout=7,dashscope_api_key="")
        class R:
            def __enter__(self): return self
            def __exit__(self,*a): pass
            def read(self): return json.dumps({"choices":[{"message":{"content":"[]"}}]}).encode()
        seen={}
        def fetch(req,timeout): seen["body"]=json.loads(req.data); return R()
        with patch.object(inbox, "_local_model", return_value="qwen3.5:9b"), patch.object(inbox.urllib.request, "urlopen", fetch): _call(None,settings,[{"msg_id":str(i),"content":"x"} for i in range(20)])
        self.assertEqual(seen["body"]["model"],"qwen3.5:9b")

    def test_unknown_backend_is_reported_not_silently_successful(self):
        settings=SimpleNamespace(llm_backend="mystery",dashscope_endpoint="http://must-not-use",dashscope_model="m",llm_timeout=1)
        with patch.object(inbox.urllib.request, "urlopen", side_effect=AssertionError("endpoint used")):
            with self.assertRaisesRegex(RuntimeError, "不支持的 LLM backend"):
                _call(None, settings, [{"msg_id":"1","content":"通知"}])

    def test_local_model_probe_selects_qwen9b(self):
        settings=SimpleNamespace(dashscope_endpoint="http://llm/v1/chat/completions",dashscope_model="35b",llm_timeout=1)
        class R:
            def __enter__(self): return self
            def __exit__(self,*a): pass
            def read(self): return json.dumps({"models":[{"name":"qwen3.5:9b"}]}).encode()
        group_suggest._clear_caches()
        with patch.object(group_suggest.urllib.request, "urlopen", return_value=R()): self.assertEqual(group_suggest._local_model(settings),"qwen3.5:9b")

    def test_local_model_probe_failure_falls_back(self):
        settings=SimpleNamespace(dashscope_endpoint="http://llm/v1/chat/completions",dashscope_model="35b",llm_timeout=1)
        group_suggest._clear_caches()
        with patch.object(group_suggest.urllib.request, "urlopen", side_effect=OSError("down")):
            self.assertEqual(group_suggest._local_model(settings),"35b")

    def test_promoted_filter_and_counts(self):
        td,s,settings=self._setup()
        try:
            classify_messages(settings,s,client=lambda p: json.dumps([{"msg_id":str(i),"verdict":"notice","reason":"r"} for i in range(3)]))
            self.assertEqual(len(s.inbox_items(promoted=True)),0); self.assertEqual(len(s.inbox_items(promoted=False)),3)
            promote(settings,s,"0")
            self.assertEqual(len(s.inbox_items(promoted=True)),1); self.assertEqual(len(s.inbox_items(promoted=False)),2)
            counts=s.inbox_counts(); self.assertEqual(counts["promoted"],1)
            self.assertTrue({"notice","suspect","noise"}.issubset(counts))
        finally: td.cleanup()

    def test_promoted_filter_preserves_verdict_filter(self):
        td,s,settings=self._setup()
        try:
            classify_messages(settings,s,client=lambda p: json.dumps([{"msg_id":str(i),"verdict":"notice","reason":"r"} for i in range(3)]))
            promote(settings,s,"0")
            self.assertEqual({x["msg_id"] for x in s.inbox_items(verdict="notice")}, {"0","1","2"})
            self.assertEqual([x["msg_id"] for x in s.inbox_items(verdict="notice",promoted=True)], ["0"])
        finally: td.cleanup()

    def test_promote_idempotent(self):
        td,s,settings=self._setup()
        try:
            classify_messages(settings,s,client=lambda p: json.dumps([{ "msg_id":str(i),"verdict":"notice","reason":"r"} for i in range(3)]))
            a=promote(settings,s,"0"); b=promote(settings,s,"0"); self.assertTrue(a["ok"]); self.assertEqual(a["task_id"],b["task_id"])
        finally: td.cleanup()
    def test_promote_reuses_task_auto_created_for_same_message(self):
        td,s,settings=self._setup()
        try:
            classify_messages(settings,s,client=lambda p: json.dumps([{"msg_id":"0","verdict":"notice","reason":"r"}]))
            before=len(s.list_tasks())
            s.upsert_task(task_key="0",summary="自动建的任务",source="qq_message")
            self.assertEqual(len(s.list_tasks()),before+1)
            res=promote(settings,s,"0")
            self.assertTrue(res["ok"])
            self.assertEqual(len(s.list_tasks()),before+1)
        finally: td.cleanup()
    def test_old_db_upgrade(self):
        with tempfile.TemporaryDirectory() as td:
            p=Path(td)/"old.db"; Store(p); self.assertIn("notice",Store(p).inbox_counts())

    def test_llm_disabled_skips_every_llm_call(self):
        """LLM 关掉时不能去起 codebuddy：那会卡到 llm_timeout × 每批 2 次重试。"""
        td,s,settings=self._setup()
        settings.llm_enabled=False; settings.llm_backend="auto"; settings.codebuddy_cli="fake"; settings.llm_timeout=1
        calls=[]
        try:
            with patch("qq_digest.run_codebuddy", side_effect=lambda *a,**k: calls.append("cli")), \
                 patch("noti.inbox.urllib.request.urlopen", side_effect=lambda *a,**k: calls.append("http")):
                r=classify_messages(settings,s)
            self.assertEqual(calls,[],"LLM 关闭时一条请求都不许发")
            self.assertEqual(r["method"],"heuristic")
            self.assertEqual(r["classified"],3)
            self.assertEqual(len(s.unmarked_messages()),0,"启发式也要把结果落库")
        finally: td.cleanup()
    def test_llm_enabled_still_uses_codebuddy(self):
        td,s,settings=self._setup()
        settings.llm_enabled=True; settings.llm_backend="codebuddy"; settings.codebuddy_cli="fake"; settings.llm_timeout=1
        calls=[]
        def fake_cli(prompt, schema, **kwargs):
            calls.append(kwargs)
            return {"items":[{"msg_id":str(i),"verdict":"notice","reason":"r"} for i in range(3)]}
        try:
            with patch("qq_digest.run_codebuddy", side_effect=fake_cli):
                r=classify_messages(settings,s)
            self.assertEqual(len(calls),1,"打开时应走一次 codebuddy")
            self.assertEqual(r["method"],"llm")
        finally: td.cleanup()
    def test_auto_backend_skips_codebuddy_when_disabled(self):
        """_call 那层保险：auto + 关闭时不去碰 CLI。"""
        settings=SimpleNamespace(llm_enabled=False,llm_backend="auto",codebuddy_cli="fake",llm_timeout=1,dashscope_endpoint="http://llm",dashscope_model="m",dashscope_api_key="")
        calls=[]
        class Response:
            def __enter__(self): return self
            def __exit__(self,*args): pass
            def read(self): return json.dumps({"choices":[{"message":{"content":"[]"}}]}).encode()
        with patch("qq_digest.run_codebuddy", side_effect=lambda *a,**k: calls.append("cli")), \
             patch("noti.inbox.urllib.request.urlopen", lambda *a,**k: Response()):
            _call(None,settings,[{"msg_id":"1","content":"x"}])
        self.assertEqual(calls,[],"auto + 关闭时不许起 CLI")

    def test_cancel_stops_before_next_batch_and_keeps_saved_rows(self):
        """第 2 批前取消：已落库的保留，后续批一条不许再发。"""
        td,s,settings=self._setup()
        [s.insert_message(msg_id=f"x{i}",group_id="g",content="通知内容很长") for i in range(25)]
        calls=[]
        try:
            def client(prompt):
                calls.append(prompt)
                import re as _re
                ids=_re.findall(r'"msg_id":\s*"([^"]+)"',prompt)
                return json.dumps([{"msg_id":i,"verdict":"notice","reason":"r"} for i in ids])
            def cancel():
                return len(calls) >= 1
            r=classify_messages(settings,s,client=client,cancel=cancel)
            self.assertTrue(r["cancelled"])
            self.assertEqual(len(calls),1,"第 2 批不许再发请求")
            self.assertEqual(r["classified"],20)
            self.assertEqual(len(s.unmarked_messages()),8,"剩下的留给下一次判定")
        finally: td.cleanup()

    def test_cancelled_result_carries_counts_and_method(self):
        td,s,settings=self._setup()
        try:
            r=classify_messages(settings,s,client=lambda p: (_ for _ in ()).throw(RuntimeError("x")),cancel=lambda: True)
            self.assertTrue(r["cancelled"])
            self.assertEqual(r["classified"],0)
            self.assertEqual(r["method"],"heuristic")
        finally: td.cleanup()

    def test_llm_failure_is_logged_and_reported(self):
        """LLM 判定全挂时不能静默：要有 warning，结果体要带 llm_error。"""
        td,s,settings=self._setup()
        def boom(_): raise RuntimeError("LLM 503")
        try:
            with self.assertLogs("noti.inbox", level="WARNING") as logs:
                r=classify_messages(settings,s,client=boom)
            self.assertEqual(r["method"],"heuristic")
            self.assertIn("503",r["llm_error"])
            self.assertTrue(any("LLM 判定第 1 批失败" in line for line in logs.output),logs.output)
            self.assertEqual(len(s.unmarked_messages()),0,"回退启发式也要落库")
        finally: td.cleanup()
    def test_llm_success_reports_empty_llm_error(self):
        td,s,settings=self._setup()
        try:
            r=classify_messages(settings,s,client=lambda p: json.dumps([{"msg_id":str(i),"verdict":"notice","reason":"r"} for i in range(3)]))
            self.assertEqual(r["method"],"llm")
            self.assertEqual(r["llm_error"],"")
        finally: td.cleanup()

class InboxRulesV3Tests(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.td.name) / "data.db")
        self.settings = SimpleNamespace(
            dashscope_endpoint="", dashscope_model="", data_dir=Path(self.td.name),
            is_quiet_group=lambda group_id: False, is_quiet_group_name=lambda name: False,
        )
        self.store.insert_message(
            msg_id="task-1", group_id="g1", group_name="工商242通知群（新）",
            sender_name="辅导员", content="请全体同学于11月20日18:00前提交材料。",
            received_at="2026-11-15T10:00:00", ts="2026-11-15T10:00:00",
        )
        self.store.insert_message(
            msg_id="info-1", group_id="g1", group_name="工商242通知群（新）",
            sender_name="辅导员", content="【公示】本学期卫生检查结果已上传，可查阅。",
            received_at="2026-11-15T10:01:00", ts="2026-11-15T10:01:00",
        )
        self.store.insert_message(
            msg_id="chat-1", group_id="g1", group_name="工商242通知群（新）",
            sender_name="同学", content="哈哈哈哈",
            received_at="2026-11-15T10:02:00", ts="2026-11-15T10:02:00",
        )

    def tearDown(self):
        self.td.cleanup()

    def test_rules_v3_saves_bucket_fields_and_bucket_filter(self):
        result = classify_messages(self.settings, self.store, use_llm=False)
        self.assertTrue(result["ok"])
        rows = {row["msg_id"]: row for row in self.store.inbox_items(limit=20, include_noise=True)}
        task = rows["task-1"]
        self.assertEqual(task["event_class"], "A")
        self.assertEqual(task["bucket"], "must")
        self.assertEqual(task["verdict"], "notice")
        self.assertIn("提交材料", task["action"])
        self.assertTrue(task["deadline"].startswith("2026-11-20T18:00"))
        # 3.3：必看摘要=原文，不拼发送者前缀。
        self.assertEqual(task["summary"], "请全体同学于11月20日18:00前提交材料。")
        self.assertIsInstance(task["details"], list)
        info = rows["info-1"]
        self.assertEqual(info["event_class"], "D")
        self.assertEqual(info["bucket"], "info")
        self.assertEqual(rows["chat-1"]["verdict"], "noise")
        counts = self.store.inbox_counts(include_noise=True)
        self.assertGreaterEqual(counts["must"], 1)
        self.assertGreaterEqual(counts["info"], 1)
        filtered = self.store.inbox_items(bucket="must", limit=20, include_noise=True)
        self.assertEqual([row["msg_id"] for row in filtered], ["task-1"])

    def test_save_mark_extra_survives_promote_and_task_gets_extracted_fields(self):
        classify_messages(self.settings, self.store, use_llm=False)
        result = promote(self.settings, self.store, "task-1")
        self.assertTrue(result["ok"], result)
        row = next(row for row in self.store.inbox_items(limit=20, include_noise=True) if row["msg_id"] == "task-1")
        self.assertEqual(row["task_id"], result["task_id"])
        self.assertEqual(row["bucket"], "must", "转待办不能把已有的分类字段清空")
        task = next(task for task in self.store.list_tasks() if task["id"] == result["task_id"])
        self.assertIn("提交材料", task["action"])
        self.assertTrue(str(task["deadline"]).startswith("2026-11-20T18:00"))
        self.assertEqual(task["category"], "urgent")

    def test_llm_cannot_demote_structured_notice_to_noise(self):
        def fake(_prompt):
            return json.dumps([
                {"msg_id": "task-1", "verdict": "noise", "reason": "模型说不是"},
                {"msg_id": "info-1", "verdict": "noise", "reason": "模型说不是"},
                {"msg_id": "chat-1", "verdict": "noise", "reason": "模型说是闲聊"},
            ])
        classify_messages(self.settings, self.store, client=fake)
        rows = {row["msg_id"]: row for row in self.store.inbox_items(limit=20, include_noise=True)}
        self.assertEqual(rows["task-1"]["verdict"], "notice")
        self.assertEqual(rows["task-1"]["bucket"], "must")
        self.assertEqual(rows["info-1"]["verdict"], "notice")
        self.assertEqual(rows["info-1"]["bucket"], "info")

    def test_deadline_keeps_rule_wall_time_under_utc_host(self):
        code = (
            "from types import SimpleNamespace\n"
            "from noti import inbox\n"
            "row = {'msg_id': 'task-1', 'group_id': 'g1', 'group_name': '工商242通知群（新）', "
            "'sender_name': '辅导员', 'role': '', 'content': '请全体同学于11月20日18:00前提交材料。', "
            "'received_at': '2026-11-15T10:00:00', 'ts': '2026-11-15T10:00:00'}\n"
            "print(inbox._classify_row(row, SimpleNamespace())[2]['deadline'])\n"
        )
        env = {**os.environ, "TZ": "UTC"}
        proc = subprocess.run(
            [sys.executable, "-c", code],
            cwd=str(Path(__file__).resolve().parents[1]),
            env=env,
            capture_output=True,
            text=True,
            timeout=30,
            check=True,
        )
        self.assertEqual(proc.stdout.strip(), "2026-11-20T18:00:00")

    def test_store_rejects_unknown_bucket(self):
        with self.assertRaises(ValueError):
            self.store.inbox_items(bucket="urgent")


if __name__ == "__main__": unittest.main()
