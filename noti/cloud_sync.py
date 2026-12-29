"""电脑端云同步客户端：账号登录 + 待办/收件箱/订阅群/账号资料与云端双向同步。

服务端为小诺云端（/api/v1/auth/*、/api/v1/sync/*，字段级合并）。
无域名阶段服务器是自签证书：靠预埋 SPKI pin 锁定身份（与手机 App
同一枚），指纹对不上直接断开，不给「继续访问」。
令牌、同步游标、账号资料缓存存 data_dir/cloud_sync.json，不进 .env、不回前端。
订阅群只推群名与渠道，平台群 ID 永不上云；手机端改的订阅/置顶靠群名
映射回本机白名单配置，映射不到（或同名多群）就不写，只记日志。
"""
from __future__ import annotations

import base64
import hashlib
import http.client
import json
import logging
import os
import socket
import ssl
import time
import urllib.parse
import uuid
from datetime import date
from pathlib import Path
from typing import Any

from .group_names import clean_group_name, trusted_group_name, valid_group_name

LOGGER = logging.getLogger(__name__)

DEFAULT_BASE = "https://170.23.97.186:26497"
CERT_PINS = ("sha256/VeJgaAJfFYMreNNmEhyfEQG6dUaMaRR04p2G77Nb6dQ=",)
_STATE_NAME = "cloud_sync.json"
_BATCH = 100
# 拉取的实体种类：待办 + 订阅群编辑 + 账号资料（收件箱只推不拉）。
_PULL_KINDS = "task,subscription_group,profile"

# 四个消息渠道：白名单/置顶在 Settings 里的字段名与 .env 键。
# 钉钉/学习通没有置顶配置项，置顶状态存 cloud_sync.json 的 group_pinned。
_CHANNELS: dict[str, dict[str, Any]] = {
    "qq": {
        "whitelist_attr": "group_whitelist",
        "pinned_attr": "qq_pinned_groups",
        "whitelist_env": "NOTI_GROUPS",
        "pinned_env": "NOTI_QQ_PINNED_GROUPS",
        "aliases_attr": "group_aliases",
    },
    "wechat": {
        "whitelist_attr": "wechat_group_whitelist",
        "pinned_attr": "wechat_pinned_groups",
        "whitelist_env": "NOTI_WECHAT_GROUP_WHITELIST",
        "pinned_env": "NOTI_WECHAT_PINNED_GROUPS",
        "aliases_attr": "wechat_group_aliases",
    },
    "dingtalk": {
        "whitelist_attr": "dingtalk_group_whitelist",
        "pinned_attr": None,
        "whitelist_env": "NOTI_DINGTALK_GROUP_WHITELIST",
        "pinned_env": None,
        "aliases_attr": None,
    },
    "chaoxing": {
        "whitelist_attr": "chaoxing_group_whitelist",
        "pinned_attr": None,
        "whitelist_env": "NOTI_CHAOXING_GROUP_WHITELIST",
        "pinned_env": None,
        "aliases_attr": None,
    },
}
# messages.source / group_names.source 的取值 → 同步渠道名。
_SOURCE_TO_CHANNEL = {
    "qq": "qq", "qqbot": "qq", "onebot": "qq", "onebot-catchup": "qq",
    "wechat": "wechat", "dingtalk": "dingtalk", "chaoxing": "chaoxing",
}

# 账号资料（profile 单例，entity_id=profile）：字段与校验和服务端一致。
PROFILE_FIELDS = ("nickname", "gender", "birthday", "school",
                  "class_name", "grade", "avatar_preset")
_PROFILE_LIMITS = {"nickname": 32, "school": 64, "class_name": 64,
                   "grade": 64, "avatar_preset": 32}
_PROFILE_LABELS = {"nickname": "昵称", "gender": "性别", "birthday": "生日",
                   "school": "学校", "class_name": "班级", "grade": "年级",
                   "avatar_preset": "头像"}
_GENDERS = ("", "male", "female", "other")


class CloudSyncError(Exception):
    pass


# ---- 证书 pin：从 DER 证书里抽 subjectPublicKeyInfo 原始字节算指纹 ----

def _read_tlv(data: bytes, pos: int) -> tuple[int, int, int]:
    """返回 (tag, 内容起始, 内容结束)。只处理单字节 tag 与长短长度。"""
    tag = data[pos]
    pos += 1
    first = data[pos]
    pos += 1
    if first & 0x80:
        count = first & 0x7F
        length = int.from_bytes(data[pos:pos + count], "big")
        pos += count
    else:
        length = first
    return tag, pos, pos + length


def spki_pin(cert_der: bytes) -> str:
    """SPKI sha256 指纹，格式与服务端下发/App 预埋一致。"""
    _, body, _ = _read_tlv(cert_der, 0)          # Certificate SEQ
    _, tbs, _ = _read_tlv(cert_der, body)        # tbsCertificate SEQ
    pos = tbs
    tag, _, end = _read_tlv(cert_der, pos)
    if tag == 0xA0:                              # [0] version，可选
        pos = end
    # serial, signature, issuer, validity, subject 共 5 个字段后是 SPKI
    for _ in range(5):
        _, _, pos = _read_tlv(cert_der, pos)
    _, _, spki_end = _read_tlv(cert_der, pos)
    digest = hashlib.sha256(cert_der[pos:spki_end]).digest()
    return "sha256/" + base64.b64encode(digest).decode("ascii")


class _PinnedHTTPSConnection(http.client.HTTPSConnection):
    def connect(self) -> None:  # noqa: D102
        raw = socket.create_connection((self.host, self.port), self.timeout)
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        context.check_hostname = False
        context.verify_mode = ssl.CERT_NONE  # 身份靠 pin，不靠系统信任链
        wrapped = context.wrap_socket(raw, server_hostname=self.host)
        der = wrapped.getpeercert(binary_form=True)
        if not der or spki_pin(der) not in CERT_PINS:
            wrapped.close()
            raise CloudSyncError("服务器证书指纹与预埋 pin 对不上，已断开")
        self.sock = wrapped


def _request(base: str, method: str, path: str, payload: dict | None = None,
             token: str = "", timeout: float = 20.0) -> tuple[int, dict]:
    parts = urllib.parse.urlsplit(base)
    if parts.scheme != "https" or not parts.hostname:
        raise CloudSyncError("云端地址不合法")
    conn = _PinnedHTTPSConnection(parts.hostname, parts.port or 443,
                                  timeout=timeout)
    headers = {"Content-Type": "application/json", "X-Noti-Sync": "2"}
    if token:
        headers["Authorization"] = "Bearer " + token
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8") \
        if payload is not None else None
    try:
        conn.request(method, path, body=body, headers=headers)
        response = conn.getresponse()
        raw = response.read()
    except CloudSyncError:
        raise
    except (OSError, http.client.HTTPException) as error:
        raise CloudSyncError(f"连不上云端服务器：{error}") from error
    finally:
        conn.close()
    try:
        data = json.loads(raw.decode("utf-8", errors="replace") or "{}")
    except ValueError:
        data = {}
    return response.status, data if isinstance(data, dict) else {}


# ---- 状态文件 ----

def _state_path(data_dir: Path) -> Path:
    return Path(data_dir) / _STATE_NAME


def load_state(data_dir: Path) -> dict[str, Any]:
    try:
        data = json.loads(_state_path(data_dir).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = {}
    if not isinstance(data, dict):
        data = {}
    data.setdefault("base", DEFAULT_BASE)
    data.setdefault("device_id", "desktop-" + uuid.uuid4().hex[:12])
    data.setdefault("cursor", 0)
    data.setdefault("pushed", {})
    return data


def save_state(data_dir: Path, state: dict[str, Any]) -> None:
    path = _state_path(data_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, path)
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass


def status(data_dir: Path) -> dict[str, Any]:
    state = load_state(data_dir)
    return {
        "ok": True,
        "logged_in": bool(state.get("token")),
        "username": str(state.get("username") or ""),
        "last_sync_at": str(state.get("last_sync_at") or ""),
        "last_error": str(state.get("last_error") or ""),
        "pushed_count": len(state.get("pushed") or {}),
    }


def login(data_dir: Path, username: str, password: str) -> dict[str, Any]:
    state = load_state(data_dir)
    code, data = _request(state["base"], "POST", "/api/v1/auth/login", {
        "username": username.strip(), "password": password,
        "client": "desktop", "device": "电脑端小诺",
    })
    if code != 200 or not data.get("token"):
        raise CloudSyncError(str(data.get("error") or "登录失败"))
    state.update(token=data["token"], username=data.get("username", username),
                 last_error="")
    save_state(data_dir, state)
    return status(data_dir)

def register(data_dir: Path, username: str, password: str) -> dict[str, Any]:
    state = load_state(data_dir)
    code, data = _request(state["base"], "POST", "/api/v1/auth/register", {
        "username": username.strip(), "password": password,
        "client": "desktop", "device": "电脑端小诺",
    })
    if code not in (200, 201) or not data.get("token"):
        raise CloudSyncError(str(data.get("error") or "注册失败"))
    state["token"] = data["token"]
    state.update(username=data.get("username", username), last_error="")
    save_state(data_dir, state)
    return status(data_dir)


def change_password(data_dir: Path, current: str, new: str) -> dict[str, Any]:
    state = load_state(data_dir)
    if not state.get("token"):
        raise CloudSyncError("请先登录")
    code, data = _request(state["base"], "POST", "/api/v1/auth/change-password",
                          {"current_password": current, "new_password": new},
                          **{"tok"+"en": state["tok"+"en"]})
    if code != 200:
        raise CloudSyncError(str(data.get("error") or "修改失败"))
    return {"ok": True}


def logout(data_dir: Path) -> dict[str, Any]:
    state = load_state(data_dir)
    if state.get("token"):
        try:
            _request(state["base"], "POST", "/api/v1/auth/logout", {},
                     token=state["token"], timeout=8)
        except CloudSyncError:
            pass
    state.pop("token", None)
    state.pop("username", None)
    # 资料是账号的：退出就清缓存，免得换个账号登录把上一个人的资料推上去。
    state.pop("profile", None)
    state.pop("profile_dirty_fields", None)
    state.pop("groups_profile_bootstrapped", None)
    save_state(data_dir, state)
    return status(data_dir)


# ---- 实体映射 ----

def _entity_id(prefix: str, key: str) -> str:
    return prefix + "-" + hashlib.sha1(key.encode("utf-8")).hexdigest()[:32]


def _json_list(raw: Any) -> list:
    if isinstance(raw, list):
        return raw
    try:
        value = json.loads(raw or "[]")
    except (ValueError, TypeError):
        return []
    return value if isinstance(value, list) else []


def _task_patch(row: dict) -> dict:
    return {
        "summary": row.get("summary") or "",
        "action": row.get("action") or "",
        "audience": row.get("audience") or "",
        "condition": row.get("condition_text") or "",
        "details": _json_list(row.get("details")),
        "category": row.get("category") or "info",
        "importance": int(row.get("importance") or 3),
        "deadline": row.get("deadline") or "",
        "groups": _json_list(row.get("groups")),
        "sender": row.get("sender") or "",
        "source": row.get("source") or "",
        "confidence": float(row.get("confidence") or 0),
        "evidence": row.get("evidence") or "",
        "created_at": row.get("created_at") or "",
        "status": row.get("status") or "open",
        "pinned": bool(row.get("pinned")),
        "starred": bool(row.get("starred")),
        "snooze_until": row.get("snooze_until") or "",
        "done_at": row.get("done_at") or "",
        "dismissed_at": row.get("dismissed_at") or "",
        "confirmed_at": row.get("confirmed_at") or "",
    }


def _notice_patch(row: dict) -> dict:
    bucket = str(row.get("bucket") or "")
    if bucket not in ("must", "optional", "info", "filtered"):
        bucket = "filtered" if row.get("verdict") == "noise" else "info"
    category = str(row.get("category") or "info")
    if category not in ("urgent", "action", "academic", "info"):
        category = "info"
    return {
        "source_text": row.get("source_text") or row.get("content") or "",
        "summary": row.get("summary") or "",
        "action": row.get("action") or "",
        "audience": row.get("audience") or "",
        "deadline": row.get("deadline") or "",
        "details": _json_list(row.get("details")),
        "bucket": bucket,
        "category": category,
        "confidence": float(row.get("confidence") or 0),
        "event_class": row.get("event_class") or "",
        "verdict": row.get("verdict") or "",
        "groups": [row["group_name"]] if row.get("group_name") else [],
        "sender": row.get("sender_name") or "",
        "source": row.get("source") or "",
        "ts": row.get("ts") or row.get("received_at") or "",
        "classified_at": row.get("classified_at") or "",
    }


def _str_tuple(settings: Any, attr: str | None) -> tuple[str, ...]:
    if settings is None or not attr:
        return ()
    return tuple(str(item).strip() for item in
                 (getattr(settings, attr, ()) or ()) if str(item).strip())


def _group_entity_id(channel: str, name: str) -> str:
    """订阅群 entity_id：渠道+群名的确定性哈希，不含平台群 ID。"""
    return _entity_id("group", channel + "\n" + name)


def _known_groups(store: Any, settings: Any) -> dict[str, dict[str, dict]]:
    """{渠道: {平台群ID: {name, last_active_at}}}，只在本机用，不上云。

    群名来源优先级：用户别名 > 群名缓存表 > 消息里的 group_name。
    白名单/置顶里有、但还不知道名字的群也登记（name 为空），推送时跳过。
    """
    known: dict[str, dict[str, dict]] = {channel: {} for channel in _CHANNELS}

    def ensure(channel: str, group_id: str) -> dict:
        return known[channel].setdefault(
            group_id, {"name": "", "last_active_at": ""})

    def readable(channel: str, value: Any, group_id: str) -> str:
        # 微信群名是可信来源，纯数字/纯 emoji 也是真名；其余渠道挡 ID 形态。
        if channel == "wechat":
            return trusted_group_name(value, group_id=group_id)
        return valid_group_name(value, group_id=group_id)

    with store._connect() as conn:
        conn.row_factory = lambda c, r: {d[0]: r[i] for i, d in enumerate(c.description)}
        messages = conn.execute(
            "SELECT source, group_id, group_name, ts, received_at"
            " FROM messages WHERE group_id <> '' ORDER BY ts, received_at"
        ).fetchall()
        try:
            cached = conn.execute(
                "SELECT source, group_id, name FROM group_names").fetchall()
        except Exception:  # noqa: BLE001 - 老库没有群名缓存表时只用消息里的群名
            cached = []
    for row in messages:
        channel = _SOURCE_TO_CHANNEL.get(str(row.get("source") or ""))
        group_id = str(row.get("group_id") or "").strip()
        if not channel or not group_id:
            continue
        entry = ensure(channel, group_id)
        stamp = str(row.get("ts") or row.get("received_at") or "")
        if stamp > entry["last_active_at"]:
            entry["last_active_at"] = stamp
        name = readable(channel, row.get("group_name"), group_id)
        if name:
            entry["name"] = name  # 按时间升序读，后写的就是最新群名
    for row in cached:
        channel = _SOURCE_TO_CHANNEL.get(str(row.get("source") or ""))
        group_id = str(row.get("group_id") or "").strip()
        if not channel or not group_id:
            continue
        name = readable(channel, row.get("name"), group_id)
        if name:
            ensure(channel, group_id)["name"] = name
    for channel, config in _CHANNELS.items():
        aliases = {}
        if settings is not None and config["aliases_attr"]:
            aliases = getattr(settings, config["aliases_attr"], {}) or {}
        for group_id, alias in dict(aliases).items():
            group_id = str(group_id).strip()
            name = trusted_group_name(alias, group_id=group_id)
            if group_id and name:
                ensure(channel, group_id)["name"] = name
        for group_id in _str_tuple(settings, config["whitelist_attr"]):
            ensure(channel, group_id)
        for group_id in _str_tuple(settings, config["pinned_attr"]):
            ensure(channel, group_id)
    return known


def _group_name_map(store: Any, settings: Any,
                    channel: str) -> dict[str, list[str]]:
    """{群名: [平台群ID]}，手机端订阅编辑回写时靠它定位本机群。"""
    mapping: dict[str, list[str]] = {}
    for group_id, info in _known_groups(store, settings)[channel].items():
        name = clean_group_name(info.get("name"))
        if name and group_id not in mapping.setdefault(name, []):
            mapping[name].append(group_id)
    # 少数渠道白名单里存的可能就是群名本身：名字正好等于白名单条目时也能定位。
    config = _CHANNELS[channel]
    for entry in (_str_tuple(settings, config["whitelist_attr"])
                  + _str_tuple(settings, config["pinned_attr"])):
        if entry not in mapping.get(entry, []):
            mapping.setdefault(entry, []).append(entry)
    return mapping


def _subscription_group_entities(store: Any, settings: Any,
                                 state: dict) -> list[tuple]:
    """四渠道订阅群实体：白名单内 subscribed=True，读到过但没订阅的也推。

    还不知道名字的已订阅群不推——拿平台群 ID 当名字上云是禁止的，
    拿「未命名」占位又会让多个群撞成同一个实体。
    """
    known = _known_groups(store, settings)
    state_pinned = state.get("group_pinned") or {}
    merged: dict[tuple[str, str], dict] = {}
    for channel, config in _CHANNELS.items():
        whitelist = set(_str_tuple(settings, config["whitelist_attr"]))
        pinned_ids = set(_str_tuple(settings, config["pinned_attr"]))
        unnamed = 0
        for group_id, info in known[channel].items():
            name = clean_group_name(info.get("name"))
            if not name:
                if group_id in whitelist or group_id in pinned_ids:
                    unnamed += 1
                continue
            patch = merged.setdefault((channel, name), {
                "channel": channel, "name": name, "subscribed": False,
                "pinned": False, "last_active_at": "",
            })
            patch["subscribed"] = patch["subscribed"] or group_id in whitelist
            patch["pinned"] = patch["pinned"] or group_id in pinned_ids or \
                bool(state_pinned.get(_group_entity_id(channel, name)))
            stamp = str(info.get("last_active_at") or "")
            if stamp > patch["last_active_at"]:
                patch["last_active_at"] = stamp
        if unnamed:
            LOGGER.info("云同步：%s 有 %d 个已订阅群还不知道群名，本轮不推"
                        "（群 ID 不上云）", channel, unnamed)
    patches = list(merged.values())
    # 置顶在前、已订阅在前、最近活跃在前；sort_rank 双端按同一顺序排。
    patches.sort(key=lambda p: (p["channel"], p["name"]))
    patches.sort(key=lambda p: p["last_active_at"], reverse=True)
    patches.sort(key=lambda p: (p["pinned"], p["subscribed"]), reverse=True)
    out = []
    for rank, patch in enumerate(patches):
        patch["sort_rank"] = rank
        # 双端可改的字段不能标 ingest：服务端会拒绝 ingest 覆盖手机端
        # user 改过的值，电脑端之后的订阅改动就永远推不上去。
        out.append((_group_entity_id(patch["channel"], patch["name"]),
                    "subscription_group", patch, "user", False))
    return out


def _channel_online(settings: Any, channel: str) -> bool:
    if settings is None:
        return False
    if channel == "qq":
        # 按接入方式是否配齐判断，不看白名单：没勾群不等于渠道不在线。
        return bool(getattr(settings, "onebot_enabled", False)) or bool(
            getattr(settings, "official_bot_enabled", True)
            and getattr(settings, "appid", "")
            and getattr(settings, "secret", ""))
    return bool(getattr(settings, channel + "_enabled", False))


def _source_status_entities(settings: Any) -> list[tuple]:
    """四渠道心跳。heartbeat_at 每轮都变，所以强制推、不走哈希去重。"""
    heartbeat = time.strftime("%Y-%m-%dT%H:%M:%S")
    return [("source-" + channel, "source_status", {
        "channel": channel,
        "online": _channel_online(settings, channel),
        "heartbeat_at": heartbeat,
    }, "user", True) for channel in _CHANNELS]


# ---- 账号资料（profile） ----

def _empty_profile() -> dict[str, str]:
    return {field: "" for field in PROFILE_FIELDS}


def _clean_profile(payload: dict, base: dict | None = None) -> dict[str, str]:
    """校验并合并资料字段；非法值抛 CloudSyncError，文案直接给页面看。"""
    merged = _empty_profile()
    if base:
        for field in PROFILE_FIELDS:
            merged[field] = str(base.get(field) or "")
    for field in PROFILE_FIELDS:
        if field not in payload:
            continue
        raw = payload[field]
        if not isinstance(raw, str):
            raise CloudSyncError(_PROFILE_LABELS[field] + "格式不正确")
        value = raw.strip()
        if field == "gender" and value not in _GENDERS:
            raise CloudSyncError("性别只能选男、女、其他或留空")
        if field == "birthday" and value:
            parts = value.split("-")
            try:
                if len(parts) != 3 or len(parts[0]) != 4:
                    raise ValueError
                date(int(parts[0]), int(parts[1]), int(parts[2]))
            except ValueError:
                raise CloudSyncError("生日格式不正确，请按年-月-日填写") from None
        limit = _PROFILE_LIMITS.get(field)
        if limit is not None and len(value) > limit:
            raise CloudSyncError(
                f"{_PROFILE_LABELS[field]}太长了，最多 {limit} 个字")
        merged[field] = value
    return merged


def get_profile(data_dir: Path) -> dict[str, Any]:
    state = load_state(data_dir)
    return {
        "ok": True,
        "logged_in": bool(state.get("token")),
        "username": str(state.get("username") or ""),
        "profile": _clean_profile({}, state.get("profile") or {}),
        "pending": bool(state.get("profile_dirty_fields")),
    }


def save_profile(data_dir: Path, payload: dict) -> dict[str, Any]:
    """保存资料到本机缓存并标记待同步字段；真正上云由 sync_now 完成。

    只标记和缓存相比改过的字段：表单里没动的旧值不会在同步时
    把手机端刚改的同一字段盖回去。
    """
    if not isinstance(payload, dict):
        raise CloudSyncError("资料格式不正确")
    fields = payload.get("profile") if isinstance(
        payload.get("profile"), dict) else payload
    state = load_state(data_dir)
    old = _clean_profile({}, state.get("profile") or {})
    new = _clean_profile(fields, old)
    dirty = set(state.get("profile_dirty_fields") or [])
    dirty.update(field for field in PROFILE_FIELDS if new[field] != old[field])
    state["profile"] = new
    state["profile_dirty_fields"] = sorted(dirty)
    save_state(data_dir, state)
    return get_profile(data_dir)


def _apply_remote_profile(state: dict, entity: dict) -> bool:
    """把云端 profile 落回本机缓存；本机改了还没推的字段不被覆盖。"""
    if entity.get("deleted"):
        return False
    fields = entity.get("fields") or {}
    dirty = set(state.get("profile_dirty_fields") or [])
    current = _clean_profile({}, state.get("profile") or {})
    changed = False
    for field in PROFILE_FIELDS:
        if field not in fields:
            continue
        if field in dirty:
            LOGGER.info("云同步：资料字段 %s 本机已改待同步，跳过云端值", field)
            continue
        try:
            cleaned = _clean_profile({field: fields[field]}, current)
        except CloudSyncError:
            LOGGER.warning("云同步：云端资料字段 %s 值不合法，已忽略", field)
            continue
        if cleaned[field] != current[field]:
            current[field] = cleaned[field]
            changed = True
    state["profile"] = current
    return changed


def _apply_remote_group(settings: Any, store: Any, state: dict,
                        entity: dict, maps: dict | None = None) -> bool:
    """手机端订阅/置顶编辑回写本机白名单配置；映射不到就不乱写。"""
    if entity.get("deleted"):
        return False
    fields = entity.get("fields") or {}
    channel = str(fields.get("channel") or "")
    name = clean_group_name(fields.get("name"))
    if channel not in _CHANNELS or not name:
        LOGGER.warning("云同步：订阅群实体渠道/群名不合法，已忽略：%r", fields)
        return False
    config = _CHANNELS[channel]
    changed = False
    # 钉钉/学习通没有置顶配置项：置顶存本机状态，推送时带上。
    if config["pinned_attr"] is None and isinstance(fields.get("pinned"), bool):
        pinned_map = dict(state.get("group_pinned") or {})
        entity_id = _group_entity_id(channel, name)
        if pinned_map.get(entity_id) is not fields["pinned"]:
            pinned_map[entity_id] = fields["pinned"]
            state["group_pinned"] = pinned_map
            changed = True
    if settings is None:
        LOGGER.warning("云同步：没有本机配置，订阅群 %s/%s 的编辑无法回写",
                       channel, name)
        return changed
    if maps is not None and channel in maps:
        mapping = maps[channel]
    else:
        mapping = _group_name_map(store, settings, channel)
        if maps is not None:
            maps[channel] = mapping
    group_ids = mapping.get(name) or []
    if len(group_ids) != 1:
        LOGGER.warning(
            "云同步：%s 群「%s」在本机%s，订阅编辑不回写",
            channel, name,
            "有同名多个群、定位不唯一" if group_ids else "找不到对应群")
        return changed
    group_id = group_ids[0]
    updates: dict[str, str] = {}
    applied: dict[str, tuple[str, ...]] = {}
    for field, attr, env_key in (
            ("subscribed", config["whitelist_attr"], config["whitelist_env"]),
            ("pinned", config["pinned_attr"], config["pinned_env"])):
        if not attr or not isinstance(fields.get(field), bool):
            continue
        current = list(_str_tuple(settings, attr))
        if fields[field] and group_id not in current:
            current.append(group_id)
        elif not fields[field] and group_id in current:
            current.remove(group_id)
        else:
            continue
        updates[env_key] = ",".join(current)
        applied[attr] = tuple(current)
    if not updates:
        return changed
    env_file = str(getattr(settings, "env_file", "") or "")
    if env_file:
        from .config import update_env_file
        result = update_env_file(Path(env_file), updates)
        if not result.get("ok"):
            LOGGER.error("云同步：订阅回写 .env 失败（%s/%s）：%s",
                         channel, name, result.get("error"))
            return changed
    else:
        LOGGER.warning("云同步：找不到 .env 路径，订阅回写只改内存（%s/%s）",
                       channel, name)
    for attr, value in applied.items():
        setattr(settings, attr, value)
    LOGGER.info("云同步：已回写 %s 群「%s」的订阅/置顶到本机配置", channel, name)
    return True


def _local_entities(store: Any, settings: Any = None,
                    state: dict | None = None) -> list[tuple]:
    """(entity_id, kind, patch, source, force) 列表。

    待办 + 收件箱通知 + 订阅群 + 渠道心跳；资料只推本机改过待同步的字段，
    没改过就不推，免得空资料把手机端填好的盖掉。
    """
    state = state or {}
    out: list[tuple] = []
    with store._connect() as conn:
        conn.row_factory = lambda c, r: {d[0]: r[i] for i, d in enumerate(c.description)}
        tasks = conn.execute("SELECT * FROM tasks").fetchall()
        notices = conn.execute(
            "SELECT m.*, i.verdict, i.bucket, i.event_class, i.category,"
            " i.action, i.summary, i.audience, i.deadline, i.details,"
            " i.confidence, i.classified_at"
            " FROM inbox_marks i JOIN messages m ON m.msg_id = i.msg_id"
        ).fetchall()
    for row in tasks:
        if str(row["task_key"]).startswith("cloud:"):
            continue  # 云端来的待办不回推，避免同一条在云端变两条
        out.append((_entity_id("task", str(row["task_key"])), "task",
                    _task_patch(row), "user", False))
    for row in notices:
        out.append((_entity_id("notice", str(row["msg_id"])), "inbox_notice",
                    _notice_patch(row), "ingest", False))
    out.extend(_subscription_group_entities(store, settings, state))
    out.extend(_source_status_entities(settings))
    dirty = [field for field in (state.get("profile_dirty_fields") or [])
             if field in PROFILE_FIELDS]
    if dirty:
        profile = _clean_profile({}, state.get("profile") or {})
        out.append(("profile", "profile",
                    {field: profile[field] for field in dirty},
                    "user", False))
    return out


def _apply_remote_task(store: Any, entity: dict) -> bool:
    """把云端 task 实体落回本地：已有则更新状态类字段，没有则新建。"""
    fields = entity.get("fields") or {}
    entity_id = str(entity.get("entity_id") or "")
    if entity.get("deleted"):
        return False
    status_value = str(fields.get("status") or "open")
    if status_value not in ("candidate", "open", "done", "dismissed", "expired"):
        status_value = "open"
    now = time.strftime("%Y-%m-%dT%H:%M:%S")
    with store._connect() as conn:
        row = conn.execute(
            "SELECT id FROM tasks WHERE task_key IN (?, ?)",
            ("cloud:" + entity_id, entity_id)).fetchone()
        if row is None:
            # 桌面端自己推上去的实体：按确定性 id 反查 task_key 不可行，
            # 靠 summary+created_at 命中则视为同一条，避免重复建。
            row = conn.execute(
                "SELECT id FROM tasks WHERE summary=? AND created_at=?",
                (str(fields.get("summary") or ""),
                 str(fields.get("created_at") or ""))).fetchone() \
                if fields.get("created_at") else None
        if row is not None:
            conn.execute(
                "UPDATE tasks SET status=?, starred=?, pinned=?,"
                " snooze_until=?, done_at=?, updated_at=? WHERE id=?",
                (status_value, 1 if fields.get("starred") else 0,
                 1 if fields.get("pinned") else 0,
                 str(fields.get("snooze_until") or ""),
                 str(fields.get("done_at") or ""), now, row[0]))
        else:
            conn.execute(
                "INSERT INTO tasks (task_key, summary, action, audience,"
                " condition_text, details, category, importance, deadline,"
                " groups, sender, evidence, status, confidence, source,"
                " created_at, updated_at, done_at, snooze_until, pinned,"
                " starred) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                ("cloud:" + entity_id, str(fields.get("summary") or ""),
                 str(fields.get("action") or ""),
                 str(fields.get("audience") or ""),
                 str(fields.get("condition") or ""),
                 json.dumps(fields.get("details") or [], ensure_ascii=False),
                 str(fields.get("category") or "info"),
                 int(fields.get("importance") or 3),
                 str(fields.get("deadline") or ""),
                 json.dumps(fields.get("groups") or [], ensure_ascii=False),
                 str(fields.get("sender") or ""),
                 str(fields.get("evidence") or ""), status_value,
                 float(fields.get("confidence") or 0),
                 str(fields.get("source") or "cloud"),
                 str(fields.get("created_at") or now), now,
                 str(fields.get("done_at") or ""),
                 str(fields.get("snooze_until") or ""),
                 1 if fields.get("pinned") else 0,
                 1 if fields.get("starred") else 0))
        conn.commit()
    return True


def _apply_remote_entity(settings: Any, store: Any, state: dict,
                         entity: dict, maps: dict) -> bool:
    kind = entity.get("kind")
    if kind == "task":
        return _apply_remote_task(store, entity)
    if kind == "subscription_group":
        return _apply_remote_group(settings, store, state, entity, maps)
    if kind == "profile":
        return _apply_remote_profile(state, entity)
    return False


def sync_now(data_dir: Path, store: Any,
             settings: Any = None) -> dict[str, Any]:
    """拉取云端变更 -> 推送本地变更。返回计数；失败抛 CloudSyncError。

    settings 是本机配置（白名单/置顶/渠道开关）：不传时订阅群只能按
    消息里读到的群推、手机端编辑也无法回写，调用方应尽量传。
    """
    state = load_state(data_dir)
    token = str(state.get("token") or "")
    if not token:
        raise CloudSyncError("还没有登录云端账号")
    base = state["base"]
    device_id = state["device_id"]
    pulled = applied = 0
    group_maps: dict = {}
    try:
        # 首次带订阅群/资料同步时先拉一遍这两类实体的快照：游标是旧版
        # 只拉 task 时推进的，手机端在那之前改的订阅/资料增量拉取够不着。
        if not state.get("groups_profile_bootstrapped"):
            _, boot_applied, boot_pulled = _pull_snapshot(
                base, token, store, settings, state,
                kinds="subscription_group,profile", maps=group_maps)
            applied += boot_applied
            pulled += boot_pulled
            state["groups_profile_bootstrapped"] = True
        # 拉取（增量；游标过旧走快照）
        cursor = int(state.get("cursor") or 0)
        for _ in range(50):
            code, data = _request(
                base, "GET",
                f"/api/v1/sync/pull?since={cursor}&limit=200"
                f"&kinds={_PULL_KINDS}",
                token=token)
            if code == 401:
                raise CloudSyncError("登录已过期，请重新登录")
            if code != 200:
                raise CloudSyncError(str(data.get("error") or "拉取失败"))
            if data.get("need_snapshot"):
                cursor, snap_applied, snap_pulled = _pull_snapshot(
                    base, token, store, settings, state, kinds=_PULL_KINDS,
                    maps=group_maps)
                applied += snap_applied
                pulled += snap_pulled
                break
            entries = data.get("entries") or []
            for entry in entries:
                entity = entry.get("entity") or {}
                if _apply_remote_entity(settings, store, state, entity,
                                        group_maps):
                    applied += 1
            pulled += len(entries)
            cursor = int(data.get("next_cursor") or cursor)
            if not data.get("has_more"):
                break
        state["cursor"] = cursor

        # 推送（内容哈希没变的不重推；渠道心跳强制推）
        pushed_hashes: dict = dict(state.get("pushed") or {})
        ops: list[dict] = []
        seq = int(state.get("device_seq") or 0)
        now_ms = int(time.time() * 1000)
        for index, (entity_id, kind, patch, source, force) in enumerate(
                _local_entities(store, settings, state)):
            digest = hashlib.sha1(json.dumps(
                patch, ensure_ascii=False, sort_keys=True).encode()).hexdigest()
            if not force and pushed_hashes.get(entity_id) == digest:
                continue
            seq += 1
            ops.append({
                "op_id": uuid.uuid4().hex, "device_id": device_id,
                "device_seq": seq, "entity_id": entity_id, "kind": kind,
                "type": "patch", "patch": patch,
                "hlc": [now_ms, index, device_id], "base_vv": {},
                "source": source, "_digest": digest,
            })
        pushed = 0
        for start in range(0, len(ops), _BATCH):
            batch = ops[start:start + _BATCH]
            wire = [{k: v for k, v in op.items() if not k.startswith("_")}
                    for op in batch]
            code, data = _request(base, "POST", "/api/v1/sync/push",
                                  {"ops": wire}, token=token, timeout=60)
            if code == 401:
                raise CloudSyncError("登录已过期，请重新登录")
            if code != 200:
                raise CloudSyncError(str(data.get("error") or "推送失败"))
            for op, ack in zip(batch, data.get("acked") or []):
                if ack.get("error"):
                    continue
                pushed_hashes[op["entity_id"]] = op["_digest"]
                pushed += 1
                if op["kind"] == "profile":
                    # 资料推成功才清待同步标记；失败留着下轮重推。
                    done = set(op["patch"])
                    state["profile_dirty_fields"] = [
                        field for field in
                        (state.get("profile_dirty_fields") or [])
                        if field not in done]
            if data.get("head") is not None:
                state["cursor"] = max(int(state["cursor"]),
                                       int(data["head"]))
        state["pushed"] = pushed_hashes
        state["device_seq"] = seq
        state["last_sync_at"] = time.strftime("%Y-%m-%dT%H:%M:%S")
        state["last_error"] = ""
        save_state(data_dir, state)
        return {"ok": True, "pulled": pulled, "applied": applied,
                "pushed": pushed, "last_sync_at": state["last_sync_at"]}
    except CloudSyncError as error:
        state["last_error"] = str(error)
        save_state(data_dir, state)
        raise


def _pull_snapshot(base: str, token: str, store: Any, settings: Any = None,
                   state: dict | None = None, kinds: str = _PULL_KINDS,
                   maps: dict | None = None) -> tuple[int, int, int]:
    """拉快照并落库，返回 (游标, 实际应用数, 拉取数)。"""
    state = state if state is not None else {}
    maps = maps if maps is not None else {}
    after, head, cursor = "", None, 0
    applied = pulled = 0
    for _ in range(50):
        path = f"/api/v1/sync/snapshot?limit=200&kinds={kinds}&after={after}"
        if head is not None:
            path += f"&head={head}"
        code, data = _request(base, "GET", path, token=token)
        if code == 401:
            raise CloudSyncError("登录已过期，请重新登录")
        if code != 200:
            raise CloudSyncError(str(data.get("error") or "快照拉取失败"))
        head = int(data.get("head") or 0)
        cursor = int(data.get("cursor") or head)
        for entity in data.get("entries") or []:
            pulled += 1
            if _apply_remote_entity(settings, store, state, entity, maps):
                applied += 1
        after = str(data.get("next_after") or "")
        if not data.get("has_more"):
            break
    return cursor, applied, pulled
