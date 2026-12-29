"""R1 路由表契约：93 条 path 一条不丢、免鉴权边界不变、别名仍按 path 二次分派。"""

from __future__ import annotations

import ast
import unittest
from pathlib import Path

from noti import routes, webapp, settings_api

WEBAPP_SRC = Path(webapp.__file__).read_text(encoding="utf-8")
# R2 把 settings 的三个 POST 处理函数搬去了 settings_api.py（同一 Handler 的 mixin）。
SETTINGS_API_SRC = Path(settings_api.__file__).read_text(encoding="utf-8")
HANDLER_SOURCES = (WEBAPP_SRC, SETTINGS_API_SRC)

# 改造前 do_GET / do_POST 的分派分支展开后的全部 path（审查基线 %TEMP%\r1-route-baseline.txt）。
BASELINE_GET = (
    '/',
    '/api/announcements',
    '/api/app/qr.png',
    '/api/backup',
    '/api/cloud/status',
    '/api/chaoxing/cookie/status',
    '/api/chaoxing/courses',
    '/api/chaoxing/status',
    '/api/config/audit',
    '/api/dingtalk/groups',
    '/api/dingtalk/status',
    '/api/donate/qr.png',
    '/api/donate/alipay.png',
    '/api/firewall/status',
    '/api/groups/suggest',
    '/api/health',
    '/api/history/fetch/status',
    '/api/history/floor',
    '/api/hosting/status',
    '/api/inbox',
    '/api/inbox/classify/status',
    '/api/inbox/image',
    '/api/insights',
    '/api/lab/rules',
    '/api/lab/search',
    '/api/lab/status',
    '/api/meta',
    '/api/engine/doctor',
    '/api/engine/groups',
    '/api/engine/install/status',
    '/api/engine/status',
    '/api/notices',
    '/api/onboarding',
    '/api/onboarding/next',
    '/api/onboarding/status',
    '/api/overview',
    '/api/pair/info',
    '/api/pair/pending',
    '/api/pair/status',
    '/api/ping',
    '/api/qq/groups/status',
    '/api/selfcheck',
    '/api/settings',
    '/api/setup/status',
    '/api/sync/info',
    '/api/sync/qr.png',
    '/api/sync/test',
    '/api/tasks',
    '/api/tunnel/status',
    '/api/update',
    '/api/wechat/connect/status',
    '/api/wechat/groups',
    '/api/wechat/status',
    '/api/wecom/kb/documents',
    '/api/wecom/memory',
    '/api/wecom/personas',
    '/api/wecom/status',
    '/wecom/ai/callback',
    '/calendar',
    '/calendar.ics',
    '/floatball',
    '/floatball.html',
    '/health',
    '/icon.svg',
    '/index.html',
    '/js/*',
    '/manifest.webmanifest',
    '/setup',
    '/sw.js',
)
BASELINE_POST = (
    '/api/cloud/login',
    '/api/cloud/register',
    '/api/cloud/change-password',
    '/api/cloud/logout',
    '/api/cloud/sync',
    '/api/chaoxing/auto_cookie',
    '/api/chaoxing/cookie/validate',
    '/api/dingtalk/scan',
    '/api/firewall/allow',
    '/api/history/fetch',
    '/api/history/fetch/cancel',
    '/api/hosting/start',
    '/api/hosting/stop',
    '/api/inbox/classify',
    '/api/inbox/classify/cancel',
    '/api/inbox/delete',
    '/api/inbox/promote',
    '/api/lab/events',
    '/api/lab/rules',
    '/api/lab/rules/test',
    '/api/engine/install',
    '/api/engine/launch',
    '/api/engine/open-qq',
    '/api/engine/restart',
    '/api/engine/stop',
    '/api/onboarding/accept',
    '/api/onboarding/run',
    '/api/pair/approve',
    '/api/pair/deny',
    '/api/pair/pending/clear',
    '/api/pair/public',
    '/api/pair/start',
    '/api/session/exchange',
    '/api/settings',
    '/api/settings/test-llm',
    '/api/settings/test-push',
    '/api/subscriptions',
    '/api/tasks/<id>',
    '/api/tasks/clear-finished',
    '/api/tasks/create',
    '/api/tasks/pin',
    '/api/tasks/star',
    '/api/tasks/urgent',
    '/api/tunnel/start',
    '/api/tunnel/stop',
    '/api/update/apply',
    '/api/update/download',
    '/api/update/rollback',
    '/api/wechat/connect',
    '/api/wecom/chat/test',
    '/api/wecom/config',
    '/api/wecom/kb/documents',
    '/api/wecom/kb/search',
    '/api/wecom/kb/sync',
    '/api/wecom/memory/clear',
    '/api/wecom/personas',
    '/api/wecom/test',
    '/wecom/ai/callback',
)

# 基线漏登、但改造前代码确实有的 POST：/api/dingtalk/scan 与 /api/wechat/scan 共用同一个分支。
BASELINE_MISSED = {"/api/wechat/scan"}
# 基线之后新增的路由（账号资料读写，2026-12-29）：GET/POST 各一条。
ADDED_GET = {"/api/cloud/profile"}
ADDED_POST = {"/api/cloud/profile"}

# 免鉴权 = 鉴权点之前的精确路径（GET 12 条 + /js/* 前缀 + POST 3 条）。
# /api/session/exchange 必须免鉴权：它本身就是「用令牌换 HttpOnly Cookie」的入口。
# /api/ping 必须免鉴权：公网探活没法带令牌，它只回 app 名、不含任何用户数据。
PUBLIC_GET = {
    "/health",
    "/api/health",
    "/manifest.webmanifest",
    "/icon.svg",
    "/sw.js",
    "/api/donate/qr.png",
    "/api/donate/alipay.png",
    "/api/onboarding",
    "/api/onboarding/next",
    "/api/onboarding/status",
    "/api/pair/status",
    "/api/ping",
    "/wecom/ai/callback",
}
PUBLIC_POST = {"/api/onboarding/accept", "/api/pair/start", "/api/session/exchange", "/wecom/ai/callback"}

ALIASES = (
    ("GET", "/health", "/api/health"),
    ("GET", "/floatball", "/floatball.html"),
    ("GET", "/", "/index.html"),
    ("POST", "/api/tunnel/start", "/api/pair/public"),
    ("POST", "/api/hosting/start", "/api/hosting/stop"),
)


def _table(method: str) -> dict:
    return routes.GET_ROUTES if method == "GET" else routes.POST_ROUTES


def _labels(method: str) -> set:
    """表项 + 模式项登记名，合起来就是「分派 path 清单」。"""
    table = _table(method)
    patterns = routes.GET_PATTERN_ROUTES if method == "GET" else routes.POST_PATTERN_ROUTES
    return set(table) | {label for *_rest, label in patterns}


def _handler_node(name: str) -> ast.FunctionDef:
    # R2 之后 settings 三个 POST 处理函数搬到 settings_api.py，所以两边都要找。
    for source in HANDLER_SOURCES:
        for node in ast.walk(ast.parse(source)):
            if isinstance(node, ast.FunctionDef) and node.name == name:
                return node
    raise AssertionError("webapp.py / settings_api.py 里都没有处理函数 %s" % name)


def _handler_src(name: str) -> str:
    for source in HANDLER_SOURCES:
        node = None
        for candidate in ast.walk(ast.parse(source)):
            if isinstance(candidate, ast.FunctionDef) and candidate.name == name:
                node = candidate
                break
        if node is not None:
            return ast.get_source_segment(source, node) or ""
    raise AssertionError("没有处理函数 %s" % name)


class RoutesTableTests(unittest.TestCase):
    def test_no_baseline_path_is_lost(self) -> None:
        self.assertEqual(sorted(set(BASELINE_GET) - _labels("GET")), [], "GET 表里缺 path")
        self.assertEqual(sorted(set(BASELINE_POST) - _labels("POST")), [], "POST 表里缺 path")

    def test_only_documented_extra_post_route(self) -> None:
        self.assertEqual(_labels("POST") - set(BASELINE_POST),
                         BASELINE_MISSED | ADDED_POST)
        self.assertEqual(_labels("GET") - set(BASELINE_GET), ADDED_GET)

    def test_counts(self) -> None:
        self.assertEqual(len(routes.GET_ROUTES), 69)  # 移除了社区在线数后 -1，支付宝收款码 +1，账号资料 +1
        self.assertEqual(len(routes.POST_ROUTES), 59)  # + 微信一键接入 + 待办星标 + 账号资料 + 注册/改密
        self.assertEqual(len(routes.GET_PATTERN_ROUTES), 1)   # /js/*
        self.assertEqual(len(routes.POST_PATTERN_ROUTES), 1)  # /api/tasks/<id>
        self.assertEqual(len(_labels("GET")), 70)  # 69 + /js/* 前缀
        self.assertEqual(len(_labels("POST")), 60)  # 59 + /api/tasks/<id>，另含基线漏登的 wechat/scan

    def test_every_registered_handler_exists(self) -> None:
        handlers = {name for name, _ in routes.GET_ROUTES.values()} | {
            name for name, _ in routes.POST_ROUTES.values()
        }
        for *_, handler, _public, _label in (
            *((p, h, pub, lab) for p, h, pub, lab in routes.GET_PATTERN_ROUTES),
            *((p, h, pub, lab) for p, h, pub, lab in routes.POST_PATTERN_ROUTES),
        ):
            handlers.add(handler)
        self.assertEqual(len(handlers), 124, "122 个普通 handler + 2 个前缀 handler")
        for name in handlers:
            _handler_node(name)

    def test_alias_groups_share_one_handler(self) -> None:
        for method, first, second in ALIASES:
            with self.subTest(pair=(first, second)):
                table = _table(method)
                self.assertEqual(table[first][0], table[second][0])

    def test_public_routes_are_exactly_the_pre_auth_ones(self) -> None:
        public_get = {path for path, (_, public) in routes.GET_ROUTES.items() if public}
        public_post = {path for path, (_, public) in routes.POST_ROUTES.items() if public}
        self.assertEqual(public_get, PUBLIC_GET)
        self.assertEqual(public_post, PUBLIC_POST)
        self.assertEqual(
            [(prefix, public, label) for prefix, _, public, label in routes.GET_PATTERN_ROUTES],
            [("/js/", True, "/js/*")],
        )

    def test_tasks_tail_is_a_pattern_entry(self) -> None:
        self.assertNotIn("/api/tasks/<id>", routes.POST_ROUTES)  # 不能按字面量登记
        self.assertEqual(
            [(prefix, public, label) for prefix, _, public, label in routes.POST_PATTERN_ROUTES],
            [("/api/tasks/", False, "/api/tasks/<id>")],
        )
        self.assertEqual(routes.match_pattern("POST", "/api/tasks/7"), ("_route_post_tasks", False))
        self.assertIsNone(routes.match_pattern("POST", "/api/tasks"))
        self.assertIsNone(routes.match_pattern("POST", "/api/meta"))

    def test_js_prefix_miss_falls_back_to_auth(self) -> None:
        """GET /js/ 未命中必须返回 False，让调用方继续走鉴权/404，不能回空响应。"""
        body = _handler_src("_route_get_js")
        self.assertIn("return True", body)
        self.assertIn("return False", body)


class DispatchStructureTests(unittest.TestCase):
    def test_dispatch_methods_have_no_hand_written_path_branches(self) -> None:
        for name in ("do_GET", "do_POST"):
            with self.subTest(method=name):
                leftovers = []
                for sub in ast.walk(_handler_node(name)):
                    if isinstance(sub, ast.If):
                        text = ast.unparse(sub.test)
                        if "path" in text and ("==" in text or " in " in text or "startswith" in text):
                            leftovers.append(text)
                self.assertEqual(leftovers, [], "dispatch 里又长回手写分支了")

    def test_dispatch_uses_tables_and_patterns(self) -> None:
        self.assertIn("routes.GET_ROUTES.get(path)", WEBAPP_SRC)
        self.assertIn("routes.POST_ROUTES.get(path)", WEBAPP_SRC)
        self.assertEqual(WEBAPP_SRC.count('routes.match_pattern("GET", path)'), 1)
        self.assertEqual(WEBAPP_SRC.count('routes.match_pattern("POST", path)'), 1)

    def test_auth_gate_sits_between_public_and_private_dispatch(self) -> None:
        for name in ("do_GET", "do_POST"):
            with self.subTest(method=name):
                body = _handler_src(name)
                public_at = body.index("entry[1]")
                auth_at = body.index("self._authorized()")
                private_at = body.index("getattr(self, entry[0])(path)", auth_at)
                self.assertLess(public_at, auth_at)
                self.assertLess(auth_at, private_at)


class AliasBehaviourTests(unittest.TestCase):
    def test_tunnel_confirm_gate_only_applies_to_the_new_path(self) -> None:
        body = _handler_src("_route_post_api_tunnel_start")
        self.assertIn('path == "/api/tunnel/start"', body)
        # 请求体只能读一次，所以确认闸改成 handler 自己比对 payload；
        # 但「只对新路径要确认」这条没变：path 判断必须排在 confirm 判断前面。
        self.assertLess(body.index('path == "/api/tunnel/start"'), body.index('payload.get("confirm") is not True'))

    def test_lab_events_route_keeps_its_own_handler(self) -> None:
        # 待回清单删掉后 /api/lab/events 单独一个 handler，不再靠 path 分支区分。
        self.assertEqual(routes.POST_ROUTES["/api/lab/events"][0], "_route_post_api_lab_events")
        self.assertNotIn("/api/lab/replies/ack", routes.POST_ROUTES)
        body = _handler_src("_route_post_api_lab_events")
        self.assertIn('payload.get("text")', body)
        self.assertIn("lab.extract_events", body)

    def test_hosting_alias_keeps_path_identity(self) -> None:
        self.assertIn('path.endswith("/start")', _handler_src("_route_post_api_hosting_start"))


if __name__ == "__main__":
    unittest.main()
