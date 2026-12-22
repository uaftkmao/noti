<div align="center">

# 小诺（Noti）· notice-hub

**把群里的通知，自动变成待办和日历。**

QQ 群、钉钉、微信群和学习通里的作业、考试、报名与截止时间，会被整理到本地待办台，并可订阅到手机日历。

[![License: MIT](https://img.shields.io/badge/License-MIT-12695b.svg)](LICENSE)
[![Python 3.12+](https://img.shields.io/badge/Python-3.12%2B-12695b.svg)](https://www.python.org/)
![Platform](https://img.shields.io/badge/Platform-Windows%20%2F%20Linux-12695b.svg)
[![Tests](https://github.com/uaftkmao/notice-hub/actions/workflows/tests.yml/badge.svg)](https://github.com/uaftkmao/notice-hub/actions/workflows/tests.yml)

[安装与升级](docs/wiki/install.md) · [版本记录](https://github.com/uaftkmao/notice-hub/releases) · [日常使用](docs/wiki/use.md) · [HTTP API](docs/wiki/reference/api.md) · [安卓 App](docs/wiki/guides/android-app.md) · [SnowLuma 引擎接入](docs/wiki/guides/snowluma-setup.md) · [代码结构](docs/ARCHITECTURE.md) · [企业微信机器人](docs/wecom-bot.md)

> 当前版本 `1.4.0`。Windows 安装包在 [Releases](https://github.com/uaftkmao/notice-hub/releases) 下载；仓库是私有仓库，需要有访问权限。升级时覆盖安装目录即可，`data` 与 `.env` 会保留。

</div>

## 能做什么

- 只处理你明确订阅的群；白名单外的消息不解析、不入库。
- 用规则或可选的大模型识别通知，整理为今天、本周、以后、已完成等待办。
- 保留原消息与附件，支持 `.ics` 日历订阅。
- 支持 QQ（SnowLuma / OneBot v11）、钉钉、微信和学习通来源。
- 支持 WxPusher、Server 酱、PushPlus、QQ 机器人和自定义 Webhook。
- 企业微信智能机器人：私聊与群聊 @ 对话，逐用户人设、私有/群双轨记忆、本地知识库、待办主动提醒；长连接接入，不需要公网。
- 数据默认保存在本机 SQLite；只有你主动配置的模型或推送服务会收到相关内容。

## 当前安装方式

### Windows 源码运行

需要 Python 3.12 或更高版本，以及本仓库的读取权限。

```powershell
git clone https://github.com/uaftkmao/notice-hub.git
cd notice-hub
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
Copy-Item .env.example .env
.\.venv\Scripts\python.exe main.py doctor
.\.venv\Scripts\python.exe main.py run
```

默认网页地址是 <http://127.0.0.1:8766/>。QQ 引擎可在网页向导中一键安装；登录发生在你自己的 QQ 客户端里，不提供网页二维码。使用第三方运行时存在账号风控风险，建议使用小号。

### Linux（Ubuntu / Debian）

```bash
git clone https://github.com/uaftkmao/notice-hub.git ~/notice-hub
cd ~/notice-hub
bash packaging/linux/install.sh
```

Linux 以用户级 systemd 服务运行，QQ 引擎需自行部署，没有 Windows 托盘和本机数据库读取能力。详见 [Linux 部署](docs/wiki/guides/linux.md)。macOS 尚未适配。

### Windows 安装包

1. 打开本仓库的 [Releases](https://github.com/uaftkmao/notice-hub/releases) 页面。
2. 找到最新版本，例如 `v1.4.0`。
3. 下载 `QQ-Notice-Hub.zip`。
4. 退出小诺，把压缩包内容解压覆盖到安装目录，再启动 `QQ-Notice-Hub.exe`。

`data\`、`.env` 和日志不会被覆盖；订阅群、待办、密钥与推送配置都会保留。当前没有附带安卓 APK，安卓端请按 [安卓 App](docs/wiki/guides/android-app.md) 从源码构建。

## 版本与更新

### 怎么看版本迭代

| 想看什么 | 去哪里 |
| --- | --- |
| 每个版本的说明和安装包 | [Releases](https://github.com/uaftkmao/notice-hub/releases) |
| 代码快照 / 历史节点 | [Tags](https://github.com/uaftkmao/notice-hub/tags) |
| 中文逐条变更 | [更新日志](docs/wiki/changelog.md) |
| 当前运行版本 | 设置 → 关于与支持 / 运行信息；或看 `noticehub/version.py` |
| 代码级提交记录 | 仓库的 Commits 页面，或本地 `git log --oneline` |

### 推荐升级方式

- **普通用户**：到 Releases 下载最新 `QQ-Notice-Hub.zip`，解压覆盖安装目录。
- **从源码运行**：`git pull` 后重新安装依赖并重启。
- **应用内自动更新**：需要仓库可公开访问并配置签名更新清单；私有仓库默认不可用，当前以手动下载 Release 为准。

## 平台边界

| 能力 | Windows 源码 | Linux 源码 |
| --- | --- | --- |
| 网页界面 / 推送 / 日历 | ✅ | ✅ |
| QQ（SnowLuma） | ✅ 网页一键安装 | ✅ 自行部署 |
| Windows 托盘 | ✅ | ❌ |
| 微信 / 钉钉本机数据库 | ✅ | ❌ |
| 学习通 Cookie 自动读取 | ✅ | ❌，需手动配置 |
| 应用内自动更新 | 需配置可访问的更新源（私有仓库默认不可用） | ❌ |

## 数据与安全

- 主数据库：`data/digest.sqlite3`
- 附件：`data/attachments/`
- 每日快照：`data/snapshots/`
- 配置：`.env`
- 日志：`logs/`

页面使用访问令牌换取 HttpOnly 会话 Cookie。更新机制要求签名清单、受信下载域名和 SHA-256 校验；但当前没有公开可用的发布源，因此不会把历史清单或不存在的镜像冒充成可用更新。

提交问题或截图前，请隐藏 QQ 号、群号、域名、本机路径和消息内容；不要提交 `.env`、日志、数据库或 Token。

## 开发与验证

```powershell
.\.venv\Scripts\python.exe main.py doctor
.\.venv\Scripts\python.exe -m unittest tests.test_main tests.test_receiver tests.test_service tests.test_store tests.test_webapp -v
.\packaging\build.ps1
```

微信本地库多密钥、分片路径和本地部署步骤见 [微信本地库与多密钥](docs/wiki/development/wechat-localdb.md)。测试约束、架构、路由和发布边界见 [架构与开发](docs/wiki/architecture.md)。变更记录见 [更新日志](docs/wiki/changelog.md)。

## License

MIT License。历史作者归属以 [LICENSE](LICENSE) 为准；仓库身份迁移不会改写许可证中的既有版权声明。

---

## English

notice-hub turns selected group notifications into local tasks and calendar events. It supports QQ via SnowLuma (OneBot v11), DingTalk, WeChat and Chaoxing, while keeping its SQLite data on the host by default.

The current version is `1.4.0`. Windows packages are published on the repository's Releases page. This repository is private, so downloads require access. Upgrading by extracting the new package over the install directory keeps `data` and `.env`. Historical release URLs from previous maintainers are provenance only, not current download sources.

See [installation](docs/wiki/install.md), [daily use](docs/wiki/use.md), [API reference](docs/wiki/reference/api.md), and [architecture](docs/wiki/architecture.md).
