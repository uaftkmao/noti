"""托管：启动/停止 QQ 接入引擎，以及开机启动与偏好开关。

SnowLuma 是独立守护进程，QQ 由用户自己启动并登录，引擎只负责注入。
所以这一层不再有「退出电脑版 QQ / 事后恢复」——那套是 NapCat 时代
用独立 QQ 进程独占账号时才需要的。现在：

- 开始托管 = 启动引擎；
- 结束托管 = 停止引擎；
- 用户的 QQ 永远不归我们杀。
"""
from __future__ import annotations

import datetime as dt
import json
import logging
import os
import sys
import threading
from pathlib import Path
from typing import Any

from .config import update_env_file

LOGGER = logging.getLogger(__name__)

AUTOSTART_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
AUTOSTART_NAME = "notice-hub"

HOSTING_ENV_KEYS = {
    "auto_on_start": "NOTICEHUB_HOSTING_AUTO_ON_START",
    "autostart": "NOTICEHUB_AUTOSTART",
    "floatball_enabled": "NOTICEHUB_FLOATBALL_ENABLED",
}

_LIFECYCLE_LOCK = threading.Lock()
_STATE_WRITE_DELAYS = (0.01, 0.02, 0.04, 0.08, 0.16)


def _winreg() -> Any:
    import winreg  # 延迟导入：非 Windows 上模块仍可被导入

    return winreg


def _snowluma() -> Any:
    from . import snowluma_admin

    return snowluma_admin


# ------------------------------------------------------------------ 状态文件


def _state_path(settings: Any) -> Path:
    return Path(settings.data_dir) / "hosting.json"


def _read_state(settings: Any) -> dict[str, Any]:
    try:
        data = json.loads(_state_path(settings).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _write_state(settings: Any, state: dict[str, Any]) -> None:
    """原子写；Windows 上文件被杀毒/索引短暂占用时重试几次。"""
    path = _state_path(settings)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".json.tmp")
    payload = json.dumps(state, ensure_ascii=False)
    last: OSError | None = None
    for delay in (0.0, *_STATE_WRITE_DELAYS):
        if delay:
            import time

            time.sleep(delay)
        try:
            tmp.write_text(payload, encoding="utf-8")
            tmp.replace(path)
            return
        except OSError as exc:
            last = exc
    if last is not None:
        LOGGER.warning("写托管状态失败：%s", last)


# ------------------------------------------------------------------ 状态


def hosting_status(settings: Any | None = None) -> dict[str, Any]:
    """引擎与 QQ 的合并状态。页面只该信 ``engine.phase``。"""
    if settings is None:
        return {
            "ok": True,
            "engine": None,
            "engine_phase": "unknown",
            "engine_running": False,
            "engine_online": False,
            "engine_uin": "",
            "user_qq_path": None,
            "user_qq_running": False,
            "hosting_active": False,
            "hosting_since": None,
            "groups_selected": 0,
            "error": None,
        }
    error: str | None = None
    try:
        engine = _snowluma().status(settings)
    except Exception as exc:  # noqa: BLE001 - 状态读取失败不能把界面拖崩
        LOGGER.warning("读取引擎状态失败：%s", exc)
        engine = {}
        error = str(exc) or exc.__class__.__name__
    try:
        state = _read_state(settings)
    except (AttributeError, TypeError) as exc:
        LOGGER.warning("读取托管状态失败：%s", exc)
        state = {}
    whitelist = getattr(settings, "group_whitelist", ()) or ()
    return {
        "ok": error is None,
        "engine": engine,
        "engine_phase": engine.get("phase") or "unknown",
        "engine_running": bool(engine.get("running")),
        "engine_online": bool(engine.get("online")),
        "engine_uin": str(engine.get("uin") or ""),
        "user_qq_path": engine.get("qq_exe") or None,
        "user_qq_running": bool(engine.get("qq_running")),
        "hosting_active": bool(state.get("active")),
        "hosting_since": state.get("since"),
        "groups_selected": len(tuple(whitelist)),
        "error": error,
    }


def start(settings: Any, *, uin: str | None = None) -> dict[str, Any]:
    """开始托管：启动引擎。已经启动时不重复拉起。"""
    with _LIFECYCLE_LOCK:
        engine = _snowluma()
        if engine.is_running(settings):
            state = _read_state(settings)
            if not state.get("active"):
                _write_state(
                    settings,
                    {
                        "active": True,
                        "uin": state.get("uin"),
                        "since": dt.datetime.now().isoformat(timespec="seconds"),
                    },
                )
            return {
                "ok": True,
                "already_running": True,
                "steps": [{"step": "already-running", "ok": True, "skipped": True}],
                "engine": engine.status(settings),
                "error": None,
            }
        if not engine.installed(settings):
            return {
                "ok": False,
                "already_running": False,
                "steps": [{"step": "start-engine", "ok": False}],
                "engine": engine.status(settings),
                "error": "引擎还没安装：先点「安装引擎」。",
            }
        launched = engine.launch(settings)
        steps = [{"step": "start-engine", **launched}]
        if launched.get("ok"):
            _write_state(
                settings,
                {
                    "active": True,
                    "uin": (uin or "").strip() or None,
                    "since": dt.datetime.now().isoformat(timespec="seconds"),
                },
            )
        return {
            "ok": bool(launched.get("ok")),
            "already_running": False,
            "steps": steps,
            "engine": launched,
            "error": launched.get("error"),
        }


def stop(settings: Any, *, quitting: bool = False, budget: float = 5.0) -> dict[str, Any]:
    """结束托管：停止引擎。用户的 QQ 不动。"""
    with _LIFECYCLE_LOCK:
        result = _snowluma().stop(settings, fast=quitting)
        steps = [{"step": "stop-engine", **result}]
        _write_state(settings, {"active": False})
        return {
            "ok": bool(result.get("ok")),
            "steps": steps,
            "engine": result,
            "error": result.get("error"),
        }


# ------------------------------------------------------------------ 开机启动


def autostart_enabled() -> bool:
    try:
        winreg = _winreg()
    except ImportError:
        return False
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, AUTOSTART_KEY, 0, winreg.KEY_READ) as key:
            winreg.QueryValueEx(key, AUTOSTART_NAME)
    except OSError:
        return False
    return True


def set_autostart(enabled: bool, *, target: Path | str | None = None) -> dict[str, Any]:
    """写/删 HKCU\\...\\Run 下的开机启动项。只动我们自己那一个值，别的项一个不碰。"""
    if os.name != "nt":
        return {"ok": False, "enabled": bool(enabled), "target": None, "error": "仅支持 Windows"}
    try:
        winreg = _winreg()
    except ImportError as exc:
        return {"ok": False, "enabled": bool(enabled), "target": None, "error": str(exc)}
    exe = str(Path(target or sys.executable))
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, AUTOSTART_KEY, 0, winreg.KEY_SET_VALUE) as key:
            if enabled:
                winreg.SetValueEx(key, AUTOSTART_NAME, 0, winreg.REG_SZ, '"' + exe + '"')
            else:
                try:
                    winreg.DeleteValue(key, AUTOSTART_NAME)
                except FileNotFoundError:
                    pass
    except OSError as exc:
        return {"ok": False, "enabled": bool(enabled), "target": exe, "error": str(exc)}
    return {"ok": True, "enabled": bool(enabled), "target": exe, "error": None}


# ------------------------------------------------------------------ 偏好


def prefs(settings: Any) -> dict[str, bool]:
    return {
        "auto_on_start": bool(getattr(settings, "hosting_auto_on_start", False)),
        "autostart": bool(getattr(settings, "autostart", False)),
        "floatball_enabled": bool(getattr(settings, "floatball_enabled", False)),
    }


def save_prefs(settings: Any, values: dict[str, Any]) -> dict[str, Any]:
    """把托管开关写回 .env（只重写命中的行），并同步内存里的 settings。"""
    wanted = {key: values[key] for key in HOSTING_ENV_KEYS if key in values}
    if not wanted:
        return {"ok": False, "error": "没有可保存的键", "env": None}
    env_file = getattr(settings, "env_file", None)
    if not env_file:
        return {"ok": False, "error": "找不到 .env 路径", "env": None}
    updates = {HOSTING_ENV_KEYS[key]: ("1" if bool(value) else "0") for key, value in wanted.items()}
    result = update_env_file(env_file, updates)
    if not result.get("ok"):
        return {"ok": False, "error": result.get("error"), "env": str(env_file)}
    attrs = {
        "auto_on_start": "hosting_auto_on_start",
        "autostart": "autostart",
        "floatball_enabled": "floatball_enabled",
    }
    for key, value in wanted.items():
        setattr(settings, attrs[key], bool(value))
    autostart_result = set_autostart(bool(wanted["autostart"])) if "autostart" in wanted else None
    return {
        "ok": True,
        "error": None,
        "env": str(env_file),
        "updated": result.get("updated"),
        "added": result.get("added"),
        "autostart": autostart_result,
        "floatball_enabled": bool(getattr(settings, "floatball_enabled", False)),
    }
