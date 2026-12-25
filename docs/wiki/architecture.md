# 架构与开发

本文描述当前 `main` 的运行结构、边界和验收方法。历史重构记录不再作为现状说明。

## 一、运行全景

```text
QQ/SnowLuma ─┐
微信/钉钉 ├─> adapters ─> application/domain ─> SQLite + attachments
学习通    ─┘                                  │
                                               ├─> Web/API + calendar.ics
                                               └─> push/webhook/LLM (按配置)
```

- `main.py` 是命令行入口，`main.py run` 启动接收、服务和网页能力。
- `noti/adapters/` 对接外部来源和通道。
- `noti/application/` 编排用例，`noti/domain/` 放领域规则。
- `noti/infrastructure/` 管理 SQLite 等基础设施，`noti/ports/` 定义边界。
- `noti/webapp.py` 实现 HTTP 处理；`noti/routes.py` 是集中路由表；`noti/web_static/` 是前端资源。
- `packaging/`、`android/` 和 `tools/` 分别承载桌面出货、安卓外壳与维护脚本。

默认网页端口是 `8766`。SnowLuma OneBot HTTP 默认在本机 `3000`，引擎 WebUI 在 `5099`；以 `.env` 或状态接口实际结果为准。

## 二、核心调用链

### 消息进入

1. 来源适配器读取或接收消息。
2. 订阅白名单先过滤；未订阅的群不进入后续识别。
3. 规则与可选 LLM 判断是否为通知/待办，抽取摘要和截止时间。
4. SQLite 保存消息、任务、投递状态；附件写入 `data/attachments/`。
5. 服务按配置生成推送、网页视图和日历订阅。

### 网页请求

1. `ThreadingHTTPServer` 接收请求。
2. `do_GET` / `do_POST` 通过 `routes.py` 找到处理方法。
3. 非公开接口校验 token 或 HttpOnly 会话 Cookie。
4. 处理方法调用配置、存储、接入或更新模块并返回 JSON/静态资源。

当前路由基线由代码动态计算，不在文档手抄固定数字：

```powershell
.\.venv\Scripts\python.exe -X utf8 -c "import noti.routes as r; print(len(r.GET_ROUTES), len(r.POST_ROUTES), len(r.GET_PATTERN_ROUTES), len(r.POST_PATTERN_ROUTES))"
```

完整接口与返回形状见 [HTTP 接口参考](reference/api.md)。

## 三、POST 重试与幂等

客户端对 POST 请求可发送 `Idempotency-Key`，格式为 8–128 个字母、数字、点、下划线、冒号或短横线。服务按“客户端 IP + 路径 + key”识别同一次逻辑操作：

- 首次请求执行真实副作用；
- 同 key 的并发请求等待首次结果，不并行执行副作用；
- 完成结果在进程内保留 120 秒，重复请求直接重放相同状态码、响应头和响应体；
- 首次执行异常中止时释放 key，让等待者可以接手执行；
- 缓存最多 256 条，进程重启后清空。

客户端必须为每一次新的逻辑操作生成新 key，不能对不同请求体复用同一个 key。这一层解决“服务已执行但响应连接被系统中止”导致的盲重试重复写入；它不替代业务自身的长期幂等约束。

## 四、数据与安全边界

| 数据 | 默认位置 |
| --- | --- |
| SQLite | `data/digest.sqlite3` |
| 附件 | `data/attachments/` |
| 快照 | `data/snapshots/` |
| 配置 | `.env` |
| 日志 | `logs/` |

- 数据默认留在本机；配置 LLM、推送或公网隧道后，相应数据会发送到用户选择的第三方。
- 页面令牌只用于建立会话，交换后使用 HttpOnly Cookie 并从地址栏移除。
- 数据库启动时检查完整性，异常库会隔离后重建；每日快照默认保留 7 份。
- QQ 引擎、微信内存取钥和公网隧道都涉及第三方平台风险，必须由用户明确启用。

## 五、更新与发布边界

更新器实现了签名清单、受信域名、SHA-256、补丁号、安装锁和回滚。仓库已公开，应用内检查更新可以匿名读取 GitHub Releases；但 `release/update-manifest.json` 仍是历史版本的已签名记录，没有当前版本的条目，因此应用内自动安装暂不可用，手动下载 Release 即可。

`release/update-manifest.json` 是旧发布链留下的已签名历史记录。签名覆盖清单内容，不能把其中 URL 单独改成新身份。恢复发布必须重新构建资产、配置当前签名私钥、生成新清单并通过发布门禁。

## 六、配置兼容

配置统一使用 `NOTI_*`，更早的旧变量名仍兼容读取，首次读到会提示迁移。常用设置由网页写回 `.env`；并发、超时和实验开关通常要编辑 `.env` 并重启。

配置字段和生效方式见 [配置](config.md) 与 `.env.example`。

## 七、开发与验收

修改前先沿调用链确认入口、上游调用者、下游依赖和现有测试。修改后至少验证成功路径、失败路径和相邻模块，不能以“服务能启动”代替行为验证。

本项目本地验收规则：

1. 确认没有另一套项目 Python 正在运行；
2. 将 `TEMP` / `TMP` 指向仓库内 `nh-tmp`；
3. 明确列出测试模块运行，不使用本地 `unittest discover`；
4. 同一验收组连续运行两次，两个进程退出码都必须为 0；
5. 页面行为由 HTTP/浏览器测试验证，打包产物还要跑托盘冒烟；
6. 推送 `main` 后等待 GitHub Actions 的 `ci-green` 汇总通过。

示例：

```powershell
$env:TEMP = (Resolve-Path .\nh-tmp)
$env:TMP = $env:TEMP
.\.venv\Scripts\python.exe -m unittest tests.test_main tests.test_receiver tests.test_service tests.test_store tests.test_webapp -v
```

发布前还要运行 `tools/gate.ps1`。在没有公开清单时，只能将 `-SkipManifestCheck` 用于非发布的本地代码门禁；它不能证明发布资产可用。

### 同步 GitHub Wiki

`docs/wiki/` 是源，GitHub Wiki 是镜像。改完并提交 wiki 页面后，在仓库根目录运行：

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File tools\wiki_sync.ps1
# 需要指定 wiki 仓库的提交说明时：
powershell -NoProfile -ExecutionPolicy Bypass -File tools\wiki_sync.ps1 -Message "docs(wiki): 同步小诺文档（<commit>）"
```

脚本会拉取或复用 `nh-tmp\gh-wiki` 缓存，把 `docs/wiki/` 的 Markdown 复制进去：`README.md` 映射为 `Home.md`，指向 `README.md` 的链接改成 `Home`。没有变化时输出「wiki 没有变化，无需推送」，有变化就提交并推到 `https://github.com/uaftkmao/noti.wiki.git`。本机需要已有 `gh auth login` 登录且账号有仓库写权限；装了 GitHub CLI 时脚本会用 `gh auth git-credential` 取凭据，并绕开本机不通的 GitHub 代理。

首次同步或 clone 提示 `Repository not found` 时，先开启 Wiki 并建好首页：

1. 开启 Wiki：`gh repo edit uaftkmao/noti --enable-wiki`，或在仓库 Settings → Features 勾选 Wikis。
2. 用已登录该仓库的浏览器打开 `https://github.com/uaftkmao/noti/wiki/_new`，保留标题 `Home`，点「Save page」。GitHub 只有在建过首页后才会创建 `noti.wiki.git`，这一步脚本不能代做。
3. 重新运行 `tools\wiki_sync.ps1`，再到 `https://github.com/uaftkmao/noti/wiki` 抽查首页、更新日志和专题页能否打开。

## 八、当前已知边界

- macOS 未适配；保留脚本不等于已支持。
- Linux 没有 Windows 托盘、本机微信/钉钉读取和完整自动更新。
- 没有官方 API 的来源会受网页或客户端版本变化影响。
- HTTP 处理模块体积较大，后续重构另行规划；本轮不改变其业务划分。
