# 企业微信机器人

## 配置

```dotenv
# 主通道：企业微信智能机器人（管理工具 → 智能机器人 → API 模式）
NOTICEHUB_WECOM_AI_ENABLED=1
NOTICEHUB_WECOM_AI_TOKEN=随机获取的 Token
NOTICEHUB_WECOM_AI_AES_KEY=随机获取的 EncodingAESKey
NOTICEHUB_WECOM_AI_BOT_NAME=小助手
NOTICEHUB_WECOM_WAKE_WORDS=小助手,群务通

# 主动提醒兜底：自建应用（私聊）
NOTICEHUB_WECOM_CORP_ID=
NOTICEHUB_WECOM_AGENT_ID=
NOTICEHUB_WECOM_SECRET=

# 群提醒兜底：企业微信群机器人 Webhook
NOTICEHUB_WECOM_WEBHOOK_URL=

# 可选访问控制
NOTICEHUB_WECOM_ALLOWED_USERS=
NOTICEHUB_WECOM_ALLOWED_GROUPS=

# 本地轻量嵌入（不增加第二个云端 API Key）
NOTICEHUB_WECOM_EMBEDDING_MODEL=BAAI/bge-small-zh-v1.5
```

## 两种接入方式

企业微信智能机器人创建时「API 配置」里能选两种连接方式，本项目都支持：

| 方式 | 需要什么 | 配置项 |
|---|---|---|
| **使用长连接**（推荐） | Bot ID + Secret，**不需要公网** | `NOTICEHUB_WECOM_BOT_ID` / `NOTICEHUB_WECOM_BOT_SECRET` |
| 使用回调 | Token + EncodingAESKey + 公网 HTTPS 域名 | `NOTICEHUB_WECOM_AI_TOKEN` / `NOTICEHUB_WECOM_AI_AES_KEY` |

`NOTICEHUB_WECOM_MODE`：`auto`（默认，填了 Bot ID 就走长连接）/ `longconn` / `callback`。

长连接走 `wss://openws.work.weixin.qq.com`，客户端主动连出去，30 秒心跳，断线指数退避重连。
认证失败（853000）通常是 Secret 抄错或已重置：去机器人详情页重新点「获取」生成一个再填。

## 回调地址

管理页会显示：

```text
https://<你的公网地址>/wecom/ai/callback
```

该地址复用现有 Web 端口和 Tailscale Funnel，不需要额外开 6195/6198。

## 使用

- 私聊：直接发消息。
- 群聊：@机器人，或消息以“小助手 / 群务通”开头。
- 命令：`/notices`（最近通知汇总）、`/must`（只看必看）、`/optional`（只看可选参加）、`/info`（只看了解知悉）、`/tasks`、`/remind 明天下午3点交材料`、`/persona ...`、`/memory`、`/forget`、`/privacy on|off`、`/new`。
- 工具：`get_notices` 按分桶查询最近通知，`search_notices` 按关键词搜索通知的对象、截止时间、要求与原文；模型也会收到最近 3 条必看通知作为上下文。
- 上传知识库：网页“企业微信机器人 → 知识库”粘贴内容；后续可接聊天文件上传。
- 通知/待办索引：点“同步通知/待办”，或服务每 6 小时自动增量同步；新版优先把规则 v3 的结构化事件（按必看 / 可选参加 / 了解知悉分类）写入知识库，旧库没有结构化事件时退回索引原始消息。

## 当前实现边界

- 主通道按企业微信智能机器人 JSON 回调实现；自建应用只做主动提醒兜底。
- 群聊未 @ 不回复；群聊读取发言人私有记忆/知识库默认开启，可用 `/privacy off` 关闭。
- 嵌入模型首次使用会下载到 `data/models/`（可用 `FASTEMBED_CACHE_PATH` 或手动放置目录离线部署）；不可用时自动降级 FTS5 关键词检索。
- 智能机器人文件/图片消息暂只解析文本；图片 OCR 仍走现有附件解析链。
- 企微回调采用同步处理；若模型耗时超过企微超时，生产环境应改为队列 + 流式轮询。

## 本地实测（不需要企微后台、不需要公网）

`tools/wecom_probe.py` 会自己造加密回调，把「验签 → 解密 → 引擎 → 加密回复」整条链路跑一遍。

### 1. 只测逻辑链（最快，不启动服务）

```powershell
cd E:\codex-project\1-afternoon-gpt\notice-hub
.\.venv\Scripts\python.exe tools\wecom_probe.py --isolated
```

`--isolated` 用临时数据库，不碰 `data/digest.sqlite3`。没配 Token/AESKey 时会自动生成一对临时值。

覆盖场景：GET 验签、私聊 `/help`、`/tasks`、建提醒、自然语言、群聊 @、群聊不 @（应沉默）、错误签名（应 400）、知识库上传+检索。

### 2. 测真实 HTTP 路由（自己起临时服务）

```powershell
.\.venv\Scripts\python.exe tools\wecom_probe.py --serve --isolated
```

临时监听一个随机端口，用真实 HTTP 请求打 `/wecom/ai/callback`，验证免鉴权路由、请求体读取、响应加密。跑完自动关服务。

### 3. 测已经在跑的服务

```powershell
# 服务端 .env 必须已配置同一对 Token / AESKey
.\.venv\Scripts\python.exe tools\wecom_probe.py --http --port 8766 `
  --token "你的Token" --aes-key "你的43位EncodingAESKey"
```

### 4. 指定一句话测模型

```powershell
.\.venv\Scripts\python.exe tools\wecom_probe.py --text "我明天有什么待办"
```

模型配好时会真的走一次 DeepSeek；没配会返回兜底提示，对应场景仍算通过。

### 退出码

`0` 全部通过，`1` 有场景失败（失败行会打印原因），`2` 参数冲突/HTTP 模式缺密钥，`3` 临时服务端口起不来。

## 真实企微联调

1. 企业微信管理后台 → 应用管理 → 智能机器人 → API 模式，拿到 `Token` 和 `EncodingAESKey`。
2. 写进 `.env`（或在管理页「企业微信机器人」里填并保存）：

```dotenv
NOTICEHUB_WECOM_AI_ENABLED=1
NOTICEHUB_WECOM_AI_TOKEN=...
NOTICEHUB_WECOM_AI_AES_KEY=...
```

3. 重启服务，管理页看「状态」：智能机器人应为已配置。
4. 回调地址填 `https://<Tailscale Funnel 域名>/wecom/ai/callback`，在企业微信里点保存；GET 验签由服务直接回 `echostr`。
5. 验收顺序：私聊发「你好」→ 群聊 @机器人 发「/tasks」→ 群聊不 @ 看是否沉默 → 发「提醒我明天下午3点交材料」→ 看 `/api/wecom/status` 和 `tasks.remind_at`。

### 主动提醒（兜底通道）

智能机器人只能被动回复，主动提醒必须配自建应用：

```dotenv
NOTICEHUB_WECOM_CORP_ID=企业ID
NOTICEHUB_WECOM_AGENT_ID=应用AgentId
NOTICEHUB_WECOM_SECRET=应用Secret
NOTICEHUB_WECOM_WEBHOOK_URL=群机器人 Webhook（群提醒用）
```

自建应用需要把用户加入应用可见范围，否则 `message/send` 返回 81013。
