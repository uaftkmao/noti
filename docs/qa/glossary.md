# 术语表：一个产品，对外叫小诺

以后所有人（人、Bot、AI）写文档、提 issue、发公告、改代码前，先看这张表。

## 一、名字怎么用

| 场景 | 用什么 | 例子 |
|------|--------|------|
| 面向用户的中文文案 | 小诺（英文名 Noti） | 页面标题、公告、文档正文、通知 |
| 仓库 / GitHub 项目 / 发行包文件名 | notice-hub | `uaftkmao/notice-hub`、`QQ-Notice-Hub.zip` |
| Python 包 / 代码模块 | `noticehub` | `noticehub.webapp` |
| 启动器 / 桌面快捷方式名 | `QQ-Notice-Hub` | `QQ-Notice-Hub.exe`、`notice-hub.lnk` |
| 后台服务进程 / 主程序 | `noticehub` | `noticehub.exe`、`run.ps1` |
| 计划任务 | `NoticeHub` | `install-task.ps1` 注册的 `NoticeHub` 任务 |
| 日志文件 | `noticehub.log` / `launcher.log` | `logs\noticehub.log`、`logs\launcher.log` |

## 二、三条硬规则

1. **命令、路径、URL、发行包名一律跟现实一致**，不为了「统一」去改。改了就是 bug：用户复制粘贴执行会失败，自动更新会找不到包。
2. **新写的对外文案一律用「小诺」**，不再出现「群务台」「notice-hub 支持…」这种把旧名或仓库名当产品名的句子。
3. **历史兼容字面量不要顺手改**。例如 ICS 事件 UID 后缀 `@qq-live-digest`、旧版布局目录 `qq-live-digest\`、旧计划任务 `QQ-Live-Digest` 的清理逻辑。这些是升级兼容和既有日历事件识别用的，要改必须单独一次改动并带迁移与回归测试。

## 三、改名前自查

先跑：

```text
grep -rn "群务台\|qq-live-digest\|QQ-Live-Digest" noticehub packaging tools scripts docs/wiki README.md
```

然后逐条判断属于哪一类：

- **仓库名（保留）**：GitHub URL、`git clone` 地址、badge、`QQ-Notice-Hub.zip` / `QQ-Notice-Hub.exe` / `notice-hub-android-*.apk`、示例目录路径、代码路径里的包名。
- **产品名（改小诺）**：句子里在讲「这个软件能干什么」，例如「小诺只连接 OneBot」「直接用小诺页面点」。
- **历史兼容字面量（保留）**：OneBot 实例名 `qq-notice-hub`、旧任务 `QQ-Live-Digest` 的清理、旧目录 `qq-live-digest` 的兼容分支、ICS UID 后缀 `@qq-live-digest`、历史更新日志与归档文档。
- **过时文档（改）**：当前用户文档、工具脚本里仍把进程/日志/路径写成 `qq-live-digest.exe` 或 `qq-live-digest.log` 的地方。

判断不出来的，别猜，先问再改。
