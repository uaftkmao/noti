# 微信本地库读取与多密钥适配

本文只讲 Windows 上 `noticehub/wechat_receiver.py` 这条链路。适用范围：微信 4.1.x / 4.2.x 实测；4.3.8 还没有回执确认。

## 1. 数据布局

微信 4.x 的账号数据通常在：

```text
<存储根>\<wxid>_<后缀>\db_storage\
  message\message_0.db ... message_N.db
  message\message_0.db-wal / -shm
  contact\contact.db
  contact\contact.db-wal / -shm
```

程序只读：不写微信目录、不注入、不 `WriteProcessMemory`。`NOTICEHUB_WECHAT_DIR` 指向账号目录（含 `db_storage` 的那一层）或 `db_storage` 本身都可以。

## 2. 密钥模型

- SQLCipher v4，页大小 4096，reserve 80。
- **每个库可能各自一把密钥**：`message_0.db`、`message_1.db`、`message_2.db`、`contact.db` 不一定共用。
- 不能把 `message_0.db` 的 key 套到所有分片；也不能把消息库的 key 当 `contact.db` 的 key。
- 密钥缓存键是 `(storage, target_db 相对路径)`，按库分开缓存。
- `.env` 里的 `NOTICEHUB_WECHAT_KEY` 只是提示：对某个库不匹配时，`resolve_key(..., allow_scan_with_manual=True)` 会继续按目标库扫描并缓存，而不是整条链路失败。

## 3. 两个已经踩过的坑

### 3.1 分片路径不能重新拼

`_message_dbs()` 返回的是 `<storage>/message/message_N.db`。不要用 `storage / path.name` 重新拼，否则会变成 `<storage>/message_0.db`，`_read_shared()` 直接 `WinError 2`。

### 3.2 扫描期间微信仍在写库

活跃分片（通常是 `message_2.db`）会在解密时继续变化。正确行为：

1. 已读到的消息照常交付，下游按 `msg_id` 去重。
2. 发生变化的分片不推进签名和 rowid。
3. 下一轮自动重读该分片，避免因为一次并发写入把整轮卡掉。

## 4. 定位与验证

在项目根目录、使用仓库虚拟环境：

```powershell
# 把消息库密钥写进 .env（写前自动备份）
.\.venv\Scripts\python.exe -m noticehub.wechat_receiver --write-env C:\path\to\.env

# 校验 .env 里的密钥能否解开当前消息库
.\.venv\Scripts\python.exe -m noticehub.wechat_receiver --check C:\path\to\.env
```

指定账号目录后，验证群名和消息读取：

```powershell
$env:NOTICEHUB_WECHAT_DIR = 'D:\wechat\xwechat_files\<wxid>_<后缀>'
$env:NOTICEHUB_WECHAT_KEY = '<64 位十六进制>'

.\.venv\Scripts\python.exe -c "from noticehub.wechat_receiver import group_names; print(len(group_names()))"
```

微信相关测试：

```powershell
.\.venv\Scripts\python.exe -m unittest tests.test_wechat_receiver tests.test_wechat_integration tests.test_wechat_probe -v
```

## 5. 构建与本地部署

```powershell
.\packaging\build.ps1
```

产物：

- `packaging\dist\noticehub\`：onedir 运行目录，含 `noticehub.exe`、`QQ-Notice-Hub.exe`、`_internal`
- `packaging\QQ-Notice-Hub.zip`：可分发包

本地覆盖安装时只替换程序文件，保留 `.env`、`data\`、`logs\`：

1. 先停 `QQ-Notice-Hub.exe`，再停 `noticehub.exe`（启动器会看护服务进程）。
2. 备份旧程序目录、`.env`、`data\digest.sqlite3`。
3. 把旧 `_internal`、`_launcher_internal`、`assets`、`docs`、`tools` 移到备份目录。
4. 把 `packaging\dist\noticehub\*` 复制到安装根目录。
5. 启动 `QQ-Notice-Hub.exe`，确认 `http://127.0.0.1:8766/` 可访问。

验收接口：

```text
GET /api/health
GET /api/selfcheck
GET /api/wechat/status
GET /api/wechat/groups
POST /api/wechat/scan
```

`/api/selfcheck` 里的微信项应为 `ok`；`/api/wechat/status` 的 `running` 应为 `true`，`error` 为空。

## 6. 已知限制

- `/api/health` 的 `receivers.wechat` 在扫描完成、状态回到 `idle` 后仍可能显示 `unknown`；以 `/api/selfcheck` 和 `/api/wechat/status` 为准。
- 微信 4.3.8 未实测。升级客户端后先跑一次 `--check` 和群列表接口。
- 内存扫描可能触发微信风控，默认建议用小号或先评估账号风险。
