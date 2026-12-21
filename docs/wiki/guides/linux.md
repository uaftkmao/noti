# Linux 部署

支持 Ubuntu 24.04 / Debian 系发行版的无托盘运行。当前验证目标是网页服务与后台通知服务；桌面托盘及依赖 Windows 的本机集成不在 Linux 支持范围内。

## 安装

安装 Python 3、venv 和 Git：

```bash
sudo apt update
sudo apt install -y git python3 python3-venv python3-pip
```

克隆仓库到一个长期保留的目录，然后运行安装脚本：

```bash
git clone https://github.com/uaftkmao/notice-hub.git ~/notice-hub
cd ~/notice-hub
bash packaging/linux/install.sh
```

当前仓库是私有仓库，克隆需要具备 `uaftkmao/notice-hub` 的读取权限；目前没有公开源码镜像。

脚本会在仓库内创建 `.venv`、安装 `requirements.txt`、仅在 `.env` 不存在时复制 `.env.example`，并将按当前仓库路径填好的 systemd user unit 安装到 `~/.config/systemd/user/notice-hub.service`。现有 `.env` 不会被覆盖。

安装脚本创建新 `.env` 时，会将示例中的 `QQ_DIGEST_WEB_HOST=0.0.0.0` 改为 `127.0.0.1`；已经存在的 `.env` 不改动。未显式配置该变量时，Linux 默认也是 `127.0.0.1`，环境变量仍优先于默认值。然后可在本机浏览器打开 <http://127.0.0.1:8766/>。

如需从局域网访问网页，才将 `QQ_DIGEST_WEB_HOST` 设为 `0.0.0.0`，并配置防火墙及访问令牌。不要把服务端口直接暴露到公网。

## systemd

安装脚本会打印启用命令。也可以手动运行：

```bash
systemctl --user daemon-reload
systemctl --user enable --now notice-hub.service
systemctl --user status notice-hub.service
journalctl --user -u notice-hub.service -f
```

停止或禁用：

```bash
systemctl --user stop notice-hub.service
systemctl --user disable notice-hub.service
```

服务异常退出后由 systemd 按 `Restart=on-failure` 重启。默认文件日志在仓库目录的 `logs/qq-live-digest.log`；systemd 日志可用 `journalctl` 查看。需要在用户注销后仍运行时，可由管理员为该 Linux 用户启用 linger：`sudo loginctl enable-linger "$USER"`。

## 可选：自备 OneBot v11 引擎

SnowLuma 引擎目前只提供 Windows 构建；Linux 上的群务台可以正常跑网页、推送、日历和其他来源，但不负责启动 QQ 引擎。

需要接入 QQ 时，可自行在 Linux 上部署一个兼容 OneBot v11 的实现，向群务台接收器上报事件，并在 `.env` 中启用：

```dotenv
NOTICEHUB_ONEBOT_ENABLED=1
NOTICEHUB_ONEBOT_HOST=127.0.0.1
NOTICEHUB_ONEBOT_PORT=8765
NOTICEHUB_ONEBOT_TOKEN=<与引擎一致的令牌>
NOTICEHUB_SNOWLUMA_API_URL=http://<引擎地址>:3000
NOTICEHUB_SNOWLUMA_API_TOKEN=<同上>
```

接收器监听 `127.0.0.1:8765`，事件 POST 到 `/onebot/event`；群务台通过 `NOTICEHUB_SNOWLUMA_API_URL` 调 `get_group_list` 与历史消息。容器内的 `127.0.0.1` 指向容器本身：跨容器访问时改用 `host.docker.internal` 或宿主机网桥地址，并限制防火墙访问。

## 当前不支持

- 系统托盘及浮球窗口。
- 应用内自动更新。
- 读取本机 Windows 微信、钉钉数据库。
- 学习通浏览器 Cookie 自动读取（Windows DPAPI/CNG）。
