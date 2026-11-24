# 代码结构

## 一句话

一个单进程 Python 服务：把 QQ / 微信 / 钉钉 / 学习通 / 企业微信的消息收进来，做成摘要与待办，
再通过网页、推送通道和企业微信机器人送出去。

入口 `main.py`，核心 `DigestService`（`noticehub/service.py`），HTTP 在 `noticehub/webapp.py`。

## 分层

| 目录 | 职责 | 依赖方向 |
|---|---|---|
| `noticehub/domain/` | 领域类型与纯函数：消息、事件、规则、截止时间解析 | 零 I/O |
| `noticehub/ports/` | 端口：时钟、通知器 | 只有协议 |
| `noticehub/application/` | 用例：取数、组装、调度，不读环境变量 | → domain / ports |
| `noticehub/infrastructure/` | 端口实现：SQLite 仓储、时钟、去重投递 | → ports |
| `noticehub/adapters/` | 入站适配：OneBot / 官方机器人 → `MessageEvent` | → domain |
| `noticehub/bootstrap/` | 装配：`.env` → `Settings`，命令行动作 | 最外层 |
| `noticehub/chat/` | 企微对话：人设、记忆、知识库、工具循环 | → domain / wecom.store |
| `noticehub/wecom/` | 企微接入：加解密、长连接、自建应用、存储、编排 | → chat |
| `noticehub/third_party/` | 原样搬运的第三方代码（企微长连接 SDK，MIT） | 只读 |
| `noticehub/web_static/` | 前端：`page.html` + `js/*`，无构建步骤 | — |

根目录那 50 多个 `noticehub/*.py` 是历史平铺层（`push.py`、`summarizer.py`、`bot.py`、`hosting.py` 等），
仍在服役，新代码优先放上面这些分层目录。

## 启动链路

```text
main.py run
  → bootstrap.cli.command_run
    → DigestService
    → run_forever → start()
        _start_bot()          QQ 官方机器人（可选）
        _start_receiver()     OneBot v11 接收器
        _start_wechat_reader()微信本地库只读扫描
        _start_wecom()        企业微信：WeComService + 长连接 + 提醒轮询 + 知识库同步
        _start_attachments()  附件队列
        _start_web()          TaskWebServer（8766）
      → supervisor 线程按 poll_seconds 跑 tick()
```

## 两条主数据流

### A. 群消息 → 摘要 → 推送

```text
OneBot / 微信本地库 / 钉钉 / 学习通
  → adapters（产出 MessageEvent）
  → application.ingest（规则接线）
  → infrastructure.store（messages 表）
  → tick()：summarizer + domain.rules_v2 + domain.ai_policy
  → digests 表
  → infrastructure.notify / push.py（WxPusher、Server 酱、群机器人…）
  → application.schedule 的待办抽取 → tasks 表
```

### B. 企业微信对话与提醒

```text
企业微信用户
  → 长连接 aibot_msg_callback（wecom/longconn.py）
     或 URL 回调 /wecom/ai/callback（wecom/service.py + crypto.py）
  → normalize_ai_bot_event（wecom/models.py）
  → ChatEngine.handle（chat/engine.py）
      命令短路（/tasks、/remind、/persona…）
      否则：记忆检索 + 知识库检索 + 人设 → ChatLLM.chat（工具循环）
  → 回复：aibot_respond_msg / stream

定时：
  tasks.remind_at 到期
  → WeComService.send_due_reminders（30 秒轮询）
  → 长连接 aibot_send_msg
  → 失败回退：自建应用 message/send、群 Webhook
  → 成功后写 remind_sent_at
```

## 数据表

主库 `data/digest.sqlite3`（`infrastructure/sqlite/store.py`）：

```text
messages        原始群消息
digests         摘要（含推送状态）
deliveries      投递去重
tasks           待办（含 remind_at / remind_channels / remind_sent_at / remind_attempts）
inbox           待分类收件箱
group_names     群名缓存
meta            键值元信息
```

企微（`wecom/store.py`，同一个库文件）：

```text
wecom_users / wecom_personas / wecom_sessions / wecom_messages / wecom_memories
kb_documents / kb_chunks / kb_index_meta / kb_chunks_fts
```

## 配置

唯一来源是 `.env`（`bootstrap/settings.py` 解析成 `Settings`）。

- 环境变量前缀 `NOTICEHUB_`，旧前缀 `QQ_DIGEST_` 仍兼容读取。
- 管理页保存配置会写回 `.env` 并把 `settings` 对象上的值同时更新；
  预算类字段（`WECOM_BUDGET_RANGES`）保存即热更新，凭据类字段需要重启。
- 每个配置项的默认值和范围：`.env.example` + `noticehub/config.py`。

## 扩展点

| 想加什么 | 改哪里 |
|---|---|
| 新的消息来源 | `noticehub/adapters/` 加适配器，产出 `MessageEvent`；在 `service._start_*` 挂上 |
| 新的推送通道 | `noticehub/push.py` 加发送函数；`infrastructure/notify.py` 负责去重 |
| 新的聊天命令 | `chat/engine.py` 的 `_command` |
| 新的模型工具 | `chat/engine.py` 的 `TOOLS` 定义 + `_tool` 分发 |
| 新的企微通道 | `wecom/client.py`（发送侧）、`wecom/service.py`（编排） |
| 新的网页接口 | `noticehub/routes.py` 注册 + `webapp.py` 写 `_route_*`；`tests/test_routes.py` 要同步计数 |

## 改代码前的三条硬规矩

1. **路由必须登记**：`routes.py` 是唯一事实来源，`tests/test_routes.py` 会校验覆盖。
2. **用户可见文案过禁词**：`tests/test_ui_copy_terms.py` 扫 `page.html` / `js/*.js` 里含中文的字面量，
   禁止出现 `API`、`token`、`webhook`、`未配置` 这类词；确需使用在该行写 `copy-ok: 理由`。
3. **打包前跑 `tools/syntaxcheck.py`**：它会检查 Python 语法、Powershell 语法和页面内联 JS。

## 常用命令

```powershell
.\.venv\Scripts\python.exe -m unittest tests.test_webapp              # 页面与接口回归
.\.venv\Scripts\python.exe -m unittest tests.test_wecom_bot tests.test_routes
.\.venv\Scripts\python.exe tools\syntaxcheck.py
.\.venv\Scripts\python.exe tools\wecom_probe.py --isolated            # 企微链路自测
powershell -NoProfile -ExecutionPolicy Bypass -File packaging\build.ps1
```
