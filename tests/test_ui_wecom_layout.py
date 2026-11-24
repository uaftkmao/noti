# -*- coding: utf-8 -*-
"""企业微信卡的归类与结构：静态读文件，不依赖浏览器。

为什么单独钉：这张卡曾经既不在左导航、也不在 SETTINGS_GROUPS 里，
于是排到设置页最顶部、用户找不到；卡内 5 段又是平铺的。这里把
「导航有入口」「进对了折叠组」「卡内分成 4 节」「反馈区在最后一节之后」
四件事钉死，避免下次重排又把它挤出去。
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

    def test_nav_has_wecom_entry(self) -> None:
        self.assertIn('data-goto="wecom"', self.page)

    def test_wecom_is_in_access_group(self) -> None:
        # 取 SETTINGS_GROUPS 里 access 那一项的 anchors 数组
        match = re.search(
            r"key:\s*'access'.*?anchors:\s*\[(.*?)\]",
            self.page,
            re.S,
        )
        self.assertIsNotNone(match, "SETTINGS_GROUPS 里找不到 access 组")
        anchors = [item.strip().strip("'\"") for item in match.group(1).split(",")]
        self.assertIn("wecom", anchors, f"access 组缺 wecom：{anchors}")
        # 同时确认它没被重复登记到别的组（重复会让 groupedCorrectly 反复重建）
        others = re.findall(r"key:\s*'(?!access)[a-z]+'.*?anchors:\s*\[(.*?)\]", self.page, re.S)
        for block in others:
            self.assertNotIn("'wecom'", block, "wecom 被登记到了第二个分组")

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
