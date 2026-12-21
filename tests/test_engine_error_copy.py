"""引擎离线时的用户可见错误文案。"""

from __future__ import annotations

import threading
import unittest
from types import SimpleNamespace

from noticehub import webapp


class FriendlyEngineErrorTests(unittest.TestCase):
    def test_connection_refused_tells_user_to_start_engine_and_login(self) -> None:
        text = webapp._friendly_engine_error(
            "引擎接口没应答：<urlopen error [WinError 10061] 由于目标计算机积极拒绝，无法连接。>"
        )
        self.assertIn("启动引擎", text)
        self.assertIn("登录", text)
        self.assertNotIn("10061", text)

    def test_token_mismatch_tells_user_to_restart_engine(self) -> None:
        self.assertIn("重启引擎", webapp._friendly_engine_error("HTTP 401: invalid token"))

    def test_unknown_error_is_kept_verbatim(self) -> None:
        self.assertEqual(webapp._friendly_engine_error("群列表返回不是数组"), "群列表返回不是数组")

    def test_group_status_returns_the_friendly_text(self) -> None:
        fake = SimpleNamespace(
            qq_group_refresh_lock=threading.Lock(),
            qq_group_refresh_status={
                "last_error": "引擎接口没应答：<urlopen error [WinError 10061]>",
                "is_fetching": False,
            },
        )
        payload = webapp.TaskWebServer.qq_group_status(fake)
        self.assertIn("启动引擎", payload["last_error"])
        self.assertNotIn("10061", payload["last_error"])


if __name__ == "__main__":
    unittest.main()
