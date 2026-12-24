"""QQ NT 客户端发现与进程工具（引擎无关）。

这些函数原先长在 NapCat 时代的引擎管理模块里。NapCat 是「带 loader 启动 QQ」，
引擎和 QQ 是同一套进程；SnowLuma 是「独立守护进程 + 注入已登录的 QQ」，
QQ 由用户自己启动。所以把「找 QQ / 看 QQ 在不在跑 / 起 QQ」单独拆出来，
引擎管理只负责自己的进程，两边不再互相绑死。
"""
from __future__ import annotations

import json
import logging
import os
import re
import subprocess
from pathlib import Path
from typing import Any

from . import ttl_cache
from .win_text import decode_console_output

LOGGER = logging.getLogger(__name__)

PROBE_TIMEOUT = 10.0
PROBE_CACHE_SECONDS = 10.0
_CACHE_TASKLIST = "qq:tasklist"
_CACHE_DETAILS = "qq:process-details"

QQ_ENV_KEY = "NOTI_QQ_EXE"
_LEGACY_QQ_ENV_KEYS = ("NOTICEHUB_QQ_EXE", "QQ_DIGEST_QQ_EXE")


def _run_probe(args: list[str], *, what: str) -> bytes | None:
    """起一个只读探针子进程。超时/失败只记 warning 并返回 None（按「查不到」处理）。"""
    try:
        return subprocess.check_output(
            args,
            stderr=subprocess.DEVNULL,
            timeout=PROBE_TIMEOUT,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000),
        )
    except subprocess.TimeoutExpired:
        LOGGER.warning("查询%s超过 %.0f 秒，本次按「查不到」处理", what, PROBE_TIMEOUT)
    except (OSError, subprocess.SubprocessError) as error:
        LOGGER.warning("查询%s失败（%s），本次按「查不到」处理", what, error)
    return None


def tasklist_rows() -> list[dict[str, str]]:
    """进程名 / PID 表，走 tasklist（比 PowerShell 快一个数量级），10 秒缓存。"""

    def produce() -> list[dict[str, str]]:
        raw = _run_probe(["tasklist.exe", "/FO", "CSV", "/NH"], what="进程列表")
        if raw is None:
            return []
        rows: list[dict[str, str]] = []
        for line in decode_console_output(raw).splitlines():
            parts = [item.strip().strip('"') for item in line.split('","')]
            if len(parts) < 2:
                continue
            name, pid = parts[0].strip('"'), parts[1].strip('"')
            if name and pid.isdigit():
                rows.append({"name": name, "pid": pid})
        return rows

    return ttl_cache.get(_CACHE_TASKLIST, PROBE_CACHE_SECONDS, produce, cache_empty=False)


def process_details() -> list[dict[str, Any]]:
    """进程全表（名字 / PID / 命令行 / 可执行路径）。只在真要命令行时才查，10 秒缓存。"""

    def produce() -> list[dict[str, Any]]:
        script = (
            "Get-CimInstance Win32_Process | "
            "Select-Object Name,ProcessId,ParentProcessId,CreationDate,CommandLine,ExecutablePath | ConvertTo-Json -Compress"
        )
        raw = _run_probe(["powershell.exe", "-NoProfile", "-Command", script], what="进程命令行")
        if raw is None:
            return []
        try:
            data = json.loads(decode_console_output(raw) or "[]")
        except json.JSONDecodeError:
            LOGGER.warning("进程表解析失败，本次按「查不到」处理")
            return []
        if isinstance(data, dict):
            data = [data]
        return [row for row in data if isinstance(row, dict)]

    return ttl_cache.get(_CACHE_DETAILS, PROBE_CACHE_SECONDS, produce, cache_empty=False)


def clear_probe_cache() -> None:
    """安装/启动/重启/停止之后主动失效：不许让用户看到缓存里的旧状态。"""
    for key in (_CACHE_TASKLIST, _CACHE_DETAILS):
        ttl_cache.clear(key)


def named_pids(name: str) -> list[int]:
    target = name.casefold()
    return [int(row["pid"]) for row in tasklist_rows() if row["name"].casefold() == target]


def _row_pid(row: dict[str, Any]) -> int:
    raw = row.get("ProcessId")
    if isinstance(raw, int):
        return raw
    return int(str(raw)) if str(raw or "").isdigit() else 0


def matching_pids(name: str, needle: str) -> list[int]:
    """命令行里含 ``needle`` 的指定进程号。只查不杀。"""
    if not needle:
        return []
    if not named_pids(name):
        return []
    wanted_name = name.casefold()
    wanted = needle.casefold()
    pids: list[int] = []
    for row in process_details():
        if str(row.get("Name") or "").casefold() != wanted_name:
            continue
        if wanted not in str(row.get("CommandLine") or "").casefold():
            continue
        pid = _row_pid(row)
        if pid:
            pids.append(pid)
    return pids


def kill_pids(pids: list[int], *, what: str = "进程", timeout: float = 5.0) -> list[int]:
    """按 PID 结束进程树。只给「已经确认是自己这套安装的」进程用。"""
    for pid in pids:
        try:
            subprocess.run(
                ["taskkill.exe", "/PID", str(pid), "/T", "/F"],
                check=False,
                timeout=timeout,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000),
            )
        except subprocess.TimeoutExpired:
            LOGGER.warning("结束%s %s 超时，继续往下走", what, pid)
    return pids


# ------------------------------------------------------------------ QQ 路径发现


def _path_from_registry_value(value: Any) -> Path | None:
    text = os.path.expandvars(str(value or "")).strip()
    match = re.match(r'^"([^"]+\.exe)"(?:,\d+)?', text, re.IGNORECASE)
    if not match:
        match = re.match(r"^(.+?\.exe)(?:,\d+)?(?:\s|$)", text, re.IGNORECASE)
    if match:
        return Path(match.group(1))
    if text:
        return Path(text) / "QQ.exe"
    return None


def registry_qq_exe() -> Path | None:
    """Read the installed QQ NT path from known registry values, without scanning disks."""
    try:
        import winreg
    except ImportError:
        return None

    known_keys = (
        (winreg.HKEY_CURRENT_USER, r"Software\Tencent\QQNT"),
        (winreg.HKEY_LOCAL_MACHINE, r"Software\Tencent\QQNT"),
        (winreg.HKEY_LOCAL_MACHINE, r"Software\WOW6432Node\Tencent\QQNT"),
    )
    uninstall_keys = (
        (winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Uninstall"),
        (winreg.HKEY_LOCAL_MACHINE, r"Software\Microsoft\Windows\CurrentVersion\Uninstall"),
        (winreg.HKEY_LOCAL_MACHINE, r"Software\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall"),
    )
    candidates: list[Path] = []

    def values_for(hive: Any, key_path: str) -> dict[str, Any]:
        values: dict[str, Any] = {}
        try:
            with winreg.OpenKey(hive, key_path) as key:
                index = 0
                while True:
                    try:
                        name, value, _ = winreg.EnumValue(key, index)
                    except OSError:
                        break
                    values[name.casefold()] = value
                    index += 1
        except OSError:
            pass
        return values

    for hive, key_path in known_keys:
        values = values_for(hive, key_path)
        # "install" 是腾讯 QQNT 自己写的值名；漏了它会把装在非系统盘的 QQ 判成「没装」。
        for name in ("install", "installpath", "installdir", "installlocation", "path", "exepath"):
            path = _path_from_registry_value(values.get(name))
            if path is not None:
                candidates.append(path)

    for hive, root in uninstall_keys:
        try:
            with winreg.OpenKey(hive, root) as key:
                index = 0
                while True:
                    try:
                        subkey = winreg.EnumKey(key, index)
                    except OSError:
                        break
                    index += 1
                    values = values_for(hive, root + "\\" + subkey)
                    display = str(values.get("displayname", "")).casefold()
                    if "qq" not in display and "腾讯" not in display and "qq" not in subkey.casefold():
                        continue
                    for name in ("installlocation", "displayicon"):
                        path = _path_from_registry_value(values.get(name))
                        if path is not None:
                            candidates.append(path)
        except OSError:
            pass

    for path in candidates:
        if path.name.casefold() == "qq.exe" and path.is_file():
            return path.resolve()
    return None


def running_qq_exe() -> Path | None:
    """正在运行的 QQ.exe 的完整路径；QQ 没开着或查不到时返回 None。"""
    if os.name != "nt":
        return None
    if not named_pids("QQ.exe"):
        return None
    for row in process_details():
        if str(row.get("Name") or "").casefold() != "qq.exe":
            continue
        text = str(row.get("ExecutablePath") or "").strip().strip('"')
        if not text:
            continue
        try:
            path = Path(text)
            if path.name.casefold() == "qq.exe" and path.is_file():
                return path.resolve()
        except OSError:
            continue
    return None


def _drive_root_qq_candidates() -> list[Path]:
    """各盘根目录下最常见的几种 QQ 安装位置（只看固定几个点，不遍历全盘）。"""
    candidates: list[Path] = []
    if os.name != "nt":
        return candidates
    for letter in "CDEFGH":
        base = Path(f"{letter}:\\")
        try:
            if not base.is_dir():
                continue
        except OSError:
            continue
        for relative in (
            ("QQ", "QQ.exe"),
            ("Tencent", "QQ", "QQ.exe"),
            ("Tencent", "QQNT", "QQ.exe"),
            ("Program Files", "Tencent", "QQNT", "QQ.exe"),
            ("Program Files (x86)", "Tencent", "QQNT", "QQ.exe"),
        ):
            candidates.append(base.joinpath(*relative))
    return candidates


def find_qq_exe(preferred_roots: tuple[Path, ...] = ()) -> Path | None:
    """Find QQ NT locally: env override, registry, standard paths, then the running one."""
    candidates: list[Path] = []
    for root in preferred_roots:
        root = Path(root)
        candidates.append(root if root.name.casefold() == "qq.exe" else root / "QQ.exe")
    env_path = os.environ.get(QQ_ENV_KEY, "")
    if not env_path:
        for legacy_key in _LEGACY_QQ_ENV_KEYS:
            if legacy_key in os.environ:
                env_path = os.environ[legacy_key]
                break
    env_path = env_path.strip().strip('"')
    if env_path:
        candidates.append(Path(env_path))
    registered = registry_qq_exe()
    if registered is not None:
        candidates.append(registered)

    program_roots = [
        os.environ.get("ProgramFiles", r"C:\Program Files"),
        os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)"),
        os.environ.get("LOCALAPPDATA", ""),
        os.environ.get("APPDATA", ""),
    ]
    for raw in program_roots:
        if not raw:
            continue
        base = Path(raw)
        candidates.extend((
            base / "Tencent" / "QQ" / "QQ.exe",
            base / "Tencent" / "QQNT" / "QQ.exe",
            base / "Programs" / "Tencent" / "QQ" / "QQ.exe",
            base / "Programs" / "Tencent" / "QQNT" / "QQ.exe",
        ))
    candidates.extend(_drive_root_qq_candidates())
    # 正在运行的 QQ 放最后：查它要先起一次 PowerShell，而前面这些候选全靠注册表 / 文件 stat。
    running = running_qq_exe()
    if running is not None:
        candidates.append(running)
    seen: set[str] = set()
    for path in candidates:
        key = os.path.normcase(str(path))
        if key in seen:
            continue
        seen.add(key)
        try:
            if path.name.casefold() == "qq.exe" and path.is_file():
                return path.resolve()
        except OSError:
            continue
    return None


def launch_qq(exe: Path) -> dict[str, Any]:
    """启动用户自己的 QQ。

    不注入、不带 loader：SnowLuma 会在引擎侧发现这个进程并自动注入。
    这里只负责「把 QQ 打开」；成功与否由调用方过几秒复查进程表确认。
    """
    try:
        proc = subprocess.Popen(
            [str(exe)],
            cwd=str(exe.parent),
            creationflags=getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0),
        )
    except OSError as exc:
        return {"ok": False, "pid": None, "error": f"启动 QQ 失败：{exc}"}
    return {"ok": True, "pid": proc.pid, "error": None}
