# Windows 11：SnowLuma 引擎接入群务台

> 本文只说明 QQ 接入。群务台把 SnowLuma 当作本机 OneBot v11 运行时：引擎向 `127.0.0.1:8765` 上报事件，群务台通过 `127.0.0.1:3000` 主动调用 OneBot API。

## 1. 它是怎么工作的

SnowLuma 是独立守护进程：它**注入你自己启动并登录的官方 QQ**，再由引擎里的 OneBot 适配器把群消息转出来。因此：

- 群务台不需要、也不会启动或退出你的 QQ；
- 登录发生在 QQ 客户端窗口里，网页上没有二维码；
- 引擎只在 QQ 登录后才开出 OneBot 端口，所以「引擎在跑但接口连不上」在登录前是正常的；
- 建议用小号接收通知，主号登录第三方运行时存在风控风险。

## 2. 安装

安装包自带引擎时，**首次启动群务台会自动把引擎装好**，不需要再单独点安装；页面上仍保留「安装引擎」用于修复或重装。

手动安装时，程序按以下顺序找安装包：

1. `NOTICEHUB_SNOWLUMA_PACKAGE` 指向的本地 zip；
2. 源码树里的 `packaging/snowluma/SnowLuma-win-x64.zip`；
3. 安装目录里 `engine-package/SnowLuma-win-x64.zip`（本机构建会把包放在这里，方便打包版开箱即用）；
4. `NOTICEHUB_SNOWLUMA_DOWNLOAD_URL` 指向的下载地址。

默认安装到 `<数据目录>/engine/snowluma`，可用 `NOTICEHUB_SNOWLUMA_HOME` 改。安装包解压后会校验 `release.json`，并原子替换旧目录；不想用了删除该目录即可卸载。

> SnowLuma 源码可见但**非商用**，二进制不随本项目发行包分发。需要时请自行构建（见项目仓库说明），或把构建产物放到本机后用 `NOTICEHUB_SNOWLUMA_PACKAGE` 指过去。

## 3. 启动与登录

1. 点「启动引擎」。程序会拉起 `launcher.bat`（或直接 `node.exe index.mjs`），并等 WebUI 端口（默认 5099）可连。
2. 点「打开 QQ」，在 QQ 窗口里登录要接入的账号。引擎的 `hookAutoLoad` 会自动注入；登录成功后群务台会显示「QQ 已接入」。
3. 进入「QQ 订阅群」勾选要接收的群并保存。没勾群时群务台是 fail-closed，不会处理任何群消息。

引擎卡住时点「重启引擎」；它会只停掉命令行里带本安装目录的进程，不会误伤同机上其他实例。

## 4. 自动写入的配置

`install()` 之后 `ensure_config()` 会写：

- `config/runtime.json`：`webuiPort`、`webuiHost=127.0.0.1`、`hookAutoLoad=true`；
- `config/onebot.json`：
  - `httpServers`：`noticehub-api`，`127.0.0.1:3000`，`messageFormat=array`，`reportSelfMessage=false`；
  - `httpClients`：`noticehub-report`，上报到 `http://127.0.0.1:8765/onebot/event`；
  - token 与群务台的 `NOTICEHUB_ONEBOT_TOKEN` 一致（`NOTICEHUB_SNOWLUMA_API_TOKEN` 可单独覆盖）。

这些文件由程序维护，一般不用手改。要改端口时同时改群务台的 `NOTICEHUB_SNOWLUMA_API_URL`，否则补采与群列表会走错地址。

## 5. 验证链路

1. `GET /api/engine/status` 应显示 `phase=waiting_qq` 或 `online`；
2. 登录后 `GET /api/engine/groups` 应能列出群；
3. 在测试群发一条普通消息，群务台日志应收到 OneBot v11 事件，并生成待办/摘要；
4. 退出 QQ 再登录，确认 `phase` 能从 `waiting_qq` 回到 `online`。

命令行核对（token 换成自己的）：

```powershell
$token = '替换为 NOTICEHUB_ONEBOT_TOKEN'
Invoke-RestMethod -Method Post `
  -Uri 'http://127.0.0.1:3000/get_group_list' `
  -Headers @{ 'Authorization' = "Bearer $token"; 'Content-Type' = 'application/json' } `
  -Body '{}' | ConvertTo-Json -Depth 5
```

## 6. 开机自启

`install-task.ps1` 只注册群务台本身的登录启动任务（`NoticeHub`），不再注册任何引擎任务：引擎由群务台在「开始托管」或「启动引擎」时启动。任务账户要与登录 QQ 的 Windows 用户一致。

## 7. 风险与边界

- 第三方运行时登录存在账号风控、冻结或限制风险，风险由使用者承担；建议用小号。
- 群务台只读群消息，不发言、不改群设置、不主动加好友。
- 引擎与 QQ 版本需要匹配；升级 QQ 后如果注入失败，先重启引擎，仍失败就更新引擎包。
- 不要把 token、登录态或群成员隐私提交到仓库或发给他人。
