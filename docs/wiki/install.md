# 安装与升级

本文以 `uaftkmao/noti` 当前状态为准。

> Windows 压缩包发布在本仓库的 [Releases](https://github.com/uaftkmao/noti/releases) 页面，可直接下载。安卓 APK 暂未发布。

## Windows：下载安装包

1. 打开 [Releases](https://github.com/uaftkmao/noti/releases)，选择最新版本。
2. 下载 `Noti.zip`。
3. 退出小诺，把压缩包内容解压覆盖到安装目录。
4. 启动 `Noti.exe`。

升级同样覆盖安装目录即可；`data\` 与 `.env` 不会被覆盖。当前包没有代码签名，SmartScreen 可能提示「Windows 已保护你的电脑」，需要点「更多信息 → 仍要运行」。

## Windows：从源码运行

前置条件：Windows 10/11、Python 3.12+、Git。

```powershell
git clone https://github.com/uaftkmao/noti.git noti
cd noti
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install --upgrade pip
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
Copy-Item .env.example .env
.\.venv\Scripts\python.exe main.py doctor
.\.venv\Scripts\python.exe main.py run
```

网页默认监听 <http://127.0.0.1:8766/>。首次启动会自动安装随程序附带的 QQ 引擎；然后打开 QQ 登录、在设置里选择订阅群即可。

需要开机自启时，以普通 PowerShell 运行：

```powershell
.\install-task.ps1
```

脚本只注册 `Noti` 主任务，不会再注册任何引擎任务：引擎由小诺在「开始托管 / 启动引擎」时启动。如果你从托盘菜单主动选择「退出」，它会记录人工退出标记，不会被自动拉起。

移除计划任务运行 `uninstall-task.ps1`。不要用管理员权限直接运行服务主进程；需要防火墙放行时由托盘按请求单独提权。

## Linux（Ubuntu / Debian）

```bash
git clone https://github.com/uaftkmao/noti.git ~/noti
cd ~/noti
bash packaging/linux/install.sh
```

安装脚本创建 Python 虚拟环境和用户级 systemd 服务。Linux 需要自行部署 QQ 引擎，没有 Windows 托盘，也不能读取 Windows 上的微信、钉钉数据库或自动取得学习通 Cookie。完整说明见 [Linux 部署](guides/linux.md)。

## Windows 打包

仓库保留 PyInstaller 出货链，维护者用它生成 Releases 里的 `Noti.zip`：

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt pyinstaller
powershell -NoProfile -ExecutionPolicy Bypass -File packaging\build.ps1
```

构建后必须运行托盘冒烟和完整 CI。发布到 Releases 前还要核对 zip 顶层结构、SHA-256 和覆盖安装后的启动结果。改过 wiki 页面后，运行 [架构与开发](architecture.md) 里「同步 GitHub Wiki」一节的 `tools\wiki_sync.ps1`；脚本会复用 `nh-tmp\gh-wiki` 缓存，无变化时跳过推送。

## 安卓 App

当前 Releases 没有附带安卓 APK。需要时从 `android/` 源码构建，步骤和配对边界见 [安卓 App](guides/android-app.md)。手机 App 只是电脑端服务的外壳，电脑端仍需保持运行。

## 升级

### 推荐：下载新版压缩包覆盖

从 [Releases](https://github.com/uaftkmao/noti/releases) 下载最新 `Noti.zip`，退出小诺后解压覆盖安装目录。`data\` 与 `.env` 会保留，不需要重新配置。

### 从源码更新

先备份 `.env` 与 `data/`，确认工作区没有未提交改动，再更新代码并重装依赖：

```powershell
git pull --ff-only
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe main.py doctor
```

随后重启服务。数据迁移由程序启动流程处理；不要删除 `data/` 或覆盖 `.env`。

### 应用内更新的现状

仓库已公开，应用内检查更新可以匿名读取 Releases；但 `release/update-manifest.json` 目前只保留历史版本的已签名条目，还没有当前版本的签名清单，因此应用内自动更新暂时不会安装新版。手动下载 Releases 里的 `Noti.zip` 覆盖即可，这不是本机安装损坏。

要恢复应用内自动更新，需要同时满足：

1. 公开的 Release 或镜像可匿名访问；
2. 用发布私钥生成包含当前版本的有效签名清单；
3. 清单中的资产 URL、大小和 SHA-256 与实际产物一致；
4. 发布门禁与完整 CI 全部通过。

`release/update-manifest.json` 中的历史地址和签名是旧版本发布记录，不能只替换 URL，否则签名会失效。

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
| QQ 引擎接入 | ✅ 网页一键安装 | ✅ 自行部署 |
| 托盘与计划任务 | ✅ | ❌ |
| 微信/钉钉本机数据库 | ✅ | ❌ |
| 应用内自动更新 | 需有效签名清单 | ❌ |

macOS 尚未适配；`packaging/macos/` 只是未验证的保留脚本。
