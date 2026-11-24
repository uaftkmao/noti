# 来源与改动记录

| 项 | 值 |
|---|---|
| 上游 | https://github.com/chengyongru/wecom_aibot_sdk |
| 版本 | 0.1.7（pyproject.toml） |
| 许可证 | MIT（见本目录 LICENSE，Copyright (c) 2025 chengyongru） |
| 搬运日期 | 2026-11-24 |
| 范围 | `src/wecom_aibot_sdk/` 全量；`examples/` 与 `tests/` 未搬 |

## 改动

无。文件原样搬运，只调整了所在包路径（作为 `noticehub.third_party.wecom_aibot_sdk` 导入）。
上游升级时按文件覆盖，并在本文件记录 diff。

## 依赖

`aiohttp`、`websockets>=12`、`pycryptodome>=3.20`（见 upstream pyproject.toml）。
