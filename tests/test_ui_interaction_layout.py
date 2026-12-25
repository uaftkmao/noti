# -*- coding: utf-8 -*-
"""交互优化包的结构契约：静态读文件，不依赖浏览器。

待办「已过期/已完成」整行按钮 + 展开状态保持；设置左导航自滚动与四组目录；
关于面板合并（咖啡入口/贡献头像/关于小诺）；剩余折叠统一整行 + 小三角。
真行为（连续完成不折叠等）在 tests/test_ui_browser.py 里验。
"""

from __future__ import annotations

import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
WEB = ROOT / "noti" / "web_static"


class TaskSectionToggleTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.page = (WEB / "page.html").read_text(encoding="utf-8")
        cls.settings = (WEB / "js" / "settings.js").read_text(encoding="utf-8")
        cls.pair = (WEB / "js" / "pair.js").read_text(encoding="utf-8")
        cls.guide = (WEB / "js" / "guide.js").read_text(encoding="utf-8")

    def test_collapsed_sections_are_whole_row_buttons_without_expand_text(self) -> None:
        # 分组头是整行 button，aria-expanded 表达状态，右侧只有小三角。
        self.assertIn("el('button', 'section-head section-toggle')", self.page)
        self.assertIn("head.setAttribute('aria-expanded', open ? 'true' : 'false')", self.page)
        self.assertIn("el('span', 'section-chevron', '›')", self.page)
        self.assertIn(".section-toggle{", self.page)
        self.assertRegex(self.page, r"\.section-toggle\{[^}]*min-height:44px")
        self.assertIn(".section-toggle:hover{background:var(--teal-soft)}", self.page)
        self.assertIn(".section-toggle:focus-visible{outline:2px solid var(--teal)", self.page)
        # 不写「展开/收起」文字，也不许退回 details/summary 分组头。
        section_fn = self.page.split("function section(title, tasks, options)", 1)[1].split("\nfunction ", 1)[0]
        self.assertNotIn("展开", section_fn)
        self.assertNotIn("收起", section_fn)
        self.assertNotIn("details.section", self.page)

    def test_section_open_state_persists_across_rerender_and_reload(self) -> None:
        self.assertIn("var TASK_SECTION_KEY = 'nh_task_sections_open'", self.page)
        self.assertIn("localStorage.getItem(TASK_SECTION_KEY)", self.page)
        self.assertIn("localStorage.setItem(TASK_SECTION_KEY, JSON.stringify(taskSectionOpen))", self.page)
        self.assertIn("var open = !!taskSectionOpen[key]", self.page)
        self.assertIn("list.hidden = !open", self.page)

    def test_card_detail_folds_keep_open_state_and_correction_drafts(self) -> None:
        for kind in ("'details'", "'source'", "'urgent'", "'correction'"):
            self.assertIn(f"taskFold(task, {kind}", self.page)
        self.assertIn("taskDetailOpen[key] = box.open", self.page)
        self.assertIn("if (taskDetailOpen[key]) box.open = true", self.page)
        self.assertIn("taskCorrectionDrafts", self.page)

    def test_render_preserves_scroll_and_focus(self) -> None:
        render_fn = self.page.split("function render(data)", 1)[1].split("\nfunction syncTasks()", 1)[0]
        self.assertIn("var scrollBefore = window.scrollY", render_fn)
        self.assertIn("window.scrollTo(window.scrollX, scrollBefore)", render_fn)
        self.assertIn("focusTarget.focus({preventScroll: true})", render_fn)
        # 变更操作先禁用卡内按钮会让已聚焦按钮失焦到 body，焦点意图必须在
        # 禁用前存入 pendingTaskFocus，render() 捕获不到时消费它。
        self.assertIn("if (!focusBefore && pendingTaskFocus) focusBefore = pendingTaskFocus;",
                      render_fn)
        mutation_fn = self.page.split("function runTaskMutation(", 1)[1].split(
            "\nfunction sendUrgentOverride", 1)[0]
        self.assertLess(mutation_fn.index("pendingTaskFocus = {"),
                        mutation_fn.index("controls[i].disabled = true"))

    def test_check_and_card_buttons_have_40px_hit_area(self) -> None:
        self.assertRegex(self.page, r"\.task \.check\{[^}]*width:40px;height:40px")
        self.assertRegex(self.page, r"\.task \.check::before\{[^}]*width:20px;height:20px")
        self.assertIn(".task .acts .btn,.task .correct-btn{min-height:40px}", self.page)
        self.assertRegex(self.page, r"\.task details>summary\{[^}]*min-height:40px")


class SettingsNavAndAboutTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.page = (WEB / "page.html").read_text(encoding="utf-8")
        cls.settings = (WEB / "js" / "settings.js").read_text(encoding="utf-8")
        cls.pair = (WEB / "js" / "pair.js").read_text(encoding="utf-8")
        cls.guide = (WEB / "js" / "guide.js").read_text(encoding="utf-8")

    def test_subnav_self_scrolls_with_thin_scrollbar(self) -> None:
        subnav = re.search(r"\.settings-subnav\{([^}]*)\}", self.page).group(1)
        self.assertIn("position:sticky", subnav)
        self.assertIn("max-height:calc(100vh - var(--island-pad) - var(--space-8))", subnav)
        self.assertIn("overflow-y:auto", subnav)
        self.assertIn("scrollbar-width:thin", subnav)
        self.assertIn(".settings-subnav::-webkit-scrollbar{width:6px}", self.page)
        self.assertNotIn("is-tall", self.page)

    def test_directory_groups_and_no_support_nav_item(self) -> None:
        groups = re.findall(
            r'<div data-settings-group="([a-z]+)"><div class="grp">([^<]+)</div>',
            self.page)
        self.assertEqual(groups, [("access", "消息源"), ("runtime", "运行"),
                                  ("maintenance", "维护"), ("about", "外观与关于")])
        self.assertNotIn('data-goto="support"', self.page)
        self.assertNotIn("整理与提醒", self.page)
        # 通知渠道并入消息源，不再独占一组。
        access = self.page.split('data-settings-group="access"', 1)[1].split(
            'data-settings-group="runtime"', 1)[0]
        self.assertIn('data-goto="push"', access)

    def test_about_panel_merged_with_coffee_contributors_and_card(self) -> None:
        self.assertNotIn("dataset.settingAnchor='support'", self.settings)
        self.assertNotIn("支持开发者", self.page + self.settings)
        for text in ('id="coffee-open"', 'id="coffee-view"', 'id="coffee-back"',
                     "请作者喝杯咖啡", "金额随意", 'id="donate-qr"',
                     'id="contributor-avatars"', "<h3>贡献</h3>",
                     "<h3>关于小诺</h3>", 'id="about-version"',
                     "MIT License · 数据仅存本地"):
            self.assertIn(text, self.page, text)
        self.assertIn("setupAboutExtras();", self.settings)
        self.assertIn("donateImage.src = '/api/donate/qr.png'", self.settings)
        self.assertIn("view.hidden = false", self.settings)
        self.assertIn("main.hidden = false", self.settings)

    def test_contributors_avatar_only_user_first_with_fallback(self) -> None:
        self.assertIn("https://github.com/uaftkmao.png", self.settings)
        self.assertIn("main: true", self.settings)
        self.assertIn("'contributor-avatar' + (person.main ? ' is-main' : '')", self.settings)
        self.assertRegex(self.page, r"\.contributor-avatar\.is-main\{width:56px;height:56px")
        # 无网降级：破图换成首字母圆。
        self.assertIn("img.onerror = function () { img.replaceWith(fallback); }", self.settings)
        # 贡献区只有头像：头像容器里不拼名字文字（名字只进 alt/title）。
        setup = self.settings.split("function setupAboutExtras()", 1)[1].split("\nfunction ", 1)[0]
        self.assertNotIn("createTextNode(person.name", setup)

    def test_remaining_folds_are_whole_row_with_chevron(self) -> None:
        self.assertIn('<details id="cx-manual-option" class="fold">', self.settings)
        self.assertIn('<details id="wx-key-guide" class="fold"><summary>取不到密钥？手动填写</summary>',
                      self.settings)
        self.assertIn('<details class="fold"><summary>换一台电脑</summary>', self.pair)
        self.assertIn('<details id="pair-firewall-manual" class="firewall-manual fold">', self.pair)
        self.assertIn("manual.className = 'fold';", self.guide)
        self.assertRegex(self.page, r"details\.fold>summary\{[^}]*min-height:44px")
        self.assertIn('details.fold>summary::after{', self.page)
        self.assertIn("details.fold[open]>summary::after{transform:rotate(90deg)}", self.page)
        # 展开态保存与搜索自动展开行为保留。
        self.assertIn("captureSettingDetails", self.settings)
        self.assertIn("if (parent.tagName === 'DETAILS') parent.open = true;", self.page)


if __name__ == "__main__":
    unittest.main()
