# 安装与升级

本文以 `uaftkmao/notice-hub` 当前状态为准。

> 当前仓库是私有仓库，Windows 压缩包发布在本仓库的 [Releases](https://github.com/uaftkmao/notice-hub/releases) 页面，下载需要有仓库访问权限。安卓 APK 暂未发布；旧维护者的 Release 和仓库镜像不是当前下载源。

## Windows：下载安装包

1. 打开 [Releases](https://github.com/uaftkmao/notice-hub/releases)，选择最新版本。
2. 下载 `QQ-Notice-Hub.zip`。
3. 退出群务台，把压缩包内容解压覆盖到安装目录。
4. 启动 `QQ-Notice-Hub.exe`。

升级同样覆盖安装目录即可；`data\` 与 `.env` 不会被覆盖。当前包没有代码签名，SmartScreen 可能提示「Windows 已保护你的电脑」，需要点「更多信息 → 仍要运行」。

## Windows：从源码运行

前置条件：Windows 10/11、Python 3.12+、Git，以及仓库读取权限。

```powershell
git clone https://github.com/uaftkmao/notice-hub.git
cd notice-hub
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install --upgrade pip
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
Copy-Item .env.example .env
.\.venv\Scripts\python.exe main.py doctor
.\.venv\Scripts\python.exe main.py run
```

网页默认监听 <http://127.0.0.1:8766/>。第一次使用按页面向导安装或连接 NapCat、扫码登录并选择订阅群。

需要开机自启时，以普通 PowerShell 运行：

```powershell
.\install-task.ps1
```

脚本注册 `NoticeHub` 主任务和 `NapCat-QQ-Watchdog` 看门狗。看门狗每 5 分钟检查一次：服务意外退出时会重新拉起；如果你从托盘菜单主动选择「退出」，它会记录人工退出标记，不会把你拉起来。注册看门狗需要管理员权限，权限不足时脚本会给出明确提示。

移除计划任务运行 `uninstall-task.ps1`。不要用管理员权限直接运行服务主进程；需要防火墙放行时由托盘按请求单独提权。

## Linux（Ubuntu / Debian）

```bash
git clone https://github.com/uaftkmao/notice-hub.git ~/notice-hub
cd ~/notice-hub
bash packaging/linux/install.sh
```

安装脚本创建 Python 虚拟环境和用户级 systemd 服务。Linux 需要自行部署 NapCat，没有 Windows 托盘，也不能读取 Windows 上的微信、钉钉数据库或自动取得学习通 Cookie。完整说明见 [Linux 部署](guides/linux.md)。

## Windows 打包

仓库保留 PyInstaller 出货链，维护者用它生成 Releases 里的 `QQ-Notice-Hub.zip`：

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt pyinstaller
powershell -NoProfile -ExecutionPolicy Bypass -File packaging\build.ps1
```

构建后必须运行托盘冒烟和完整 CI。发布到 Releases 前还要核对 zip 顶层结构、SHA-256 和覆盖安装后的启动结果。

## 安卓 App

当前 Releases 没有附带安卓 APK。需要时从 `android/` 源码构建，步骤和配对边界见 [安卓 App](guides/android-app.md)。手机 App 只是电脑端服务的外壳，电脑端仍需保持运行。

## 升级

### 推荐：下载新版压缩包覆盖

从 [Releases](https://github.com/uaftkmao/notice-hub/releases) 下载最新 `QQ-Notice-Hub.zip`，退出群务台后解压覆盖安装目录。`data\` 与 `.env` 会保留，不需要重新配置。

### 从源码更新

先备份 `.env` 与 `data/`，确认工作区没有未提交改动，再更新代码并重装依赖：

```powershell
git pull --ff-only
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe main.py doctor
```

随后重启服务。数据迁移由程序启动流程处理；不要删除 `data/` 或覆盖 `.env`。

### 应用内更新的现状

检查、下载、签名校验、SHA-256 校验和回滚代码仍在，但当前仓库私有，应用内检查更新无法匿名读取 Release；同时 `release/update-manifest.json` 也还没有当前版本的签名条目。界面出现“检查更新失败”不是本机安装损坏，手动下载 Release 覆盖即可。要恢复应用内更新，至少要同时满足：

1. 当前维护者控制的公开 Release 或镜像可匿名访问；
2. 用当前维护者私钥生成有效签名清单；
3. 清单中的资产 URL、大小和 SHA-256 与实际产物一致；
4. 发布门禁与完整 CI 全绿。

`release/update-manifest.json` 中的旧地址和签名是历史发布记录，不能只替换 URL；否则签名会失效。

## 数据与日志

| 内容 | 默认位置 |
| --- | --- |
| 配置 | `.env` |
| SQLite 数据库 | `data/digest.sqlite3` |
| 附件 | `data/attachments/` |
| 每日快照 | `data/snapshots/` |
| 日志 | `logs/` |

备份至少包含 `.env` 和整个 `data/`。日志用于排错，但可能包含本机路径或群信息，提交前先脱敏。

## 平台差异

| 能力 | Windows | Linux |
| --- | --- | --- |
| 网页、推送、日历 | ✅ | ✅ |
| NapCat 接入 | ✅ 网页辅助 | ✅ 自行部署 |
| 托盘与计划任务 | ✅ | ❌ |
| 微信/钉钉本机数据库 | ✅ | ❌ |
| 应用内自动更新 | 需公开可访问的 Release + 签名清单 | ❌ |

macOS 尚未适配；`packaging/macos/` 只是未验证的保留脚本。
