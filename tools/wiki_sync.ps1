<#
把仓库里的 wiki（docs/wiki/）同步到 GitHub Wiki。

为什么要有这一步：文档以仓库里的 docs/wiki/ 为准（跟代码同版本、能 review、Gitee 也看得到），
GitHub Wiki 只是发布出去的镜像。发版时跑一次，别指望人记着。

第一次用之前，仓库要先开启 Wiki 并在网页端建好首页（标题 Home）：打开
https://github.com/uaftkmao/noti/wiki/_new ，点「Save page」。GitHub 只有在建过首页后
才会创建 noti.wiki.git，这一步脚本替不了；仓库设置里的 Wiki 开关可以用
gh repo edit uaftkmao/noti --enable-wiki 打开。

本机需要可推送 wiki 仓库的 GitHub 凭据；装了 GitHub CLI 并 gh auth login 后，脚本会通过
gh auth git-credential 提供凭据，不需要手动改全局 git 配置。

用法：
    powershell -NoProfile -ExecutionPolicy Bypass -File tools\wiki_sync.ps1
    powershell -NoProfile -ExecutionPolicy Bypass -File tools\wiki_sync.ps1 -Message "docs(wiki): 同步小诺文档（<commit>）"
#>
[CmdletBinding()]
param(
    [string]$Message = "docs(wiki): 从仓库 docs/wiki 同步"
)

$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$source = Join-Path $root 'docs\wiki'
$work = Join-Path $root 'nh-tmp\gh-wiki'
$remote = 'https://github.com/uaftkmao/noti.wiki.git'

# 这台机器上 ~/.gitconfig 给 github.com 单独配了代理，那条线路不通；直连可用，所以这里显式绕开。
$gitArgs = @('-c', 'http.https://github.com.proxy=')
# 全局 credential helper 可能指向已失效的路径；装了 gh 就显式改用 gh auth git-credential。
$gh = Get-Command gh -ErrorAction SilentlyContinue
if ($null -ne $gh) {
    $gitArgs += @(
        '-c', 'credential.https://github.com.helper=',
        '-c', 'credential.https://github.com.helper=!gh auth git-credential'
    )
}

if (-not (Test-Path $source)) {
    throw "找不到 $source"
}

$pages = @(Get-ChildItem -Path $source -Filter *.md -File -Recurse)
if ($pages.Count -eq 0) {
    throw "$source 里没有 markdown 页面"
}

# git 把进度写 stderr，配合 $ErrorActionPreference='Stop' 会被当成异常抛出来；
# 这里在调用期间放行输出，只看退出码。
function Invoke-Git {
    param([string[]]$GitArgs)
    $previous = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    try {
        $output = & git @GitArgs 2>&1
        $code = $LASTEXITCODE
    } finally {
        $ErrorActionPreference = $previous
    }
    return [pscustomobject]@{ Code = $code; Out = $output }
}

if (Test-Path (Join-Path $work '.git')) {
    $pulled = Invoke-Git (@('-C', $work) + $gitArgs + @('pull', '--ff-only'))
    if ($pulled.Code -ne 0) { throw '拉取 wiki 仓库失败' }
} else {
    New-Item -ItemType Directory -Force -Path (Split-Path -Parent $work) | Out-Null
    if (Test-Path $work) { Remove-Item $work -Recurse -Force }
    $cloned = Invoke-Git ($gitArgs + @('clone', $remote, $work))
    if ($cloned.Code -ne 0) {
        throw "clone wiki 仓库失败。多半是 GitHub 上还没有 wiki 页：去仓库的 Wiki 标签点一次「Create the first page」，再来跑。$($cloned.Out -join ' ')"
    }
}

# GitHub Wiki 用 Home.md 当首页，其余保留相对目录（guides/、reference/、development/）。
$sourceRoot = (Resolve-Path -LiteralPath $source).Path.TrimEnd('\') + '\'
foreach ($page in $pages) {
    $relative = $page.FullName.Substring($sourceRoot.Length)
    $parts = $relative -split '[\\/]'
    if ($parts.Count -eq 1 -and $parts[0] -ieq 'README.md') { $parts[0] = 'Home.md' }
    $target = Join-Path $work ($parts -join '\')
    $targetDir = Split-Path -Parent $target
    if (-not (Test-Path -LiteralPath $targetDir)) {
        New-Item -ItemType Directory -Force -Path $targetDir | Out-Null
    }
    Copy-Item -LiteralPath $page.FullName -Destination $target -Force
}

# 源页面里指向 README.md 的链接，在 wiki 上要指向首页。
foreach ($file in Get-ChildItem -Path $work -Filter *.md -File -Recurse) {
    $text = [IO.File]::ReadAllText($file.FullName)
    $patched = $text -replace '\]\(README\.md', '](Home'
    # 仓库里写相对 .md 链接方便本地预览；wiki 上要去掉 .md 后缀才是页名链接。
    $patched = $patched -replace '\]\((?!https?://)([^)\s]+)\.md(#|\))', ']($1$2'
    if ($patched -ne $text) {
        [IO.File]::WriteAllBytes($file.FullName, (New-Object Text.UTF8Encoding($false)).GetBytes($patched))
    }
}

$null = Invoke-Git @('-C', $work, 'add', '-A')
$committed = Invoke-Git @('-C', $work, '-c', 'user.name=noti', '-c', 'user.email=bot@local', 'commit', '-q', '-m', $Message)
if ($committed.Code -ne 0) {
    Write-Output 'wiki 没有变化，无需推送'
    return
}

$pushed = Invoke-Git (@('-C', $work) + $gitArgs + @('push', 'origin', 'HEAD'))
if ($pushed.Code -ne 0) { throw "推送 wiki 失败：$($pushed.Out -join ' ')" }
Write-Output 'wiki 已同步'
