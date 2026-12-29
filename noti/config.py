"""从环境变量 / .env 读取配置。密钥只存本机，不写入日志。"""

from __future__ import annotations

import datetime as dt
import ipaddress
import os
import sys
import urllib.parse
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable, Mapping

from noti.bootstrap.settings import (  # noqa: F401 - 兼容再导出：实现已搬进 noti
    LEGACY_ENV_PREFIXES,
    NEW_ENV_PREFIX,
    warn_if_env_overrides_dotenv_port,
    web_port_source,
)

PROJECT_ROOT = Path(__file__).resolve().parent.parent
RUNTIME_ROOT = Path(sys.executable).resolve().parent if getattr(sys, "frozen", False) else PROJECT_ROOT

DEFAULT_DASHSCOPE_ENDPOINT = (
    "https://dashscope.aliyuncs.com/compatible-mode/v1/chat/completions"
)
DEFAULT_VISION_MODEL = "qwen3-vl-plus"

TRUE_VALUES = {"1", "true", "yes", "on", "y", "是"}
FALSE_VALUES = {"0", "false", "no", "off", "n", "否", ""}


def _default_web_host() -> str:
    return "0.0.0.0" if os.name == "nt" else "127.0.0.1"


def parse_env_file(path: Path | str) -> dict[str, str]:
    """极简 .env 解析：KEY=VALUE，支持 # 注释与引号；不修改环境变量。"""
    path = Path(path)
    loaded: dict[str, str] = {}
    if not path.is_file():
        return loaded
    try:
        text = path.read_text(encoding="utf-8-sig", errors="replace")
    except OSError:
        return loaded
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key = key.strip()
        value = value.strip().strip("\"'")
        if key:
            loaded[key] = value
    return loaded


def load_env_file(path: Path | str) -> dict[str, str]:
    """解析 .env 并写入 os.environ（不覆盖已存在环境变量）。"""
    loaded = parse_env_file(path)
    for key, value in loaded.items():
        os.environ.setdefault(key, value)
    return loaded


def _write_env_atomic(target: Path, payload: bytes) -> str:
    """同目录临时文件 + ``os.replace`` 原子替换；失败返回错误文本，成功返回空串。

    `.env` 里存着访问 token：原地覆盖时断电/强杀会留下半截文件，用户所有已保存
    的链接和配对就一起废了。所以这里必须原子写（与 rules.py、hosting.py 同一套写法）。
    """
    temporary = target.with_name("%s.tmp-%d" % (target.name, os.getpid()))
    try:
        with temporary.open("wb") as handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, target)
    except OSError as error:
        try:
            temporary.unlink()
        except OSError:
            pass
        return "写入 .env 失败：%s" % error
    return ""


def update_env_file(
    path: Path | str, updates: Mapping[str, str], *, append_missing: bool = True
) -> dict[str, Any]:
    """只重写命中的赋值行，其余行（注释、空行、CRLF/LF 混用、有无尾换行）逐字节保留。

    已存在的键就地改写；`append_missing` 为真时把缺失的键追加到文件末尾。
    """
    target = Path(path)
    if not target.is_file():
        return {"ok": False, "updated": [], "added": [], "error": ".env not found"}
    raw = target.read_bytes()
    pending = {str(key): str(value) for key, value in updates.items()}
    # 写新名时顺手把同后缀的旧前缀行原地改成新名：否则 .env 里会同时留
    # 旧前缀与 NOTI_ 两行，用户改了旧行还以为生效。多个旧行时只保留改写后的新行。
    aliases = {}
    for key in pending:
        if key.startswith(NEW_ENV_PREFIX):
            suffix = key[len(NEW_ENV_PREFIX):]
            for prefix in LEGACY_ENV_PREFIXES:
                aliases[prefix + suffix] = key
    updated: list[str] = []
    out: list[bytes] = []
    for line in raw.splitlines(keepends=True):
        text = line.decode("utf-8")
        key = text.split("=", 1)[0].strip() if "=" in text and not text.lstrip().startswith("#") else ""
        if key and key in pending:
            newline = "\r\n" if text.endswith("\r\n") else "\n" if text.endswith("\n") else ""
            out.append((key + "=" + pending.pop(key) + newline).encode("utf-8"))
            updated.append(key)
        elif key and key in aliases and aliases[key] in pending:
            new_key = aliases[key]
            newline = "\r\n" if text.endswith("\r\n") else "\n" if text.endswith("\n") else ""
            out.append((new_key + "=" + pending.pop(new_key) + newline).encode("utf-8"))
            updated.append(new_key)
        else:
            out.append(line)
    added: list[str] = []
    if pending:
        if not append_missing:
            return {
                "ok": False,
                "updated": updated,
                "added": [],
                "error": "missing keys: " + ",".join(sorted(pending)),
            }
        if raw and not raw.endswith(b"\n"):
            out.append(b"\r\n")
        for key, value in pending.items():
            out.append((key + "=" + value + "\r\n").encode("utf-8"))
            added.append(key)
    error = _write_env_atomic(target, b"".join(out))
    if error:
        return {"ok": False, "updated": updated, "added": added, "error": error}
    return {"ok": True, "updated": updated, "added": added, "error": None}


def remove_env_keys(path: Path | str, keys: Iterable[str]) -> dict[str, Any]:
    """删掉 .env 里的指定键（其余行逐字节保留），同样走原子替换。"""
    target = Path(path)
    if not target.is_file():
        return {"ok": False, "removed": [], "error": ".env not found"}
    wanted = {str(key) for key in keys}
    # 删新名时把同后缀的旧前缀一起删，否则旧行会在兜底读取时又冒出来。
    for key in list(wanted):
        if key.startswith(NEW_ENV_PREFIX):
            suffix = key[len(NEW_ENV_PREFIX):]
            for prefix in LEGACY_ENV_PREFIXES:
                wanted.add(prefix + suffix)
    removed: list[str] = []
    kept: list[bytes] = []
    for line in target.read_bytes().splitlines(keepends=True):
        text = line.decode("utf-8")
        key = text.split("=", 1)[0].strip() if "=" in text and not text.lstrip().startswith("#") else ""
        if key and key in wanted:
            removed.append(key)
            continue
        kept.append(line)
    error = _write_env_atomic(target, b"".join(kept))
    if error:
        return {"ok": False, "removed": [], "error": error}
    return {"ok": True, "removed": removed, "error": None}


def is_loopback_host(host: Any) -> bool:
    """绑定地址是否只在本机（localhost / 127.0.0.0/8 / ::1）。"""
    text = str(host or "").strip().strip("[]").lower()
    if not text:
        return True
    if text == "localhost":
        return True
    try:
        return ipaddress.ip_address(text).is_loopback
    except ValueError:
        return False


def parse_bool(value: Any, default: bool = False) -> bool:
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    text = str(value).strip().lower()
    if text in TRUE_VALUES:
        return True
    if text in FALSE_VALUES:
        return False
    return default


def parse_int(value: Any, default: int) -> int:
    try:
        return int(str(value).strip())
    except (TypeError, ValueError):
        return default


def parse_float(value: Any, default: float) -> float:
    try:
        return float(str(value).strip())
    except (TypeError, ValueError):
        return default


def split_list(value: Any) -> tuple[str, ...]:
    """逗号/分号/换行分隔的列表。"""
    if value is None or isinstance(value, (list, tuple, set)):
        items = list(value) if not isinstance(value, str) else []
    else:
        text = str(value)
        for separator in (";", "；", "\n", "，", "、"):
            text = text.replace(separator, ",")
        items = text.split(",")
    return tuple(str(item).strip() for item in items if str(item).strip())


def parse_quiet_hours(value: Any) -> str:
    """规范化 23:00-07:00 形式的静默时段；非法或等长时段视为关闭。"""
    text = str(value or "").strip().replace("～", "-").replace("~", "-")
    if not text or "-" not in text:
        return ""
    start_text, _, end_text = text.partition("-")

    def parse_clock(raw: str) -> int | None:
        parts = str(raw or "").strip().split(":")
        if len(parts) != 2 or not parts[0].isdigit() or not parts[1].isdigit():
            return None
        hour, minute = int(parts[0]), int(parts[1])
        if not (0 <= hour <= 23 and 0 <= minute <= 59):
            return None
        return hour * 60 + minute
    start, end = parse_clock(start_text), parse_clock(end_text)
    if start is None or end is None or start == end:
        return ""
    return f"{start // 60:02d}:{start % 60:02d}-{end // 60:02d}:{end % 60:02d}"


def parse_aliases(value: Any) -> dict[str, str]:
    """解析 openid=群名 形式的别名表。"""
    aliases: dict[str, str] = {}
    for chunk in split_list(value):
        key, separator, name = chunk.partition("=")
        if separator:
            key, name = key.strip(), name.strip()
            if key and name:
                aliases[key] = name
    return aliases


"""上下文/检索预算的取值范围：(下限, 上限, 默认)。管理页保存和运行时夹紧共用一份。"""
WECOM_BUDGET_RANGES: dict[str, tuple[int, int, int]] = {
    "context_messages": (2, 50, 10),
    "memory_private": (0, 30, 6),
    "memory_group": (0, 30, 8),
    "kb_chunks": (0, 20, 4),
    "kb_chunk_chars": (100, 4000, 500),
    "max_tokens": (100, 4000, 800),
    "tool_rounds": (1, 10, 3),
}

"""推送通道内部 id → 用户可见名。自检、运行信息、总览共用一份，别再各拼一套。"""
PUSH_CHANNEL_LABELS: dict[str, str] = {
    "wecom": "企业微信",
    "qq-bot": "QQ 机器人",
    "wxpusher": "WxPusher",
    "serverchan": "Server 酱",
    "pushplus": "PushPlus",
    "webhook": "自定义机器人",
}

# 第三方通知渠道下架名单（默认下架）：企微机器人、WxPusher、Server 酱、
# PushPlus、钉钉/飞书/自定义群机器人（webhook）。名单里的渠道不进
# push_channels()/push_channel_names()，build_pushers() 也不构建它们，
# 设置页入口隐藏（见 web_static/js/settings.js 的同名名单与 page.html 导航）。
# 代码、.env 配置与 token、设置保存/测试接口、已有测试全部保留；
# 以后恢复上线时把对应 id 从这里（和前端名单）移除即可，配置不用重填。
# QQ 机器人私聊（qq-bot）不在名单里，照常推送。
DISABLED_PUSH_CHANNELS: frozenset[str] = frozenset(
    {"wecom", "wxpusher", "serverchan", "pushplus", "webhook"}
)


def push_channel_disabled(channel: str) -> bool:
    """该通知渠道是否在下架名单里。读模块全局，恢复/测试时改名单即生效。"""
    return str(channel or "") in DISABLED_PUSH_CHANNELS


def webhook_channel_label(url: str) -> str:
    """群机器人地址 → 用户能看懂的名字（钉钉 / 企业微信 / 飞书 / 自定义）。

    推送设置里「方式四」允许贴任意群机器人地址；自检和运行信息不能一律写成
    「自定义机器人」，否则用户配了企微机器人也看不出自己配的是哪一种。
    """
    parsed = urllib.parse.urlparse(str(url or "").strip())
    host = (parsed.netloc or "").rsplit("@", 1)[-1].split(":", 1)[0].lower()
    path = parsed.path or ""

    def matches(domain: str) -> bool:
        return host == domain or host.endswith("." + domain)

    if matches("oapi.dingtalk.com") or "/robot/send" in path:
        return "钉钉机器人"
    if matches("qyapi.weixin.qq.com") or "/cgi-bin/webhook/send" in path:
        return "企业微信机器人"
    if matches("open.feishu.cn") or matches("open.larksuite.com") or "/open-apis/bot/" in path:
        return "飞书机器人"
    return PUSH_CHANNEL_LABELS["webhook"]


@dataclass
class Settings:
    appid: str = ""
    secret: str = ""
    sandbox: bool = False
    official_bot_enabled: bool = True
    group_whitelist: tuple[str, ...] = ()
    # 选群弹窗里用户手动置顶的 QQ 群号（.env: NOTI_QQ_PINNED_GROUPS）：只影响排序，不影响订阅。
    qq_pinned_groups: tuple[str, ...] = ()
    dingtalk_enabled: bool = False
    dingtalk_group_whitelist: tuple[str, ...] = ()
    dingtalk_scan_interval_seconds: int = 30
    chaoxing_enabled: bool = False
    chaoxing_cookie: str = ""
    chaoxing_group_whitelist: tuple[str, ...] = ()
    chaoxing_scan_interval_seconds: int = 1800
    wechat_enabled: bool = False
    wechat_group_whitelist: tuple[str, ...] = ()
    # 选群弹窗里用户手动置顶的微信群（.env: NOTI_WECHAT_PINNED_GROUPS）：只影响排序。
    wechat_pinned_groups: tuple[str, ...] = ()
    wechat_scan_interval_seconds: int = 300
    wechat_group_aliases: Mapping[str, str] = field(default_factory=dict)
    # 手填的微信数据库 raw key（.env: NOTI_WECHAT_KEY=<64 位十六进制>）：
    # 微信 4.1.x 自动提取解不开时，高级用户可以先靠它跑起来。
    wechat_key: str = ""
    # 微信存储位置（.env: NOTI_WECHAT_DIR）：用户改过微信的存储位置时，让他在设置页填一次，
    # 不用改文件也不用重启（保存即生效）。
    wechat_dir: str = ""

    # 企业微信智能机器人（主通道）+ 自建应用（主动提醒兜底）
    wecom_ai_enabled: bool = False
    wecom_ai_token: str = ""
    wecom_ai_aes_key: str = ""
    wecom_ai_bot_name: str = "小诺"
    wecom_wake_words: tuple[str, ...] = ("小诺", "小助手")
    wecom_corp_id: str = ""
    wecom_agent_id: str = ""
    wecom_secret: str = ""
    wecom_webhook_url: str = ""
    wecom_allowed_users: tuple[str, ...] = ()
    wecom_allowed_groups: tuple[str, ...] = ()
    wecom_embedding_model: str = "BAAI/bge-small-zh-v1.5"
    # 智能机器人长连接（API 模式 → 使用长连接）：只需要 Bot ID + Secret，
    # 不需要公网回调地址；与 URL 回调的 Token/AESKey 是两套凭证。
    wecom_bot_id: str = ""
    wecom_bot_secret: str = ""
    wecom_mode: str = "auto"   # auto：有 Bot ID 优先长连接，否则回调；也可强制 longconn / callback
    # 上下文与检索预算：以前写死在 ChatEngine 里，现在开放给用户在后台调。
    wecom_context_messages: int = 10   # 最近 N 条原文进上下文
    wecom_memory_private: int = 6      # 私聊时检索的私有记忆条数
    wecom_memory_group: int = 8        # 群聊时额外带上的群记忆条数
    wecom_kb_chunks: int = 4           # 知识库命中的片段数
    wecom_kb_chunk_chars: int = 500    # 每条片段截断的字数
    wecom_max_tokens: int = 800        # 单轮回复的输出上限
    wecom_tool_rounds: int = 3         # 工具调用循环次数上限
    group_aliases: Mapping[str, str] = field(default_factory=dict)
    quiet_groups: tuple[str, ...] = ()
    immediate_groups: tuple[str, ...] = ()
    push_c2c_openids: tuple[str, ...] = ()

    wxpusher_app_token: str = ""
    wxpusher_uids: tuple[str, ...] = ()
    wxpusher_topic_ids: tuple[int, ...] = ()
    serverchan_keys: tuple[str, ...] = ()
    pushplus_tokens: tuple[str, ...] = ()
    webhook_urls: tuple[str, ...] = ()

    dashscope_api_key: str = ""
    dashscope_model: str = "qwen-plus"
    dashscope_endpoint: str = DEFAULT_DASHSCOPE_ENDPOINT
    llm_fast_model: str = ""
    llm_backend: str = "auto"
    codebuddy_cli: str = ""
    # AI 摘要暂时下线：默认关闭，只有 .env 里显式打开 NOTI_LLM=1 才启用。
    llm_enabled: bool = False
    include_raw: bool = False

    # AI 接入策略：默认关闭「智能路由」，开启后只把规则层拿不准的事件送给模型。
    # 这样既保留旧行为可回退，也能在新版本里按需降低 token 成本。
    llm_smart_routing: bool = False
    llm_ai_max_items: int = 12
    llm_ai_max_calls: int = 1
    llm_ai_prompt_chars: int = 6000
    llm_ai_cache_hours: int = 72

    # LLM 失败重试与降级：先原地重试，仍失败则推迟这一批，超过上限才回退本地规则。
    llm_max_retries: int = 2
    llm_retry_backoff: float = 1.5
    llm_defer_max_attempts: int = 3
    llm_defer_window_minutes: int = 15

    # 群文件 / 群图片解析
    attachments_enabled: bool = True
    attachment_max_mb: int = 10
    attachment_max_per_hour: int = 30
    attachment_retention_days: int = 7
    vision_enabled: bool = True
    vision_model: str = DEFAULT_VISION_MODEL
    document_max_chars: int = 30000
    pdf_ocr_max_pages: int = 20
    dedupe_hours: int = 6
    html_push: bool = True

    # 截止提醒：早上列今天要做的，晚上再提醒一次
    deadline_reminders_enabled: bool = True
    deadline_morning: str = "07:30"
    deadline_evening: str = "21:00"

    # 事务闭环：候选确认卡和每周复盘
    candidate_push_enabled: bool = True
    candidate_min_confidence: float = 0.55
    candidate_reminder_hours: int = 24
    candidate_push_max_per_tick: int = 2
    candidate_push_max_per_day: int = 4
    weekly_review_enabled: bool = True
    # 推送预算与夜间静默：非紧急推送统一限流，紧急事项始终放行。
    push_daily_budget: int = 12
    quiet_hours: str = "23:00-07:00"
    weekly_review_weekday: int = 6
    weekly_review_time: str = "20:30"

    # 手机端待办台（Tailscale 或局域网访问）
    web_enabled: bool = True
    web_host: str = field(default_factory=_default_web_host)
    web_port: int = 8766
    web_base_url: str = ""
    web_token: str = ""
    update_channel: str = ""
    # 同版本修复包：开着就由后台线程自己下载，不打扰用户；关掉只影响自动下载。
    patch_auto: bool = True
    # 公网入口走哪条通道：cloudflare（免注册，地址每次变）或 tailscale（要登录，地址固定）。
    tunnel_provider: str = "cloudflare"

    window_minutes: int = 10
    poll_seconds: int = 20
    urgent_immediate: bool = True
    min_score: int = 3
    max_items: int = 30
    max_batch: int = 400

    delivery_max_attempts: int = 4
    delivery_retry_seconds: int = 90
    message_retention_days: int = 30

    onebot_enabled: bool = False
    onebot_host: str = "127.0.0.1"
    onebot_port: int = 8765
    onebot_token: str = ""

    # 历史消息补采：用于服务重启、引擎掉线、关机期间的消息找回。
    catchup_enabled: bool = False
    catchup_hours: int = 24
    catchup_count: int = 50
    catchup_interval_minutes: int = 30
    # QQ 接入引擎：SnowLuma 独立守护进程，通过 OneBot v11 与本服务对接。
    # 3000 是引擎的 OneBot HTTP 服务端口；它只在 QQ 登录、账号会话建立后才监听。
    snowluma_api_url: str = "http://127.0.0.1:3000"
    snowluma_api_token: str = ""
    snowluma_webui_port: int = 5099
    # 留空 = <data_dir>/engine/snowluma；不要绑定 RUNTIME_ROOT，否则临时数据目录会被绕过。
    snowluma_home: Path | None = None
    # 安装包：本地 zip 优先；没有就按下载地址取。两者都空时安装会明确报错。
    snowluma_package: str = ""
    snowluma_download_url: str = ""
    qq_group_refresh_interval_seconds: int = 300

    # 「托管」只负责启动/停止引擎；用户的 QQ 由用户自己启动，程序不杀也不接管。
    hosting_auto_on_start: bool = False
    autostart: bool = False
    # 桌面浮球默认关闭：以前是「装好就有一个球挂在屏幕角上」，用户 2026-11-06 要求改成
    # 想用再去设置页「托管设置 → 自动化选项 → 桌面浮球」打开。开关写 .env，启动器靠
    # mtime 热重读，勾上两秒内出现、取消两秒内收起，不用重启。
    floatball_enabled: bool = False

    # 自动整理规则（原「实验室」四项里唯一留开关的一个）：默认开，关掉后收消息
    # 不再按规则进待办。界面在「提醒与订阅 → 自动整理规则」卡顶部。
    lab_rules: bool = True

    # 规则 v2/3（事件层）：bootstrap 正常启动默认开启（NOTI_RULES_V2=1）；
    # 直接构造 Settings() 的路径保持关闭，避免绕过 bootstrap 时改变既有行为。
    rules_v2_enabled: bool = False

    # 待回清单用来认「我」：QQ 号与昵称，都可留空，不写死。
    self_qq: str = ""
    self_nickname: str = ""
    # 本人画像（.env: NOTI_SELF_GRADE / NOTI_SELF_COLLEGE /
    # NOTI_SELF_CLASS_NAME / NOTI_SELF_ROLES，角色逗号分隔）：相关性判定用，
    # 全部可留空；未配置时写明年级/学院/班级/角色的通知只判「待核验」，
    # 不会按别人的画像误判为不相关而过滤。没有写死任何人的默认值。
    self_grade: str = ""
    self_college: str = ""
    self_class_name: str = ""
    self_roles: tuple[str, ...] = ()

    http_timeout: int = 15
    llm_timeout: int = 60
    data_dir: Path = field(default_factory=lambda: PROJECT_ROOT / "data")
    log_dir: Path = field(default_factory=lambda: PROJECT_ROOT / "logs")
    env_file: Path | None = None

    @classmethod
    def from_legacy(cls, env: Mapping[str, str] | None = None, env_file: Path | None = None) -> "Settings":
        """按旧环境变量构造配置。运行根和默认 Web 地址在调用时从本模块读取。"""
        from noti.bootstrap.settings import build_settings

        return build_settings(
            cls,
            env,
            env_file,
            runtime_root=RUNTIME_ROOT,
            load_env_file=load_env_file,
            default_web_host=_default_web_host,
            parse_bool=parse_bool,
            parse_int=parse_int,
            parse_float=parse_float,
            split_list=split_list,
            parse_quiet_hours=parse_quiet_hours,
            parse_aliases=parse_aliases,
            default_dashscope_endpoint=DEFAULT_DASHSCOPE_ENDPOINT,
            default_vision_model=DEFAULT_VISION_MODEL,
        )

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None, env_file: Path | None = None) -> "Settings":
        return cls.from_legacy(env, env_file)

    def group_name(self, group_id: str) -> str:
        return self.group_aliases.get(group_id) or group_id or "未知群"

    def accepts_group(self, group_id: str) -> bool:
        # fail-closed：未配置白名单时不处理任何群，避免照抄模板后默认接收全部群。
        return bool(self.group_whitelist) and group_id in self.group_whitelist

    def is_immediate_group(self, group_id: str) -> bool:
        return str(group_id or "") in self.immediate_groups

    def is_quiet_group(self, group_id: str) -> bool:
        return str(group_id or "") in self.quiet_groups

    def is_quiet_group_name(self, name: str) -> bool:
        target = str(name or "").strip()
        if not target:
            return False
        return any(
            target == str(group_id) or self.group_name(str(group_id)) == target
            for group_id in self.quiet_groups
        )

    def quiet_hours_range(self) -> tuple[int, int] | None:
        """返回 (起始分钟, 结束分钟)；未配置或非法时返回 None。"""
        text = str(self.quiet_hours or "").strip()
        if "-" not in text:
            return None
        start_text, _, end_text = text.partition("-")
        try:
            start_hour, start_minute = (int(part) for part in start_text.split(":", 1))
            end_hour, end_minute = (int(part) for part in end_text.split(":", 1))
        except (TypeError, ValueError):
            return None
        if not (0 <= start_hour <= 23 and 0 <= end_hour <= 23):
            return None
        start, end = start_hour * 60 + start_minute, end_hour * 60 + end_minute
        if start == end:
            return None
        return start, end

    def in_quiet_hours(self, moment: dt.datetime) -> bool:
        bounds = self.quiet_hours_range()
        if bounds is None:
            return False
        start, end = bounds
        current = moment.hour * 60 + moment.minute
        if start < end:
            return start <= current < end
        # 跨零点，例如 23:00-07:00
        return current >= start or current < end

    def push_channels(self) -> list[str]:
        channels: list[str] = []
        # 企业微信排在最前：设置页里它就是「方式一」，自检与运行信息要跟这个顺序一致。
        if self.wecom_push_ready and not push_channel_disabled("wecom"):
            channels.append("wecom")
        if self.official_bot_enabled and self.push_c2c_openids and self.appid and self.secret:
            channels.append("qq-bot")
        if self.wxpusher_app_token and (self.wxpusher_uids or self.wxpusher_topic_ids) and not push_channel_disabled("wxpusher"):
            channels.append("wxpusher")
        if self.serverchan_keys and not push_channel_disabled("serverchan"):
            channels.append("serverchan")
        if self.pushplus_tokens and not push_channel_disabled("pushplus"):
            channels.append("pushplus")
        if self.webhook_urls and not push_channel_disabled("webhook"):
            channels.append("webhook")
        return channels

    def push_channel_names(self) -> list[str]:
        """用户可见的通道名，顺序与 ``push_channels()`` 一致。

        自检、运行信息、总览共用这一份：内部 id 不直接露给用户；群机器人地址
        按 host 识别成钉钉 / 企业微信 / 飞书，避免配了企微还只显示「自定义机器人」。
        """
        names: list[str] = []
        if self.wecom_push_ready and not push_channel_disabled("wecom"):
            names.append(PUSH_CHANNEL_LABELS["wecom"])
        if self.official_bot_enabled and self.push_c2c_openids and self.appid and self.secret:
            names.append(PUSH_CHANNEL_LABELS["qq-bot"])
        if self.wxpusher_app_token and (self.wxpusher_uids or self.wxpusher_topic_ids) and not push_channel_disabled("wxpusher"):
            names.append(PUSH_CHANNEL_LABELS["wxpusher"])
        if self.serverchan_keys and not push_channel_disabled("serverchan"):
            names.append(PUSH_CHANNEL_LABELS["serverchan"])
        if self.pushplus_tokens and not push_channel_disabled("pushplus"):
            names.append(PUSH_CHANNEL_LABELS["pushplus"])
        for url in (() if push_channel_disabled("webhook") else self.webhook_urls):
            label = webhook_channel_label(url)
            if label not in names:
                names.append(label)
        return names

    def problems(self) -> list[str]:
        """返回阻塞启动的问题列表（空列表表示可启动）。"""
        issues: list[str] = []
        if self.official_bot_enabled and (not self.appid or not self.secret):
            issues.append("缺少 QQ_BOT_APPID / QQ_BOT_SECRET，官方机器人无法登录。")
        if not self.push_channels():
            issues.append("未配置任何通知渠道（QQ 私聊 openid）。")
        if not self.group_whitelist:
            issues.append("NOTI_GROUPS 未配置：不会处理任何群；请在 .env 填写要监控的群号。")
        if self.onebot_enabled and not self.onebot_token:
            issues.append(
                "已启用 OneBot 接收但未设置 NOTI_ONEBOT_TOKEN：环回地址仍会启动（否则 SnowLuma 的消息会被静默拒收），"
                "接口对本机任何进程开放——属已知残留风险，建议在设置页配一个令牌。"
            )
        if self.catchup_enabled and not self.snowluma_api_token:
            issues.append("已启用历史补采但未设置 SnowLuma 访问令牌，补采会失败。")
        if self.wecom_ai_enabled and not (self.wecom_longconn_ready or self.wecom_callback_ready):
            issues.append(
                "已启用企业微信智能机器人，但长连接（Bot ID + Secret）和回调（Token + EncodingAESKey）都没配齐。"
            )
        if self.wecom_ai_enabled and not self.dashscope_api_key:
            issues.append("企业微信机器人已启用，但没有聊天模型密钥；机器人只能回固定提示。")
        return issues

    @property
    def wecom_longconn_ready(self) -> bool:
        return bool(self.wecom_bot_id and self.wecom_bot_secret)

    @property
    def wecom_callback_ready(self) -> bool:
        return bool(self.wecom_ai_token and self.wecom_ai_aes_key)

    @property
    def wecom_push_ready(self) -> bool:
        """任一条企微推送通道可用：长连接 / 自建应用 / 群 Webhook。"""
        return bool(
            self.wecom_longconn_ready
            or (self.wecom_corp_id and self.wecom_agent_id and self.wecom_secret)
            or self.wecom_webhook_url
        )

    @property
    def wecom_effective_mode(self) -> str:
        """实际用哪条通道：显式 longconn/callback 优先，auto 时按凭证判定。"""
        mode = (self.wecom_mode or "auto").strip().lower()
        if mode in {"longconn", "callback"}:
            return mode
        return "longconn" if self.wecom_longconn_ready else "callback"

    @property
    def wecom_budget(self) -> dict[str, int]:
        """夹紧后的上下文/检索预算：手填 999999 会把 token 烧光，这里兜底。"""

        def _clamp(value: Any, low: int, high: int, default: int) -> int:
            try:
                number = int(value)
            except (TypeError, ValueError):
                return default
            return max(low, min(high, number))

        return {
            name: _clamp(getattr(self, f"wecom_{name}", default), low, high, default)
            for name, (low, high, default) in WECOM_BUDGET_RANGES.items()
        }

    @property
    def llm_active(self) -> bool:
        """Whether configured LLM processing can run without an API key."""
        return bool(self.llm_enabled and (self.llm_backend in {"auto", "codebuddy"} or self.dashscope_api_key))

    @property
    def endpoint_host(self) -> str:
        """当前 LLM 端点的主机名（小写），用于判断供应商能力。"""
        endpoint = str(self.dashscope_endpoint or "")
        without_scheme = endpoint.split("://", 1)[-1]
        return without_scheme.split("/", 1)[0].split("@", 1)[-1].split(":", 1)[0].strip().lower()

    @property
    def endpoint_is_dashscope(self) -> bool:
        """端点是否为 DashScope（含国际站/美国站子域）。"""
        host = self.endpoint_host
        return "dashscope" in host and host.endswith(".aliyuncs.com")

    @property
    def vision_active(self) -> bool:
        """读图是否真的可用（不只看开关）。

        非 DashScope 端点（DeepSeek / 本地 ollama / 其它 OpenAI 兼容服务）默认没有
        qwen 视觉模型，此时除非用户显式指定了 NOTI_VL_MODEL，否则一律算不可用，
        免得每张图都去撞 404、白花 token 又刷屏日志。
        """
        if not (self.vision_enabled and self.dashscope_api_key):
            return False
        if self.vision_model != DEFAULT_VISION_MODEL:
            return True
        return self.endpoint_is_dashscope

    def describe(self) -> dict[str, Any]:
        """用于日志/doctor 的脱敏描述。"""
        return {
            "appid": _mask(self.appid),
            "official_bot_enabled": self.official_bot_enabled,
            "sandbox": self.sandbox,
            # 见 accepts_group：空白名单是 fail-closed，不是“全部群”。
            "groups": list(self.group_whitelist) or ["<未配置：不处理任何群>"],
            "group_aliases": dict(self.group_aliases),
            "quiet_groups": list(self.quiet_groups),
            "immediate_groups": list(self.immediate_groups),
            "push_channels": self.push_channels(),
            "push_openids": [_mask(item) for item in self.push_c2c_openids],
            "llm": self.llm_active,
            "llm_model": self.dashscope_model,
            "llm_timeout": self.llm_timeout,
            "llm_retries": self.llm_max_retries,
            "llm_defer_max_attempts": self.llm_defer_max_attempts,
            "include_raw": self.include_raw,
            "attachments": {
                "enabled": bool(self.attachments_enabled and self.dashscope_api_key),
                "max_mb": self.attachment_max_mb,
                "max_per_hour": self.attachment_max_per_hour,
                "retention_days": self.attachment_retention_days,
                "vision": self.vision_active,
                "vision_model": self.vision_model,
                "document_max_chars": self.document_max_chars,
                "pdf_ocr_max_pages": self.pdf_ocr_max_pages,
            },
            "dedupe_hours": self.dedupe_hours,
            "html_push": self.html_push,
            "deadline_reminders": {
                "enabled": self.deadline_reminders_enabled,
                "morning": self.deadline_morning,
                "evening": self.deadline_evening,
            },
            "web": {
                "enabled": bool(self.web_enabled),
                "host": self.web_host,
                "port": self.web_port,
                "base_url": self.web_base_url,
                "auth": bool(self.web_token),
            },
            "transaction_loop": {
                "candidate_push": bool(self.candidate_push_enabled),
                "candidate_min_confidence": self.candidate_min_confidence,
                "candidate_reminder_hours": self.candidate_reminder_hours,
                "candidate_push_max_per_day": self.candidate_push_max_per_day,
                "weekly_review": bool(self.weekly_review_enabled),
                "weekly_review_weekday": self.weekly_review_weekday,
                "weekly_review_time": self.weekly_review_time,
            },
            "window_minutes": self.window_minutes,
            "push_budget": {
                "daily": self.push_daily_budget,
                "quiet_hours": self.quiet_hours,
            },
            "urgent_immediate": self.urgent_immediate,
            "min_score": self.min_score,
            "onebot": {"enabled": self.onebot_enabled, "host": self.onebot_host, "port": self.onebot_port},
            "catchup": {
                "enabled": self.catchup_enabled,
                "hours": self.catchup_hours,
                "count": self.catchup_count,
                "interval_minutes": self.catchup_interval_minutes,
                "api_url": self.snowluma_api_url,
            },
            "data_dir": str(self.data_dir),
            "log_dir": str(self.log_dir),
        }


def _mask(value: str, keep: int = 4) -> str:
    if not value:
        return ""
    if len(value) <= keep:
        return "*" * len(value)
    return f"{value[:keep]}...{value[-2:]}"


def ensure_dirs(settings: Settings) -> None:
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    settings.log_dir.mkdir(parents=True, exist_ok=True)
