# 小诺 wiki

小诺（Noti，仓库名 notice-hub）把订阅群里的通知整理为本地待办与日历事件。QQ 通过 SnowLuma 引擎接入，也支持 Windows 上的钉钉、微信和学习通来源。消息、任务和附件默认留在运行服务的电脑上。

> 当前维护仓库是私有的 `uaftkmao/notice-hub`，维护基线为 `1.4.0`。Windows 安装包发布在本仓库的 [Releases](https://github.com/uaftkmao/notice-hub/releases)，下载需要有仓库访问权限；安卓 APK 暂未发布。旧维护者的发布链接只保留为历史记录。

## 从这里开始

| 目标 | 文档 |
| --- | --- |
| 安装、构建、升级 | [安装与升级](install.md) |
| 页面和日常操作 | [日常使用](use.md) |
| 报错、日志、手机连接 | [常见问题](faq.md) |
| 结构、调用链、验收 | [架构与开发](architecture.md) |
| 所有 HTTP 路由和命令 | [HTTP 接口与命令行](reference/api.md) |

## 专题

- [配置](config.md)
- [更新展望](outlook.md)
- [Linux 部署](guides/linux.md)
- [SnowLuma 引擎接入](guides/snowluma-setup.md)
- [安卓 App](guides/android-app.md)
- [接入大模型 API](guides/api-integration.md)
- [WorkBuddy 登录](guides/workbuddy-llm.md)
- [引擎状态契约](reference/api-engine-status.md)
- [微信本地库与多密钥](development/wechat-localdb.md)
- [发公告](development/announcements.md)
- [界面规范](development/ui-taste.md)
- [更新日志](changelog.md)

## 能力边界

- 只处理用户明确订阅的群，不发言、不加好友、不改群设置。
- QQ 使用第三方 SnowLuma 运行时，账号可能触发平台风控，建议使用小号。
- 微信本机数据库读取需要从进程内存取得密钥，也存在平台风控风险，默认关闭。
- 电脑关闭时不能实时接收；历史补采能力取决于具体来源。
- 配置通知渠道后，对应内容会发给用户选择的服务商。
- Linux 能运行核心服务，但没有 Windows 托盘和 Windows 本机来源；macOS 尚未适配。

## 数据位置

| 内容 | 默认位置 |
| --- | --- |
| 消息、任务和状态 | `data/digest.sqlite3` |
| 附件 | `data/attachments/` |
| 数据库快照 | `data/snapshots/` |
| 配置 | `.env` |
| 日志 | `logs/` |

备份至少包含 `.env` 和整个 `data/`。完整安全与发布边界见 [架构与开发](architecture.md)。

## 许可

MIT License，按“原样”提供且不附带担保。历史版权归属以根目录 [LICENSE](../../LICENSE) 为准。
