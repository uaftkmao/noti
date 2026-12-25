<div align="center">
  <img src="assets/icon-256.png" alt="Noti 图标" width="96" height="96">

  # 小诺 Noti

  **把群里的通知，自动变成待办和日历。**

  QQ 群、钉钉、微信群和学习通里的作业、考试、报名与截止时间，会被整理到本地待办台，并可订阅到手机日历。

  [![License: MIT](https://img.shields.io/badge/License-MIT-3A6FE0.svg)](LICENSE)
  [![Python 3.12+](https://img.shields.io/badge/Python-3.12%2B-3A6FE0.svg)](https://www.python.org/)
  [![Platform](https://img.shields.io/badge/Platform-Windows%20%2F%20Linux-3A6FE0.svg)](#平台支持)
  [![Tests](https://github.com/uaftkmao/noti/actions/workflows/tests.yml/badge.svg)](https://github.com/uaftkmao/noti/actions/workflows/tests.yml)

  [安装与升级](docs/wiki/install.md) · [日常使用](docs/wiki/use.md) · [更新日志](docs/wiki/changelog.md) · [Releases](https://github.com/uaftkmao/noti/releases) · [HTTP API](docs/wiki/reference/api.md) · [架构](docs/ARCHITECTURE.md)

  ![小诺 Noti 界面预览](docs/screenshots/banner.png)
</div>

## 简介

小诺（Noti）是一款本地优先的群通知整理工具。它读取你明确订阅的群消息，把里面值得处理的作业、考试、报名、会议和截止时间提取出来，整理成待办和日历事件，并在需要时通过你配置的通知渠道提醒你。

程序默认运行在你自己的电脑上：消息、待办和附件保存在本机 SQLite 数据库，只有你主动配置的大模型或推送服务会收到相关内容。

当前版本：`1.4.0`。Windows 安装包与版本说明见 [Releases](https://github.com/uaftkmao/noti/releases)。

## 主要功能

- **多来源接入**：QQ（SnowLuma / OneBot v11）、钉钉、微信本机消息库、学习通。
- **通知整理**：按群成员白名单处理消息，用内置规则或可选的大模型识别通知，抽取主题、要做的事、截止时间、地点与需带材料，并把同一件事的多条消息合并为一个事件。
- **待办与日历**：按今天、本周、以后、已完成整理待办，支持置顶、稍后提醒、手动完成和 `.ics` 日历订阅。
- **通知渠道**：企业微信机器人、微信推送（WxPusher / Server 酱 / PushPlus）、钉钉 / 飞书 / 自定义 Webhook。
- **企业微信智能机器人**：支持长连接接入，私聊与群聊 @ 对话，逐用户人设、私有 / 群双轨记忆、本地知识库和待办主动提醒，不需要公网回调地址。
- **本地优先**：数据保存在本机，页面使用访问令牌换取 HttpOnly 会话 Cookie；更新包校验签名清单与 SHA-256。

## 界面预览

| 待办与今日概览 | 收件箱 |
| --- | --- |
| ![待办与今日概览](docs/screenshots/desktop-tasks.png) | ![收件箱](docs/screenshots/desktop-inbox.png) |

| 设置 | 深色界面 |
| --- | --- |
| ![设置](docs/screenshots/desktop-settings.png) | ![深色界面](docs/screenshots/desktop-dark.png) |

| 手机端待办 | 手机端收件箱 |
| --- | --- |
| ![手机端待办](docs/screenshots/mobile-tasks.png) | ![手机端收件箱](docs/screenshots/mobile-inbox.png) |

## 安装

### Windows 安装包

1. 打开 [Releases](https://github.com/uaftkmao/noti/releases)，选择最新版本。
2. 下载 `Noti.zip`。
3. 退出小诺，把压缩包内容解压覆盖到安装目录。
4. 启动 `Noti.exe`。

升级时覆盖安装目录即可，`data\`、`.env` 和日志不会被覆盖；订阅群、待办、密钥与推送配置都会保留。当前安装包没有代码签名，SmartScreen 可能提示「Windows 已保护你的电脑」，选择「更多信息 → 仍要运行」即可。

### Windows 源码运行

前置条件：Windows 10/11、Python 3.12+、Git。

```powershell
git clone https://github.com/uaftkmao/noti.git noti
cd noti
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
Copy-Item .env.example .env
.\.venv\Scripts\python.exe main.py doctor
.\.venv\Scripts\python.exe main.py run
```

默认网页地址是 <http://127.0.0.1:8766/>。首次启动会自动安装随程序附带的 QQ 引擎；也可以按网页向导操作。使用第三方运行时存在账号风控风险，请自行评估。

### Linux（Ubuntu / Debian）

```bash
git clone https://github.com/uaftkmao/noti.git ~/noti
cd ~/noti
bash packaging/linux/install.sh
```

Linux 以用户级 systemd 服务运行，需要自行部署兼容的 QQ 引擎，没有 Windows 托盘与本机数据库读取能力。macOS 尚未适配。详见 [Linux 部署](docs/wiki/guides/linux.md)。

### 安卓 App

当前 Releases 未附带安卓 APK；需要时可按 [安卓 App](docs/wiki/guides/android-app.md) 从源码构建。手机 App 是电脑端服务的外壳，电脑端需保持运行。

## 文档

| 内容 | 文档 |
| --- | --- |
| 安装、打包与升级 | [安装与升级](docs/wiki/install.md) |
| 页面功能与日常操作 | [日常使用](docs/wiki/use.md) |
| 配置项参考 | [配置](docs/wiki/config.md) |
| 常见问题与手机连接排查 | [常见问题](docs/wiki/faq.md) |
| 全部 HTTP 路由与命令 | [HTTP 接口与命令行](docs/wiki/reference/api.md) |
| 架构与验收边界 | [架构与开发](docs/wiki/architecture.md) / [ARCHITECTURE.md](docs/ARCHITECTURE.md) |
| 微信本地库与多密钥 | [微信本地库](docs/wiki/development/wechat-localdb.md) |
| QQ 引擎接入 | [SnowLuma 引擎接入](docs/wiki/guides/snowluma-setup.md) |
| 大模型 API 接入 | [接入大模型 API](docs/wiki/guides/api-integration.md) |
| 企业微信机器人 | [企业微信机器人](docs/wecom-bot.md) |
| 版本日志与发布说明 | [更新日志](docs/wiki/changelog.md) / [Releases](https://github.com/uaftkmao/noti/releases) |

## 更新与发布

- **普通用户**：从 [Releases](https://github.com/uaftkmao/noti/releases) 下载最新 `Noti.zip`，退出小诺后解压覆盖安装目录。
- **源码运行**：备份 `.env` 与 `data/` 后执行 `git pull --ff-only`，重装依赖并重启。
- **应用内更新**：更新器支持签名清单、受信下载域名、SHA-256 校验和回滚。仓库已公开，可匿名读取 Releases；但 `release/update-manifest.json` 仍是历史版本的已签名清单，尚无当前版本的签名条目，因此目前以手动下载 Release 为准。
- **GitHub Wiki 镜像**：改过 `docs/wiki/` 后运行 `powershell -NoProfile -ExecutionPolicy Bypass -File tools\wiki_sync.ps1`。首次开启 Wiki、创建首页和凭据要求见 [架构与开发](docs/wiki/architecture.md) 的「同步 GitHub Wiki」。

完整步骤与发布门禁见 [安装与升级](docs/wiki/install.md) 和 [架构与开发](docs/wiki/architecture.md)。

## 平台支持

| 能力 | Windows | Linux |
| --- | --- | --- |
| 网页界面 / 推送 / 日历 | ✅ | ✅ |
| QQ（SnowLuma） | ✅ 网页一键安装 | ✅ 自行部署 |
| Windows 托盘与计划任务 | ✅ | ❌ |
| 微信 / 钉钉本机数据库 | ✅ | ❌ |
| 学习通 Cookie 自动读取 | ✅ | ❌，需手动配置 |
| 应用内自动更新 | 需有效签名清单 | ❌ |

## 数据与安全

- 主数据库：`data/digest.sqlite3`
- 附件：`data/attachments/`
- 每日快照：`data/snapshots/`
- 配置：`.env`
- 日志：`logs/`

页面使用访问令牌换取 HttpOnly 会话 Cookie。只处理你明确订阅的群；白名单外的消息不解析、不入库。提交问题或截图前，请隐藏 QQ 号、群号、域名、本机路径和消息内容，不要提交 `.env`、日志、数据库或访问令牌。

## 开发与测试

```powershell
.\.venv\Scripts\python.exe main.py doctor
.\.venv\Scripts\python.exe -m unittest tests.test_main tests.test_receiver tests.test_service tests.test_store tests.test_webapp -v
.\packaging\build.ps1
```

更多结构、路由与发布说明见 [架构](docs/ARCHITECTURE.md) 和 [wiki](docs/wiki/README.md)。

## 贡献与反馈

欢迎提交问题和建议：<https://github.com/uaftkmao/noti/issues>。提交前请先脱敏，不要附带任何凭据、数据库文件或包含个人信息的日志。

## License

[MIT License](LICENSE)

---

## English

**Noti** turns selected group notifications into local tasks and calendar events. It supports QQ via SnowLuma (OneBot v11), DingTalk, WeChat and Chaoxing, while keeping its SQLite data on your own machine by default.

The current version is `1.4.0`. Windows packages are published on the repository's [Releases](https://github.com/uaftkmao/noti/releases) page. Extracting a new `Noti.zip` over the install directory keeps `data\` and `.env`.

See [installation](docs/wiki/install.md), [daily use](docs/wiki/use.md), [API reference](docs/wiki/reference/api.md), and [architecture](docs/ARCHITECTURE.md). Licensed under the [MIT License](LICENSE).
