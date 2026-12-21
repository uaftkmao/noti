# -*- coding: utf-8 -*-
"""企业微信卡的结构：静态读文件，不依赖浏览器。

企业微信不再单开一张卡——它整体并进「通知渠道」的方式一（推荐位）。
这里钉死四件事：并进了 push 卡、置顶成方式一、其他通道编号顺延、
卡内 4 个可折叠小节与徽标仍在。避免下次重排把它又拆成游离卡片。
"""

from __future__ import annotations

import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
WEB = ROOT / "noticehub" / "web_static"


class WecomCardLayoutTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.page = (WEB / "page.html").read_text(encoding="utf-8")
        cls.settings = (WEB / "js" / "settings.js").read_text(encoding="utf-8")

    def test_no_longer_a_standalone_card(self) -> None:
        self.assertNotIn("wecomPanel.dataset.settingAnchor = 'wecom'", self.settings)
        self.assertNotIn("root.appendChild(wecomPanel)", self.settings)
        self.assertNotIn('data-goto="wecom"', self.page, "导航里不该再留独立入口")

    def test_embedded_as_push_channel_one(self) -> None:
        self.assertIn('channel.dataset.channel = \'wecom\'', self.settings)
        self.assertIn("方式一：企业微信机器人（推荐）", self.settings)
        # 必须插到现有第一个通道之前，才能是「方式一」
        self.assertIn("box.insertBefore(channel, first)", self.settings)

    def test_other_channels_consolidated(self) -> None:
        # 三个微信通道收进「方式二」一组，自己再按推荐顺序列在组内；机器人类统一成方式三。
        for text in (
            "方式二：微信推送（三选一）",
            "方式三：钉钉 / 飞书 / 自己的群机器人",
            "WxPusher（推荐）",
            "Server 酱（只需一个值）",
            "PushPlus（只需一个值）",
        ):
            self.assertIn(text, self.settings, f"缺文案：{text}")
        self.assertIn("rename('wechat', '方式二：微信推送（三选一）');", self.settings)
        self.assertIn("rename('custom', '方式三：钉钉 / 飞书 / 自己的群机器人');", self.settings)
        # 整组默认收起，避免一进设置卡就很长。
        self.assertIn("if (wx) wx.open = false;", self.settings)
        # 顺序：WxPusher → Server 酱 → PushPlus，且三者都在微信组里、不单列方式编号。
        wx_block = self.settings[
            self.settings.index('data-channel="wechat"'):self.settings.index('data-channel="custom"')
        ]
        self.assertLess(wx_block.index('data-channel="wxpusher"'), wx_block.index('data-channel="serverchan"'))
        self.assertLess(wx_block.index('data-channel="serverchan"'), wx_block.index('data-channel="pushplus"'))
        for legacy in ("方式二：微信推送（WxPusher）", "方式三：Server 酱", "方式四：PushPlus", "方式五："):
            self.assertNotIn(legacy, self.settings, legacy)

    def test_card_has_four_sections(self) -> None:
        self.assertEqual(
            self.settings.count('class="wecom-sec"'),
            4,
            "企业微信卡应该有 4 个可折叠小节",
        )
        self.assertEqual(
            self.settings.count('class="wecom-sec" open'),
            1,
            "只有「接入配置」默认展开",
        )

    def test_output_sits_after_last_section(self) -> None:
        last_section = self.settings.rfind('class="wecom-sec"')
        output = self.settings.find('id="wecom-output"')
        self.assertGreater(last_section, 0)
        self.assertGreater(output, last_section, "反馈区要在 4 节之后常显，否则收起时看不到结果")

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
