"""Update source constants and URL helpers; no application imports."""

from __future__ import annotations

import os
import re
from typing import Any

GITHUB_API = "https://api.github.com"
GITHUB_RAW = "https://raw.githubusercontent.com/%s/main"
GITEE_API = "https://gitee.com/api/v5"
GITEE_RAW = "https://gitee.com/%s/raw/master"
DEFAULT_REPO = "uaftkmao/noti"
# 当前没有公开 Gitee 镜像。空值表示只查 GitHub；不能把不存在的镜像伪装成兜底源。
DEFAULT_MIRROR_REPO = ""
MIRROR_ENV = "NOTI_UPDATE_MIRROR"
LEGACY_MIRROR_ENVS = ("NOTICEHUB_UPDATE_MIRROR", "QQ_DIGEST_UPDATE_MIRROR")
_REPO_RE = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")


def _valid_repo(value: Any) -> str:
    text = str(value or "").strip()
    return text if _REPO_RE.fullmatch(text) else ""


def mirror_repo(settings: Any = None) -> str:
    """Return the first valid configured mirror, if any."""
    configured = _valid_repo(getattr(settings, "update_mirror", ""))
    if configured:
        return configured
    configured = _valid_repo(os.environ.get(MIRROR_ENV, ""))
    if not configured:
        for legacy_key in LEGACY_MIRROR_ENVS:
            configured = _valid_repo(os.environ.get(legacy_key, ""))
            if configured:
                break
    return configured or _valid_repo(DEFAULT_MIRROR_REPO)


def sources(settings: Any = None) -> list[dict[str, str]]:
    """Return GitHub first and the optional Gitee mirror second."""
    result = [{
        "id": "github",
        "repo": DEFAULT_REPO,
        "api_root": GITHUB_API,
        "raw_base": GITHUB_RAW % DEFAULT_REPO,
    }]
    mirror = mirror_repo(settings)
    if mirror:
        result.append({
            "id": "gitee",
            "repo": mirror,
            "api_root": GITEE_API,
            "raw_base": GITEE_RAW % mirror,
        })
    return result


# 清单的规范位置是 release/update-manifest.json；根目录仅为旧客户端保留兼容兜底。
MANIFEST_PATHS = ("release/update-manifest.json", "update-manifest.json")


def announcements_url(source: dict[str, Any]) -> str:
    return str(source["raw_base"]).rstrip("/") + "/announcements.json"


def manifest_url(source: dict[str, Any]) -> str:
    """镜像清单的首选地址（新位置 release/ 下）。"""
    return str(source["raw_base"]).rstrip("/") + "/" + MANIFEST_PATHS[0]


def manifest_urls(source: dict[str, Any]) -> tuple[str, ...]:
    """按优先级列出清单地址：release/ 优先，根目录作兼容兜底。"""
    base = str(source["raw_base"]).rstrip("/")
    return tuple(base + "/" + path for path in MANIFEST_PATHS)
