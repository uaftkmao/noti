"""SnowLuma 引擎管理：安装、写配置、启停、状态。

与 NapCat 时代最大的区别：
- SnowLuma 是独立守护进程，QQ 由用户自己启动并登录，引擎只负责注入；
- OneBot 的 HTTP 服务（默认 3000）要等账号会话建立后才监听，所以「引擎启动成功」
  只能用进程存活 + WebUI 端口应答来判定，不能拿 OneBot API 当启动成功条件；
- 二维码在 QQ 客户端窗口里，没有接口可抓，页面只做登录引导。

项目硬规矩：动作发出去不算成功。安装要校验解压结果，启动要真连上 WebUI 端口，
停止要复查进程表；失败必须带可执行的下一步。
"""
from __future__ import annotations

import json
import logging
import os
import secrets
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
import zipfile
from pathlib import Path
from typing import Any, Callable, Iterator

from . import config as config_module
from . import qq_client

LOGGER = logging.getLogger(__name__)

ENGINE_NAME = "SnowLuma"
DEFAULT_API_URL = "http://127.0.0.1:3000"
DEFAULT_RECEIVER_URL = "http://127.0.0.1:8765/onebot/event"
DEFAULT_WEBUI_PORT = 5099
ENGINE_ENTRY = "index.mjs"
BUNDLED_PACKAGE = Path(__file__).resolve().parent.parent / "packaging" / "snowluma" / "SnowLuma-win-x64.zip"

LAUNCH_WAIT_SECONDS = 25.0
API_TIMEOUT_SECONDS = 5.0
PORT_PROBE_TIMEOUT = 0.6
MIN_PACKAGE_BYTES = 1 * 1024 * 1024


class EngineError(Exception):
    """可直接回给用户的安装/启动错误。"""


# ------------------------------------------------------------------ 路径


def engine_dir(settings: Any) -> Path:
    home = getattr(settings, "snowluma_home", None)
    if home:
        return Path(home).expanduser().resolve()
    return (Path(settings.data_dir) / "engine" / "snowluma").resolve()


def config_dir(settings: Any) -> Path:
    return engine_dir(settings) / "config"


def entry_path(settings: Any) -> Path:
    return engine_dir(settings) / ENGINE_ENTRY


def node_path(settings: Any) -> str:
    """优先用发布包自带的 node.exe；没有才退回 PATH 里的 node。"""
    bundled = engine_dir(settings) / "node.exe"
    if bundled.is_file():
        return str(bundled)
    found = shutil.which("node")
    if not found:
        raise EngineError(
            "引擎目录里没有 node.exe，系统 PATH 里也找不到 Node；请重新安装引擎，或把 Node 24.22 以上版本加进 PATH。"
        )
    return found


def installed(settings: Any) -> bool:
    return entry_path(settings).is_file()


def read_release(settings: Any) -> dict[str, Any]:
    path = engine_dir(settings) / "release.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def version(settings: Any) -> str:
    return str(read_release(settings).get("version") or "")


# ------------------------------------------------------------------ 安装


PACKAGE_RELATIVE_PATHS = (
    Path("engine-package") / "SnowLuma-win-x64.zip",
    Path("engine-package") / "snowluma" / "SnowLuma-win-x64.zip",
    Path("packaging") / "snowluma" / "SnowLuma-win-x64.zip",
)


def _iter_bundled_packages() -> Iterator[Path]:
    """源码树、以及打包后的安装目录（exe 旁边）都算「随程序附带」。"""
    if BUNDLED_PACKAGE.is_file():
        yield BUNDLED_PACKAGE
    roots = {Path(sys.executable).resolve().parent}
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        roots.add(Path(meipass).resolve())
    for root in roots:
        for relative in PACKAGE_RELATIVE_PATHS:
            candidate = root / relative
            if candidate.is_file():
                yield candidate


def _iter_package_candidates(settings: Any) -> Iterator[tuple[str, Path]]:
    explicit = str(getattr(settings, "snowluma_package", "") or "").strip()
    if explicit:
        yield "配置指定的安装包", Path(explicit).expanduser()
    for candidate in _iter_bundled_packages():
        yield "随程序附带的安装包", candidate


def install_bundled_if_missing(settings: Any) -> dict[str, Any]:
    """首次启动时把随程序附带的引擎装好；已装则不动用户的配置。"""
    if installed(settings):
        return {"ok": True, "already": True, "version": version(settings), "error": None}
    for candidate in _iter_bundled_packages():
        if not candidate.is_file():
            continue
        result = install(settings, package=candidate)
        if result.get("ok"):
            configured = ensure_config(settings)
            result["config_ok"] = bool(configured.get("ok"))
            if not configured.get("ok"):
                result["error"] = str(configured.get("error") or "写引擎配置失败")
        return result
    return {"ok": False, "already": False, "error": "没有找到随程序附带的引擎安装包"}


def _download(url: str, target: Path, on_progress: Callable[[dict[str, Any]], None] | None) -> None:
    if not url.lower().startswith(("http://", "https://")):
        raise EngineError("下载地址必须是 http 或 https 开头。")
    request = urllib.request.Request(url, headers={"User-Agent": "noticehub-snowluma-installer"})
    try:
        with urllib.request.urlopen(request, timeout=60) as response, target.open("wb") as out:
            total = int(response.headers.get("Content-Length") or 0)
            written = 0
            while True:
                chunk = response.read(1024 * 256)
                if not chunk:
                    break
                out.write(chunk)
                written += len(chunk)
                if on_progress and total:
                    on_progress({"downloaded": written, "total": total})
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise EngineError(f"下载引擎安装包失败：{exc}") from exc
    if target.stat().st_size < MIN_PACKAGE_BYTES:
        raise EngineError("下载到的安装包小得不像一个完整包，已放弃安装；请检查下载地址或改用本地安装包。")


def _safe_extract(archive: zipfile.ZipFile, target: Path) -> None:
    target = target.resolve()
    for member in archive.infolist():
        name = member.filename
        if not name or name.endswith("/"):
            continue
        destination = (target / name).resolve()
        if not destination.is_relative_to(target):
            raise EngineError(f"安装包里有越界路径（{name}），已拒绝解压。")
        archive.extract(member, target)


def install(
    settings: Any,
    *,
    on_progress: Callable[[dict[str, Any]], None] | None = None,
    package: Path | None = None,
) -> dict[str, Any]:
    """安装或覆盖安装引擎。成功返回 ``{ok, version, engine_dir}``。"""
    target = engine_dir(settings)
    data_dir = Path(settings.data_dir)
    data_dir.mkdir(parents=True, exist_ok=True)
    staging: Path | None = None
    archive_path: Path | None = None
    downloaded = False
    try:
        if package is not None:
            archive_path = Path(package).expanduser()
            source = "指定的安装包"
        else:
            archive_path = None
            source = ""
            for label, candidate in _iter_package_candidates(settings):
                if candidate.is_file():
                    archive_path = candidate
                    source = label
                    break
            if archive_path is None:
                url = str(getattr(settings, "snowluma_download_url", "") or "").strip()
                if not url:
                    raise EngineError(
                        "没有可用的引擎安装包：请在 .env 里设置 NOTICEHUB_SNOWLUMA_PACKAGE 指向本地 zip，"
                        "或设置 NOTICEHUB_SNOWLUMA_DOWNLOAD_URL 指向可下载的发布包。"
                    )
                archive_path = Path(tempfile.mkstemp(prefix="snowluma-", suffix=".zip", dir=str(data_dir))[1])
                downloaded = True
                source = "下载地址"
                if on_progress:
                    on_progress({"phase": "download", "source": source})
                _download(url, archive_path, on_progress)
        if not archive_path.is_file():
            raise EngineError(f"找不到引擎安装包：{archive_path}")
        if on_progress:
            on_progress({"phase": "extract", "source": source, "package": str(archive_path)})
        staging = Path(tempfile.mkdtemp(prefix="snowluma-extract-", dir=str(data_dir)))
        try:
            with zipfile.ZipFile(archive_path) as archive:
                names = {name.lstrip("./") for name in archive.namelist()}
                if ENGINE_ENTRY not in names:
                    raise EngineError("安装包里没有 index.mjs，可能不是 SnowLuma 的发布包。")
                _safe_extract(archive, staging)
        except zipfile.BadZipFile as exc:
            raise EngineError("引擎安装包不是有效的 zip，可能下载不完整。") from exc
        if not (staging / ENGINE_ENTRY).is_file():
            raise EngineError("解压后找不到 index.mjs，安装包结构与预期不符。")
        release = {}
        try:
            release = json.loads((staging / "release.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            release = {}
        if not release.get("version"):
            raise EngineError("解压后的 release.json 没有版本号，安装包可能被改动过。")

        # 原子替换：旧目录先挪开，新目录就位后再删旧的；失败时尽量把旧的放回去。
        target.parent.mkdir(parents=True, exist_ok=True)
        backup: Path | None = None
        if target.exists():
            backup = target.with_name(target.name + f".old-{int(time.time())}")
            target.rename(backup)
        try:
            staging.rename(target)
        except OSError:
            if backup is not None and not target.exists():
                backup.rename(target)
            raise
        staging = None
        if backup is not None:
            shutil.rmtree(backup, ignore_errors=True)
        return {
            "ok": True,
            "version": str(release.get("version") or ""),
            "engine_dir": str(target),
            "source": source,
            "error": None,
        }
    except EngineError as exc:
        return {"ok": False, "version": "", "engine_dir": str(target), "source": "", "error": str(exc)}
    except OSError as exc:
        return {"ok": False, "version": "", "engine_dir": str(target), "source": "", "error": f"安装引擎失败：{exc}"}
    finally:
        if staging is not None and staging.exists():
            shutil.rmtree(staging, ignore_errors=True)
        if downloaded and archive_path is not None and archive_path.exists():
            archive_path.unlink(missing_ok=True)


# ------------------------------------------------------------------ 配置


def _shared_token(settings: Any) -> str:
    token = str(getattr(settings, "snowluma_api_token", "") or "").strip()
    if not token:
        token = str(getattr(settings, "onebot_token", "") or "").strip()
    if token:
        return token
    token = secrets.token_urlsafe(32)
    settings.snowluma_api_token = token
    settings.onebot_token = token
    env_file = getattr(settings, "env_file", None)
    if env_file:
        try:
            config_module.update_env_file(
                env_file,
                {"NOTICEHUB_ONEBOT_TOKEN": token, "NOTICEHUB_SNOWLUMA_API_TOKEN": token},
            )
        except OSError:
            LOGGER.warning("生成访问令牌后写回 .env 失败，令牌只在本次进程内有效", exc_info=True)
    LOGGER.info("已生成 OneBot / SnowLuma 共用访问令牌并写回 .env")
    return token


def _write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(path)


def _network_config(settings: Any, token: str) -> dict[str, Any]:
    api_host = "127.0.0.1"
    api_port = 3000
    try:
        from urllib.parse import urlparse

        parsed = urlparse(str(getattr(settings, "snowluma_api_url", "") or DEFAULT_API_URL))
        api_host = parsed.hostname or api_host
        api_port = int(parsed.port or 3000)
    except (ValueError, TypeError):
        pass
    receiver_host = str(getattr(settings, "onebot_host", "127.0.0.1") or "127.0.0.1")
    if receiver_host in {"0.0.0.0", "::", ""}:
        receiver_host = "127.0.0.1"
    receiver_port = int(getattr(settings, "onebot_port", 8765) or 8765)
    return {
        "networks": {
            "httpServers": [
                {
                    "name": "noticehub-api",
                    "host": api_host,
                    "port": api_port,
                    "path": "/",
                    "enableWebSocket": False,
                    "enableSse": False,
                    "accessToken": token,
                    "messageFormat": "array",
                    "reportSelfMessage": False,
                }
            ],
            "httpClients": [
                {
                    "name": "noticehub-report",
                    "url": f"http://{receiver_host}:{receiver_port}/onebot/event",
                    "accessToken": token,
                    "messageFormat": "array",
                    "reportSelfMessage": False,
                }
            ],
            "wsServers": [],
            "wsClients": [],
        },
        "statusCommand": {"enabled": True, "swallow": False, "cooldownSeconds": 5, "trigger": "#sl"},
        "historySync": {"enabled": False},
        "notifications": {"channelIds": []},
    }


def ensure_config(settings: Any) -> dict[str, Any]:
    """写入引擎配置；返回 ``{ok, token, config_dir, error}``。"""
    target = config_dir(settings)
    try:
        token = _shared_token(settings)
        runtime = {}
        runtime_path = target / "runtime.json"
        if runtime_path.is_file():
            try:
                runtime = json.loads(runtime_path.read_text(encoding="utf-8"))
            except ValueError:
                runtime = {}
        runtime.update(
            {
                "webuiPort": int(getattr(settings, "snowluma_webui_port", DEFAULT_WEBUI_PORT) or DEFAULT_WEBUI_PORT),
                "webuiHost": "127.0.0.1",
                "hookAutoLoad": True,
            }
        )
        _write_json(runtime_path, runtime)
        networks = _network_config(settings, token)
        _write_json(target / "onebot.json", networks)
        # 账号级配置一旦存在就优先于全局：把它们的网络段同步成同一套，避免旧端口/旧令牌打架。
        for per_uin in target.glob("onebot_*.json"):
            try:
                payload = json.loads(per_uin.read_text(encoding="utf-8"))
            except ValueError:
                continue
            if not isinstance(payload, dict):
                continue
            payload["networks"] = networks["networks"]
            _write_json(per_uin, payload)
        return {"ok": True, "token": token, "config_dir": str(target), "error": None}
    except (OSError, ValueError) as exc:
        return {"ok": False, "token": "", "config_dir": str(target), "error": f"写引擎配置失败：{exc}"}


# ------------------------------------------------------------------ 进程与探针


def _port_open(host: str, port: int, timeout: float = PORT_PROBE_TIMEOUT) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def running_pids(settings: Any) -> list[int]:
    needle = str(engine_dir(settings))
    return qq_client.matching_pids("node.exe", needle)


def is_running(settings: Any) -> bool:
    return bool(running_pids(settings))


RESPONSE_BODY_LIMIT = 64 * 1024
RESPONSE_DEADLINE_SECONDS = max(1.0, API_TIMEOUT_SECONDS)


def _read_response_body(response: Any) -> bytes:
    """有界读：封顶 64KB、整次读取不超过 deadline。

    滴流响应和超大响应都不能把请求线程拖死，也不能把半截数据当完整 JSON 解析。
    """
    chunks: list[bytes] = []
    total = 0
    started = time.monotonic()
    while total <= RESPONSE_BODY_LIMIT:
        if time.monotonic() - started > RESPONSE_DEADLINE_SECONDS:
            raise EngineError("引擎接口响应太慢，超过 %.0f 秒；先点「重启引擎」再试。" % RESPONSE_DEADLINE_SECONDS)
        want = min(65536, RESPONSE_BODY_LIMIT + 1 - total)
        chunk = response.read(want)
        if not chunk:
            break
        chunks.append(chunk)
        total += len(chunk)
    if total > RESPONSE_BODY_LIMIT:
        raise EngineError("引擎接口返回的内容太大（超过 %d 字节）；先点「重启引擎」再试。" % RESPONSE_BODY_LIMIT)
    return b"".join(chunks)


def api_call(settings: Any, action: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
    """调一次 OneBot 动作。成功返回完整响应，失败抛 ``EngineError``。"""
    base = str(getattr(settings, "snowluma_api_url", "") or DEFAULT_API_URL).rstrip("/")
    token = str(getattr(settings, "snowluma_api_token", "") or "")
    body = json.dumps(payload or {}, ensure_ascii=False).encode("utf-8")
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    request = urllib.request.Request(f"{base}/{action.lstrip('/')}", data=body, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(request, timeout=API_TIMEOUT_SECONDS) as response:
            raw = _read_response_body(response).decode("utf-8", errors="replace")
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise EngineError(f"引擎接口没应答：{exc}") from exc
    try:
        data = json.loads(raw)
    except ValueError as exc:
        raise EngineError(f"引擎接口返回的不是 JSON：{raw[:200]}") from exc
    if not isinstance(data, dict):
        raise EngineError("引擎接口返回格式不对。")
    try:
        retcode = int(data.get("retcode") or 0)
    except (TypeError, ValueError):
        retcode = 0
    if retcode != 0:
        raise EngineError(str(data.get("message") or data.get("wording") or f"引擎返回错误码 {retcode}"))
    return data


def probe_api(settings: Any, timeout: float = PORT_PROBE_TIMEOUT) -> bool:
    base = str(getattr(settings, "snowluma_api_url", "") or DEFAULT_API_URL).rstrip("/")
    token = str(getattr(settings, "snowluma_api_token", "") or "")
    request = urllib.request.Request(f"{base}/get_status", data=b"{}", headers={"Content-Type": "application/json"})
    if token:
        request.add_header("Authorization", f"Bearer {token}")
    try:
        with urllib.request.urlopen(request, timeout=timeout):
            return True
    except (urllib.error.URLError, TimeoutError, OSError):
        return False


def _tail(path: Path, limit: int = 1200) -> str:
    try:
        data = path.read_bytes()
    except OSError:
        return ""
    return data[-limit:].decode("utf-8", errors="replace")


def launch(settings: Any, *, wait_seconds: float = LAUNCH_WAIT_SECONDS) -> dict[str, Any]:
    """启动引擎进程。成功 = 进程仍在 + WebUI 端口真能连上。"""
    result: dict[str, Any] = {"ok": False, "pid": None, "engine_up": False, "waiting_for_login": False, "error": None}
    if not installed(settings):
        result["error"] = "引擎还没安装：先点「安装引擎」。"
        return result
    config_result = ensure_config(settings)
    if not config_result.get("ok"):
        result["error"] = str(config_result.get("error") or "写引擎配置失败")
        return result
    if is_running(settings):
        # 重启时上一个进程可能还没退干净：先等它退出或端口起来，别把它当成新引擎。
        port = int(getattr(settings, "snowluma_webui_port", DEFAULT_WEBUI_PORT) or DEFAULT_WEBUI_PORT)
        grace_deadline = time.monotonic() + max(1.0, min(5.0, wait_seconds))
        while time.monotonic() < grace_deadline:
            if _port_open("127.0.0.1", port):
                result.update(
                    ok=True,
                    engine_up=True,
                    waiting_for_login=not probe_api(settings),
                    pid=(running_pids(settings) or [None])[0],
                )
                return result
            if not running_pids(settings):
                break
            time.sleep(0.3)
        pids = running_pids(settings)
        if pids:
            result["pid"] = pids[0]
            result["error"] = f"引擎进程已在跑，但网页端口 {port} 还没起来；等几秒再看，或点「重启引擎」。"
            return result
    try:
        node = node_path(settings)
    except EngineError as exc:
        result["error"] = str(exc)
        return result
    root = engine_dir(settings)
    log_path = Path(settings.log_dir) / "snowluma-stdout.log"
    log_path.parent.mkdir(parents=True, exist_ok=True)
    try:
        with log_path.open("ab") as stream:
            proc = subprocess.Popen(
                [node, str(root / ENGINE_ENTRY)],
                cwd=str(root),
                stdin=subprocess.DEVNULL,
                stdout=stream,
                stderr=subprocess.STDOUT,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
                | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0),
            )
    except OSError as exc:
        result["error"] = f"启动引擎失败：{exc}"
        return result
    result["pid"] = proc.pid
    port = int(getattr(settings, "snowluma_webui_port", DEFAULT_WEBUI_PORT) or DEFAULT_WEBUI_PORT)
    deadline = time.monotonic() + max(1.0, wait_seconds)
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            tail = _tail(log_path)
            result["error"] = "引擎启动后立刻退出了" + (f"：{tail}" if tail else "，去日志里看原因。")
            return result
        if _port_open("127.0.0.1", port):
            result.update(ok=True, engine_up=True, waiting_for_login=not probe_api(settings))
            return result
        time.sleep(0.3)
    tail = _tail(log_path)
    result["error"] = (
        f"等了 {int(wait_seconds)} 秒，引擎的网页端口 {port} 还没起来"
        + (f"：{tail}" if tail else "；多半是端口被占用，或 Node 版本不满足要求。")
    )
    return result


def _wait_pids_gone(settings: Any, delays: tuple[float, ...]) -> list[int]:
    qq_client.clear_probe_cache()
    remaining = running_pids(settings)
    for delay in delays:
        if not remaining:
            break
        time.sleep(delay)
        qq_client.clear_probe_cache()
        remaining = running_pids(settings)
    return remaining


def stop(settings: Any, *, fast: bool = False) -> dict[str, Any]:
    qq_client.clear_probe_cache()
    pids = running_pids(settings)
    if not pids:
        return {"ok": True, "stopped": [], "already_stopped": True, "error": None}
    qq_client.kill_pids(pids, what="引擎进程")
    # 引擎是父进程 + 注入辅助进程，父进程先退、子进程随后才消失；2 秒不够。
    remaining = _wait_pids_gone(settings, (0.2, 0.3, 0.5, 0.8) if fast else (0.3, 0.5, 0.8, 1.0, 1.2, 1.5, 2.0, 2.5))
    if remaining:
        qq_client.kill_pids(remaining, what="引擎残留进程")
        remaining = _wait_pids_gone(settings, (0.3, 0.5) if fast else (0.5, 0.8, 1.2, 1.8, 2.5))
    if remaining:
        return {
            "ok": False,
            "stopped": pids,
            "already_stopped": False,
            "error": "没停干净：进程 %s 还在（可能被安全软件拦了，手动结束它再试）" % "、".join(str(p) for p in remaining),
        }
    return {"ok": True, "stopped": pids, "already_stopped": False, "error": None}


def restart(settings: Any, *, wait_seconds: float = LAUNCH_WAIT_SECONDS) -> dict[str, Any]:
    stopped = stop(settings)
    if not stopped.get("ok"):
        return {"ok": False, "pid": None, "engine_up": False, "error": stopped.get("error")}
    launched = launch(settings, wait_seconds=wait_seconds)
    launched["restarted"] = True
    launched["stopped"] = stopped.get("stopped") or []
    return launched


def status(settings: Any) -> dict[str, Any]:
    """引擎与 QQ 的合并状态。phase 是页面唯一该信的口径。"""
    root = engine_dir(settings)
    is_installed = installed(settings)
    pids = running_pids(settings) if is_installed else []
    port = int(getattr(settings, "snowluma_webui_port", DEFAULT_WEBUI_PORT) or DEFAULT_WEBUI_PORT)
    engine_up = bool(pids) and _port_open("127.0.0.1", port)
    api_up = bool(pids) and probe_api(settings)
    online = False
    uin = ""
    nickname = ""
    api_error = ""
    if api_up:
        try:
            response = api_call(settings, "get_login_info")
            data = response.get("data") if isinstance(response, dict) else None
            if isinstance(data, dict):
                online = bool(data.get("user_id"))
                uin = str(data.get("user_id") or "")
                nickname = str(data.get("nickname") or "")
        except EngineError as exc:
            api_error = str(exc)
    if not is_installed:
        phase = "not_installed"
    elif not pids:
        phase = "stopped"
    elif not engine_up:
        phase = "starting"
    elif not online:
        phase = "waiting_qq"
    else:
        phase = "online"
    qq_exe = qq_client.find_qq_exe()
    return {
        "ok": True,
        "phase": phase,
        "installed": is_installed,
        "version": version(settings),
        "engine_dir": str(root),
        "running": bool(pids),
        "pids": pids,
        "engine_up": engine_up,
        "api_up": api_up,
        "online": online,
        "uin": uin,
        "nickname": nickname,
        "api_error": api_error,
        "webui_port": port,
        "qq_exe": str(qq_exe) if qq_exe else "",
        "qq_running": bool(qq_exe and qq_client.named_pids("QQ.exe")),
    }


def launch_qq(settings: Any) -> dict[str, Any]:
    """打开用户自己的 QQ；成功与否由调用方复查进程表确认。"""
    exe = qq_client.find_qq_exe()
    if exe is None:
        return {
            "ok": False,
            "pid": None,
            "error": "没找到电脑版 QQ。请先安装官方 QQ，装完回到本页点「重新检测」。",
        }
    return qq_client.launch_qq(exe)
