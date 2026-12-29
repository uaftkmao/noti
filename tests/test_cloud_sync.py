"""电脑端云同步：登录、待办/订阅群/心跳/资料推送、手机端编辑回写、pin 计算。"""
from __future__ import annotations

import json
import subprocess
import tempfile
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from noti import cloud_sync
from noti.config import Settings
from noti.infrastructure.sqlite.store import Store
from noti.webapp import TaskWebServer


class CloudSyncTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.data_dir = Path(self.tmp.name)
        self.store = Store(self.data_dir / "noti.db")
        with self.store._connect() as conn:
            conn.execute(
                "INSERT INTO tasks (task_key, summary, status, created_at,"
                " updated_at, starred) VALUES ('k1','交作业','open',"
                "'2026-12-29T08:00:00','2026-12-29T08:00:00',1)")
            conn.execute(
                "INSERT INTO messages (msg_id, group_id, group_name,"
                " sender_name, ts, received_at, content, source_text)"
                " VALUES ('m1','g1','高数群','老师','2026-12-29T08:00:00',"
                "'2026-12-29T08:00:00','明天交作业','明天交作业')")
            conn.execute(
                "INSERT INTO inbox_marks (msg_id, verdict, classified_at,"
                " bucket, summary) VALUES ('m1','task',"
                "'2026-12-29T08:01:00','must','明天交作业')")
            conn.commit()

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_login_stores_token_not_password(self) -> None:
        with mock.patch.object(cloud_sync, "_request",
                               return_value=(200, {"ok": True,
                                                   "username": "noti",
                                                   "token": "tok-1"})) as req:
            result = cloud_sync.login(self.data_dir, "noti", "secret6")
        self.assertTrue(result["logged_in"])
        payload = req.call_args[0][3]
        self.assertEqual(payload["client"], "desktop")
        saved = (self.data_dir / "cloud_sync.json").read_text(encoding="utf-8")
        self.assertIn("tok-1", saved)
        self.assertNotIn("secret6", saved)

    def test_login_rejected_raises_human_error(self) -> None:
        with mock.patch.object(
                cloud_sync, "_request",
                return_value=(401, {"error": "用户名或密码不正确"})):
            with self.assertRaises(cloud_sync.CloudSyncError) as ctx:
                cloud_sync.login(self.data_dir, "noti", "wrong")
        self.assertIn("不正确", str(ctx.exception))
        self.assertFalse(cloud_sync.status(self.data_dir)["logged_in"])

    def test_sync_pushes_once_then_dedupes_and_pulls(self) -> None:
        state = cloud_sync.load_state(self.data_dir)
        state["token"] = "tok-1"
        cloud_sync.save_state(self.data_dir, state)
        pushed_ops: list = []

        def fake_request(base, method, path, payload=None, token="",
                         timeout=20.0):
            if path.startswith("/api/v1/sync/snapshot"):
                return 200, {"entries": [], "head": 5, "cursor": 5,
                             "has_more": False}
            if path.startswith("/api/v1/sync/pull"):
                self.assertIn("kinds=task,subscription_group,profile", path)
                return 200, {"entries": [{
                    "entity": {"entity_id": "task-mobile1", "kind": "task",
                               "deleted": False,
                               "fields": {"summary": "手机上建的待办",
                                          "status": "open",
                                          "created_at": "2026-12-29T09:00:00",
                                          "starred": True}}}],
                    "next_cursor": 5, "has_more": False, "head": 5}
            pushed_ops.extend(payload["ops"])
            return 200, {"acked": [{"op_id": op["op_id"], "applied": True}
                                   for op in payload["ops"]], "head": 9}

        with mock.patch.object(cloud_sync, "_request",
                               side_effect=fake_request):
            first = cloud_sync.sync_now(self.data_dir, self.store)
            second = cloud_sync.sync_now(self.data_dir, self.store)
        # 1 待办 + 1 收件箱通知 + 1 订阅群（消息里读到的高数群）+ 4 渠道心跳
        self.assertEqual(first["pushed"], 7)
        # 内容没变的靠哈希去重，只有四渠道心跳每轮强制推
        self.assertEqual(second["pushed"], 4)
        kinds = {op["kind"] for op in pushed_ops}
        self.assertEqual(kinds, {"task", "inbox_notice",
                                 "subscription_group", "source_status"})
        group = next(op for op in pushed_ops
                     if op["kind"] == "subscription_group")
        self.assertEqual(group["entity_id"],
                         cloud_sync._group_entity_id("qq", "高数群"))
        self.assertEqual(group["patch"]["channel"], "qq")
        self.assertFalse(group["patch"]["subscribed"])  # 没传配置=没订阅
        self.assertEqual(group["patch"]["last_active_at"],
                         "2026-12-29T08:00:00")
        notice = next(op for op in pushed_ops if op["kind"] == "inbox_notice")
        self.assertEqual(notice["patch"]["bucket"], "must")
        self.assertEqual(notice["source"], "ingest")
        self.assertNotIn("group_id", json.dumps(pushed_ops))
        self.assertNotIn('"g1"', json.dumps(pushed_ops))  # 平台群 ID 不上云
        with self.store._connect() as conn:
            row = conn.execute(
                "SELECT summary, starred FROM tasks WHERE task_key=?",
                ("cloud:task-mobile1",)).fetchone()
        self.assertEqual(row[0], "手机上建的待办")
        self.assertEqual(row[1], 1)

    def test_sync_without_login_fails_loudly(self) -> None:
        with self.assertRaises(cloud_sync.CloudSyncError):
            cloud_sync.sync_now(self.data_dir, self.store)

    # ---- 订阅群 / 资料共用脚手架 ----

    def _settings(self, **overrides):
        env_path = self.data_dir / ".env"
        env_path.write_text(
            "NOTI_GROUPS=g1\nNOTI_QQ_PINNED_GROUPS=\n"
            "NOTI_WECHAT_GROUP_WHITELIST=\nNOTI_WECHAT_PINNED_GROUPS=wx1@chatroom\n"
            "NOTI_DINGTALK_GROUP_WHITELIST=\nNOTI_CHAOXING_GROUP_WHITELIST=cx1\n",
            encoding="utf-8")
        values = dict(
            env_file=env_path,
            group_whitelist=("g1",), qq_pinned_groups=(),
            group_aliases={}, official_bot_enabled=True, onebot_enabled=False,
            appid="app-1", secret="secret-1",
            wechat_enabled=True, wechat_group_whitelist=(),
            wechat_pinned_groups=("wx1@chatroom",), wechat_group_aliases={},
            dingtalk_enabled=False, dingtalk_group_whitelist=(),
            chaoxing_enabled=True, chaoxing_group_whitelist=("cx1",),
        )
        values.update(overrides)
        return SimpleNamespace(**values)

    def _seed_channel_groups(self) -> None:
        with self.store._connect() as conn:
            conn.executemany(
                "INSERT INTO messages (msg_id, source, group_id, group_name,"
                " sender_name, ts, received_at, content, source_text)"
                " VALUES (?,?,?,?,?,?,?,?,?)",
                [("mw", "wechat", "wx1@chatroom", "微信通知群", "老师",
                  "2026-12-29T08:10:00", "2026-12-29T08:10:00", "x", "x"),
                 ("md", "dingtalk", "dt1", "钉钉通知群", "老师",
                  "2026-12-29T08:20:00", "2026-12-29T08:20:00", "x", "x"),
                 ("mc", "chaoxing", "cx1", "高等数学", "老师",
                  "2026-12-29T08:30:00", "2026-12-29T08:30:00", "x", "x")])
            conn.commit()

    def _login(self) -> None:
        state = cloud_sync.load_state(self.data_dir)
        state["token"] = "tok-1"
        cloud_sync.save_state(self.data_dir, state)

    def _fake_cloud(self, pull_entries=(), snapshot_entries=()):
        """返回 (fake_request, pushed_ops, paths)。"""
        pushed_ops: list = []
        paths: list = []

        def fake_request(base, method, path, payload=None, token="",
                         timeout=20.0):
            paths.append(path)
            if path.startswith("/api/v1/sync/snapshot"):
                return 200, {"entries": list(snapshot_entries), "head": 5,
                             "cursor": 5, "has_more": False}
            if path.startswith("/api/v1/sync/pull"):
                return 200, {"entries": [{"entity": entity}
                                         for entity in pull_entries],
                             "next_cursor": 6, "has_more": False, "head": 6}
            pushed_ops.extend(payload["ops"])
            return 200, {"acked": [{"op_id": op["op_id"], "applied": True}
                                   for op in payload["ops"]], "head": 9}

        return fake_request, pushed_ops, paths

    def test_pushes_four_channel_groups_and_source_status(self) -> None:
        self._seed_channel_groups()
        self._login()
        settings = self._settings(
            group_whitelist=("g1", "qq-unknown"), qq_pinned_groups=("g1",))
        fake, pushed_ops, _paths = self._fake_cloud()
        with mock.patch.object(cloud_sync, "_request", side_effect=fake):
            cloud_sync.sync_now(self.data_dir, self.store, settings=settings)
        groups = {op["patch"]["channel"]: op for op in pushed_ops
                  if op["kind"] == "subscription_group"}
        # qq-unknown 还不知道群名：不推，更不能拿 ID 当名字推
        self.assertEqual(set(groups), {"qq", "wechat", "dingtalk", "chaoxing"})
        self.assertEqual(groups["qq"]["patch"]["name"], "高数群")
        self.assertTrue(groups["qq"]["patch"]["subscribed"])
        self.assertTrue(groups["qq"]["patch"]["pinned"])
        self.assertFalse(groups["wechat"]["patch"]["subscribed"])
        self.assertTrue(groups["wechat"]["patch"]["pinned"])
        self.assertFalse(groups["dingtalk"]["patch"]["subscribed"])
        self.assertTrue(groups["chaoxing"]["patch"]["subscribed"])
        self.assertEqual(groups["chaoxing"]["patch"]["last_active_at"],
                         "2026-12-29T08:30:00")
        ranks = [op["patch"]["sort_rank"] for op in groups.values()]
        self.assertEqual(sorted(ranks), [0, 1, 2, 3])
        # 置顶的两个排在前面
        self.assertEqual(groups["qq"]["patch"]["sort_rank"], 0)
        statuses = {op["patch"]["channel"]: op["patch"] for op in pushed_ops
                    if op["kind"] == "source_status"}
        self.assertEqual(set(statuses),
                         {"qq", "wechat", "dingtalk", "chaoxing"})
        self.assertTrue(statuses["qq"]["online"])
        self.assertTrue(statuses["wechat"]["online"])
        self.assertFalse(statuses["dingtalk"]["online"])  # 没启用
        self.assertTrue(statuses["chaoxing"]["online"])
        self.assertTrue(all(patch["heartbeat_at"]
                            for patch in statuses.values()))
        # 平台群 ID 一个都不许上云；资料没改过也不推（免得空资料盖手机端）
        wire = json.dumps(pushed_ops, ensure_ascii=False)
        for platform_id in ("g1", "wx1@chatroom", "dt1", "cx1", "qq-unknown"):
            self.assertNotIn('"%s"' % platform_id, wire)
        self.assertNotIn("profile", {op["kind"] for op in pushed_ops})

    def test_pull_group_edits_write_back_whitelist_and_pinned(self) -> None:
        self._seed_channel_groups()
        self._login()
        settings = self._settings()
        edits = [
            {"entity_id": "group-a", "kind": "subscription_group",
             "fields": {"channel": "qq", "name": "高数群",
                        "subscribed": False, "pinned": True}},
            {"entity_id": "group-b", "kind": "subscription_group",
             "fields": {"channel": "wechat", "name": "微信通知群",
                        "subscribed": True, "pinned": False}},
            {"entity_id": "group-c", "kind": "subscription_group",
             "fields": {"channel": "dingtalk", "name": "钉钉通知群",
                        "subscribed": True, "pinned": True}},
            {"entity_id": "group-d", "kind": "subscription_group",
             "fields": {"channel": "qq", "name": "不存在的群",
                        "subscribed": True, "pinned": True}},
        ]
        fake, _ops, paths = self._fake_cloud(pull_entries=edits)
        with mock.patch.object(cloud_sync, "_request", side_effect=fake):
            with self.assertLogs("noti.cloud_sync", level="WARNING") as logs:
                result = cloud_sync.sync_now(
                    self.data_dir, self.store, settings=settings)
        self.assertIn("kinds=task,subscription_group,profile",
                      next(p for p in paths if "/sync/pull" in p))
        self.assertEqual(settings.group_whitelist, ())          # 手机取消订阅
        self.assertEqual(settings.qq_pinned_groups, ("g1",))    # 手机置顶
        self.assertEqual(settings.wechat_group_whitelist, ("wx1@chatroom",))
        self.assertEqual(settings.wechat_pinned_groups, ())
        self.assertEqual(settings.dingtalk_group_whitelist, ("dt1",))
        env_text = Path(settings.env_file).read_text(encoding="utf-8")
        self.assertIn("NOTI_GROUPS=\n", env_text)
        self.assertIn("NOTI_QQ_PINNED_GROUPS=g1", env_text)
        self.assertIn("NOTI_WECHAT_GROUP_WHITELIST=wx1@chatroom", env_text)
        self.assertIn("NOTI_DINGTALK_GROUP_WHITELIST=dt1", env_text)
        # 钉钉没有置顶配置项：置顶落本机状态，下轮推送带上
        state = cloud_sync.load_state(self.data_dir)
        dingtalk_id = cloud_sync._group_entity_id("dingtalk", "钉钉通知群")
        self.assertTrue(state["group_pinned"][dingtalk_id])
        # 映射不到的群不乱写，并留下日志说明
        self.assertTrue(any("不存在的群" in line for line in logs.output))
        self.assertGreaterEqual(result["applied"], 3)

    def test_pull_group_edit_with_ambiguous_name_writes_nothing(self) -> None:
        with self.store._connect() as conn:
            conn.execute(
                "INSERT INTO messages (msg_id, source, group_id, group_name,"
                " ts, received_at, content, source_text) VALUES"
                " ('m2','qqbot','g2','高数群','2026-12-29T08:05:00',"
                "'2026-12-29T08:05:00','x','x')")
            conn.commit()
        self._login()
        settings = self._settings()
        edits = [{"entity_id": "group-a", "kind": "subscription_group",
                  "fields": {"channel": "qq", "name": "高数群",
                             "subscribed": False, "pinned": True}}]
        fake, _ops, _paths = self._fake_cloud(pull_entries=edits)
        with mock.patch.object(cloud_sync, "_request", side_effect=fake):
            with self.assertLogs("noti.cloud_sync", level="WARNING") as logs:
                cloud_sync.sync_now(self.data_dir, self.store,
                                    settings=settings)
        self.assertEqual(settings.group_whitelist, ("g1",))  # 同名两群，不猜
        self.assertEqual(settings.qq_pinned_groups, ())
        self.assertTrue(any("同名" in line for line in logs.output))

    def test_bootstrap_snapshot_applies_group_and_profile_once(self) -> None:
        # 游标已被旧版同步推进时，手机端先改的订阅/资料靠首次快照补拉
        self._seed_channel_groups()
        self._login()
        settings = self._settings()
        snapshot = [
            {"entity_id": "profile", "kind": "profile",
             "fields": {"nickname": "手机昵称", "avatar_preset": "teal",
                        "school": "某某大学"}},
            {"entity_id": "group-a", "kind": "subscription_group",
             "fields": {"channel": "qq", "name": "高数群",
                        "subscribed": False, "pinned": False}},
        ]
        fake, _ops, paths = self._fake_cloud(snapshot_entries=snapshot)
        with mock.patch.object(cloud_sync, "_request", side_effect=fake):
            cloud_sync.sync_now(self.data_dir, self.store, settings=settings)
            cloud_sync.sync_now(self.data_dir, self.store, settings=settings)
        self.assertEqual(settings.group_whitelist, ())
        profile = cloud_sync.get_profile(self.data_dir)["profile"]
        self.assertEqual(profile["nickname"], "手机昵称")
        self.assertEqual(profile["avatar_preset"], "teal")
        self.assertEqual(profile["school"], "某某大学")
        snapshot_calls = [p for p in paths if "/sync/snapshot" in p]
        self.assertEqual(len(snapshot_calls), 1)  # 只补拉一次
        self.assertIn("kinds=subscription_group,profile", snapshot_calls[0])

    def test_profile_validation_and_dirty_fields_only_push(self) -> None:
        with self.assertRaises(cloud_sync.CloudSyncError):
            cloud_sync.save_profile(self.data_dir, {"gender": "x"})
        with self.assertRaises(cloud_sync.CloudSyncError):
            cloud_sync.save_profile(self.data_dir, {"birthday": "2026-02-30"})
        with self.assertRaises(cloud_sync.CloudSyncError):
            cloud_sync.save_profile(self.data_dir, {"nickname": "长" * 33})
        saved = cloud_sync.save_profile(
            self.data_dir, {"school": "某某大学", "nickname": ""})
        self.assertTrue(saved["pending"])
        self._login()
        # 手机端改了昵称和年级；本机只改了学校，推送不许盖掉手机端字段
        pull = [{"entity_id": "profile", "kind": "profile",
                 "fields": {"nickname": "手机昵称", "grade": "大二",
                            "school": "手机填的学校"}}]
        fake, pushed_ops, _paths = self._fake_cloud(pull_entries=pull)
        with mock.patch.object(cloud_sync, "_request", side_effect=fake):
            cloud_sync.sync_now(self.data_dir, self.store,
                                settings=self._settings())
        profile_ops = [op for op in pushed_ops if op["kind"] == "profile"]
        self.assertEqual(len(profile_ops), 1)
        self.assertEqual(profile_ops[0]["entity_id"], "profile")
        self.assertEqual(profile_ops[0]["patch"], {"school": "某某大学"})
        after = cloud_sync.get_profile(self.data_dir)
        self.assertFalse(after["pending"])  # 推成功清待同步标记
        self.assertEqual(after["profile"]["nickname"], "手机昵称")
        self.assertEqual(after["profile"]["grade"], "大二")
        self.assertEqual(after["profile"]["school"], "某某大学")

    def test_spki_pin_matches_openssl(self) -> None:
        key = self.data_dir / "key.pem"
        cert = self.data_dir / "cert.pem"
        subprocess.run(
            ["openssl", "req", "-x509", "-newkey", "rsa:2048", "-keyout",
             str(key), "-out", str(cert), "-days", "1", "-nodes",
             "-subj", "/CN=test"], check=True, capture_output=True)
        der = subprocess.run(
            ["openssl", "x509", "-in", str(cert), "-outform", "DER"],
            check=True, capture_output=True).stdout
        pub = subprocess.run(
            ["openssl", "x509", "-in", str(cert), "-pubkey", "-noout"],
            check=True, capture_output=True).stdout
        spki_der = subprocess.run(
            ["openssl", "pkey", "-pubin", "-outform", "DER"],
            input=pub, check=True, capture_output=True).stdout
        import base64
        import hashlib
        expected = "sha256/" + base64.b64encode(
            hashlib.sha256(spki_der).digest()).decode()
        self.assertEqual(cloud_sync.spki_pin(der), expected)


class CloudProfileApiTest(unittest.TestCase):
    """GET/POST /api/cloud/profile：读写资料，保存触发云同步。"""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.data_dir = self.root / "data"
        env_path = self.root / ".env"
        env_path.write_text("NOTI_GROUPS=\n", encoding="utf-8")
        self.settings = Settings(
            web_host="127.0.0.1", web_port=0, web_token="secret",
            data_dir=self.data_dir, env_file=env_path)
        self.store = Store(self.root / "api.sqlite3")
        self.server = TaskWebServer(self.settings, self.store)
        self.assertTrue(self.server.start())
        self.addCleanup(self.server.stop)
        self.base = f"http://127.0.0.1:{self.server.server.server_address[1]}"

    def _request(self, method: str, payload: dict | None = None):
        request = urllib.request.Request(
            self.base + "/api/cloud/profile",
            data=json.dumps(payload).encode("utf-8")
            if payload is not None else None,
            headers={"X-Token": "secret",
                     "Content-Type": "application/json"},
            method=method)
        try:
            with urllib.request.urlopen(request, timeout=5) as response:
                return response.status, json.loads(
                    response.read().decode("utf-8"))
        except urllib.error.HTTPError as error:
            return error.code, json.loads(error.read().decode("utf-8"))

    def test_profile_round_trip_and_save_triggers_sync(self) -> None:
        status, body = self._request("GET")
        self.assertEqual(status, 200)
        self.assertFalse(body["logged_in"])
        self.assertEqual(body["profile"]["nickname"], "")

        # 还没登录：先存本机，pending 等登录后同步
        status, body = self._request("POST", {
            "nickname": "木村", "gender": "male", "birthday": "2005-01-02",
            "school": "某某大学", "class_name": "计科 2301 班",
            "grade": "大二", "avatar_preset": "cobalt"})
        self.assertEqual(status, 200, body)
        self.assertTrue(body["pending"])
        self.assertNotIn("sync", body)

        status, body = self._request("POST", {"birthday": "2005-13-02"})
        self.assertEqual(status, 400)
        self.assertIn("生日", body["error"])

        # 登录后保存：触发一轮同步，资料实体推上云，pending 清掉
        state = cloud_sync.load_state(self.data_dir)
        state["token"] = "tok-1"
        state["groups_profile_bootstrapped"] = True
        cloud_sync.save_state(self.data_dir, state)
        pushed_ops: list = []

        def fake_request(base, method, path, payload=None, token="",
                         timeout=20.0):
            if path.startswith("/api/v1/sync/pull"):
                return 200, {"entries": [], "next_cursor": 6,
                             "has_more": False, "head": 6}
            pushed_ops.extend(payload["ops"])
            return 200, {"acked": [{"op_id": op["op_id"], "applied": True}
                                   for op in payload["ops"]], "head": 9}

        with mock.patch.object(cloud_sync, "_request",
                               side_effect=fake_request):
            status, body = self._request("POST", {"nickname": "新昵称"})
        self.assertEqual(status, 200, body)
        self.assertIn("sync", body)
        self.assertFalse(body["pending"])
        self.assertEqual(body["profile"]["nickname"], "新昵称")
        self.assertEqual(body["profile"]["school"], "某某大学")
        profile_ops = [op for op in pushed_ops if op["kind"] == "profile"]
        self.assertEqual(len(profile_ops), 1)
        # 登录前攒的字段和这次改的一起推
        self.assertEqual(profile_ops[0]["patch"]["nickname"], "新昵称")
        self.assertEqual(profile_ops[0]["patch"]["avatar_preset"], "cobalt")

        status, body = self._request("GET")
        self.assertEqual(body["profile"]["nickname"], "新昵称")
        self.assertTrue(body["logged_in"])


if __name__ == "__main__":
    unittest.main()
