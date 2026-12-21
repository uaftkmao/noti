# SnowLuma 引擎迁移台账

建立：2026-12-10
项目：`E:\codex-project\1-afternoon-gpt\notice-hub`
目标：QQ 接入引擎 NapCat → SnowLuma，用户体验保持「打开群务台 → 打开 QQ 登录 → 自动接入」。

## 一、已确认的决策

| 事项 | 结论 | 确认时间 |
| --- | --- | --- |
| 安装包来源 | 本机构建 SnowLuma win-x64 包，装到 E 盘；用户不需要单独安装 | 2026-12-10 |
| 旧引擎 | 完全替换，删除 NapCat 全部代码/测试/文档引用 | 2026-12-10 |
| 登录方式 | SnowLuma 原生：用户自己启动并登录 QQ，`hookAutoLoad` 自动注入 | 2026-12-10 |
| 二维码 | 不再提供网页二维码；改为登录引导 | 2026-12-10 |
| 许可证 | SnowLuma 非商用；二进制不提交仓库、不随发行包分发 | 待执行时遵守 |

## 二、构建环境

| 项 | 值 |
| --- | --- |
| 系统 Node | v24.20.0（不满足 `^24.22.1`） |
| 便携 Node | v24.24.0，`_artifacts/toolchain/node-v24.24.0-win-x64` |
| pnpm | 11.25.0，`_artifacts/toolchain/pnpm` |
| 源码 | `_artifacts/snowluma-src`，commit `f2ea335`（v2.4.2） |
| 构建目标 | `SNOWLUMA_TARGET=win32-x64` |
| 注意 | Git Bash 的 PATH 要用 `/e/...` 形式，`E:/...` 会被冒号截断 |
| 注意 | 仓库 `.npmrc` 有 `engine-strict=true`，必须用便携 Node 跑 pnpm |

## 三、进度

| 阶段 | 状态 | 备注 |
| --- | --- | --- |
| 0. 构建工具链与首个可用包 | 已完成 | 见下方「构建日志」 |
| 1. `snowluma_admin.py` | 已完成 | 安装（本地包/内置包/下载）、配置写入、启动/停止/重启、状态相位、有界读 |
| 2. 配置层迁移 | 已完成 | Settings 字段、settings.py、problems/describe 已改 |
| 3. 服务层迁移 | 已完成 | OneBot 客户端改名；hosting 改为「启动/停止引擎」，绝不动用户 QQ |
| 4. 路由与前端 | 已完成 | `/api/engine/*` 全套；QQ 卡改为安装→启动→打开 QQ→重启；无网页二维码 |
| 5. 删除 NapCat | 已完成 | `napcat_admin.py`、路由、配置字段、前端、e2e/测试引用全部移除 |
| 6. 测试两轮全绿 | 已完成 | 指定 31 个模块 972 项，连跑两次均 `OK`、`EXIT=0`（`nh-tmp/accept-C2.log`、`accept-D.log`） |
| 7. 文档与打包 | 已完成 | `build.ps1` 重建通过（2518 个文件，`EXIT=0`）；引擎包只放到 `dist/noticehub/engine-package/`，发行 zip 里没有二进制；冻结版实测安装→启动→停止全通 |
| 8. 实机验收 | 已完成 | 本机 QQ 在线：`phase=online`、群列表 177 个、2 分钟内 104 条真实群消息入库；重启 5 次全部回到 `online`，QQ 进程集合不变 |

## 四、构建日志

- 2026-12-10：下载 Node v24.24.0 便携包并解压；npm 全局安装 pnpm 11.25.0 到本地前缀。
- 2026-12-10：首次 `pnpm install` 用了系统 Node 24.20.0，被 `engine-strict` 拦下；已停止，改用便携 Node 重跑。
- 2026-12-10：`pnpm install --frozen-lockfile` 成功（exit 0）。
- 2026-12-10：`SNOWLUMA_TARGET=win32-x64 pnpm build:all` 成功，`check:release-layout` 通过。
- 2026-12-10：产物 `dist/` 25MB，补入 `node.exe` 后打包为
  `notice-hub/packaging/snowluma/SnowLuma-win-x64.zip`（41MB，73 个条目）。
- 2026-12-10：冒烟通过——解压后启动，WebUI 5099 在 0.5 秒内监听；未登录 QQ 时
  OneBot 3000 不监听（符合雪之设计，`waiting_qq` 判定成立）。
- 2026-12-10：`packaging/build.ps1` 重建完成：2518 个文件打进 `QQ-Notice-Hub.zip`（112MB），
  引擎包复制到 `packaging/dist/noticehub/engine-package/SnowLuma-win-x64.zip`（41MB），
  发行 zip 内确认没有该二进制。
- 2026-12-10：实机验收（本机 QQ 已登录）：`phase=online`；网页与引擎各列出 177 个群；
  2 分钟内 104 条真实群消息入库（`digest.sqlite3`），白名单外的群按 fail-closed 忽略；
  重启 5 次全部回到 `online`，QQ 进程集合始终不变；停止后 `phase=stopped`、3000 端口关闭。
- 2026-12-10：修复重启竞态后重建（2518 个文件，`EXIT=0`）；冻结版从 `stopped` 启动、连续重启两次
  均 `online`，停止正常。
- 2026-12-10：部署到 `E:\QQ-Notice-Hub`（2519 个文件、295.7MB，含 `engine-package`），
  `noticehub.exe` / `QQ-Notice-Hub.exe` / 引擎包与构建产物哈希一致；部署副本 `/api/health` 正常，
  并实测从 `engine-package` 装出 SnowLuma 2.4.2；桌面快捷方式 `notice-hub.lnk` 已创建。
- 2026-12-10：卸载旧版 `C:\Users\24408\Downloads\QQ-Notice-Hub`（571MB）：无运行进程、
  无计划任务、无开机自启；`data`（772 个文件）+ `logs` + `.env*` 先备份到
  `E:\QQ-Notice-Hub-backup-20261210`（777 个文件、314.6MB），再删除旧目录；
  桌面快捷方式已改指 `E:\QQ-Notice-Hub\QQ-Notice-Hub.exe`。
- 2026-12-10：旧数据导入新装：复制 `digest.sqlite3`（3681 条消息、54 个任务）、
  `ai_cache.sqlite3`、`messages.jsonl`、`digests.jsonl`、`wechat-groups.json`、`snapshots`、`models`；
  不复制旧 `napcat/`（109.9MB）与 `hosting.json`/`service.lock` 等运行态文件。
  新 `.env` 保留群白名单、LLM、企微、WxPusher、微信密钥等设置，改掉旧数据/日志绝对路径，
   删掉 NapCat 键，`NOTICEHUB_AUTOSTART` 置 0。以 `--env` 启动实测：7 个群、LLM 与企微长连接正常，
  `/api/health` 与 `/api/inbox` 均 200。

## 五、本轮修掉的真实缺陷

- `webapp._clear_tailscale_cache` 引用了被删掉的 `TAILSCALE_URL_CACHE_KEY` 常量：
  配对/防火墙相关接口会直接 500；已补回三个常量（30 秒缓存口径不变）。
- 引擎安装进度回调字段不一致：`snowluma_admin` 用 `phase/downloaded/total`，
  `_job_progress_detail` 只认 `stage/downloaded_bytes/total_bytes`，界面永远不显示下载进度；
  已兼容两套字段，并加用例锁住。
- `/api/engine/open-qq` 启动后只等进程出现，失败文案已明确「请手动打开 QQ」；
  新增浏览器用例验证成功/失败两条路径。
- 引擎响应原本无界读：已加 64KB 上限 + 读取 deadline（滴流响应不再拖死请求线程）。
- `snowluma_home` 默认值绑在 `RUNTIME_ROOT`，导致自定义/临时数据目录时引擎仍装进仓库 `data/`；
  改为默认 `None`，统一回落到 `<data_dir>/engine/snowluma`。
- `install()` 在 `<data>/engine/` 不存在时直接 rename 会 WinError 3；已补 `target.parent.mkdir`。
- `launch()` 打开 stdout 日志后父进程句柄不关闭，Windows 上删临时目录会 PermissionError；已用 `with` 关闭。
- 托盘退出仍调用已删除的 `restore_qq_on_quit/start_user_qq`，会在退出线程里抛异常；整段删除。
- 更新脚本仍按镜像名 `qq.exe` 结束进程，会误杀用户 QQ；现在只处理本安装目录与 `node.exe` 引擎进程。
- `_engine_doctor_payload` 的 `hint` 恒为空；已按断点给出可执行下一步。
- 托盘启动时 `hosting_status` 直接读 `settings.data_dir` 与引擎状态，任何探测异常都会把启动器带崩；
  现在状态读取失败会返回 `ok=false` + 原因，托管状态文件读不了按空处理。
- 引擎安装包原本只认源码树的 `packaging/snowluma/`，打包版永远找不到；现在也找
  exe 旁边与 `_MEIPASS` 下的 `engine-package/SnowLuma-win-x64.zip`。
- `config_audit` 给用户看的说明里出现「OneBot」术语，已改成「引擎接口地址」。
- `pending.json` 并发替换在 Windows 上 5 次×10ms 退避不够，负载下偶发失败；改成 8 次递增退避。
- `docs/wiki/guides/linux.md` 仍写着 NapCat Docker 与 3001 端口；已改为自备 OneBot v11 实现 + 3000/8765 口径。
- 实机重启暴露竞态：旧引擎的注入子进程晚于父进程退出，`launch()` 把残留进程当成「已在跑」直接失败；
  现在先给最多 5 秒等旧进程退或端口起来，退干净了才重新拉起。
- `stop()` 原来只等 2 秒；实机 20 次重启里出现过一次「没停干净」。现在按 0.3–2.5 秒递增等待，
  仍杀不掉就再杀一轮；退出时的 `fast` 路径用短等待，避免拖慢托盘退出。

## 六、待验证/风险

- SnowLuma 三个仓库均无 Releases/Tags，必须本地构建。
- SnowLuma 注入需要与 QQ 版本匹配；后续在 doctor 中显示 QQ 版本与引擎日志。
- 引擎端口默认 3000/5099；启动前需探测占用。
- WebUI 首次启动会要求 EULA/PRIVACY 同意；群务台不使用 WebUI，不受影响。
- 许可证非商用：`packaging/snowluma/*.zip` 只在本机生成，不提交仓库、不随发行包分发。
