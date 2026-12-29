# -*- coding: utf-8 -*-
"""推送渠道管理界面的结构：静态读文件，不依赖浏览器。

第三方通知渠道默认下架：入口隐藏、代码保留（见 DISABLED_PUSH_CHANNELS）。
恢复后设置页只留「通知渠道」入口行；配置表单收进「管理推送渠道」弹窗，
渠道与企微小节都用页签切换，不再用折叠三角摊在设置页上。
已配置渠道有列表，可编辑、可逐个移除。
"""

from __future__ import annotations

import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
WEB = ROOT / "noti" / "web_static"


class PushManagerLayoutTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.page = (WEB / "page.html").read_text(encoding="utf-8")
        cls.settings = (WEB / "js" / "settings.js").read_text(encoding="utf-8")

    def test_third_party_channels_hidden_by_default_but_code_kept(self) -> None:
        """下架名单里的渠道入口隐藏：面板默认 hidden、导航带 hidden、
        企微状态不再主动请求；表单与页签代码保留，恢复时去掉名单即可。"""
        self.assertIn(
            "var DISABLED_PUSH_CHANNELS = ['wecom', 'wxpusher', 'serverchan', 'pushplus', 'custom'];",
            self.settings,
        )
        self.assertIn("if (PUSH_CHANNELS_ALL_DISABLED) pushPanel.hidden = true;", self.settings)
        self.assertIn(
            "if (DISABLED_PUSH_CHANNELS.indexOf('wecom') < 0) refreshWecomStatus();",
            self.settings,
        )
        self.assertIn('<button type="button" data-goto="push" hidden>通知渠道</button>', self.page)
        # 代码没删：入口、弹窗、五个页签都还在源码里。
        for text in ('id="push-open-manager"', 'id="push-manager-dialog"',
                     'data-push-tab="wecom"', 'data-push-tab="wxpusher"',
                     'data-push-tab="serverchan"', 'data-push-tab="pushplus"',
                     'data-push-tab="custom"'):
            self.assertIn(text, self.settings, text)

    def test_no_longer_a_standalone_card(self) -> None:
        self.assertNotIn("wecomPanel.dataset.settingAnchor = 'wecom'", self.settings)
        self.assertNotIn("root.appendChild(wecomPanel)", self.settings)
        self.assertNotIn('data-goto="wecom"', self.page, "导航里不该再留独立入口")

    def test_settings_page_only_has_entry(self) -> None:
        for text in (
            'id="push-entry-summary"',
            'id="push-open-manager"',
            "管理推送渠道",
            "添加推送渠道",
            'id="push-manager-dialog"',
            'id="push-configured"',
            "已配置的渠道",
        ):
            self.assertIn(text, self.settings, f"缺入口/管理界面：{text}")
        self.assertIn("还没配置，推荐先加企业微信机器人", self.settings)
        self.assertIn("'已配置 '+list.length+' 个：'", self.settings)

    def test_channels_are_tabs_not_details(self) -> None:
        for key in ("wecom", "wxpusher", "serverchan", "pushplus", "custom"):
            self.assertIn(f'data-push-tab="{key}"', self.settings)
            self.assertIn(f'data-push-panel="{key}"', self.settings)
        self.assertIn("企业微信机器人（推荐）", self.settings)
        self.assertNotIn('<details class="push-channel"', self.settings)
        self.assertNotIn("方式一：", self.settings)
        self.assertNotIn("方式二：", self.settings)
        self.assertNotIn("方式三：", self.settings)
        self.assertNotIn(".push-channel>summary", self.page)
        self.assertNotIn(".wecom-sec>summary", self.page)

    def test_wecom_sections_are_tabs(self) -> None:
        self.assertEqual(self.settings.count('class="wecom-sec"'), 4)
        for key in ("config", "test", "budget", "persona"):
            self.assertIn(f'data-wecom-tab="{key}"', self.settings)
            self.assertIn(f'data-wecom-panel="{key}"', self.settings)
        self.assertNotIn('<details class="wecom-sec"', self.settings)

    def test_configured_channels_can_be_removed_one_by_one(self) -> None:
        self.assertIn("function removePushChannel", self.settings)
        self.assertIn("wecom_clear:true", self.settings)
        self.assertIn("PUSH_CHANNEL_FIELDS", self.settings)
        self.assertNotIn('id="push-clear"', self.settings)
        self.assertNotIn("清空重填", self.settings)
        self.assertIn("wecom:'企业微信'", self.settings)
        # /api/meta 的 channels 是展示名；已配置列表必须用 push_channel_ids，
        # 否则每一行都匹配不到页签，编辑/移除按钮全部不显示。
        self.assertIn("data.push_channel_ids", self.settings)

    def test_output_sits_after_last_section(self) -> None:
        last_section = self.settings.rfind('class="wecom-sec"')
        output = self.settings.find('id="wecom-output"')
        self.assertGreater(last_section, 0)
        self.assertGreater(output, last_section, "反馈区要在 4 节之后常显")

    def test_badges_present(self) -> None:
        for badge in ("wecom-badge-link", "wecom-badge-model", "wecom-badge-kb"):
            self.assertIn(badge, self.settings, f"缺徽标 {badge}")

    def test_status_text_moved_to_sr_only(self) -> None:
        self.assertRegex(
            self.settings,
            r'id="wecom-status"\s+class="sr-only"',
            "完整状态摘要应退到 sr-only，视觉上由徽标承担",
        )


if __name__ == "__main__":
    unittest.main()
