# 群通知摘要 · 本机状态自检（双击「检查状态.cmd」运行）
# 全程只读：只查询任务、端口、接口与日志，不改任何状态。
$ErrorActionPreference = 'SilentlyContinue'
$root = Split-Path -Parent $MyInvocation.MyCommand.Path

# 统一的分节打印：先空一行再打标题，和下面的内容贴在一起。
function Write-Section {
    param([string]$Title)
    Write-Host ''
    Write-Host $Title
}

# 接口给的时间戳按 MM-dd HH:mm 显示；解析不了就原样贴。
function Format-Moment {
    param($Value, [string]$Fallback)
    if (-not $Value) { return $Fallback }
    try { return ([datetime]$Value).ToString('MM-dd HH:mm') } catch { return [string]$Value }
}

# 引擎 API 令牌：从 .env 里读（SNOWLUMA 专用名或共用的 ONEBOT token）。
function Read-ApiToken {
    $envFile = Join-Path $root '.env'
    if (-not (Test-Path $envFile)) { return '' }
    foreach ($key in @('NOTI_SNOWLUMA_API_TOKEN', 'NOTICEHUB_SNOWLUMA_API_TOKEN', 'QQ_DIGEST_SNOWLUMA_API_TOKEN', 'NOTI_ONEBOT_TOKEN', 'NOTICEHUB_ONEBOT_TOKEN', 'QQ_DIGEST_ONEBOT_TOKEN')) {
        $line = @(Get-Content $envFile -Encoding UTF8 | Where-Object { $_ -match ('^\s*' + $key + '\s*=') }) | Select-Object -First 1
        if ($line) { return (($line -split '=', 2)[1]).Trim().Trim('"') }
    }
    return ''
}

Write-Host ''
Write-Host '==== QQ 群通知摘要 · 状态检查 ====' -ForegroundColor Cyan

Write-Section '[1] 计划任务'
$taskNames = 'Noti', 'QQ-Live-Digest'
foreach ($name in $taskNames) {
    $state = (Get-ScheduledTask -TaskName $name -ErrorAction SilentlyContinue).State
    if (-not $state) { $state = '未注册' }
    Write-Host ('    {0,-22} {1}' -f $name, $state)

}

Write-Section '[2] 接口端口'
$portRows = @(
    @{ Port = 3000; Label = '    引擎接口   (3000)' },
    @{ Port = 5099; Label = '    引擎 WebUI (5099)' },
    @{ Port = 8765; Label = '    摘要服务   (8765)' }
)
foreach ($row in $portRows) {
    $listening = [bool](Get-NetTCPConnection -LocalPort $row.Port -State Listen -ErrorAction SilentlyContinue | Select-Object -First 1)
    $word = if ($listening) { '在线' } else { '离线' }
    $color = if ($listening) { 'Green' } else { 'Red' }
    Write-Host ('{0}   {1}' -f $row.Label, $word) -ForegroundColor $color
}

Write-Section '[3] QQ 登录状态'
$apiToken = Read-ApiToken
$nickname = ''
$account = ''
try {
    $login = Invoke-RestMethod -Method Post -Uri 'http://127.0.0.1:3000/get_login_info' -Headers @{ Authorization = "Bearer $apiToken" } -TimeoutSec 8
    $nickname = [string]$login.data.nickname
    $account = [string]$login.data.user_id
} catch { }
if ($account) {
    Write-Host ('    已登录：{0}（{1}）' -f $nickname, $account) -ForegroundColor Green
} else {
    Write-Host '    未登录（在你电脑上打开 QQ 并登录；引擎会自动接入）' -ForegroundColor Red
}

Write-Section '[4] 运行统计'
$health = $null
try {
    $health = Invoke-RestMethod -Method Get -Uri 'http://127.0.0.1:8765/health' -TimeoutSec 8
} catch { }

# 统计来自本地进程：冻结包用同目录的 noti-service.exe，源码检出才回退到 .venv。
$stats = $null
$frozenExe = Join-Path $root 'noti-service.exe'
$venvPython = Join-Path $root '.venv\Scripts\python.exe'
try {
    if (Test-Path $frozenExe) {
        # 冻结包会把「旧环境变量名」之类的 warning 打到 stderr；在 5.1 里 2>$null 不一定吃掉，
        # 它会变成 ErrorRecord 让整个检查脚本以退出码 1 收场。这里合并后按前缀滤掉，只留 JSON。
        $raw = & $frozenExe --env (Join-Path $root '.env') stats 2>&1 |
            Where-Object { "$_" -notmatch 'WARNING|检测到旧环境变量|^\s*$' }
        $stats = ($raw -join "`n") | ConvertFrom-Json
    } elseif (Test-Path $venvPython) {
        $stats = & $venvPython (Join-Path $root 'main.py') stats | ConvertFrom-Json
    } else {
        Write-Host '    这是冻结包（没有 .venv），已改用 noti-service.exe 读取统计。' -ForegroundColor Yellow
    }
    if ($stats) {
        Write-Host ('    累计收到群消息 {0} 条 / 生成摘要 {1} 条 / 成功推送 {2} 次' -f $stats.counts.messages, $stats.counts.digests, $stats.counts.deliveries_sent)
    }
} catch {
    Write-Host '    读取统计失败（服务可能没在运行）' -ForegroundColor Yellow
}
if ($stats) {
    Write-Host ('    推送渠道：' + ($stats.channels -join ', '))
}
if ($health) {
    $catchupText = if ($health.catchup_enabled) { '已开启' } else { '已关闭' }
    $lastOk = Format-Moment $health.last_catchup_at '尚未成功'
    $lastTry = Format-Moment $health.last_catchup_attempt_at '尚未执行'
    Write-Host ('    历史补采：{0} / 最近成功：{1} / 最近尝试：{2}' -f $catchupText, $lastOk, $lastTry)
} else {
    Write-Host '    历史补采：读取失败（服务未响应 /health）' -ForegroundColor Yellow
}

Write-Section '[5] 最近日志'
$log = Join-Path $root 'logs\noti.log'
if (Test-Path $log) {
    Get-Content $log -Tail 5 -Encoding UTF8 | ForEach-Object { Write-Host ('    ' + $_.Substring(0, [Math]::Min(110, $_.Length))) }
} else {
    Write-Host '    暂无日志'
}

Write-Host ''
Write-Host '提示：以上都正常就不用管它；有“离线/未登录”再找 Codex 处理。' -ForegroundColor DarkGray
Write-Host ''
Read-Host '按回车键关闭'
