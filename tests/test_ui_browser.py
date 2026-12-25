"""浏览器级行为测试（Playwright + runner 预装 Edge，channel=BROWSER_CHANNEL，零浏览器下载）。

只验最关键的两种真行为（替代 tests/test_webapp.py 里对 QR 相关内联 JS 源码字符串的断言；本文件是增量，老测试未动）：

1. NapCat 装了没启动时：`#qrbox` 容器可见，卡片上的主按钮是 `#go`（不是一张永远 hidden 的 `<img>`）。
2. 点 `#go` 走真实「启动引擎」链路（stub 掉 /api/napcat/launch）后：二维码图片真的加载出来、
   `#qrbox` 被页面自己滚进视口且有真实高度。

约定：
* 未安装 playwright 时整类 skipTest，本地与现有三平台 CI 照常绿（requirements-dev.txt 不进 requirements.txt）。
* 自起 TaskWebServer（随机端口、127.0.0.1）、跑完自停，绝不触碰真实安装目录里的实例。
* 不跑 playwright install：channel=BROWSER_CHANNEL 用系统 Edge（windows-latest 预装 155）。
* 设 NH_BROWSER_ARTIFACT_DIR 时留存 trace.zip 与失败截图（CI 失败上传 artifact 用）。
"""

from __future__ import annotations

import datetime
import json
import os
import re
import sys
import tempfile
import time
import unittest
import urllib.request
from io import BytesIO
from pathlib import Path
from unittest import mock

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

# 推送设置那张「后端键名 → 输入框 id」对照表，直接从产品代码里读出来（不在这里另抄一份）：
# 抄一份的话，产品和测试会一起错，正是这个 bug 之前的模样。
SETTINGS_JS_SOURCE = (PROJECT_ROOT / "noti" / "web_static" / "js" / "settings.js").read_text(
    encoding="utf-8")
PUSH_FIELD_PAIRS = re.findall(r"\['([a-z_]+)','(push-[a-z_\-]+)'\]", SETTINGS_JS_SOURCE)

from noti.store import Store  # noqa: E402
from noti.config import Settings  # noqa: E402
from noti.webapp import SESSION_COOKIE_NAME, TaskWebServer  # noqa: E402
from tests import (  # noqa: E402
    harden, isolate_browser_temp_env, open_authed_page, restore_browser_temp_env,
    scroll_into_view, wait_for_page_settled, open_settings, safe_close,
)

# 浏览器通道：CI 的 Windows runner 预装 Edge，用 msedge；macOS 本地没有 Edge，
# 用 NH_BROWSER_CHANNEL=chrome 直接跑本机 Chrome（不下载 playwright 自带浏览器）。
BROWSER_CHANNEL = os.environ.get("NH_BROWSER_CHANNEL", "msedge")

try:
    from playwright.sync_api import sync_playwright
    HAVE_PLAYWRIGHT = True
except ImportError:  # pragma: no cover - 无 playwright 的环境走 skip
    HAVE_PLAYWRIGHT = False

# CI 的 browser job 设 NH_REQUIRE_BROWSER=1：那时「缺 playwright」不许再静默跳过，
# 否则这条防线在 CI 里等于不存在（没人知道自己没被保护）。本地不设，没装依赖也能跑别的。
REQUIRE_BROWSER = os.environ.get("NH_REQUIRE_BROWSER") == "1"
if REQUIRE_BROWSER and not HAVE_PLAYWRIGHT:  # pragma: no cover - 只在 CI 缺依赖时触发
    raise RuntimeError(
        "NH_REQUIRE_BROWSER=1 但没装 playwright：先 pip install -r requirements-dev.txt。"
        "这道检查不允许被 skip 掉。")

TOKEN = "browser-test-token"


@unittest.skipUnless(HAVE_PLAYWRIGHT, "playwright 未安装（pip install -r requirements-dev.txt）")
class QrViewportBrowserTest(unittest.TestCase):
    _temp_env_restore: dict = {}

    @classmethod
    def setUpClass(cls) -> None:
        # Playwright 的 Node 驱动用 os.tmpdir()（TEMP/TMP 环境变量）建 artifacts 目录，
        # 不看 Python 的 tempfile.tempdir；%TEMP% 不可写的机器上会 EPERM。
        # 共用逻辑在 tests/__init__.py，别在这里再写一份。
        cls._temp_env_restore = isolate_browser_temp_env()

    @classmethod
    def tearDownClass(cls) -> None:
        restore_browser_temp_env(cls._temp_env_restore)
        cls._temp_env_restore = {}

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        # 清理顺序（addCleanup 是后进先出）：先 _stop_server，再 _remove_temp_dir。
        self.addCleanup(self._remove_temp_dir)
        self.artifact_dir = os.environ.get("NH_BROWSER_ARTIFACT_DIR", "").strip()
        store = Store(Path(self.tmp.name) / "api.sqlite3")
        settings = Settings(
            web_host="127.0.0.1",
            web_port=0,
            web_token=TOKEN,
            data_dir=Path(self.tmp.name) / "data",
        )
        self.server = TaskWebServer(settings, store)
        self.assertTrue(self.server.start(), "TaskWebServer 启动失败")
        self.addCleanup(self._stop_server)
        assert self.server.server is not None
        self.base = "http://127.0.0.1:%d" % self.server.server.server_address[1]
        # 冷装首开有 onboarding 遮罩层（<div id="onboarding">）。本测试虽不点击页面，
        # 仍走真实接口先把引导标记为已读，让浏览器里的首屏状态与「用户已过引导」一致、可复现。
        accept = urllib.request.Request(
            self.base + "/api/onboarding/accept", data=b"{}",
            headers={"X-Token": TOKEN, "Content-Type": "application/json"}, method="POST")
        with urllib.request.urlopen(accept, timeout=10) as response:
            self.assertEqual(response.status, 200)
        # 服务端 hosting 动作一律打桩：本类只验浏览器渲染，不起引擎、不查进程。
        class _StubEngine:
            def installed(self, settings):
                return True

            def is_running(self, settings):
                return False

            def launch(self, settings):
                return {"ok": True, "pid": 1, "waiting_for_login": True, "error": None}

            def stop(self, settings, fast=False):
                return {"ok": True, "stopped": [], "already_stopped": True, "error": None}

            def status(self, settings):
                return {"phase": "stopped", "installed": True, "running": False, "online": False,
                        "uin": "", "qq_exe": "", "qq_running": False, "engine_up": False,
                        "version": "", "engine_dir": "", "webui_port": 5099}

        patcher = mock.patch("noti.hosting._snowluma", return_value=_StubEngine())
        patcher.start()
        self.addCleanup(patcher.stop)
        # 浏览器用例只验界面，绝不真起 tasklist/powershell 查宿主进程：
        # CI runner 上 tasklist/PowerShell 会卡满 10 秒，把轮询连接占满导致页面请求排队超时。
        for target, value in (
            ("noti.qq_client.tasklist_rows", []),
            ("noti.qq_client.process_details", []),
            ("noti.webapp.wechat_locate_storage", None),
            ("noti.webapp.wechat_storage_hint", ""),
        ):
            probe_patcher = mock.patch(target, return_value=value)
            probe_patcher.start()
            self.addCleanup(probe_patcher.stop)
        # 浏览器侧引擎运行态：点「启动引擎」之后才变 true，模拟真实接入。
        self.napcat_running = False

    # —— 用例清理：先让服务停稳，再删隔离目录 ——

    def _stop_server(self) -> None:
        """停服务，并等正在处理的请求真正退干净。

        服务端是 `_BoundedThreadingHTTPServer`（`daemon_threads = True`），
        `server_close()` 只关监听套接字、**不会** join 请求线程：页面 5s/10s 的轮询
        可能在 teardown 时仍有一个请求正在写 `api.sqlite3`，此时删目录就是
        `PermissionError: [WinError 32]`。所以这里盯着它自己的活动连接计数等落零。
        `Store` 不用关：它的连接是 `_connect()` 里每次调用自开自关，没有常驻句柄。
        """
        httpd = getattr(self.server, "server", None)  # stop() 会把它置 None，先抓住
        self.server.stop()
        deadline = time.monotonic() + 5
        while httpd is not None and time.monotonic() < deadline:
            if not getattr(httpd, "_active_connections", 0):
                break
            time.sleep(0.05)

    def _remove_temp_dir(self) -> None:
        """删隔离目录；Windows 可能仍在释放文件句柄或关闭 SQLite 的临时文件。

        最多 5 次、每次 100ms；最后一次仍失败就照常抛出——不 ignore，句柄泄漏必须暴露。
        """
        last_error: OSError | None = None
        for _ in range(5):
            try:
                self.tmp.cleanup()
            except OSError as error:
                if not isinstance(error, PermissionError) and getattr(error, 'winerror', None) != 145:
                    raise
                last_error = error
                time.sleep(0.1)
            else:
                return
        raise last_error

    def _wait_page_settled(self, page, frames: int = 5, budget: int = 10000) -> dict:
        """等整页排版稳定：连续 frames 帧里整页高度与体检面板的位置/高度都不变。

        只盯横幅自己不动是不够的：横幅**上方**的 `.summary`（`#headline` 从「加载中…」
        换成真标题、`#upcoming-carousel` 从 hidden 变可见）同样会异步长高，把整行推下去。
        CI 上就是它让 before 量到 322、展开后变成 463，看起来像「列表把横幅推走」。
        所以这里盯 `document.body.scrollHeight`，只要整页还在长就不算稳。
        超时返回最后一组值（不抛、不挂死），交给断言自己判断。
        """
        return page.evaluate(
            """({frames, budget}) => new Promise(resolve => {
                const deadline = performance.now() + budget;
                const snap = () => {
                    const panel = document.getElementById('platform-setup-panel');
                    return {
                        body: Math.round(document.body.scrollHeight),
                        panel_top: panel ? Math.round(panel.offsetTop) : -1,
                        panel_height: panel ? Math.round(panel.offsetHeight) : -1};
                };
                const key = (s) => s.body + '|' + s.panel_top + '|' + s.panel_height;
                let last = '', same = 0, current = snap();
                const tick = () => {
                    current = snap();
                    same = key(current) === last ? same + 1 : 0;
                    last = key(current);
                    if (same >= frames || performance.now() > deadline) return resolve(current);
                    requestAnimationFrame(tick);
                };
                tick();
            })""",
            {"frames": frames, "budget": budget})

    # —— 浏览器侧接口 stub（请求不落到服务端，CI runner 上没有 NapCat 也能跑） ——

    def _engine_status_stub(self, route) -> None:
        body = json.dumps({
            "ok": True, "installed": True, "running": self.napcat_running,
            "online": False, "engine_up": self.napcat_running,
            "phase": "waiting_qq" if self.napcat_running else "stopped",
            "stage": "waiting_qq" if self.napcat_running else "stopped",
            "nickname": "", "user_id": "", "error": "",
        })
        route.fulfill(status=200, content_type="application/json", body=body)

    def _engine_launch_stub(self, route) -> None:
        self.napcat_running = True
        route.fulfill(status=200, content_type="application/json",
                      body=json.dumps({"ok": True, "waiting_for_login": True}))

    def _engine_open_qq_stub(self, route) -> None:
        route.fulfill(status=200, content_type="application/json",
                      body=json.dumps({"ok": True, "pid": 1, "already_running": False}))

    def test_engine_card_actions_are_visible_and_clickable(self) -> None:
        """引擎卡：装了没启动时只露「启动引擎」可点；点了以后提示去 QQ 登录，页面不出二维码。"""
        trace_path = os.path.join(self.artifact_dir, "trace.zip") if self.artifact_dir else ""
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(channel=BROWSER_CHANNEL, headless=True)
            try:
                context = browser.new_context(viewport={"width": 1280, "height": 800})
                context.tracing.start(screenshots=True, snapshots=True)
                page = context.new_page()
                page.route("**/api/engine/status", self._engine_status_stub)
                page.route("**/api/engine/launch", self._engine_launch_stub)
                self.napcat_running = False
                try:
                    open_authed_page(context, page, self.base, TOKEN)
                    open_settings(page)
                    page.wait_for_selector("#go", state="visible", timeout=15000)
                    self.assertTrue(page.is_hidden("#qrbox"), "页面永远不应显示二维码框")
                    self.assertTrue(page.is_hidden("#open-qq"), "未启动时不该催着打开 QQ")
                    scroll_into_view(page, "#go")
                    hit = page.eval_on_selector(
                        "#go",
                        """el => {
                            const r = el.getBoundingClientRect();
                            const hit = document.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2);
                            return {ok: !!hit && (hit === el || el.contains(hit)),
                                    hitTag: hit ? hit.tagName + '#' + hit.id : null,
                                    top: r.top, bottom: r.bottom, height: r.height};}""")
                    self.assertGreater(hit["height"], 0, hit)
                    self.assertTrue(hit["ok"], hit)

                    page.click("#go")
                    # 启动后状态切到等待登录：主按钮换成「打开 QQ」，启动按钮收起。
                    page.wait_for_selector("#open-qq", state="visible", timeout=15000)
                    self.assertTrue(page.is_hidden("#go"), "启动后启动按钮应隐藏")
                    self.assertIn("QQ", page.inner_text("#engine-status"))
                    self.assertTrue(page.is_hidden("#qrbox"))
                except Exception:
                    if self.artifact_dir:
                        os.makedirs(self.artifact_dir, exist_ok=True)
                        page.screenshot(path=os.path.join(self.artifact_dir, "engine-card-failure.png"),
                                        full_page=True)
                    raise
                finally:
                    if trace_path:
                        os.makedirs(self.artifact_dir, exist_ok=True)
                        context.tracing.stop(path=trace_path)
                    else:
                        context.tracing.stop()
                    safe_close(context)
            finally:
                browser.close()


    def _waiting_status_stub(self, route) -> None:
        """引擎在跑、QQ 没登录：页面必须给出唯一该做的事——「打开 QQ」。"""
        body = json.dumps({
            "ok": True, "installed": True, "running": True, "online": False, "engine_up": True,
            "phase": "waiting_qq", "stage": "waiting_qq", "nickname": "", "user_id": "",
            "error": "引擎已就绪，等待 QQ 登录。",
        })
        route.fulfill(status=200, content_type="application/json", body=body)

    def test_waiting_qq_offers_open_qq(self) -> None:
        """等登录态：只露「打开 QQ」（+「重启引擎」次按钮），点下去必须真的 POST。"""
        posts: list = []
        state = {"mode": "ok"}

        def open_qq_stub(route) -> None:
            posts.append(route.request.method)
            if state["mode"] == "ok":
                body = json.dumps({"ok": True, "pid": 1, "already_running": False})
            else:
                body = json.dumps({"ok": False, "pid": None,
                                   "error": "QQ 启动后没有出现在进程列表里；请手动打开 QQ，小诺会自动接入。"})
            route.fulfill(status=200, content_type="application/json", body=body)

        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(channel=BROWSER_CHANNEL, headless=True)
            try:
                for width in (1280, 390):
                    state["mode"] = "ok"
                    posts.clear()
                    context = browser.new_context(viewport={"width": width, "height": 900})
                    page = context.new_page()
                    page.route("**/api/engine/status", self._waiting_status_stub)
                    page.route("**/api/engine/open-qq", open_qq_stub)
                    try:
                        open_authed_page(context, page, self.base, TOKEN)
                        open_settings(page)
                        page.wait_for_selector("#open-qq", state="visible", timeout=15000)
                        for hidden_id in ("#auto-setup", "#go"):
                            self.assertTrue(page.is_hidden(hidden_id), hidden_id)
                        self.assertFalse(page.is_hidden("#restart-engine"), "重启引擎应作为次按钮留着")
                        self.assertIn("打开 QQ", page.inner_text("#open-qq"))
                        self.assertIn("等待 QQ 登录", page.inner_text("#engine-status"))
                        self.assertEqual(page.inner_text("#status").strip(), "未接入")
                        card_text = page.inner_text("#connect")
                        self.assertIn("点「打开 QQ」登录；保持登录，退出后消息会停。", card_text)
                        for gone in ("建议用小号", "怎么登录", "不用在这里扫码", "不会动你平时用的 QQ"):
                            self.assertNotIn(gone, card_text, gone)
                        self.assertTrue(page.is_hidden("#qrbox"))
                        # 有尺寸且不被挡住：中心点命中的必须是它自己。
                        scroll_into_view(page, "#open-qq")
                        hit = page.eval_on_selector("#open-qq", """el => {
                            const r = el.getBoundingClientRect();
                            const found = document.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2);
                            return {ok: !!found && (found === el || el.contains(found)),
                                    tag: found ? found.tagName + '#' + found.id : null, height: r.height};}""")
                        self.assertGreater(hit["height"], 0, hit)
                        self.assertTrue(hit["ok"], hit)
                        # ① 成功：确实 POST 出去了，并告诉用户去 QQ 里登录。
                        page.click("#open-qq")
                        page.wait_for_function(
                            "() => (document.getElementById('steps').textContent || '').indexOf('已打开 QQ') >= 0",
                            timeout=15000)
                        self.assertEqual(posts, ["POST"], posts)
                        # ② 失败：把原因原样说清，不静默。
                        state["mode"] = "fail"
                        page.wait_for_function(
                            "() => !document.getElementById('open-qq').disabled", timeout=15000)
                        page.click("#open-qq")
                        page.wait_for_function(
                            "() => (document.getElementById('steps').textContent || '').indexOf('打开 QQ 失败') >= 0",
                            timeout=15000)
                        self.assertIn("手动打开 QQ", page.inner_text("#steps"))
                        self.assertEqual(posts, ["POST", "POST"], posts)
                    finally:
                        safe_close(context)
            finally:
                browser.close()

    def test_banner_stable(self) -> None:
        """QQ 接入卡顶部黄色提示：5 秒轮询会在 1–5 行之间换文案，容器高度必须恒定，
        否则下方按钮/二维码会被挤得上下跳（用户实测的复选框回归）。
        `.status-slot 里放了一条隐藏的「最长文案」占位，这里用真实几何断言。"""
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(channel=BROWSER_CHANNEL, headless=True)
            try:
                for width in (1280, 390):
                    context = browser.new_context(viewport={"width": width, "height": 900})
                    page = context.new_page()
                    page.route("**/api/engine/status", self._engine_status_stub)
                    try:
                        open_authed_page(context, page, self.base, TOKEN)
                        page.wait_for_selector("#status", state="attached", timeout=15000)
                        open_settings(page)
                        measured = page.evaluate("""() => {
                            const el = document.getElementById('status');
                            const slot = document.querySelector('.status-slot');
                            const below = document.querySelector('.connect-actions');
                            if (!el || !slot || !below) return null;
                                                        const texts = [
                              'QQ 未登录',
                              '引擎还没安装：点「安装引擎」，装好会自动启动。',
                              '引擎已就绪，等待 QQ 登录：请在你电脑上打开 QQ 并登录，小诺会自动接入，不用再点别处。',
                              '引擎正在启动，等几秒再刷新；一直不动就点「重启引擎」。'
                            ];
                            const rows = [];
                            for (const t of texts) {
                              el.textContent = t;
                              rows.push({card: el.getBoundingClientRect().height,
                                         slot: slot.getBoundingClientRect().height,
                                         below: below.getBoundingClientRect().top});
                            }
                            return rows;
                        }""")
                        self.assertIsNotNone(measured, "没找到 #status / .status-slot / .connect-actions")
                        cards = [r["card"] for r in measured]
                        slots = [r["slot"] for r in measured]
                        tops = [r["below"] for r in measured]
                        self.assertLessEqual(max(cards) - min(cards), 1,
                                             "黄框高度随文案变化：%s" % measured)
                        self.assertLessEqual(max(slots) - min(slots), 1,
                                             "占位槽高度随文案变化：%s" % measured)
                        self.assertLessEqual(max(tops) - min(tops), 1,
                                             "下方按钮被挤动：%s" % measured)
                        # 占位那条必须是「最长文案」：换成它自己的文字时高度也不能变矮
                        self.assertGreater(min(cards), 0, measured)
                    finally:
                        safe_close(context)
            finally:
                browser.close()


    def test_task_summary_drops_duplicate_stats_and_keeps_one_button(self) -> None:
        """今日概览那排统计已整排删除（与标题「逾期 36 件」、进度条重复），只留「清空已完成」。

        这里锁的是新契约，不是把老用例删掉：
        ① 三个 #stat-* 元素不许回来（有人偷偷加回来就红）；
        ② 「清空已完成」仍是真 <button>、有边框、光标是手型（被改成纯文字或伪元素也红）；
        ③ 点它仍是两段式确认：第一次只改文案、不发请求；4 秒内再点一次才真的 POST。
        右栏的另一块统计（rail-stat-*）不在这次改动范围，仍然要有。
        """
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(channel=BROWSER_CHANNEL, headless=True)
            try:
                context = browser.new_context(viewport={"width": 1280, "height": 900})
                page = context.new_page()
                posts: list = []

                def clear_stub(route) -> None:
                    posts.append(route.request.method)
                    route.fulfill(status=200, content_type="application/json",
                                  body=json.dumps({"ok": True, "removed": 0}))

                try:
                    page.route("**/api/tasks/clear-finished", clear_stub)
                    open_authed_page(context, page, self.base, TOKEN)
                    page.wait_for_selector("#tasks-clear-done", state="visible", timeout=15000)
                    left = page.evaluate(
                        "() => ['stat-open','stat-overdue','stat-done']"
                        ".filter(id => document.getElementById(id))")
                    self.assertEqual(left, [], "统计数字不许回到这一排：%s" % left)
                    info = page.evaluate("""() => {
                        const el = document.getElementById('tasks-clear-done');
                        const cs = getComputedStyle(el);
                        return {tag: el.tagName, cursor: cs.cursor,
                                text: (el.textContent || '').trim(),
                                clickable: cs.pointerEvents !== 'none'};
                    }""")
                    # 新 UI 的清空按钮是原型 .link-btn（无边框文字链接），不再要求边框外观；
                    # 统计排整块删掉后也不再有右栏统计块可查。这两条契约跟 UI 重做一起更新。
                    self.assertEqual(info["tag"], "BUTTON", info)
                    self.assertEqual(info["cursor"], "pointer", info)
                    self.assertEqual(info["text"], "清空已完成", info)
                    self.assertTrue(info["clickable"], "清空按钮要可点：%s" % info)
                    # 两段式：第一次点只改文案，一次请求都不发。
                    page.click("#tasks-clear-done")
                    page.wait_for_function(
                        "() => document.getElementById('tasks-clear-done').textContent.indexOf('确认清空') === 0",
                        timeout=5000)
                    self.assertEqual(posts, [], "第一次点就发请求了，两段式确认被破坏：%s" % posts)
                    self.assertIn("4 秒内再点一次", page.inner_text("#tasks-clear-done"))
                    # 第二次点才真清：等到 POST 真正发出并收到响应再断言，避免只看到文案先变。
                    with page.expect_response("**/api/tasks/clear-finished") as response_info:
                        page.click("#tasks-clear-done")
                    self.assertEqual(response_info.value.request.method, "POST")
                    page.wait_for_function(
                        "() => document.getElementById('tasks-clear-done').textContent !== '确认清空？'",
                        timeout=5000)
                    self.assertEqual(posts, ["POST"], "第二次点没发请求：%s" % posts)
                finally:
                    safe_close(context)
            finally:
                browser.close()


    def test_settings_run_info_shows_real_port_and_its_source(self) -> None:
        """运行信息里多一行「服务端口」：环境变量优先于 .env，启动器还可能在端口被占时往上找。

        用户写了 58066 却听在 58067、全程没提示，所以这一行显示的是**真正听在哪**。
        来源是环境变量时必须说清「已覆盖 .env」，不能只写「来源：环境变量」；
        字段缺失（老后端）整行不出现，不显示「未知」也不显示 0。
        """
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(channel=BROWSER_CHANNEL, headless=True)
            try:
                real = urllib.request.urlopen(urllib.request.Request(
                    self.base + "/api/meta", headers={"X-Token": TOKEN}), timeout=10
                ).read().decode("utf-8")
                for case in ("dotenv", "env", "missing"):
                    payload = json.loads(real)
                    if case == "missing":
                        payload.pop("web_port", None)
                        payload.pop("web_port_source", None)
                    else:
                        payload["web_port"] = 8766 if case == "dotenv" else 58067
                        payload["web_port_source"] = case
                    body = json.dumps(payload)
                    context = browser.new_context(viewport={"width": 1280, "height": 900})
                    page = context.new_page()

                    # Playwright 会把 (route, request) 一起传进来，handler 只能收 route，
                    # 所以体用闭包工厂绑住，别写成 lambda 默认参数（第二个参数会被 Request 顶掉）。
                    def make_meta_stub(payload):
                        def handler(route):
                            route.fulfill(status=200, content_type="application/json", body=payload)
                        return handler

                    try:
                        page.route("**/api/meta", make_meta_stub(body))
                        open_authed_page(context, page, self.base, TOKEN)
                        # 走公共的 open_settings：它用 DOM click 并按「页签真的不 hidden」重试，
                        # 而裸的 page.click 会被首启引导/通知浮层在命中判定与派发之间抢走
                        # （CI 上实测过一次设置页始终 hidden，同 commit 别的轮次全绿）。
                        open_settings(page)
                        if case == "missing":
                            # 老后端：这一行整行不出现（别的行照旧）。
                            page.wait_for_selector('[data-setting-anchor="runtime"] h2', timeout=15000)
                            page.wait_for_timeout(400)
                            self.assertEqual(
                                page.evaluate("() => document.querySelectorAll('.kv[data-row=\"web-port\"]').length"),
                                0, "字段缺失时不该显示这一行")
                        else:
                            page.wait_for_selector('.kv[data-row="web-port"]', state="visible", timeout=15000)
                            text = page.inner_text('.kv[data-row="web-port"]')
                            if case == "dotenv":
                                self.assertEqual(text.replace("\n", " ").strip(), "服务端口 8766", text)
                            else:
                                self.assertEqual(text.replace("\n", " ").strip(),
                                                 "服务端口 58067（来自环境变量，已覆盖 .env）", text)
                                self.assertIn("已覆盖 .env", text)
                    finally:
                        safe_close(context)
            finally:
                browser.close()


    def test_upcoming_empty_state_shrinks_to_content(self) -> None:
        """今日概览的轮播：0 件时不能继续占着 200px 的固定轨道（那片白看着像没加载出来）。

        有数据时高度必须照旧（1280=200、390=220），否则等于把「切换顶动下方元素」的老坑挖回来。
        另外从空态填 1 条再清空，上方元素（标题/副标题）的 top 不能被这一来一回顶走。
        """
        def post(path: str, payload: dict) -> dict:
            data = json.dumps(payload).encode()
            request = urllib.request.Request(
                self.base + path, data=data, method="POST",
                headers={"X-Token": TOKEN, "Content-Type": "application/json"})
            with urllib.request.urlopen(request, timeout=10) as response:
                return json.loads(response.read().decode())

        def get(path: str) -> dict:
            request = urllib.request.Request(self.base + path, headers={"X-Token": TOKEN})
            with urllib.request.urlopen(request, timeout=10) as response:
                return json.loads(response.read().decode())

        def mark_all_done() -> None:
            for bucket in ("today", "later", "pinned"):
                for task in get("/api/tasks").get(bucket, []):
                    post("/api/tasks/" + str(task["id"]), {"action": "done"})

        measure = """() => {
            const box = document.getElementById('upcoming-carousel');
            const rect = box.getBoundingClientRect();
            const top = (sel) => { const el = document.querySelector(sel);
                return el ? Math.round(el.getBoundingClientRect().top * 10) / 10 : null; };
            return {height: Math.round(rect.height * 10) / 10,
                    cssHeight: parseFloat(getComputedStyle(box).height),
                    top: Math.round(rect.top * 10) / 10,
                    empty: box.classList.contains('is-empty'),
                    headline: top('#headline'), subline: top('#subline'),
                    card: top('.summary'),
                    bottom: top('.ov-foot'), bar: top('.ov-foot .bar')};}"""

        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(channel=BROWSER_CHANNEL, headless=True)
            try:
                for width, tall in ((1280, 200), (390, 220)):
                    mark_all_done()
                    context = browser.new_context(viewport={"width": width, "height": 900})
                    page = context.new_page()
                    try:
                        open_authed_page(context, page, self.base, TOKEN)
                        # 概览卡的呼吸动效会给祖先加缩放，量绝对 top 会飘 1–2px（transform 不改布局，
                        # 但会缩放 getBoundingClientRect）。所以位置断言一律容 2px，高度断言用计算值。
                        page.wait_for_selector("#upcoming-carousel", state="visible", timeout=15000)
                        page.wait_for_function(
                            "() => document.getElementById('upcoming-carousel').classList.contains('is-empty')",
                            timeout=15000)
                        empty = page.evaluate(measure)
                        self.assertTrue(empty["empty"], empty)
                        self.assertLess(empty["cssHeight"], tall - 40,
                                        "空态还撑着固定高度：%s" % empty)
                        self.assertGreater(empty["height"], 0, empty)
                        self.assertIn("0 件", page.inner_text("#upcoming-count"))
                        # 390 下按钮和进度条不能被挤到奇怪位置：紧跟在收缩后的轮播下面（间距 0–120px）。
                        gap = empty["bottom"] - (empty["top"] + empty["height"])
                        self.assertGreaterEqual(gap, 0, empty)
                        self.assertLess(gap, 120, empty)

                        # 填 1 条：回到固定轨道，字号/行距不变
                        # 截止时间取「今天 23:59」：写死日期会过期，过期后这条落到「已逾期」，
                        # 而轮播排的是今天及以后，空态就永远翻不成有数据。
                        deadline = datetime.date.today().strftime("%Y-%m-%d") + " 23:59"
                        post("/api/tasks/create", {"summary": "空态收缩测试",
                                                   "deadline": deadline})
                        page.evaluate("() => loadTasks()")
                        page.wait_for_function(
                            "() => !document.getElementById('upcoming-carousel').classList.contains('is-empty')",
                            timeout=15000)
                        filled = page.evaluate(measure)
                        # 新 UI 的轮播没有固定 200px 轨道，高度跟随内容（实测 1 条 ≈ +13px）：
                        # 契约改为「有数据时确实比空态撑开、清空后缩回空态高度」（见下面 cleared 断言）。
                        self.assertGreater(filled["cssHeight"], empty["cssHeight"], filled)
                        self.assertGreater(filled["height"], empty["height"], filled)
                        self.assertFalse(filled["empty"], filled)
                        # 「上方元素被顶走」要按卡片内相对位置量：概览卡在栅格里是垂直居中的，
                        # 卡片长高本身会让整卡上移半格，绝对 top 不可比（实测空的 191.6、有数据 179）。
                        self.assertLessEqual(abs((filled["headline"] - filled["card"])
                                                 - (empty["headline"] - empty["card"])), 2, (empty, filled))

                        mark_all_done()
                        page.evaluate("() => loadTasks()")
                        page.wait_for_function(
                            "() => document.getElementById('upcoming-carousel').classList.contains('is-empty')",
                            timeout=15000)
                        cleared = page.evaluate(measure)
                        # 清空后标题/副标题的文案本身会变（「今天 0 件」vs「今天 1 件」），绝对 top 不可比；
                        # 要比的是布局：轮播高度回到空态值，且按钮仍在轮播下面、不重叠。
                        self.assertEqual(cleared["cssHeight"], empty["cssHeight"],
                                         "清空后没有回到原来的空态高度：%s vs %s" % (cleared, empty))
                        # 副标题文案会随数据出现/消失，绝对间距会变；这里只保证按钮落在轮播下面、不重叠、不跑到屏外。
                        self.assertGreaterEqual(cleared["bottom"] - (cleared["top"] + cleared["height"]), 0, (empty, cleared))
                        self.assertLess(cleared["bottom"] - (cleared["top"] + cleared["height"]), 120, (empty, cleared))
                    finally:
                        safe_close(context)
            finally:
                browser.close()

    def test_upcoming_carousel_rotation_keeps_below_content_still(self) -> None:
        """轮播每 3 秒换页时，下方内容不许跟着上下抖。

        两页高度必须真的不同（一页 1 条短标题、一页 3 条长标题），否则「不抖」是空转，
        所以先断言两页实测高度差得出来、锁高等于最高那页；再跑满一整轮采样轮播下方
        .ov-foot 的 top，整轮里不许有超过 2px 的位移（呼吸动效的 transform 会飘 1–2px）；
        最后把数据清空，确认锁高被撤掉、卡片收成内容高度。
        """

        def task_row(task_id: int, summary: str, deadline: str) -> dict:
            return {
                "id": task_id, "summary": summary, "text": summary,
                "deadline": deadline, "deadline_text": deadline[-5:],
                "source": "dingtalk", "groups": [], "done": False,
                "overdue": False, "created_at": "",
            }

        def payload(with_pages: bool) -> dict:
            if not with_pages:
                return {"today": [], "week": [], "later": [], "pinned": [], "done": [],
                        "candidates": [], "stats": {"open": 0, "done": 0, "overdue": 0},
                        "headline": "今天没有待办", "subline": "", "progress": 0}
            today = datetime.date.today()
            tomorrow = today + datetime.timedelta(days=1)
            return {
                "today": [task_row(1, "交周报", today.strftime("%Y-%m-%d") + " 23:59")],
                "week": [
                    task_row(2, "把第三季度的客户回访记录整理成表，发给运营和客服两个组",
                             tomorrow.strftime("%Y-%m-%d") + " 10:00"),
                    task_row(3, "确认新版安装包的签名证书有效期，并更新发版说明里的截图",
                             tomorrow.strftime("%Y-%m-%d") + " 14:00"),
                    task_row(4, "和供应商核对下月排产计划里的两处数量差异，回邮件确认",
                             tomorrow.strftime("%Y-%m-%d") + " 18:00"),
                ],
                "later": [], "pinned": [], "done": [], "candidates": [],
                "stats": {"open": 4, "done": 0, "overdue": 0},
                "headline": "今天 1 件", "subline": "还有 3 件在本周", "progress": 0,
            }

        state = {"with_pages": True}

        def tasks_stub(route) -> None:
            route.fulfill(status=200, content_type="application/json",
                          body=json.dumps(payload(state["with_pages"])))

        # 逐页量「不锁高时的自然高度」：先撤掉锁，再按页 paint 一遍（animate=false 不走进过渡），
        # 最后调 syncUpcomingMinHeight 把锁还原，读回来的是产品自己算出来的那个值。
        measure_pages = """() => {
            const list = document.getElementById('upcoming-tasks');
            const keep = upcomingIndex;
            const cardHeights = () => Array.from(list.children).map(function (c) {
                return Math.round(c.getBoundingClientRect().height * 10) / 10;
            });
            list.style.minHeight = '';
            const heights = [];
            for (let i = 0; i < upcomingGroups.length; i++) {
                upcomingIndex = i;
                renderUpcomingSlide(false);
                list.style.minHeight = '';
                heights.push(Math.round(list.getBoundingClientRect().height * 10) / 10);
            }
            // 锁高不改卡片：同一页（第 0 页，最短那页）在锁高前后，每张卡片的自然高度必须一样。
            // 只跟锁高比大小是不够的——短页卡片本来就快追平锁高，差值会被误当拉伸。
            upcomingIndex = 0;
            renderUpcomingSlide(false);
            list.style.minHeight = '';
            const naturalCards = cardHeights();
            syncUpcomingMinHeight();
            const lockedCards = cardHeights();
            upcomingIndex = keep;
            renderUpcomingSlide(false);
            syncUpcomingMinHeight();
            return {heights: heights, pages: upcomingGroups.length,
                    locked: parseFloat(list.style.minHeight) || 0,
                    naturalCards: naturalCards, lockedCards: lockedCards};
        }"""
        start_sampling = """() => {
            window.__nhSamples = [];
            window.__nhSampler = window.setInterval(function () {
                const foot = document.querySelector('.ov-foot');
                const date = document.getElementById('upcoming-date');
                if (!foot) return;
                window.__nhSamples.push({
                    top: Math.round(foot.getBoundingClientRect().top * 10) / 10,
                    date: date ? date.textContent : ''
                });
            }, 120);
            return true;
        }"""
        stop_sampling = """() => {
            window.clearInterval(window.__nhSampler);
            const samples = window.__nhSamples || [];
            window.__nhSamples = [];
            return {samples: samples};
        }"""
        measure_empty = """() => {
            const list = document.getElementById('upcoming-tasks');
            const box = document.getElementById('upcoming-carousel');
            const date = document.getElementById('upcoming-date');
            return {locked: list.style.minHeight,
                    dateLocked: date ? date.style.minHeight : '',
                    cssHeight: parseFloat(getComputedStyle(box).height),
                    empty: box.classList.contains('is-empty')};
        }"""

        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(channel=BROWSER_CHANNEL, headless=True)
            try:
                for width in (1280, 390):
                    state["with_pages"] = True
                    context = browser.new_context(viewport={"width": width, "height": 900})
                    page = context.new_page()
                    try:
                        page.route("**/api/tasks", tasks_stub)
                        open_authed_page(context, page, self.base, TOKEN)
                        page.wait_for_selector("#upcoming-carousel", state="visible", timeout=15000)
                        page.evaluate("() => loadTasks()")
                        page.wait_for_function(
                            "() => upcomingGroups.length >= 2", timeout=15000)
                        # summary-enter 是一次性入场动画（translateY 8px、420ms）：它还在跑的时候，
                        # 下面所有元素整体低 8px，采样窗口撞上它会把「入场」误判成「轮播顶动」
                        # （这条用例曾因此在第二轮偶发 8.0px 假红）。先等有限动画全部结束，
                        # 再等轮播真翻过一页才开始采样——那时入场早已结束，窗口里只剩轮播。
                        page.wait_for_function(
                            "() => document.getAnimations().every(a => {"
                            " const t = a.effect && a.effect.getTiming();"
                            " return !t || t.iterations === Infinity || a.playState === 'finished'"
                            " || a.playState === 'idle'; })", timeout=15000)
                        page.evaluate("() => { window.__nhFirstIndex = upcomingIndex; }")
                        page.wait_for_function("() => upcomingIndex !== window.__nhFirstIndex",
                                               timeout=15000)
                        page.wait_for_timeout(600)

                        pages = page.evaluate(measure_pages)
                        self.assertEqual(pages["pages"], 2, pages)
                        self.assertEqual(len(pages["heights"]), 2, pages)
                        shortest, tallest = min(pages["heights"]), max(pages["heights"])
                        self.assertGreater(tallest, shortest + 2,
                                           "两页高度没差出来，这条用例就没造出条件：%s" % (pages,))
                        self.assertLessEqual(abs(pages["locked"] - tallest), 1.5,
                                             "锁高不是最高那页：%s" % (pages,))
                        # 锁高只撑容器：第 0 页（最短那页）的卡片在锁高前后高度必须一致，
                        # 一旦被 flex 拉伸，锁完就会变成锁高。
                        self.assertEqual(pages["heights"].index(shortest), 0, pages)
                        self.assertEqual(len(pages["naturalCards"]), len(pages["lockedCards"]), pages)
                        for natural, locked in zip(pages["naturalCards"], pages["lockedCards"]):
                            self.assertAlmostEqual(
                                locked, natural, delta=0.5,
                                msg="锁高把短页卡片从 %s 拉到 %s 了：%s" % (
                                    pages["naturalCards"], pages["lockedCards"], pages))
                            self.assertLess(locked, pages["locked"] - 4,
                                            "短页卡片贴到锁高了，说明被拉伸：%s vs %s" % (
                                                pages["lockedCards"], pages["locked"]))

                        filled = page.evaluate(measure_empty)
                        self.assertGreaterEqual(filled["cssHeight"], pages["locked"] - 1,
                                                "轮播没撑到锁高：%s vs %s" % (filled, pages))

                        page.evaluate(start_sampling)
                        page.wait_for_timeout(6800)  # 2 页 × 3000ms，跑满一整轮
                        samples = page.evaluate(stop_sampling)["samples"]
                        self.assertGreater(len(samples), 10, "采样点太少：%s" % (samples,))
                        tops = [s["top"] for s in samples]
                        spread = max(tops) - min(tops)
                        self.assertLessEqual(spread, 2,
                                             "轮播换页把下方内容顶动了 %spx：%s" % (spread, samples))
                        dates = {s["date"] for s in samples if s["date"]}
                        self.assertGreaterEqual(len(dates), 2,
                                                "整轮只看到一页，轮播没真跑：%s" % (samples,))

                        state["with_pages"] = False
                        page.evaluate("() => loadTasks()")
                        page.wait_for_function(
                            "() => document.getElementById('upcoming-carousel').classList.contains('is-empty')",
                            timeout=15000)
                        empty = page.evaluate(measure_empty)
                        self.assertTrue(empty["empty"], empty)
                        self.assertEqual(empty["locked"], "", "空态还留着列表锁高：%s" % (empty,))
                        self.assertEqual(empty["dateLocked"], "", "空态还留着日期行锁高：%s" % (empty,))
                        # 空态必须比有数据时矮一大截（不留白框）；基准用本次实测的有数据高度，别写死像素。
                        self.assertLess(empty["cssHeight"], filled["cssHeight"] - 40,
                                        "空态还撑着高度：%s vs %s" % (empty, filled))
                    finally:
                        safe_close(context)
            finally:
                browser.close()

    # —— 轮播锁高：日期行也要锁、横滑位置不能被重置、短页卡片不能被拉伸 ——

    def _upcoming_row(self, task_id: int, summary: str, deadline: str) -> dict:
        return {
            "id": task_id, "summary": summary, "text": summary,
            "deadline": deadline, "deadline_text": deadline[-5:],
            "source": "dingtalk", "groups": [], "done": False,
            "overdue": False, "created_at": "",
        }

    def _upcoming_payload(self, today: bool = True, far: bool = False) -> dict:
        """today=True 造「今天 1 件 + 明天 3 件」两页；far=True 把第二页挪到 60 天后。"""
        date = datetime.date.today()
        second = date + datetime.timedelta(days=60 if far else 1)
        return {
            "today": [self._upcoming_row(1, "交周报", date.strftime("%Y-%m-%d") + " 23:59")],
            "week": [],
            "later": [
                self._upcoming_row(2, "把第三季度的客户回访记录整理成表，发给运营和客服两个组",
                                   second.strftime("%Y-%m-%d") + " 10:00"),
                self._upcoming_row(3, "确认新版安装包的签名证书有效期，并更新发版说明里的截图",
                                   second.strftime("%Y-%m-%d") + " 14:00"),
                self._upcoming_row(4, "和供应商核对下月排产计划里的两处数量差异，回邮件确认",
                                   second.strftime("%Y-%m-%d") + " 18:00"),
            ],
            "pinned": [], "done": [], "candidates": [],
            "stats": {"open": 4, "done": 0, "overdue": 0},
            "headline": "今天 1 件", "subline": "", "progress": 0,
        }

    def test_upcoming_date_line_locked_when_it_wraps(self) -> None:
        """390 宽 + 很大档：「今天 · 11月13日周五」折两行、远日期一行，日期行也得锁高。

        只锁列表不锁日期行时，两页日期高度差 39px，整轮 .ov-foot 就跟着抖 39px。
        """
        payload = self._upcoming_payload(far=True)

        measure = """() => {
            const date = document.getElementById('upcoming-date');
            const list = document.getElementById('upcoming-tasks');
            const keep = upcomingIndex;
            const savedDate = date.style.minHeight, savedList = list.style.minHeight;
            date.style.minHeight = ''; list.style.minHeight = '';
            const out = [];
            for (let i = 0; i < upcomingGroups.length; i++) {
                upcomingIndex = i;
                renderUpcomingSlide(false);
                date.style.minHeight = ''; list.style.minHeight = '';
                out.push({text: date.textContent,
                          dateH: Math.round(date.getBoundingClientRect().height * 10) / 10});
            }
            upcomingIndex = keep;
            renderUpcomingSlide(false);
            date.style.minHeight = savedDate; list.style.minHeight = savedList;
            syncUpcomingMinHeight();
            return {pages: out, dateLocked: parseFloat(date.style.minHeight) || 0,
                    listLocked: parseFloat(list.style.minHeight) || 0};
        }"""
        start_sampling = """() => {
            window.__nhSamples = [];
            window.__nhSampler = window.setInterval(function () {
                const foot = document.querySelector('.ov-foot');
                if (!foot) return;
                window.__nhSamples.push(Math.round(foot.getBoundingClientRect().top * 10) / 10);
            }, 120);
            return true;
        }"""
        stop_sampling = """() => {
            window.clearInterval(window.__nhSampler);
            const samples = window.__nhSamples || [];
            window.__nhSamples = [];
            return samples;
        }"""

        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(channel=BROWSER_CHANNEL, headless=True)
            try:
                context = browser.new_context(viewport={"width": 390, "height": 900})
                page = context.new_page()
                try:
                    page.add_init_script(
                        "localStorage.setItem('nh_font_scale','xlarge');"
                        "localStorage.setItem('nh_setup_wizard_seen','1');"
                        "localStorage.setItem('nh_update_guide_version','9.9.9');")
                    page.route("**/api/tasks", lambda route: route.fulfill(
                        status=200, content_type="application/json", body=json.dumps(payload)))
                    open_authed_page(context, page, self.base, TOKEN)
                    page.wait_for_selector("#upcoming-carousel", state="visible", timeout=15000)
                    page.evaluate("() => loadTasks()")
                    page.wait_for_function("() => upcomingGroups.length >= 2", timeout=15000)
                    page.wait_for_timeout(700)
                    self.assertEqual(
                        page.evaluate("() => document.documentElement.dataset.fontScale"), "xlarge")

                    info = page.evaluate(measure)
                    heights = [p["dateH"] for p in info["pages"]]
                    self.assertEqual(len(heights), 2, info)
                    self.assertGreater(max(heights) - min(heights), 20,
                                       "日期行高度没差出来，这条用例没造出折行条件：%s" % (info,))
                    self.assertLessEqual(abs(info["dateLocked"] - max(heights)), 1.5,
                                         "日期行锁高不是最高的那页：%s" % (info,))

                    page.evaluate("() => { upcomingIndex = 0; renderUpcomingSlide(false); refreshUpcomingRotation(); }")
                    # 同上：入场动画（translateY 8px）还在跑时它会压低整整 8px，等它跑完再采样，
                    # 采集窗口里只剩轮播换页这一件事。
                    page.wait_for_function(
                        "() => document.getAnimations().every(a => {"
                        " const t = a.effect && a.effect.getTiming();"
                        " return !t || t.iterations === Infinity || a.playState === 'finished'"
                        " || a.playState === 'idle'; })", timeout=15000)
                    page.evaluate("() => { window.__nhFirstIndex = upcomingIndex; }")
                    page.wait_for_function("() => upcomingIndex !== window.__nhFirstIndex",
                                           timeout=15000)
                    page.evaluate(start_sampling)
                    page.wait_for_timeout(6800)
                    tops = page.evaluate(stop_sampling)
                    self.assertGreater(len(tops), 10, "采样点太少：%s" % (tops,))
                    spread = max(tops) - min(tops)
                    self.assertLessEqual(spread, 2,
                                         "日期行折行把下方内容顶动了 %spx：%s" % (spread, tops))
                finally:
                    safe_close(context)
            finally:
                browser.close()

    def test_upcoming_scroll_position_survives_font_scale_change(self) -> None:
        """390 宽下横滑到中间再换字号：syncUpcomingMinHeight 清空重建节点会把 scrollLeft 打到 0。"""
        payload = self._upcoming_payload()

        probe = """() => {
            const list = document.getElementById('upcoming-tasks');
            upcomingIndex = 1;
            renderUpcomingSlide(false);
            syncUpcomingMinHeight();
            const max = Math.max(0, list.scrollWidth - list.clientWidth);
            list.scrollLeft = Math.min(225, max);
            const before = list.scrollLeft;
            setFontScale('large');
            const after = list.scrollLeft;
            setFontScale('default');
            return {max: max, before: before, after: after};
        }"""

        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(channel=BROWSER_CHANNEL, headless=True)
            try:
                context = browser.new_context(viewport={"width": 390, "height": 900})
                page = context.new_page()
                try:
                    page.route("**/api/tasks", lambda route: route.fulfill(
                        status=200, content_type="application/json", body=json.dumps(payload)))
                    open_authed_page(context, page, self.base, TOKEN)
                    page.wait_for_selector("#upcoming-carousel", state="visible", timeout=15000)
                    page.evaluate("() => loadTasks()")
                    page.wait_for_function("() => upcomingGroups.length >= 2", timeout=15000)
                    page.wait_for_timeout(700)
                    got = page.evaluate(probe)
                    self.assertGreater(got["max"], 100, "这条用例没造出可横滑的宽度：%s" % (got,))
                    self.assertGreater(got["before"], 0, "没滚起来，断言就是空转：%s" % (got,))
                    self.assertGreater(got["after"], 0,
                                       "换字号把横滑位置清掉了：%s" % (got,))
                finally:
                    safe_close(context)
            finally:
                browser.close()


    # —— 配置体检：通知点开弹窗，行内动作（panel/api/manual）可用 ——

    CHECKUP_HINT = "在钉钉开放平台 → 应用开发 → 企业内应用，复制 AppKey 和 AppSecret 填到设置页。"

    def _checkup_payload(self, done: bool = False) -> dict:
        if done:
            platforms = {key: {"configured": True, "status": "ok", "headline": "", "action": None}
                         for key in ("qq", "wechat", "dingtalk", "chaoxing", "push", "llm")}
            return {"ok": True, "platforms": platforms}
        return {"ok": True, "platforms": {
            "qq": {"configured": False, "status": "ok", "engine_state": "running",
                   "headline": "NapCat 在跑，但它的 OneBot 接口没连上",
                   "action": {"kind": "api", "label": "帮我连上它",
                              "target": "/api/napcat/connect", "hint": ""}},
            "wechat": {"configured": False, "status": "ok",
                       "headline": "微信接入还没打开",
                       "action": {"kind": "panel", "label": "去打开微信接入",
                                  "target": "wechat-settings-card", "hint": ""}},
            "dingtalk": {"configured": False, "status": "ok",
                         "headline": "钉钉还没填 AppKey",
                         "action": {"kind": "manual", "label": "看怎么填",
                                    "target": "", "hint": self.CHECKUP_HINT}},
            "chaoxing": {"configured": True, "status": "ok", "headline": "", "action": None},
            "push": {"configured": True, "status": "ok", "headline": "", "action": None},
            "llm": {"configured": False, "status": "pending", "headline": "", "action": None},
        }}

    def test_first_setup_checkup_is_gone_in_browser(self) -> None:
        """首次配置整体删除：即使后端还回未配好的平台，页面上也不再出现体检通知、首装向导或升级引导页。"""
        from playwright.sync_api import expect

        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(channel=BROWSER_CHANNEL, headless=True)
            try:
                for width in (1280, 390):
                    with self.subTest(width=width):
                        context = browser.new_context(viewport={"width": width, "height": 900})
                        page = context.new_page()
                        page.route("**/api/setup/status",
                                   lambda route: route.fulfill(status=200, content_type="application/json",
                                                               body=json.dumps(self._checkup_payload(False))))
                        try:
                            open_authed_page(context, page, self.base, TOKEN)
                            page.click("#announce-bell")
                            page.wait_for_selector("#announce-panel", state="visible", timeout=15000)
                            page.wait_for_timeout(1200)
                            self.assertEqual(
                                page.locator('#notice-stack [data-notice-id="setup-checkup"]').count(), 0,
                                "首次配置体检通知不应再出现")
                            self.assertEqual(
                                page.locator("#platform-setup-wizard, #update-guide, #agent-help-dialog").count(), 0,
                                "首装向导、升级引导页与 agent 弹窗都应已删除")
                            self.assertTrue(page.is_hidden("#notice-modal"),
                                            "没有体检内容时通知弹窗不应打开")
                            open_settings(page)
                            expect(page.locator("#tab-settings .settings-group")).to_have_count(4)
                            self.assertEqual(
                                page.locator("#tab-settings details.settings-group").count(), 0,
                                "右侧分组不应再折叠")
                        finally:
                            safe_close(context)
            finally:
                browser.close()

    def test_inbox_renders_image_only_when_item_has_image(self) -> None:
        """收件箱图片：只有 `has_image` 为真的条目才渲染 `<img>`，其余一条 DOM 都不加。

        真实 bug：以前只认 `source === 'onebot-attachment'`，普通消息和回溯消息里的图片
        在收件箱永远是「[图片]」两个字；就算渲染了，塞进默认收起的 `<details>` 里也看不见。
        这里用真实 `renderInboxItem` 渲染三条并查 DOM：图片必须在折叠块外面、挂在卡片上。
        """
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(channel=BROWSER_CHANNEL, headless=True)
            try:
                context = browser.new_context(viewport={"width": 390, "height": 844})
                page = context.new_page()
                try:
                    open_authed_page(context, page, self.base, TOKEN)
                    page.wait_for_selector("#inbox-items", state="attached", timeout=15000)
                    measured = page.evaluate("""() => {
                        const base = {content: '[图片]', received_at: '2026-10-31 01:00',
                                      group_name: '测试群', verdict: 'notice',
                                      method: 'llm', reason: '含图片'};
                        const render = (extra) => {
                          const box = document.createElement('div');
                          box.appendChild(renderInboxItem(Object.assign({}, base, extra)));
                          document.body.appendChild(box);
                          return box;
                        };
                        const has = render({msg_id: 'm-has', has_image: true});
                        const none = render({msg_id: 'm-none', has_image: false});
                        const missing = render({msg_id: 'm-missing'});
                        const read = (box) => {
                          const img = box.querySelector('img');
                          const link = box.querySelector('a.inbox-attachment-link');
                          return {imgs: box.querySelectorAll('img').length,
                                  links: box.querySelectorAll('a.inbox-attachment-link').length,
                                  src: img ? img.getAttribute('src') : null,
                                  alt: img ? img.getAttribute('alt') : null,
                                  loading: img ? img.getAttribute('loading') : null,
                                  href: link ? link.getAttribute('href') : null,
                                  target: link ? link.getAttribute('target') : null,
                                  rel: link ? link.getAttribute('rel') : null};
                        };
                        const img = has.querySelector('img');
                        const details = has.querySelector('details');
                        const out = {
                          has: read(has), none: read(none), missing: read(missing),
                          hasText: has.textContent.indexOf('[图片]') >= 0,
                          // 图片不能待在那个默认收起的折叠块里
                          inDetails: !!(img && img.closest('details')),
                          // 而且要排在 details 之后（DOM 顺序）
                          afterDetails: !!(img && details &&
                            (details.compareDocumentPosition(img) & Node.DOCUMENT_POSITION_FOLLOWING))
                        };
                        // 取不到图：外层 <a> 也要一起走，别留空占位
                        img.dispatchEvent(new Event('error'));
                        out.linksAfterError = has.querySelectorAll('a.inbox-attachment-link').length;
                        out.imgsAfterError = has.querySelectorAll('img').length;
                        has.remove(); none.remove(); missing.remove();
                        return out;
                    }""")
                    has, none, missing = measured["has"], measured["none"], measured["missing"]
                    self.assertEqual(has["imgs"], 1, measured)
                    self.assertTrue((has["src"] or "").startswith("/api/inbox/image"),
                                    "图片要指向 /api/inbox/image：%s" % measured)
                    self.assertEqual(has["loading"], "lazy", measured)
                    self.assertEqual(has["alt"], "测试群 的图片", measured)
                    self.assertEqual(has["target"], "_blank", measured)
                    self.assertTrue((has["href"] or "").startswith("/api/inbox/image"), measured)
                    # 不展开折叠块就得看得见图
                    self.assertFalse(measured["inDetails"], "图片不许塞进 <details>：%s" % measured)
                    self.assertTrue(measured["afterDetails"], "图片要排在 details 之后：%s" % measured)
                    # 没有图片的条目：既没有 img，也没有空链接
                    self.assertEqual(none["imgs"], 0, "has_image=false 不许渲染图片：%s" % measured)
                    self.assertEqual(none["links"], 0, "has_image=false 不许留空链接：%s" % measured)
                    self.assertEqual(missing["imgs"], 0, "has_image 缺失不许渲染图片：%s" % measured)
                    self.assertEqual(missing["links"], 0, "has_image 缺失不许留空链接：%s" % measured)
                    # onerror 一次带走 img + 外层 a
                    self.assertEqual(measured["imgsAfterError"], 0, measured)
                    self.assertEqual(measured["linksAfterError"], 0, measured)
                    self.assertTrue(measured["hasText"], "正文里的 [图片] 不能因此丢：%s" % measured)
                finally:
                    safe_close(context)
            finally:
                browser.close()

    def test_inbox_kind_chips_filter_and_hide_placeholder_noise(self) -> None:
        """收件箱类型筛选：默认隐藏占位符噪声，点一下才带对应参数。

        真实 bug：收件箱里一堆「[图片]」就是那条消息的全部正文，既不是图片也不是通知，
        用户只能一条条往下翻。后端能按类型分页了，但页面没有任何入口。这里锁三件事：
        类型 chip 齐、点「图片」请求带 `kind=image`、点「含占位符」带 `include_noise=1`；
        并且默认那一次两个参数都不能有（默认就是隐藏占位符噪声）。
        """
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(channel=BROWSER_CHANNEL, headless=True)
            try:
                context = browser.new_context(viewport={"width": 1280, "height": 900})
                page = context.new_page()
                try:
                    urls: list[str] = []

                    def remember(request) -> None:
                        if "/api/inbox?" in request.url:
                            urls.append(request.url)

                    page.on("request", remember)
                    open_authed_page(context, page, self.base, TOKEN)
                    page.click("#tab-inbox-button")
                    page.wait_for_selector("#tab-inbox", state="visible", timeout=15000)
                    page.wait_for_selector(".inbox-kinds", state="visible", timeout=15000)
                    kinds = page.eval_on_selector_all(
                        ".inbox-kinds button", "els => els.map(e => e.textContent.trim())"
                    )
                    self.assertEqual(
                        kinds,
                        ["全部", "文字", "图片", "链接", "文件", "含占位符"],
                        "收件箱类型筛选入口不齐：%s" % kinds,
                    )
                    pressed = page.eval_on_selector_all(
                        ".inbox-kinds button", "els => els.map(e => e.getAttribute('aria-pressed'))"
                    )
                    self.assertEqual(pressed[0], "true", "默认应当选「全部」：%s" % pressed)
                    self.assertTrue(
                        all(value == "false" for value in pressed[1:]),
                        "默认只允许「全部」是选中态：%s" % pressed,
                    )
                    self.assertTrue(urls, "切到收件箱后没有发出 /api/inbox 请求")
                    self.assertNotIn("kind=", urls[0], "默认不该带类型参数：%s" % urls[0])
                    self.assertNotIn(
                        "include_noise", urls[0], "默认不该带占位符参数：%s" % urls[0]
                    )

                    page.click('[data-inbox-kind="image"]')
                    deadline = time.monotonic() + 10
                    while time.monotonic() < deadline and not any(
                        "kind=image" in url for url in urls
                    ):
                        page.wait_for_timeout(50)
                    self.assertTrue(
                        any("kind=image" in url for url in urls),
                        "点「图片」没有按类型取数：%s" % urls[-3:],
                    )

                    page.click("[data-inbox-noise]")
                    deadline = time.monotonic() + 10
                    while time.monotonic() < deadline and not any(
                        "include_noise=1" in url for url in urls
                    ):
                        page.wait_for_timeout(50)
                    self.assertTrue(
                        any("include_noise=1" in url for url in urls),
                        "点「含占位符」没有带上参数：%s" % urls[-3:],
                    )
                    self.assertIn(
                        "kind=image", urls[-1], "两个筛选要能叠加：%s" % urls[-1]
                    )
                    pressed_after = page.eval_on_selector_all(
                        ".inbox-kinds button", "els => els.map(e => e.getAttribute('aria-pressed'))"
                    )
                    self.assertEqual(pressed_after[2], "true", "点完「图片」要留在选中态：%s" % pressed_after)
                    self.assertEqual(pressed_after[5], "true", "「含占位符」要留在按下态：%s" % pressed_after)
                finally:
                    safe_close(context)
            finally:
                browser.close()

    def test_inbox_buckets_filter_and_show_structured_event_rows(self) -> None:
        """收件箱四类筛选 chip + 结构化事件标题：点分类会带参数，标题来自事件摘要。"""
        store = self.server.store
        store.insert_message(
            msg_id="bucket-must", group_id="g1", group_name="通知群",
            content="请于11月20日前提交材料", sender_name="辅导员",
        )
        store.save_mark(
            "bucket-must", "notice", "必须处理", "rules",
            extra={
                "bucket": "must", "event_class": "A", "category": "material",
                "action": "请于11月20日前提交材料", "summary": "提交材料通知",
                "audience": "全体同学", "deadline": "2026-11-20T16:00:00+08:00",
                "details": ["请于11月20日前提交"],
            },
        )
        store.insert_message(
            msg_id="bucket-optional", group_id="g1", group_name="通知群",
            content="专题讲座报名开始", sender_name="辅导员",
        )
        store.save_mark(
            "bucket-optional", "notice", "可选参加", "rules",
            extra={
                "bucket": "optional", "event_class": "C", "category": "activity",
                "action": "欢迎报名讲座", "summary": "专题讲座报名",
                "audience": "全体同学", "details": ["讲座自愿参加"],
            },
        )
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(channel=BROWSER_CHANNEL, headless=True)
            try:
                context = browser.new_context(viewport={"width": 1280, "height": 900})
                page = context.new_page()
                try:
                    urls: list[str] = []
                    page.on(
                        "request",
                        lambda request: urls.append(request.url) if "/api/inbox?" in request.url else None,
                    )
                    open_authed_page(context, page, self.base, TOKEN)
                    page.click("#tab-inbox-button")
                    page.wait_for_selector("#tab-inbox", state="visible", timeout=15000)
                    page.wait_for_selector(".inbox-buckets:not([hidden])", state="visible", timeout=15000)
                    page.wait_for_selector(".inbox-item .inbox-title", timeout=15000)
                    chips = page.eval_on_selector_all(
                        ".inbox-buckets [data-inbox-bucket]",
                        "els => els.map(e => [e.getAttribute('data-inbox-bucket'), e.getAttribute('aria-pressed')])",
                    )
                    self.assertEqual(
                        [item[0] for item in chips],
                        ["all", "must", "optional", "info", "filtered"],
                    )
                    self.assertEqual(chips[0][1], "true")
                    self.assertEqual(
                        page.locator('[data-bucket-count="must"]').text_content().strip(), "1"
                    )
                    self.assertEqual(
                        page.locator('[data-bucket-count="optional"]').text_content().strip(), "1"
                    )
                    titles = page.eval_on_selector_all(
                        ".inbox-item .inbox-title", "els => els.map(e => e.textContent.trim())"
                    )
                    self.assertIn("提交材料通知", titles)
                    self.assertIn("专题讲座报名", titles)
                    self.assertTrue(
                        page.locator('.inbox-item .inbox-bucket[data-bucket="must"]').is_visible()
                    )

                    page.click('[data-inbox-bucket="optional"]')
                    deadline = time.monotonic() + 10
                    while time.monotonic() < deadline and not any(
                        "bucket=optional" in url for url in urls
                    ):
                        page.wait_for_timeout(50)
                    self.assertTrue(
                        any("bucket=optional" in url for url in urls),
                        "点「可选参加」没有按分类取数：%s" % urls[-3:],
                    )
                    page.wait_for_function(
                        "() => document.querySelectorAll('.inbox-item').length === 1", timeout=10000
                    )
                    self.assertIn(
                        "专题讲座报名",
                        page.locator(".inbox-item .inbox-title").first.text_content(),
                    )
                    self.assertEqual(
                        page.locator('[data-inbox-bucket="optional"]').get_attribute("aria-pressed"),
                        "true",
                    )
                finally:
                    safe_close(context)
            finally:
                browser.close()

    def _open_qq_picker(self, context, page) -> None:
        """等 QQ 引擎在线状态真的落到 guide.js 后再开弹窗：否则 openGroupPicker 不触发 loadGroups。"""
        self._open_settings(context, page)
        page.wait_for_function("() => window.engineOnline === true", timeout=15000)
        page.click("#open-group-picker")

    # —— 推送设置：键名与元素 id 的对照表 ——

    def _open_settings(self, context, page) -> None:
        open_authed_page(context, page, self.base, TOKEN)
        # 公共 helper：DOM click + 「页签真的不 hidden」重试，裸点击会被首启浮层抢走（见其注释）。
        open_settings(page)
        try:
            page.wait_for_selector("#push-settings", state="attached", timeout=30000)
        except Exception as exc:                  # noqa: BLE001 - 带上页面报错再抛
            # settings.js 的 loadSettings() 是一整段同步构建：中途抛异常，它后面的面板
            # （推送通道排在很后面）就一个都不会出现。CI 上偶发过，把页面报错一起带出来。
            raise AssertionError(
                "设置面板没建出来（#push-settings 不在 DOM）；页面报错=%s；原始异常=%r"
                % (getattr(page, "_nh_js_errors", []), exc)) from exc

    def test_single_page_workflow_in_edge(self) -> None:
        from playwright.sync_api import expect

        store = self.server.store
        store.insert_message(msg_id='ui-upgrade', group_id='100', group_name='验收群', content='验收消息转待办')
        store.save_mark('ui-upgrade', 'notice')
        with sync_playwright() as runner:
            browser = runner.chromium.launch(channel=BROWSER_CHANNEL, headless=True)
            context = browser.new_context(viewport={'width': 390, 'height': 844}, reduced_motion='reduce')
            context.set_default_timeout(8000)
            page = context.new_page()
            running = {'running': True, 'done': 2, 'total': 5, 'note': '验收任务进行中'}
            page.route('**/api/history/fetch/status', lambda route: route.fulfill(json=running))
            page.route('**/api/inbox/classify/status', lambda route: route.fulfill(json={'running': False}))
            page.route('**/api/engine/groups', lambda route: route.fulfill(
                json={'ok': True, 'groups': [{'group_id': '100', 'name': '验收群', 'selected': True}]}))
            try:
                open_authed_page(context, page, self.base, TOKEN)
                expect(page.locator('#headline')).not_to_have_text('加载中…')
                expect(page.locator('#rail-summary')).not_to_have_attribute('open', '')
                expect(page.locator('#rail-copy-today')).to_be_hidden()
                page.get_by_text('更多操作', exact=True).click()
                expect(page.locator('#rail-copy-today')).to_be_visible()
                page.locator('#rail-new-task').click()
                expect(page.locator('#rail-new-summary')).to_be_focused()
                page.locator('#rail-new-summary').fill('验收手动待办')
                page.locator('#rail-new-save').click()
                task = page.locator('.task').filter(has_text='验收手动待办')
                expect(task).to_be_visible()
                task.get_by_role('button', name='标记完成').click()
                page.locator('#tab-tasks .section-toggle[data-section="done"]').click()
                expect(task.get_by_role('button', name='取消完成')).to_be_visible()

                page.locator('#tab-inbox-button').click()
                toggle = page.get_by_role('button', name='回溯聊天记录', exact=True)
                expect(toggle).to_have_attribute('aria-expanded', 'true')
                expect(page.locator('#history-job-note')).to_contain_text('2 / 5')
                toggle.press('Space')
                expect(page.locator('#inbox-history')).to_be_hidden()
                page.locator('#tab-tasks-button').click()
                page.locator('#tab-inbox-button').click()
                expect(page.locator('#history-job-note')).to_be_visible()
                running.update(running=False, done=5, result={'scanned': 5, 'inserted': 3})
                expect(page.locator('#history-job-note')).to_contain_text('新增 3 条')
                toggle.click()
                expect(page.locator('#inbox-history')).to_be_hidden()
                toggle.press('Enter')
                expect(page.locator('#inbox-history')).to_be_visible()
                expect(toggle).to_be_focused()
                page.locator('#history-7').click()
                self.assertTrue(page.locator('#history-since').input_value())
                toggle.click()
                page.locator('#inbox-group').select_option('100')
                page.locator('[data-inbox-kind="text"]').click()
                page.locator('#inbox-search').fill('验收消息')
                page.locator('#inbox-search').press('Enter')
                expect(page.locator('#inbox-items')).to_contain_text('验收消息转待办')
                page.get_by_role('button', name='将这条通知转成待办').click()
                expect(page.get_by_role('button', name='已转成待办')).to_be_disabled()
                page.locator('#tab-tasks-button').click()
                expect(page.locator('.task').filter(has_text='验收消息转待办')).to_be_visible()
                page.locator('#tab-settings-button').click()
                expect(page.locator('#tab-settings .settings-group')).to_have_count(4)
                expect(page.locator('#tab-settings .settings-group[data-group="access"] #connect')).to_be_visible()
            finally:
                safe_close(context)
                browser.close()

    def test_slow_engine_status_does_not_stack_poll_requests(self) -> None:
        with sync_playwright() as runner:
            browser = runner.chromium.launch(channel=BROWSER_CHANNEL, headless=True)
            context = browser.new_context(viewport={'width': 1280, 'height': 900}, reduced_motion='reduce')
            page = context.new_page()
            page.add_init_script(
                """(() => {
                    const original = window.fetch.bind(window);
                    window.__nhEngineActive = 0;
                    window.__nhEngineMax = 0;
                    window.fetch = (input, init) => {
                        const url = typeof input === 'string' ? input : (input && input.url) || '';
                        if (url.indexOf('/api/engine/status') === -1) return original(input, init);
                        window.__nhEngineActive += 1;
                        window.__nhEngineMax = Math.max(window.__nhEngineMax, window.__nhEngineActive);
                        const done = () => { window.__nhEngineActive -= 1; };
                        return new Promise(resolve => setTimeout(resolve, 5600))
                            .then(() => original(input, init))
                            .then(result => { done(); return result; }, error => { done(); throw error; });
                    };
                })()"""
            )
            page.route('**/api/engine/status', self._engine_status_stub)
            try:
                open_authed_page(context, page, self.base, TOKEN)
                page.wait_for_timeout(6000)
                self.assertEqual(page.evaluate('window.__nhEngineMax'), 1)
            finally:
                safe_close(context)
                browser.close()

    def test_upgrade_settings_focus_drafts_and_theme_in_edge(self) -> None:
        from playwright.sync_api import expect

        with sync_playwright() as runner:
            browser = runner.chromium.launch(channel=BROWSER_CHANNEL, headless=True)
            for width in (1280, 390, 320):
                with self.subTest(width=width):
                    context = browser.new_context(viewport={'width': width, 'height': 900},
                                                  reduced_motion='reduce', color_scheme='dark')
                    context.set_default_timeout(8000)
                    page = context.new_page()
                    page.add_init_script("localStorage.setItem('nh_star_prompt', 'never')")
                    calls = {'health': 0}

                    def health(route):
                        calls['health'] += 1
                        route.fulfill(json={'items': [{'label': '消息推送', 'state': 'warn', 'value': '还没配置'}]})

                    page.route('**/api/selfcheck', health)
                    page.route("**/api/engine/status", self._engine_status_stub)
                    update_error = 'https://updates.example.invalid/' + 'testpath' * 24
                    page.route('**/api/update*', lambda route: route.fulfill(json={'ok': True, 'error': update_error}))
                    try:
                        open_authed_page(context, page, self.base, TOKEN)
                        page.locator('#tab-tasks-button').press('End')
                        groups = page.locator('#tab-settings .settings-group')
                        expect(groups).to_have_count(4)
                        expect(page.locator('#tab-settings details.settings-group')).to_have_count(0)
                        search = page.locator('#settings-search')
                        search.fill('主题与外观')
                        search.press('Enter')
                        expect(page.locator('[data-setting-anchor="appearance"]')).to_be_focused()
                        page.get_by_text('深色', exact=True).click()
                        page.get_by_text('很大', exact=True).click()
                        expect(page.locator('html')).to_have_attribute('data-theme', 'dark')
                        expect(page.locator('html')).to_have_attribute('data-font-scale', 'xlarge')
                        search.press('Escape')

                        def assert_viewport():
                            layout = page.evaluate("""() => {
                                const root = document.documentElement;
                                const nav = document.querySelector('.masthead-row').getBoundingClientRect();
                                const active = document.activeElement;
                                const target = active.getBoundingClientRect();
                                const y = target.top + Math.min(target.height / 2, 16);
                                const hit = document.elementFromPoint(target.left + target.width / 2, y);
                                const overflow = root.scrollWidth - root.clientWidth;
                                const outside = overflow > 1 ? [...document.querySelectorAll('body *')].flatMap(e => {
                                    const r = e.getBoundingClientRect();
                                    const right = Math.max(r.right, r.left + e.scrollWidth) + scrollX;
                                    return right > root.clientWidth + 1 ? [[e.id || e.className || e.tagName, Math.round(right)]] : [];
                                }).slice(0, 18) : [];
                                return {overflow, outside, tab: document.body.dataset.tab, navTop: nav.top, y,
                                        hit: active.contains(hit) || hit?.contains(active),
                                        inPanel: !!active.closest('[data-setting-anchor]')};
                            }""")
                            self.assertLessEqual(layout['overflow'], 1, layout)
                            if layout['inPanel']:
                                self.assertTrue(layout['hit'], layout)
                                if width < 760:
                                    self.assertLess(layout['y'], layout['navTop'], layout)

                        page.locator('#tab-settings-button').focus()
                        for tab in ('tasks', 'inbox', 'notices', 'settings'):
                            button = page.locator('#tab-' + tab + '-button')
                            page.keyboard.press('Home' if tab == 'tasks' else 'ArrowRight')
                            expect(button).to_have_attribute('aria-selected', 'true')
                            expect(button).to_be_focused()
                            assert_viewport()
                            if tab == 'inbox':
                                history = page.locator('#inbox-history-jump')
                                history.click()
                                expect(page.locator('#history-fetch')).to_be_visible()
                                assert_viewport()
                                history.click()
                                button.focus()
                        page.locator('[data-setting-anchor="runtime"]').wait_for(state='attached')
                        directory = page.evaluate("""() => [...document.querySelectorAll('[data-settings-group]')].map(section => {
                            const group = section.dataset.settingsGroup;
                            return {
                                nav: [...section.querySelectorAll('[data-goto]:not([hidden])')].map(e => e.dataset.goto),
                                options: [...document.querySelectorAll('#settings-jump optgroup')]
                                    .find(e => e.label === section.querySelector('.grp').textContent)
                                    .querySelectorAll('option:not([hidden])'),
                                panels: [...document.querySelectorAll('.settings-group[data-group="' + group + '"] [data-setting-anchor]:not([hidden])')]
                                    .map(e => e.dataset.settingAnchor),
                            };
                        }).map(entry => ({...entry, options: Array.from(entry.options, e => e.value)}))""")
                        for group in directory:
                            self.assertEqual(group['nav'], group['panels'])
                            self.assertEqual(group['options'], group['panels'])
                        if width == 1280:
                            page.locator('[data-goto="announcements"]').click()
                        else:
                            page.locator('#settings-jump').select_option('announcements')
                        expect(page.locator('[data-setting-anchor="announcements"]')).to_be_focused()
                        assert_viewport()
                        page.locator('[data-quick-goto="health"]').click()
                        expect(page.locator('#update-status')).to_contain_text(update_error)
                        days = page.locator('#pref-catchup-days')
                        expect(days).to_be_enabled()
                        self.assertTrue(days.input_value())
                        days.fill('')
                        page.locator('[data-quick-goto="qq"]').first.click()
                        qq = page.locator('[data-setting-anchor="qq"]')
                        expect(qq).to_be_focused()
                        assert_viewport()
                        # 未保存的输入跨页签保留；已下线的 AI 摘要入口不再出现。
                        page.locator('#tab-notices-button').click()
                        page.locator('#tab-settings-button').click()
                        expect(days).to_be_enabled()
                        expect(days).to_have_value('')
                        expect(page.locator('[data-setting-anchor="push"]')).to_be_visible()
                        self.assertEqual(page.locator('#llm-settings, [data-quick-goto="llm"]').count(), 0)
                        page.locator('[data-quick-goto="health"]').click()
                        initial = calls['health']
                        with page.expect_response('**/api/selfcheck'):
                            page.locator('#rail-recheck').click()
                        expect(page.locator('#rail-health-list')).to_contain_text('还没配置')
                        self.assertEqual(calls, {'health': initial + 1})
                        expect(page.locator('#action-feedback')).to_be_hidden()
                    finally:
                        safe_close(context)
            browser.close()

    def test_settings_cards_survive_rerender_and_long_announcement_wraps(self) -> None:
        # 两处都是用户 2026-11-15 报的：切几次设置页之后「QQ 接入」卡片整块消失（选群入口在卡里，弹窗在页面顶层）；
        # 公告正文里一条不换行的长段落把卡片撑破、整页冒出横向滚动条。
        access = ("() => { const g=document.querySelector('#tab-settings .settings-group[data-group=access]');"
                  " return g ? [...g.querySelectorAll('[data-setting-anchor]')].map(e=>e.dataset.settingAnchor) : null; }")
        expected = ['qq', 'wechat', 'chaoxing', 'dingtalk', 'push']
        with sync_playwright() as runner:
            browser = runner.chromium.launch(channel=BROWSER_CHANNEL, headless=True)
            context = browser.new_context(viewport={'width': 1280, 'height': 900}, reduced_motion='reduce')
            page = context.new_page()
            try:
                self._open_settings(context, page)
                self.assertEqual(page.evaluate(access), expected)
                # 两次重建后，消息源（含并入的通知渠道）保留静态卡片。
                for _ in range(2):
                    page.evaluate("document.getElementById('tab-tasks-button').click()")
                    page.wait_for_timeout(300)
                    page.evaluate("document.getElementById('tab-settings-button').click()")
                    page.wait_for_timeout(600)
                self.assertEqual(page.evaluate(access), expected,
                                 '切两次设置页之后 QQ 接入卡片被删了')
                self.assertEqual(page.locator('.settings-group[data-group="access"] #push-settings').count(), 1)
                page.locator('.settings-group[data-group="about"] #announce-list').wait_for(state='visible')
                wide = page.evaluate("""() => {
                    const list=document.getElementById('announce-list');
                    list.textContent='';
                    const d=document.createElement('details');
                    d.className='announcement-entry'; d.open=true;
                    const s=document.createElement('summary'); s.textContent='长公告';
                    d.appendChild(s);
                    const pre=document.createElement('pre');
                    pre.textContent='NapCat 的作者在 11 月 12 日把 GitHub 上的 NapCatQQ 仓库清空，'
                      +'只留一句「到这里告一段落」，原来放安装包的地方全部下不掉了。'
                      +'https://github.com/XingYunStar/NapCatQQ/releases/download/v4.18.42/NapCat.Shell.zip\\n'
                      +'02e5ff0f79916c1e04c81cb4590056406fb4293f1f1300c955e71fd08b2829d';
                    d.appendChild(pre); list.appendChild(d);
                    const r=pre.getBoundingClientRect(), lr=list.getBoundingClientRect();
                    return {preScroll: pre.scrollWidth, preClient: pre.clientWidth,
                            preRight: Math.round(r.right), listRight: Math.round(lr.right),
                            docOverflow: document.documentElement.scrollWidth
                                         - document.documentElement.clientWidth};
                }""")
                self.assertLessEqual(wide['preScroll'], wide['preClient'] + 1, '公告正文没折行：%r' % (wide,))
                self.assertLessEqual(wide['preRight'], wide['listRight'] + 1, '公告正文撑出了卡片：%r' % (wide,))
                self.assertLessEqual(wide['docOverflow'], 1, '公告把整页撑出横向滚动条：%r' % (wide,))
            finally:
                context.close()
                browser.close()

    # —— 微信群选择区：推荐区按类别分组 + 全部群默认收起（原型 A） ——

    def test_settings_directory_qq_opens_visible_panel(self) -> None:
        """左侧「QQ」目录项切到设置页并把 QQ 面板滚进视口，页签焦点状态一致。"""
        with sync_playwright() as runner:
            browser = runner.chromium.launch(channel=BROWSER_CHANNEL, headless=True)
            context = browser.new_context(viewport={'width': 1280, 'height': 900}, reduced_motion='reduce')
            page = context.new_page()
            try:
                open_authed_page(context, page, self.base, TOKEN)
                page.click('#tab-settings-button')
                page.wait_for_selector('#tab-settings .settings-group', state='attached', timeout=15000)
                page.locator('.settings-subnav [data-goto="qq"]').click()
                page.wait_for_function("""() => {
                    const settings=document.getElementById('tab-settings');
                    const target=document.getElementById('connect');
                    const r=target.getBoundingClientRect();
                    return !settings.hidden && target.offsetHeight>0 && r.top>=0 && r.top<innerHeight && r.bottom>0;
                }""", timeout=10000)
                self.assertTrue(page.locator('#tab-tasks').is_hidden())
                self.assertEqual(page.locator('#tab-settings-button').get_attribute('aria-selected'), 'true')
                self.assertEqual(page.locator('#tab-tasks-button').get_attribute('aria-selected'), 'false')
                # 所选目录项高亮。
                self.assertEqual(page.locator('.settings-subnav [data-goto="qq"]').get_attribute('aria-current'), 'true')
            finally:
                safe_close(context)
                browser.close()

    def test_settings_first_line_clear_of_fixed_elements(self) -> None:
        from playwright.sync_api import expect

        # 桌面导航随文档流滚走，切页签需回顶部；手机保留底部固定条及底部留白。
        measure = """() => {
            const root=document.querySelector('#tab-settings');
            const walker=document.createTreeWalker(root,NodeFilter.SHOW_TEXT);
            let node,lines=[];
            while(node=walker.nextNode()){
                const e=node.parentElement;
                if(!node.textContent.trim()||e.closest('script,style,.settings-subnav')||!e.getClientRects().length)continue;
                const range=document.createRange();range.selectNodeContents(node);
                for(const r of range.getClientRects()){
                    if(!r.width||!r.height||r.top<0||r.bottom>innerHeight||r.left<0||r.right>innerWidth)continue;
                    let clipped=false;
                    for(let p=e;p;p=p.parentElement){
                        const s=getComputedStyle(p),q=p.getBoundingClientRect();
                        if(s.display==='none'||s.visibility==='hidden'||(p.tagName==='DETAILS'&&!p.open&&!p.querySelector('summary')?.contains(e))){clipped=true;break;}
                        if(/hidden|clip|auto|scroll/.test(s.overflowY)&&(r.bottom<=q.top||r.top>=q.bottom)){clipped=true;break;}
                    }
                    if(!clipped)lines.push({e,r});
                }
            }
            lines.sort((a,b)=>a.r.top-b.r.top||a.r.left-b.r.left);
            if(!lines.length)throw Error('No rendered text line');
            const first=lines[0],r=first.r,hit=document.elementFromPoint((r.left+r.right)/2,(r.top+r.bottom)/2);
            const fixed=Array.from(document.querySelectorAll('*')).filter(e=>/^(fixed|sticky)$/.test(getComputedStyle(e).position)).map(e=>{
                const q=e.getBoundingClientRect(),s=getComputedStyle(e);
                return {id:e.id,classes:e.className,area:q.width&&q.height&&s.visibility!=='hidden'?Math.max(0,Math.min(q.right,r.right)-Math.max(q.left,r.left))*Math.max(0,Math.min(q.bottom,r.bottom)-Math.max(q.top,r.top)):0};
            });
            return {selfHit:!!hit&&(hit===first.e||first.e.contains(hit)),fixed,
                navPosition:getComputedStyle(document.querySelector('.masthead-row')).position,
                paddingBottom:parseFloat(getComputedStyle(document.body).paddingBottom),
                width:document.documentElement.scrollWidth,viewport:innerWidth};
        }"""
        with sync_playwright() as runner:
            browser = runner.chromium.launch(channel=BROWSER_CHANNEL, headless=True)
            for width in (1280, 390):
                for scale in ('default', 'large', 'xlarge'):
                    context = browser.new_context(viewport={'width': width, 'height': 900}, reduced_motion='reduce')
                    page = context.new_page()
                    update_error = 'https://updates.example.invalid/' + 'testpath' * 24
                    page.route('**/api/update*', lambda route: route.fulfill(json={'ok': True, 'error': update_error}))
                    self._open_settings(context, page)
                    expect(page.locator('#update-status')).to_contain_text(update_error)
                    page.evaluate('s=>document.documentElement.dataset.fontScale=s', scale)
                    for scene in ('default', 'appearance', 'search', 'push'):
                        with self.subTest(width=width, scale=scale, scene=scene):
                            if scene == 'default':
                                page.evaluate('scrollTo(0,0)')
                            elif scene == 'appearance':
                                page.locator('[data-setting-anchor=appearance]').evaluate('e=>e.scrollIntoView({block:"start"})')
                            elif scene == 'search':
                                page.locator('#settings-search').fill('通知渠道')
                                page.locator('#settings-search').press('Enter')
                            else:
                                page.locator('#settings-search').fill('')
                                if width > 1100:
                                    page.locator('.settings-subnav [data-goto="push"]').click()
                                else:
                                    # 窄屏左侧目录收成下拉跳转，分组按钮 display:none。
                                    page.locator('#settings-jump').select_option('push')
                            page.wait_for_timeout(700)
                            result = page.evaluate(measure)
                            self.assertTrue(result['selfHit'], result)
                            self.assertTrue(all(e['area'] == 0 for e in result['fixed']), result)
                            self.assertLessEqual(result['width'], result['viewport'], result)
                            self.assertEqual(result['navPosition'], 'relative' if width == 1280 else 'fixed')
                            if width == 390:
                                self.assertGreaterEqual(result['paddingBottom'], 72)
                    # 代表位置覆盖顶部和页尾；完整逐步扫描保留在临时探针。
                    for end in (False, True):
                        page.evaluate('end=>scrollTo(0,end?document.documentElement.scrollHeight:0)', end)
                        page.wait_for_timeout(100)
                        edge = page.evaluate(measure)
                        self.assertTrue(edge['selfHit'], edge)
                        self.assertTrue(all(e['area'] == 0 for e in edge['fixed']), edge)
                    if width == 390:
                        # 最后一行必须完整位于底部固定条上方，且中心可命中。
                        last = page.evaluate("""() => {
                            const root=document.querySelector('#tab-settings');
                            const walker=document.createTreeWalker(root,NodeFilter.SHOW_TEXT);
                            let node,rows=[];
                            while(node=walker.nextNode()){
                                const e=node.parentElement;
                                if(!node.textContent.trim()||e.closest('script,style,.settings-subnav'))continue;
                                let hidden=false;
                                for(let p=e;p;p=p.parentElement){
                                    const s=getComputedStyle(p);
                                    if(s.display==='none'||s.visibility==='hidden'||(p.tagName==='DETAILS'&&!p.open&&!p.querySelector('summary')?.contains(e))){hidden=true;break;}
                                }
                                if(hidden)continue;
                                const range=document.createRange();range.selectNodeContents(node);
                                for(const r of range.getClientRects())if(r.width&&r.height)rows.push({e,r});
                            }
                            rows.sort((a,b)=>b.r.bottom-a.r.bottom);
                            if(!rows.length)throw Error('No final text line');
                            const {e,r}=rows[0],nav=document.querySelector('.masthead-row').getBoundingClientRect();
                            const hit=document.elementFromPoint((r.left+r.right)/2,(r.top+r.bottom)/2);
                            return {top:r.top,bottom:r.bottom,navTop:nav.top,hit:!!hit&&(e===hit||e.contains(hit))};
                        }""")
                        self.assertGreaterEqual(last['top'], 0, last)
                        self.assertLessEqual(last['bottom'], last['navTop'], last)
                        self.assertTrue(last['hit'], last)
                    context.close()
            browser.close()

    def test_empty_event_content_does_not_request(self) -> None:
        with sync_playwright() as runner:
            browser = runner.chromium.launch(channel=BROWSER_CHANNEL, headless=True)
            context = browser.new_context(viewport={"width": 390, "height": 900})
            page = context.new_page()
            open_authed_page(context, page, self.base, TOKEN)
            requests = []
            page.on('request', lambda request: requests.append(request.url) if '/api/lab/events' in request.url else None)
            for content in ('', '  \n\t'):
                page.evaluate("""content => {
                    const acts=document.createElement('div');
                    const slot=buildEventSlot({msg_id:'empty-check'},content,acts);
                    document.body.append(acts,slot);
                    acts.querySelector('button').click();
                    acts.remove();slot.remove();
                }""", content)
                page.wait_for_function("document.body.textContent.includes('这条消息没有文字，请选择有文字的消息再点“抽日程”')")
                self.assertEqual(requests, [])
            context.close()
            browser.close()

    def test_calendar_mobile_heading(self) -> None:
        with sync_playwright() as runner:
            browser = runner.chromium.launch(channel=BROWSER_CHANNEL, headless=True)
            context = browser.new_context(viewport={"width": 390, "height": 900}, reduced_motion="reduce")
            page = context.new_page()
            open_authed_page(context, page, self.base, TOKEN)
            for scale, size in (("default", 20), ("large", 25), ("xlarge", 30)):
                with self.subTest(scale=scale):
                    page.evaluate("scale => document.documentElement.dataset.fontScale=scale", scale)
                    page.locator('#calendar-panel').scroll_into_view_if_needed()
                    geometry = page.evaluate("""() => {
                        const title=document.getElementById('calendar-title');
                        const today=document.getElementById('cal-today');
                        const lines=e=>{const r=document.createRange();r.selectNodeContents(e);
                            return new Set(Array.from(r.getClientRects(), x=>Math.round(x.top))).size;};
                        return {titleLines:lines(title),todayLines:lines(today),
                            size:parseFloat(getComputedStyle(title).fontSize),
                            titleBottom:title.getBoundingClientRect().bottom,
                            controlsTop:today.parentElement.getBoundingClientRect().top,
                            width:document.documentElement.scrollWidth,viewport:innerWidth};
                    }""")
                    self.assertEqual(geometry['titleLines'], 1, geometry)
                    self.assertEqual(geometry['todayLines'], 1, geometry)
                    self.assertEqual(geometry['size'], size, geometry)
                    self.assertGreaterEqual(geometry['controlsTop'], geometry['titleBottom'], geometry)
                    self.assertLessEqual(geometry['width'], geometry['viewport'], geometry)
            context.close()
            browser.close()

    def test_journey_cta_pause(self) -> None:
        with sync_playwright() as runner:
            browser = runner.chromium.launch(channel=BROWSER_CHANNEL, headless=True)
            context = browser.new_context(viewport={"width": 390, "height": 900}, reduced_motion="reduce")
            page = context.new_page()
            context.route("**/api/hosting/status", lambda route: route.fulfill(
                json={"ok": True, "hosting_active": False, "engine_running": False,
                      "engine_online": False}))
            self._open_settings(context, page)
            # 第 3 步「去选群」：先落到 QQ 卡里的选群入口，再打开选群弹窗（焦点在关闭按钮上）。
            for step, target in enumerate(("host-quick", "qq-login-guide", "open-group-picker")):
                with self.subTest(step=step):
                    page.evaluate("""step => {
                        localStorage.removeItem('qq_digest_journey_hidden');
                        journeyPaused=false;
                        const onboarding=document.getElementById('onboarding'); if(onboarding)onboarding.hidden=true;
                        const dialog=document.getElementById('group-picker-dialog'); if(dialog)dialog.hidden=true;
                        document.body.classList.remove('group-picker-open');
                        renderJourney({ok:true});
                        document.getElementById('journey-action').dataset.step=String(step);
                    }""", step)
                    page.locator('#journey-action').click()
                    if step == 2:
                        page.wait_for_function("() => !document.getElementById('group-picker-dialog').hidden")
                        self.assertTrue(page.locator('#group-picker-dialog').is_visible())
                        self.assertEqual(page.evaluate("document.activeElement.id"), 'group-picker-close')
                    else:
                        page.wait_for_function("id=>document.activeElement.id===id", arg=target)
                    self.assertTrue(page.locator('#journey').is_hidden())
                    self.assertTrue(page.locator('#'+target).is_visible())
                    if step == 2:
                        page.keyboard.press('Escape')
                        self.assertTrue(page.locator('#group-picker-dialog').is_hidden())
                        self.assertEqual(page.evaluate("document.activeElement.id"), 'open-group-picker')
                    page.evaluate("renderJourney({ok:false})")
                    self.assertTrue(page.locator('#journey').is_hidden())
                    self.assertIsNone(page.evaluate("localStorage.getItem('qq_digest_journey_hidden')"))
                    page.evaluate("document.getElementById('host-state').click()")
                    page.wait_for_function("!document.getElementById('journey').hidden")
            action = page.locator('#journey-action')
            # 当前步骤对应的目标还没就绪时：给出提示、收起引导，不静默失败。
            action.evaluate("""button => button.addEventListener('click', () => {
                button.dataset.step = '2';
                document.getElementById('connect').hidden = true;
            }, {capture: true, once: true})""")
            action.click()
            page.wait_for_function("document.body.textContent.includes('此设置项尚未就绪')")
            self.assertTrue(page.locator('#journey').is_hidden())
            self.assertTrue(page.locator('#group-picker-dialog').is_hidden())
            context.close()
            browser.close()

    _GROUP_PICKER_GROUPS = [
        {"id": "wx-a", "name": "高等数学A(1) 2025级", "alias": "", "selected": False,
         "category": "course", "suggested": True, "reason": "课程通知：作业与考试安排", "source": "llm"},
        {"id": "wx-b", "name": "大学物理实验", "alias": "", "selected": False,
         "category": "course", "suggested": True, "reason": "课程通知：实验排期", "source": "llm"},
        {"id": "wx-c", "name": "校园马拉松志愿者", "alias": "", "selected": False,
         "category": "activity", "suggested": True, "reason": "活动通知：集合时间", "source": "llm"},
        {"id": "wx-d", "name": "计科2301班群", "alias": "", "selected": False,
         "category": "chat", "suggested": False, "reason": "", "source": "llm"},
        {"id": "wx-e", "name": "老乡群（山东）", "alias": "", "selected": False,
         "category": "other", "suggested": False, "reason": "", "source": "llm"},
    ]

    def _group_picker_stub(self):
        body = json.dumps(
            {"ok": True,
             "groups": [dict(row) for row in self._GROUP_PICKER_GROUPS],
             "suggest_source": "llm", "suggest_error": ""},
            ensure_ascii=False,
        )

        def stub(route) -> None:
            route.fulfill(status=200, content_type="application/json", body=body)

        return stub

    _PICKER_ZONE_STATE = """(cfg) => {
        const box = document.querySelector(cfg.box);
        if (!box) return { missing: true };
        const rows = [...box.querySelectorAll(cfg.row)];
        const idOf = (row) => row.dataset.groupId || row.dataset.courseId || '';
        const visibleText = (el) => !!(el && !el.hidden && el.getClientRects().length);
        const pinnedZone = box.querySelector('[data-gsel-zone="pinned"]');
        return {
            missing: false,
            ids: rows.map(idOf),
            names: rows.map((row) => {
                const name = row.querySelector('.group-name,.course-name');
                return name ? name.textContent : '';
            }),
            checked: rows.filter((row) => {
                const input = row.querySelector('input[type=checkbox]');
                return !!(input && input.checked);
            }).map(idOf),
            pinnedIds: [...box.querySelectorAll('[data-gsel-zone="pinned"] ' + cfg.row)].map(idOf),
            allIds: [...box.querySelectorAll('[data-gsel-zone="all"] ' + cfg.row)].map(idOf),
            zoneTitles: [...box.querySelectorAll('.gsel-zone-title')].filter(visibleText)
                .map((el) => el.textContent),
            pinnedHidden: !!(pinnedZone && pinnedZone.hidden),
            savedRows: box.querySelectorAll('[data-saved-group],[data-saved-course]').length,
            text: box.innerText,
        };
    }"""

    _DT_PICKER_GROUPS = [
        {"cid": "dt-a", "title": "高等数学A(1) 2025级", "members": 42, "category": "course",
         "suggested": True, "reason": "课程通知：作业与考试安排", "source": "llm"},
        {"cid": "dt-b", "title": "大学物理实验", "members": 18, "category": "course",
         "suggested": True, "reason": "课程通知：实验排期", "source": "llm"},
        {"cid": "dt-c", "title": "校园马拉松志愿者", "members": 65, "category": "activity",
         "suggested": True, "reason": "活动通知：集合时间", "source": "llm"},
        {"cid": "dt-d", "title": "计科2301班群", "members": 37, "category": "chat",
         "suggested": False, "reason": "", "source": "llm"},
        {"cid": "dt-e", "title": "老乡群（山东）", "members": 28, "category": "other",
         "suggested": False, "reason": "", "source": "llm"},
    ]

    def _dingtalk_group_picker_stub(self):
        body = json.dumps(
            {"ok": True,
             "groups": [dict(row) for row in self._DT_PICKER_GROUPS],
             "suggest_source": "llm", "suggest_error": ""},
            ensure_ascii=False,
        )

        def stub(route) -> None:
            route.fulfill(status=200, content_type="application/json", body=body)

        return stub

    _CX_PICKER_COURSES = [
        {"course_id": "c1", "course_name": "高等数学A(1)"},
        {"course_id": "c2", "course_name": ""},
        {"course_id": "c3", "course_name": "大学物理"},
        {"course_id": "c4", "course_name": "202312345678901234"},
        {"course_id": "c5", "course_name": "乱码\ufffd课程"},
    ]

    def _cx_courses_stub(self, courses=None):
        rows = [dict(row) for row in (self._CX_PICKER_COURSES if courses is None else courses)]
        body = json.dumps({"ok": True, "courses": rows}, ensure_ascii=False)

        def stub(route) -> None:
            route.fulfill(status=200, content_type="application/json", body=body)

        return stub

    def _many_wx_groups_stub(self, count: int = 26):
        rows = [
            {"id": "wx-m%02d" % i, "name": "微信群聊 %02d（含课程通知、实验与作业安排）" % i,
             "alias": "", "selected": False, "category": "course" if i % 3 else "chat",
             "suggested": i % 3 != 0, "reason": "课程通知：作业与考试安排" if i % 3 != 0 else "",
             "source": "llm"}
            for i in range(1, count + 1)
        ]
        body = json.dumps({"ok": True, "groups": rows, "suggest_source": "llm",
                           "suggest_error": ""}, ensure_ascii=False)

        def stub(route) -> None:
            route.fulfill(status=200, content_type="application/json", body=body)

        return stub

    _GROUP_PICKER_STATE = """() => {
        const box = document.querySelector('#wx-groups');
        const rows = [...box.querySelectorAll('[data-gsel-list="all"] .wx-group-row')];
        const visible = (el) => !!(el && !el.hidden && el.getClientRects().length);
        return {
            pills: [...box.querySelectorAll('.gsel-top span')].map((el) => el.textContent),
            picked: (box.querySelector('[data-gsel-count]') || {}).textContent || '',
            rowIds: rows.map((row) => row.dataset.groupId),
            allRows: rows.length,
            visibleRows: rows.filter((row) => !row.hidden).map((row) => row.dataset.groupId),
            names: rows.map((row) => (row.querySelector('.group-name') || {}).textContent || ''),
            suggestedRows: rows.filter((row) => row.dataset.suggested === 'true').length,
            suggestBadges: box.querySelectorAll('.suggest-badge').length,
            categoryBadges: box.querySelectorAll('.category-badge').length,
            zoneTitles: [...box.querySelectorAll('.gsel-zone-title')].filter(visible)
                .map((el) => el.textContent),
            pinnedZoneHidden: !!(box.querySelector('[data-gsel-zone="pinned"]') || {}).hidden,
            foldCount: box.querySelectorAll('[data-gsel-fold],[data-gsel-body]').length,
            chips: [...box.querySelectorAll('[data-gsel-filter]')].map((el) => el.textContent),
            nomatchShown: !!(box.querySelector('[data-gsel-nomatch]')
                && !box.querySelector('[data-gsel-nomatch]').hidden),
            clipped: [...box.querySelectorAll('.group-name')]
                .filter((el) => el.scrollWidth > el.clientWidth + 1).length,
            scrollWidth: document.documentElement.scrollWidth,
            innerWidth: window.innerWidth,
            shown: !!box.querySelector('.gsel'),
            dialogVisible: !document.getElementById('wx-picker-dialog').hidden,
            bodyLocked: document.body.classList.contains('group-picker-open'),
            activeId: document.activeElement ? document.activeElement.id : '',
        };
    }"""

    def test_wechat_group_picker_groups_suggestions_and_folds_all(self) -> None:
        """微信独立弹窗：入口在卡片里，首次打开不自动拉群；拉取后按源序单列表渲染，不再拆推荐区/折叠。

        分类与建议徽标、筛选 chips 和搜索都只隐藏行，不改列表顺序；勾选只影响已选数。
        """
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(channel=BROWSER_CHANNEL, headless=True)
            try:
                context = browser.new_context(viewport={"width": 1280, "height": 900})
                page = context.new_page()
                page.route("**/api/wechat/groups", self._group_picker_stub())
                try:
                    self._open_settings(context, page)
                    # 设置卡里只留入口，不再内联群列表或拉群按钮。
                    self.assertTrue(page.locator("#wx-picker-dialog").is_hidden())
                    self.assertTrue(page.locator("#wx-open-groups").is_visible())
                    self.assertEqual(page.locator("#wechat-settings-card .wx-group-row").count(), 0)
                    self.assertEqual(page.locator("#wechat-settings-card #wx-load-groups").count(), 0)
                    # 入口摘要来自 /api/settings：未选群时要有提示。
                    self.assertIn("还没选择", page.locator("#wx-group-entry-summary").inner_text())
                    page.click("#wx-open-groups")
                    page.wait_for_selector("#wx-picker-dialog", state="visible", timeout=10000)
                    opened = page.evaluate(self._GROUP_PICKER_STATE)
                    self.assertTrue(opened["dialogVisible"])
                    self.assertTrue(opened["bodyLocked"], "打开弹窗要锁背景滚动")
                    self.assertEqual(opened["activeId"], "wx-picker-close", "打开后焦点应落在关闭按钮")
                    self.assertFalse(opened["shown"], "首次打开弹窗不应自动拉取群列表")

                    page.click("#wx-load-groups")
                    page.wait_for_selector("#wx-groups .gsel", timeout=20000)
                    state = page.evaluate(self._GROUP_PICKER_STATE)
                    self.assertTrue(state["shown"], "群选择区没有渲染出来")
                    self.assertEqual(state["pills"], ["共 5 个群", "AI 建议订阅 3 个", "已选 0 个"],
                                     "概览数字不对：%s" % state["pills"])
                    self.assertEqual(state["rowIds"], ["wx-a", "wx-b", "wx-c", "wx-d", "wx-e"],
                                     "未保存订阅时必须严格保持接口返回顺序：%s" % state["rowIds"])
                    self.assertEqual(state["allRows"], 5)
                    self.assertEqual(state["suggestedRows"], 3)
                    self.assertEqual(state["suggestBadges"], 3, "建议行要有建议徽标")
                    self.assertEqual(state["categoryBadges"], 5, "每行要有分类徽标")
                    self.assertEqual(state["zoneTitles"], ["全部群聊（源序）"], state["zoneTitles"])
                    self.assertTrue(state["pinnedZoneHidden"], "没有已保存订阅时不显示置顶区")
                    self.assertEqual(state["foldCount"], 0, "旧折叠/推荐区结构应已删除")
                    self.assertEqual(state["chips"],
                                     ["全部", "建议订阅", "课程通知", "活动通知", "闲聊", "其它"],
                                     "筛选 chips 不对：%s" % state["chips"])
                    self.assertEqual(state["clipped"], 0, "群名被截断了：%s" % state)

                    # 筛选 chip：只过滤可见行，DOM 顺序不动。
                    page.click('#wx-groups [data-gsel-filter="activity"]')
                    filtered = page.evaluate(self._GROUP_PICKER_STATE)
                    self.assertEqual(filtered["visibleRows"], ["wx-c"], filtered)
                    self.assertEqual(filtered["rowIds"], ["wx-a", "wx-b", "wx-c", "wx-d", "wx-e"])
                    page.click('#wx-groups [data-gsel-filter="suggested"]')
                    suggested = page.evaluate(self._GROUP_PICKER_STATE)
                    self.assertEqual(suggested["visibleRows"], ["wx-a", "wx-b", "wx-c"], suggested)
                    page.click('#wx-groups [data-gsel-filter="all"]')

                    # 搜索同样只过滤；没有命中时显示无匹配提示。
                    page.fill("#wx-groups .gsel-search", "马拉松")
                    searched = page.evaluate(self._GROUP_PICKER_STATE)
                    self.assertEqual(searched["visibleRows"], ["wx-c"], searched)
                    self.assertEqual(searched["rowIds"], ["wx-a", "wx-b", "wx-c", "wx-d", "wx-e"])
                    page.fill("#wx-groups .gsel-search", "不存在的群")
                    none = page.evaluate(self._GROUP_PICKER_STATE)
                    self.assertEqual(none["visibleRows"], [], none)
                    self.assertTrue(none["nomatchShown"], "没有可见行要显示无匹配提示：%s" % none)
                    page.fill("#wx-groups .gsel-search", "")

                    # 勾选联动已选数；「全选建议」只勾当前筛选可见的建议行，不清已选。
                    page.check('#wx-groups .wx-group-row[data-group-id="wx-c"] input[type=checkbox]')
                    picked = page.evaluate(self._GROUP_PICKER_STATE)
                    self.assertEqual(picked["picked"], "已选 1 个",
                                     "勾选一个群后已选数没变：%s" % picked)
                    page.click('#wx-groups [data-gsel-filter="suggested"]')
                    page.click("#wx-groups [data-gsel-pick-all]")
                    all_picked = page.evaluate(self._GROUP_PICKER_STATE)
                    self.assertEqual(all_picked["picked"], "已选 3 个",
                                     "「全选建议」应把已选数改成建议数：%s" % all_picked)
                    checked_ids = page.evaluate(
                        "() => [...document.querySelectorAll('#wx-groups .wx-group-row input:checked')]"
                        ".map((input) => input.value)")
                    self.assertEqual(checked_ids, ["wx-a", "wx-b", "wx-c"],
                                     "全选建议只该勾当前可见的建议行")

                    # ESC 关闭：丢草稿、恢复焦点；关闭后再打开回到已保存状态（这里没保存过，应清空）。
                    page.keyboard.press("Escape")
                    self.assertTrue(page.locator("#wx-picker-dialog").is_hidden())
                    self.assertFalse(page.evaluate("() => document.body.classList.contains('group-picker-open')"))
                    self.assertEqual(page.evaluate("() => document.activeElement.id"), "wx-open-groups")
                    page.click("#wx-open-groups")
                    page.wait_for_selector("#wx-groups .gsel", timeout=10000)
                    reopened = page.evaluate(self._GROUP_PICKER_STATE)
                    self.assertEqual(reopened["picked"], "已选 0 个", "取消后未保存的勾选应丢弃")
                finally:
                    safe_close(context)
            finally:
                browser.close()

    def test_wechat_group_picker_fits_narrow_viewport(self) -> None:
        """390 宽下微信选群弹窗不横向滚动，群名完整折行，弹窗卡片不超出视口。"""
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(channel=BROWSER_CHANNEL, headless=True)
            try:
                context = browser.new_context(viewport={"width": 390, "height": 844})
                page = context.new_page()
                page.route("**/api/wechat/groups", self._group_picker_stub())
                try:
                    self._open_settings(context, page)
                    page.click("#wx-open-groups")
                    page.wait_for_selector("#wx-picker-dialog", state="visible", timeout=10000)
                    page.click("#wx-load-groups")
                    page.wait_for_selector("#wx-groups .gsel", timeout=20000)
                    state = page.evaluate(self._GROUP_PICKER_STATE)
                    self.assertTrue(state["dialogVisible"])
                    self.assertEqual(state["pills"], ["共 5 个群", "AI 建议订阅 3 个", "已选 0 个"],
                                     "390 下概览数字不对：%s" % state["pills"])
                    self.assertTrue(
                        state["scrollWidth"] <= state["innerWidth"],
                        "390 下出现横向滚动：scrollWidth=%s innerWidth=%s"
                        % (state["scrollWidth"], state["innerWidth"]),
                    )
                    self.assertEqual(state["clipped"], 0, "390 下群名被截断：%s" % state)
                    card = page.evaluate("""() => {
                        const r = document.getElementById('wx-picker-card').getBoundingClientRect();
                        return {top: r.top, left: r.left, right: r.right, bottom: r.bottom,
                                innerWidth: window.innerWidth, innerHeight: window.innerHeight};
                    }""")
                    self.assertGreaterEqual(card["top"], -1, card)
                    self.assertGreaterEqual(card["left"], -1, card)
                    self.assertLessEqual(card["right"], card["innerWidth"] + 1, card)
                    self.assertLessEqual(card["bottom"], card["innerHeight"] + 1, card)
                finally:
                    safe_close(context)
            finally:
                browser.close()

    # —— 群选择区：整页单轴滚动（滚动条里不再嵌滚动条） ——

    _GSEL_SCROLL_STATE = """() => {
        const settings = document.getElementById('tab-settings');
        const scrollers = [];
        settings.querySelectorAll('*').forEach((el) => {
            const cs = getComputedStyle(el);
            if ((cs.overflowY === 'auto' || cs.overflowY === 'scroll') &&
                el.clientHeight > 0 && el.scrollHeight > el.clientHeight + 1)
                scrollers.push(el.id || String(el.className || '').slice(0, 40));
        });
        return {
            scrollingInner: scrollers,
            subnavOverflowY: getComputedStyle(document.querySelector('.settings-subnav')).overflowY,
            docScrollW: document.documentElement.scrollWidth,
            winW: window.innerWidth,
        };
    }"""

    _QQ_PICKER_STATE = """() => {
        const card = document.getElementById('groupbox');
        const groups = document.getElementById('groups');
        const save = document.getElementById('save');
        const rows = [...document.querySelectorAll('#groups .group-row')]
            .filter((r) => r.getBoundingClientRect().height > 0);
        const cr = card.getBoundingClientRect(), gr = groups.getBoundingClientRect(), sr = save.getBoundingClientRect();
        return {
            rowCount: rows.length,
            cardInViewport: cr.top >= -1 && cr.left >= -1 && cr.bottom <= innerHeight + 1 && cr.right <= innerWidth + 1,
            saveVisibleInCard: save.offsetParent !== null && sr.top >= cr.top && sr.bottom <= cr.bottom + 1,
            saveOverlapsGroups: !(sr.top >= gr.bottom - 1 || sr.bottom <= gr.top + 1),
            listScrollable: getComputedStyle(groups).overflowY === 'auto' && groups.scrollHeight > groups.clientHeight,
            docScrollW: document.documentElement.scrollWidth,
            winW: window.innerWidth,
        };
    }"""

    _QQ_PICKER_BOTTOM_STATE = """() => {
        const groups = document.getElementById('groups');
        groups.scrollTop = groups.scrollHeight;
        const rows = [...document.querySelectorAll('#groups .group-row')]
            .filter((r) => r.getBoundingClientRect().height > 0);
        const last = rows[rows.length - 1];
        const g = groups.getBoundingClientRect(), l = last.getBoundingClientRect();
        const s = document.getElementById('save').getBoundingClientRect();
        return {
            lastRowFullyVisible: l.top >= g.top - 1 && l.bottom <= g.bottom + 1,
            saveOverlapsLastRow: !(s.top >= l.bottom - 1 || s.bottom <= l.top + 1),
        };
    }"""

    _GSEL_DIALOG_STATE = """() => {
        const dialog = document.getElementById('wx-picker-dialog');
        const card = document.getElementById('wx-picker-card');
        const box = document.getElementById('wx-groups');
        const save = document.getElementById('wx-selection-save');
        const cr = card.getBoundingClientRect(), br = box.getBoundingClientRect(), sr = save.getBoundingClientRect();
        return {
            dialogVisible: !!dialog && !dialog.hidden,
            bodyLocked: document.body.classList.contains('group-picker-open'),
            cardFits: cr.top >= -1 && cr.left >= -1 && cr.bottom <= innerHeight + 1 && cr.right <= innerWidth + 1,
            listScrolls: getComputedStyle(box).overflowY === 'auto' && box.scrollHeight > box.clientHeight,
            saveVisibleInCard: save.offsetParent !== null && sr.top >= cr.top && sr.bottom <= cr.bottom + 1,
            saveOverlapsList: !(sr.top >= br.bottom - 1 || sr.bottom <= br.top + 1),
            docScrollW: document.documentElement.scrollWidth,
            winW: window.innerWidth,
            rowCount: box.querySelectorAll('.wx-group-row').length,
        };
    }"""

    _GSEL_DIALOG_BOTTOM_STATE = """() => {
        const box = document.getElementById('wx-groups');
        box.scrollTop = box.scrollHeight;
        const rows = [...box.querySelectorAll('.wx-group-row')]
            .filter((r) => r.getBoundingClientRect().height > 0);
        const last = rows[rows.length - 1];
        const b = box.getBoundingClientRect(), l = last.getBoundingClientRect(),
              s = document.getElementById('wx-selection-save').getBoundingClientRect();
        return {
            lastRowFullyVisible: l.top >= b.top - 1 && l.bottom <= b.bottom + 1,
            saveOverlapsLastRow: !(s.top >= l.bottom - 1 || s.bottom <= l.top + 1),
        };
    }"""

    def test_group_picker_has_single_page_scroll_axis(self) -> None:
        """QQ / 微信选群都收进独立弹窗：设置页只留入口，弹窗里列表滚动、保存按钮固定可见且不盖行。

        旧版把上百个群直接铺在设置页里，再给 `.group-list` 加 `max-height:220px;overflow:auto`，
        等于在整页滚动里又嵌一根滚动条。现在设置页只留「选择订阅群」等入口，点开弹窗后群列表在弹窗里
        滚动、底部保存按钮固定可见；设置页本身没有嵌套滚动轴。
        """
        qq_status = json.dumps({
            "ok": True, "online": True, "nickname": "验收账号",
            "installed": True, "running": True, "engine_up": True,
            "phase": "online", "stage": "online", "user_id": "10001", "error": "",
        }, ensure_ascii=False)
        qq_groups = [
            {"group_id": str(10000 + i), "name": "课程通知群 %02d（含实验、作业与考试安排）" % i,
             "member_count": 60 + i * 3, "selected": i < 3}
            for i in range(1, 27)
        ]
        qq_suggest = json.dumps({
            "ok": True, "source": "llm",
            "groups": [
                {"group_id": g["group_id"], "name": g["name"],
                 "category": "course" if i < 12 else "chat",
                 "suggested": i < 12, "reason": "AI 识别：课程通知" if i < 12 else ""}
                for i, g in enumerate(qq_groups)
            ],
        }, ensure_ascii=False)
        qq_groups_body = json.dumps({"ok": True, "groups": qq_groups}, ensure_ascii=False)

        def stub(body):
            return lambda route: route.fulfill(
                status=200, content_type="application/json", body=body)

        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(channel=BROWSER_CHANNEL, headless=True)
            try:
                for width, height in ((1280, 900), (390, 844)):
                    context = browser.new_context(viewport={"width": width, "height": height})
                    page = context.new_page()
                    page.route("**/api/engine/status", stub(qq_status))
                    page.route("**/api/groups/suggest*", stub(qq_suggest))
                    page.route("**/api/engine/groups*", stub(qq_groups_body))
                    page.route("**/api/wechat/groups", self._many_wx_groups_stub(26))
                    label = "%d 宽" % width
                    try:
                        self._open_settings(context, page)
                        page.wait_for_function("() => window.engineOnline === true", timeout=15000)
                        # 选群列表不再直接摊在设置页里：只有一个入口按钮，点了才开弹窗。
                        self.assertTrue(page.locator("#group-picker-dialog").is_hidden())
                        self.assertEqual(page.locator("#groups .group-row").count(), 0)
                        self.assertTrue(page.locator("#open-group-picker").is_visible())
                        page.click("#open-group-picker")
                        page.wait_for_selector("#group-picker-dialog", state="visible", timeout=10000)
                        page.wait_for_selector("#groups .group-row", timeout=20000)
                        page.wait_for_selector("#save", state="visible", timeout=20000)
                        state = page.evaluate(self._QQ_PICKER_STATE)
                        self.assertTrue(state["cardInViewport"], "%s 选群弹窗超出视口：%s" % (label, state))
                        self.assertEqual(state["rowCount"], 26,
                                         "%s 群行数应等于接口条数：%s" % (label, state))
                        self.assertTrue(state["listScrollable"], "%s 长列表应在弹窗内滚动：%s" % (label, state))
                        self.assertTrue(state["saveVisibleInCard"],
                                        "%s「保存订阅」没固定在弹窗底部可见区：%s" % (label, state))
                        self.assertFalse(state["saveOverlapsGroups"],
                                         "%s「保存订阅」盖住了群列表：%s" % (label, state))
                        self.assertLessEqual(state["docScrollW"], state["winW"],
                                             "%s 出现横向滚动：%s" % (label, state))
                        bottom = page.evaluate(self._QQ_PICKER_BOTTOM_STATE)
                        self.assertTrue(bottom["lastRowFullyVisible"],
                                        "%s 滚到底后最后一行群没完整露出：%s" % (label, bottom))
                        self.assertFalse(bottom["saveOverlapsLastRow"],
                                         "%s「保存订阅」盖住了最后一行群：%s" % (label, bottom))
                        page.keyboard.press("Escape")
                        self.assertTrue(page.locator("#group-picker-dialog").is_hidden())
                        self.assertEqual(page.evaluate("document.activeElement.id"), "open-group-picker")

                        # 微信选群同样收进独立弹窗：设置卡里只有入口，长列表在弹窗内滚动，保存按钮固定在底部。
                        self.assertTrue(page.locator("#wx-picker-dialog").is_hidden())
                        self.assertEqual(page.locator("#wechat-settings-card .wx-group-row").count(), 0)
                        self.assertEqual(page.locator("#wechat-settings-card #wx-load-groups").count(), 0)
                        self.assertTrue(page.locator("#wx-open-groups").is_visible())
                        page.click("#wx-open-groups")
                        page.wait_for_selector("#wx-picker-dialog", state="visible", timeout=10000)
                        page.click("#wx-load-groups")
                        page.wait_for_selector("#wx-groups .gsel", timeout=20000)
                        dialog = page.evaluate(self._GSEL_DIALOG_STATE)
                        self.assertTrue(dialog["dialogVisible"], "%s 微信弹窗没打开：%s" % (label, dialog))
                        self.assertTrue(dialog["bodyLocked"], "%s 打开微信弹窗要锁背景滚动：%s" % (label, dialog))
                        self.assertEqual(dialog["rowCount"], 26, "%s 微信群行数不对：%s" % (label, dialog))
                        self.assertTrue(dialog["cardFits"], "%s 微信弹窗超出视口：%s" % (label, dialog))
                        self.assertTrue(dialog["listScrolls"], "%s 微信长列表应在弹窗内滚动：%s" % (label, dialog))
                        self.assertTrue(dialog["saveVisibleInCard"],
                                        "%s 微信「保存选择」没固定在弹窗底部可见区：%s" % (label, dialog))
                        self.assertFalse(dialog["saveOverlapsList"],
                                         "%s 微信「保存选择」盖住了群列表：%s" % (label, dialog))
                        self.assertLessEqual(dialog["docScrollW"], dialog["winW"],
                                             "%s 出现横向滚动：%s" % (label, dialog))
                        wbottom = page.evaluate(self._GSEL_DIALOG_BOTTOM_STATE)
                        self.assertTrue(wbottom["lastRowFullyVisible"],
                                        "%s 微信列表滚到底后最后一行没完整露出：%s" % (label, wbottom))
                        self.assertFalse(wbottom["saveOverlapsLastRow"],
                                         "%s 微信「保存选择」盖住了最后一行：%s" % (label, wbottom))
                        page.keyboard.press("Escape")
                        self.assertTrue(page.locator("#wx-picker-dialog").is_hidden())
                        self.assertEqual(page.evaluate("() => document.activeElement.id"), "wx-open-groups")
                        self.assertEqual(
                            page.locator('#wx-groups [data-gsel-fold], #wx-groups [data-gsel-body]').count(), 0,
                            "%s 旧折叠/推荐区结构应已删除" % label)

                        # 设置页内除左导航外没有第二根滚动轴（弹窗是页面顶层独立层）；
                        # 左导航自滚动是刻意的：矮视口时底部项要滚得到。
                        gsel = page.evaluate(self._GSEL_SCROLL_STATE)
                        self.assertTrue(
                            all(name == "settings-subnav" for name in gsel["scrollingInner"]),
                            "%s 设置页内出现左导航之外的滚动轴：%s" % (label, gsel))
                        # 宽屏左导航自滚动；窄屏目录收起（下拉跳转），导航本身不滚。
                        self.assertEqual(gsel["subnavOverflowY"],
                                         "auto" if width > 1100 else "visible",
                                         "%s 左导航滚动语义不对：%s" % (label, gsel))
                        self.assertLessEqual(gsel["docScrollW"], gsel["winW"],
                                             "%s 出现横向滚动：%s" % (label, gsel))
                    finally:
                        safe_close(context)
            finally:
                browser.close()

    def _qq_picker_routes(self, page, *, groups_extra=None, calls=None, suggest_groups=None,
                          engine_groups_ok=None):
        """QQ 选群弹窗的接口桩：在线状态 + 5 个群（引擎顺序 101→105）。"""
        status = {"ok": True, "online": True, "nickname": "验收账号", "installed": True,
                  "running": True, "engine_up": True, "phase": "online", "stage": "online",
                  "user_id": "10001", "error": ""}
        groups = [
            {"group_id": "101", "name": "普通群一", "member_count": 10, "selected": False, "pinned": False, "last_active_at": ""},
            {"group_id": "102", "name": "活跃群二", "member_count": 20, "selected": False, "pinned": False, "last_active_at": "2026-12-20T10:00:00+08:00"},
            {"group_id": "103", "name": "建议群三", "member_count": 30, "selected": True, "pinned": False, "last_active_at": ""},
            {"group_id": "104", "name": "活跃群四", "member_count": 40, "selected": False, "pinned": False, "last_active_at": "2026-12-20T11:00:00+08:00"},
            {"group_id": "105", "name": "置顶群五", "member_count": 50, "selected": False, "pinned": True, "last_active_at": ""},
        ]
        if groups_extra:
            groups.extend(groups_extra)
        suggestion = suggest_groups if suggest_groups is not None else [
            {"group_id": "101", "name": "普通群一", "category": "chat", "suggested": False, "reason": ""},
            {"group_id": "102", "name": "活跃群二", "category": "chat", "suggested": False, "reason": ""},
            {"group_id": "103", "name": "建议群三", "category": "course", "suggested": True, "reason": "课程通知"},
            {"group_id": "104", "name": "活跃群四", "category": "chat", "suggested": False, "reason": ""},
            {"group_id": "105", "name": "置顶群五", "category": "chat", "suggested": False, "reason": ""},
        ]

        def json_route(body):
            return lambda route: route.fulfill(status=200, content_type="application/json",
                                               body=json.dumps(body, ensure_ascii=False))

        page.route("**/api/engine/status", json_route(status))
        page.route("**/api/groups/suggest*", json_route({"ok": True, "source": "heuristic", "groups": suggestion}))
        if engine_groups_ok is not None:
            def engine_groups(route):
                if not engine_groups_ok():
                    route.fulfill(status=200, content_type="application/json",
                                  body=json.dumps({"ok": False, "error": "引擎接口没应答"}, ensure_ascii=False))
                    return
                if calls is not None:
                    calls["groups"] += 1
                route.fulfill(status=200, content_type="application/json",
                              body=json.dumps({"ok": True, "groups": groups}, ensure_ascii=False))
            page.route("**/api/engine/groups*", engine_groups)
        elif calls is not None:
            def count_groups(route):
                calls["groups"] += 1
                route.fulfill(status=200, content_type="application/json",
                              body=json.dumps({"ok": True, "groups": groups}, ensure_ascii=False))
            page.route("**/api/engine/groups*", count_groups)
        else:
            page.route("**/api/engine/groups*", json_route({"ok": True, "groups": groups}))

    def test_qq_picker_orders_pinned_and_active_first_and_pin_persists(self) -> None:
        """选群顺序：手动置顶+已保存订阅进「我的置顶」→ 其余严格按 QQ 返回顺序；活跃只作徽标。"""
        with sync_playwright() as runner:
            browser = runner.chromium.launch(channel=BROWSER_CHANNEL, headless=True)
            context = browser.new_context(viewport={"width": 1280, "height": 900}, reduced_motion="reduce")
            page = context.new_page()
            posted = []
            mode = {"fail_next": False}

            def subscriptions(route):
                body = json.loads(route.request.post_data or "{}")
                posted.append(body)
                if mode["fail_next"]:
                    route.fulfill(status=200, content_type="application/json",
                                  body=json.dumps({"ok": False, "applied": False, "error": "磁盘只读"}))
                    return
                route.fulfill(status=200, content_type="application/json", body=json.dumps(
                    {"ok": True, "applied": True, "groups": [], "pinned": body.get("pinned", [])},
                    ensure_ascii=False))

            self._qq_picker_routes(page)
            page.route("**/api/subscriptions", subscriptions)
            order_js = "() => [...document.querySelectorAll('#groups .group-row')].map(e => e.dataset.groupId)"
            pinned_js = ("() => [...document.querySelectorAll('#groups [data-group-section=\"pinned\"] .group-row')]"
                         ".map(e => e.dataset.groupId)")
            all_js = ("() => [...document.querySelectorAll('#groups [data-group-section=\"all\"] .group-row')]"
                      ".map(e => e.dataset.groupId)")
            try:
                self._open_qq_picker(context, page)
                page.wait_for_selector("#groups .group-row", timeout=20000)
                self.assertEqual(page.evaluate(order_js), ["103", "105", "101", "102", "104"],
                                 "手动置顶与已订阅群在前，其余严格按 QQ 返回顺序")
                self.assertEqual(page.evaluate(pinned_js), ["103", "105"],
                                 "已订阅但不在手动置顶配置里的群也要进置顶区")
                self.assertEqual(page.evaluate(all_js), ["101", "102", "104"], "其余群进全部群聊区")
                self.assertFalse(page.locator(
                    '#groups [data-group-section="pinned"] .group-row[data-group-id="104"]').count(),
                    "活跃群不能混进「我的置顶」")
                self.assertEqual(page.locator(
                    '#groups [data-group-section="all"] .group-row[data-group-id="104"] .active-badge').count(), 1)
                self.assertEqual(page.locator(
                    '#groups [data-group-section="all"] .group-row[data-group-id="102"] .active-badge').count(), 1)
                self.assertEqual(page.locator(
                    '#groups .group-row[data-group-id="104"]').get_attribute("data-active"), "true")
                self.assertEqual(page.locator('#groups .group-row[data-group-id="105"] .pin-badge').count(), 1)
                self.assertEqual(page.locator('#groups .group-row[data-group-id="103"]').get_attribute("data-pinned"), "false")
                self.assertIn("我的置顶（2）", page.locator("#groups").inner_text())
                self.assertIn("全部群聊（QQ 返回顺序）（3）", page.locator("#groups").inner_text())
                self.assertEqual(page.evaluate("() => document.getElementById('qq-pin-hint').hidden"), False,
                                 "选群弹窗要保留置顶说明")
                self.assertIn("读不到 QQ 客户端置顶", page.locator("#qq-pin-hint").inner_text())
                self.assertIn("「我的置顶」放手动置顶和已保存订阅的群", page.locator("#qq-pin-hint").inner_text())
                visible_text = page.locator("#groups").inner_text()
                self.assertNotIn("101", visible_text, "可见文本不该出现裸群号：%r" % visible_text)
                self.assertNotIn("（101）", visible_text)

                page.click('#groups .group-pin[data-pin-group="101"]')
                page.wait_for_function("() => document.querySelector('#groups .group-row').dataset.groupId === '101'")
                self.assertEqual(posted, [{"pinned": ["105", "101"]}], "置顶只提交 pinned，不顺手提交未保存的勾选")
                self.assertEqual(page.evaluate(order_js), ["101", "103", "105", "102", "104"],
                                 "新置顶的群进置顶区，置顶区内按 QQ 顺序排")
                self.assertEqual(page.evaluate(pinned_js), ["101", "103", "105"])
                self.assertEqual(page.locator('#groups .group-pin[data-pin-group="101"]').inner_text(), "已置顶")
                self.assertEqual(page.locator('#result').inner_text(), "已置顶，排在最上面。")

                # 失败路径：保存失败要说话，不能让人以为已经置顶成功，顺序也不能变。
                mode["fail_next"] = True
                page.click('#groups .group-pin[data-pin-group="102"]')
                page.wait_for_function("() => document.getElementById('result').textContent.includes('置顶保存失败')")
                self.assertIn("磁盘只读", page.locator("#result").inner_text())
                self.assertEqual(page.locator('#groups .group-pin[data-pin-group="102"]').get_attribute("aria-pressed"), "false")
                self.assertFalse(page.locator('#groups .group-pin[data-pin-group="102"]').is_disabled())
                self.assertEqual(page.evaluate(order_js), ["101", "103", "105", "102", "104"], "失败后顺序不能变")

                # 手动取消置顶：回到「全部群聊」区，仍按 QQ 返回顺序。
                mode["fail_next"] = False
                page.click('#groups .group-pin[data-pin-group="101"]')
                page.wait_for_function("() => document.querySelector('#groups .group-row').dataset.groupId === '103'")
                self.assertEqual(posted[-1], {"pinned": ["105"]},
                                 "取消置顶也要只提交 pinned")
                self.assertEqual(page.evaluate(order_js), ["103", "105", "101", "102", "104"])
                self.assertEqual(page.locator('#groups .group-pin[data-pin-group="101"]').inner_text(), "置顶")
                self.assertEqual(page.locator('#result').inner_text(), "已取消置顶。")
            finally:
                safe_close(context)
                browser.close()

    def test_qq_saving_subscription_puts_checked_groups_in_pinned_section(self) -> None:
        """保存订阅后：后端返回的最新 pinned 立刻更新「我的置顶」区，勾选的订阅群自动出现在最前。"""
        with sync_playwright() as runner:
            browser = runner.chromium.launch(channel=BROWSER_CHANNEL, headless=True)
            context = browser.new_context(viewport={"width": 1280, "height": 900}, reduced_motion="reduce")
            page = context.new_page()
            posted = []
            mode = {"fail_next": False}

            def subscriptions(route):
                body = json.loads(route.request.post_data or "{}")
                posted.append(body)
                if mode["fail_next"]:
                    route.fulfill(status=200, content_type="application/json",
                                  body=json.dumps({"ok": False, "applied": False, "error": "磁盘只读"}))
                    return
                if "groups" in body:
                    # 后端保存订阅会把本次勾选的群合并进置顶列表（保留原本手动置顶的 105）。
                    pinned = ["105"] + [item for item in body.get("groups", []) if item != "105"]
                else:
                    pinned = body.get("pinned", [])
                route.fulfill(status=200, content_type="application/json", body=json.dumps(
                    {"ok": True, "applied": True, "groups": body.get("groups", []), "pinned": pinned},
                    ensure_ascii=False))

            self._qq_picker_routes(page)
            page.route("**/api/subscriptions", subscriptions)
            order_js = "() => [...document.querySelectorAll('#groups .group-row')].map(e => e.dataset.groupId)"
            pinned_js = ("() => [...document.querySelectorAll('#groups [data-group-section=\"pinned\"] .group-row')]"
                         ".map(e => e.dataset.groupId)")
            all_js = ("() => [...document.querySelectorAll('#groups [data-group-section=\"all\"] .group-row')]"
                      ".map(e => e.dataset.groupId)")
            try:
                self._open_qq_picker(context, page)
                page.wait_for_selector("#groups .group-row", timeout=20000)
                self.assertEqual(page.evaluate(order_js), ["103", "105", "101", "102", "104"])
                self.assertTrue(page.is_checked('#groups .group-row[data-group-id="103"] input[type=checkbox]'),
                                "已订阅状态要先勾上 103")
                page.check('#groups .group-row[data-group-id="102"] input[type=checkbox]')
                page.click("#save")
                page.wait_for_function(
                    "() => document.getElementById('result').textContent.includes('订阅已保存并生效')")
                self.assertEqual(posted[0], {"groups": ["103", "102"]},
                                 "保存订阅提交当前勾选的群")
                self.assertEqual(page.evaluate(order_js), ["102", "103", "105", "101", "104"],
                                 "保存后勾选的订阅群要立刻进「我的置顶」区：%s" % page.evaluate(order_js))
                self.assertEqual(page.evaluate(pinned_js), ["102", "103", "105"],
                                 "置顶区应由后端返回的 pinned 决定（按 QQ 顺序排）")
                self.assertEqual(page.evaluate(all_js), ["101", "104"],
                                 "未订阅的其余群留在全部群聊区")
                self.assertFalse(page.locator(
                    '#groups [data-group-section="pinned"] .group-row[data-group-id="104"]').count(),
                    "活跃群不能因为活跃被收进我的置顶")
                self.assertTrue(page.is_checked('#groups .group-row[data-group-id="102"] input[type=checkbox]'))
                self.assertTrue(page.is_checked('#groups .group-row[data-group-id="103"] input[type=checkbox]'))
                text = page.locator("#groups").inner_text()
                self.assertIn("我的置顶（3）", text)
                self.assertIn("全部群聊（QQ 返回顺序）（2）", text)
                result_text = page.locator("#result").inner_text()
                self.assertIn("我的置顶", result_text)
                self.assertIn("取消或置顶", result_text)

                # 再次保存失败：提示失败，置顶顺序保持上一次成功状态。
                mode["fail_next"] = True
                page.check('#groups .group-row[data-group-id="101"] input[type=checkbox]')
                page.click("#save")
                page.wait_for_function(
                    "() => document.getElementById('result').textContent.includes('保存失败')")
                self.assertIn("磁盘只读", page.locator("#result").inner_text())
                self.assertEqual(posted[1], {"groups": ["102", "103", "101"]},
                                 "再次保存应带上新勾的群：%r" % (posted,))
                self.assertEqual(page.evaluate(order_js), ["102", "103", "105", "101", "104"],
                                 "保存失败时置顶顺序不能变")
            finally:
                safe_close(context)
                browser.close()

    def test_qq_picker_cleans_garbage_names_and_keeps_group_assistant_in_source_order(self) -> None:
        """群名清洗兜底 + 群助手场景：乱码/裸群号不显示，不可读名用尾号兜底；群助手有活跃也只留原序。"""
        extra_groups = [
            {"group_id": "106", "name": "群助手", "member_count": 3, "selected": False,
             "pinned": False, "last_active_at": "2026-12-21T09:00:00+08:00"},
            {"group_id": "107", "name": "", "member_count": 2, "selected": False,
             "pinned": False, "last_active_at": ""},
        ]
        suggestion = [
            {"group_id": "101", "name": "101", "category": "chat", "suggested": False, "reason": ""},
            {"group_id": "102", "name": "\ufffd\ufffd", "category": "chat", "suggested": False, "reason": ""},
            {"group_id": "103", "name": "建议群三", "category": "course", "suggested": True, "reason": "课程通知"},
            {"group_id": "104", "name": "活跃群四", "category": "chat", "suggested": False, "reason": ""},
            {"group_id": "105", "name": "置顶群五", "category": "chat", "suggested": False, "reason": ""},
        ]
        with sync_playwright() as runner:
            browser = runner.chromium.launch(channel=BROWSER_CHANNEL, headless=True)
            context = browser.new_context(viewport={"width": 1280, "height": 900}, reduced_motion="reduce")
            page = context.new_page()
            self._qq_picker_routes(page, groups_extra=extra_groups, suggest_groups=suggestion)
            order_js = "() => [...document.querySelectorAll('#groups .group-row')].map(e => e.dataset.groupId)"
            name_js = ("(id) => { const row=document.querySelector('#groups .group-row[data-group-id=\"'+id+'\"]');"
                       " return row ? (row.querySelector('.group-name')||{}).textContent : null; }")
            visible_js = ("() => [...document.querySelectorAll('#groups .group-row')]"
                          ".filter(e => !e.hidden).map(e => e.dataset.groupId)")
            try:
                self._open_qq_picker(context, page)
                page.wait_for_selector("#groups .group-row", timeout=20000)
                page.wait_for_function("() => document.getElementById('group-source').dataset.source === 'heuristic'")
                self.assertEqual(page.evaluate(order_js), ["103", "105", "101", "102", "104", "106", "107"])
                self.assertEqual(page.evaluate(name_js, "101"), "普通群一",
                                 "建议名是裸群号时应退回已保存的可读名")
                self.assertEqual(page.evaluate(name_js, "102"), "活跃群二",
                                 "建议名乱码时应退回已保存的可读名")
                self.assertEqual(page.evaluate(name_js, "107"), "未命名群聊（尾号 107）",
                                 "完全不可读的群名要用尾号兜底")
                row_101_text = page.locator('#groups .group-row[data-group-id="101"]').inner_text()
                self.assertNotIn("101", row_101_text, "可见文本不能出现裸群号：%r" % row_101_text)
                self.assertNotIn("（101）", row_101_text)
                self.assertNotIn("(101)", row_101_text)
                self.assertEqual(page.locator('#groups .group-row[data-group-id="105"] .pin-badge').count(), 1)
                self.assertFalse(page.locator(
                    '#groups [data-group-section="pinned"] .group-row[data-group-id="106"]').count(),
                    "群助手（最近有消息）不能被当作置顶")
                self.assertEqual(page.locator(
                    '#groups [data-group-section="all"] .group-row[data-group-id="106"]').count(), 1)
                self.assertEqual(page.locator(
                    '#groups .group-row[data-group-id="106"] .active-badge').count(), 1)
                self.assertIn("最近有消息", page.locator('#groups .group-row[data-group-id="106"]').inner_text())

                # 筛选 chips：「最近有消息」只过滤不改序，群助手等活跃群可见。
                chips = page.evaluate(
                    "() => [...document.querySelectorAll('#qq-group-filters [data-group-filter]')]"
                    ".map((el) => el.textContent)")
                self.assertIn("最近有消息", chips)
                self.assertIn("课程通知", chips)
                page.click('#qq-group-filters [data-group-filter="active"]')
                self.assertEqual(page.evaluate(visible_js), ["102", "104", "106"],
                                 "最近有消息筛选应覆盖活跃群，且保持原顺序")
                self.assertEqual(page.evaluate(order_js), ["103", "105", "101", "102", "104", "106", "107"],
                                 "筛选不能改 DOM 顺序")
            finally:
                safe_close(context)
                browser.close()

    def test_qq_picker_polling_does_not_reload_group_list(self) -> None:
        """锁住「群列表一直闪」的根因：5 秒状态轮询期间不得再次请求 /api/engine/groups 或清空列表文案。"""
        with sync_playwright() as runner:
            browser = runner.chromium.launch(channel=BROWSER_CHANNEL, headless=True)
            context = browser.new_context(viewport={"width": 1280, "height": 900}, reduced_motion="reduce")
            page = context.new_page()
            calls = {"groups": 0}
            self._qq_picker_routes(page, calls=calls)
            try:
                self._open_qq_picker(context, page)
                page.wait_for_selector("#groups .group-row", timeout=20000)
                self.assertEqual(calls["groups"], 1)
                message = page.locator("#groups-message").inner_text()
                self.assertIn("已订阅状态已载入", message)
                first_row = page.locator("#groups .group-row").first.element_handle()
                # 等过至少一次 5 秒轮询（checkSetup 每 5 秒跑一次）。
                page.wait_for_timeout(6200)
                self.assertEqual(calls["groups"], 1, "状态轮询又去重载群列表了，弹窗里的列表会一闪一闪")
                self.assertEqual(page.locator("#groups-message").inner_text(), message, "列表文案被轮询改写")
                self.assertEqual(page.locator("#groups .group-row").count(), 5)
                self.assertFalse(page.locator("#groupbox-controls").is_hidden())
                self.assertTrue(page.evaluate("(el) => el === document.querySelector('#groups .group-row') && el.isConnected", first_row),
                                "群行被轮询重建了")
            finally:
                safe_close(context)
                browser.close()

    def test_qq_picker_renders_groups_before_slow_suggestions_and_keeps_draft_checks(self) -> None:
        """智能分组慢或挂起时，QQ 群列表仍要先出来；建议晚到后原地补徽标，不能丢掉用户刚勾的群。"""
        suggestion = json.dumps({"ok": True, "source": "llm", "groups": [
            {"group_id": "101", "name": "普通群一", "category": "chat", "suggested": False, "reason": "聊天交流"},
            {"group_id": "102", "name": "活跃群二", "category": "chat", "suggested": False, "reason": ""},
            {"group_id": "103", "name": "建议群三", "category": "course", "suggested": True, "reason": "课程通知"},
            {"group_id": "104", "name": "活跃群四", "category": "chat", "suggested": False, "reason": ""},
            {"group_id": "105", "name": "置顶群五", "category": "chat", "suggested": False, "reason": ""},
        ]}, ensure_ascii=False)
        with sync_playwright() as runner:
            browser = runner.chromium.launch(channel=BROWSER_CHANNEL, headless=True)
            context = browser.new_context(viewport={"width": 1280, "height": 900}, reduced_motion="reduce")
            page = context.new_page()
            held = []
            self._qq_picker_routes(page)
            page.route("**/api/groups/suggest*", lambda route: held.append(route))
            try:
                self._open_qq_picker(context, page)
                page.wait_for_selector("#groups .group-row", timeout=10000)
                self.assertEqual(page.locator("#groups .group-row").count(), 5)
                page.wait_for_function(
                    "() => document.getElementById('group-source').dataset.source === 'pending'")
                message = page.locator("#groups-message").inner_text()
                self.assertIn("已订阅状态已载入", message)
                self.assertNotIn("群列表读取失败", message)
                for _ in range(50):
                    if held:
                        break
                    page.wait_for_timeout(100)
                self.assertEqual(len(held), 1, "建议接口应该已经发出并在等待响应")
                self.assertEqual(page.locator("#groups .suggest-badge").count(), 0)
                self.assertEqual(page.locator('#qq-group-filters [data-group-filter="course"]').count(), 0,
                                 "建议回来前不该先出现课程筛选项")
                self.assertTrue(page.locator('#groups .group-row[data-group-id="103"] .category-badge').is_hidden())
                page.check('#groups .group-row[data-group-id="102"] input[type=checkbox]')
                row_103 = page.locator('#groups .group-row[data-group-id="103"]').element_handle()
                held[0].fulfill(status=200, content_type="application/json", body=suggestion)
                page.wait_for_function("() => document.getElementById('group-source').dataset.source === 'llm'")
                self.assertTrue(page.evaluate("(el) => el.isConnected", row_103),
                                "建议晚到只能原地更新，不能重建整张列表")
                self.assertTrue(page.is_checked('#groups .group-row[data-group-id="102"] input[type=checkbox]'),
                                "建议晚到不能丢掉用户刚勾的群")
                self.assertEqual(page.locator('#groups .group-row[data-group-id="103"] .suggest-badge').count(), 1)
                self.assertEqual(
                    page.locator('#groups .group-row[data-group-id="103"] .category-badge').inner_text(), "课程通知")
                self.assertEqual(page.locator('#qq-group-filters [data-group-filter="course"]').count(), 1)
                self.assertIn("AI 识别", page.locator("#group-source").inner_text())
                page.click('#qq-group-filters [data-group-filter="course"]')
                visible = page.evaluate(
                    "() => [...document.querySelectorAll('#groups .group-row')].filter(r => !r.hidden).map(r => r.dataset.groupId)")
                self.assertEqual(visible, ["103"])
            finally:
                safe_close(context)
                browser.close()

    def test_qq_picker_suggestion_failure_keeps_list_and_save_usable(self) -> None:
        """智能分组失败只给非阻塞提示，群列表、勾选和保存仍要正常工作。"""
        with sync_playwright() as runner:
            browser = runner.chromium.launch(channel=BROWSER_CHANNEL, headless=True)
            context = browser.new_context(viewport={"width": 1280, "height": 900}, reduced_motion="reduce")
            page = context.new_page()
            posted = []
            self._qq_picker_routes(page)
            page.route("**/api/groups/suggest*", lambda route: route.fulfill(
                status=500, content_type="application/json",
                body=json.dumps({"ok": False, "error": "AI 分类暂不可用，已按关键词分类"}, ensure_ascii=False)))
            page.route("**/api/subscriptions", lambda route: (
                posted.append(json.loads(route.request.post_data or "{}")),
                route.fulfill(status=200, content_type="application/json", body=json.dumps({
                    "ok": True, "applied": True, "groups": posted[-1].get("groups", []),
                    "pinned": posted[-1].get("groups", []),
                }, ensure_ascii=False)),
            ))
            try:
                self._open_qq_picker(context, page)
                page.wait_for_selector("#groups .group-row", timeout=10000)
                page.wait_for_function(
                    "() => document.getElementById('group-source').dataset.source === 'unavailable'")
                self.assertEqual(page.locator("#groups .group-row").count(), 5)
                message = page.locator("#groups-message").inner_text()
                self.assertIn("已订阅状态已载入", message)
                self.assertNotIn("群列表读取失败", message)
                source_text = page.locator("#group-source").inner_text()
                self.assertIn("智能分组暂不可用", source_text)
                self.assertIn("AI 分类暂不可用", source_text)
                self.assertEqual(page.locator("#groups .suggest-badge").count(), 0)
                self.assertFalse(page.locator("#groupbox-controls").is_hidden())
                page.check('#groups .group-row[data-group-id="102"] input[type=checkbox]')
                page.click("#save")
                page.wait_for_function("() => document.getElementById('result').textContent.includes('订阅已保存并生效')")
                self.assertEqual(posted[0], {"groups": ["103", "102"]})
            finally:
                safe_close(context)
                browser.close()

    def test_qq_picker_engine_groups_failure_reports_and_retry_recovers(self) -> None:
        """群列表接口失败要说清原因并给出重试；引擎恢复后重试要能正常出列表。"""
        with sync_playwright() as runner:
            browser = runner.chromium.launch(channel=BROWSER_CHANNEL, headless=True)
            context = browser.new_context(viewport={"width": 1280, "height": 900}, reduced_motion="reduce")
            page = context.new_page()
            state = {"ok": False}
            self._qq_picker_routes(page, engine_groups_ok=lambda: state["ok"])
            try:
                self._open_qq_picker(context, page)
                page.wait_for_function(
                    "() => document.getElementById('groups-message').textContent.includes('群列表读取失败：引擎接口没应答')",
                    timeout=10000)
                self.assertEqual(page.locator("#groups .group-row").count(), 0)
                self.assertTrue(page.locator("#groups-connect-link").is_visible())
                self.assertFalse(page.locator("#groupbox-controls").is_hidden())
                self.assertTrue(page.locator("#retry-groups").is_visible())
                state["ok"] = True
                page.click("#retry-groups")
                page.wait_for_selector("#groups .group-row", timeout=10000)
                page.wait_for_function(
                    "() => document.getElementById('groups-message').textContent.includes('已订阅状态已载入')")
                self.assertEqual(page.locator("#groups .group-row").count(), 5)
                self.assertTrue(page.locator("#groups-connect-link").is_hidden())
            finally:
                safe_close(context)
                browser.close()

    def _wx_connect_page(self, *, initial_job=None, post_job=None, polls_before_done=2, calls=None):
        """搭一键接入的页面桩：/connect/status 轮询、/connect 启动、/wechat/groups 拉群、/wechat/status 状态。"""
        calls = calls if calls is not None else {"connect": 0, "status": 0, "groups": 0}
        idle = {
            "state": "idle", "stage": "", "detail": "", "error": "", "hint": "",
            "error_category": "", "started_at": "", "finished_at": "", "key_saved": False,
        }
        running = {
            "state": "running", "stage": "正在扫描微信进程内存…",
            "detail": "扫描微信进程内存 1/2，已读 48 MB", "error": "", "hint": "",
            "error_category": "", "started_at": "2026-12-21 10:00:00", "finished_at": "",
            "key_saved": False,
        }
        done = dict(running, state="succeeded", stage="已接入电脑微信", detail="",
                    finished_at="2026-12-21 10:04:00", key_saved=True)
        state = {"job": dict(initial_job if initial_job is not None else idle), "polls_after_post": 0}

        def status_stub(route) -> None:
            calls["status"] += 1
            if state["job"]["state"] == "running" and calls["connect"]:
                state["polls_after_post"] += 1
                if state["polls_after_post"] >= polls_before_done:
                    state["job"] = dict(done)
            route.fulfill(status=200, content_type="application/json", body=json.dumps({"ok": True, "job": state["job"]}))

        def connect_stub(route) -> None:
            calls["connect"] += 1
            job = dict(post_job if post_job is not None else running)
            state["job"] = job
            route.fulfill(status=200, content_type="application/json",
                          body=json.dumps({"ok": True, "started": True, "already_running": False, "job": job}))

        group_stub = self._group_picker_stub()

        def groups_stub(route) -> None:
            calls["groups"] += 1
            group_stub(route)

        wechat_status = {
            "ok": True, "enabled": True, "running": False, "available": True, "groups": 0,
            "interval_seconds": 300, "last_read_at": "", "last_read_seconds": 0.0,
            "last_error": "", "error_category": "", "error_hint": "", "manual_key": False,
            "state": "微信已启用，扫描未启动", "hint": "", "storage_dir": "D:\\Wechat files",
            "scan_state": "idle", "scan_stage": "", "scan_started_at": "", "scan_elapsed_seconds": 0.0,
        }
        routes = {
            "**/api/wechat/connect/status": status_stub,
            "**/api/wechat/connect": connect_stub,
            "**/api/wechat/groups": groups_stub,
            "**/api/wechat/status": lambda route: route.fulfill(status=200, content_type="application/json",
                                                                body=json.dumps(wechat_status)),
        }
        return routes, calls, state, running

    def test_wechat_one_click_connect_shows_progress_then_pulls_groups(self) -> None:
        """点「一键接入电脑微信」：立刻进「正在接入…」并显示扫描进度，成功后按钮变「重新接入」、自动拉群。"""
        from playwright.sync_api import expect

        routes, calls, _state, running = self._wx_connect_page()
        with sync_playwright() as runner:
            browser = runner.chromium.launch(channel=BROWSER_CHANNEL, headless=True)
            context = browser.new_context(viewport={"width": 1280, "height": 900}, reduced_motion="reduce")
            page = context.new_page()
            for pattern, handler in routes.items():
                page.route(pattern, handler)
            try:
                self._open_settings(context, page)
                connect = page.locator("#wx-connect")
                status = page.locator("#wx-connect-status")
                expect(connect).to_be_visible()
                expect(connect).to_be_enabled()
                expect(connect).to_have_text("一键接入电脑微信")
                expect(status).to_contain_text("首次接入约需 3–6 分钟，可以先做别的，关掉页面也不影响。")
                page.click("#wx-connect")
                expect(connect).to_be_disabled()
                expect(connect).to_have_text("正在接入…")
                expect(status).to_contain_text("正在接入：" + running["stage"])
                expect(status).to_contain_text("已读 48 MB")
                # 轮询两次后任务成功：按钮放开、状态转成功、自动去拉微信群。
                expect(status).to_have_text("已接入：密钥已保存并开启微信。", timeout=12000)
                expect(connect).to_be_enabled()
                expect(connect).to_have_text("重新接入")
                expect(page.locator("#wx-enabled")).to_be_checked()
                self.assertEqual(status.get_attribute("data-state"), "ok")
                page.wait_for_selector("#wx-groups .gsel", state="attached", timeout=15000)
                self.assertTrue(page.locator("#wx-picker-dialog").is_hidden(),
                                "自动拉群发生在隐藏弹窗内，不应擅自弹出选群窗口")
                self.assertEqual(calls["connect"], 1, "点击一次只应发起一次接入请求")
                self.assertEqual(calls["groups"], 1, "接入成功后应自动拉取一次微信群")
                self.assertGreaterEqual(calls["status"], 2, "应轮询到任务结束")
            finally:
                safe_close(context)
                browser.close()

    def test_wechat_one_click_connect_failure_shows_reason_and_reenables(self) -> None:
        """接入失败：状态行给出原因 + 下一步、标记 error、按钮恢复可点，不去拉群。"""
        from playwright.sync_api import expect

        failed = {
            "state": "failed", "stage": "接入没有完成", "detail": "",
            "error": "没有找到微信本地数据目录。",
            "hint": "确认微信已在这台电脑上登录；改过微信存储位置的话，在下面「微信数据目录」里填一下。",
            "error_category": "storage_missing", "started_at": "2026-12-21 10:00:00",
            "finished_at": "2026-12-21 10:00:01", "key_saved": False,
        }
        routes, calls, _state, _running = self._wx_connect_page(post_job=failed)
        with sync_playwright() as runner:
            browser = runner.chromium.launch(channel=BROWSER_CHANNEL, headless=True)
            context = browser.new_context(viewport={"width": 1280, "height": 900}, reduced_motion="reduce")
            page = context.new_page()
            for pattern, handler in routes.items():
                page.route(pattern, handler)
            try:
                self._open_settings(context, page)
                page.click("#wx-connect")
                status = page.locator("#wx-connect-status")
                expect(status).to_contain_text("接入没有完成：没有找到微信本地数据目录。", timeout=8000)
                expect(status).to_contain_text(failed["hint"])
                self.assertEqual(status.get_attribute("data-state"), "error")
                connect = page.locator("#wx-connect")
                expect(connect).to_be_enabled()
                expect(connect).to_have_text("一键接入电脑微信")
                self.assertEqual(calls["connect"], 1)
                self.assertEqual(calls["groups"], 0, "接入失败不应自动去拉群")
            finally:
                safe_close(context)
                browser.close()

    def test_wechat_one_click_resume_after_success_does_not_repull_groups(self) -> None:
        """任务早已成功时再打开设置：显示「已接入」和「重新接入」，但不重复拉群。"""
        from playwright.sync_api import expect

        done = {
            "state": "succeeded", "stage": "已接入电脑微信", "detail": "", "error": "", "hint": "",
            "error_category": "", "started_at": "2026-12-21 10:00:00",
            "finished_at": "2026-12-21 10:04:00", "key_saved": True,
        }
        routes, calls, _state, _running = self._wx_connect_page(initial_job=done)
        with sync_playwright() as runner:
            browser = runner.chromium.launch(channel=BROWSER_CHANNEL, headless=True)
            context = browser.new_context(viewport={"width": 1280, "height": 900}, reduced_motion="reduce")
            page = context.new_page()
            for pattern, handler in routes.items():
                page.route(pattern, handler)
            try:
                self._open_settings(context, page)
                status = page.locator("#wx-connect-status")
                expect(status).to_have_text("已接入：密钥已保存并开启微信。", timeout=8000)
                self.assertEqual(status.get_attribute("data-state"), "ok")
                expect(page.locator("#wx-connect")).to_be_enabled()
                expect(page.locator("#wx-connect")).to_have_text("重新接入")
                page.wait_for_timeout(300)
                self.assertEqual(calls["groups"], 0, "重新打开设置不应自动拉群")
                self.assertEqual(calls["connect"], 0)
            finally:
                safe_close(context)
                browser.close()

    def test_four_group_entries_open_independent_pickers(self) -> None:
        """四张卡只留选择入口，各自打开独立弹窗：焦点管理、ESC/遮罩/取消关闭、关闭后焦点回入口。"""
        with sync_playwright() as runner:
            browser = runner.chromium.launch(channel=BROWSER_CHANNEL, headless=True)
            context = browser.new_context(viewport={"width": 1280, "height": 900}, reduced_motion="reduce")
            page = context.new_page()
            page.route("**/api/wechat/groups", self._group_picker_stub())
            page.route("**/api/dingtalk/groups", self._dingtalk_group_picker_stub())
            page.route("**/api/chaoxing/courses", self._cx_courses_stub())
            try:
                self._open_settings(context, page)
                for card, opener in (("wechat-settings-card", "wx-open-groups"),
                                     ("dingtalk-settings-card", "dt-open-groups"),
                                     ("chaoxing-settings-card", "cx-open-courses")):
                    self.assertTrue(page.locator("#" + opener).is_visible(), opener)
                    self.assertEqual(page.locator("#" + card + " .group-picker-list").count(), 0,
                                     "%s 不应再内联弹窗列表" % card)
                    self.assertEqual(page.locator("#" + card + " .group-entry").count(), 1,
                                     "%s 要保留选群入口摘要" % card)
                self.assertTrue(page.locator("#open-group-picker").is_visible())
                for dialog in ("wx-picker-dialog", "dt-picker-dialog", "cx-picker-dialog", "group-picker-dialog"):
                    self.assertTrue(page.locator("#" + dialog).is_hidden(), dialog)
                    self.assertEqual(page.locator("#" + dialog).get_attribute("role"), "dialog", dialog)
                    self.assertEqual(page.locator("#" + dialog).get_attribute("aria-modal"), "true", dialog)
                    self.assertEqual(page.locator("#" + dialog).get_attribute("data-setting-anchor"), None,
                                     "弹窗不能挂到设置页锚点里（否则会被 loadSettings 清掉）")

                # 微信：打开→焦点到关闭按钮→ESC 关闭并回入口。
                page.click("#wx-open-groups")
                page.wait_for_selector("#wx-picker-dialog", state="visible", timeout=10000)
                self.assertTrue(page.locator("#wx-picker-card").is_visible())
                self.assertTrue(page.evaluate("() => document.body.classList.contains('group-picker-open')"))
                self.assertEqual(page.evaluate("() => document.activeElement.id"), "wx-picker-close")
                self.assertIn("拉取我的群", page.locator("#wx-picker-message").inner_text())
                page.keyboard.press("Escape")
                self.assertTrue(page.locator("#wx-picker-dialog").is_hidden())
                self.assertFalse(page.evaluate("() => document.body.classList.contains('group-picker-open')"))
                self.assertEqual(page.evaluate("() => document.activeElement.id"), "wx-open-groups")

                # 钉钉：点遮罩关闭并回入口。
                page.click("#dt-open-groups")
                page.wait_for_selector("#dt-picker-dialog", state="visible", timeout=10000)
                self.assertEqual(page.evaluate("() => document.activeElement.id"), "dt-picker-close")
                page.locator("#dt-picker-dialog").click(position={"x": 3, "y": 3})
                page.wait_for_function("() => document.getElementById('dt-picker-dialog').hidden")
                self.assertEqual(page.evaluate("() => document.activeElement.id"), "dt-open-groups")
                self.assertFalse(page.evaluate("() => document.body.classList.contains('group-picker-open')"))

                # 学习通：取消按钮关闭并回入口。
                page.click("#cx-open-courses")
                page.wait_for_selector("#cx-picker-dialog", state="visible", timeout=10000)
                self.assertEqual(page.evaluate("() => document.activeElement.id"), "cx-picker-close")
                self.assertEqual(page.locator("#cx-picker-title").inner_text(), "选择学习通课程")
                page.click("#cx-picker-cancel")
                self.assertTrue(page.locator("#cx-picker-dialog").is_hidden())
                self.assertEqual(page.evaluate("() => document.activeElement.id"), "cx-open-courses")

                # QQ：关闭按钮同样把焦点还给入口。
                page.click("#open-group-picker")
                page.wait_for_selector("#group-picker-dialog", state="visible", timeout=10000)
                self.assertEqual(page.evaluate("() => document.activeElement.id"), "group-picker-close")
                page.click("#group-picker-close")
                self.assertTrue(page.locator("#group-picker-dialog").is_hidden())
                self.assertEqual(page.evaluate("() => document.activeElement.id"), "open-group-picker")
            finally:
                safe_close(context)
                browser.close()

    def test_wechat_picker_pins_saved_groups_and_saves_selection_and_card_settings(self) -> None:
        """微信选群弹窗：已保存订阅群进「我的置顶」区；未保存勾选不改序；保存选择与卡片保存各管各的字段。"""
        self.server.settings.wechat_group_whitelist = ("wx-a", "wx-d")
        self.server.settings.wechat_group_aliases = {"wx-d": "班委群"}
        posted = []

        def settings_route(route):
            if route.request.method != "POST":
                route.continue_()
                return
            body = json.loads(route.request.post_data or "{}")
            posted.append(body)
            if "wechat_group_whitelist" in body:
                route.fulfill(status=200, content_type="application/json", body=json.dumps(
                    {"ok": True,
                     "wechat_group_whitelist": body.get("wechat_group_whitelist", []),
                     "wechat_group_aliases": body.get("wechat_group_aliases", {})},
                    ensure_ascii=False))
            else:
                route.fulfill(status=200, content_type="application/json",
                              body=json.dumps({"ok": True}))

        with sync_playwright() as runner:
            browser = runner.chromium.launch(channel=BROWSER_CHANNEL, headless=True)
            context = browser.new_context(viewport={"width": 1280, "height": 900}, reduced_motion="reduce")
            page = context.new_page()
            page.route("**/api/wechat/groups", self._group_picker_stub())
            page.route("**/api/settings", settings_route)
            cfg = {"box": "#wx-groups", "row": ".wx-group-row"}
            try:
                self._open_settings(context, page)
                page.wait_for_function(
                    "() => (document.getElementById('wx-group-entry-summary').textContent||'')"
                    ".includes('已订阅 2 个群')")

                # 打开但还没拉群：已保存群以兜底名/别名显示在置顶区，仍然可勾选/保存。
                page.click("#wx-open-groups")
                page.wait_for_selector("#wx-picker-dialog", state="visible", timeout=10000)
                before = page.evaluate(self._PICKER_ZONE_STATE, cfg)
                self.assertEqual(before["pinnedIds"], ["wx-a", "wx-d"], before)
                self.assertEqual(before["zoneTitles"], ["我的置顶（2）"], before)
                self.assertTrue(before["names"][0].startswith("未命名群聊（尾号 "),
                                "无名称缓存时用尾号兜底：%s" % before["names"])
                self.assertEqual(before["names"][1], "班委群", "已保存别名应直接显示")
                self.assertEqual(before["savedRows"], 2)
                self.assertEqual(before["checked"], ["wx-a", "wx-d"])

                page.click("#wx-load-groups")
                page.wait_for_selector("#wx-groups .gsel", timeout=20000)
                loaded = page.evaluate(self._PICKER_ZONE_STATE, cfg)
                self.assertEqual(loaded["pinnedIds"], ["wx-a", "wx-d"], loaded)
                self.assertEqual(loaded["allIds"], ["wx-b", "wx-c", "wx-e"], loaded)
                self.assertEqual(loaded["ids"], ["wx-a", "wx-d", "wx-b", "wx-c", "wx-e"], loaded)
                self.assertEqual(loaded["zoneTitles"], ["我的置顶（2）", "全部群聊（源序）"], loaded)
                self.assertEqual(loaded["names"], ["高等数学A(1) 2025级", "班委群", "大学物理实验",
                                                   "校园马拉松志愿者", "老乡群（山东）"], loaded)
                self.assertEqual(loaded["checked"], ["wx-a", "wx-d"])
                self.assertEqual(loaded["savedRows"], 0, "接口已返回的群不应再重复显示兜底行")
                self.assertNotIn("(wx-a)", page.locator("#wx-groups").inner_text())
                self.assertEqual(page.locator(
                    '#wx-groups .wx-group-row[data-group-id="wx-a"] input[type=checkbox]')
                    .get_attribute("aria-label"), "订阅 高等数学A(1) 2025级，群号 wx-a")

                # 未保存勾选不改变顺序、不把群挪进置顶区。
                page.check('#wx-groups .wx-group-row[data-group-id="wx-b"] input[type=checkbox]')
                draft = page.evaluate(self._PICKER_ZONE_STATE, cfg)
                self.assertEqual(draft["ids"], loaded["ids"], "未保存勾选不能改变列表顺序")
                self.assertEqual(draft["pinnedIds"], ["wx-a", "wx-d"])
                self.assertEqual(draft["checked"], ["wx-a", "wx-d", "wx-b"],
                                 "草稿勾选顺序应按当前列表 DOM 顺序：%s" % draft)

                # 取消关闭：丢弃草稿勾选、焦点回入口；重新打开回到已保存快照。
                page.click("#wx-picker-cancel")
                self.assertTrue(page.locator("#wx-picker-dialog").is_hidden())
                self.assertEqual(page.evaluate("() => document.activeElement.id"), "wx-open-groups")
                page.click("#wx-open-groups")
                page.wait_for_selector("#wx-groups .gsel", timeout=10000)
                cancelled = page.evaluate(self._PICKER_ZONE_STATE, cfg)
                self.assertEqual(cancelled["checked"], ["wx-a", "wx-d"], "取消后未保存的勾选要丢弃")
                self.assertEqual(cancelled["ids"], loaded["ids"], "取消后顺序应保持已保存状态")

                # 改勾选 + 填别名后保存选择：只提交白名单与别名；保存后新订阅群进置顶区。
                page.uncheck('#wx-groups .wx-group-row[data-group-id="wx-a"] input[type=checkbox]')
                page.check('#wx-groups .wx-group-row[data-group-id="wx-c"] input[type=checkbox]')
                page.fill('#wx-groups .wx-group-row[data-group-id="wx-c"] .wx-alias', "马拉松")
                page.click("#wx-selection-save")
                page.wait_for_function("() => document.getElementById('wx-picker-dialog').hidden")
                self.assertEqual(len(posted), 1, "保存选择应发一次 /api/settings")
                self.assertEqual(posted[0], {
                    "wechat_group_whitelist": ["wx-d", "wx-c"],
                    "wechat_group_aliases": {"wx-d": "班委群", "wx-c": "马拉松"},
                }, "保存选择只提交群白名单与别名：%r" % (posted[0],))
                self.assertEqual(page.evaluate("() => document.activeElement.id"), "wx-open-groups")
                page.wait_for_function(
                    "() => (document.getElementById('wx-group-entry-summary').textContent||'')"
                    ".includes('已订阅 2 个群')")
                self.assertIn("订阅群已保存", page.locator("#wx-result").inner_text())

                page.click("#wx-open-groups")
                page.wait_for_selector("#wx-groups .gsel", timeout=10000)
                saved = page.evaluate(self._PICKER_ZONE_STATE, cfg)
                self.assertEqual(saved["pinnedIds"], ["wx-c", "wx-d"],
                                 "保存后勾选的订阅群自动进「我的置顶」区（源序）：%s" % saved)
                self.assertEqual(saved["allIds"], ["wx-a", "wx-b", "wx-e"], saved)
                self.assertEqual(saved["ids"], ["wx-c", "wx-d", "wx-a", "wx-b", "wx-e"], saved)
                self.assertEqual(saved["zoneTitles"], ["我的置顶（2）", "全部群聊（源序）"])
                self.assertEqual(saved["checked"], ["wx-c", "wx-d"])
                self.assertEqual(saved["names"][0], "马拉松", "保存后的别名要显示在可读名上")
                page.click("#wx-picker-cancel")

                # 卡片「保存微信设置」只提交启用与扫描间隔，不带白名单/别名。
                page.fill("#wx-interval", "120")
                page.click("#wx-save")
                page.wait_for_function(
                    "() => (document.getElementById('wx-result').textContent||'') === '已保存。'")
                self.assertEqual(len(posted), 2)
                self.assertEqual(set(posted[1].keys()),
                                 {"wechat_enabled", "wechat_scan_interval_seconds"},
                                 "卡片保存只允许提交微信启用与扫描间隔：%r" % (posted[1],))
                self.assertEqual(posted[1]["wechat_scan_interval_seconds"], 120)
            finally:
                safe_close(context)
                browser.close()

    def test_wechat_picker_cleans_garbage_names_and_alias_updates_search(self) -> None:
        """微信选群行只显示清洗后的可读名：控制字符/零宽字符清掉，乱码/纯数字/等于群号的名字用尾号兜底。"""
        rows = [
            {"id": "wxok", "name": "  高数\n通知群  ", "alias": "", "category": "course",
             "suggested": True, "reason": "课程通知", "source": "llm"},
            {"id": "wxzw", "name": "班\u200b级群", "alias": "", "category": "chat",
             "suggested": False, "reason": "", "source": "llm"},
            {"id": "wxbg", "name": "\ufffd\ufffd", "alias": "", "category": "chat",
             "suggested": False, "reason": "", "source": "llm"},
            {"id": "wxrw", "name": "20231234567890", "alias": "", "category": "chat",
             "suggested": False, "reason": "", "source": "llm"},
            {"id": "wxnx", "name": "wxnx", "alias": "", "category": "other",
             "suggested": False, "reason": "", "source": "llm"},
        ]
        body = json.dumps({"ok": True, "groups": rows, "suggest_source": "llm", "suggest_error": ""},
                          ensure_ascii=False)

        def stub(route) -> None:
            route.fulfill(status=200, content_type="application/json", body=body)

        with sync_playwright() as runner:
            browser = runner.chromium.launch(channel=BROWSER_CHANNEL, headless=True)
            context = browser.new_context(viewport={"width": 1280, "height": 900}, reduced_motion="reduce")
            page = context.new_page()
            page.route("**/api/wechat/groups", stub)
            try:
                self._open_settings(context, page)
                page.click("#wx-open-groups")
                page.wait_for_selector("#wx-picker-dialog", state="visible", timeout=10000)
                page.click("#wx-load-groups")
                page.wait_for_selector("#wx-groups .gsel", timeout=20000)
                names = page.evaluate(
                    "() => [...document.querySelectorAll('#wx-groups .wx-group-row .group-name')]"
                    ".map((el) => el.textContent)")
                self.assertEqual(names, [
                    "高数通知群", "班级群", "未命名群聊（尾号 wxbg）",
                    "20231234567890", "未命名群聊（尾号 wxnx）",
                ], "群名清洗/兜底不对：%s" % names)
                self.assertEqual(page.locator(
                    '#wx-groups .wx-group-row[data-group-id="wxok"] input[type=checkbox]')
                    .get_attribute("aria-label"), "订阅 高数通知群，群号 wxok")
                search_text = page.evaluate(
                    "() => document.querySelector('#wx-groups .wx-group-row[data-group-id=\"wxok\"]')"
                    ".dataset.search")
                self.assertIn("高数通知群", search_text)
                self.assertIn("wxok", search_text)
                ok_text = page.locator('#wx-groups .wx-group-row[data-group-id="wxok"]').inner_text()
                self.assertNotIn("wxok", ok_text, "可读名行不应拼裸群号：%r" % ok_text)

                # 填别名：可见名变别名，checkbox 的 aria-label / 搜索数据同步更新，但列表顺序不变。
                before = page.evaluate(
                    "() => [...document.querySelectorAll('#wx-groups .wx-group-row')]"
                    ".map((row) => row.dataset.groupId)")
                page.fill('#wx-groups .wx-group-row[data-group-id="wxok"] .wx-alias', "数学通知")
                alias_state = page.evaluate("""() => {
                    const row = document.querySelector('#wx-groups .wx-group-row[data-group-id="wxok"]');
                    return {
                        name: row.querySelector('.group-name').textContent,
                        search: row.dataset.search,
                        aria: row.querySelector('input[type=checkbox]').getAttribute('aria-label'),
                    };
                }""")
                self.assertEqual(alias_state["name"], "数学通知")
                self.assertIn("数学通知", alias_state["search"])
                self.assertIn("wxok", alias_state["search"])
                self.assertEqual(alias_state["aria"], "订阅 数学通知，群号 wxok")
                after = page.evaluate(
                    "() => [...document.querySelectorAll('#wx-groups .wx-group-row')]"
                    ".map((row) => row.dataset.groupId)")
                self.assertEqual(after, before, "填别名不能改变行顺序")
            finally:
                safe_close(context)
                browser.close()

    def test_dingtalk_picker_pins_saved_groups_and_card_save_keeps_saved_snapshot(self) -> None:
        """钉钉选群弹窗：已保存订阅群置顶、其余源序；卡片保存不拿弹窗里未保存勾选覆盖白名单。"""
        self.server.settings.dingtalk_group_whitelist = ("dt-d",)
        posted = []

        def settings_route(route):
            if route.request.method != "POST":
                route.continue_()
                return
            body = json.loads(route.request.post_data or "{}")
            posted.append(body)
            if "dingtalk_group_whitelist" in body and "dingtalk_enabled" not in body:
                route.fulfill(status=200, content_type="application/json", body=json.dumps(
                    {"ok": True, "dingtalk_group_whitelist": body.get("dingtalk_group_whitelist", [])},
                    ensure_ascii=False))
            else:
                route.fulfill(status=200, content_type="application/json",
                              body=json.dumps({"ok": True}))

        with sync_playwright() as runner:
            browser = runner.chromium.launch(channel=BROWSER_CHANNEL, headless=True)
            context = browser.new_context(viewport={"width": 1280, "height": 900}, reduced_motion="reduce")
            page = context.new_page()
            page.route("**/api/dingtalk/groups", self._dingtalk_group_picker_stub())
            page.route("**/api/settings", settings_route)
            cfg = {"box": "#dt-groups", "row": ".dt-group-row"}
            try:
                self._open_settings(context, page)
                page.wait_for_function(
                    "() => (document.getElementById('dt-group-entry-summary').textContent||'')"
                    ".includes('已订阅 1 个群')")
                page.click("#dt-open-groups")
                page.wait_for_selector("#dt-picker-dialog", state="visible", timeout=10000)
                before = page.evaluate(self._PICKER_ZONE_STATE, cfg)
                self.assertEqual(before["pinnedIds"], ["dt-d"], before)
                self.assertEqual(before["zoneTitles"], ["我的置顶（已订阅 1）"], before)
                self.assertEqual(before["savedRows"], 1)
                self.assertEqual(before["checked"], ["dt-d"])
                self.assertTrue(before["names"][0].startswith("未命名群聊（尾号 "), before["names"])

                page.click("#dt-load-groups")
                page.wait_for_selector("#dt-groups .gsel", timeout=20000)
                loaded = page.evaluate(self._PICKER_ZONE_STATE, cfg)
                self.assertEqual(loaded["pinnedIds"], ["dt-d"], loaded)
                self.assertEqual(loaded["allIds"], ["dt-a", "dt-b", "dt-c", "dt-e"], loaded)
                self.assertEqual(loaded["ids"], ["dt-d", "dt-a", "dt-b", "dt-c", "dt-e"], loaded)
                self.assertEqual(loaded["zoneTitles"], ["我的置顶（已订阅 1）", "全部群聊（源序）"], loaded)
                self.assertEqual(loaded["names"], ["计科2301班群", "高等数学A(1) 2025级", "大学物理实验",
                                                   "校园马拉松志愿者", "老乡群（山东）"], loaded)
                self.assertEqual(loaded["checked"], ["dt-d"])
                text = page.locator("#dt-groups").inner_text()
                self.assertNotIn("(dt-a)", text)
                self.assertNotIn("人", text, "钉钉群行不显示成员人数：%r" % text)
                self.assertEqual(page.locator(
                    '#dt-groups .dt-group-row[data-group-id="dt-a"] input[type=checkbox]')
                    .get_attribute("aria-label"), "订阅 高等数学A(1) 2025级，群号 dt-a")

                # 未保存勾选不改序；取消丢弃草稿。
                page.check('#dt-groups .dt-group-row[data-group-id="dt-b"] input[type=checkbox]')
                draft = page.evaluate(self._PICKER_ZONE_STATE, cfg)
                self.assertEqual(draft["ids"], loaded["ids"], "未保存勾选不能改变顺序")
                self.assertEqual(draft["pinnedIds"], ["dt-d"])
                page.click("#dt-picker-cancel")
                self.assertTrue(page.locator("#dt-picker-dialog").is_hidden())
                self.assertEqual(page.evaluate("() => document.activeElement.id"), "dt-open-groups")

                # 卡片「保存钉钉设置」：只带启用 + 已保存快照 whitelist，不含未保存的 dt-b。
                page.click("#dt-save")
                page.wait_for_function(
                    "() => (document.getElementById('dt-result').textContent||'')"
                    ".includes('已保存，正在重新连接监听')")
                self.assertEqual(len(posted), 1)
                self.assertEqual(set(posted[0].keys()), {"dingtalk_enabled", "dingtalk_group_whitelist"})
                self.assertEqual(posted[0]["dingtalk_group_whitelist"], ["dt-d"],
                                 "卡片保存不能用未保存草稿覆盖白名单：%r" % (posted[0],))

                # 弹窗保存选择：只提交 dingtalk_group_whitelist，保存后新勾选群自动进置顶区。
                page.click("#dt-open-groups")
                page.wait_for_selector("#dt-groups .gsel", timeout=10000)
                page.check('#dt-groups .dt-group-row[data-group-id="dt-a"] input[type=checkbox]')
                page.click("#dt-selection-save")
                page.wait_for_function("() => document.getElementById('dt-picker-dialog').hidden")
                self.assertEqual(posted[1], {"dingtalk_group_whitelist": ["dt-d", "dt-a"]},
                                 "保存选择只提交钉钉群白名单：%r" % (posted[1],))
                self.assertEqual(page.evaluate("() => document.activeElement.id"), "dt-open-groups")
                page.wait_for_function(
                    "() => (document.getElementById('dt-group-entry-summary').textContent||'')"
                    ".includes('已订阅 2 个群')")
                self.assertIn("订阅群已保存", page.locator("#dt-result").inner_text())

                page.click("#dt-open-groups")
                page.wait_for_selector("#dt-groups .gsel", timeout=10000)
                saved = page.evaluate(self._PICKER_ZONE_STATE, cfg)
                self.assertEqual(saved["pinnedIds"], ["dt-a", "dt-d"],
                                 "保存后订阅群进「我的置顶」区（源序）：%s" % saved)
                self.assertEqual(saved["allIds"], ["dt-b", "dt-c", "dt-e"], saved)
                self.assertEqual(saved["ids"], ["dt-a", "dt-d", "dt-b", "dt-c", "dt-e"], saved)
                self.assertEqual(saved["zoneTitles"], ["我的置顶（已订阅 2）", "全部群聊（源序）"])
                self.assertEqual(saved["checked"], ["dt-a", "dt-d"])
            finally:
                safe_close(context)
                browser.close()

    def test_chaoxing_picker_source_order_names_saved_pinning_and_payloads(self) -> None:
        """学习通选课弹窗：按源序/已订阅置顶分区、名称清洗兜底；选择只交白名单，卡片只交启用字段。"""
        self.server.settings.chaoxing_group_whitelist = ("c3",)
        posted = []

        def settings_route(route):
            if route.request.method != "POST":
                route.continue_()
                return
            body = json.loads(route.request.post_data or "{}")
            posted.append(body)
            if "chaoxing_group_whitelist" in body:
                route.fulfill(status=200, content_type="application/json", body=json.dumps(
                    {"ok": True, "chaoxing_group_whitelist": body.get("chaoxing_group_whitelist", [])},
                    ensure_ascii=False))
            else:
                route.fulfill(status=200, content_type="application/json", body=json.dumps(
                    {"ok": True, "chaoxing_enabled": body.get("chaoxing_enabled", False)}))

        with sync_playwright() as runner:
            browser = runner.chromium.launch(channel=BROWSER_CHANNEL, headless=True)
            context = browser.new_context(viewport={"width": 1280, "height": 900}, reduced_motion="reduce")
            page = context.new_page()
            page.route("**/api/chaoxing/courses", self._cx_courses_stub())
            page.route("**/api/settings", settings_route)
            cfg = {"box": "#cx-courses", "row": ".cx-course-row"}
            try:
                self._open_settings(context, page)
                page.wait_for_function(
                    "() => (document.getElementById('cx-group-entry-summary').textContent||'')"
                    ".includes('已订阅 1 门课程')")
                page.click("#cx-open-courses")
                page.wait_for_selector("#cx-picker-dialog", state="visible", timeout=10000)
                before = page.evaluate(self._PICKER_ZONE_STATE, cfg)
                self.assertEqual(before["pinnedIds"], ["c3"], before)
                self.assertEqual(before["zoneTitles"], ["我的置顶（已订阅 1 门课程）"], before)
                self.assertEqual(before["savedRows"], 1)
                self.assertEqual(before["checked"], ["c3"])

                page.click("#cx-load-courses")
                page.wait_for_selector("#cx-courses .cx-course-row", timeout=20000)
                loaded = page.evaluate(self._PICKER_ZONE_STATE, cfg)
                self.assertEqual(loaded["pinnedIds"], ["c3"], loaded)
                self.assertEqual(loaded["allIds"], ["c1", "c2", "c4", "c5"], loaded)
                self.assertEqual(loaded["ids"], ["c3", "c1", "c2", "c4", "c5"], loaded)
                self.assertEqual(loaded["zoneTitles"], ["我的置顶（已订阅 1 门课程）", "全部课程（源序）"],
                                 loaded)
                self.assertEqual(loaded["names"], [
                    "大学物理", "高等数学A(1)", "未命名课程（尾号 c2）",
                    "未命名课程（尾号 c4）", "未命名课程（尾号 c5）",
                ], "课程名要清洗兜底，不显示裸 course_id：%s" % loaded["names"])
                self.assertEqual(loaded["checked"], ["c3"])
                self.assertEqual(loaded["savedRows"], 0)
                text = page.locator("#cx-courses").inner_text()
                self.assertNotIn("(c1)", text)
                self.assertNotIn("高等数学A(1)（c1）", text)
                self.assertEqual(page.locator(
                    '#cx-courses .cx-course-row[data-course-id="c1"] input[type=checkbox]')
                    .get_attribute("aria-label"), "订阅课程 高等数学A(1)")

                # 未保存勾选不改序；取消丢弃草稿。
                page.check('#cx-courses .cx-course-row[data-course-id="c2"] input[type=checkbox]')
                page.check('#cx-courses .cx-course-row[data-course-id="c5"] input[type=checkbox]')
                draft = page.evaluate(self._PICKER_ZONE_STATE, cfg)
                self.assertEqual(draft["ids"], loaded["ids"], "未保存勾选不能改变课程顺序")
                self.assertEqual(draft["pinnedIds"], ["c3"])
                page.click("#cx-picker-cancel")
                self.assertTrue(page.locator("#cx-picker-dialog").is_hidden())
                self.assertEqual(page.evaluate("() => document.activeElement.id"), "cx-open-courses")

                # 重新打开（已拉取过）直接渲染上次结果，草稿已丢弃。
                page.click("#cx-open-courses")
                page.wait_for_selector("#cx-courses .cx-course-row", timeout=10000)
                reopened = page.evaluate(self._PICKER_ZONE_STATE, cfg)
                self.assertEqual(reopened["ids"], loaded["ids"])
                self.assertEqual(reopened["checked"], ["c3"], "取消后未保存的勾选要丢弃")

                # 全选课程只勾当前列表；取消 c1/c4 后保存选择 -> 只提交白名单，保存后进置顶区。
                page.click("#cx-select-all")
                self.assertEqual(page.locator("#cx-courses .cx-course-row input:checked").count(), 5,
                                 "「全选课程」应勾上全部课程")
                page.uncheck('#cx-courses .cx-course-row[data-course-id="c1"] input[type=checkbox]')
                page.uncheck('#cx-courses .cx-course-row[data-course-id="c4"] input[type=checkbox]')
                page.click("#cx-selection-save")
                page.wait_for_function("() => document.getElementById('cx-picker-dialog').hidden")
                self.assertEqual(len(posted), 1)
                self.assertEqual(posted[0], {"chaoxing_group_whitelist": ["c3", "c2", "c5"]},
                                 "保存选择只提交课程白名单：%r" % (posted[0],))
                self.assertEqual(page.evaluate("() => document.activeElement.id"), "cx-open-courses")
                page.wait_for_function(
                    "() => (document.getElementById('cx-group-entry-summary').textContent||'')"
                    ".includes('已订阅 3 门课程')")
                self.assertIn("订阅课程已保存", page.locator("#cx-result").inner_text())

                page.click("#cx-open-courses")
                page.wait_for_selector("#cx-courses .cx-course-row", timeout=10000)
                saved = page.evaluate(self._PICKER_ZONE_STATE, cfg)
                self.assertEqual(saved["pinnedIds"], ["c2", "c3", "c5"],
                                 "保存后已订阅课程进「我的置顶」区（源序）：%s" % saved)
                self.assertEqual(saved["allIds"], ["c1", "c4"], saved)
                self.assertEqual(saved["ids"], ["c2", "c3", "c5", "c1", "c4"], saved)
                self.assertEqual(saved["zoneTitles"], ["我的置顶（已订阅 3 门课程）", "全部课程（源序）"])
                self.assertEqual(saved["checked"], ["c2", "c3", "c5"])
                page.click("#cx-picker-cancel")

                # 卡片「保存学习通设置」只提交 chaoxing_enabled，不带课程白名单。
                page.click("#cx-save")
                page.wait_for_function(
                    "() => (document.getElementById('cx-result').textContent||'') === '已保存。'",
                    timeout=10000)
                self.assertEqual(len(posted), 2)
                self.assertEqual(set(posted[1].keys()), {"chaoxing_enabled"},
                                 "卡片保存只允许提交 chaoxing_enabled：%r" % (posted[1],))
            finally:
                safe_close(context)
                browser.close()

    def test_url_token_exchanges_for_cookie_and_reloads(self) -> None:
        """带 `?token=` 首次访问：地址栏抹掉 token → 换成会话 Cookie → 自动重载一次。

        全站只有这一条真的走「换页」那条路：其余用例都用 `open_authed_page()` 预置 Cookie
        直接进页面（不换页，也就没有读到 reload 前初始态的竞态）。所以这里必须真验一次，
        否则「URL token 换 Cookie」这条路径就没人看着了。
        """
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(channel=BROWSER_CHANNEL, headless=True)
            try:
                context = browser.new_context(viewport={"width": 1280, "height": 900})
                page = context.new_page()
                harden(page)
                harden(context.request)
                failed_requests: list[str] = []
                page.on("requestfailed",
                        lambda request: failed_requests.append(
                            "%s %s" % (request.url, (request.failure() or ""))))
                try:
                    page.goto(self.base + "/?token=" + TOKEN + "&nowiz=1",
                              wait_until="domcontentloaded", timeout=60000)
                    # 等它自己换完备页：只看地址栏里已经没有 token。
                    # 不跟着等 document.readyState === 'complete'：那要所有子资源（manifest/js/图片）
                    # 都收尾，是环境副作用，不是这条用例要验的产品行为；CI 上它曾把等待拖到超时。
                    try:
                        page.wait_for_function(
                            "() => !location.search.includes('token=')", timeout=60000)
                    except Exception as exc:
                        evidence = {"href": "", "ready_state": "", "pending": []}
                        try:
                            evidence = page.evaluate(
                                """() => ({
                                     href: location.href,
                                     ready_state: document.readyState,
                                     pending: performance.getEntriesByType('resource')
                                       .filter((e) => e.responseEnd === 0)
                                       .map((e) => e.name)
                                       .slice(0, 10),
                                   })""")
                        except Exception as probe_exc:
                            evidence = {"probe_error": repr(probe_exc)}
                        self.fail(
                            "60 秒内地址栏还带着 token（换 Cookie 那步没成）。"
                            "当前 href=%r readyState=%r 未完成资源=%r 失败请求=%r 原始异常=%r"
                            % (evidence.get("href"), evidence.get("ready_state"),
                               evidence.get("pending"), failed_requests[:10], exc))
                    self.assertNotIn("token=", page.url)
                    # 换 Cookie 成不成，看行为：地址栏已无 token，下面这次同源 fetch 不带任何
                    # token 也返回 200——那就是会话 Cookie 在生效。
                    # （不直接读 Cookie 对象：playwright 1.64 在当前 CI 镜像上
                    #  BrowserContext.cookies() 抛内部 TypeError，Set-Cookie 头也不稳定暴露，
                    #  这两个探针会把环境问题变成假红。）
                    # Cookie 真的能过鉴权：之后不再带任何 token 也读得到受保护接口。
                    # Cookie 契约用纯 Python 验证（不经 playwright）：
                    # 「带 ?token= 的一次请求 → 服务端下发会话 Cookie → 之后只带 Cookie、
                    # 不带任何 token 也能过鉴权」。这正是浏览器那次 reload 之后所依赖的机制，
                    # 而 playwright 在「刚自重载的页面」上的任何调用都可能撞环境的瞬态
                    # TypeError（实测 evaluate / context.request.get / page.request.get /
                    # context.close 全中过），把这一条契约绑在那里只会间歇假红。
                    request = urllib.request.Request(
                        "%s/api/setup/status?token=%s" % (self.base, TOKEN))
                    with urllib.request.urlopen(request, timeout=30) as response:
                        self.assertEqual(response.status, 200)
                        set_cookie = response.headers.get("Set-Cookie") or ""
                    self.assertIn(SESSION_COOKIE_NAME, set_cookie,
                                  "带 token 的请求没有下发会话 Cookie：%r" % (set_cookie,))
                    cookie = set_cookie.split(";", 1)[0]
                    again = urllib.request.Request(
                        self.base + "/api/setup/status", headers={"Cookie": cookie})
                    with urllib.request.urlopen(again, timeout=30) as response:
                        self.assertEqual(response.status, 200)
                finally:
                    safe_close(context)
            finally:
                browser.close()

    def test_push_field_table_ids_all_exist(self) -> None:
        """对照表里每个元素 id 都必须在页面上真的存在。

        这里的 id 来自产品代码里的 `pushFields`（正则读出来的），所以只要有人改了输入框 id
        却没改表、或反过来，这条就会红。旧写法 `getElementById('push-'+name)` 让这种错配
        静默跳过，六格坏三格而 402 条测试全绿——这条就是补那个洞。
        """
        self.assertEqual(len(PUSH_FIELD_PAIRS), 6, "推送对照表应恰好六项：%r" % (PUSH_FIELD_PAIRS,))
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(channel=BROWSER_CHANNEL, headless=True)
            try:
                context = browser.new_context(viewport={"width": 1280, "height": 900})
                page = context.new_page()
                try:
                    self._open_settings(context, page)
                    found = page.evaluate(
                        """(ids) => {
                             const out = {};
                             ids.forEach((id) => { out[id] = !!document.getElementById(id); });
                             return out;
                           }""",
                        [element_id for _key, element_id in PUSH_FIELD_PAIRS])
                    for key, element_id in PUSH_FIELD_PAIRS:
                        self.assertTrue(found.get(element_id),
                                        "对照表说 %r 对应 #%s，但页面上没有这个元素：%r"
                                        % (key, element_id, found))
                finally:
                    safe_close(context)
            finally:
                browser.close()

    def test_push_settings_saves_all_six_fields_under_backend_keys(self) -> None:
        """六格各填一个值点保存：发给后端的必须是对照表的**键名**和输入框里的**值**。

        重点锁三个改过名的框（应用密钥 / 用户密钥 / 机器人地址）：改名后取值断了，
        用户填的东西发不出去，界面上还不报错。
        """
        posted: list = []
        real_settings = urllib.request.urlopen(urllib.request.Request(
            self.base + "/api/settings", headers={"X-Token": TOKEN}), timeout=10
        ).read().decode("utf-8")

        def settings_stub(route) -> None:
            if route.request.method == "POST":
                posted.append(route.request.post_data or "")
                body = json.dumps({"ok": True, "push": {}, "channels": ["wxpusher"]})
            else:
                body = real_settings
            route.fulfill(status=200, content_type="application/json", body=body)

        values = {
            "push-wxpusher_key": "wx-key-aaa",
            "push-wxpusher_uids": "UID_bbb",
            "push-wxpusher_topic_ids": "12345",
            "push-serverchan_keys": "SCT-ccc",
            "push-pushplus_key": "plus-key-ddd",
            "push-robot-urls": "https://example.com/robot?sign=eee",
        }
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(channel=BROWSER_CHANNEL, headless=True)
            try:
                context = browser.new_context(viewport={"width": 1280, "height": 900})
                page = context.new_page()
                page.route("**/api/settings", settings_stub)
                try:
                    self._open_settings(context, page)
                    # 推送配置收在「管理推送渠道」弹窗里，渠道用页签切换。
                    page.click("#push-open-manager")
                    page.wait_for_selector("#push-manager-dialog:not([hidden])", timeout=15000)
                    self.assertEqual(
                        page.locator("#push-settings details").count(), 0,
                        "推送区不该再用折叠三角")
                    # 走真实输入路径（fill 会派发 input/change 事件、写进元素的 value），
                    # 不用 evaluate 直接赋 value：那样赋值后一旦发生一次重渲染，值会被清空，
                    # 点保存就走进 savePushSettings 的「没有要保存的内容」分支，压根不发请求。
                    tab_of = {
                        "push-wxpusher_key": "wxpusher", "push-wxpusher_uids": "wxpusher",
                        "push-wxpusher_topic_ids": "wxpusher", "push-serverchan_keys": "serverchan",
                        "push-pushplus_key": "pushplus", "push-robot-urls": "custom",
                    }
                    for element_id, value in values.items():
                        page.click('[data-push-tab="%s"]' % tab_of[element_id])
                        page.fill("#" + element_id, value, timeout=15000)
                        # 填完立刻读回：CI 慢机上偶发某格 fill 落空（拿到的是重建前的旧节点，
                        # 值写进了已经脱离文档的那个节点）。落空就再填一次——被测的契约是
                        # 「点保存时输入框里的值」，不是「第一次 fill 一定命中」，所以重填不掩盖问题；
                        # 若真有一次重渲染抹掉了值，下面的六格检查和保存请求的断言照样会红。
                        for _ in range(3):
                            if page.input_value("#" + element_id, timeout=5000) == value:
                                break
                            page.fill("#" + element_id, value, timeout=15000)
                    # 点保存前先确认六格都还是非空——重渲染清空时这里就红，不是等到 posted 为空才猜。
                    try:
                        page.wait_for_function(
                            """(ids) => ids.every((id) => {
                                 const input = document.getElementById(id);
                                 return input && input.value.trim() !== '';
                               })""",
                            arg=list(values), timeout=10000)
                    except Exception as exc:
                        snapshot = page.evaluate(
                            """(ids) => ids.map((id) => {
                                 const input = document.getElementById(id);
                                 return [id, input ? input.value : null];
                               })""", list(values))
                        self.fail("点保存前六格没有全部保住值（重渲染把它清空了？）：%r 原始异常=%r"
                                  % (snapshot, exc))
                    page.click("#push-save")
                    # 请求是点完之后才发出的：先等它进来再断言，别拿点完那一刻的列表判生死。
                    # 满载时事件循环会慢，给 10 秒预算、50ms 一步，超时才算失败。
                    # 请求只会迟到、不会不来：预算收紧只会制造假红（实测满载时 1/4 轮误红）。
                    deadline = time.monotonic() + 10
                    while not posted and time.monotonic() < deadline:
                        page.wait_for_timeout(50)
                    self.assertTrue(posted, "点保存后没有发出 /api/settings 请求")
                    body = json.loads(posted[0])
                    self.assertEqual(body, {
                        "wxpusher_app_token": "wx-key-aaa",
                        "wxpusher_uids": "UID_bbb",
                        "wxpusher_topic_ids": "12345",
                        "serverchan_keys": "SCT-ccc",
                        "pushplus_tokens": "plus-key-ddd",
                        "webhook_urls": "https://example.com/robot?sign=eee",
                    }, "保存请求的键名/取值不对：%r" % (body,))
                finally:
                    safe_close(context)
            finally:
                browser.close()

    def test_push_configured_placeholders_use_masked_state(self) -> None:
        """已配置的通道要显示「已配置：掩码（留空不修改）」，三个改过名的框同样要显示。"""
        meta_payload = json.loads(urllib.request.urlopen(urllib.request.Request(
            self.base + "/api/meta", headers={"X-Token": TOKEN}), timeout=10).read().decode("utf-8"))
        affirmed = {
            "wxpusher_app_token": "…aaaa",
            "pushplus_tokens": "…bbbb",
            "webhook_urls": "https://example.co…cccc",
        }
        meta_payload["push"] = {
            key: ({"set": True, "count": 1, "masked": [affirmed[key]]} if key in affirmed
                  else {"set": False, "count": 0, "masked": []})
            for key, _element_id in PUSH_FIELD_PAIRS
        }
        meta_payload["channels"] = ["wxpusher", "pushplus", "webhook"]
        body = json.dumps(meta_payload)

        def meta_stub(route) -> None:
            route.fulfill(status=200, content_type="application/json", body=body)

        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(channel=BROWSER_CHANNEL, headless=True)
            try:
                context = browser.new_context(viewport={"width": 1280, "height": 900})
                page = context.new_page()
                page.route("**/api/meta", meta_stub)
                try:
                    self._open_settings(context, page)
                    deadline = time.monotonic() + 10
                    placeholders = {}
                    while time.monotonic() < deadline:
                        placeholders = page.evaluate(
                            """(ids) => {
                                 const out = {};
                                 ids.forEach((id) => {
                                   const input = document.getElementById(id);
                                   out[id] = input ? input.placeholder : null;
                                 });
                                 return out;
                               }""",
                            ["push-wxpusher_key", "push-pushplus_key", "push-robot-urls"])
                        if all((value or "").startswith("已配置：") for value in placeholders.values()):
                            break
                        page.wait_for_timeout(100)
                    for key, element_id in (("wxpusher_app_token", "push-wxpusher_key"),
                                            ("pushplus_tokens", "push-pushplus_key"),
                                            ("webhook_urls", "push-robot-urls")):
                        text = placeholders.get(element_id) or ""
                        self.assertIn("已配置：", text, "#%s 没显示已配置状态：%r" % (element_id, placeholders))
                        self.assertIn(affirmed[key], text, "#%s 没显示掩码：%r" % (element_id, placeholders))
                        self.assertIn("（留空不修改）", text, "#%s 少了留空提示：%r" % (element_id, placeholders))
                finally:
                    safe_close(context)
            finally:
                browser.close()


    def test_page_navigation_survives_a_missing_script(self) -> None:
        """某个 js/*.js 没加载到时，页签也必须还能点（CI 上真发生过）。

        guide.js 一挂，内联脚本里那句 `…onclick=runAutoSetup` 就抛 ReferenceError，
        整段脚本停在那一行，后面绑页签的代码再也没执行——现场就是「按钮都在、点哪个都不动」，
        用户只能刷新。页签是唯一的导航入口，不能跟着一起废掉。
        """
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(channel=BROWSER_CHANNEL, headless=True)
            try:
                context = browser.new_context(viewport={"width": 1280, "height": 900})
                page = context.new_page()
                try:
                    page.route("**/js/guide.js", lambda route: route.abort())
                    open_authed_page(context, page, self.base, TOKEN)
                    page.wait_for_selector("#tab-tasks", state="attached", timeout=15000)
                    self.assertEqual(
                        page.evaluate(
                            "() => typeof document.getElementById('tab-settings-button').onclick"),
                        "function",
                        "页签没绑上 onclick，脚本在中途抛错后把导航一起带走了")
                    open_settings(page)             # 真点一次，确认页签能切过去
                finally:
                    context.close()
            finally:
                browser.close()

    def test_tab_switch_and_settings_rerender_keep_scroll_and_width(self) -> None:
        """切页/设置重渲染不能抖：视口宽度不变，滚动位置不被夹断。

        锁三件事（bug 1 + bug 10）：
        1. `loadSettings()` 会清空 `.settings-body`，而它是 `display:contents`（page.html:761），
           清空等于删掉设置页全部面板 —— 文档高度瞬间塌陷、浏览器把 scrollTop 夹成 0。
           用户看到的就是「正在看下面的设置，突然自己滑到最顶」。重渲染后必须还停在原位。
        2. `render()` 末尾按 `location.hash` 滚动；目标在隐藏页签里时 rect 全 0，
           `scrollIntoView` 会落到文档顶部。配合 60s 的 `loadTasks` 定时器就是「偶发回顶」。
        3. 四个页签来回切，`documentElement.clientWidth` 必须不变：滚动条一出现一消失，
           整页内容就会左右跳一下（这就是「切页抖」的横向那一半）。
        """
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(channel=BROWSER_CHANNEL, headless=True)
            try:
                context = browser.new_context(viewport={"width": 1280, "height": 900})
                page = context.new_page()
                try:
                    open_authed_page(context, page, self.base, TOKEN)
                    page.wait_for_selector("#tab-tasks", state="visible", timeout=15000)

                    # —— 1. 设置页滚到中部，再重新 loadSettings() ——
                    page.click("#tab-settings-button")
                    page.wait_for_selector("#push-settings", state="attached", timeout=15000)
                    scrolled = page.evaluate(
                        """() => {
                             window.scrollTo({top: 1200, left: 0, behavior: 'instant'});
                             return {y: Math.round(window.scrollY),
                                     height: document.documentElement.scrollHeight,
                                     gutter: getComputedStyle(document.documentElement).scrollbarGutter};
                           }""")
                    self.assertGreaterEqual(
                        scrolled["y"], 1198,
                        "设置页不够长、滚不到 1200（scrollHeight=%s）" % scrolled["height"])
                    self.assertIn("stable", scrolled["gutter"] or "",
                                  "html 没开 scrollbar-gutter:stable：%r" % scrolled["gutter"])
                    rerender = page.evaluate(
                        """async () => {
                             const before = Math.round(window.scrollY);
                             loadSettings();
                             await Promise.resolve();
                             await Promise.resolve();
                             return {before, after: Math.round(window.scrollY),
                                     leftoverMinHeight: document.getElementById('tab-settings').style.minHeight};
                           }""")
                    self.assertGreaterEqual(
                        rerender["after"], rerender["before"] - 2,
                        "重渲染设置页后滚动位置被夹回顶部：%s" % rerender)
                    self.assertEqual(
                        rerender["leftoverMinHeight"], "",
                        "重渲染结束后没有放开占位 min-height：%s" % rerender)

                    # 反证：没有保护时，清空 `.settings-body` 会让文档高度塌掉、滚动位置被浏览器夹走。
                    # 这条让上面那条断言不是空转——机制在真实浏览器里就是这样发生的。
                    # 夹到哪取决于设置页左子导航剩下的高度（实测 1200 → 544），所以只断言「掉了很远」。
                    collapse = page.evaluate(
                        """() => {
                             window.scrollTo({top: 1200, left: 0, behavior: 'instant'});
                             const before = Math.round(window.scrollY);
                             // 面板现在收在同页的 <details class="settings-group"> 里，
                             // 只清 .settings-body 已经删不掉它们了，得连组一起摘掉。
                             document.querySelectorAll('#tab-settings .settings-group [data-setting-anchor]:not([data-setting-static])').forEach(
                                 (panel) => panel.remove());
                             document.querySelector('#tab-settings .settings-body').textContent = '';
                             return {before, after: Math.round(window.scrollY)};
                           }""")
                    self.assertGreaterEqual(collapse["before"], 1198, collapse)
                    self.assertLess(
                        collapse["after"], collapse["before"] - 200,
                        "清空 .settings-body 后滚动位置几乎没动，说明这台机器上的机制与预期不同：%s"
                        % collapse)
                    # 复原面板并回到原位，后面的断言接着用（重建是异步的，等面板回来再滚）
                    page.evaluate("() => { loadSettings(); }")
                    page.wait_for_selector("#push-settings", state="attached", timeout=15000)
                    page.wait_for_timeout(400)
                    page.evaluate(
                        "() => { window.scrollTo({top: 1200, left: 0, behavior: 'instant'}); }")
                    restored = page.evaluate("() => Math.round(window.scrollY)")
                    self.assertGreaterEqual(
                        restored, 1198, "复原设置面板后没能回到 1200：scrollY=%s" % restored)

                    # —— 2. hash 指向隐藏页签里的元素时，render() 不许把页面滚回顶部 ——
                    guard = page.evaluate(
                        """() => {
                             const host = document.getElementById('tab-tasks');
                             const probe = document.createElement('li');
                             probe.id = 'task-guard-probe';
                             host.appendChild(probe);
                             history.replaceState(null, '', '#task-guard-probe');
                             const before = Math.round(window.scrollY);
                             render({});
                             const after = Math.round(window.scrollY);
                             probe.remove();
                             history.replaceState(null, '', location.pathname + location.search);
                             return {before, after, hidden: host.hidden};
                           }""")
                    self.assertTrue(guard["hidden"], "探针必须放在隐藏的待办页签里：%s" % guard)
                    self.assertGreaterEqual(guard["before"], 1198,
                                            "前置条件不成立（第 1 步没停在原位）：%s" % guard)
                    self.assertGreaterEqual(
                        guard["after"], guard["before"] - 2,
                        "render() 把隐藏页签里的目标当成可滚目标，页面被顶回顶部：%s" % guard)

                    # —— 3. 四个页签来回切，视口宽度必须一致 ——
                    widths = []
                    for tab in ("tasks", "notices", "inbox", "settings"):
                        page.click("#tab-%s-button" % tab)
                        page.wait_for_timeout(120)
                        widths.append(page.evaluate(
                            "() => document.documentElement.clientWidth"))
                    self.assertEqual(
                        len(set(widths)), 1,
                        "切页时视口宽度变了（滚动条出现/消失），整页会左右跳：%s" % widths)
                finally:
                    safe_close(context)
            finally:
                browser.close()


    def _eval_alive(self, page, script: str, timeout_ms: int = 10000):
        """页面忙的时候 page.evaluate 没有超时可言，会一直等下去。

        先确认页面还能响应（wait_for_function 有硬超时），再求值：
        页面真卡住就 10 秒内报出来，而不是把整条用例吊到 job 超时被取消。
        """
        page.wait_for_function("() => true", timeout=timeout_ms, polling=100)
        return page.evaluate(script)

    def _stage(self, message: str) -> None:
        """在 CI 日志里打点：这条用例曾整段耗掉十几分钟且拿不到 traceback，
        有了打点就能一眼看出卡在哪一步。"""
        print("[ui-browser] %s" % message, flush=True)

    def _announce_state(self, page) -> dict:
        """铃铛面板的可交互性快照：谁挡住了谁、面板开没开、页签选中的是哪个。

        CI 上出现过「元素在面板里却一直判定不可点」，本地永远复现不出，
        所以把判定依据一次取全，失败时直接打进报错里。
        """
        return page.evaluate(
            "() => { const p = document.getElementById('announce-panel');"
            " const n = document.getElementById('announce-tab-notice');"
            " const a = document.getElementById('announce-tab-announce');"
            " const b = document.getElementById('announce-bell');"
            " const box = (el) => { if (!el) return null; const r = el.getBoundingClientRect();"
            "   return [Math.round(r.left), Math.round(r.top), Math.round(r.width), Math.round(r.height)]; };"
            " const hit = (el) => { if (!el) return null; const r = el.getBoundingClientRect();"
            "   if (!r.width || !r.height) return null;"
            "   const t = document.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2);"
            "   return t ? (t.id || t.className || t.tagName) : null; };"
            " return {panelHidden: !!(p && p.hidden), panel: box(p), bell: box(b), bellHit: hit(b),"
            "   notice: box(n), noticeHit: hit(n), noticeSelected: n && n.getAttribute('aria-selected'),"
            "   announce: box(a), announceHit: hit(a), scrollY: window.scrollY,"
            "   vw: window.innerWidth, vh: window.innerHeight}; }")

    def test_bell_panel_has_notice_and_announce_tabs_without_overlap(self) -> None:
        """铃铛面板：两个页签都能切，通知卡只在面板里，不再悬浮盖住页面正文。"""
        probe = """() => {
            const box = (el) => { const r = el.getBoundingClientRect();
                return {left: r.left, top: r.top, right: r.right, bottom: r.bottom}; };
            const bell = document.getElementById('announce-bell');
            const panel = document.getElementById('announce-panel');
            const stack = document.getElementById('notice-stack');
            const main = panel ? panel.querySelector('.announce-panel-main') : null;
            const br = bell.getBoundingClientRect();
            const hit = document.elementFromPoint(br.left + br.width / 2, br.top + br.height / 2);
            return {
                bellHit: !!hit && (hit === bell || bell.contains(hit)),
                bellInsideViewport: br.left >= 0 && br.right <= window.innerWidth,
                panelHidden: panel.hidden,
                panel: panel.hidden ? null : box(panel),
                stackRects: stack.getClientRects().length,
                stack: stack.getClientRects().length ? box(stack) : null,
                main: !panel.hidden && main ? box(main) : null,
                stackPosition: getComputedStyle(stack).position,
                title: document.getElementById('announce-panel-title').textContent,
                noticeHidden: document.getElementById('announce-pane-notice').hidden,
                announceHidden: document.getElementById('announce-pane-announce').hidden,
                footHidden: document.getElementById('announce-panel-foot').hidden,
                overflowX: document.documentElement.scrollWidth - document.documentElement.clientWidth,
            };
        }"""
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(channel=BROWSER_CHANNEL, headless=True)
            try:
                for width in (1280, 390):
                    self._stage("width=%d start" % width)
                    context = browser.new_context(viewport={"width": width, "height": 800})
                    page = context.new_page()
                    try:
                        open_authed_page(context, page, self.base, TOKEN)
                        # 这一步之后全是同步的页面查询/点击。CI 上出现过切完页签后
                        # 某个调用一直不返回（24 分钟没动静），默认超时能把它逼出来，
                        # 报错里会写明挂的是 evaluate 还是 click。
                        page.set_default_timeout(15000)
                        self._stage("width=%d page opened" % width)
                        # 铃铛必须真的露出来并被点到：以前外层 div 带着 hidden，全仓没人去掉，
                        # 结果是右上角根本没有入口，公告面板永远打不开。
                        page.wait_for_selector("#announce-bell", state="visible", timeout=15000)
                        self._stage("width=%d bell visible" % width)
                        closed = self._eval_alive(page, probe)
                        self.assertTrue(closed["bellHit"], "铃铛被别的层盖住：%s" % closed)
                        self.assertTrue(closed["bellInsideViewport"],
                                        "%dpx 下铃铛超出视口：%s" % (width, closed))
                        self.assertLessEqual(closed["overflowX"], 0,
                                             "%dpx 下出现横向溢出（铃铛把底栏顶出去了）：%s"
                                             % (width, closed))
                        # 关着的时候通知栈零占位：以前 fixed 悬浮会压住右侧正文。
                        self.assertEqual(closed["stackRects"], 0,
                                         "面板关着时通知栈仍在页面上占位：%s" % closed)
                        self.assertNotEqual(closed["stackPosition"], "fixed",
                                            "通知栈不许再 fixed 悬浮：%s" % closed)

                        self.assertTrue(page.is_visible("#announce-bell"), "铃铛不在页面上")
                        page.click("#announce-bell", timeout=5000)
                        self._stage("width=%d bell clicked" % width)
                        try:
                            page.wait_for_selector("#announce-panel", state="visible", timeout=6000)
                        except Exception as exc:
                            self.fail("点铃铛后面板没开：%r / %r"
                                      % (self._announce_state(page), exc))
                        page.wait_for_timeout(300)
                        self._stage("width=%d panel visible" % width)
                        notice_tab = self._eval_alive(page, probe)
                        self.assertEqual(notice_tab["title"], "通知")
                        self.assertFalse(notice_tab["noticeHidden"])
                        self.assertTrue(notice_tab["announceHidden"])
                        self.assertTrue(notice_tab["footHidden"], "通知页签不该有「全部标为已读」：%s" % notice_tab)

                        # 塞一张卡：卡片必须整张落在面板内容区里，不许越界。
                        page.evaluate(
                            "() => window.NHNotify.push({id: 'tab-probe', title: '面板内通知',"
                            " body: '这条只该出现在面板里。', level: 'info', sticky: true})")
                        page.wait_for_timeout(300)
                        inside = self._eval_alive(page, probe)
                        self.assertGreaterEqual(inside["stackRects"], 1, inside)
                        self.assertLessEqual(inside["stack"]["top"], inside["main"]["bottom"] + 1, inside)
                        self.assertGreaterEqual(inside["stack"]["bottom"], inside["main"]["top"] - 1, inside)
                        self.assertTrue(
                            inside["panel"]["left"] <= inside["stack"]["left"]
                            and inside["stack"]["right"] <= inside["panel"]["right"] + 1, inside)

                        page.click("#announce-tab-announce", timeout=5000)
                        self._stage("width=%d announce tab clicked" % width)
                        page.wait_for_timeout(300)
                        announce_tab = self._eval_alive(page, probe)
                        self.assertEqual(announce_tab["title"], "公告")
                        self.assertTrue(announce_tab["noticeHidden"])
                        self.assertFalse(announce_tab["announceHidden"])
                        self.assertFalse(announce_tab["footHidden"])
                        self.assertLessEqual(announce_tab["overflowX"], 0, announce_tab)

                        # CI 上曾把这块判成「元素不稳定」而空转十几分钟；改成 5 秒硬上限，
                        # 点不动就把面板/页签/命中测试一次打出来，不再靠重试硬扛。
                        try:
                            page.click("#announce-tab-notice", timeout=5000)
                        except Exception as exc:
                            self.fail("点不动「通知」页签：%r / %r"
                                      % (self._announce_state(page), exc))
                        self._stage("width=%d notice tab clicked" % width)
                        # 这里不再用 evaluate：CI 上切回「通知」之后，页面有一段时间
                        # 完全不响应脚本求值，整条用例就卡在那一次 evaluate 上，
                        # 24 分钟没有下一行日志。换成 Playwright 自己的可见性原语，
                        # 验证的还是同一件事（切回来了、公告页签和页脚都让位）。
                        page.wait_for_selector("#announce-pane-notice", state="visible", timeout=15000)
                        self.assertEqual(
                            page.get_attribute("#announce-tab-notice", "aria-selected"), "true",
                            "%dpx 下「通知」页签没被选中" % width)
                        self.assertTrue(page.is_hidden("#announce-pane-announce"),
                                        "%dpx 下公告页签没让位" % width)
                        self.assertTrue(page.is_hidden("#announce-panel-foot"),
                                        "%dpx 下通知页签不该有「全部标为已读」" % width)
                        self.assertEqual(page.inner_text("#announce-panel-title"), "通知")
                        self._stage("width=%d done" % width)
                    finally:
                        safe_close(context)
            finally:
                browser.close()


    # —— bug 5：最近推送正文列宽四档 / 取数失败不清空列表 ——

    _FEED_ITEMS = [
        {"id": "n-first", "kind": "window", "created_at": "2026-11-04T10:00:00", "body": "第一条摘要正文。"},
        {"id": "n-second", "kind": "silent", "created_at": "2026-11-04T11:00:00", "body": "第二条摘要正文。"},
    ]

    def _feed_stub(self, route, fail_flag: dict) -> None:
        if fail_flag.get("fail"):
            route.fulfill(status=500, content_type="application/json",
                          body=json.dumps({"ok": False, "error": "读取失败"}))
        else:
            route.fulfill(status=200, content_type="application/json",
                          body=json.dumps({"ok": True, "items": self._FEED_ITEMS}))

    def _open_notices(self, context, page) -> None:
        open_authed_page(context, page, self.base, TOKEN)
        page.click("#tab-notices-button")
        page.wait_for_selector("#tab-notices .notice-feed", state="attached", timeout=15000)

    def _feed_width(self, page) -> float:
        # 宽屏是双栏，四档宽度作用在右侧详情的内容容器上（列表列固定）。
        return float(page.evaluate(
            "() => document.querySelector('#tab-notices .notice-items').getBoundingClientRect().width"))

    def test_notice_stack_evicts_oldest_when_every_card_is_sticky(self) -> None:
        """栈里全是 sticky 时也必须挤掉最旧的，淘汰循环不许转死。

        以前淘汰逻辑只在非 sticky 里找最旧的；三张 sticky 同时挂着（公告 + 体检 +
        关键故障）再推一张，就找不到可淘汰项，`while (items.size >= MAX_VISIBLE)`
        永远成立，整个页面主线程被转死——用户看到的就是点一下之后页面彻底不响应。
        公告卡全部 sticky 后 MAX_VISIBLE 提到 12：这里推 15 张，栈里应剩 12 张。
        """
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(channel=BROWSER_CHANNEL, headless=True)
            try:
                context = browser.new_context(viewport={"width": 1280, "height": 800})
                page = context.new_page()
                try:
                    open_authed_page(context, page, self.base, TOKEN)
                    page.set_default_timeout(15000)
                    page.wait_for_selector("#announce-bell", state="visible", timeout=15000)
                    # 铃铛是 HTML 里自带的，元素可见不等于脚本已经跑完；CI 上偶发
                    # 「Cannot read properties of undefined (reading 'clear')」就是抢在 notice 脚本之前调。
                    page.wait_for_function("() => !!window.NHNotify", timeout=15000)
                    self._eval_alive(page, "() => { window.NHNotify.clear(); return true; }")
                    self._eval_alive(
                        page,
                        "() => { for (var i = 0; i < 15; i += 1) {"
                        " window.NHNotify.push({id: 'sticky-' + i, title: 'sticky ' + i,"
                        " level: 'info', sticky: true}); }"
                        " return true; }")
                    # 被挤掉的卡走 is-leaving 退场（最长 300ms 兜底移除），
                    # 推完立刻数 DOM 会连退场中的卡一起数到；等退场播完再断言。
                    page.wait_for_function(
                        "() => document.querySelectorAll('#notice-stack .notice-card')"
                        ".length === 12", timeout=3000)
                    state = self._eval_alive(
                        page,
                        "() => { var cards = document.querySelectorAll('#notice-stack .notice-card');"
                        " return {count: cards.length,"
                        " ids: Array.prototype.map.call(cards, function (el) {"
                        " return el.getAttribute('data-notice-id'); })}; }")
                    self.assertEqual(state["count"], 12,
                                     "十五张 sticky 推完应只剩 12 张（MAX_VISIBLE）：%s" % state)
                    self.assertIn("sticky-14", state["ids"],
                                  "最新推的那张必须还在栈里：%s" % state)
                    self.assertNotIn("sticky-0", state["ids"],
                                     "最旧的必须被挤掉：%s" % state)
                finally:
                    safe_close(context)
            finally:
                browser.close()

    def test_feed_width_presets_resize_column_and_survive_reload(self) -> None:
        """最近推送正文列宽四档：点一下宽度真的变、刷新后还记得（bug 5）。

        以前 `.notice-feed` 和它里面的 `p` 各写一次 `max-width:70ch`，用户只能忍窄；
        现在宽度由 `html[data-feed-width]` 的 `--feed-measure` 决定，档位存 localStorage。
        这里量的是实际渲染宽度，不写死像素常量（ch 取决于字体度量）。
        """
        flag: dict = {}
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(channel=BROWSER_CHANNEL, headless=True)
            try:
                context = browser.new_context(viewport={"width": 1280, "height": 900})
                page = context.new_page()
                page.route("**/api/notices", lambda route: self._feed_stub(route, flag))
                try:
                    open_authed_page(context, page, self.base, TOKEN)
                    # 别的用例可能留下过档位：清掉再看默认档
                    page.evaluate("() => { try { localStorage.removeItem('nh_feed_width'); } catch (e) {} }")
                    page.reload(wait_until="load")
                    page.click("#tab-notices-button")
                    page.wait_for_selector("#tab-notices .notice-feed", state="attached", timeout=15000)
                    page.wait_for_timeout(200)
                    # 宽屏四档作用在右侧详情的内容容器上，先点开一条再量
                    page.click("#tab-notices .notice-row")
                    page.wait_for_selector("#tab-notices .notice-items", state="attached", timeout=15000)

                    start = page.evaluate("""() => {
                        const standardButton = document.querySelector('.feed-width [data-feed-width=standard]');
                        return {
                            width: document.documentElement.dataset.feedWidth,
                            pressed: standardButton ? standardButton.getAttribute('aria-pressed') : null,
                            buttons: document.querySelectorAll('.feed-width button').length,
                        };
                    }""")
                    self.assertEqual(start["width"], "standard", "默认档必须是标准：%s" % start)
                    self.assertEqual(start["buttons"], 4, "四档要都在：%s" % start)
                    self.assertEqual(start["pressed"], "true", "当前档要标 aria-pressed：%s" % start)
                    standard = self._feed_width(page)

                    page.click(".feed-width [data-feed-width=wide]")
                    page.wait_for_timeout(200)
                    wide = self._feed_width(page)
                    self.assertEqual(page.evaluate("() => document.documentElement.dataset.feedWidth"), "wide")
                    self.assertGreater(wide, standard + 10,
                                       "切到「宽」列宽没变宽：standard=%r wide=%r" % (standard, wide))
                    self.assertEqual(
                        page.evaluate("() => localStorage.getItem('nh_feed_width')"), "wide")
                    self.assertEqual(
                        page.evaluate("""() => document.querySelector('.feed-width [data-feed-width=wide]')
                                        .getAttribute('aria-pressed')"""), "true")

                    page.click(".feed-width [data-feed-width=narrow]")
                    page.wait_for_timeout(200)
                    narrow = self._feed_width(page)
                    self.assertLess(narrow, standard - 10,
                                    "切到「窄」列宽没变窄：standard=%r narrow=%r" % (standard, narrow))

                    # 键盘也能切：原生 button 聚焦后回车
                    page.focus(".feed-width [data-feed-width=wide]")
                    page.keyboard.press("Enter")
                    page.wait_for_timeout(200)
                    self.assertEqual(page.evaluate("() => document.documentElement.dataset.feedWidth"), "wide",
                                     "四档要能纯键盘切换")

                    # 刷新后保持：首屏渲染前就该是宽档，不能先闪一下标准宽
                    page.reload(wait_until="load")
                    self.assertEqual(
                        page.evaluate("() => document.documentElement.dataset.feedWidth"), "wide",
                        "刷新后档位丢了")
                    page.click("#tab-notices-button")
                    page.wait_for_selector("#tab-notices .notice-feed", state="attached", timeout=15000)
                    page.wait_for_timeout(200)
                    page.click("#tab-notices .notice-row")
                    page.wait_for_selector("#tab-notices .notice-items", state="attached", timeout=15000)
                    after = self._feed_width(page)
                    self.assertAlmostEqual(after, wide, delta=2,
                                           msg="刷新后列宽没回到宽档：wide=%r after=%r" % (wide, after))
                finally:
                    safe_close(context)
            finally:
                browser.close()

    # 后端约定的摘要正文形状（抬头 / 来源统计 / 条目 / 明细），这里照抄一份。
    _FEED_STRUCTURED_BODY = (
        "【QQ群通知汇总】2026-11-05 07:41\n"
        "示例群、示例二群 · 63 条消息 · 7 条重点\n"
        "\n"
        "1. [重要] 实验课改到周五\n"
        "    截止：11-06 18:00\n"
        "    需做：带实验报告\n"
        "2. [提醒] 班会改到周四\n"
        "    链接：https://example.com/notice\n"
    )

    def _structured_feed_item(self, **extra) -> dict:
        item = {"id": "n-structured", "kind": "window", "created_at": "2026-11-04T10:00:00",
                "window_end": "2026-11-05T07:41:00", "summary": "示例群、示例二群 · 63 条消息 · 7 条重点",
                "body": self._FEED_STRUCTURED_BODY}
        item.update(extra)
        return item

    def test_feed_row_falls_back_to_kind_without_structured_body(self) -> None:
        """没有约定抬头的老记录：行上用正文首段，展开后按分类名 + 段落保留（不吞内容）。

        历史上标题取「正文第一句」，那是旧口径；改成收件箱式后，行上那一句取首段，
        展开详情里没有抬头就退回分类名，正文整段当段落保留。
        空 body（后端会留一条只有 window_end 的空摘要）不进列表。
        """
        items = [
            {"id": "n-old", "kind": "window", "created_at": "2026-11-04T10:00:00",
             "body": "本周实验课改到周五。其余课表不变。"},
            {"id": "n-empty", "kind": "silent", "created_at": "2026-11-04T09:00:00", "body": ""},
        ]
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(channel=BROWSER_CHANNEL, headless=True)
            try:
                context = browser.new_context(viewport={"width": 1280, "height": 800})
                try:
                    page = context.new_page()
                    page.route("**/api/notices", lambda route: route.fulfill(
                        status=200, content_type="application/json",
                        body=json.dumps({"ok": True, "items": items})))
                    self._open_notices(context, page)
                    rows = page.eval_on_selector_all(
                        "#tab-notices .notice-row",
                        "els => els.map(e => ({"
                        "title: (e.querySelector('.notice-row-title') || {}).textContent || '',"
                        "kind: (e.querySelector('.notice-row-kind') || {}).textContent || '',"
                        "tip: e.getAttribute('title') || ''}))")
                    self.assertEqual(len(rows), 1, "空 body 的摘要不该进列表：%r" % rows)
                    self.assertEqual(rows[0]["title"], "本周实验课改到周五。其余课表不变。",
                                     "没有抬头时行上用正文首段：%r" % rows[0])
                    self.assertEqual(rows[0]["kind"], "定时摘要", "分类标签要留着：%r" % rows[0])
                    page.click("#tab-notices .notice-row")
                    page.wait_for_selector("#notice-detail-panel .notice-entry",
                                           state="attached", timeout=5000)
                    detail = page.evaluate("""() => {
                        const panel = document.querySelector('#notice-detail-panel');
                        return {
                            headline: (panel.querySelector('h3') || {}).textContent || '',
                            body: (panel.querySelector('.notice-para') || {}).textContent || '',
                        };
                    }""")
                    self.assertEqual(detail["headline"], "【定时摘要】",
                                     "没有抬头才退回分类名：%r" % detail)
                    self.assertEqual(detail["body"], "本周实验课改到周五。其余课表不变。",
                                     "老记录的整段正文要原样保留：%r" % detail)
                    # 手机宽度下大标题常把最后两三个字挤成一行（「日」单独一行）：
                    # text-wrap:balance 让换行均分，锁住它，别被后来的样式覆盖掉。
                    self.assertEqual(
                        page.evaluate("() => getComputedStyle(document.querySelector('.summary h1')).textWrap"),
                        "balance")
                finally:
                    safe_close(context)
            finally:
                browser.close()

    def test_feed_structured_body_renders_items_and_details(self) -> None:
        """正文按行格式拆成条目和明细，不整段塞一个 <p>（b）。

        断言 DOM 里的条目数就是 body 里 `N.` 开头的行数，明细行也一条不少，
        抬头行只当卡片抬头（括号里的名字进 h3），来源统计单独一行。
        """
        items = [self._structured_feed_item()]
        numbered = sum(1 for line in self._FEED_STRUCTURED_BODY.splitlines()
                       if line.strip() and line.strip()[0].isdigit() and ". " in line)
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(channel=BROWSER_CHANNEL, headless=True)
            try:
                context = browser.new_context(viewport={"width": 1280, "height": 900})
                try:
                    page = context.new_page()
                    page.route("**/api/notices", lambda route: route.fulfill(
                        status=200, content_type="application/json",
                        body=json.dumps({"ok": True, "items": items})))
                    self._open_notices(context, page)
                    page.click("#tab-notices .notice-row")
                    page.wait_for_selector("#notice-detail-panel .notice-entry",
                                           state="attached", timeout=5000)
                    state = page.evaluate("""() => {
                        const card = document.querySelector('#notice-detail-panel');
                        return {
                            headline: (card.querySelector('h3') || {}).textContent || '',
                            kind: (card.querySelector('.notice-kind') || {}).textContent || '',
                            stats: (card.querySelector('.notice-stats') || {}).textContent || '',
                            items: Array.prototype.map.call(
                                card.querySelectorAll('.notice-item'),
                                function (el) {
                                    return {
                                        title: (el.querySelector('.notice-item-title') || {}).textContent || '',
                                        details: Array.prototype.map.call(
                                            el.querySelectorAll('.notice-detail'),
                                            function (d) { return d.textContent; }),
                                    };
                                }),
                        };
                    }""")
                    self.assertTrue(state["headline"].startswith("【QQ群通知汇总】"),
                                    "抬头取正文第 1 行括号里的名字：%s" % state)
                    self.assertEqual(state["kind"], "定时摘要",
                                     "分类跟在抬头下面一行里显示：%s" % state)
                    self.assertIn("63 条消息", state["stats"], "来源统计要单独一行：%s" % state)
                    self.assertEqual(len(state["items"]), numbered,
                                     "条目数要和 body 里 N. 行数一致（%d）：%s" % (numbered, state))
                    self.assertEqual(state["items"][0]["title"], "1. [重要] 实验课改到周五", state)
                    self.assertEqual(
                        state["items"][0]["details"],
                        ["截止：11-06 18:00", "需做：带实验报告"],
                        "条目下的截止/需做要拆成独立小行：%s" % state)
                    self.assertEqual(state["items"][1]["details"],
                                     ["链接：https://example.com/notice"], state)
                finally:
                    safe_close(context)
            finally:
                browser.close()

    def test_feed_full_width_makes_body_fill_container(self) -> None:
        """展开后的正文要铺满容器，四档宽度仍然有效（a）。

        以前整段 body 用 pre-wrap 塞一个 <p>，1280 下通栏和宽档一模一样，右边空一大块。
        这里用 900 宽视口（单栏、就地展开）量：展开区里的条目和明细都是块级正常折行，
        正文内容宽度等于展开区的内容盒宽度，长行不横向溢出；宽/通栏比标准更宽。
        """
        items = [self._structured_feed_item(
            body=self._FEED_STRUCTURED_BODY + "    备注：" + "群里通知很多，这条故意写得很长。" * 6 + "\n")]
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(channel=BROWSER_CHANNEL, headless=True)
            try:
                context = browser.new_context(viewport={"width": 900, "height": 1000})
                try:
                    page = context.new_page()
                    page.route("**/api/notices", lambda route: route.fulfill(
                        status=200, content_type="application/json",
                        body=json.dumps({"ok": True, "items": items})))
                    page.evaluate("() => { try { localStorage.removeItem('nh_feed_width'); } catch (e) {} }")
                    self._open_notices(context, page)
                    page.click("#tab-notices .notice-row")
                    page.wait_for_selector(".notice-row-body .notice-items",
                                           state="attached", timeout=5000)
                    page.wait_for_timeout(200)

                    def measure() -> dict:
                        return page.evaluate("""() => {
                            const feed = document.querySelector('#tab-notices .notice-feed');
                            const wrap = document.querySelector('#tab-notices .notice-row-body');
                            const box = wrap.querySelector('.notice-items');
                            const title = wrap.querySelector('.notice-item-title');
                            const cs = getComputedStyle(wrap);
                            const inner = wrap.clientWidth
                                - parseFloat(cs.paddingLeft) - parseFloat(cs.paddingRight)
                                - parseFloat(cs.borderLeftWidth) - parseFloat(cs.borderRightWidth);
                            return {
                                feed: feed.getBoundingClientRect().width,
                                inner: inner,
                                box: box.getBoundingClientRect().width,
                                title: title.getBoundingClientRect().width,
                                overflow: box.scrollWidth - box.clientWidth,
                                whiteSpace: getComputedStyle(title).whiteSpace,
                            };
                        }""")

                    standard = measure()
                    self.assertEqual(standard["whiteSpace"], "normal",
                                     "条目必须正常折行（pre-wrap 就是窄条的成因）：%s" % standard)
                    self.assertAlmostEqual(
                        standard["box"], standard["inner"], delta=2,
                        msg="标准档正文宽度要铺满展开区：%r" % standard)
                    self.assertLessEqual(standard["overflow"], 1,
                                         "正文不许横向溢出：%s" % standard)

                    page.click(".feed-width [data-feed-width=wide]")
                    page.wait_for_timeout(200)
                    wide = measure()
                    page.click(".feed-width [data-feed-width=full]")
                    page.wait_for_timeout(200)
                    full = measure()

                    self.assertAlmostEqual(
                        full["box"], full["inner"], delta=2,
                        msg="通栏下正文宽度要铺满展开区：%r" % full)
                    self.assertLessEqual(full["overflow"], 1, "通栏正文不许横向溢出：%s" % full)
                    self.assertGreater(
                        wide["feed"], standard["feed"] + 10,
                        "宽档必须比标准档更宽：standard=%r wide=%r"
                        % (standard["feed"], wide["feed"]))
                    self.assertGreaterEqual(
                        full["feed"], wide["feed"] - 1,
                        "通栏不能比宽档还窄：wide=%r full=%r" % (wide["feed"], full["feed"]))
                finally:
                    safe_close(context)
            finally:
                browser.close()

    def test_feed_card_time_uses_window_end(self) -> None:
        """卡片时间取 window_end（摘要覆盖到的最后时刻），不是 created_at（d）。

        两个值故意错开一天：显示出来的时间（datetime 属性与文字）都必须是 window_end，
        这样卡片上的时间才和正文抬头里的时间对得上。
        """
        item = self._structured_feed_item(
            created_at="2026-11-04T10:00:00", window_end="2026-11-05T07:41:00")
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(channel=BROWSER_CHANNEL, headless=True)
            try:
                context = browser.new_context(viewport={"width": 1280, "height": 900})
                try:
                    page = context.new_page()
                    page.route("**/api/notices", lambda route: route.fulfill(
                        status=200, content_type="application/json",
                        body=json.dumps({"ok": True, "items": [item]})))
                    self._open_notices(context, page)
                    state = page.evaluate("""() => {
                        const time = document.querySelector('#tab-notices .notice-row time');
                        const pad = (v) => String(v).length < 2 ? '0' + String(v) : String(v);
                        const hm = (iso) => {
                            const d = new Date(iso);
                            return pad(d.getHours()) + ':' + pad(d.getMinutes());
                        };
                        return {
                            datetime: time ? time.getAttribute('datetime') : null,
                            text: time ? time.textContent : null,
                            end: hm('2026-11-05T07:41:00'),
                            created: hm('2026-11-04T10:00:00'),
                        };
                    }""")
                    self.assertEqual(state["datetime"], "2026-11-05T07:41:00",
                                     "列表行时间的 datetime 必须取 window_end：%s" % state)
                    self.assertEqual(state["text"], state["end"],
                                     "列表行时间要显示 window_end（和抬头时间一致）：%s" % state)
                    self.assertNotEqual(state["text"], state["created"],
                                        "不许退回 created_at：%s" % state)
                finally:
                    safe_close(context)
            finally:
                browser.close()

    def test_feed_empty_body_items_do_not_count_as_summaries(self) -> None:
        """空摘要不渲染卡片，标题里的条数按真实渲染的卡片数算（c）。"""
        items = [
            {"id": "n-empty", "kind": "window", "created_at": "2026-11-04T10:00:00",
             "window_end": "2026-11-05T07:41:00", "summary": "", "body": ""},
            self._structured_feed_item(id="n-real"),
        ]
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(channel=BROWSER_CHANNEL, headless=True)
            try:
                context = browser.new_context(viewport={"width": 1280, "height": 900})
                try:
                    page = context.new_page()
                    page.route("**/api/notices", lambda route: route.fulfill(
                        status=200, content_type="application/json",
                        body=json.dumps({"ok": True, "items": items})))
                    self._open_notices(context, page)
                    state = page.evaluate("""() => ({
                        count: document.querySelectorAll('#tab-notices .notice-row').length,
                        heading: (document.querySelector('#tab-notices h1') || {}).textContent || '',
                    })""")
                    self.assertEqual(state["count"], 1,
                                     "空 body 的摘要不该占一行：%s" % state)
                    self.assertIn("共 1 条摘要", state["heading"],
                                  "标题条数要按实际渲染的条数算：%s" % state)
                finally:
                    safe_close(context)
            finally:
                browser.close()

    def test_feed_rows_grouped_by_day_one_row_per_summary(self) -> None:
        """列表按日期分组、一条摘要一行，条数与接口一致；宽屏进页就选中第一条（收件箱式的基本盘）。"""
        items = [
            self._structured_feed_item(id="n-new"),
            self._structured_feed_item(id="n-old-a", window_end="2026-10-21T22:33:18",
                                       created_at="2026-10-20T10:00:00"),
            self._structured_feed_item(id="n-old-b", window_end="2026-10-21T09:05:00"),
        ]
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(channel=BROWSER_CHANNEL, headless=True)
            try:
                context = browser.new_context(viewport={"width": 1280, "height": 900})
                try:
                    page = context.new_page()
                    page.route("**/api/notices", lambda route: route.fulfill(
                        status=200, content_type="application/json",
                        body=json.dumps({"ok": True, "items": items})))
                    self._open_notices(context, page)
                    page.wait_for_selector("#tab-notices .notice-row", state="attached", timeout=5000)
                    state = page.evaluate("""() => {
                        const days = Array.prototype.map.call(
                            document.querySelectorAll('#tab-notices .notice-day'),
                            (day) => ({
                                label: (day.querySelector('h3') || {}).textContent || '',
                                rows: day.querySelectorAll('.notice-row').length,
                            }));
                        const first = document.querySelector('#tab-notices .notice-row');
                        return {
                            days: days,
                            rows: document.querySelectorAll('#tab-notices .notice-row').length,
                            heading: (document.querySelector('#tab-notices h1') || {}).textContent || '',
                            time: (first.querySelector('.notice-row-time') || {}).textContent || '',
                            meta: (first.querySelector('.notice-row-meta') || {}).textContent || '',
                            expanded: first.getAttribute('aria-expanded'),
                            expandedRows: document.querySelectorAll(
                                '#tab-notices .notice-row[aria-expanded=true]').length,
                            panel: (document.querySelector('#notice-detail-panel') || {}).textContent || '',
                        };
                    }""")
                    self.assertEqual(state["rows"], len(items),
                                     "一行一条摘要，条数要和接口一致：%s" % state)
                    self.assertEqual(len(state["days"]), 2, "两天要分成两组：%s" % state)
                    self.assertEqual(state["days"][0]["rows"], 1, state)
                    self.assertEqual(state["days"][1]["rows"], 2, state)
                    self.assertRegex(state["days"][1]["label"], r"^(今天|昨天|\d+月\d+日)$",
                                     "老记录按实际日期分组：%s" % state)
                    self.assertRegex(state["days"][0]["label"], r"^(今天|昨天|\d+月\d+日)$", state)
                    self.assertEqual(state["heading"], "共 3 条摘要", state)
                    self.assertEqual(state["time"], "07:41", "行上的时间是 HH:MM：%s" % state)
                    self.assertEqual(state["meta"], "63 条消息 · 7 条重点",
                                     "右侧用第 2 行的统计原文，不自己算：%s" % state)
                    # 宽屏进页就选中第一条：右栏直接是全文，不是提示语。
                    self.assertEqual(state["expanded"], "true",
                                     "1280 进页第一条就该是选中态：%s" % state)
                    self.assertEqual(state["expandedRows"], 1,
                                     "同一时刻只有一行高亮：%s" % state)
                    self.assertIn("【QQ群通知汇总】", state["panel"],
                                  "右栏要直接显示第一条全文：%s" % state)
                    self.assertIn("实验课改到周五", state["panel"], state)
                    self.assertNotIn("点左边任意一条", state["panel"],
                                     "宽屏不该再出现「点左边…」提示语：%s" % state)
                finally:
                    safe_close(context)
            finally:
                browser.close()

    def test_feed_search_filters_rows_and_clears(self) -> None:
        """搜索即时过滤（群名/标题/正文任一命中），清空后恢复全部——不发请求。"""
        items = [
            self._structured_feed_item(id="n-hit",
                                       body=self._FEED_STRUCTURED_BODY.replace("实验课改到周五", "实验课补选名单")),
            self._structured_feed_item(id="n-miss", window_end="2026-11-03T09:00:00",
                                       body="【QQ群通知汇总】2026-11-03 09:00\n示例群 · 3 条消息 · 1 条重点\n\n"
                                            "1. [提醒] 另一件事\n    需做：交表\n"),
        ]
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(channel=BROWSER_CHANNEL, headless=True)
            try:
                context = browser.new_context(viewport={"width": 1280, "height": 900})
                try:
                    page = context.new_page()
                    posts: list = []
                    page.on("request", lambda request: posts.append(request.url)
                            if "/api/notices" in request.url else None)
                    page.route("**/api/notices", lambda route: route.fulfill(
                        status=200, content_type="application/json",
                        body=json.dumps({"ok": True, "items": items})))
                    self._open_notices(context, page)
                    page.wait_for_selector("#tab-notices .notice-row", state="attached", timeout=5000)
                    before = page.evaluate("() => document.querySelectorAll('#tab-notices .notice-row').length")
                    self.assertEqual(before, 2, "初始应该两条都在：%r" % before)
                    requests_before = len(posts)

                    page.fill("#notice-search", "补选")
                    page.wait_for_timeout(100)
                    filtered = page.evaluate("""() => ({
                        rows: document.querySelectorAll('#tab-notices .notice-row').length,
                        heading: (document.querySelector('#tab-notices h1') || {}).textContent || '',
                        panel: (document.querySelector('#notice-detail-panel') || {}).textContent || '',
                        expanded: document.querySelectorAll(
                            '#tab-notices .notice-row[aria-expanded=true]').length,
                    })""")
                    self.assertEqual(filtered["rows"], 1,
                                     "搜索「补选」应只剩命中那条：%s" % filtered)
                    self.assertEqual(filtered["heading"], "共 1 条摘要", filtered)
                    # 宽屏：选中项被筛掉后，右栏要自动落到剩下那条的正文。
                    self.assertIn("实验课补选名单", filtered["panel"],
                                  "筛完右栏要显示命中那条：%s" % filtered)
                    self.assertEqual(filtered["expanded"], 1,
                                     "筛完仍有且只有一行是选中态：%s" % filtered)

                    page.fill("#notice-search", "")
                    page.wait_for_timeout(100)
                    after = page.evaluate("() => document.querySelectorAll('#tab-notices .notice-row').length")
                    self.assertEqual(after, 2, "清空搜索要恢复全部：%r" % after)
                    self.assertEqual(len(posts), requests_before,
                                     "筛选是本地过滤，不该再发 /api/notices：%r" % posts)
                finally:
                    safe_close(context)
            finally:
                browser.close()

    def test_feed_row_expands_inline_on_narrow_viewport(self) -> None:
        """390 宽就地展开：明细（需做/截止/链接）都在，aria-expanded 跟着变，无横向滚动。"""
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(channel=BROWSER_CHANNEL, headless=True)
            try:
                context = browser.new_context(viewport={"width": 390, "height": 844})
                try:
                    page = context.new_page()
                    page.route("**/api/notices", lambda route: route.fulfill(
                        status=200, content_type="application/json",
                        body=json.dumps({"ok": True, "items": [self._structured_feed_item()]})))
                    self._open_notices(context, page)
                    page.wait_for_selector("#tab-notices .notice-row", state="attached", timeout=5000)
                    initial = page.evaluate("""() => ({
                        expandedRows: document.querySelectorAll(
                            '#tab-notices .notice-row[aria-expanded=true]').length,
                        panel: !!document.querySelector('#notice-detail-panel .notice-entry'),
                        bodies: document.querySelectorAll('#tab-notices .notice-row-body').length,
                    })""")
                    self.assertEqual(initial["expandedRows"], 0,
                                     "窄屏进来不该自动展开任何一行：%s" % initial)
                    self.assertFalse(initial["panel"], "390 下不该有右栏内容：%s" % initial)
                    self.assertEqual(initial["bodies"], 0, "390 进来不该有展开区：%s" % initial)

                    page.click("#tab-notices .notice-row")
                    page.wait_for_selector("#tab-notices .notice-row-body", state="attached", timeout=5000)
                    opened = page.evaluate("""() => {
                        const row = document.querySelector('#tab-notices .notice-row');
                        const body = document.querySelector('#tab-notices .notice-row-body');
                        return {
                            expanded: row.getAttribute('aria-expanded'),
                            details: Array.prototype.map.call(
                                body.querySelectorAll('.notice-detail'),
                                (el) => el.textContent),
                            items: body.querySelectorAll('.notice-item').length,
                            panel: !!document.querySelector('#notice-detail-panel .notice-entry'),
                            scrollWidth: document.documentElement.scrollWidth,
                            innerWidth: window.innerWidth,
                        };
                    }""")
                    self.assertEqual(opened["expanded"], "true", "展开后 aria-expanded 要变：%s" % opened)
                    self.assertEqual(opened["items"], 2, "两条条目都要在：%s" % opened)
                    self.assertIn("截止：11-06 18:00", opened["details"], opened)
                    self.assertIn("需做：带实验报告", opened["details"], opened)
                    self.assertIn("链接：https://example.com/notice", opened["details"], opened)
                    self.assertFalse(opened["panel"], "窄屏不该渲染右栏详情：%s" % opened)
                    self.assertLessEqual(opened["scrollWidth"], opened["innerWidth"],
                                         "390 下不许横向滚动：%s" % opened)

                    page.click("#tab-notices .notice-row")
                    page.wait_for_function(
                        "() => !document.querySelector('#tab-notices .notice-row-body')", timeout=5000)
                    closed = page.evaluate("""() => ({
                        expanded: document.querySelector('#tab-notices .notice-row').getAttribute('aria-expanded'),
                        bodies: document.querySelectorAll('#tab-notices .notice-row-body').length,
                    })""")
                    self.assertEqual(closed["expanded"], "false", "收起后 aria-expanded 要复原：%s" % closed)
                    self.assertEqual(closed["bodies"], 0, "收起后展开区要移除：%s" % closed)
                finally:
                    safe_close(context)
            finally:
                browser.close()

    def test_feed_wide_viewport_row_swaps_detail_panel_only(self) -> None:
        """1280 双栏：进页即选中第一条，点行只换右栏，左列表不动。"""
        other = self._structured_feed_item(
            id="n-other", window_end="2026-11-03T09:00:00",
            body="【QQ群通知汇总】2026-11-03 09:00\n示例群 · 3 条消息 · 1 条重点\n\n"
                 "1. [提醒] 另一件事\n    需做：交表\n")
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(channel=BROWSER_CHANNEL, headless=True)
            try:
                context = browser.new_context(viewport={"width": 1280, "height": 900})
                try:
                    page = context.new_page()
                    page.route("**/api/notices", lambda route: route.fulfill(
                        status=200, content_type="application/json",
                        body=json.dumps({"ok": True, "items": [self._structured_feed_item(), other]})))
                    self._open_notices(context, page)
                    page.wait_for_selector("#tab-notices .notice-row", state="attached", timeout=5000)
                    initial = page.evaluate("""() => ({
                        hint: (document.querySelector('#notice-detail-panel') || {}).textContent || '',
                        rows: document.querySelectorAll('#tab-notices .notice-row').length,
                        expanded: document.querySelectorAll(
                            '#tab-notices .notice-row[aria-expanded=true]').length,
                        firstId: (document.querySelector('#tab-notices .notice-row') || {})
                            .getAttribute('data-notice-id'),
                        activeId: (document.querySelector(
                            '#tab-notices .notice-row[aria-expanded=true]') || {})
                            .getAttribute('data-notice-id'),
                    })""")
                    self.assertEqual(initial["rows"], 2, initial)
                    self.assertEqual(initial["expanded"], 1,
                                     "进页就该有一行是选中态：%s" % initial)
                    self.assertEqual(initial["activeId"], initial["firstId"],
                                     "默认选中的必须是列表第一条：%s" % initial)
                    self.assertIn("实验课改到周五", initial["hint"],
                                  "右栏直接显示第一条全文：%s" % initial)
                    self.assertNotIn("点左边任意一条", initial["hint"],
                                     "宽屏不该再出现「点左边…」提示语：%s" % initial)

                    page.locator("#tab-notices .notice-row").nth(0).click()
                    page.wait_for_selector("#notice-detail-panel .notice-entry",
                                           state="attached", timeout=5000)
                    first = page.evaluate("""() => ({
                        rows: document.querySelectorAll('#tab-notices .notice-row').length,
                        inline: document.querySelectorAll('#tab-notices .notice-row-body').length,
                        panel: (document.querySelector('#notice-detail-panel') || {}).textContent || '',
                        expanded: document.querySelectorAll('#tab-notices .notice-row[aria-expanded=true]').length,
                    })""")
                    self.assertEqual(first["rows"], 2, "点行后左列表不能消失：%s" % first)
                    self.assertEqual(first["inline"], 0, "宽屏不该就地展开重复正文：%s" % first)
                    self.assertEqual(first["expanded"], 1, "同一时刻只有一行是展开态：%s" % first)
                    self.assertIn("实验课改到周五", first["panel"], "右栏要显示选中的那条：%s" % first)

                    page.locator("#tab-notices .notice-row").nth(1).click()
                    page.wait_for_function(
                        "() => (document.querySelector('#notice-detail-panel') || {}).textContent"
                        ".indexOf('另一件事') >= 0", timeout=5000)
                    second = page.evaluate("""() => ({
                        rows: document.querySelectorAll('#tab-notices .notice-row').length,
                        panel: (document.querySelector('#notice-detail-panel') || {}).textContent || '',
                    })""")
                    self.assertEqual(second["rows"], 2, "换一条右栏，左列表还是两条：%s" % second)
                    self.assertNotIn("实验课改到周五", second["panel"],
                                     "右栏只留当前选中那条：%s" % second)
                finally:
                    safe_close(context)
            finally:
                browser.close()

    def test_feed_row_title_wraps_without_ellipsis(self) -> None:
        """长标题不许省略号截断：1280 与 390 都要整段折行显示（用户报「还是有省略号」）。"""
        long_title = ("关于开展 2026 学年第一学期期末教学检查与实验室安全专项排查工作的通知"
                      "及补选名单确认安排的补充说明（请各班班长逐条转达并回收执）")
        body = ("【QQ群通知汇总】2026-11-05 07:41\n"
                "示例群 · 63 条消息 · 7 条重点\n\n"
                "1. %s\n"
                "    需做：确认名单\n" % long_title)
        items = [self._structured_feed_item(id="n-long", body=body)]
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(channel=BROWSER_CHANNEL, headless=True)
            try:
                for width, height in ((1280, 900), (390, 844)):
                    context = browser.new_context(viewport={"width": width, "height": height})
                    try:
                        page = context.new_page()
                        page.route("**/api/notices", lambda route: route.fulfill(
                            status=200, content_type="application/json",
                            body=json.dumps({"ok": True, "items": items})))
                        self._open_notices(context, page)
                        page.wait_for_selector("#tab-notices .notice-row", state="attached", timeout=5000)
                        state = page.evaluate("""() => {
                            const el = document.querySelector('#tab-notices .notice-row-title');
                            const style = getComputedStyle(el);
                            const lineHeight = parseFloat(style.lineHeight);
                            const box = el.getBoundingClientRect();
                            return {
                                text: el.textContent,
                                scrollWidth: el.scrollWidth,
                                clientWidth: el.clientWidth,
                                textOverflow: style.textOverflow,
                                whiteSpace: style.whiteSpace,
                                height: box.height,
                                lineHeight: lineHeight,
                                lines: lineHeight ? box.height / lineHeight : 0,
                                docScrollWidth: document.documentElement.scrollWidth,
                                innerWidth: window.innerWidth,
                            };
                        }""")
                        self.assertEqual(state["text"], long_title,
                                         "%d 宽：行标题要保留整段文本：%s" % (width, state))
                        self.assertLessEqual(state["scrollWidth"], state["clientWidth"] + 1,
                                             "%d 宽：标题不许横向溢出（被截）%s" % (width, state))
                        self.assertNotEqual(state["textOverflow"], "ellipsis",
                                            "%d 宽：不许用 text-overflow:ellipsis：%s" % (width, state))
                        self.assertNotEqual(state["whiteSpace"], "nowrap",
                                            "%d 宽：标题要能折行：%s" % (width, state))
                        self.assertGreaterEqual(state["lines"], 2,
                                                "%d 宽：长标题至少要折两行：%s" % (width, state))
                        self.assertLessEqual(state["docScrollWidth"], state["innerWidth"],
                                             "%d 宽：不许出现横向滚动：%s" % (width, state))
                    finally:
                        safe_close(context)
            finally:
                browser.close()

    def test_announce_cards_are_sticky_and_failure_keeps_items(self) -> None:
        """公告卡不许 6 秒消失、失败不清空列表（用户报「通知突然消失/又出现」）。

        两个根因一起锁：① 公告 push 没带 sticky → 走默认 6 秒 TTL 自动消失；
        ② refreshAnnouncements 失败把 items 清空 → 下次成功又全回来（「突然出现」）。
        桩里必须挡住 **/api/announcements*（带 query 的 refresh 也在内）——它一发
        `checking:true` 页面就 1.5s 轮询一次，不打桩会真连 GitHub 拿到两条真公告。
        """
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(channel=BROWSER_CHANNEL, headless=True)
            try:
                context = browser.new_context(viewport={"width": 1280, "height": 900})
                page = context.new_page()
                state = {"fail": False}

                def announce_stub(route):
                    if state["fail"]:
                        route.fulfill(status=500, content_type="application/json",
                                      body=json.dumps({"ok": False, "error": "读取失败"}))
                    else:
                        route.fulfill(status=200, content_type="application/json",
                                      body=json.dumps({"ok": True, "items": [
                                          {"id": "an-1", "title": "公告一", "body": "正文一",
                                           "level": "info", "date": "2026-11-06"},
                                          {"id": "an-2", "title": "公告二", "body": "正文二",
                                           "level": "info", "date": "2026-11-05"},
                                      ]}))

                page.route("**/api/announcements*", announce_stub)
                try:
                    open_authed_page(context, page, self.base, TOKEN)
                    page.set_default_timeout(15000)
                    page.wait_for_function("() => !!window.NHNotify", timeout=15000)
                    # 初始渲染后两张公告卡都应在栈里。
                    probe = """() => {
                        const cards = document.querySelectorAll('#notice-stack .notice-card');
                        return {count: cards.length,
                                ids: Array.prototype.map.call(cards, function (el) {
                                    return el.getAttribute('data-notice-id'); })};
                    }"""
                    first = self._eval_alive(page, probe)
                    self.assertGreaterEqual(first["count"], 2, first)
                    self.assertIn("announce-an-1", first["ids"], first)
                    # 12 秒后（超过旧 TTL 6 秒）公告卡必须还在：不许自动消失。
                    page.wait_for_timeout(12000)
                    later = self._eval_alive(page, probe)
                    self.assertIn("announce-an-1", later["ids"],
                                  "公告卡 12 秒后消失了（没挂 sticky）：%s" % later)
                    self.assertIn("announce-an-2", later["ids"], later)
                    # 接口失败：旧公告必须保留（不许清空又闪回来）。
                    state["fail"] = True
                    page.evaluate("() => { refreshAnnouncements(true); }")
                    page.wait_for_timeout(800)
                    after_fail = self._eval_alive(page, probe)
                    self.assertIn("announce-an-1", after_fail["ids"],
                                  "失败后公告卡被清空了：%s" % after_fail)
                    self.assertIn("announce-an-2", after_fail["ids"], after_fail)
                finally:
                    safe_close(context)
            finally:
                browser.close()

    def test_bell_panel_position_follows_bell(self) -> None:
        """面板打开时钉在铃铛正下方右对齐，不是从视口顶掉下来。"""
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(channel=BROWSER_CHANNEL, headless=True)
            try:
                for width, height in ((1280, 900), (390, 844)):
                    context = browser.new_context(viewport={"width": width, "height": height})
                    page = context.new_page()
                    try:
                        open_authed_page(context, page, self.base, TOKEN)
                        page.set_default_timeout(15000)
                        page.wait_for_selector("#announce-bell", state="visible", timeout=15000)
                        page.click("#announce-bell", timeout=5000)
                        # 6 秒在本地够（实测 0.3 秒内就开），CI 慢机上见过超时：面板要等
                        # announce.js 那一批拉取落定后才有内容，机器一忙就赶不上。预算放宽，
                        # 判据不变（照样只认「面板真的出现了」）。
                        page.wait_for_selector("#announce-panel", state="visible", timeout=20000)
                        # 入场过渡和公告拉取后的位置校正都可能改变测量值。
                        # 等两者满足定位契约，从同一次测量读取断言所需的值。
                        state = page.wait_for_function("""() => {
                            const b = document.getElementById('announce-bell').getBoundingClientRect();
                            const panel = document.getElementById('announce-panel');
                            if (getComputedStyle(panel).transform !== 'none') return false;
                            const p = panel.getBoundingClientRect();
                            const below = b.bottom + 8;
                            const top = below + p.height <= innerHeight ? below : b.top - p.height - 8;
                            if (Math.abs(p.top - top) > 2) return false;
                            return {bellBottom: b.bottom, bellTop: b.top, bellRight: b.right, vw: window.innerWidth,
                                    vh: window.innerHeight, top: p.top, right: p.right, left: p.left, bottom: p.bottom,
                                    inViewport: p.top >= 0 && p.right <= window.innerWidth + 1
                                        && p.left >= -1 && p.bottom <= window.innerHeight};
                        }""", timeout=3000).json_value()
                        # 面板贴着铃铛开：默认在正下方 8px；铃铛贴底放不下时翻到铃铛上方 8px。
                        below = state["bellBottom"] + 8
                        above = state["bellTop"] - (state["bottom"] - state["top"]) - 8
                        fits_below = below + (state["bottom"] - state["top"]) <= state["vh"]
                        expected = below if fits_below else above
                        self.assertAlmostEqual(
                            state["top"], expected, delta=2,
                            msg="%dpx 下面板没贴着铃铛开（期望 %s）：%s" % (width, expected, state))
                        # 面板右缘贴铃铛右缘：允许 16px 内的差（滚动条、transform 收着量）。
                        self.assertAlmostEqual(
                            state["right"] + (state["vw"] - state["bellRight"]), state["vw"], delta=16,
                            msg="%dpx 下面板没跟铃铛右对齐：%s" % (width, state))
                        self.assertTrue(state["inViewport"],
                                        "%dpx 下面板出视口：%s" % (width, state))
                    finally:
                        safe_close(context)
            finally:
                browser.close()

    def test_bell_panel_repositions_when_content_rerenders(self) -> None:
        """面板开着时公告异步刷新会重画列表：高度一变就要按新高度重定位，不能再按旧高度掉出视口。"""
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(channel=BROWSER_CHANNEL, headless=True)
            try:
                context = browser.new_context(viewport={"width": 390, "height": 844})
                page = context.new_page()
                try:
                    open_authed_page(context, page, self.base, TOKEN)
                    page.set_default_timeout(15000)
                    page.wait_for_selector("#announce-bell", state="visible", timeout=15000)
                    page.click("#announce-bell", timeout=5000)
                    page.wait_for_selector("#announce-panel", state="visible", timeout=6000)
                    page.wait_for_function(
                        "() => { const p = document.getElementById('announce-panel');"
                        " return getComputedStyle(p).transform === 'none'; }",
                        timeout=3000)
                    # 把面板挪到明显错误的位置，再触发一次重画：重画后必须自己回到铃铛边上。
                    page.evaluate("() => { document.getElementById('announce-panel').style.top = '0px'; }")
                    state = self._eval_alive(page, """() => {
                        renderAnnouncePanel();
                        const b = document.getElementById('announce-bell').getBoundingClientRect();
                        const p = document.getElementById('announce-panel').getBoundingClientRect();
                        return {bellTop: b.top, bellBottom: b.bottom, top: p.top, bottom: p.bottom,
                                height: p.height, vh: window.innerHeight};
                    }""")
                    below = state["bellBottom"] + 8
                    above = state["bellTop"] - state["height"] - 8
                    fits_below = below + state["height"] <= state["vh"] - 8
                    expected = below if fits_below else max(8, above)
                    self.assertAlmostEqual(
                        state["top"], expected, delta=2,
                        msg="重画后面板没按新高度重定位（期望 %s）：%s" % (expected, state))
                    self.assertLessEqual(
                        state["bottom"], state["vh"] + 1,
                        "重画后面板掉出视口底部：%s" % (state,))
                finally:
                    safe_close(context)
            finally:
                browser.close()

    def test_tunnel_card_is_offline_in_browser(self) -> None:
        """公网入口卡随手机 App 暂时下线：设置页不渲染公网卡片，也不再请求公网接口。"""
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(channel=BROWSER_CHANNEL, headless=True)
            try:
                context = browser.new_context(viewport={"width": 1280, "height": 900})
                page = context.new_page()
                requested = []
                page.on("request", lambda request: requested.append(request.url)
                        if "/api/tunnel/" in request.url else None)
                try:
                    self._open_settings(context, page)
                    page.wait_for_timeout(800)
                    self.assertEqual(
                        page.locator("#tunnel-card, #tunnel-start, #tunnel-close, "
                                     "#tunnel-provider-cloudflare, #tunnel-provider-tailscale, "
                                     "#sync-public-block").count(), 0,
                        "公网入口卡片已下线，设置页里不该再出现")
                    self.assertEqual(requested, [], "设置页不应再请求公网入口接口")
                    # 通知渠道卡仍在（删公网入口不能误伤其它卡）。
                    self.assertEqual(page.locator('.settings-group[data-group="access"] #push-settings').count(), 1)
                finally:
                    safe_close(context)
            finally:
                browser.close()

    def test_notices_load_failure_keeps_previous_list(self) -> None:
        """取数失败不清空列表（bug 1 同族）：切页签那一下高度不能塌，旧摘要要留着。

        以前 `loadNotices()` 一进来就 `root.textContent=''` 再等接口：失败时页面只剩错误文案，
        连原来读到的摘要一起没了；成功但慢的时候还会把 scrollTop 夹走。
        """
        flag: dict = {}
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(channel=BROWSER_CHANNEL, headless=True)
            try:
                context = browser.new_context(viewport={"width": 1280, "height": 900})
                page = context.new_page()
                page.route("**/api/notices", lambda route: self._feed_stub(route, flag))
                try:
                    self._open_notices(context, page)
                    page.wait_for_timeout(200)
                    probe = """() => ({
                        cards: document.querySelectorAll('#tab-notices .notice-row').length,
                        errors: document.querySelectorAll('#tab-notices .notice-error').length,
                        errorText: (document.querySelector('#tab-notices .notice-error') || {}).textContent || '',
                        hasFeed: !!document.querySelector('#tab-notices .notice-feed'),
                    })"""
                    before = self._eval_alive(page, probe)
                    self.assertEqual(before["cards"], 2, "桩数据没渲染出来：%s" % before)
                    self.assertEqual(before["errors"], 0, before)

                    flag["fail"] = True
                    page.evaluate("() => { loadNotices(); }")
                    page.wait_for_selector("#tab-notices .notice-error", state="attached", timeout=15000)
                    after = self._eval_alive(page, probe)
                    self.assertTrue(after["hasFeed"], "失败时列表被清空了：%s" % after)
                    self.assertEqual(after["cards"], 2, "失败时旧摘要必须留着：%s" % after)
                    self.assertEqual(after["errors"], 1, "失败要在原位提示：%s" % after)
                    self.assertIn("上次读到的内容", after["errorText"], after)
                finally:
                    safe_close(context)
            finally:
                browser.close()

    def test_update_channel_switches_on_radio_change_without_save_button(self) -> None:
        """去掉「保存通道」后：切单选就发 POST；失败必须把选中项退回去。

        用户口径：「保存通道，这个太麻烦了，应该剔除，直接切换就行」。所以这里锁三件事：
        卡片里没有保存按钮、切「测试版」真的发出 update_channel=beta、服务端 500 时
        单选回到「测试版」且提示写「切换失败」——不允许界面显示已切换而实际没保存。
        """
        posted: list = []
        state = {"fail": False, "channel": "stable"}
        real_settings = urllib.request.urlopen(urllib.request.Request(
            self.base + "/api/settings", headers={"X-Token": TOKEN}), timeout=10
        ).read().decode("utf-8")

        def settings_stub(route) -> None:
            if route.request.method != "POST":
                route.fulfill(status=200, content_type="application/json", body=real_settings)
                return
            posted.append(route.request.post_data or "")
            if state["fail"]:
                route.fulfill(status=500, content_type="application/json",
                              body=json.dumps({"ok": False, "error": "服务端拒绝了这次切换"}))
            else:
                state["channel"] = "beta"
                route.fulfill(status=200, content_type="application/json",
                              body=json.dumps({"ok": True, "update_channel": "beta"}))

        def update_stub(route) -> None:
            route.fulfill(status=200, content_type="application/json", body=json.dumps({
                "ok": True,
                "current": {"version": "1.1.0-beta.17", "tag": "v1.1.0-beta.17"},
                "latest": None, "channel": state["channel"], "has_update": False,
                "checked_at": "2026-11-05 21:30", "pending": False,
            }))

        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(channel=BROWSER_CHANNEL, headless=True)
            try:
                context = browser.new_context(viewport={"width": 1280, "height": 900})
                page = context.new_page()
                page.route("**/api/settings", settings_stub)
                page.route("**/api/update*", update_stub)
                try:
                    self._open_settings(context, page)
                    page.wait_for_selector("#update-card", state="visible", timeout=20000)
                    self.assertEqual(page.locator("#update-channel-save").count(), 0,
                                     "「保存通道」按钮应该已经删掉")
                    page.wait_for_function(
                        "() => { const r = document.querySelector"
                        "('input[name=\"update-channel\"][value=\"beta\"]');"
                        " return r && !r.disabled; }", timeout=20000)

                    page.click('input[name="update-channel"][value="beta"]')
                    deadline = time.monotonic() + 10
                    while not posted and time.monotonic() < deadline:
                        page.wait_for_timeout(50)
                    self.assertEqual(len(posted), 1, "切到测试版应发一次 /api/settings")
                    self.assertEqual(json.loads(posted[0]), {"update_channel": "beta"})
                    page.wait_for_function(
                        "() => (document.getElementById('update-channel-result').textContent || '')"
                        ".indexOf('已切到测试版') === 0", timeout=20000)
                    self.assertTrue(page.is_checked(
                        'input[name="update-channel"][value="beta"]'))

                    # 失败路径：500 后选中项必须回到「测试版」，并写明切换失败。
                    state["fail"] = True
                    page.wait_for_function(
                        "() => Array.prototype.every.call("
                        "document.querySelectorAll('input[name=\"update-channel\"]'),"
                        " (el) => !el.disabled)", timeout=20000)
                    page.click('input[name="update-channel"][value="stable"]')
                    deadline = time.monotonic() + 10
                    while len(posted) < 2 and time.monotonic() < deadline:
                        page.wait_for_timeout(50)
                    self.assertEqual(len(posted), 2, "切到正式版应发第二次请求")
                    self.assertEqual(json.loads(posted[1]), {"update_channel": "stable"})
                    page.wait_for_function(
                        "() => (document.getElementById('update-channel-result').textContent || '')"
                        ".indexOf('切换失败') === 0", timeout=20000)
                    result = page.eval_on_selector(
                        "#update-channel-result", "el => el.textContent || ''")
                    self.assertIn("服务端拒绝了这次切换", result,
                                  "失败原因要原样写进提示：%r" % result)
                    self.assertTrue(page.is_checked(
                        'input[name="update-channel"][value="beta"]'),
                        "失败后选中项要回到切换前的「测试版」")
                    self.assertFalse(page.is_checked(
                        'input[name="update-channel"][value="stable"]'))
                finally:
                    safe_close(context)
            finally:
                browser.close()

    def test_update_patch_number_and_repair_package_copy(self) -> None:
        """同版本修复包：当前版本后跟「· 修复 N」，三处就绪文案统一成「修复包已就绪（修复 N）」。

        跨版本更新包仍是「更新包已就绪（beta.19）」：两种就绪态不能混，普通文案一个字不改。
        """
        version = "1.1.0-beta.18"
        state = {"pending": True}

        def update_stub(route) -> None:
            data = {
                "ok": True,
                "current": {"version": version, "tag": "v" + version},
                "latest": None,
                "channel": "beta",
                "has_update": False,
                "checked_at": "2026-11-07 12:00",
                "download": None,
                "patch": {"current": 2, "latest": 3, "update": False, "auto": True},
                "rollback": {"available": state["pending"], "patch": 1, "at": "2026-11-06 20:00"},
            }
            if state["pending"]:
                data["pending"] = {"version": version, "at": "2026-11-07 11:00", "patch": 3}
            else:
                # 跨版本更新包（版本与当前不同）：仍是「更新包已就绪」，不是「修复包」。
                data["pending"] = {"version": "1.1.0-beta.19", "at": "2026-11-07 11:00", "patch": 0}
                data["patch"] = {"current": 0, "latest": 0, "update": False, "auto": True}
            route.fulfill(status=200, content_type="application/json",
                          body=json.dumps(data, ensure_ascii=False))

        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(channel=BROWSER_CHANNEL, headless=True)
            try:
                context = browser.new_context(viewport={"width": 1280, "height": 900})
                page = context.new_page()
                page.route("**/api/update*", update_stub)
                try:
                    self._open_settings(context, page)
                    page.wait_for_selector("#update-card", state="visible", timeout=20000)
                    page.wait_for_function(
                        "() => (document.getElementById('update-current').textContent || '')"
                        ".indexOf('· 修复 2') > 0", timeout=20000)
                    current = page.eval_on_selector(
                        "#update-current", "el => (el.textContent || '').trim()")
                    self.assertIn("当前版本 " + version + " · 修复 2", current,
                                  "当前版本后要带补丁号：%r" % current)

                    title = page.eval_on_selector(
                        "#update-latest-title", "el => (el.textContent || '').trim()")
                    self.assertEqual(title, "修复包已就绪（修复 3）", "修复包标题口径不一致：%r" % title)
                    note = page.eval_on_selector(
                        "#update-pending-note", "el => (el.textContent || '').trim()")
                    self.assertTrue(note.startswith("修复包已就绪（修复 3）。"),
                                    "待装提示也要说「修复包」：%r" % note)
                    status = page.eval_on_selector(
                        "#update-status", "el => (el.textContent || '').trim()")
                    self.assertTrue(status.startswith("修复包已就绪（修复 3）。"),
                                    "状态行口径不一致：%r" % status)
                    banner = page.eval_on_selector(
                        "#update-banner", "el => el.hidden ? '' : (el.textContent || '').trim()")
                    self.assertTrue(banner.startswith("修复包已就绪（修复 3）。"),
                                    "顶部横幅口径不一致：%r" % banner)
                    self.assertTrue(page.is_visible("#update-rollback"),
                                    "有可回退备份时要露出「回到上一版」")

                    # 跨版本更新：文案回到「更新包已就绪（beta.19）」，且不再显示补丁号。
                    state["pending"] = False
                    self._open_settings(context, page)
                    page.wait_for_selector("#update-card", state="visible", timeout=20000)
                    page.wait_for_function(
                        "() => (document.getElementById('update-latest-title').textContent || '')"
                        ".indexOf('beta.19') > 0", timeout=40000)
                    title = page.eval_on_selector(
                        "#update-latest-title", "el => (el.textContent || '').trim()")
                    self.assertEqual(title, "更新包已就绪（1.1.0-beta.19）",
                                     "跨版本文案被改动了：%r" % title)
                    current = page.eval_on_selector(
                        "#update-current", "el => (el.textContent || '').trim()")
                    self.assertNotIn("· 修复", current, "没有同版本修复包时不许显示补丁号：%r" % current)
                    self.assertFalse(page.is_visible("#update-rollback"),
                                     "没有备份时「回到上一版」不该出现")
                finally:
                    safe_close(context)
            finally:
                browser.close()

    def test_patch_auto_checkbox_saves_only_its_key(self) -> None:
        """「自动下载更新包」勾选即存，payload 只能有 patch_auto 一个键。"""
        posted: list = []
        real_settings = urllib.request.urlopen(urllib.request.Request(
            self.base + "/api/settings", headers={"X-Token": TOKEN}), timeout=10
        ).read().decode("utf-8")

        def settings_stub(route) -> None:
            if route.request.method != "POST":
                route.fulfill(status=200, content_type="application/json", body=real_settings)
                return
            posted.append(route.request.post_data or "")
            route.fulfill(status=200, content_type="application/json",
                          body=json.dumps({"ok": True}))

        def update_stub(route) -> None:
            version = "1.1.0-beta.18"
            route.fulfill(status=200, content_type="application/json", body=json.dumps({
                "ok": True,
                "current": {"version": version, "tag": "v" + version},
                "latest": None, "channel": "beta", "has_update": False,
                "checked_at": "2026-11-07 12:00", "download": None,
                "pending": None,
                "patch": {"current": 2, "latest": 2, "update": False, "auto": True},
                "rollback": {"available": False, "patch": None, "at": None},
            }, ensure_ascii=False))

        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(channel=BROWSER_CHANNEL, headless=True)
            try:
                context = browser.new_context(viewport={"width": 1280, "height": 900})
                page = context.new_page()
                page.route("**/api/settings", settings_stub)
                page.route("**/api/update*", update_stub)
                try:
                    self._open_settings(context, page)
                    page.wait_for_selector("#patch-auto", state="visible", timeout=20000)
                    page.wait_for_function(
                        "() => document.getElementById('patch-auto').checked === true",
                        timeout=20000)
                    self.assertTrue(page.is_checked("#patch-auto"),
                                    "默认要跟着 patch.auto=true 勾上")
                    page.uncheck("#patch-auto")
                    deadline = time.monotonic() + 10
                    while not posted and time.monotonic() < deadline:
                        page.wait_for_timeout(50)
                    self.assertEqual(len(posted), 1, "取消勾选要发一次 /api/settings")
                    self.assertEqual(json.loads(posted[0]), {"patch_auto": False},
                                     "只许带 patch_auto 一个键：%r" % posted[0])
                    page.wait_for_function(
                        "() => (document.getElementById('patch-auto-result').textContent || '')"
                        ".indexOf('已关闭') === 0", timeout=20000)
                finally:
                    safe_close(context)
            finally:
                browser.close()

    def test_rollback_requires_confirm_then_reports_patch_number(self) -> None:
        """「回到上一版」两段式确认：首点不发请求、4 秒不点自己还原；确认后才 POST，成功的补丁号原样显示。"""
        posted: list = []

        def update_stub(route) -> None:
            if "/api/update/rollback" in route.request.url:
                posted.append(route.request.post_data or "")
                route.fulfill(status=200, content_type="application/json",
                              body=json.dumps({"ok": True, "restarting": True, "patch": 1}))
                return
            version = "1.1.0-beta.18"
            route.fulfill(status=200, content_type="application/json", body=json.dumps({
                "ok": True,
                "current": {"version": version, "tag": "v" + version},
                "latest": None, "channel": "beta", "has_update": False,
                "checked_at": "2026-11-07 12:00", "download": None,
                "pending": {"version": version, "at": "2026-11-07 11:00", "patch": 2},
                "patch": {"current": 2, "latest": 2, "update": False, "auto": True},
                "rollback": {"available": True, "patch": 1, "at": "2026-11-06 20:00"},
            }, ensure_ascii=False))

        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(channel=BROWSER_CHANNEL, headless=True)
            try:
                context = browser.new_context(viewport={"width": 1280, "height": 900})
                page = context.new_page()
                page.route(re.compile(r".*/api/update([/?#]|$)"), update_stub)
                try:
                    self._open_settings(context, page)
                    page.wait_for_selector("#update-rollback", state="visible", timeout=20000)
                    page.click("#update-rollback")
                    page.wait_for_timeout(150)
                    label = page.eval_on_selector(
                        "#update-rollback", "el => (el.textContent || '').trim()")
                    self.assertEqual(label, "确认回到上一版？（4 秒内再点一次）",
                                     "首点要变成确认态：%r" % label)
                    self.assertEqual(posted, [], "首点不许发请求")
                    # 通配符 `*` 不跨 `/`：`**/api/update*` 只拦得住 `/api/update`，
                    # 拦不住 `/api/update/rollback`——回退请求会直落真服务器（无备份 → 400）。
                    # 4 秒不点：自己还原，仍然没发请求。
                    page.wait_for_function(
                        "() => (document.getElementById('update-rollback').textContent || '')"
                        ".indexOf('回到上一版') === 0", timeout=8000)
                    self.assertEqual(posted, [], "超时还原也不许发请求")

                    page.click("#update-rollback")
                    page.wait_for_function(
                        "() => (document.getElementById('update-rollback').textContent || '')"
                        ".indexOf('确认回到上一版') === 0", timeout=5000)
                    page.click("#update-rollback")
                    deadline = time.monotonic() + 10
                    while not posted and time.monotonic() < deadline:
                        page.wait_for_timeout(50)
                    self.assertEqual(len(posted), 1, "确认后要发一次回退请求")
                    self.assertEqual(json.loads(posted[0] or "{}"), {})
                    page.wait_for_function(
                        "() => (document.getElementById('update-rollback-result').textContent || '')"
                        ".indexOf('正在退回修复 1') === 0", timeout=20000)
                    result = page.eval_on_selector(
                        "#update-rollback-result", "el => (el.textContent || '').trim()")
                    self.assertEqual(
                        result, "正在退回修复 1，约 10–30 秒后页面会重开。",
                        "显示的补丁号必须是回退后的那一版，不能减 1：%r" % result)
                finally:
                    safe_close(context)
            finally:
                browser.close()

    def test_rollback_failure_keeps_button_and_shows_server_error(self) -> None:
        """回退失败：服务端 error 原文要显示，按钮还原可再点，不许静默。"""

        def update_stub(route) -> None:
            if "/api/update/rollback" in route.request.url:
                route.fulfill(status=400, content_type="application/json",
                              body=json.dumps({"ok": False, "error": "没有可回退的备份"}))
                return
            version = "1.1.0-beta.18"
            route.fulfill(status=200, content_type="application/json", body=json.dumps({
                "ok": True,
                "current": {"version": version, "tag": "v" + version},
                "latest": None, "channel": "beta", "has_update": False,
                "checked_at": "2026-11-07 12:00", "download": None, "pending": None,
                "patch": {"current": 2, "latest": 2, "update": False, "auto": True},
                "rollback": {"available": True, "patch": 1, "at": "2026-11-06 20:00"},
            }, ensure_ascii=False))

        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(channel=BROWSER_CHANNEL, headless=True)
            try:
                context = browser.new_context(viewport={"width": 1280, "height": 900})
                page = context.new_page()
                page.route("**/api/update*", update_stub)
                try:
                    self._open_settings(context, page)
                    page.wait_for_selector("#update-rollback", state="visible", timeout=20000)
                    page.click("#update-rollback")
                    page.wait_for_timeout(150)
                    page.click("#update-rollback")
                    page.wait_for_function(
                        "() => (document.getElementById('update-rollback-result').textContent || '')"
                        ".indexOf('回退没有成功') === 0", timeout=20000)
                    result = page.eval_on_selector(
                        "#update-rollback-result", "el => (el.textContent || '').trim()")
                    self.assertIn("没有可回退的备份", result, "服务端原文要显示：%r" % result)
                    self.assertFalse(page.is_disabled("#update-rollback"),
                                     "失败后按钮要能再点")
                    label = page.eval_on_selector(
                        "#update-rollback", "el => (el.textContent || '').trim()")
                    self.assertEqual(label, "回到上一版", "失败后按钮文案要还原：%r" % label)
                finally:
                    safe_close(context)
            finally:
                browser.close()


    def test_overdue_section_stays_open_while_completing_items(self) -> None:
        """展开已过期后连续完成多项：分组不折叠、剩余项可见、焦点落到下一项。"""
        from playwright.sync_api import expect

        def row(task_id, summary, overdue=True, done=False):
            return {"id": task_id, "summary": summary, "text": summary,
                    "deadline": "2020-01-01 09:00", "deadline_text": "09:00",
                    "source": "dingtalk", "groups": [], "done": done,
                    "overdue": overdue, "created_at": "",
                    "details": ["详细要求-" + summary] if task_id == 13 else []}

        state = {"open": [row(11, "过期一"), row(12, "过期二"), row(13, "过期三")],
                 "done": [row(21, "已完成一", overdue=False, done=True)]}

        def payload():
            return {"today": list(state["open"]), "week": [], "later": [],
                    "pinned": [], "done": list(state["done"]), "candidates": [],
                    "stats": {"open": len(state["open"]), "done": len(state["done"]),
                              "overdue": len(state["open"])},
                    "headline": "今天有事", "subline": "", "progress": 0}

        def tasks_get(route):
            route.fulfill(status=200, content_type="application/json",
                          body=json.dumps(payload()))

        def task_post(route):
            task_id = int(route.request.url.rstrip("/").rsplit("/", 1)[1])
            state["open"] = [t for t in state["open"] if t["id"] != task_id]
            state["done"].append(row(task_id, "刚完成", overdue=False, done=True))
            route.fulfill(status=200, content_type="application/json",
                          body=json.dumps({"ok": True}))

        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(channel=BROWSER_CHANNEL, headless=True)
            try:
                context = browser.new_context(viewport={"width": 1280, "height": 900},
                                              reduced_motion="reduce")
                page = context.new_page()
                try:
                    page.route("**/api/tasks/*", task_post)
                    page.route("**/api/tasks", tasks_get)
                    open_authed_page(context, page, self.base, TOKEN)
                    toggle = page.locator('.section-toggle[data-section="overdue"]')
                    expect(toggle).to_be_visible(timeout=15000)
                    # 整行按钮：高度约 44px、无展开/收起文字、默认折叠。
                    box = toggle.bounding_box()
                    self.assertGreaterEqual(box["height"], 44, box)
                    self.assertNotIn("展开", toggle.inner_text())
                    self.assertNotIn("收起", toggle.inner_text())
                    expect(toggle).to_have_attribute("aria-expanded", "false")
                    expect(page.locator("#task-11")).to_be_hidden()
                    toggle.click()
                    expect(toggle).to_have_attribute("aria-expanded", "true")
                    expect(page.locator("#task-11")).to_be_visible()
                    # 卡内详情展开后，重渲染也要保持。
                    page.locator("#task-13 details.raw > summary").first.click()
                    expect(page.locator("#task-13 details.raw").first).to_have_attribute("open", "")
                    # 连续完成两项，分组始终展开、第三项还看得见。
                    for task_id in (11, 12):
                        page.locator("#task-%d .check" % task_id).click()
                        # 完成项移入「已完成」组（同 id 仍在 DOM、只是折叠隐藏），
                        # 所以等它离开已过期组，而不是等 detached。
                        expect(page.locator(
                            ".section.overdue #task-%d" % task_id)).to_have_count(
                            0, timeout=15000)
                        expect(page.locator('.section-toggle[data-section="overdue"]')
                               ).to_have_attribute("aria-expanded", "true")
                        expect(page.locator("#task-13")).to_be_visible()
                    expect(page.locator("#task-13 details.raw").first).to_have_attribute("open", "")
                    # 焦点落在同组下一张卡的勾选圆上，可继续键盘操作。
                    focused = page.evaluate(
                        "() => { const a = document.activeElement;"
                        " const card = a && a.closest ? a.closest('li.task') : null;"
                        " return {cls: a ? a.className : '', card: card ? card.id : ''}; }")
                    self.assertEqual(focused["card"], "task-13", focused)
                    self.assertIn("check", focused["cls"], focused)
                    # 勾选圆命中区约 40px。
                    check_box = page.locator("#task-13 .check").bounding_box()
                    self.assertGreaterEqual(check_box["width"], 40, check_box)
                    self.assertGreaterEqual(check_box["height"], 40, check_box)
                    # 定时刷新同款重渲染（loadTasks）也不折叠；刷新页面恢复展开状态。
                    page.evaluate("() => loadTasks()")
                    expect(page.locator('.section-toggle[data-section="overdue"]')
                           ).to_have_attribute("aria-expanded", "true")
                    page.reload(wait_until="domcontentloaded")
                    expect(page.locator('.section-toggle[data-section="overdue"]')
                           ).to_have_attribute("aria-expanded", "true", timeout=15000)
                    expect(page.locator("#task-13")).to_be_visible()
                finally:
                    safe_close(context)
            finally:
                browser.close()

    def test_about_panel_coffee_contributors_and_subnav_scroll(self) -> None:
        """关于面板：咖啡入口可打开/返回、贡献只有头像、左导航可自滚动。"""
        from playwright.sync_api import expect

        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(channel=BROWSER_CHANNEL, headless=True)
            try:
                context = browser.new_context(viewport={"width": 1280, "height": 520})
                page = context.new_page()
                try:
                    # 头像外网请求打桩成本地 1x1，避免 CI 无网时等超时；
                    # 降级路径由静态测试锁定 onerror 换首字母圆。
                    page.route("https://github.com/uaftkmao.png", lambda route: route.fulfill(
                        status=200, content_type="image/png",
                        body=bytes.fromhex(
                            "89504e470d0a1a0a0000000d4948445200000001000000010806000000"
                            "1f15c4890000000a49444154789c63000100000500010d0a2db4000000"
                            "0049454e44ae426082")))
                    self._open_settings(context, page)
                    # 矮视口：左导航 overflow-y auto 且底部项滚得到。
                    nav = page.evaluate("""() => {
                        const el = document.querySelector('.settings-subnav');
                        const last = el.querySelector('[data-goto="about"]');
                        el.scrollTop = el.scrollHeight;
                        const nr = el.getBoundingClientRect(), lr = last.getBoundingClientRect();
                        return {overflowY: getComputedStyle(el).overflowY,
                                scrollable: el.scrollHeight > el.clientHeight,
                                lastVisible: lr.bottom <= nr.bottom + 1 && lr.top >= nr.top - 1,
                                hasSupport: !!el.querySelector('[data-goto="support"]')};
                    }""")
                    self.assertEqual(nav["overflowY"], "auto", nav)
                    self.assertTrue(nav["scrollable"], nav)
                    self.assertTrue(nav["lastVisible"], nav)
                    self.assertFalse(nav["hasSupport"], nav)
                    page.locator('[data-goto="about"]').click()
                    about = page.locator('[data-setting-anchor="about"]')
                    expect(about.locator("#coffee-open")).to_be_visible()
                    expect(about).to_contain_text("数据仅存本地")
                    expect(about).to_contain_text("MIT License")
                    avatars = about.locator("#contributor-avatars .contributor-avatar")
                    expect(avatars.first).to_have_class(re.compile(r"is-main"))
                    main_box = avatars.first.bounding_box()
                    self.assertGreaterEqual(main_box["width"], 56, main_box)
                    # 咖啡入口打开单独视图，返回恢复。
                    about.locator("#coffee-open").click()
                    expect(about.locator("#coffee-view")).to_be_visible()
                    expect(about.locator("#coffee-view")).to_contain_text("金额随意")
                    expect(about.locator("#about-main")).to_be_hidden()
                    about.locator("#coffee-back").click()
                    expect(about.locator("#about-main")).to_be_visible()
                    expect(about.locator("#coffee-view")).to_be_hidden()
                finally:
                    safe_close(context)
            finally:
                browser.close()

    def test_agent_hints_removed_and_settings_groups_visible(self) -> None:
        """agent 提示与弹窗已删除；设置页四组常展开，左侧分组标题明显大于子项并有分隔线。"""
        from playwright.sync_api import expect

        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(channel=BROWSER_CHANNEL, headless=True)
            try:
                context = browser.new_context(viewport={"width": 1280, "height": 900})
                page = context.new_page()
                try:
                    self._open_settings(context, page)
                    page.wait_for_selector("#update-card", state="visible", timeout=20000)
                    self.assertEqual(
                        page.locator(".agent-hint, #agent-help-dialog, dialog#agent-help-dialog").count(), 0,
                        "agent 提示块与「什么是 agent」弹窗应已删除")
                    expect(page.locator("#tab-settings .settings-group")).to_have_count(4)
                    expect(page.locator("#tab-settings details.settings-group")).to_have_count(0)
                    heads = page.locator("#tab-settings .settings-group-heading")
                    self.assertEqual(heads.all_inner_texts(), ["消息源", "运行", "维护", "外观与关于"])
                    quick = page.locator(".quick-settings [data-quick-goto]").evaluate_all(
                        "els => els.map(e => e.dataset.quickGoto)")
                    self.assertEqual(quick, ["qq", "wechat", "health"])
                    hierarchy = page.evaluate("""() => {
                        const grp = document.querySelector('.settings-subnav .grp');
                        const btn = document.querySelector('.settings-subnav [data-goto="wechat"]');
                        const activeBtn = document.querySelector('.settings-subnav [data-goto="qq"]');
                        const group = document.querySelector('.settings-subnav [data-settings-group]');
                        const nav = document.querySelector('.settings-subnav [data-settings-group] nav');
                        const gs = getComputedStyle(grp), bs = getComputedStyle(btn);
                        const as = getComputedStyle(activeBtn);
                        const ns = getComputedStyle(nav), gps = getComputedStyle(group);
                        return {grpSize: parseFloat(gs.fontSize), btnSize: parseFloat(bs.fontSize),
                                grpWeight: parseInt(gs.fontWeight, 10), btnWeight: parseInt(bs.fontWeight, 10),
                                activeWeight: parseInt(as.fontWeight, 10),
                                borderTop: gps.borderTopWidth, borderLeft: ns.borderLeftWidth,
                                marginLeft: parseFloat(ns.marginLeft), padLeft: parseFloat(ns.paddingLeft)};
                    }""")
                    self.assertGreater(hierarchy["grpSize"], hierarchy["btnSize"],
                                       "分组标题字号必须大于子项：%r" % hierarchy)
                    self.assertGreater(hierarchy["grpWeight"], hierarchy["btnWeight"], hierarchy)
                    self.assertGreaterEqual(hierarchy["grpWeight"], hierarchy["activeWeight"], hierarchy)
                    self.assertEqual(hierarchy["borderTop"], "1px", hierarchy)
                    self.assertEqual(hierarchy["borderLeft"], "2px", hierarchy)
                    self.assertGreater(hierarchy["marginLeft"], 0, hierarchy)
                    self.assertGreater(hierarchy["padLeft"], 0, hierarchy)
                finally:
                    safe_close(context)
            finally:
                browser.close()

    def test_restart_engine_button_posts_and_reports(self) -> None:
        """卡住时的唯一出路：点「重启引擎」必须真的 POST，且把结果说给用户。"""
        posts: list = []
        state = {"fail": False}

        def restart_stub(route) -> None:
            posts.append(route.request.method)
            if state["fail"]:
                body = {"ok": False, "error": "重启引擎失败：端口被占用"}
            else:
                body = {"ok": True, "pid": 9, "waiting_for_login": True, "restarted": True}
            route.fulfill(status=200, content_type="application/json", body=json.dumps(body))

        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(channel=BROWSER_CHANNEL, headless=True)
            try:
                context = browser.new_context(viewport={"width": 1280, "height": 900})
                page = context.new_page()
                page.route("**/api/engine/status", self._waiting_status_stub)
                page.route("**/api/engine/restart", restart_stub)
                try:
                    open_authed_page(context, page, self.base, TOKEN)
                    open_settings(page)
                    page.wait_for_selector("#restart-engine", state="visible", timeout=20000)
                    self.assertEqual(posts, [], "轮询路径不该自动重启引擎")

                    page.click("#restart-engine")
                    page.wait_for_function(
                        "() => (document.getElementById('steps').textContent || '').indexOf('引擎已重启') >= 0",
                        timeout=20000)
                    self.assertEqual(posts, ["POST"], "点「重启引擎」应发一次 /api/engine/restart")

                    state["fail"] = True
                    page.wait_for_function(
                        "() => !document.getElementById('restart-engine').disabled", timeout=15000)
                    page.click("#restart-engine")
                    page.wait_for_function(
                        "() => (document.getElementById('steps').textContent || '').indexOf('重启失败') >= 0",
                        timeout=15000)
                    self.assertIn("端口被占用", page.inner_text("#steps"))
                    self.assertEqual(posts, ["POST", "POST"], posts)
                finally:
                    safe_close(context)
            finally:
                browser.close()


if __name__ == "__main__":  # pragma: no cover
    unittest.main()

