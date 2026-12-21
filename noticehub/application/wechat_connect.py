"""一键接入电脑微信：后台提取本机微信数据库密钥，写入 .env 并打开微信接入。

以前这一步要用户找 AI 助手跑 `python -m noticehub.wechat_receiver --write-env`；
现在设置页按钮直接在本进程里跑同一套提取逻辑（只读内存、不发送任何消息），
进度放在内存里供页面轮询，页面刷新或关掉都不影响后台继续跑。
"""

from __future__ import annotations

import logging
import os
import threading
import time
from pathlib import Path
from typing import Any

from noticehub.config import update_env_file
from noticehub.wechat_receiver import (
    WechatScanError,
    _upsert_env_key,
    clear_storage_cache,
    find_pids,
    last_key_failure,
    locate_storage,
    resolve_key,
    scan_error_hint,
    storage_unavailable_hint,
)

LOGGER = logging.getLogger(__name__)

_WECHAT_CONNECT_HINT = (
    "先在这台电脑上打开并登录微信 4.x，保持微信别退出，再点「一键接入电脑微信」。"
)


def _now_text() -> str:
    return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime())


def _idle_job() -> dict[str, Any]:
    return {
        "state": "idle",
        "stage": "",
        "detail": "",
        "error": "",
        "hint": "",
        "error_category": "",
        "started_at": "",
        "finished_at": "",
        "key_saved": False,
    }


class WechatConnectRunner:
    """同一时刻只跑一个后台提取任务；状态只保存在内存里，密钥本身绝不进快照。"""

    def __init__(self, server: Any) -> None:
        self.server = server
        self._lock = threading.Lock()
        self._job: dict[str, Any] = _idle_job()
        self._thread: threading.Thread | None = None

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            return dict(self._job)

    def start(self) -> dict[str, Any]:
        with self._lock:
            if self._job.get("state") == "running":
                return {**self._job, "already_running": True}
            self._job = _idle_job()
            self._job.update({
                "state": "running",
                "stage": "正在查找微信数据目录…",
                "started_at": _now_text(),
            })
        try:
            thread = threading.Thread(target=self._run, name="wechat-connect", daemon=True)
            self._thread = thread
            thread.start()
        except Exception as error:  # noqa: BLE001 - 线程起不来也要如实报失败，不能停在「正在接入」
            self._finish(
                "failed",
                error="没能启动接入任务：%s" % (str(error) or "后台任务没有启动"),
                hint="再点一次「一键接入电脑微信」；还不行就重启群务台。",
                category="other",
            )
        return self.snapshot()

    def wait(self, timeout: float = 10.0) -> dict[str, Any]:
        """等到本轮任务结束（测试与收尾用；正常页面走轮询）。"""
        thread = self._thread
        if thread is not None and thread.is_alive():
            thread.join(timeout)
        return self.snapshot()

    def _update(self, **fields: Any) -> None:
        with self._lock:
            if self._job.get("state") == "running":
                self._job.update(fields)

    def _finish(
        self,
        state: str,
        *,
        error: str = "",
        hint: str = "",
        category: str = "",
        key_saved: bool | None = None,
    ) -> None:
        with self._lock:
            self._job.update({
                "state": state,
                "finished_at": _now_text(),
                "error": error,
                "hint": hint,
                "error_category": category,
            })
            if key_saved is not None:
                self._job["key_saved"] = bool(key_saved)
            if state == "succeeded":
                self._job.update({"stage": "已接入电脑微信", "detail": ""})
            else:
                self._job["stage"] = "接入没有完成"

    def _run(self) -> None:
        try:
            self._connect()
        except Exception as error:  # noqa: BLE001 - 任何意外都要落成可读的失败，不能卡在「正在接入」
            LOGGER.exception("一键接入电脑微信失败")
            self._finish(
                "failed",
                error="接入出错：%s" % (str(error) or error.__class__.__name__),
                hint="再点一次「一键接入电脑微信」；还不行就把这条提示反馈给开发者。",
                category="other",
            )

    def _connect(self) -> None:
        settings = self.server.settings
        if os.name != "nt":
            self._finish(
                "failed",
                error="一键接入只支持 Windows 电脑上的微信。",
                hint="换到装了微信的 Windows 电脑上运行群务台，或在下面「手动填写密钥」里填 64 位十六进制密钥。",
                category="unsupported",
            )
            return

        env_file = str(getattr(settings, "env_file", "") or "").strip()
        if not env_file:
            self._finish(
                "failed",
                error="找不到 .env 文件路径，密钥没有保存。",
                hint="确认群务台安装目录里的 .env 可写，再重试。",
                category="env_write_failed",
            )
            return

        self._update(stage="正在查找微信数据目录…")
        clear_storage_cache()
        storage_dir = str(getattr(settings, "wechat_dir", "") or "").strip() or None
        storage = locate_storage(storage_dir)
        if storage is None:
            hint = storage_unavailable_hint() or (
                "确认微信已在这台电脑上登录；改过微信存储位置的话，在下面「微信数据目录」里填一下。"
            )
            self._finish("failed", error="没有找到微信本地数据目录。", hint=hint, category="storage_missing")
            return

        try:
            find_pids()
        except Exception as error:  # noqa: BLE001 - 把程序给的原因原样带给用户
            reason = str(error) or "没找到运行中的微信"
            self._finish("failed", error=reason, hint=_WECHAT_CONNECT_HINT, category="not_logged_in")
            return

        self._update(
            stage="正在提取微信数据库密钥…",
            detail="要扫描微信进程内存，首次通常 3–6 分钟（本机实测 190–390 秒）。可以先去做别的，页面关掉也不影响；回来再看进度。",
        )

        def progress(text: str) -> None:
            self._update(stage="正在扫描微信进程内存…", detail=str(text or ""))

        try:
            key = resolve_key(storage, progress=progress, allow_scan_with_manual=True)
        except WechatScanError as error:
            category = str(getattr(error, "category", "") or "other")
            self._finish(
                "failed",
                error=str(error) or "扫描不到微信密钥",
                hint=scan_error_hint(category) or _WECHAT_CONNECT_HINT,
                category=category,
            )
            return
        except ValueError as error:
            # 手填的旧密钥解不开当前库：说清是哪一步，别让用户以为一键接入坏了。
            self._finish(
                "failed",
                error=str(error),
                hint="先清空下面「微信数据库密钥」里那把旧密钥并保存，再点「一键接入电脑微信」。",
                category="bad_manual_key",
            )
            return
        if not key:
            failure = last_key_failure()
            category = str(failure.get("category") or "other")
            reason = str(failure.get("message") or "内存里没扫到能解开当前数据库的密钥")
            self._finish(
                "failed",
                error="扫描不到微信密钥：%s" % reason,
                hint=scan_error_hint(category) or _WECHAT_CONNECT_HINT,
                category=category,
            )
            return
        if len(key) != 32:
            self._finish(
                "failed",
                error="提取到的密钥长度不对（应为 32 字节），没有保存。",
                hint="再点一次「一键接入电脑微信」；仍然这样就把这条提示反馈给开发者。",
                category="other",
            )
            return

        key_hex = bytes(key).hex()
        self._update(stage="密钥已找到，正在保存并开启微信…", detail="")
        try:
            _upsert_env_key(Path(env_file), key_hex)
            result = update_env_file(Path(env_file), {"NOTICEHUB_WECHAT_ENABLED": "1"})
            if not result.get("ok"):
                raise OSError(str(result.get("error") or ".env 写入失败"))
        except OSError as error:
            self._finish(
                "failed",
                error="写入 .env 失败：%s" % error,
                hint="确认安装目录里的 .env 可写（别放在需要管理员权限的目录），然后重试。",
                category="env_write_failed",
            )
            return

        settings.wechat_key = key_hex
        os.environ["NOTICEHUB_WECHAT_KEY"] = key_hex
        settings.wechat_enabled = True
        os.environ["NOTICEHUB_WECHAT_ENABLED"] = "1"
        reload_reader = getattr(self.server, "reload_wechat", None)
        if callable(reload_reader):
            try:
                reload_reader()
            except Exception:  # noqa: BLE001 - 密钥已保存，读取器重载失败只记日志，不把接入说成失败
                LOGGER.exception("一键接入后重载微信读取器失败")
        LOGGER.info("一键接入电脑微信完成：密钥已写入 .env 并开启微信（存储=%s）", storage)
        self._finish("succeeded", key_saved=True)
