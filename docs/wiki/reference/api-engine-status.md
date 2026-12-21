# `/api/engine/status` 契约

SnowLuma / QQ 接入状态查询接口。前端「QQ 接入」卡片、设置页与自检都以本文件为准。

- **方法 / 路径**：`GET /api/engine/status`
- **鉴权**：`X-Token: <token>` 请求头，或 `?token=<token>` 查询参数（常量时间比较）。服务端 token 为空时只接受本机来源（`127.0.0.1` / `::1`）。
- **HTTP 状态码**：**总是 200**。业务失败放在响应体的 `ok` / `phase` / `error` 里，不要靠状态码判断。
- **实现**：`noticehub/webapp.py`（`_engine_status_payload`）→ `noticehub/snowluma_admin.py`（`status`）。

## 响应字段

| 字段 | 类型 | 语义 |
| --- | --- | --- |
| `ok` | bool | 状态读取本身是否成功。模块不可用或 `status()` 抛错时为 `false`。 |
| `phase` / `stage` | string | 同一个状态机取值（`stage` 为兼容字段，与 `phase` 相同）。见下节。 |
| `installed` | bool | 引擎文件是否已安装到 `<data>/engine/snowluma`。 |
| `running` | bool | 本安装的引擎进程是否在跑（命令行里带本安装目录）。 |
| `engine_up` | bool | 引擎 WebUI 端口（默认 5099）是否可连。 |
| `online` | bool | QQ 是否已登录（`get_login_info` 返回了 `user_id`）。 |
| `user_id` | string | 登录的 QQ 号；未登录为空串。 |
| `nickname` | string | QQ 昵称；未登录为空串。 |
| `qq_exe` | string | 找到的官方 QQ 路径；没找到为空串。 |
| `qq_running` | bool | 官方 QQ 进程是否在跑。 |
| `engine_dir` | string | 引擎安装目录绝对路径。 |
| `webui_port` | number | 引擎 WebUI 端口（只用于判活，群务台不登录它）。 |
| `version` | string | 安装包 `release.json` 里的版本号；未安装为空串。 |
| `error` | string | 给人看的下一步提示。**只用于显示，不要解析**。 |

## `phase` 状态机

判定顺序（`snowluma_admin.status`），先命中先返回：

| 条件 | `phase` | 含义 / 该做什么 |
| --- | --- | --- |
| 未安装 | `not_installed` | 点「安装引擎」。 |
| 已安装、进程不在 | `stopped` | 点「启动引擎」。 |
| 进程在、WebUI 端口没起来 | `starting` | 等几秒刷新；一直不动点「重启引擎」。 |
| 进程与端口都在、QQ 没登录 | `waiting_qq` | 在电脑上打开 QQ 并登录，引擎会自动注入，不用网页扫码。 |
| 已登录 | `online` | 已接入。 |
| 读状态抛错 | `error` | 看设置页的引擎日志，或重启引擎。 |

## 关键事实

1. **OneBot HTTP（默认 3000）只在 QQ 登录并注入成功后才监听。** `waiting_qq` 期间调 `get_group_list` 会失败，这是正常状态，不是故障。
2. **`running` 不等于 `online`。** 判断是否可用一律看 `online`。
3. 引擎只注入**用户自己启动并登录的 QQ**，群务台不会启动、退出或恢复用户的 QQ。

## 示例

已安装未启动：

```json
{"ok": true, "phase": "stopped", "stage": "stopped", "installed": true,
 "running": false, "engine_up": false, "online": false,
 "user_id": "", "nickname": "", "qq_exe": "C:/QQ/QQ.exe", "qq_running": false,
 "engine_dir": "E:/notice-hub/data/engine/snowluma", "webui_port": 5099,
 "version": "2.4.2", "error": "引擎没在运行：点「启动引擎」。"}
```

等待登录：

```json
{"ok": true, "phase": "waiting_qq", "stage": "waiting_qq", "installed": true,
 "running": true, "engine_up": true, "online": false,
 "error": "引擎已就绪，等待 QQ 登录：请在你电脑上打开 QQ 并登录，群务台会自动接入。"}
```

## 相关接口

- `GET /api/engine/doctor`：安装 → 进程 → 端口 → QQ → 登录，返回第一个断点。
- `GET /api/engine/groups`：走 OneBot `get_group_list`，返回群号/群名/是否已订阅。
- `GET /api/engine/install/status`：安装进度（`stage`、`downloaded_bytes`、`total_bytes`、`extracted`、`entries`）。
- `POST /api/engine/install` / `launch` / `restart` / `stop` / `open-qq`：写操作，成功与否看响应体的 `ok`。
