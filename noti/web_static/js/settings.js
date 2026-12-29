/* 设置卡（服务设置页）—— 从 page.html 原样搬出，逻辑未改。
   包含：版本更新卡片、学习通 cURL/Cookie 助手、loadSettings（整页设置卡构建）。
   依赖 page.html 里的全局：api、el、token、setupToken、showFeedback、safeUrl、setupApi、
   setupGroupPull、groupCategoryName、groupPull 相关 DOM，以及 guide.js 的 groupCategoryName。 */

// force=true 走 `?refresh=1`：服务端会真的去拉一次（自己带防抖，连点不会连打 GitHub）。

// ---- 版本更新（设置页卡片 + 顶部横幅）----
var updateState = null;
var updateReloadTimer = null;
function updateStatusNode() { return document.getElementById('update-status'); }
function formatMb(bytes) { return (Number(bytes || 0) / 1048576).toFixed(1) + ' MB'; }
function latestTitle(latest) {
  if (!latest) return '';
  var head = latest.tag || latest.version || '';
  var name = latest.name && latest.name !== head ? '：' + latest.name : '';
  var date = latest.published_at ? '（' + String(latest.published_at).slice(0, 10) + ' 发布）' : '';
  return '新版本 ' + head + name + date;
}
// 下载地址可能是 GitHub 或 Gitee 镜像：按真实 host 说，别写死。
function updateSourceLabel(latest) {
  var raw = (latest && (latest.download_url || latest.html_url)) || '';
  if (!raw) return '';
  var host = '';
  try { host = new URL(String(raw), window.location.href).hostname.toLowerCase(); } catch (error) { return ''; }
  if (!host) return '';
  if (host === 'gitee.com' || /(^|\.)gitee\.com$/.test(host)) return '来自 Gitee 镜像';
  if (host === 'github.com' || /(^|\.)github(usercontent)?\.com$/.test(host)) return '来自 GitHub';
  return '';
}
//同版本修复包和跨版本更新包是两种就绪态：pending 带 patch>0 且版本与当前相同才叫「修复包」，
//其余照旧叫「更新包」，跨版本更新的文案一个字不改。
function isPatchPending(data) {
  var pending = (data && data.pending) || null;
  if (!pending || !(Number(pending.patch) > 0)) return false;
  var currentVersion = data.current && (data.current.version || data.current.tag);
  return !!currentVersion && String(pending.version) === String(currentVersion);
}
function patchPendingHeadline(data, fallback) {
  if (!isPatchPending(data)) return fallback;
  return '修复包已就绪（修复 ' + Number(data.pending.patch) + '）';
}
function renderUpdateLatest(data) {
  var box = document.getElementById('update-latest');
  if (!box) return;
  var latest = (data && data.latest) || null;
  var pending = (data && data.pending) || null;
  var showLatest = !!(data && data.has_update && latest);
  if (!showLatest && !pending) { box.hidden = true; return; }
  box.hidden = false;
  var title = document.getElementById('update-latest-title');
  var pendingHeadline = pending ? '更新包已就绪（' + pending.version + '）' : '';
  if (title) title.textContent = pending ? patchPendingHeadline(data, pendingHeadline) : latestTitle(latest);
  var notes = document.getElementById('update-notes');
  if (notes) { notes.hidden = !showLatest; if (showLatest) notes.innerHTML = String(latest.notes_html || ''); }
  var size = document.getElementById('update-size');
  if (size) { size.hidden = !showLatest; if (showLatest) { var sourceLabel = updateSourceLabel(latest); size.textContent = '更新包 ' + formatMb(latest.size) + (sourceLabel ? '，下载地址' + sourceLabel : '') + '。'; } }
  var pendingNote = document.getElementById('update-pending-note');
  if (pendingNote) {
    pendingNote.hidden = !pending;
    if (pending) pendingNote.textContent = patchPendingHeadline(data, '更新包已就绪') + '。点右下角托盘图标 →『重启并更新』，约 10–30 秒后会自动换好并重开。';
  }
  var link = document.getElementById('update-link');
  if (link) { var u = showLatest ? safeUrl(latest.html_url) : ''; if (u) { link.href = u; link.hidden = false; } else { link.hidden = true; } }
  var applyButton = document.getElementById('update-apply');
  if (applyButton) {
    applyButton.hidden = !showLatest || !!pending;
    applyButton.disabled = !!pending || !!(data.download && (data.download.state === 'downloading' || data.download.state === 'done'));
  }
}
// 更新横幅要分清三种状态，说混了用户就不知道该不该点托盘：
// ① 后台正在下载（还不能装，别催重启）② 新版本已下好（可以重启换版）③ 只是发现了新版本（还没下）。
function updateDownloadSnapshot() {
  var download = updateState && updateState.download;
  return (download && typeof download === 'object') ? download : null;
}
function updateDownloadPercent(download) {
  var done = Number(download && download.done);
  var total = Number(download && download.total);
  if (!isFinite(done) || !isFinite(total) || !(total > 0) || done < 0) return '';
  var ratio = Math.round((done / total) * 100);
  if (!isFinite(ratio)) return '';
  return String(Math.max(0, Math.min(100, ratio))) + '%';
}
function renderUpdateBanner() {
  var banner = document.getElementById('update-banner');
  if (!banner) return;
  var latest = (updateState && updateState.latest) || null;
  var pending = (updateState && updateState.pending) || null;
  var download = updateDownloadSnapshot();
  var downloadState = download ? String(download.state || '') : '';
  // pending 是「可以重启了」的唯一权威；downloading / done 只在还没写成 pending 时才轮到它说话。
  var downloading = !pending && downloadState === 'downloading';
  var downloaded = !pending && downloadState === 'done';
  var tag = pending ? String(pending.version || '') : (latest ? String(latest.tag || latest.version || '') : '');
  if (!tag && download && (downloading || downloaded)) tag = String(download.tag || '');
  var seen = '';
  try { seen = localStorage.getItem('seen_update_tag') || ''; } catch (error) { seen = ''; }
  var hasUpdate = !!(updateState && updateState.has_update);
  // 「关闭」必须真关得掉：除就绪态（pending 一直该被看到）外，一律按 tag 记已读，否则点了关闭还会立刻回来。
  var visible = !!pending || ((hasUpdate || downloading || downloaded) && seen !== tag);
  if (!updateState || !tag || !visible) { banner.hidden = true; return; }
  banner.textContent = '';
  var text = document.createElement('span'); text.className = 'announcement-copy';
  if (pending) {
    text.textContent = patchPendingHeadline(updateState, '更新包已就绪（' + tag + '）') + '。点右下角托盘图标 →『重启并更新』，约 10–30 秒后会自动换好并重开。';
  } else if (downloading) {
    var percent = updateDownloadPercent(download);
    text.textContent = '正在后台下载 新版本 ' + tag + (percent ? '（' + percent + '）' : '') + '…下载完成后这里会更新提示。';
  } else if (downloaded) {
    text.textContent = '新版本 ' + tag + ' 已下好，点右下角托盘图标 →『重启并更新』，约 10–30 秒换好并重开。';
  } else {
    text.textContent = '发现新版本 ' + tag + '（当前版本 ' + String((updateState.current && (updateState.current.version || updateState.current.tag)) || '未知') + '）' + (latest.name ? '：' + latest.name : '');
  }
  var actions = document.createElement('div'); actions.className = 'announcement-actions';
  var open = document.createElement('button'); open.type = 'button'; open.className = 'btn'; open.textContent = downloading ? '查看进度' : '点这里更新';
  open.addEventListener('click', function () {
    showSettingsTab();
    var card = document.getElementById('update-card');
    // 卡片是矮目标，共用 helper 会给 center（保持原落点）；超高目标才走顶边对齐（helper 判据）。
    if (card) scrollTargetIntoView(card, 'smooth');
  });
  var close = document.createElement('button'); close.type = 'button'; close.className = 'btn'; close.textContent = '关闭'; close.setAttribute('aria-label', '关闭更新提示');
  close.addEventListener('click', function () { try { localStorage.setItem('seen_update_tag', tag); } catch (error) {} renderUpdateBanner(); });
  actions.appendChild(open); actions.appendChild(close);
  banner.appendChild(text); banner.appendChild(actions); banner.hidden = false;
}
function startUpdateReloadWatch() {
  var status = updateStatusNode();
  if (status) status.textContent = '正在更新，稍后会自动重新打开…（约 10–30 秒，数据不会丢）';
  if (updateReloadTimer) return;
  updateReloadTimer = window.setInterval(function () {
    fetch('/api/health', {cache: 'no-store'}).then(function (response) { if (response.ok) window.location.reload(); }).catch(function () {});
  }, 5000);
}
// B6：「正式版 / 测试版」的初始选中来自 /api/update 的 channel。服务端只替换内联脚本里的占位符，
// 独立加载的 settings.js 拿到的是字面量占位文本，靠它会让两个单选都不选中。
var currentUpdateChannel = '';
var updateChannelSwitching = false;
function setUpdateChannelInputsDisabled(disabled) {
  Array.prototype.forEach.call(document.querySelectorAll('input[name="update-channel"]'), function (input) {
    input.disabled = !!disabled;
  });
}
// 切通道不再点「保存」：改了单选就发请求。失败必须把选中项退回去，不能让界面显示已切换、实际没保存。
function switchUpdateChannel(previous) {
  var chosen = document.querySelector('input[name="update-channel"]:checked');
  var result = document.getElementById('update-channel-result');
  if (!chosen || updateChannelSwitching) return;
  var next = chosen.value;
  if (next === previous) { if (result) result.textContent = ''; return; }
  updateChannelSwitching = true;
  setUpdateChannelInputsDisabled(true);
  if (result) result.textContent = '正在切换…';
  api('/api/settings', {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({update_channel: next})}).then(function (payload) {
    if (!payload || !payload.ok) throw new Error((payload && payload.error) || '保存失败');
    var saved = selectUpdateChannel(payload.update_channel);
    if (result) result.textContent = saved === 'stable' ? '已切到正式版。' : saved === 'beta' ? '已切到测试版。' : '已切换更新通道。';
    return refreshUpdate(true);
  }).catch(function (error) {
    selectUpdateChannel(previous);
    if (result) result.textContent = '切换失败：' + ((error && error.message) || error);
  }).then(function () {
    updateChannelSwitching = false;
    setUpdateChannelInputsDisabled(false);
  });
}
// patch_auto 走和更新通道同一套保存方式：改了就发请求，payload 只带这一个键，失败要把选中退回去。
var patchAutoSwitching = false;
function switchPatchAuto(checked) {
  var input = document.getElementById('patch-auto');
  var result = document.getElementById('patch-auto-result');
  if (!input || patchAutoSwitching) return;
  patchAutoSwitching = true;
  input.disabled = true;
  if (result) result.textContent = '正在保存…';
  api('/api/settings', {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({patch_auto: !!checked})}).then(function (payload) {
    if (!payload || !payload.ok) throw new Error((payload && payload.error) || '保存失败');
    if (result) result.textContent = checked ? '已打开，更新包会自动下载。' : '已关闭，更新包不再自动下载，仍可手动检查。';
  }).catch(function (error) {
    input.checked = !checked;
    if (result) result.textContent = '保存失败：' + ((error && error.message) || error);
  }).then(function () {
    patchAutoSwitching = false;
    input.disabled = false;
  });
}
// 回到上一版是破坏性操作：两段式确认（首点变确认文案 4 秒内再点一次），和通知删除同一套节奏。
var rollbackConfirmTimer = null;
function disarmRollbackButton(button) {
  if (rollbackConfirmTimer !== null) {
    window.clearTimeout(rollbackConfirmTimer);
    rollbackConfirmTimer = null;
  }
  button.textContent = '回到上一版';
  button.className = 'btn';
  button.disabled = false;
}
function handleRollbackClick(button) {
  var result = document.getElementById('update-rollback-result');
  if (rollbackConfirmTimer === null) {
    button.textContent = '确认回到上一版？（4 秒内再点一次）';
    button.className = 'btn destructive';
    rollbackConfirmTimer = window.setTimeout(function () {
      rollbackConfirmTimer = null;
      if (!button.disabled) {
        button.textContent = '回到上一版';
        button.className = 'btn';
      }
    }, 4000);
    return;
  }
  window.clearTimeout(rollbackConfirmTimer);
  rollbackConfirmTimer = null;
  button.disabled = true;
  button.textContent = '正在回退…';
  api('/api/update/rollback', {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({})}).then(function (payload) {
    if (!payload || !payload.ok) throw new Error((payload && payload.error) || '回退没有成功');
    if (result) result.textContent = '正在退回修复 ' + Number(payload.patch) + '，约 10–30 秒后页面会重开。';
    startUpdateReloadWatch();
  }).catch(function (error) {
    disarmRollbackButton(button);
    if (result) result.textContent = '回退没有成功：' + ((error && error.message) || error);
  });
}
function selectUpdateChannel(channel) {
  var value = channel === 'stable' || channel === 'beta' ? channel : '';
  Array.prototype.forEach.call(document.querySelectorAll('input[name="update-channel"]'), function (input) {
    input.checked = input.value === value;
  });
  currentUpdateChannel = value;
  return value;
}
function applyUpdateState(data) {
  if (!data || typeof data !== 'object') return;
  updateState = data;
  if (typeof data.channel === 'string') selectUpdateChannel(data.channel);
  var current = document.getElementById('update-current');
  if (current) {
    var currentVersion = (data.current && (data.current.version || data.current.tag)) || '未知';
    var patchCurrent = Number(data.patch && data.patch.current) || 0;
    current.textContent = '当前版本 ' + currentVersion;
    var aboutVersion = document.getElementById('about-version');
    if (aboutVersion) aboutVersion.textContent = currentVersion;
    if (patchCurrent > 0) {
      var patchNo = document.createElement('span');
      patchNo.className = 'update-patch-no';
      patchNo.textContent = ' · 修复 ' + patchCurrent;
      current.appendChild(patchNo);
    }
  }
  var checked = document.getElementById('update-checked');
  if (checked) checked.textContent = data.checked_at ? ('上次检查：' + data.checked_at + (data.channel ? '（' + data.channel + ' 通道）' : '')) : '';
  var status = updateStatusNode();
  var rollbackButton = document.getElementById('update-rollback');
  if (status) {
    if (data.error) status.textContent = '检查更新失败：' + data.error + '。请稍后重试；小诺仍可正常使用。';
    else if (data.pending) status.textContent = patchPendingHeadline(data, '已就绪，等待重启') + '。点右下角托盘图标 →『重启并更新』，约 10–30 秒后会自动换好并重开。';
    else if (data.download && data.download.state === 'done') status.textContent = '已就绪，等待重启。点右下角托盘图标 →『重启并更新』，约 10–30 秒后会自动换好并重开。';
    else if (data.notice) status.textContent = data.notice;
    else if (data.checking) status.textContent = '正在检查更新…';
    else if (!data.has_update) status.textContent = '已经是最新版本。';
    else status.textContent = '';
  }
  if (rollbackButton) {
    rollbackButton.hidden = !(data.rollback && data.rollback.available);
    if (!rollbackButton.hidden && rollbackConfirmTimer !== null) disarmRollbackButton(rollbackButton);
  }
  var patchAuto = document.getElementById('patch-auto');
  if (patchAuto && !patchAutoSwitching) patchAuto.checked = !!(data.patch && data.patch.auto);
  renderUpdateLatest(data);
  renderUpdateBanner();
  if (data.checking) window.setTimeout(function () { refreshUpdate(false); }, 1500);
  if (data.download && data.download.state === 'downloading' && !updateDownloadAbandoned) updatePollTimer = window.setTimeout(pollUpdateDownload, UPDATE_POLL_INTERVAL_MS);
  if (data.applying) startUpdateReloadWatch();
}
function refreshUpdate(force) {
  return api('/api/update' + (force ? '?check=1' : '')).then(function (data) { applyUpdateState(data); }).catch(function (error) {
    var status = updateStatusNode();
    if (status) status.textContent = '检查更新失败：' + ((error && error.message) || error) + '（不影响使用）';
    return null;
  });
}
// B11：后端给的是 ISO 串（2026-10-28T20:23:18），界面上只显示到分钟，原串留在 title 里。
function formatServiceStartedAt(raw) {
  var text = String(raw === null || raw === undefined ? '' : raw).trim();
  if (!text) return {text: '未知', title: ''};
  var match = /^(\d{4})-(\d{2})-(\d{2})[T ](\d{2}):(\d{2})/.exec(text);
  if (!match) return {text: text, title: text};
  return {text: match[1] + '-' + match[2] + '-' + match[3] + ' ' + match[4] + ':' + match[5], title: text};
}
// A3：下载轮询上限——连续无进展或总时长超阈值就停，别让按钮永久卡在 disabled。
var UPDATE_POLL_INTERVAL_MS = 700;
var UPDATE_POLL_MAX_MISSES = 90;   // 约 63 秒零字节进展
var UPDATE_POLL_MAX_MS = 300000;   // 总时长 5 分钟兜底
var updatePollTimer = null;
var updateDownloadPoll = null;
var updateDownloadAbandoned = false;
function stopUpdateDownloadPolling() {
  if (updatePollTimer) { window.clearTimeout(updatePollTimer); updatePollTimer = null; }
  updateDownloadPoll = null;
  var abandonButton = document.getElementById('update-abandon');
  if (abandonButton) abandonButton.hidden = true;
}
function abandonUpdateDownload() {
  updateDownloadAbandoned = true;
  stopUpdateDownloadPolling();
  var button = document.getElementById('update-apply');
  if (button) button.disabled = false;
  var status = updateStatusNode();
  if (status) status.textContent = '已放弃下载。可重新点「下载更新包」重试。';
}
function pollUpdateDownload() {
  return api('/api/update').then(function (data) {
    var download = (data && data.download) || {};
    var status = updateStatusNode();
    if (download.state === 'downloading') {
      var now = Date.now();
      if (!updateDownloadPoll) updateDownloadPoll = {startedAt: now, lastDone: -1, misses: 0};
      if (download.done > updateDownloadPoll.lastDone) {
        updateDownloadPoll.lastDone = download.done;
        updateDownloadPoll.misses = 0;
      } else {
        updateDownloadPoll.misses += 1;
      }
      if (updateDownloadPoll.misses >= UPDATE_POLL_MAX_MISSES || now - updateDownloadPoll.startedAt >= UPDATE_POLL_MAX_MS) {
        stopUpdateDownloadPolling();
        var timeoutButton = document.getElementById('update-apply');
        if (timeoutButton) timeoutButton.disabled = false;
        if (status) status.textContent = '下载超时，可重新点「下载更新包」重试。';
        return null;
      }
      var abandonButton = document.getElementById('update-abandon');
      if (abandonButton) abandonButton.hidden = false;
      updateState = data;
      renderUpdateBanner();
      var percent = download.total ? Math.round(download.done * 100 / download.total) : 0;
      if (status) status.textContent = '正在下载… ' + formatMb(download.done) + ' / ' + (download.total ? formatMb(download.total) : '未知') + '（' + percent + '%）';
      updatePollTimer = window.setTimeout(pollUpdateDownload, UPDATE_POLL_INTERVAL_MS);
      return null;
    }
    stopUpdateDownloadPolling();
    if (download.state === 'error') {
      var button = document.getElementById('update-apply');
      if (button) button.disabled = false;
      if (status) status.textContent = '下载失败：' + (download.error || '未知错误') + '。请检查网络后重试。';
      return null;
    }
    if (download.state !== 'done') {
      var abnormalButton = document.getElementById('update-apply');
      if (abnormalButton) abnormalButton.disabled = false;
      if (status) status.textContent = '下载状态异常。请重新检查更新并重试。';
      return null;
    }
    applyUpdateState(data);
    if (status) status.textContent = '已就绪，等待重启。点右下角托盘图标 →『重启并更新』，约 10–30 秒后会自动换好并重开。';
    return null;
  }).catch(function (error) {
    stopUpdateDownloadPolling();
    var failedButton = document.getElementById('update-apply');
    if (failedButton) failedButton.disabled = false;
    var status = updateStatusNode();
    if (status) status.textContent = '读取下载进度失败：' + ((error && error.message) || error) + '。请稍后重试下载。';
    return null;
  });
}
function setupUpdateCard() {
  var checkButton = document.getElementById('update-check');
  var applyButton = document.getElementById('update-apply');
  var abandonButton = document.getElementById('update-abandon');
  if (abandonButton) abandonButton.addEventListener('click', abandonUpdateDownload);
  var updateCard = document.getElementById('update-card');
  if (updateState && typeof updateState.channel === 'string') selectUpdateChannel(updateState.channel);
  Array.prototype.forEach.call(document.querySelectorAll('input[name="update-channel"]'), function (input) {
    input.addEventListener('change', function () {
      if (!input.checked) return;
      switchUpdateChannel(currentUpdateChannel);
    });
  });
  checkButton.addEventListener('click', function () {
    checkButton.disabled = true;
    var status = updateStatusNode(); if (status) status.textContent = '正在检查更新…';
    refreshUpdate(true).then(function () { checkButton.disabled = false; });
  });
  if (applyButton) applyButton.addEventListener('click', function () {
    var status = updateStatusNode();
    if (!window.confirm('现在只下载更新包，不会立即安装。下载后请点托盘「重启并更新」。继续下载？')) return;
    applyButton.disabled = true;
    if (status) status.textContent = '正在下载更新包…';
    api('/api/update/download', {method: 'POST', headers: {'Content-Type': 'application/json'}, body: '{}', timeoutMs: 120000}).then(function (result) {
      if (!result.ok) throw new Error(result.error || '下载启动失败');
      updateDownloadAbandoned = false;
      stopUpdateDownloadPolling();
      pollUpdateDownload();
    }).catch(function (error) {
      applyButton.disabled = false;
      if (status) status.textContent = '更新失败：' + ((error && error.message) || error);
    });
  });
  var patchAuto = document.getElementById('patch-auto');
  if (patchAuto) patchAuto.addEventListener('change', function () { switchPatchAuto(patchAuto.checked); });
  var rollbackButton = document.getElementById('update-rollback');
  if (rollbackButton) rollbackButton.addEventListener('click', function () { handleRollbackClick(rollbackButton); });
  if (updateState) applyUpdateState(updateState);
}
var dingtalkScanTimer = null;
var wechatScanTimer = null;
var wxConnectTimer = null;
var wxConnectWasRunning = false;
// —— 一键接入电脑微信：后台提取密钥，页面只轮询进度；密钥本身不经页面 ——
function stopWxConnectPolling() {
  if (wxConnectTimer !== null) { clearTimeout(wxConnectTimer); wxConnectTimer = null; }
}
function setWxConnectStatus(text, state) {
  var node = document.getElementById('wx-connect-status');
  if (!node) return;
  node.textContent = text;
  node.dataset.state = state || '';
}
function notifyWxConnectSettled(job, live) {
  if (typeof window === 'undefined') return;
  if (typeof window.nhOnWxConnectSettled === 'function') {
    try { window.nhOnWxConnectSettled(job, live); } catch (error) {}
  }
}
function renderWxConnectJob(job, resumed) {
  var button = document.getElementById('wx-connect');
  if (!job || !job.state || job.state === 'idle') {
    if (button && button.disabled) { button.disabled = false; button.textContent = '一键接入微信'; }
    return 'idle';
  }
  if (job.state === 'running') {
    wxConnectWasRunning = true;
    stopWxConnectPolling();
    wxConnectTimer = setTimeout(function () { pollWxConnect(false); }, 1500);
    if (button) { button.disabled = true; button.textContent = '正在接入…'; }
    var detail = String(job.detail || '').trim();
    setWxConnectStatus('正在接入：' + (job.stage || '准备中…') + (detail ? '（' + detail + '）' : ''), '');
    return 'running';
  }
  stopWxConnectPolling();
  if (button) { button.disabled = false; button.textContent = job.state === 'succeeded' ? '重新接入' : '一键接入微信'; }
  if (job.state === 'succeeded') {
    var live = wxConnectWasRunning || !resumed;
    wxConnectWasRunning = false;
    var enabled = document.getElementById('wx-enabled');
    if (enabled) enabled.checked = true;
    setWxConnectStatus('微信已接入。', 'ok');
    notifyWxConnectSettled(job, live);
    return 'succeeded';
  }
  wxConnectWasRunning = false;
  var hint = String(job.hint || '').trim();
  setWxConnectStatus('接入失败：' + (job.error || '请确认电脑端微信已登录') + (hint ? ' ' + hint : ''), 'error');
  notifyWxConnectSettled(job, false);
  return 'failed';
}
function pollWxConnect(resumed) {
  stopWxConnectPolling();
  return api('/api/wechat/connect/status').then(function (v) {
    if (!v || !v.ok) throw new Error((v && v.error) || '读取接入进度失败');
    renderWxConnectJob(v.job, !!resumed);
  }).catch(function (error) {
    var message = String((error && error.message) || error || '未知原因');
    var button = document.getElementById('wx-connect');
    if (button && button.disabled) {
      wxConnectTimer = setTimeout(function () { pollWxConnect(false); }, 3000);
      setWxConnectStatus('接入状态同步重试中：' + message, 'error');
      return;
    }
    setWxConnectStatus('接入状态读取失败：' + message, 'error');
  });
}
function connectWechat() {
  stopWxConnectPolling();
  wxConnectWasRunning = false;
  var button = document.getElementById('wx-connect');
  if (button) { button.disabled = true; button.textContent = '正在接入…'; }
  setWxConnectStatus('正在接入本机微信…', '');
  return api('/api/wechat/connect', {method: 'POST', headers: {'Content-Type': 'application/json'}, body: '{}'}).then(function (v) {
    if (!v || !v.ok) throw new Error((v && v.error) || '无法启动接入');
    renderWxConnectJob(v.job, false);
  }).catch(function (error) {
    var message = String((error && error.message) || error || '未知原因');
    if (button) { button.disabled = false; button.textContent = '一键接入微信'; }
    stopWxConnectPolling();
    setWxConnectStatus('接入失败：' + message, 'error');
  });
}
// W6：cURL 粘贴提取与手动保存需要在全局（loadSettings 属于第一个 script 的全局作用域）。
// 注意：页尾还有一个脚本块自带 IIFE（platform setup 向导区），函数定义放它里面出不来。
function cxBrowserName(source){return ({edge:'Edge',chrome:'Chrome',brave:'Brave',vivaldi:'Vivaldi',opera:'Opera',firefox:'Firefox'})[source]||source||'浏览器';}
function extractCookieFromCurl(text){
  var src=String(text||'').replace(/\\\r?\n/g,' ');
  if(!/^\s*curl(?:\.exe)?[\s"']/i.test(src))return {looksLikeCurl:false,found:false,cookie:''};
  var re=/(?:^|\s)(?:-H|--header)\s*('([^']*)'|"((?:[^"\\]|\\.)*)"|([^\s]+))/g;
  var match;
  while((match=re.exec(src))){
    var header=match[2]!==undefined?match[2]:(match[3]!==undefined?match[3].replace(/\\"/g,'"'):match[4]);
    if(!/^\s*cookie\s*:/i.test(header))continue;
    return {looksLikeCurl:true,found:true,cookie:header.replace(/^\s*cookie\s*:\s*/i,'').replace(/\s+$/,'')};
  }
  return {looksLikeCurl:true,found:false,cookie:''};
}
function handleCurlPaste(event){
  var input=document.getElementById('cx-manual-cred');
  var result=document.getElementById('cx-manual-cred-result');
  if(!input||!result)return;
  var text=(event&&event.clipboardData&&event.clipboardData.getData)?event.clipboardData.getData('text'):'';
  if(!text)return;
  var parsed=extractCookieFromCurl(text);
  if(!parsed.looksLikeCurl)return;
  if(event&&event.preventDefault)event.preventDefault();
  if(!parsed.found){result.textContent='未在粘贴内容中识别到有效登录凭证，请重新复制后粘贴。';return;}
  var current=String(input.value||'').replace(/^\s+|\s+$/g,'');
  if(current&&current!==parsed.cookie){result.textContent='输入框已有内容，请先清空后再粘贴新凭证。';return;}
  input.value=parsed.cookie;
  result.textContent='已自动提取登录凭证，点击保存即可生效。';
}
function cxManualNextStep(){return '展开下方「手动填入凭证」，从浏览器开发者工具的网络请求头中复制登录凭证粘贴保存。';}

// —— 装载列表的统一规则：响应回来时不能吞掉用户刚做的编辑 ——
// 用户在响应回来之前点了「新增」或改过某行时，把这些行先摘出来，
// 服务端结果照常渲染，摘出来的行按原样接回末尾（同 id 的服务端行让位，避免两张同名卡）。
// 抽成顶层函数是为了能在测试里用假列表跑真实逻辑（行为级断言，不测实现细节）。
function loadRulesKeepingEdits(deps){
  var list=deps.list;
  if(!list||!deps.request)return Promise.resolve(0);
  return deps.request().then(function(v){
    // 现场采集：必须在响应到达这一刻摘（请求发出时摘会漏掉等待期间新增的行）。
    var kept=[],keptIds={};
    Array.prototype.slice.call(list.children||[]).forEach(function(node,index){
      var id=deps.readId(node);
      var dirty=!!(node.dataset&&node.dataset.dirty==='1');
      // 改名后的卡：当前名字和原来的 dataset.ruleId 都要挡住，否则服务端那张旧名字的卡会再渲染一遍。
      var key=String((node.dataset&&node.dataset.ruleId)||'').trim();
      if(dirty||!id){kept.push({node:node,index:index,id:id});if(id)keptIds[id]=1;if(key)keptIds[key]=1;}
    });
    var all=deps.toCards((v&&v.rules)||[]);
    var fresh=all.filter(function(card){return !keptIds[String((card&&card.id)||'').trim()];});
    deps.render(fresh);
    // 有 id 的编辑行按原索引插回原位（改过的「规则A」刷新后仍在第一位）；
    // 新加的空行没有位置可言，接在末尾。
    kept.forEach(function(entry){
      if(!entry.id||!list.insertBefore){if(list.appendChild)list.appendChild(entry.node);return;}
      list.insertBefore(entry.node,list.children[entry.index]||null);
    });
    if(deps.refreshEmpty)deps.refreshEmpty();
    return fresh.length;
  });
}
// 群白名单重渲染前，把用户还没保存的勾选与别名收进本地集合；
// 否则点一次「拉取我的群」就会把没保存的勾选/别名冲掉。列表为空（首次/报错文案）时不动本地状态。
function harvestGroupEdits(kind, box, selected, aliases){
  var next={selected:(selected||[]).slice(),aliases:aliases||{}};
  if(!box||!box.querySelectorAll)return next;
  var boxes=box.querySelectorAll('input[type="checkbox"][value]');
  if(!boxes||!boxes.length)return next;
  var ids=[];
  var seen={};
  for(var i=0;i<boxes.length;i+=1){if(boxes[i].checked){var id=String(boxes[i].value);if(!seen[id]){seen[id]=true;ids.push(id);}}}
  next.selected=ids;
  if(kind==='wechat'){
    var aliasInputs=box.querySelectorAll('.wx-alias');
    for(var j=0;j<aliasInputs.length;j+=1){
      var gid=aliasInputs[j].getAttribute('data-group');
      if(gid)next.aliases[gid]=aliasInputs[j].value;
    }
  }
  return next;
}
// 设置页整块重建前先把用户已经输入/勾选但没保存的内容收起来：粘好 64 位密钥、填好数据目录，
// 手滑切个标签再回来不能白填。只认有 id 的控件（没 id 无处复位，宁可不猜）。
// 清空输入框是合法状态（微信数据目录清空＝回到自动查找），可空值本身推断不出「用户改过」，
// 所以用户一碰就打个显式标记，重建设置页时 harvestSettingsInputs 靠它把空值一起保住。
function markSettingsDirty(node) {
  if (!node || !node.id || !node.dataset) return;
  node.dataset.nhDirty = '1';
}
function bindSettingsDirtyTracking(root) {
  if (!root || !root.addEventListener) return;
  if (root.dataset && root.dataset.nhDirtyBound === '1') return;
  if (root.dataset) root.dataset.nhDirtyBound = '1';
  var handler = function (event) { markSettingsDirty(event && event.target); };
  root.addEventListener('input', handler);
  root.addEventListener('change', handler);
}
function harvestSettingsInputs(root) {
  var keep = {};
  root.querySelectorAll('[data-setting-anchor] :is(input,textarea,select)[id][data-nh-dirty]').forEach(function (node) {
    var isCheck = node.type === 'checkbox' || node.type === 'radio';
    keep[node.id] = isCheck ? {checked: node.checked} : {value: node.value};
  });
  return keep;
}
function restoreSettingsInputs(keep) {
  Object.keys(keep || {}).forEach(function (id) {
    var node = document.getElementById(id);
    if (!node) return;
    var saved = keep[id];
    if (Object.prototype.hasOwnProperty.call(saved, 'checked')) node.checked = saved.checked;
    else if (node.tagName !== 'SELECT' || Array.from(node.options).some(function (option) { return option.value === saved.value; })) node.value = saved.value;
    markSettingsDirty(node);
  });
}
function captureSettingDetails(settingsTab) {
  var states = {};
  settingsTab.querySelectorAll('[data-setting-anchor]:not([data-setting-static])').forEach(function (panel) {
    states[panel.dataset.settingAnchor] = Array.from(panel.querySelectorAll('details'), function (details) { return details.open; });
  });
  return states;
}
// —— 独立群/课程选择弹窗（微信 / 钉钉 / 学习通）：四张卡只留入口，弹窗放在 page.html 顶层 ——
// 可见名清洗与兜底：与 guide.js 各自保留一份，避免脚本加载顺序影响。
function cleanDisplayName(value) {
  if (value === null || value === undefined) return '';
  if (typeof value !== 'string' && typeof value !== 'number') return '';
  var text = String(value);
  if (typeof text.normalize === 'function') { try { text = text.normalize('NFC'); } catch (error) {} }
  text = text.replace(/[\u0000-\u001F\u007F-\u009F\u200B-\u200F\u202A-\u202E\u2060-\u206F\uFEFF]/g, '').replace(/\s+/g, ' ').replace(/^\s+|\s+$/g, '');
  if (!text || text.indexOf('\uFFFD') >= 0) return '';
  return text;
}
function isIdLikeName(name, id) {
  var text = cleanDisplayName(name);
  if (!text) return true;
  var rawId = cleanDisplayName(id).toLowerCase();
  var lower = text.toLowerCase();
  if (rawId && lower === rawId) return true;
  if (/@chatroom$/i.test(text)) return true;
  // 纯数字也可能是真群名（如「2023」）；等于群号的已在上面挡掉。
  if (/^wxid_/i.test(text)) return true;
  if (/^[0-9a-f]{16,}$/i.test(text)) return true;
  if (/^(null|undefined|none|nan)$/i.test(lower)) return true;
  if (!/[\p{L}\p{N}\p{Extended_Pictographic}]/u.test(text)) return true;
  return false;
}
function displayName() {
  var args = Array.prototype.slice.call(arguments);
  var fallback = typeof args[args.length - 1] === 'string' ? args.pop() : '未命名群聊';
  var rawId = args.length ? args.pop() : '';
  var id = rawId === null || rawId === undefined ? '' : String(rawId).trim();
  if (!id) return '';
  for (var i = 0; i < args.length; i += 1) {
    var candidate = cleanDisplayName(args[i]);
    if (candidate && !isIdLikeName(candidate, id)) return candidate;
  }
  var base = id.replace(/@chatroom$/i, '');
  var tail = base.length > 4 ? base.slice(-4) : base;
  return fallback + '（尾号 ' + tail + '）';
}
function pickGroupReadableName(id, candidates) {
  for (var i = 0; i < candidates.length; i += 1) {
    var candidate = cleanDisplayName(candidates[i]);
    if (candidate && !isIdLikeName(candidate, id)) return candidate;
  }
  return '';
}
var GSEL_CATEGORY_LABELS = {course: '课程通知', activity: '活动通知', market: '二手', chat: '闲聊', other: '其它'};
var GROUP_PICKER_DIALOGS = {
  wechat: {dialog: 'wx-picker-dialog', box: 'wx-groups', opener: 'wx-open-groups', close: 'wx-picker-close', cancel: 'wx-picker-cancel', save: 'wx-selection-save', result: 'wx-picker-result', message: 'wx-picker-message'},
  dingtalk: {dialog: 'dt-picker-dialog', box: 'dt-groups', opener: 'dt-open-groups', close: 'dt-picker-close', cancel: 'dt-picker-cancel', save: 'dt-selection-save', result: 'dt-picker-result', message: 'dt-picker-message'},
  cx: {dialog: 'cx-picker-dialog', box: 'cx-courses', opener: 'cx-open-courses', close: 'cx-picker-close', cancel: 'cx-picker-cancel', save: 'cx-selection-save', result: 'cx-picker-result', message: 'cx-picker-message'}
};
var wxSelected = [], wxAliases = {}, wxSavedSelected = [], wxSavedAliases = {}, wxSavedPinned = [], wxLoaded = false, wxLastPayload = null, wxNames = Object.create(null);
var dtSelected = [], dtSavedSelected = [], dtLoaded = false, dtLastPayload = null, dtNames = Object.create(null);
var cxLoaded=false,cxSelected=[];
var cxSavedSelected = [], cxLastRows = null, cxNames = Object.create(null);
var pickerDirty = {wechat: false, dingtalk: false, cx: false};
var settingsRefreshHandlers = {wechat: null, dingtalk: null, chaoxing: null};
function normalizeIdList(list) {
  var out = [], seen = {};
  if (!Array.isArray(list)) return out;
  list.forEach(function (value) {
    var id = String(value === null || value === undefined ? '' : value).trim();
    if (id && !seen[id]) { seen[id] = true; out.push(id); }
  });
  return out;
}
function copyAliasMap(map) {
  var out = {};
  if (map && typeof map === 'object') {
    Object.keys(map).forEach(function (key) {
      var id = String(key || '').trim();
      var value = String(map[key] === null || map[key] === undefined ? '' : map[key]).trim();
      if (id && value) out[id] = value;
    });
  }
  return out;
}
function groupBoxId(kind) { return kind === 'wechat' ? 'wx-groups' : 'dt-groups'; }
function groupIdOf(row) {
  var value = row && row.id !== undefined && row.id !== null ? row.id : (row ? row.cid : '');
  return String(value === null || value === undefined ? '' : value).trim();
}
function groupSelectedIds(kind) { return (kind === 'wechat' ? wxSelected : dtSelected) || []; }
function groupPickedCount(box) {
  var seen = {}, count = 0;
  if (!box || !box.querySelectorAll) return 0;
  Array.prototype.forEach.call(box.querySelectorAll('input[type="checkbox"][value]'), function (input) {
    var id = String(input.value || '');
    if (!input.checked || !id || seen[id]) return;
    seen[id] = true; count += 1;
  });
  return count;
}
function currentGroupCount(kind) {
  var box = document.getElementById(kind === 'wechat' ? 'wx-groups' : 'dt-groups');
  return box ? box.querySelectorAll('input[type="checkbox"]:checked').length : 0;
}
function patchGroupCount(kind, count) {
  var node = document.getElementById(kind === 'wechat' ? 'wx-status' : 'dt-status');
  if (!node) return;
  node.textContent = node.textContent.replace(/已选 \d+ 个群/, '已选 ' + count + ' 个群');
}
function groupSyncTwins(box, id, checked) {
  Array.prototype.forEach.call(box.querySelectorAll('input[type="checkbox"][value]'), function (input) {
    if (String(input.value || '') === id) input.checked = checked;
  });
}
function groupSyncAlias(box, id, value) {
  Array.prototype.forEach.call(box.querySelectorAll('.wx-alias'), function (input) {
    if (input.getAttribute('data-group') === id && input.value !== value) input.value = value;
  });
}
function groupUpdateCount(box) {
  var node = box ? box.querySelector('[data-gsel-count]') : null;
  if (node) node.textContent = '已选 ' + groupPickedCount(box) + ' 个';
}
function renderSuggestionSource(id, source, error) {
  var box = document.getElementById(id);
  if (!box) return;
  box.textContent = ''; box.hidden = false;
  box.dataset.source = source === 'llm' || source === 'heuristic' ? source : 'unknown';
  var strong = document.createElement('strong');
  strong.textContent = source === 'llm' ? 'AI 识别' : source === 'heuristic' ? '按关键词识别' : '来源未提供';
  box.appendChild(strong);
  if (error) { var note = document.createElement('span'); note.textContent = ' ' + error; box.appendChild(note); }
}
function appendRecommendation(meta, row) {
  var category = document.createElement('span');
  category.className = 'category-badge';
  category.textContent = groupCategoryName(row.category);
  meta.appendChild(category);
  if (row.suggested) { var badge = document.createElement('span'); badge.className = 'suggest-badge'; badge.textContent = '建议订阅'; meta.appendChild(badge); }
  if (row.reason) { var reason = document.createElement('span'); reason.className = 'suggest-reason'; reason.textContent = row.reason; meta.appendChild(reason); }
}
function rememberGroupName(kind, id, name) {
  var clean = cleanDisplayName(name);
  if (!id || !clean) return;
  var map = kind === 'wechat' ? wxNames : kind === 'dingtalk' ? dtNames : cxNames;
  map[id] = clean;
}
function baseGroupDisplayName(kind, row) {
  var id = groupIdOf(row);
  if (kind === 'wechat') return displayName(row.remark, row.name, id, '未命名群聊');
  return displayName(row.name, row.title, row.remark, id, '未命名群聊');
}
function groupRowDisplayName(kind, row) {
  var id = groupIdOf(row);
  if (!id) return '';
  if (kind === 'wechat') {
    var own = Object.prototype.hasOwnProperty.call(wxAliases, id);
    var alias = own ? wxAliases[id] : row.alias;
    return displayName(alias, row.remark, row.name, id, '未命名群聊');
  }
  return baseGroupDisplayName(kind, row);
}
function groupRowNode(kind, row, checked) {
  var id = groupIdOf(row);
  var shown = groupRowDisplayName(kind, row);
  var base = kind === 'wechat' ? baseGroupDisplayName(kind, row) : shown;
  if (kind === 'wechat' && base && base.indexOf('（尾号 ') < 0) rememberGroupName('wechat', id, base);
  if (kind === 'dingtalk') rememberGroupName('dingtalk', id, base);
  var aliasValue = kind === 'wechat' ? (Object.prototype.hasOwnProperty.call(wxAliases, id) ? wxAliases[id] : String(row.alias || '')) : '';
  var wrap = document.createElement('div');
  wrap.className = 'preference ' + (kind === 'wechat' ? 'wx-group-row' : 'dt-group-row');
  wrap.dataset.groupId = id;
  wrap.dataset.suggested = row.suggested ? 'true' : 'false';
  wrap.dataset.category = String(row.category || 'other');
  wrap.dataset.baseName = base;
  wrap.dataset.rawSearch = [row.alias, row.remark, row.name, row.title, id].filter(Boolean).join(' ').toLocaleLowerCase();
  wrap.dataset.search = [shown, aliasValue, wrap.dataset.rawSearch, id].filter(Boolean).join(' ').toLocaleLowerCase();
  var label = document.createElement('label');
  label.className = 'preference';
  var input = document.createElement('input');
  input.type = 'checkbox'; input.value = id; input.checked = !!checked;
  input.setAttribute('aria-label', '订阅 ' + shown + '，群号 ' + id);
  var meta = document.createElement('span');
  meta.className = 'group-meta';
  var name = document.createElement('span');
  name.className = 'group-name';
  name.textContent = shown;
  meta.appendChild(name);
  if (kind === 'wechat' && (row.pinned || row.manual_pinned)) {
    var wxPinBadge = document.createElement('span');
    wxPinBadge.className = 'pin-badge'; wxPinBadge.textContent = '置顶';
    meta.appendChild(wxPinBadge);
  }
  appendRecommendation(meta,row);
  label.appendChild(input); label.appendChild(meta);
  wrap.appendChild(label);
  if (kind === 'wechat') {
    var alias = document.createElement('input');
    alias.type = 'text'; alias.className = 'wx-alias';
    alias.placeholder = '别名（可选）';
    alias.setAttribute('data-group', id);
    alias.setAttribute('aria-label', shown + ' 的别名');
    alias.value = aliasValue;
    wrap.appendChild(alias);
    var wxPin = document.createElement('button');
    wxPin.type = 'button'; wxPin.className = 'group-pin wx-pin';
    wxPin.dataset.pinGroup = id;
    var wxPinned = !!(row.pinned || row.manual_pinned);
    wxPin.setAttribute('aria-pressed', wxPinned ? 'true' : 'false');
    wxPin.setAttribute('aria-label', (wxPinned ? '取消置顶 ' : '置顶 ') + shown);
    wxPin.title = wxPinned ? '取消手动置顶' : '手动置顶这个群，排在列表最前面';
    wxPin.textContent = wxPinned ? '已置顶' : '置顶';
    wrap.appendChild(wxPin);
  }
  return wrap;
}
function updateWxRowDisplay(box, id, aliasValue) {
  Array.prototype.forEach.call(box.querySelectorAll('.wx-group-row'), function (row) {
    if (row.dataset.groupId !== id) return;
    var base = row.dataset.baseName || displayName('', id, '未命名群聊');
    var shown = displayName(aliasValue, base, id, '未命名群聊');
    var nameEl = row.querySelector('.group-name');
    if (nameEl) nameEl.textContent = shown;
    var input = row.querySelector('input[type="checkbox"][value]');
    if (input) input.setAttribute('aria-label', '订阅 ' + shown + '，群号 ' + id);
    var aliasInput = row.querySelector('.wx-alias');
    if (aliasInput) aliasInput.setAttribute('aria-label', shown + ' 的别名');
    row.dataset.search = [shown, aliasValue || '', row.dataset.rawSearch || '', id].filter(Boolean).join(' ').toLocaleLowerCase();
  });
}
function updateGroupEntrySummary(kind, count) {
  var id = kind === 'wechat' ? 'wx-group-entry-summary' : kind === 'dingtalk' ? 'dt-group-entry-summary' : 'cx-group-entry-summary';
  var node = document.getElementById(id);
  if (!node) return;
  var has = typeof count === 'number' && isFinite(count) && count > 0;
  if (kind === 'cx') node.textContent = has ? ('已订阅 ' + count + ' 门课程') : '未选择订阅课程';
  else node.textContent = has ? ('已订阅 ' + count + ' 个群') : '未选择订阅群';
}
function groupEmptyNode(kind, payload) {
  var wrap = document.createElement('div');
  wrap.className = 'gsel-empty';
  var reason=String(payload.error_hint||payload.error||'').trim();
  var note = document.createElement('p');
  note.className = 'setting-note';
  note.textContent=reason?('没有解析到群：'+reason+'（确认已登录，再点「再试一次」）'):'没有解析到群。按下面三步自查，再点「再试一次」。';
  wrap.appendChild(note);
  var steps = document.createElement('ol');
  [
    '确认' + (kind === 'wechat' ? '微信' : '钉钉') + '已在这台电脑上登录，和小诺用的是同一个 Windows 账号。',
    kind === 'wechat' ? '确认「微信数据目录」填写正确（微信 → 设置 → 文件管理 里的位置）。' : '确认钉钉正常打开过一次，未停留在登录页。',
    '刚登录或刚升级时索引尚未建立完成，请等待 1 分钟后重试。'
  ].forEach(function (text) { var li = document.createElement('li'); li.textContent = text; steps.appendChild(li); });
  wrap.appendChild(steps);
  var retry = document.createElement('button');
  retry.type = 'button'; retry.className = 'btn primary'; retry.dataset.gselRetry = '1'; retry.textContent = '再试一次';
  wrap.appendChild(retry);
  return wrap;
}
function groupRetry(kind) {
  var button = document.getElementById(kind === 'wechat' ? 'wx-load-groups' : 'dt-load-groups');
  if (button && !button.disabled) button.click();
}
function applyGselFilter(box) {
  if (!box) return 0;
  var search = box.querySelector('.gsel-search');
  var query = search ? String(search.value || '').trim().toLocaleLowerCase() : '';
  var filter = String(box.dataset.gselFilter || 'all');
  var rows = box.querySelectorAll('.wx-group-row, .dt-group-row');
  var shown = 0;
  Array.prototype.forEach.call(rows, function (row) {
    var hitFilter = filter === 'all'
      || (filter === 'suggested' && row.dataset.suggested === 'true')
      || (filter !== 'all' && filter !== 'suggested' && row.dataset.category === filter);
    var hitQuery = !query || String(row.dataset.search || '').indexOf(query) >= 0;
    var visible = hitFilter && hitQuery;
    row.hidden = !visible;
    if (visible) shown += 1;
  });
  Array.prototype.forEach.call(box.querySelectorAll('[data-gsel-filter]'), function (chip) {
    var active = chip.getAttribute('data-gsel-filter') === filter;
    chip.setAttribute('aria-pressed', active ? 'true' : 'false');
  });
  refreshGselZones(box);
  var none = box.querySelector('[data-gsel-nomatch]');
  if (none) none.hidden = shown > 0 || !rows.length;
  return shown;
}
function groupFilterAll(box, query) {
  if (box && box.querySelector('.gsel-search')) {
    box.querySelector('.gsel-search').value = String(query || '');
  }
  return applyGselFilter(box);
}
// 已保存订阅快照（不是未保存草稿）：用于把订阅群/课程排进「我的置顶」区。
function savedGroupSelectedIds(kind) { return (kind === 'wechat' ? wxSavedSelected : dtSavedSelected).slice(); }
function gselZoneNode(zone, title) {
  var section = document.createElement('section');
  section.className = 'gsel-zone';
  section.dataset.gselZone = zone;
  var heading = document.createElement('h3');
  heading.className = 'gsel-zone-title';
  heading.textContent = title;
  section.appendChild(heading);
  var rows = document.createElement('div');
  rows.className = 'gsel-zone-rows';
  rows.dataset.gselZoneRows = zone;
  section.appendChild(rows);
  return section;
}
function gselZoneDefaultTitle(kind, zone) {
  if (zone === 'pinned') return kind === 'wechat' ? '我的置顶（0）' : '我的置顶（已订阅 0）';
  return kind === 'cx' ? '全部课程（源序）' : '全部群聊（源序）';
}
function ensureGselZones(box, kind) {
  if (!box) return null;
  var list = box.querySelector('[data-gsel-list="all"]');
  if (list) return list;
  list = document.createElement('div');
  list.className = 'gsel-list';
  list.dataset.gselList = 'all';
  var pinned = gselZoneNode('pinned', gselZoneDefaultTitle(kind, 'pinned'));
  pinned.hidden = true;
  list.appendChild(pinned);
  list.appendChild(gselZoneNode('all', gselZoneDefaultTitle(kind, 'all')));
  box.appendChild(list);
  return list;
}
function updateGselPinnedTitle(box, kind) {
  if (!box) return;
  var zone = box.querySelector('[data-gsel-zone="pinned"]');
  if (!zone) return;
  var rows = zone.querySelectorAll('.wx-group-row,.dt-group-row,.cx-course-row');
  var title = zone.querySelector('.gsel-zone-title');
  if (!title) return;
  if (kind === 'cx') title.textContent = '我的置顶（已订阅 ' + rows.length + ' 门课程）';
  else if (kind === 'wechat') title.textContent = '我的置顶（' + rows.length + '）';
  else title.textContent = '我的置顶（已订阅 ' + rows.length + '）';
}
function refreshGselZones(box) {
  if (!box) return;
  Array.prototype.forEach.call(box.querySelectorAll('[data-gsel-zone]'), function (zone) {
    var rows = zone.querySelectorAll('.wx-group-row,.dt-group-row,.cx-course-row');
    var visible = 0;
    Array.prototype.forEach.call(rows, function (row) { if (!row.hidden) visible += 1; });
    zone.hidden = rows.length === 0 || visible === 0;
  });
}
function syncSavedGroupRows(kind) {
  var box = document.getElementById(kind === 'wechat' ? 'wx-groups' : 'dt-groups');
  if (!box) return;
  Array.prototype.forEach.call(box.querySelectorAll('[data-saved-group]'), function (node) { node.remove(); });
  var present = Object.create(null);
  Array.prototype.forEach.call(box.querySelectorAll('input[type="checkbox"][value]'), function (input) { present[String(input.value || '')] = true; });
  var list = ensureGselZones(box, kind);
  var target = list ? list.querySelector('[data-gsel-zone-rows="pinned"]') : null;
  var savedIds = savedGroupSelectedIds(kind).slice();
  if (kind === 'wechat') wxSavedPinned.forEach(function (id) {
    if (savedIds.indexOf(id) < 0) savedIds.push(id);
  });
  savedIds.forEach(function (raw) {
    var id = String(raw === null || raw === undefined ? '' : raw).trim();
    if (!id || present[id]) return;
    present[id] = true;
    appendSavedGroupRow(kind, box, id, target);
  });
  updateGselPinnedTitle(box, kind);
  applyGselFilter(box);
}
function appendSavedGroupRow(kind, box, id, target) {
  id = String(id === null || id === undefined ? '' : id).trim();
  if (!id) return;
  var names = kind === 'wechat' ? wxNames : dtNames;
  var aliasVal = kind === 'wechat' && Object.prototype.hasOwnProperty.call(wxAliases, id) ? String(wxAliases[id] || '') : '';
  var cached = names[id] || '';
  var base = pickGroupReadableName(id, [cached]) || displayName('', id, '未命名群聊');
  var shown = displayName(aliasVal, base, id, '未命名群聊');
  var wrap = document.createElement('div');
  wrap.className = 'preference ' + (kind === 'wechat' ? 'wx-group-row' : 'dt-group-row');
  wrap.setAttribute('data-saved-group', '1');
  wrap.dataset.groupId = id;
  wrap.dataset.suggested = 'false';
  wrap.dataset.category = 'saved';
  wrap.dataset.baseName = base;
  wrap.dataset.rawSearch = id.toLocaleLowerCase();
  wrap.dataset.search = [shown, aliasVal, id].filter(Boolean).join(' ').toLocaleLowerCase();
  var label = document.createElement('label');
  label.className = 'preference';
  var input = document.createElement('input');
  input.type = 'checkbox'; input.value = id;
  input.checked = savedGroupSelectedIds(kind).indexOf(id) >= 0;
  input.setAttribute('aria-label', '订阅 ' + shown + '，群号 ' + id);
  var meta = document.createElement('span');
  meta.className = 'group-meta';
  var name = document.createElement('span');
  name.className = 'group-name';
  name.textContent = shown;
  meta.appendChild(name);
  var badge = document.createElement('span');
  badge.className = 'saved-badge';
  badge.textContent = '已保存';
  meta.appendChild(badge);
  label.appendChild(input); label.appendChild(meta);
  wrap.appendChild(label);
  if (kind === 'wechat') {
    var alias = document.createElement('input');
    alias.type = 'text'; alias.className = 'wx-alias';
    alias.placeholder = '别名（可选）';
    alias.setAttribute('data-group', id);
    alias.setAttribute('aria-label', shown + ' 的别名');
    alias.value = aliasVal;
    wrap.appendChild(alias);
  }
  var remove = document.createElement('button');
  remove.type = 'button'; remove.className = 'btn'; remove.textContent = '移除';
  remove.setAttribute('aria-label', '移除已选群 ' + shown);
  remove.onclick = function (event) {
    if (event && event.preventDefault) event.preventDefault();
    groupSyncTwins(box, id, false);
    removeGroupSelection(kind, id, wrap, input);
  };
  wrap.appendChild(remove);
  input.onchange = function () {
    pickerDirty[kind] = true;
    groupSyncTwins(box, id, input.checked);
    var list = (kind === 'wechat' ? wxSelected : dtSelected).slice();
    var index = list.indexOf(id);
    if (input.checked) { if (index < 0) list.push(id); }
    else if (index >= 0) list.splice(index, 1);
    if (kind === 'wechat') wxSelected = list; else dtSelected = list;
    groupUpdateCount(box);
    patchGroupCount(kind, groupPickedCount(box));
  };
  var zoneRows = box.querySelector('[data-gsel-zone-rows="pinned"]');
  var target = target || zoneRows || box.querySelector('[data-gsel-list="all"]') || box;
  target.appendChild(wrap);
}
function removeGroupSelection(kind, id, wrap, input) {
  id = String(id);
  if (input) input.checked = false;
  var list = groupSelectedIds(kind), next = [];
  for (var i = 0; i < list.length; i += 1) if (String(list[i]) !== id) next.push(String(list[i]));
  if (kind === 'wechat') wxSelected = next; else dtSelected = next;
  if (wrap && wrap.getAttribute('data-saved-group')) wrap.remove();
  var box = document.getElementById(kind === 'wechat' ? 'wx-groups' : 'dt-groups');
  groupUpdateCount(box);
  patchGroupCount(kind, currentGroupCount(kind));
  updateGselPinnedTitle(box, kind);
  refreshGselZones(box);
  if (box) applyGselFilter(box);
}
function renderGselFilterChips(box, rows) {
  var wrap = document.createElement('div');
  wrap.className = 'gsel-filters';
  wrap.setAttribute('role', 'group');
  wrap.setAttribute('aria-label', '筛选群');
  var present = Object.create(null);
  rows.forEach(function (row) { present[String(row.category || 'other')] = true; });
  var keys = ['all', 'suggested'];
  ['course', 'activity', 'market', 'chat', 'other'].forEach(function (category) { if (present[category]) keys.push(category); });
  var current = String(box.dataset.gselFilter || 'all');
  if (keys.indexOf(current) < 0) { current = 'all'; box.dataset.gselFilter = 'all'; }
  keys.forEach(function (key) {
    var button = document.createElement('button');
    button.type = 'button';
    button.className = 'group-filter-chip gsel-filter-chip';
    button.dataset.gselFilter = key;
    button.setAttribute('aria-pressed', key === current ? 'true' : 'false');
    button.textContent = key === 'all' ? '全部' : key === 'suggested' ? '建议订阅' : (GSEL_CATEGORY_LABELS[key] || key);
    wrap.appendChild(button);
  });
  return wrap;
}
function bindGroupPicker(kind, box) {
  box.onclick = function (event) {
    var target = event.target;
    if (!target || !target.closest) return;
    var wxPinBtn = kind === 'wechat' ? target.closest('.wx-pin') : null;
    if (wxPinBtn && !wxPinBtn.disabled) {
      var pinId = String(wxPinBtn.dataset.pinGroup || '');
      if (!pinId) return;
      var nextPinned = wxSavedPinned.filter(function (id) { return id !== pinId; });
      var willPin = wxSavedPinned.indexOf(pinId) < 0;
      if (willPin) nextPinned.push(pinId);
      wxPinBtn.disabled = true;
      api('/api/settings', {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({wechat_pinned_groups: nextPinned})}).then(function (v) {
        if (!v || !v.ok) throw new Error((v && v.error) || '服务端没有保存置顶');
        wxSavedPinned = Array.isArray(v.wechat_pinned_groups) ? normalizeIdList(v.wechat_pinned_groups) : nextPinned;
        if (wxLastPayload && Array.isArray(wxLastPayload.groups)) {
          wxLastPayload.groups.forEach(function (row) {
            var on = wxSavedPinned.indexOf(groupIdOf(row)) >= 0;
            row.pinned = on; row.manual_pinned = on;
          });
          wxLastPayload.pinned_groups = wxSavedPinned.slice();
          renderGroupPicker('wechat', wxLastPayload);
        }
        var result = document.getElementById('wx-picker-result');
        if (result) result.textContent = willPin ? '已置顶，排在最上面。' : '已取消置顶。';
      }).catch(function (error) {
        wxPinBtn.disabled = false;
        var result = document.getElementById('wx-picker-result');
        if (result) result.textContent = '置顶保存失败：' + ((error && error.message) || error);
      });
      return;
    }
    var chip = target.closest('.group-filter-chip[data-gsel-filter]');
    if (chip) {
      box.dataset.gselFilter = chip.getAttribute('data-gsel-filter') || 'all';
      applyGselFilter(box);
      return;
    }
    if (target.closest('[data-gsel-pick-all]')) {
      pickerDirty[kind] = true;
      Array.prototype.forEach.call(box.querySelectorAll('.wx-group-row[data-suggested="true"] input[type="checkbox"],.dt-group-row[data-suggested="true"] input[type="checkbox"]'), function (input) {
        var row = input.closest('.wx-group-row,.dt-group-row');
        if (row && row.hidden) return;
        input.checked = true;
        groupSyncTwins(box, String(input.value || ''), true);
      });
      groupUpdateCount(box);
      patchGroupCount(kind, groupPickedCount(box));
      return;
    }
    if (target.closest('[data-gsel-retry]')) { groupRetry(kind); return; }
    if (target.closest('[data-gsel-resuggest]')) {
      var button = target.closest('[data-gsel-resuggest]');
      button.disabled = true; button.textContent = '正在重新识别…';
      groupRetry(kind);
    }
  };
  box.onchange = function (event) {
    var input = event.target;
    if (!input || input.type !== 'checkbox') return;
    pickerDirty[kind] = true;
    groupSyncTwins(box, String(input.value || ''), input.checked);
    groupUpdateCount(box);
    patchGroupCount(kind, groupPickedCount(box));
  };
  box.oninput = function (event) {
    var node = event.target;
    if (!node || !node.classList) return;
    if (node.classList.contains('wx-alias')) {
      var id = node.getAttribute('data-group');
      pickerDirty.wechat = true;
      groupSyncAlias(box, id, node.value);
      wxAliases[id] = node.value;
      updateWxRowDisplay(box, id, node.value);
      return;
    }
    if (node.classList.contains('gsel-search')) applyGselFilter(box);
  };
}
function renderGroupPicker(kind, payload) {
  var boxId = groupBoxId(kind);
  var box = document.getElementById(boxId);
  if (!box) return;
  var previousSearch = box.querySelector('.gsel-search');
  var previousQuery = previousSearch ? String(previousSearch.value || '') : '';
  var rows = Array.isArray(payload.groups) ? payload.groups.filter(function (row) { return row && groupIdOf(row); }) : [];
  var harvest = harvestGroupEdits(kind,box,groupSelectedIds(kind),kind==='wechat'?wxAliases:null);
  if (kind === 'wechat') { wxSelected = harvest.selected; wxAliases = harvest.aliases; } else { dtSelected = harvest.selected; }
  renderSuggestionSource(kind === 'wechat' ? 'wx-suggest-source' : 'dt-suggest-source', payload.suggest_source, payload.suggest_error);
  box.textContent = '';
  box.classList.remove('setting-note');
  // 顺序只认已保存订阅快照：已保存订阅的群（我的置顶）按源序在前，其余群按源序在后；
  // 分类/建议只作徽标和筛选条件，未保存的草稿勾选不改变顺序。
  // 接口行里的 selected/pinned 是服务端当下真相：前端快照没到或过期时以它为准，
  // 否则已订阅群会掉出「我的置顶」甚至显示未勾选。
  if (Array.isArray(payload.selected_groups)) {
    if (kind === 'wechat') wxSavedSelected = normalizeIdList(payload.selected_groups);
    else dtSavedSelected = normalizeIdList(payload.selected_groups);
  }
  if (kind === 'wechat' && Array.isArray(payload.pinned_groups)) {
    wxSavedPinned = normalizeIdList(payload.pinned_groups);
  }
  rows.forEach(function (row) {
    var rid = groupIdOf(row);
    if (row.selected === true) {
      if (kind === 'wechat' && wxSavedSelected.indexOf(rid) < 0) wxSavedSelected.push(rid);
      if (kind === 'dingtalk' && dtSavedSelected.indexOf(rid) < 0) dtSavedSelected.push(rid);
    }
    if (kind === 'wechat' && (row.pinned === true || row.manual_pinned === true)
        && wxSavedPinned.indexOf(rid) < 0) wxSavedPinned.push(rid);
  });
  var savedMap = Object.create(null);
  savedGroupSelectedIds(kind).forEach(function (id) { savedMap[id] = true; });
  if (kind === 'wechat') wxSavedPinned.forEach(function (id) { savedMap[id] = true; });
  var pinnedRows = rows.filter(function (row) {
    var id = groupIdOf(row);
    return !!savedMap[id] || row.pinned === true;
  });
  var restRows = rows.filter(function (row) {
    var id = groupIdOf(row);
    return !savedMap[id] && row.pinned !== true;
  });
  if (!rows.length) {
    box.appendChild(groupEmptyNode(kind, payload));
    bindGroupPicker(kind, box);
    syncSavedGroupRows(kind);
    return;
  }
  rows.forEach(function (row) {
    var id = groupIdOf(row);
    var readable = kind === 'wechat'
      ? pickGroupReadableName(id, [row.remark, row.name])
      : pickGroupReadableName(id, [row.name, row.title, row.remark]);
    if (readable) rememberGroupName(kind === 'wechat' ? 'wechat' : 'dingtalk', id, readable);
  });
  if (!pickerDirty[kind]) {
    if (kind === 'wechat') wxSelected = wxSavedSelected.slice();
    else dtSelected = dtSavedSelected.slice();
  }
  var selected = groupSelectedIds(kind);
  var aiDown = payload.suggest_source !== 'llm';
  var root = document.createElement('div');
  root.className = 'gsel';
  var top = document.createElement('p');
  top.className = 'gsel-top';
  var totalSpan = document.createElement('span');
  totalSpan.textContent = '共 ' + rows.length + ' 个群';
  var suggestedSpan = document.createElement('span');
  var suggestedCount = rows.filter(function (row) { return row.suggested; }).length;
  suggestedSpan.textContent = (aiDown ? '关键词建议 ' : 'AI 建议订阅 ') + suggestedCount + ' 个';
  var pickedSpan = document.createElement('span');
  pickedSpan.setAttribute('data-gsel-count', '1');
  pickedSpan.textContent = '已选 0 个';
  top.appendChild(totalSpan); top.appendChild(suggestedSpan); top.appendChild(pickedSpan);
  root.appendChild(top);
  if (aiDown) {
    var notice = document.createElement('p');
    notice.className = 'gsel-notice';
    notice.appendChild(document.createTextNode('AI 识别不可用，本批建议按群名关键词归类，仅供参考。'));
    var resuggest = document.createElement('button');
    resuggest.type = 'button'; resuggest.className = 'btn'; resuggest.dataset.gselResuggest = '1'; resuggest.textContent = '重新识别';
    notice.appendChild(resuggest);
    root.appendChild(notice);
  }
  root.appendChild(renderGselFilterChips(box, rows));
  var controls = document.createElement('div');
  controls.className = 'gsel-controls';
  var search = document.createElement('input');
  search.type = 'search'; search.className = 'gsel-search';
  search.placeholder = '搜群名或群号…';
  search.setAttribute('aria-label', '按群名搜索全部群');
  search.value = previousQuery;
  var pickAll = document.createElement('button');
  pickAll.type = 'button'; pickAll.className = 'btn'; pickAll.dataset.gselPickAll='1'; pickAll.textContent = '全选建议';
  controls.appendChild(search); controls.appendChild(pickAll);
  root.appendChild(controls);
  var allList = document.createElement('div');
  allList.className = 'gsel-list';
  allList.dataset.gselList = 'all';
  var pinnedZone = gselZoneNode('pinned', gselZoneDefaultTitle(kind, 'pinned'));
  pinnedZone.hidden = true;
  var pinnedRowsBox = pinnedZone.querySelector('[data-gsel-zone-rows="pinned"]');
  pinnedRows.forEach(function (row) { pinnedRowsBox.appendChild(groupRowNode(kind, row, selected.indexOf(groupIdOf(row)) >= 0)); });
  var restZone = gselZoneNode('all', gselZoneDefaultTitle(kind, 'all'));
  var restRowsBox = restZone.querySelector('[data-gsel-zone-rows="all"]');
  restRows.forEach(function (row) { restRowsBox.appendChild(groupRowNode(kind, row, selected.indexOf(groupIdOf(row)) >= 0)); });
  allList.appendChild(pinnedZone);
  allList.appendChild(restZone);
  root.appendChild(allList);
  var nomatch = document.createElement('p');
  nomatch.className = 'gsel-nomatch'; nomatch.dataset.gselNomatch = '1'; nomatch.hidden = true;
  nomatch.textContent = '没有符合的群。换一个关键词或筛选试试。';
  root.appendChild(nomatch);
  box.appendChild(root);
  bindGroupPicker(kind, box);
  syncSavedGroupRows(kind);
  groupUpdateCount(box);
  applyGselFilter(box);
}
function groupPickerDialogEl(kind) { var cfg = GROUP_PICKER_DIALOGS[kind]; return cfg ? document.getElementById(cfg.dialog) : null; }
function pickerDialogOpen(kind) { var dialog = groupPickerDialogEl(kind); return !!(dialog && !dialog.hidden); }
function anyGroupPickerOpen() {
  var ids = ['group-picker-dialog', 'wx-picker-dialog', 'dt-picker-dialog', 'cx-picker-dialog'];
  for (var i = 0; i < ids.length; i += 1) { var el = document.getElementById(ids[i]); if (el && !el.hidden) return true; }
  return false;
}
function showGroupPickerDialog(kind) {
  var dialog = groupPickerDialogEl(kind);
  if (!dialog) return;
  dialog.hidden = false;
  document.body.classList.add('group-picker-open');
  var close = document.getElementById(GROUP_PICKER_DIALOGS[kind].close);
  if (close && typeof close.focus === 'function') close.focus({preventScroll: true});
}
function hideGroupPickerDialog(kind) {
  var dialog = groupPickerDialogEl(kind);
  if (!dialog || dialog.hidden) return;
  dialog.hidden = true;
  if (!anyGroupPickerOpen()) document.body.classList.remove('group-picker-open');
  var opener = document.getElementById(GROUP_PICKER_DIALOGS[kind].opener);
  if (opener && typeof opener.focus === 'function') opener.focus({preventScroll: true});
}
function openWxPicker() {
  wxSelected = wxSavedSelected.slice();
  wxAliases = copyAliasMap(wxSavedAliases);
  pickerDirty.wechat = false;
  var message = document.getElementById('wx-picker-message');
  var result = document.getElementById('wx-picker-result');
  if (message) message.textContent = '';
  if (result) result.textContent = '';
  var box = document.getElementById('wx-groups');
  if (box) { box.textContent = ''; box.dataset.gselFilter = 'all'; box.classList.remove('setting-note'); }
  if (wxLoaded && wxLastPayload) {
    renderGroupPicker('wechat', wxLastPayload);
  } else {
    var source = document.getElementById('wx-suggest-source');
    if (source) { source.textContent = ''; source.hidden = true; }
    if (box) {
      var hint = document.createElement('p');
      hint.className = 'setting-note';
      hint.textContent = '点击「读取群列表」获取本机微信群聊。';
      box.appendChild(hint);
    }
    syncSavedGroupRows('wechat');
  }
  showGroupPickerDialog('wechat');
}
function closeWxPicker() {
  hideGroupPickerDialog('wechat');
  wxSelected = wxSavedSelected.slice();
  wxAliases = copyAliasMap(wxSavedAliases);
  pickerDirty.wechat = false;
  var result = document.getElementById('wx-picker-result');
  if (result) result.textContent = '';
}
function openDtPicker() {
  dtSelected = dtSavedSelected.slice();
  pickerDirty.dingtalk = false;
  var message = document.getElementById('dt-picker-message');
  var result = document.getElementById('dt-picker-result');
  if (message) message.textContent = '';
  if (result) result.textContent = '';
  var box = document.getElementById('dt-groups');
  if (box) { box.textContent = ''; box.dataset.gselFilter = 'all'; box.classList.remove('setting-note'); }
  if (dtLoaded && dtLastPayload) {
    renderGroupPicker('dingtalk', dtLastPayload);
  } else {
    var source = document.getElementById('dt-suggest-source');
    if (source) { source.textContent = ''; source.hidden = true; }
    if (box) {
      var hint = document.createElement('p');
      hint.className = 'setting-note';
      hint.textContent = '点击「读取群列表」获取本机钉钉群聊。';
      box.appendChild(hint);
    }
    syncSavedGroupRows('dingtalk');
  }
  showGroupPickerDialog('dingtalk');
}
function closeDtPicker() {
  hideGroupPickerDialog('dingtalk');
  dtSelected = dtSavedSelected.slice();
  pickerDirty.dingtalk = false;
  var result = document.getElementById('dt-picker-result');
  if (result) result.textContent = '';
}
function loadCxCourses() {
  var button = document.getElementById('cx-load-courses');
  var box = document.getElementById('cx-courses');
  var message = document.getElementById('cx-picker-message');
  if (!box) return;
  if (button) button.disabled = true;
  if (message) message.textContent = '正在读取课程…';
  if (box) box.textContent = '';
  if (box) { var loading = document.createElement('p'); loading.className = 'setting-note'; loading.textContent = '正在拉取…'; box.appendChild(loading); }
  api('/api/chaoxing/courses').then(function (v) {
    if (!v || !v.ok) throw new Error((v && v.error) || '课程读取失败');
    var courses = Array.isArray(v.courses) ? v.courses : [];
    renderCxCourses(courses);
    if (message) message.textContent = '共 ' + courses.length + ' 门课程；勾选要订阅的课程后点「保存选择」。';
  }).catch(function (error) {
    var text = '拉取失败：' + ((error && error.message) || error);
    if (message) message.textContent = text;
    if (box) { box.textContent = ''; var note = document.createElement('p'); note.className = 'setting-note'; note.textContent = text; box.appendChild(note); }
  }).then(function () { if (button) button.disabled = false; });
}
function cxCourseRowNode(row, id, shown, checked, savedOnly) {
  var label = document.createElement('label');
  label.className = 'preference cx-course-row';
  if (savedOnly) label.setAttribute('data-saved-course', '1');
  label.dataset.courseId = id;
  label.dataset.search = [shown, row && row.course_name, row && row.name, id].filter(Boolean).join(' ').toLocaleLowerCase();
  var input = document.createElement('input');
  input.type = 'checkbox';
  input.value=row.course_id||'';
  if (!input.value) input.value=id;
  input.checked = !!checked;
  input.setAttribute('aria-label', '订阅课程 ' + shown);
  input.onchange = function () { pickerDirty.cx = true; };
  var span = document.createElement('span');
  span.className = 'course-name';
  span.textContent = shown;
  label.appendChild(input); label.appendChild(span);
  return label;
}
function ensureCxZones() {
  var box = document.getElementById('cx-courses');
  if (!box) return null;
  if (box.querySelector('[data-gsel-zone="pinned"]')) return box;
  box.textContent = '';
  var pinned = gselZoneNode('pinned', gselZoneDefaultTitle('cx', 'pinned'));
  pinned.hidden = true;
  box.appendChild(pinned);
  var allZone = gselZoneNode('all', gselZoneDefaultTitle('cx', 'all'));
  allZone.hidden = true;
  box.appendChild(allZone);
  return box;
}
function renderCxCourses(rows) {
  var box = document.getElementById('cx-courses');
  if (!box) return;
  var existing = box.querySelectorAll('input[type="checkbox"][value]');
  if (existing.length) {
    var picked = [];
    Array.prototype.forEach.call(existing, function (input) { if (input.checked && input.value) picked.push(String(input.value)); });
    cxSelected = normalizeIdList(picked);
  }
  box.textContent = '';
  box.classList.remove('setting-note');
  var list = Array.isArray(rows) ? rows : [];
  cxLoaded = true;
  cxLastRows = list.slice();
  var items = [];
  var seen = Object.create(null);
  list.forEach(function (row) {
    if (!row) return;
    var id = String(row.course_id === null || row.course_id === undefined ? '' : row.course_id).trim();
    if (!id || seen[id]) return;
    seen[id] = true;
    var cacheName = cxNames[id] || '';
    var readable = pickGroupReadableName(id, [row.course_name, cacheName, row.name]);
    if (readable) rememberGroupName('cx', id, readable);
    items.push({row: row, id: id, shown: readable || displayName('', id, '未命名课程')});
  });
  // 排序只认已保存订阅快照：已订阅课程（我的置顶）按源序在前，其余课程保持源序；
  // 未保存的草稿勾选不改变顺序。
  var savedMap = Object.create(null);
  cxSavedSelected.forEach(function (id) { savedMap[id] = true; });
  var pinnedZone = gselZoneNode('pinned', gselZoneDefaultTitle('cx', 'pinned'));
  pinnedZone.hidden = true;
  var pinnedRows = pinnedZone.querySelector('[data-gsel-zone-rows="pinned"]');
  var restZone = gselZoneNode('all', gselZoneDefaultTitle('cx', 'all'));
  var restRows = restZone.querySelector('[data-gsel-zone-rows="all"]');
  items.forEach(function (item) {
    var node = cxCourseRowNode(item.row, item.id, item.shown, cxSelected.indexOf(item.id) >= 0, false);
    if (savedMap[item.id]) pinnedRows.appendChild(node); else restRows.appendChild(node);
  });
  box.appendChild(pinnedZone);
  box.appendChild(restZone);
  syncSavedCourseRows();
  if (!list.length) {
    var empty = document.createElement('p');
    empty.className = 'setting-note';
    empty.textContent = '没有解析到课程。';
    box.appendChild(empty);
  }
}
function syncSavedCourseRows() {
  var box = document.getElementById('cx-courses');
  if (!box) return;
  ensureCxZones();
  Array.prototype.forEach.call(box.querySelectorAll('[data-saved-course]'), function (node) { node.remove(); });
  var present = Object.create(null);
  Array.prototype.forEach.call(box.querySelectorAll('input[type="checkbox"][value]'), function (input) { present[String(input.value || '')] = true; });
  var target = box.querySelector('[data-gsel-zone-rows="pinned"]') || box;
  cxSavedSelected.forEach(function (raw) {
    var id = String(raw === null || raw === undefined ? '' : raw).trim();
    if (!id || present[id]) return;
    present[id] = true;
    var shown = pickGroupReadableName(id, [cxNames[id]]) || displayName('', id, '未命名课程');
    target.appendChild(cxCourseRowNode({course_id: id, course_name: cxNames[id] || ''}, id, shown, true, true));
  });
  updateGselPinnedTitle(box, 'cx');
  refreshGselZones(box);
}
function openCxPicker() {
  cxSelected = cxSavedSelected.slice();
  pickerDirty.cx = false;
  var message = document.getElementById('cx-picker-message');
  var result = document.getElementById('cx-picker-result');
  if (result) result.textContent = '';
  var box = document.getElementById('cx-courses');
  if (box) { box.textContent = ''; box.classList.remove('setting-note'); }
  if (cxLoaded && Array.isArray(cxLastRows)) {
    if (message) message.textContent = '';
    renderCxCourses(cxLastRows);
  } else {
    if (message) message.textContent = '点击「读取课程列表」获取学习通课程。';
    syncSavedCourseRows();
  }
  showGroupPickerDialog('cx');
}
function closeCxPicker() {
  hideGroupPickerDialog('cx');
  cxSelected = cxSavedSelected.slice();
  pickerDirty.cx = false;
  var result = document.getElementById('cx-picker-result');
  if (result) result.textContent = '';
}
function applyGroupPickerSettingsSnapshot(kind, v) {
  v = v || {};
  if (kind === 'wechat') {
    wxSavedSelected = normalizeIdList(v.wechat_group_whitelist);
    wxSavedPinned = normalizeIdList(v.wechat_pinned_groups);
    wxSavedAliases = copyAliasMap(v.wechat_group_aliases);
    updateGroupEntrySummary('wechat', wxSavedSelected.length);
    if (!pickerDialogOpen('wechat') || !pickerDirty.wechat) {
      wxSelected = wxSavedSelected.slice();
      wxAliases = copyAliasMap(wxSavedAliases);
      if (pickerDialogOpen('wechat')) {
        var wbox = document.getElementById('wx-groups');
        if (wbox) { wbox.textContent = ''; wbox.dataset.gselFilter = 'all'; wbox.classList.remove('setting-note'); }
        if (wxLoaded && wxLastPayload) renderGroupPicker('wechat', wxLastPayload);
        else syncSavedGroupRows('wechat');
      }
    }
  } else if (kind === 'dingtalk') {
    dtSavedSelected = normalizeIdList(v.dingtalk_group_whitelist);
    updateGroupEntrySummary('dingtalk', dtSavedSelected.length);
    if (!pickerDialogOpen('dingtalk') || !pickerDirty.dingtalk) {
      dtSelected = dtSavedSelected.slice();
      if (pickerDialogOpen('dingtalk')) {
        var dbox = document.getElementById('dt-groups');
        if (dbox) { dbox.textContent = ''; dbox.dataset.gselFilter = 'all'; dbox.classList.remove('setting-note'); }
        if (dtLoaded && dtLastPayload) renderGroupPicker('dingtalk', dtLastPayload);
        else syncSavedGroupRows('dingtalk');
      }
    }
  } else {
    cxSavedSelected = normalizeIdList(v.chaoxing_group_whitelist);
    updateGroupEntrySummary('cx', cxSavedSelected.length);
    if (!pickerDialogOpen('cx') || !pickerDirty.cx) {
      cxSelected = cxSavedSelected.slice();
      if (pickerDialogOpen('cx')) {
        var cbox = document.getElementById('cx-courses');
        if (cbox) { cbox.textContent = ''; cbox.classList.remove('setting-note'); }
        if (cxLoaded && Array.isArray(cxLastRows)) renderCxCourses(cxLastRows);
        else syncSavedCourseRows();
      }
    }
  }
}
function saveWxSelection() {
  var box = document.getElementById('wx-groups');
  var save = document.getElementById('wx-selection-save');
  var result = document.getElementById('wx-picker-result');
  if (!box) return;
  var boxes = box.querySelectorAll('input[type="checkbox"][value]');
  var selected = [], seen = {};
  Array.prototype.forEach.call(boxes, function (input) {
    if (!input.checked) return;
    var id = String(input.value || '').trim();
    if (id && !seen[id]) { seen[id] = true; selected.push(id); }
  });
  if (!boxes.length) selected = wxSelected.slice();
  var aliases = copyAliasMap(wxAliases);
  Array.prototype.forEach.call(box.querySelectorAll('.wx-alias'), function (input) {
    var id = String(input.getAttribute('data-group') || '').trim();
    if (!id) return;
    var value = String(input.value || '').trim();
    if (value) aliases[id] = value; else delete aliases[id];
  });
  if (save) save.disabled = true;
  if (result) result.textContent = '正在保存…';
  api('/api/settings', {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({wechat_group_whitelist: selected, wechat_group_aliases: aliases})}).then(function (v) {
    if (!v || !v.ok) throw new Error((v && v.error) || '保存失败');
    var saved = Array.isArray(v.wechat_group_whitelist) ? normalizeIdList(v.wechat_group_whitelist) : selected;
    var savedAliases = v.wechat_group_aliases && typeof v.wechat_group_aliases === 'object' ? copyAliasMap(v.wechat_group_aliases) : aliases;
    wxSavedSelected = saved.slice(); wxSelected = saved.slice();
    wxSavedAliases = copyAliasMap(savedAliases); wxAliases = copyAliasMap(savedAliases);
    pickerDirty.wechat = false;
    updateGroupEntrySummary('wechat', saved.length);
    var cardResult = document.getElementById('wx-result');
    if (cardResult) cardResult.textContent = '订阅群已保存。';
    closeWxPicker();
    if (settingsRefreshHandlers.wechat) settingsRefreshHandlers.wechat();
  }).catch(function (error) {
    if (result) result.textContent = '保存失败：' + ((error && error.message) || error);
  }).then(function () { if (save) save.disabled = false; });
}
function saveDtSelection() {
  var box = document.getElementById('dt-groups');
  var save = document.getElementById('dt-selection-save');
  var result = document.getElementById('dt-picker-result');
  if (!box) return;
  var boxes = box.querySelectorAll('input[type="checkbox"][value]');
  var selected = [], seen = {};
  Array.prototype.forEach.call(boxes, function (input) {
    if (!input.checked) return;
    var id = String(input.value || '').trim();
    if (id && !seen[id]) { seen[id] = true; selected.push(id); }
  });
  if (!boxes.length) selected = dtSelected.slice();
  if (save) save.disabled = true;
  if (result) result.textContent = '正在保存…';
  api('/api/settings', {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({dingtalk_group_whitelist: selected})}).then(function (v) {
    if (!v || !v.ok) throw new Error((v && v.error) || '保存失败');
    var saved = Array.isArray(v.dingtalk_group_whitelist) ? normalizeIdList(v.dingtalk_group_whitelist) : selected;
    dtSavedSelected = saved.slice(); dtSelected = saved.slice();
    pickerDirty.dingtalk = false;
    updateGroupEntrySummary('dingtalk', saved.length);
    var cardResult = document.getElementById('dt-result');
    if (cardResult) cardResult.textContent = '订阅群已保存。';
    closeDtPicker();
    if (settingsRefreshHandlers.dingtalk) settingsRefreshHandlers.dingtalk();
  }).catch(function (error) {
    if (result) result.textContent = '保存失败：' + ((error && error.message) || error);
  }).then(function () { if (save) save.disabled = false; });
}
function saveCxSelection() {
  var box = document.getElementById('cx-courses');
  var save = document.getElementById('cx-selection-save');
  var result = document.getElementById('cx-picker-result');
  if (!box) return;
  var boxes = box.querySelectorAll('input[type="checkbox"][value]');
  var selected = [], seen = {};
  Array.prototype.forEach.call(boxes, function (input) {
    if (!input.checked) return;
    var id = String(input.value || '').trim();
    if (id && !seen[id]) { seen[id] = true; selected.push(id); }
  });
  if (!boxes.length) selected = cxSelected.slice();
  if (save) save.disabled = true;
  if (result) result.textContent = '正在保存…';
  api('/api/settings', {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({chaoxing_group_whitelist: selected})}).then(function (v) {
    if (!v || !v.ok) throw new Error((v && v.error) || '服务端未保存设置');
    var saved = Array.isArray(v.chaoxing_group_whitelist) ? normalizeIdList(v.chaoxing_group_whitelist) : selected;
    cxSavedSelected = saved.slice(); cxSelected = saved.slice();
    pickerDirty.cx = false;
    updateGroupEntrySummary('cx', saved.length);
    var cardResult = document.getElementById('cx-result');
    if (cardResult) cardResult.textContent = '订阅课程已保存。';
    closeCxPicker();
    if (settingsRefreshHandlers.chaoxing) settingsRefreshHandlers.chaoxing();
  }).catch(function (error) {
    if (result) result.textContent = '保存失败：' + ((error && error.message) || error);
  }).then(function () { if (save) save.disabled = false; });
}
function initIndependentGroupPickers() {
  ['wechat', 'dingtalk', 'cx'].forEach(function (kind) {
    var dialog = groupPickerDialogEl(kind);
    if (!dialog) return;
    var close = function () { if (kind === 'wechat') closeWxPicker(); else if (kind === 'dingtalk') closeDtPicker(); else closeCxPicker(); };
    var closeButton = document.getElementById(GROUP_PICKER_DIALOGS[kind].close);
    if (closeButton) closeButton.onclick = close;
    var cancelButton = document.getElementById(GROUP_PICKER_DIALOGS[kind].cancel);
    if (cancelButton) cancelButton.onclick = close;
    dialog.onclick = function (event) { if (event.target === dialog) close(); };
  });
  var wxSave = document.getElementById('wx-selection-save');
  if (wxSave) wxSave.onclick = saveWxSelection;
  var dtSave = document.getElementById('dt-selection-save');
  if (dtSave) dtSave.onclick = saveDtSelection;
  var cxSave = document.getElementById('cx-selection-save');
  if (cxSave) cxSave.onclick = saveCxSelection;
  var cxAll = document.getElementById('cx-select-all');
  if (cxAll) cxAll.onclick = function () {
    var box = document.getElementById('cx-courses');
    if (!box) return;
    pickerDirty.cx = true;
    Array.prototype.forEach.call(box.querySelectorAll('input[type="checkbox"][value]'), function (input) { input.checked = true; });
  };
  document.addEventListener('keydown', function (event) {
    if (event.key !== 'Escape') return;
    ['wechat', 'dingtalk', 'cx'].forEach(function (kind) {
      if (!pickerDialogOpen(kind)) return;
      event.preventDefault();
      if (kind === 'wechat') closeWxPicker(); else if (kind === 'dingtalk') closeDtPicker(); else closeCxPicker();
    });
  });
}
var settingsRenderSeq = 0;
function loadSettings(restoreScroll) {

  if (dingtalkScanTimer !== null) { clearInterval(dingtalkScanTimer); dingtalkScanTimer = null; }
  if (wechatScanTimer !== null) { clearInterval(wechatScanTimer); wechatScanTimer = null; }
  stopWxConnectPolling();
  wxConnectWasRunning = false;
  if (typeof window !== 'undefined') window.nhOnWxConnectSettled = null;
  var settingsTab = document.getElementById('tab-settings');
  var root = settingsTab.querySelector('.settings-body');
  bindSettingsDirtyTracking(settingsTab);
  var settingsUnsaved = harvestSettingsInputs(settingsTab);
  var detailStates = captureSettingDetails(settingsTab);
  var scrollBefore = typeof restoreScroll === 'number' ? restoreScroll : window.scrollY;
  var tabHeightBefore = settingsTab.getBoundingClientRect().height;
  if (tabHeightBefore > 0) settingsTab.style.minHeight = Math.ceil(tabHeightBefore) + 'px';
  var previousRuntime = settingsTab.querySelector('[data-setting-anchor="runtime"]');
  var previousInsights = settingsTab.querySelector('[data-setting-anchor="insights"]');
  // 分组会把动态卡片移出挂载点；同步清理，避免本轮 getElementById 绑定到旧控件。
  settingsTab.querySelectorAll('[data-setting-anchor]:not([data-setting-static])').forEach(function (card) {
    if (card !== previousRuntime && card !== previousInsights) card.remove();
  });
  root.textContent = '';
  var renderSeq = ++settingsRenderSeq;
  var announcementCard = document.createElement('section'); announcementCard.className = 'surface';
  announcementCard.dataset.settingAnchor = 'announcements';
  var announcementHeading = document.createElement('div'); announcementHeading.className = 'panel-heading';
  var announcementTitle = document.createElement('h2'); announcementTitle.textContent = '服务公告'; announcementHeading.appendChild(announcementTitle);
  announcementCard.appendChild(announcementHeading);
  var announcementList = el('div'); announcementList.id = 'announce-list'; announcementList.className = 'announcement-list'; announcementCard.appendChild(announcementList);
  root.appendChild(announcementCard); renderAnnouncementList();
  var updateCard = el('section', 'surface update-card');
  updateCard.id = 'update-card';
  updateCard.dataset.settingAnchor = 'update';
   updateCard.innerHTML = '<div class="section-head"><h2 class="section-title">版本更新</h2><span id="update-current" class="count-pill">读取中…</span></div><p id="update-checked" class="setting-note" role="status" aria-live="polite"></p><fieldset class="login-choice"><legend>更新通道</legend><label><input type="radio" name="update-channel" value="stable"> 正式版</label><label><input type="radio" name="update-channel" value="beta"> 测试版</label></fieldset><label class="preference"><input id="patch-auto" type="checkbox"><span><strong>自动下载更新包</strong><small>后台静默下载</small></span></label><p id="patch-auto-result" class="setting-note" role="status" aria-live="polite"></p><p id="update-channel-result" class="setting-note" role="status" aria-live="polite"></p><div class="update-actions"><button id="update-check" class="btn" type="button">检查更新</button><button id="update-apply" class="btn primary" type="button" hidden>下载更新包</button><button id="update-abandon" class="btn" type="button" hidden>放弃下载</button><button id="update-rollback" class="btn" type="button" hidden>回到上一版</button></div><p id="update-rollback-result" class="setting-note" role="status" aria-live="polite"></p><div id="update-latest" class="update-latest" hidden><p id="update-latest-title" class="update-latest-title"></p><div id="update-notes" class="update-notes"></div><p id="update-size" class="setting-note"></p><p id="update-pending-note" class="setting-note" hidden>更新包已就绪，请通过托盘「重启并更新」完成安装。</p><a id="update-link" class="setting-note" target="_blank" rel="noopener noreferrer" hidden>查看更新日志 ↗</a></div><p id="update-status" class="update-status" role="status" aria-live="polite"></p>';
  root.appendChild(updateCard);
  setupUpdateCard();
   var accountSummaryCard = el('section', 'surface acct-setting-card');
   accountSummaryCard.id = 'account-setting-card';
   accountSummaryCard.dataset.settingAnchor = 'profile';
   accountSummaryCard.innerHTML = '<div class="acct-setting-row">'
     + '<div class="acct-setting-user">'
     + '<span id="settings-acct-avatar" class="acct-setting-avatar" aria-hidden="true"></span>'
     + '<div class="acct-setting-meta"><strong id="settings-acct-name">小诺用户</strong><span id="settings-acct-sub" class="setting-note">未登录</span></div>'
     + '</div>'
     + '<div class="acct-setting-actions">'
     + '<button id="settings-acct-login" class="btn primary" type="button">登录 / 注册</button>'
     + '<button id="settings-acct-profile" class="btn" type="button" hidden>编辑资料</button>'
     + '<button id="settings-acct-password" class="btn" type="button" hidden>修改密码</button>'
     + '</div></div>';
   root.appendChild(accountSummaryCard);
   document.getElementById('settings-acct-login').onclick = function () { if (window.NotiAccount) window.NotiAccount.open('login'); };
   document.getElementById('settings-acct-profile').onclick = function () { if (window.NotiAccount) window.NotiAccount.open('profile'); };
   document.getElementById('settings-acct-password').onclick = function () { if (window.NotiAccount) window.NotiAccount.open('password'); };
   if (window.NotiAccount && typeof window.NotiAccount.syncSettingsCard === 'function') window.NotiAccount.syncSettingsCard();
   var backupCard=el('section','surface hosting-settings');
   backupCard.id='backup-card';
   backupCard.dataset.settingAnchor='backup';
   backupCard.innerHTML='<div class="section-head"><h2 class="section-title">数据备份</h2><button id="backup-download" class="btn" type="button">导出备份</button></div><p class="setting-note">导出本机待办数据，不含账号与登录凭证。</p><p id="backup-result" class="setting-note" role="status" aria-live="polite"></p>';
   root.appendChild(backupCard);
   document.getElementById('backup-download').onclick=function(){
     var button=this;var result=document.getElementById('backup-result');button.disabled=true;result.textContent='正在生成备份…';
     fetch('/api/backup',{headers:{'X-Token':token},cache:'no-store'}).then(function(response){
       if(!response.ok)return response.json().catch(function(){return {};}).then(function(body){throw new Error(body.error||'备份请求失败');});
       return response.blob();
     }).then(function(blob){
       var now=new Date();var date=now.getFullYear()+'-'+('0'+(now.getMonth()+1)).slice(-2)+'-'+('0'+now.getDate()).slice(-2);
       var url=URL.createObjectURL(blob);var link=document.createElement('a');link.href=url;link.download='noti-backup-'+date+'.zip';document.body.appendChild(link);link.click();link.remove();window.setTimeout(function(){URL.revokeObjectURL(url);},1000);result.textContent='已开始下载备份。';
     }).catch(function(error){result.textContent='备份失败：'+error.message;}).then(function(){button.disabled=false;});
   };
  var cxBox = el('section', 'surface hosting-settings ch-card');cxBox.id='chaoxing-settings-card';cxBox.dataset.settingAnchor='chaoxing';
   cxBox.innerHTML='<div class="ch-head">'
     +'<div class="ch-title-wrap"><span class="ch-icon ch-icon-cx" aria-hidden="true">学</span><h2 class="section-title">学习通</h2><span class="ch-req ch-req-web">网页登录 · 无需客户端</span></div>'
     +'<div class="ch-head-right"><span id="cx-status-pill" class="ch-status" data-state="idle">未接入</span><label class="ch-switch" title="启用学习通"><input id="cx-enabled" type="checkbox" aria-label="启用学习通"><i></i></label></div>'
     +'</div>'
     +'<div class="ch-steps">'
     +'<div class="ch-step ch-step-guide" id="cx-cred-methods">'
     +'<div class="ch-step-main"><span class="ch-step-num">1</span><div class="ch-step-body"><strong class="ch-step-title">接入</strong>'
     +'<ol class="ch-guide-list">'
     +'<li><span>在浏览器登录学习通网页</span><a class="ch-guide-link" href="https://i.chaoxing.com/" target="_blank" rel="noopener noreferrer">打开学习通 ↗</a></li>'
     +'<li><span>回到本页点击「一键接入学习通」</span></li>'
     +'</ol>'
     +'<p id="cx-auto-result" class="ch-step-note" role="status" aria-live="polite"></p>'
     +'<p id="cx-status" class="ch-step-note" role="status" aria-live="polite"></p>'
     +'<p id="cx-cred-state" class="ch-step-note" role="status" aria-live="polite" hidden></p>'
     +'<p id="cx-result" class="ch-step-note" role="status" aria-live="polite"></p>'
     +'<ul id="cx-auto-attempts" class="ch-attempts" aria-label="浏览器检查结果"></ul>'
     +'</div></div>'
     +'<div class="ch-step-actions"><button id="cx-auto-cred" class="btn primary" type="button">一键接入学习通</button><button id="cx-validate" class="btn" type="button" hidden>校验凭证</button></div>'
     +'</div>'
     +'<div class="ch-step">'
     +'<div class="ch-step-main"><span class="ch-step-num">2</span><div class="ch-step-body"><strong class="ch-step-title">读取</strong><span id="cx-group-entry-summary" class="ch-step-note" role="status" aria-live="polite">未选择订阅课程</span></div></div>'
     +'<div class="ch-step-actions"><button id="cx-open-courses" class="btn" type="button" aria-haspopup="dialog" aria-controls="cx-picker-dialog">读取课程</button></div>'
     +'</div>'
     +'</div>'
     +'<details id="cx-manual-option" class="ch-advanced"><summary>无法自动读取？手动填入凭证</summary>'
     +'<div class="ch-advanced-body"><label class="field" for="cx-manual-cred"><span>登录凭证</span><textarea id="cx-manual-cred" rows="3" autocomplete="off" spellcheck="false" placeholder="粘贴学习通登录凭证内容"></textarea></label>'
     +'<div class="ch-advanced-actions"><button id="cx-manual-cred-save" class="btn primary" type="button">保存并校验</button><p id="cx-manual-cred-result" class="setting-note" role="status" aria-live="polite"></p></div></div>'
     +'</details>';
   root.appendChild(cxBox);
   var cxOpenButton=document.getElementById('cx-open-courses');if(cxOpenButton)cxOpenButton.onclick=openCxPicker;
   var manualCookieInput=document.getElementById('cx-manual-cred');
   if(manualCookieInput)manualCookieInput.addEventListener('paste',handleCurlPaste);
   var manualCookieButton=document.getElementById('cx-manual-cred-save');
   if(manualCookieButton)manualCookieButton.onclick=function(){
  var input=document.getElementById('cx-manual-cred');
  var result=document.getElementById('cx-manual-cred-result');
  var cookie=String(input.value||'').replace(/\r/g,'').replace(/\n/g,'').replace(/^\s*Cookie:\s*/i,'').trim();
  if(!cookie){result.textContent='请粘贴登录凭证内容。';return;}
  manualCookieButton.disabled=true;result.textContent='正在校验…';
  api('/api/settings',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({chaoxing_cookie:cookie,chaoxing_enabled:true})})
    .then(function(saved){if(!saved.ok)throw new Error(saved.error||'保存失败');return api('/api/chaoxing/cookie/validate',{method:'POST',headers:{'Content-Type':'application/json'},body:'{}'});})
    .then(function(validation){if(validation.ok){result.textContent='已保存并通过校验。';input.value='';var en=document.getElementById('cx-enabled');if(en)en.checked=true;if(typeof refreshChaoxingCookie==='function')refreshChaoxingCookie();if(settingsRefreshHandlers.chaoxing)settingsRefreshHandlers.chaoxing();}else{result.textContent=String(validation.error||'校验失败，请确认登录未过期');}})
    .catch(function(error){result.textContent=String(error&&error.message||error);})
    .then(function(){manualCookieButton.disabled=false;});
};
   var dtBox=el('section','surface hosting-settings dingtalk-settings ch-card');dtBox.id='dingtalk-settings-card';dtBox.dataset.settingAnchor='dingtalk';
    dtBox.innerHTML='<div class="ch-head">'
      +'<div class="ch-title-wrap"><span class="ch-icon ch-icon-dt" aria-hidden="true">钉</span><h2 class="section-title">钉钉</h2><span class="ch-req">需启动电脑端钉钉</span></div>'
      +'<div class="ch-head-right"><span id="dt-status-pill" class="ch-status" data-state="idle">未接入</span><label class="ch-switch" title="启用钉钉"><input id="dt-enabled" type="checkbox" aria-label="启用钉钉"><i></i></label></div>'
      +'</div>'
      +'<div class="ch-steps">'
      +'<div class="ch-step">'
      +'<div class="ch-step-main"><span class="ch-step-num">1</span><div class="ch-step-body"><strong class="ch-step-title">接入</strong><p id="dt-status" class="ch-step-note" role="status" aria-live="polite"></p><p id="dt-result" class="ch-step-note" role="status" aria-live="polite"></p></div></div>'
      +'<div class="ch-step-actions"><button id="dt-connect" class="btn primary" type="button">一键接入钉钉</button><button id="dt-reconnect" class="btn" type="button" hidden>重新连接</button></div>'
      +'</div>'
      +'<div class="ch-step">'
      +'<div class="ch-step-main"><span class="ch-step-num">2</span><div class="ch-step-body"><strong class="ch-step-title">读取</strong><span id="dt-group-entry-summary" class="ch-step-note" role="status" aria-live="polite">未选择订阅群</span><p id="dt-scan" class="ch-step-note" role="status" aria-live="polite"></p></div></div>'
      +'<div class="ch-step-actions"><button id="dt-open-groups" class="btn" type="button" aria-haspopup="dialog" aria-controls="dt-picker-dialog">读取群聊</button></div>'
      +'</div>'
      +'</div>';
    root.appendChild(dtBox);
    var dtOpenButton=document.getElementById('dt-open-groups');if(dtOpenButton)dtOpenButton.onclick=openDtPicker;
    function renderDingtalkGroups(payload){dtLoaded=true;dtLastPayload=payload;renderGroupPicker('dingtalk',payload);}
    api('/api/settings').then(function(v){var en=document.getElementById('dt-enabled');if(en)en.checked=!!v.dingtalk_enabled;applyGroupPickerSettingsSnapshot('dingtalk',v);});
    var wxScanHoldUntil=0;
    function updateScanStatus(source){if(source==='wechat'&&Date.now()<wxScanHoldUntil)return;api('/api/'+source+'/status').then(function(v){var target=document.getElementById(source==='dingtalk'?'dt-scan':'wx-scan');if(!target)return;if(v.scan_state==='running'){target.textContent='正在读取：'+(v.scan_stage||'同步中…')+'（'+Number(v.scan_elapsed_seconds||0).toFixed(1)+'s）';target.dataset.state='';}else if(v.scan_state==='error'){var scanMsg=v.error_hint||v.last_error||v.scan_stage||'读取失败';if(v.detail)scanMsg+='（'+v.detail+'）';target.textContent=scanMsg;target.dataset.state='error';}else if(v.last_read_at){target.textContent='最近读取 '+v.last_read_at;target.dataset.state='';}else{target.textContent='';target.dataset.state='';}}).catch(function(e){var target=document.getElementById(source==='dingtalk'?'dt-scan':'wx-scan');if(target){target.textContent='状态读取失败：'+e.message;target.dataset.state='error';}});}
 function refreshDingtalkStatus(){api('/api/dingtalk/status').then(function(v){var node=document.getElementById('dt-status');var pill=document.getElementById('dt-status-pill');var btn=document.getElementById('dt-connect');var reconnect=document.getElementById('dt-reconnect');var running=!!v.running, enabled=!!v.enabled;if(pill){pill.textContent=running?'已接入':(enabled?'等待连接':'未接入');pill.dataset.state=running?'ok':(enabled?'warn':'idle');}if(btn){btn.hidden=running;btn.textContent=enabled?'重新接入':'一键接入钉钉';}if(reconnect){reconnect.hidden=!running;}if(node){var detail=v.error_hint||v.last_error||(running?'':(enabled?(v.state||'等待电脑端钉钉运行'):''));node.textContent=detail;node.dataset.state=(v.last_error||v.error_hint)?'error':'';}updateScanStatus('dingtalk');}).catch(function(e){var node=document.getElementById('dt-status');if(node){node.textContent='状态读取失败：'+e.message;node.dataset.state='error';}});}
    settingsRefreshHandlers.dingtalk=refreshDingtalkStatus;
    refreshDingtalkStatus();
    setupGroupPull({path:'/api/dingtalk/groups',boxId:'dt-groups',buttonId:'dt-load-groups',cancelButtonId:'dt-cancel-groups',idleButtonText:'读取群列表',busyButtonText:'读取中…',busyCopy:'正在读取钉钉群…',longWaitCopy:function(){return '首次读取较慢，正在扫描本地数据…';},render:renderDingtalkGroups});
     var dtScanBtn=document.getElementById('dt-scan-now');
     if(dtScanBtn)dtScanBtn.onclick=function(){var button=this;button.disabled=true;api('/api/dingtalk/scan',{method:'POST',body:'{}'}).then(function(v){var box=document.getElementById('dt-scan');var pRes=document.getElementById('dt-picker-result');if(v.started===false){var msg=v.already_running?(v.message||'正在扫描中，请稍候'):(v.error||'请先勾选订阅群并启用钉钉');if(box)box.textContent=msg;if(pRes)pRes.textContent=msg;updateScanStatus('dingtalk');return;}if(!v.ok)throw new Error(v.error||'扫描失败');if(pRes)pRes.textContent='已触发扫描。';updateScanStatus('dingtalk');}).catch(function(e){var box=document.getElementById('dt-scan');var pRes=document.getElementById('dt-picker-result');if(box)box.textContent='扫描失败：'+e.message;if(pRes)pRes.textContent='扫描失败：'+e.message;}).then(function(){button.disabled=false;});}; dingtalkScanTimer = setInterval(function(){updateScanStatus('dingtalk');},1500);
function connectDingtalk(){var button=document.getElementById('dt-connect');var reBtn=document.getElementById('dt-reconnect');var result=document.getElementById('dt-result');if(button)button.disabled=true;if(reBtn)reBtn.disabled=true;if(result){result.textContent='正在接入本机钉钉…';result.dataset.state='';}api('/api/settings',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({dingtalk_enabled:true,dingtalk_group_whitelist:dtSavedSelected.slice()})}).then(function(v){if(!v||!v.ok)throw new Error((v&&v.error)||'接入失败');var en=document.getElementById('dt-enabled');if(en)en.checked=true;if(result){result.textContent='已触发接入，请确保电脑端钉钉已登录。';result.dataset.state='ok';}refreshDingtalkStatus();}).catch(function(e){if(result){result.textContent='接入失败：'+((e&&e.message)||e);result.dataset.state='error';}}).then(function(){if(button)button.disabled=false;if(reBtn)reBtn.disabled=false;});}
document.getElementById('dt-connect').onclick=connectDingtalk;
document.getElementById('dt-reconnect').onclick=connectDingtalk;
    var wxBox=el('section','surface hosting-settings wechat-settings ch-card');wxBox.id='wechat-settings-card';wxBox.dataset.settingAnchor='wechat';
    wxBox.innerHTML='<div class="ch-head">'
      +'<div class="ch-title-wrap"><span class="ch-icon ch-icon-wx" aria-hidden="true">微</span><h2 class="section-title">微信</h2><span class="ch-req">需启动电脑端微信</span></div>'
      +'<div class="ch-head-right"><span id="wx-status-pill" class="ch-status" data-state="idle">未接入</span><label class="ch-switch" title="启用微信"><input id="wx-enabled" type="checkbox" aria-label="启用微信"><i></i></label></div>'
      +'</div>'
      +'<div class="ch-steps">'
      +'<div class="ch-step">'
      +'<div class="ch-step-main"><span class="ch-step-num">1</span><div class="ch-step-body"><strong class="ch-step-title">接入</strong>'
      +'<p id="wx-connect-status" class="ch-step-note" role="status" aria-live="polite"></p>'
      +'<p id="wx-status" class="ch-step-note" role="status" aria-live="polite"></p>'
      +'<p id="wx-storage-hint" class="ch-step-note" role="status" aria-live="polite" hidden></p>'
      +'<p id="wx-result" class="ch-step-note" role="status" aria-live="polite"></p>'
      +'</div></div>'
      +'<div class="ch-step-actions"><button id="wx-connect" class="btn primary" type="button">一键接入微信</button></div>'
      +'</div>'
      +'<div class="ch-step">'
      +'<div class="ch-step-main"><span class="ch-step-num">2</span><div class="ch-step-body"><strong class="ch-step-title">读取</strong><span id="wx-group-entry-summary" class="ch-step-note" role="status" aria-live="polite">未选择订阅群</span><p id="wx-scan" class="ch-step-note" role="status" aria-live="polite"></p></div></div>'
      +'<div class="ch-step-actions"><button id="wx-open-groups" class="btn" type="button" aria-haspopup="dialog" aria-controls="wx-picker-dialog">读取群聊</button></div>'
      +'</div>'
      +'</div>'
      +'<details class="ch-advanced"><summary>高级选项</summary><div class="ch-advanced-body">'
      +'<label class="field"><span>扫描间隔（秒）</span><input id="wx-interval" type="number" min="30" step="30" inputmode="numeric"></label>'
      +'<div class="ch-advanced-actions"><button id="wx-save" class="btn" type="button">保存间隔</button></div>'
      +'<label class="field"><span>数据目录（留空自动查找）</span><input id="wx-dir-input" type="text" autocomplete="off" spellcheck="false" placeholder="微信设置 → 文件管理中的路径"></label>'
      +'<div class="ch-advanced-actions"><button id="wx-dir-save" class="btn" type="button">保存目录</button><p id="wx-dir-status" class="setting-note" role="status" aria-live="polite"></p></div>'
      +'</div></details>';
    root.appendChild(wxBox);
    var wxOpenButton=document.getElementById('wx-open-groups');if(wxOpenButton)wxOpenButton.onclick=openWxPicker;
    function renderWechatGroups(payload){wxLoaded=true;wxLastPayload=payload;renderGroupPicker('wechat',payload);}
    function refreshWechatStatus(){api('/api/wechat/status').then(function(v){updateScanStatus('wechat');var node=document.getElementById('wx-status');var pill=document.getElementById('wx-status-pill');var failed=v.scan_state==='error';var hasError=!!(failed||v.last_error||v.available===false);if(pill){pill.textContent=v.running?'已接入':(hasError?'异常':(v.enabled?'待接入':'未接入'));pill.dataset.state=v.running?'ok':(hasError?'bad':(v.enabled?'warn':'idle'));}var parts=[];if(v.error_hint&&hasError)parts.push(v.error_hint);else if(v.last_error)parts.push(v.last_error);else if(v.storage_dir&&v.running)parts.push('数据目录：'+v.storage_dir);if(node){node.textContent=parts.join(' · ');node.dataset.state=hasError?'error':(v.running?'ok':'');if(v.last_error)node.title=v.last_error;else node.removeAttribute('title');}var hintEl=document.getElementById('wx-storage-hint');if(hintEl){var hint=String(v.hint||'').trim();hintEl.hidden=!hint;hintEl.textContent=hint;}var retry=document.getElementById('wx-scan-retry');if(retry)retry.hidden=!(failed||(v.error_hint&&hasError));refreshWechatKeyStatus(!!v.manual_key);}).catch(function(e){var node=document.getElementById('wx-status');if(node){node.textContent='状态读取失败：'+e.message;node.dataset.state='error';}});}
    settingsRefreshHandlers.wechat=refreshWechatStatus;
    // —— 微信 4.1.x 手动密钥引导：只做「校验 + 提交」，不假装成功、不回显内容 ——
    var wxKeySavedInSession = false;
function refreshWechatKeyStatus(manual) {
  var node = document.getElementById('wx-key-status');
  if (!node) return;
  // 保存后那句「已保存并生效」只活到下一次状态刷新：之后以服务端 manual_key 为准，
  // 否则密钥被清掉/失效了这里还一直说已配置。
  if (wxKeySavedInSession) wxKeySavedInSession = false;
  node.textContent = manual ? '已配置密钥（不回显内容），改完保存即生效。' : '还没配置密钥。自动提取能成功的话不用填这一步。';
  node.dataset.state = manual ? 'ok' : '';
}
function normalizeWechatKey(raw) {
  return String(raw === null || raw === undefined ? '' : raw).replace(/\s+/g, '').toLowerCase();
}
function wechatKeyProblem(key) {
  if (!key) return '请先粘贴 64 位十六进制密钥。';
  if (!/^[0-9a-f]{64}$/.test(key)) return '密钥必须是 64 位十六进制（0-9、a-f）。当前为 ' + key.length + ' 位，请检查是否有漏粘或多粘。';
  return '';
}
function setWechatKeyStatus(text, state) {
  var node = document.getElementById('wx-key-status');
  if (!node) return;
  node.textContent = text;
  node.dataset.state = state || '';
}
function setWechatDirStatus(text, state) {
  var node = document.getElementById('wx-dir-status');
  if (!node) return;
  node.textContent = text;
  node.dataset.state = state || '';
}
// 关于与支持面板底部：咖啡入口/视图、贡献头像。面板是静态的，重复绑定用 onclick 赋值覆盖。
var CONTRIBUTORS = [
  {name: 'uaftkmao', avatar: 'data:image/jpeg;base64,/9j/2wCEAAgGBgcGBQgHBwcJCQgKDBQNDAsLDBkSEw8UHRofHh0aHBwgJC4nICIsIxwcKDcpLDAxNDQ0Hyc5PTgyPC4zNDIBCQkJDAsMGA0NGDIhHCEyMjIyMjIyMjIyMjIyMjIyMjIyMjIyMjIyMjIyMjIyMjIyMjIyMjIyMjIyMjIyMjIyMv/AABEIAIAAgAMBIgACEQEDEQH/xAGiAAABBQEBAQEBAQAAAAAAAAAAAQIDBAUGBwgJCgsQAAIBAwMCBAMFBQQEAAABfQECAwAEEQUSITFBBhNRYQcicRQygZGhCCNCscEVUtHwJDNicoIJChYXGBkaJSYnKCkqNDU2Nzg5OkNERUZHSElKU1RVVldYWVpjZGVmZ2hpanN0dXZ3eHl6g4SFhoeIiYqSk5SVlpeYmZqio6Slpqeoqaqys7S1tre4ubrCw8TFxsfIycrS09TV1tfY2drh4uPk5ebn6Onq8fLz9PX29/j5+gEAAwEBAQEBAQEBAQAAAAAAAAECAwQFBgcICQoLEQACAQIEBAMEBwUEBAABAncAAQIDEQQFITEGEkFRB2FxEyIygQgUQpGhscEJIzNS8BVictEKFiQ04SXxFxgZGiYnKCkqNTY3ODk6Q0RFRkdISUpTVFVWV1hZWmNkZWZnaGlqc3R1dnd4eXqCg4SFhoeIiYqSk5SVlpeYmZqio6Slpqeoqaqys7S1tre4ubrCw8TFxsfIycrS09TV1tfY2dri4+Tl5ufo6ery8/T19vf4+fr/2gAMAwEAAhEDEQA/AImc7j9aid6Y7/Mee9N3V2WOAUnNFIKWh2AcpNSjtUIIFDToi7mIAHcmlcCyFpdtZ51SIAldzj2FKL6RlztVPryaXMiuVl/GKryXQQkKpYDgkYAH51Tlu5dhCsDn8CPpSw3dvGFPluTjhiB+nPFK41En+3op+dSB65BH+NWYpkmGUcN647VCl5by/LvAJ4w3FRy2aMQ8JMUg6Mv+FMWhf70tULa+Pm/Z7kBJux7N9KvZoFYWimlsUgbNAimw+Y8d6TmpGGGP1ptU2A3mo5JREhZmAUDJJqR2AFcprurHzvs8fRTj6mpcrK5UY8zsaFxqpclYztX17n/CsK6uHurryojlu79/zqIuYoCxbLYyc+tSWEflxbz95+c1m3fQ6FFIvwGOwhwhJZiMse5q1cagIIi7HOOg9TWRLL5lxGg6B+afexlry3gZvlIDn6EA/wAqdw5S7/aMhEKADzJOuegHc1b849qyN6jUycZVY+M1Lb3TNJtViMZJOffilcLF6WV0l2N8rf3W71Nb6nJbyKhLbTxhuaw9SnkE6SFiSRgk+3Sphd/abcOzE4G1gf8AP400w5dDpbtkvLIyp/rEUshB7irOm3wvbGObPzHhvqKwLHVpNrWFzLuBH7qRz90/4ev59q0NDt5bPT/LlG197Er6dv6VSd2ZSjZGzuo3VBvPrRvNVYzJJGAY/WoXkAHWq8tx87fWqs1x8vWi1xEOrastjDkYaRvur/WuPRmuLvzG69TS6hdm7vHkzlQcL9Kt6UsH2W5lmBLBkCKDjJ5zn26VhJ3djqhHlQ0W8l3cRW8SF2Yk4HoKvSBYEwWBYHBA5A5x1/wqskjpPLIh25Tb8vHHpTLmTagQHopP6Y/rT21LILaQveIT3JJ/Wr8knnak7nsvA9KzbEZuQfQGrg4vn/3KE9AB323ynsyUumnIdu5P+f51BckiOGUdvlNS6bkRsfejqB13hbSRrOpvamNH3RN98ZHY/wBKw9V0mXRNZuLKRGVHBKg9h6fhzXc/DRXie9u4rWa4lwIo1QYXOSTljwP4ffngGtH4iaDPPoi6xdPGbq3cBkhXCqjcYyeWOSOePoKly94u3unkJzJAjg/MBkEe1dZpl0ZFMbnLKAQfUdj+WK42KUrbk90cGt3SJt7QMDyhMZ/3SCV/litIvUwqLQ6TfSFqYGzS5rQ5zOdjuP1NUNRl8qzlbPO0gfyq7IfnP1NZWsvixf3IH60P4S4q7OaJq7ZOdhX3z/KqPerdl941zLc6i7nC5Pdh/PFVLmTdNIPRcfqKnuG2JHn+8Cazy2WZvXmqkxIu6cv7x39BipywN+R/sYP50tmnl24zwW5NVIZd9+W/vZxQtEgJ0AkjnhJ5DHFXtEsGvJobUEqXO52x9xepY/QAn8Ky5GMNyCOBIo5rrfDsF1daXqkGm2pnvZIgPlbDeWThsDjjpnHPTtnKbsNK52Vn4gsPBXhiDSklL6nIGeSGLDPHI33QxPAI4B6ng8VqXEM2veHruL7He2lxdFVkiuAxCYcEjexJJ4wMYHPSqFt8P7GbwfCGini1Bcv8ybXLdwVI56Zx3xjPeu00yCf+xIbSaZmmiXYJWjKkgHCtgjrjB+tQ9NTSL6WPmqW0mt0kSSMjO059iNwP4jmrOnO9usc3Own5/YAjBr6DTwpposr63kiBF4ArlRgoqrsRV/3V/mfXFcRqnw3fTLO5uoL2OSGFDJtdCrYHJHHHr/8AWq4SV9TOcXY5iGfdgg5Bq0r5FY6YhJC8L2HpU4usd63OWxFJJ8zfWsjWJP8ARcerCr8jje3Pc1j6vJlEXPU5/wA/nRJ+6XFamVVm0bEq+7f0qtUkLbZU9NwrmRuXb4/Kg96q26+ZKAfujk1NfH/V/j/SqodgpUHAPX3pvcEXZrrKuFPH3R7+tV4sx3EZII5HX0NXtC059X1NLaKMysFLiMD72OTn0H/6utbfiXR/7OsP9WVeORXYkDncucj25H06Ur6lKOlzBuIvNjOOq5Irq/AUlxHI+oWAaS8sGEksAPM0B4bA9R/7MD2rloHzLIPXB/Sul8HRX+namuuafE80cEmy4gQfM8ZHzY9T3x7Z7Gql3FHc93sr6DUbKK7tnDwyLlSP5H3q0tUbCKzmC39i4EVwPMPl/dkz3I9fyPr0q+AO1ZG1wrI8TFx4a1HYCT5DDj0xz+ma12rP1Vrj+zrpbaNWfyH2lzxu2nAx3oW4nsfP0rneaiMhp03DmoSa7LnFYkkPzN9TWLqT7p1Hotackg3t9TWNct5l05HTOP6VnN6FxWpBmgNgikJ5NJWJoW7xt0qj0FV6dI26Qn2FMPb6UMDS0LXLvw9q0Oo2RTzosjDjKsCMEEV2mqeKtJ8YaXefa9+nailvmNGbfDKV+YKp4Kk9geOa83zUkEbTTxxL952Cj8aBptFy2f8A0ge6Y/KvTPhXqVvDqV5p9yyqtyqsm7pvU8D2PzfpXlsWY7oK3VWKmt7R5/s+rwMejHb+fH9RV7oI/EfSS28McpdE2sxy20kBj6kdz71MK82sPEV/ZIqpOXQdEl+Yf41rDx0kKFrq3RVHVxJgD8/8azsbuJ2ZrO1ouND1AxHEgtpNv12nFcwfin4cDbDLOX9EQMPzBrI1H4tWbpJFY6bJJlcbrhgo59hnP5ihJshtI83nb5zUBOaZJKWNR7/eum5yWEmbazk+prOhUvuc92H+NaOoxmGNyepOKYtrJDboGQgnk5HrUPVml0ZLjEjD3NJTpmBlYj1pgrJlDvvN9TT5RiQj04pbcZmB9KR+ZX9s0AR1b0twup2pbGPNX+dVMZrRs7TztNup0H7yFlYH27/4/hRYadh2sxfZ9YnAGMtvH481btozM26MneqF1x3wMn9AT+FHiQCV7W6AKmSPDA/n/X9KNDuRDdWsrldgcLJu6FTwwPsRmqQ3ud3bTia0jmHAdQ2PSuE8R6s1/eNCjfuISQBn7x7mvQH0qaLwtcJaj/S7SdrUqxAY7jlG+vzY/D2ryy6sriykmiuYmimRijIwwQR1qS5zukhbP/WMfap1c78e1QWfRz9KkT/WD/drSOxiyfdTc0CkNMkfqU3m3IjzkB8n88Ve1DUGmiLEjgVkTcySy9i/H0Bpbx8RsKL7sLGexySfWkBpKADWRZag+SNnNRIw8wbu/B/GnMwwkZbAzyfTtRIqx5Gzp0JPJ/8ArUFKLauRkFGIPUV0vh14Dpt3EzDzDlmU/wB3GP8AGueBaYltqnJ5GOnvSwsYrklGICkjIPUdMU4uwpRPa/FHh+1v/hbbXMdvGt1bWcE4dUAJAQbgT34JP4V47Yvjch9civojw6YNZ8EW0QOYJrZoD3wvK4/KvnRkez1F4JRtdHMbD0IOP50CPVbW+M0GmXCSK0d6kZnG7lZYcocjtuDBvwrY+JXhWz1OwfUYWji1KNGYg8faEVSSPqAOD+HpjzbStSeFYEdsxxTZUH+HfgH8OK77xVfNd251WCXfDNC0IQnmJtpyp+uSc/4CnYHLU8dtDjcKkiIYk/hUEJKs2auWURn3Kg3NkkgelOIMWm4OakdNhweopoqiD//Z', url: 'https://github.com/uaftkmao', main: true}
];
function setupAboutExtras() {
  var open = document.getElementById('coffee-open');
  var back = document.getElementById('coffee-back');
  var main = document.getElementById('about-main');
  var view = document.getElementById('coffee-view');
  if (open && back && main && view) {
    open.onclick = function () {
      main.hidden = true;
      view.hidden = false;
      back.focus();
    };
    back.onclick = function () {
      view.hidden = true;
      main.hidden = false;
      open.focus();
    };
  }
  var donateImage = document.getElementById('donate-qr');
  if (donateImage && !donateImage.getAttribute('src')) {
    donateImage.onerror = function () {
      donateImage.hidden = true;
      var note = document.getElementById('donate-qr-note');
      if (note) note.textContent = '收款码加载失败';
    };
    donateImage.src = '/api/donate/qr.png';
    var tabs = {wechat: document.getElementById('donate-tab-wechat'), alipay: document.getElementById('donate-tab-alipay')};
    function showDonate(kind) {
      donateImage.hidden = false;
      donateImage.src = kind === 'alipay' ? '/api/donate/alipay.png' : '/api/donate/qr.png';
      donateImage.alt = kind === 'alipay' ? '支付宝收款码' : '微信收款码';
      var note = document.getElementById('donate-qr-note');
      if (note) note.textContent = kind === 'alipay' ? '支付宝扫码支付' : '微信扫码支付';
      Object.keys(tabs).forEach(function (key) {
        if (!tabs[key]) return;
        tabs[key].classList.toggle('is-active', key === kind);
        tabs[key].setAttribute('aria-selected', key === kind ? 'true' : 'false');
      });
    }
    if (tabs.wechat) tabs.wechat.onclick = function () { showDonate('wechat'); };
    if (tabs.alipay) tabs.alipay.onclick = function () { showDonate('alipay'); };
  }
  var avatars = document.getElementById('contributor-avatars');
  if (avatars && !avatars.children.length) {
    CONTRIBUTORS.forEach(function (person) {
      var fallback = document.createElement('span');
      fallback.className = 'contributor-avatar' + (person.main ? ' is-main' : '');
      fallback.textContent = (person.name || '?').slice(0, 1).toUpperCase();
      fallback.setAttribute('role', 'img');
      fallback.setAttribute('aria-label', person.name || '贡献者');
      fallback.title = person.name || '';
      var wrap = fallback;
      if (person.url) {
        wrap = document.createElement('a');
        wrap.href = person.url; wrap.target = '_blank'; wrap.rel = 'noopener noreferrer';
        wrap.setAttribute('aria-label', (person.name || '贡献者') + ' 的 GitHub 主页');
        wrap.appendChild(fallback);
      }
      if (!person.avatar) { avatars.appendChild(wrap); return; }
      var img = document.createElement('img');
      img.className = 'contributor-avatar' + (person.main ? ' is-main' : '');
      img.alt = person.name || '贡献者';
      img.title = person.name || '';
      img.loading = 'lazy';
      // 本地无网时换成首字母圆，不留破图。
      img.onerror = function () { img.replaceWith(fallback); };
      img.src = person.avatar;
      if (person.url) { wrap.replaceChildren(img); avatars.appendChild(wrap); }
      else avatars.appendChild(img);
    });
    var more = document.createElement('span');
    more.className = 'contributor-avatar is-placeholder';
    more.textContent = '+';
    more.setAttribute('aria-hidden', 'true');
    avatars.appendChild(more);
  }
}
function saveWechatKey() {
  var input = document.getElementById('wx-key');
  var button = document.getElementById('wx-key-save');
  if (!input) return;
  var key = normalizeWechatKey(input.value);
  var problem = wechatKeyProblem(key);
  if (problem) { setWechatKeyStatus(problem, 'error'); input.focus(); return; }
  if (button) button.disabled = true;
  setWechatKeyStatus('正在保存…', '');
  api('/api/settings', {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({wechat_key: key})}).then(function (v) {
    if (!v || !v.ok) throw new Error((v && v.error) || '保存失败');
    input.value = '';
    wxKeySavedInSession = true;
    setWechatKeyStatus('已保存并生效（不回显内容）。', 'ok');
  }).catch(function (error) {
    var message = (error && error.message) || '保存失败';
    // 后端还没接 wechat_key 时会回「没有可保存的键」：说清楚是版本问题，别让人以为密钥填错了。
    if (message.indexOf('没有可保存的键') >= 0) {
      setWechatKeyStatus('这个版本还不能在页面里保存密钥。可以先用上面 .env 的办法，等更新后再回来。', 'error');
    } else {
      setWechatKeyStatus('保存失败：' + message, 'error');
    }
  }).then(function () { if (button) button.disabled = false; });
}
    api('/api/settings').then(function(v){document.getElementById('wx-enabled').checked=!!v.wechat_enabled;applyGroupPickerSettingsSnapshot('wechat',v);var keep=settingsUnsaved||{};var intervalInput=document.getElementById('wx-interval');if(!keep['wx-interval'])intervalInput.value=v.wechat_scan_interval_seconds||300;var dirInput=document.getElementById('wx-dir-input');if(dirInput&&!keep['wx-dir-input'])dirInput.value=typeof v.wechat_dir==='string'?v.wechat_dir:'';});
    // 微信数据目录：后端 POST /api/settings 的 wechat_dir，空=清空回到自动查找，保存后立即生效。
    function saveWechatDir(){
      var input=document.getElementById('wx-dir-input');
      var button=document.getElementById('wx-dir-save');
      if(!input)return;
      var value=String(input.value||'').trim();
      if(button)button.disabled=true;
      setWechatDirStatus('正在保存…','');
      api('/api/settings',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({wechat_dir:value})}).then(function(v){
        if(v&&v.ok===false)throw new Error(v.error||'保存失败');
        var saved=v&&typeof v.wechat_dir==='string'?v.wechat_dir:value;
        input.value=saved;
        // 已保存成功：标记清掉，下次重建设置页按服务端真值走，不把旧值当「未保存的编辑」。
        if(input.dataset)delete input.dataset.nhDirty;
        setWechatDirStatus(saved?'已保存，立即生效。':'已保存，立即生效。现在自动查找微信数据目录。','ok');
        // 目录换了，旧的群列表就不作数了：清掉并提示重新拉，避免对着上个目录的群去保存。
        var groupsBox=document.getElementById('wx-groups');
        if(groupsBox)groupsBox.textContent='数据目录已更换：点「拉取我的群」重新读取新目录里的群。已保存的白名单不会因此清空。';
        wxLoaded=false;
        refreshWechatStatus();
      }).catch(function(e){
        // 后端原文直接给用户看（例如「微信数据目录不存在：…」），别吞成通用失败。
        setWechatDirStatus('保存失败：'+String((e&&e.message)||e),'error');
      }).then(function(){if(button)button.disabled=false;});
    }
    document.getElementById('wx-dir-save').onclick=saveWechatDir;
    document.getElementById('wx-dir-input').addEventListener('keydown',function(event){if(event.key==='Enter'){event.preventDefault();saveWechatDir();}});
     function saveEnabledToggle(inputId,resultId,key,after){var input=document.getElementById(inputId),result=document.getElementById(resultId);input.addEventListener('change',function(){var enabled=input.checked;input.disabled=true;var payload={};payload[key]=enabled;api('/api/settings',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(payload)}).then(function(v){if(!v.ok)throw new Error(v.error||'保存失败');result.textContent=enabled?'已启用':'已关闭';if(after)after();}).catch(function(e){input.checked=!enabled;result.textContent='保存失败，已恢复原状态：'+e.message;}).then(function(){input.disabled=false;});});}
     saveEnabledToggle('wx-enabled','wx-result','wechat_enabled');
     // 钉钉勾选即存，和微信动作一致：以前只勾不点「保存钉钉设置」，后端仍是未启用，用户读作「未应用」。
     saveEnabledToggle('dt-enabled','dt-result','dingtalk_enabled',refreshDingtalkStatus);
    refreshWechatStatus();
    window.nhOnWxConnectSettled = function (job, live) {
      refreshWechatStatus();
      if (job && job.state === 'succeeded' && live) {
        var loadButton = document.getElementById('wx-load-groups');
        if (loadButton && !loadButton.disabled) loadButton.click();
      }
    };
    pollWxConnect(true);
    setupGroupPull({path:'/api/wechat/groups',boxId:'wx-groups',buttonId:'wx-load-groups',cancelButtonId:'wx-cancel-groups',idleButtonText:'读取群列表',busyButtonText:'读取中…',busyCopy:'正在读取微信群，首次可能耗时较长。',longWaitCopy:function(seconds){return '正在读取微信群（已耗时 '+seconds+' 秒）…';},render:renderWechatGroups,after:refreshWechatStatus});
    function scanWechat(){var button=document.getElementById('wx-scan-now');var retry=document.getElementById('wx-scan-retry');if(button)button.disabled=true;if(retry)retry.disabled=true;api('/api/wechat/scan',{method:'POST',body:'{}'}).then(function(v){var box=document.getElementById('wx-scan');var pRes=document.getElementById('wx-picker-result');if(v.started===false){var msg='';if(v.already_running){msg=v.message||'正在扫描中，请稍候';updateScanStatus('wechat');}else if(v.ok){wxScanHoldUntil=Date.now()+30000;msg=v.error||'请先勾选订阅群并启用微信';if(retry)retry.hidden=false;}else{wxScanHoldUntil=Date.now()+30000;msg='扫描失败：'+String(v.error||'未知原因')+(v.detail?'（'+v.detail+'）':'');if(retry)retry.hidden=false;}if(box)box.textContent=msg;if(pRes)pRes.textContent=msg;return;}if(!v.ok)throw new Error(v.error||'扫描失败');if(box)box.textContent='正在扫描…';if(pRes)pRes.textContent='已触发扫描。';updateScanStatus('wechat');}).catch(function(e){wxScanHoldUntil=Date.now()+30000;var msg='扫描失败：'+String((e&&e.message)||e);var box=document.getElementById('wx-scan');var pRes=document.getElementById('wx-picker-result');if(box)box.textContent=msg;if(pRes)pRes.textContent=msg;if(retry)retry.hidden=false;}).then(function(){if(button)button.disabled=false;if(retry)retry.disabled=false;refreshWechatStatus();});}
    var wxScanBtn=document.getElementById('wx-scan-now');if(wxScanBtn)wxScanBtn.onclick=scanWechat;
    var wxScanRetryBtn=document.getElementById('wx-scan-retry');if(wxScanRetryBtn)wxScanRetryBtn.onclick=scanWechat;
    wechatScanTimer = setInterval(function(){updateScanStatus('wechat');},1500);
    document.getElementById('wx-connect').onclick=connectWechat;
    var _wks=document.getElementById('wx-key-save');if(_wks)_wks.onclick=saveWechatKey;
    var _wk=document.getElementById('wx-key');if(_wk)_wk.addEventListener('keydown',function(event){if(event.key==='Enter'){event.preventDefault();saveWechatKey();}});
document.getElementById('wx-save').onclick=function(){var button=this;var interval=parseInt(document.getElementById('wx-interval').value,10);var intervalClamped=false;if(!interval){interval=300;}if(interval<30){interval=30;intervalClamped=true;}var body={wechat_enabled:document.getElementById('wx-enabled').checked,wechat_scan_interval_seconds:interval};if(button)button.disabled=true;var result=document.getElementById('wx-result');if(result)result.textContent='正在保存…';api('/api/settings',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)}).then(function(v){if(!v||!v.ok)throw new Error((v&&v.error)||'保存失败');if(result)result.textContent=intervalClamped?'扫描间隔已按最小值 30 秒保存。':'扫描间隔已保存。';refreshWechatStatus();}).catch(function(e){if(result)result.textContent='保存失败：'+((e&&e.message)||e);}).then(function(){if(button)button.disabled=false;});};
    function renderChaoxingStatus(v){
      var status=document.getElementById('cx-status');
      var pill=document.getElementById('cx-status-pill');
      var valBtn=document.getElementById('cx-validate');
      var has=!!(v&&v.has_cookie), expired=!!(v&&v.expired);
      if(pill){pill.textContent=expired?'凭证过期':(has?'已接入':'未接入');pill.dataset.state=expired?'bad':(has?'ok':'idle');}
      if(valBtn)valBtn.hidden=!has;
      if(!status)return;
      if(expired){status.textContent='登录凭证已过期，请重新接入。';status.dataset.state='error';}
      else if(has){status.textContent=v.last_sync_at?('上次同步 '+v.last_sync_at):'凭证有效';status.dataset.state='ok';}
      else{status.textContent='';status.dataset.state='';}
    }
    settingsRefreshHandlers.chaoxing=function(){api('/api/chaoxing/status').then(renderChaoxingStatus).catch(function(){});};
    api('/api/settings').then(function(v){var en=document.getElementById('cx-enabled');if(en)en.checked=!!v.chaoxing_enabled;applyGroupPickerSettingsSnapshot('cx',v);renderChaoxingStatus(v.chaoxing_status||(v.chaoxing_cookie&&{has_cookie:!!v.chaoxing_cookie.has_cookie})||{});});
    saveEnabledToggle('cx-enabled','cx-result','chaoxing_enabled',settingsRefreshHandlers.chaoxing);
    function cxFailureNote(category,source,nextStep){if(category==='decrypt_failed')return chaoxingCategoryHelp(category,source)+' '+cxManualNextStep();return chaoxingCategoryHelp(category,source)+(nextStep?' '+nextStep:'');}
    function chaoxingCategoryHelp(category,source){var browser=cxBrowserName(source);if(category==='browser_locked')return browser+' 数据被占用，请完全退出该浏览器后重试。';if(category==='no_chaoxing_cookie')return '未在 '+browser+' 中检测到学习通登录状态，请先登录学习通网页后再试。';if(category==='decrypt_failed')return '当前浏览器限制自动读取登录状态，请改用下方手动填入凭证。';return '未检测到 '+browser+' 的登录信息，请先在浏览器中登录学习通。';}
    function renderCxAttempts(rows){var box=document.getElementById('cx-auto-attempts');if(!box)return;box.textContent='';(rows||[]).forEach(function(row){if(row.ok)return;var item=document.createElement('li');item.textContent=cxBrowserName(row.source)+'：'+(row.error||chaoxingCategoryHelp(row.category,row.source));box.appendChild(item);});}
    document.getElementById('cx-auto-cred').onclick=function(){var button=this;button.disabled=true;var note=document.getElementById('cx-auto-result');var done=function(){button.disabled=false;};try{if(note){note.textContent='正在检测浏览器登录状态…';note.dataset.state='';}api('/api/chaoxing/auto_cookie',{method:'POST',headers:{'Content-Type':'application/json'},body:'{}',timeoutMs:120000}).then(function(v){renderCxAttempts(v.attempts||[]);if(!v.ok){if(note){note.textContent=cxFailureNote(v.category,v.source,v.next_step);note.dataset.state='error';}return;}if(note){note.textContent='已通过 '+cxBrowserName(v.source)+' 接入，检测到 '+(v.courses||0)+' 门课程。';note.dataset.state='ok';}var en=document.getElementById('cx-enabled');if(en)en.checked=true;api('/api/settings').then(function(s){applyGroupPickerSettingsSnapshot('cx',s);renderChaoxingStatus(s.chaoxing_status||{has_cookie:true});});}).catch(function(e){if(note){note.textContent='自动读取失败：'+e.message+'。可展开下方「手动填入凭证」。';note.dataset.state='error';}}).then(done,done);}catch(e){if(note){note.textContent='自动读取未能启动，请重试。';note.dataset.state='error';}done();}};

  var themeBox = document.createElement('section'); themeBox.className='surface hosting-settings'; themeBox.dataset.settingAnchor='appearance';
  themeBox.innerHTML='<h2 class="section-title">主题与外观</h2>'
    +'<fieldset id="pref-font-scale" class="theme-choice-list"><legend>字号</legend>'
    +'<label class="theme-option"><input name="pref-font-scale" type="radio" value="default"><span class="theme-option-body"><strong>标准</strong></span></label>'
    +'<label class="theme-option"><input name="pref-font-scale" type="radio" value="large"><span class="theme-option-body"><strong>偏大</strong></span></label>'
    +'<label class="theme-option"><input name="pref-font-scale" type="radio" value="xlarge"><span class="theme-option-body"><strong>很大</strong></span></label>'
    +'<p id="pref-font-scale-note" class="setting-note"></p></fieldset>'
    +'<fieldset id="pref-theme" class="theme-choice-list"><legend>主题</legend>'
    +'<label class="theme-option"><input name="pref-theme" type="radio" value="auto"><span class="theme-option-body"><strong>跟随系统</strong></span></label>'
    +'<label class="theme-option"><input name="pref-theme" type="radio" value="light"><span class="theme-option-body"><strong>浅色</strong></span></label>'
    +'<label class="theme-option"><input name="pref-theme" type="radio" value="dark"><span class="theme-option-body"><strong>深色</strong></span></label>'
    +'<p id="pref-theme-note" class="setting-note"></p></fieldset>'
    +'<label class="field"><span>概览称呼</span><input id="pref-display-name" class="input" type="text" placeholder="同学" maxlength="12" autocomplete="off"></label>'
    +'<fieldset class="preference-list local-preferences"><legend>界面动效</legend><label class="preference"><input id="pref-motion-enabled" type="checkbox"><span><strong>界面动效</strong><small id="pref-motion-note"></small></span></label></fieldset>'
    +'<fieldset id="pref-accent" class="theme-choice-list"><legend>强调色</legend>'
    +'<div class="accent-swatches" role="radiogroup" aria-label="强调色">'
    +'<button type="button" class="accent-swatch" role="radio" aria-checked="true" data-accent="#3466F5" aria-label="晴空蓝" title="晴空蓝" style="background:#3466F5"></button>'
    +'<button type="button" class="accent-swatch" role="radio" aria-checked="false" data-accent="#8B5E74" aria-label="梅紫" title="梅紫" style="background:#8B5E74"></button>'
    +'<button type="button" class="accent-swatch" role="radio" aria-checked="false" data-accent="#0D8867" aria-label="海盐青" title="海盐青" style="background:#0D8867"></button>'
    +'<button type="button" class="accent-swatch" role="radio" aria-checked="false" data-accent="#5E7B8B" aria-label="黛蓝" title="黛蓝" style="background:#5E7B8B"></button>'
    +'<button type="button" class="accent-swatch" role="radio" aria-checked="false" data-accent="#4F63D2" aria-label="靛蓝" title="靛蓝" style="background:#4F63D2"></button>'
    +'</div></fieldset>'
    +'<fieldset id="pref-notice-tint" class="theme-choice-list"><legend>通知卡片底色</legend>'
    +'<div class="accent-swatches" role="radiogroup" aria-label="通知卡片底色">'
    +'<button type="button" class="accent-swatch" role="radio" aria-checked="true" data-tint="" aria-label="默认" title="默认" style="background:var(--paper-raise)"></button>'
    +'<button type="button" class="accent-swatch" role="radio" aria-checked="false" data-tint="#3466F5" aria-label="晴空蓝" title="晴空蓝" style="background:color-mix(in srgb,#3466F5 30%,var(--paper-raise))"></button>'
    +'<button type="button" class="accent-swatch" role="radio" aria-checked="false" data-tint="#8B5E74" aria-label="梅紫" title="梅紫" style="background:color-mix(in srgb,#8B5E74 30%,var(--paper-raise))"></button>'
    +'<button type="button" class="accent-swatch" role="radio" aria-checked="false" data-tint="#0D8867" aria-label="海盐青" title="海盐青" style="background:color-mix(in srgb,#0D8867 30%,var(--paper-raise))"></button>'
    +'<button type="button" class="accent-swatch" role="radio" aria-checked="false" data-tint="#5E7B8B" aria-label="黛蓝" title="黛蓝" style="background:color-mix(in srgb,#5E7B8B 30%,var(--paper-raise))"></button>'
    +'<button type="button" class="accent-swatch" role="radio" aria-checked="false" data-tint="#4F63D2" aria-label="靛蓝" title="靛蓝" style="background:color-mix(in srgb,#4F63D2 30%,var(--paper-raise))"></button>'
    +'</div></fieldset>';
  root.appendChild(themeBox); initFontScalePreference(); initThemePreference(); initAccentPreference(); initNoticeTintPreference();
  var hostingBox = document.createElement('div'); hostingBox.className='hosting-settings hosting-panel'; hostingBox.dataset.settingAnchor='hosting';
  hostingBox.innerHTML='<h2 class="section-title">托管设置</h2><div id="hosting-status" class="hosting-status" role="status" aria-live="polite">正在读取状态…</div><div class="hosting-actions hosting-actions-main"><button id="hosting-start" class="btn primary" type="button">开始托管</button><button id="hosting-stop" class="btn" type="button">结束托管</button></div><p id="hosting-result" role="status" aria-live="polite"></p><h3 class="settings-group-title">启动与浮球</h3><div class="settings-rows"><label class="field"><span>启动小诺时自动开始托管</span><input id="pref-auto_on_start" type="checkbox"></label><label class="field"><span>开机自动启动小诺</span><input id="pref-autostart" type="checkbox"></label><label class="field"><span>桌面待办浮球</span><input id="pref-floatball-enabled" type="checkbox"></label></div><h3 class="settings-group-title">历史回溯</h3><div class="settings-rows"><label class="field"><span>启动时自动补收历史消息<small>下次启动生效</small></span><input id="pref-catchup-enabled" type="checkbox" disabled></label><label class="field"><span>回溯天数</span><input id="pref-catchup-days" type="number" disabled min="1" max="365" step="1" value="1" placeholder="1–365" aria-label="启动时自动回溯最近多少天"></label><div class="settings-row-actions"><button id="pref-catchup-save" class="btn" type="button" disabled>保存回溯设置</button><p id="pref-catchup-result" role="status" aria-live="polite"></p></div></div>';

  // 第三方通知渠道下架名单（与后端 config.DISABLED_PUSH_CHANNELS 同步）：
  // 名单里的渠道设置入口隐藏，表单代码保留；恢复上线时从两边名单移除对应 id。
  // 五个渠道全在名单里时，整个「通知渠道」面板和导航入口都不显示。
  var DISABLED_PUSH_CHANNELS = ['wecom', 'wxpusher', 'serverchan', 'pushplus', 'custom'];
  var PUSH_CHANNELS_ALL_DISABLED = ['wecom', 'wxpusher', 'serverchan', 'pushplus', 'custom']
    .every(function (key) { return DISABLED_PUSH_CHANNELS.indexOf(key) >= 0; });
  var pushPanel = document.createElement('section');
  pushPanel.className = 'surface hosting-settings';
  pushPanel.dataset.settingAnchor = 'push';
  pushPanel.innerHTML = '<h2 class="section-title">通知渠道</h2>'
    + '<div class="group-entry"><div class="group-entry-text"><strong>推送渠道</strong>'
    + '<span id="push-entry-summary" role="status" aria-live="polite">正在读取已配置的渠道…</span></div>'
    + '<button id="push-open-manager" class="btn primary" type="button" aria-haspopup="dialog" aria-controls="push-manager-dialog">管理推送渠道</button></div>'
    + '<p id="push-result" role="status" aria-live="polite"></p>'
    + '<div id="push-manager-dialog" class="group-picker-dialog" role="dialog" aria-modal="true" aria-labelledby="push-manager-title" hidden>'
    + '<section class="group-picker-card push-manager-card" aria-labelledby="push-manager-title">'
    + '<div class="group-picker-head"><div class="panel-heading"><h2 id="push-manager-title">管理推送渠道</h2></div>'
    + '<button id="push-manager-close" class="btn" type="button" aria-label="关闭推送渠道管理">关闭</button></div>'
    + '<p class="setting-note">提醒怎么送到手机。已配置的渠道在下面管理；添加新渠道时选一种填好保存。</p>'
    + '<div id="push-configured"></div>'
    + '<div class="push-tabs" role="tablist" aria-label="选择要添加或编辑的渠道">'
    + '<button type="button" class="push-tab" role="tab" data-push-tab="wecom" aria-selected="true">企业微信机器人（推荐）</button>'
    + '<button type="button" class="push-tab" role="tab" data-push-tab="wxpusher" aria-selected="false">WxPusher</button>'
    + '<button type="button" class="push-tab" role="tab" data-push-tab="serverchan" aria-selected="false">Server 酱</button>'
    + '<button type="button" class="push-tab" role="tab" data-push-tab="pushplus" aria-selected="false">PushPlus</button>'
    + '<button type="button" class="push-tab" role="tab" data-push-tab="custom" aria-selected="false">钉钉 / 飞书群机器人</button>'
    + '</div>'
    + '<fieldset class="preference-list" id="push-settings"><legend class="sr-only">提醒怎么送到手机</legend>'
    + '<section class="push-channel" data-channel="wecom" data-push-panel="wecom"></section>'
    + '<section class="push-channel" data-channel="wxpusher" data-push-panel="wxpusher" hidden><p class="setting-note">推到微信：点「获取密钥」扫码登录，创建应用后把应用密钥和 UID 贴到下面。</p><ol class="push-steps"><li>点「获取密钥」扫码登录。</li><li>点「应用管理」→「创建应用」，类型选「标准推送」，复制「应用密钥」贴到下面。</li><li>用接收人的微信扫码关注应用，再到「用户管理」复制 UID_ 开头的值，贴到第二格。</li></ol><label class="preference"><span><strong>应用密钥</strong><a class="push-help" data-help="wxpusher" target="_blank" rel="noreferrer">获取密钥</a></span><input id="push-wxpusher_key" type="text" autocomplete="off" spellcheck="false" aria-label="WxPusher 应用密钥"></label><label class="preference"><span><strong>我的 UID</strong><small>「用户管理」里 UID_ 开头的值，多个用逗号分隔。</small></span><input id="push-wxpusher_uids" type="text" autocomplete="off" spellcheck="false" aria-label="WxPusher UID"></label><p class="setting-note">群发（可选）</p><label class="preference"><span><strong>话题 ID</strong></span><input id="push-wxpusher_topic_ids" type="text" autocomplete="off" spellcheck="false" aria-label="WxPusher 话题 ID"></label></section>'
    + '<section class="push-channel" data-channel="serverchan" data-push-panel="serverchan" hidden><ol class="push-steps"><li>点「获取密钥」扫码登录。</li><li>登录后复制页面上的密钥，贴到下面。</li></ol><label class="preference"><span><strong>密钥</strong><a class="push-help" data-help="serverchan" target="_blank" rel="noreferrer">获取密钥</a></span><input id="push-serverchan_keys" type="text" autocomplete="off" spellcheck="false" aria-label="Server 酱密钥"></label></section>'
    + '<section class="push-channel" data-channel="pushplus" data-push-panel="pushplus" hidden><ol class="push-steps"><li>点「获取密钥」扫码登录。</li><li>进「一对一消息」页面，复制「用户密钥」贴到下面。</li></ol><label class="preference"><span><strong>用户密钥</strong><a class="push-help" data-help="pushplus" target="_blank" rel="noreferrer">获取密钥</a></span><input id="push-pushplus_key" type="text" autocomplete="off" spellcheck="false" aria-label="PushPlus 用户密钥"></label></section>'
    + '<section class="push-channel" data-channel="custom" data-push-panel="custom" hidden><ol class="push-steps"><li>打开要收提醒的群 → 群设置 → 群机器人 → 添加机器人，复制地址。</li><li>把地址整段贴到下面。</li><li>钉钉开了「加签」就写成「地址|SEC密钥」。</li></ol><label class="preference"><span><strong>机器人地址</strong><small>支持钉钉、飞书群机器人。</small></span><input id="push-robot-urls" type="text" autocomplete="off" spellcheck="false" aria-label="机器人地址"></label></section>'
    + '<div class="hosting-actions"><button id="push-save" class="btn primary" type="button">保存</button><button id="push-test" class="btn" type="button">发一条测试消息</button></div>'
    + '</fieldset></section></div>';
  root.appendChild(pushPanel);
  if (PUSH_CHANNELS_ALL_DISABLED) pushPanel.hidden = true;
  var wecomPanel = document.createElement('section');
  wecomPanel.className = 'surface hosting-settings';
  wecomPanel.innerHTML = '<h2 class="section-title">企业微信机器人</h2>'
    + '<p class="setting-note">智能机器人负责对话，自建应用负责主动提醒。</p>'
    + '<div class="wecom-badges" role="status" aria-live="polite">'
    + '<span class="wecom-badge" id="wecom-badge-link" data-state="pending">长连接 · 读取中</span>'
    + '<span class="wecom-badge" id="wecom-badge-model" data-state="pending">对话模型 · 读取中</span>'
    + '<span class="wecom-badge" id="wecom-badge-kb" data-state="pending">知识库 · 读取中</span>'
    + '</div>'
    + '<p id="wecom-status" class="sr-only" role="status" aria-live="polite">正在读取状态…</p>'
    + '<div class="push-tabs wecom-tabs" role="tablist" aria-label="企业微信机器人设置">'
    + '<button type="button" class="push-tab" role="tab" data-wecom-tab="config" aria-selected="true">接入配置</button>'
    + '<button type="button" class="push-tab" role="tab" data-wecom-tab="test" aria-selected="false">对话测试</button>'
    + '<button type="button" class="push-tab" role="tab" data-wecom-tab="budget" aria-selected="false">检索与预算</button>'
    + '<button type="button" class="push-tab" role="tab" data-wecom-tab="persona" aria-selected="false">人设 / 知识库 / 记忆</button></div>'
    + '<section class="wecom-sec" data-wecom-panel="config"><div class="wecom-sec-body">'
    + '<h4 class="settings-group-title">长连接（推荐，无需公网）</h4><p class="setting-note">企业微信后台建机器人时选「使用长连接」，填机器人 ID 和密钥就行，下面的回调配置不用填。</p><div class="settings-rows">'
    + '<label class="field"><span>机器人 ID</span><input id="wecom-bot-id" type="text" autocomplete="off" spellcheck="false" placeholder="aib…" aria-label="机器人 ID"></label>'
    + '<label class="field"><span>机器人密钥</span><input id="wecom-bot-secret" type="text" autocomplete="off" spellcheck="false" placeholder="留空=不改" aria-label="机器人密钥"></label>'
    + '<label class="field"><span>接入方式</span><select id="wecom-mode" aria-label="接入方式"><option value="auto">自动（填了 ID 用长连接）</option><option value="longconn">只用长连接</option><option value="callback">只用回调</option></select></label>'
    + '</div><h4 class="settings-group-title">URL 回调（需要公网）</h4><p class="setting-note">没有固定公网地址，或后台已配回调时再用。</p><div class="settings-rows">'
    + '<label class="field"><span>智能机器人密钥</span><input id="wecom-ai-secret" type="text" autocomplete="off" placeholder="留空=不改" aria-label="智能机器人密钥"></label>'
    + '<label class="field"><span>EncodingAESKey</span><input id="wecom-ai-aes" type="text" autocomplete="off" placeholder="留空=不改" aria-label="EncodingAESKey"></label>'
    + '<label class="field"><span>企业 ID（CorpID）</span><input id="wecom-corp" type="text" autocomplete="off" placeholder="自建应用填这里" aria-label="CorpID"></label>'
    + '<label class="field"><span>应用 AgentId / Secret</span><input id="wecom-agent" type="text" placeholder="AgentId" aria-label="AgentId"><input id="wecom-secret" type="text" autocomplete="off" placeholder="Secret 留空=不改" aria-label="Secret"></label>'
    + '<label class="field"><span>群提醒地址</span><input id="wecom-group-url" type="text" autocomplete="off" placeholder="企业微信群机器人地址" aria-label="群提醒地址"></label>'
    + '<div class="settings-row-actions"><button id="wecom-config-save" class="btn primary" type="button">保存接入配置</button><button id="wecom-test-conn" class="btn" type="button">测试连接</button></div>'
    + '</div></div></section>'
    + '<section class="wecom-sec" data-wecom-panel="test" hidden><div class="wecom-sec-body"><div class="settings-rows">'
    + '<label class="field"><span>用户 ID</span><input id="wecom-user" type="text" value="test_user" aria-label="企业微信用户 ID"></label>'
    + '<label class="field"><span>群 ID（留空=私聊）</span><input id="wecom-chat" type="text" aria-label="企业微信群 ID"></label>'
    + '<label class="field"><span>消息</span><input id="wecom-text" type="text" value="我有什么待办" aria-label="测试消息"></label>'
    + '<div class="settings-row-actions"><button id="wecom-test" class="btn primary" type="button">发测试消息</button><button id="wecom-refresh" class="btn" type="button">刷新状态</button></div>'
    + '</div></div></section>'
    + '<section class="wecom-sec" data-wecom-panel="budget" hidden><div class="wecom-sec-body">'
    + '<p class="setting-note">控制每轮对话带多少历史、记忆和知识库内容，保存后立即生效。</p><div class="settings-rows">'
    + '<label class="field"><span>历史消息条数（2–50）</span><input id="wecom-budget-context" type="number" min="2" max="50" step="1" aria-label="历史消息条数"></label>'
    + '<label class="field"><span>私有记忆条数（0–30）</span><input id="wecom-budget-mem-private" type="number" min="0" max="30" step="1" aria-label="私有记忆条数"></label>'
    + '<label class="field"><span>群记忆条数（0–30）</span><input id="wecom-budget-mem-group" type="number" min="0" max="30" step="1" aria-label="群记忆条数"></label>'
    + '<label class="field"><span>知识库片段条数（0–20）</span><input id="wecom-budget-kb" type="number" min="0" max="20" step="1" aria-label="知识库片段条数"></label>'
    + '<label class="field"><span>单条片段字数（100–4000）</span><input id="wecom-budget-kbchars" type="number" min="100" max="4000" step="50" aria-label="单条片段字数"></label>'
    + '<label class="field"><span>单轮输出上限（100–4000）</span><input id="wecom-budget-output" type="number" min="100" max="4000" step="50" aria-label="单轮输出上限"></label>'
    + '<label class="field"><span>工具循环次数（1–10）</span><input id="wecom-budget-tools" type="number" min="1" max="10" step="1" aria-label="工具循环次数"></label>'
    + '<div class="settings-row-actions"><button id="wecom-budget-save" class="btn primary" type="button">保存参数</button></div>'
    + '</div></div></section>'
    + '<section class="wecom-sec" data-wecom-panel="persona" hidden><div class="wecom-sec-body"><div class="settings-rows">'
    + '<label class="field"><span>人设提示词</span><input id="wecom-persona" type="text" placeholder="例如：说话像朋友，别客套" aria-label="人设提示词"></label>'
    + '<div class="settings-row-actions"><button id="wecom-persona-save" class="btn" type="button">保存人设</button><button id="wecom-memory-clear" class="btn" type="button">清空我的记忆</button></div>'
    + '<label class="field"><span>知识库标题</span><input id="wecom-kb-title" type="text" placeholder="例如：体测规定" aria-label="知识库标题"></label>'
    + '<label class="field"><span>知识库内容</span><textarea id="wecom-kb-content" rows="4" placeholder="粘贴文档内容"></textarea></label>'
    + '<div class="settings-row-actions"><button id="wecom-kb-add" class="btn" type="button">加入我的知识库</button><button id="wecom-kb-sync" class="btn" type="button">同步通知/待办</button></div>'
    + '</div></div></section>'
    + '<pre id="wecom-output" class="setting-note" style="white-space:pre-wrap"></pre>';
  // 企业微信不再单开一张卡：放进「管理推送渠道」弹窗的企业微信页签。
  wecomPanel.removeAttribute('data-setting-anchor');
  wecomPanel.className = 'wecom-embed';
  (function embedWecomIntoPush(){
    var slot = document.querySelector('[data-push-panel="wecom"]');
    if (!slot) return;
    var title = wecomPanel.querySelector('.section-title');
    if (title) title.remove();
    slot.appendChild(wecomPanel);
  })();
  function selectPushTab(key) {
    document.querySelectorAll('[data-push-tab]').forEach(function (tab) {
      var on = tab.dataset.pushTab === key;
      tab.setAttribute('aria-selected', on ? 'true' : 'false');
      tab.classList.toggle('is-active', on);
    });
    document.querySelectorAll('[data-push-panel]').forEach(function (panel) {
      panel.hidden = panel.dataset.pushPanel !== key;
    });
  }
  function selectWecomTab(key) {
    document.querySelectorAll('[data-wecom-tab]').forEach(function (tab) {
      var on = tab.dataset.wecomTab === key;
      tab.setAttribute('aria-selected', on ? 'true' : 'false');
      tab.classList.toggle('is-active', on);
    });
    document.querySelectorAll('[data-wecom-panel]').forEach(function (panel) {
      panel.hidden = panel.dataset.wecomPanel !== key;
    });
  }
  function openPushManager(tabKey) {
    var dialog = document.getElementById('push-manager-dialog');
    if (!dialog) return;
    dialog.hidden = false;
    document.body.classList.add('group-picker-open');
    selectPushTab(tabKey || 'wecom');
    var close = document.getElementById('push-manager-close');
    if (close && typeof close.focus === 'function') close.focus({preventScroll: true});
  }
  function closePushManager() {
    var dialog = document.getElementById('push-manager-dialog');
    if (!dialog || dialog.hidden) return;
    dialog.hidden = true;
    if (!anyGroupPickerOpen()) document.body.classList.remove('group-picker-open');
    var opener = document.getElementById('push-open-manager');
    if (opener && typeof opener.focus === 'function') opener.focus({preventScroll: true});
  }
  document.getElementById('push-open-manager').onclick = function () { openPushManager(); };
  document.getElementById('push-manager-close').onclick = closePushManager;
  document.getElementById('push-manager-dialog').addEventListener('click', function (event) {
    if (event.target === this) closePushManager();
    var tab = event.target.closest ? event.target.closest('[data-push-tab]') : null;
    if (tab) { selectPushTab(tab.dataset.pushTab); return; }
    var wtab = event.target.closest ? event.target.closest('[data-wecom-tab]') : null;
    if (wtab) selectWecomTab(wtab.dataset.wecomTab);
  });
  document.addEventListener('keydown', function (event) {
    var dialog = document.getElementById('push-manager-dialog');
    if (event.key === 'Escape' && dialog && !dialog.hidden) { event.preventDefault(); closePushManager(); }
  });
  function wecomUserId(){var node=document.getElementById('wecom-user');return node?node.value.trim():'';}
  function fillWecomBudget(b){if(!b)return;var map={context:'context_messages','mem-private':'memory_private','mem-group':'memory_group',kb:'kb_chunks',kbchars:'kb_chunk_chars',output:'max_tokens',tools:'tool_rounds'};Object.keys(map).forEach(function(k){var el=document.getElementById('wecom-budget-'+k);if(el&&b[map[k]]!=null)el.value=b[map[k]];});}
  function wecomOut(text){var node=document.getElementById('wecom-output');if(node)node.textContent=text;}
  function wecomBadge(id,state,label){var el=document.getElementById(id);if(!el)return;el.setAttribute('data-state',state);el.textContent=label;}
  function refreshWecomStatus(){api('/api/wecom/status').then(function(v){fillWecomBudget(v.budget);var lc=v.longconn||{};var lcMap={online:['ok','已连接'],connecting:['pending','连接中'],reconnecting:['warn','重连中'],error:['bad','出错'],stopped:['warn','已停止'],idle:['warn','未启动']};var link=v.longconn_ready?(lcMap[lc.state]||['warn',lc.state||'未知']):['warn','未填'];wecomBadge('wecom-badge-link',link[0],'长连接 · '+link[1]);wecomBadge('wecom-badge-model',v.llm_configured?'ok':'bad',v.llm_configured?'对话模型 · 可用':'对话模型 · 未设置');wecomBadge('wecom-badge-kb',v.embedding_available?'ok':'warn',v.embedding_available?'知识库 · 语义检索':'知识库 · 仅关键词');var node=document.getElementById('wecom-status');if(node)node.textContent='接入方式：'+(v.mode==='longconn'?'长连接':'回调')+'；长连接：'+link[1]+(lc.error?'（'+lc.error+'）':'')+(lc.messages?'，已回复 '+lc.messages+' 条':'')+'；自建应用：'+(v.app_configured?'已设置':'未设置')+'；群提醒：'+(v.group_webhook_configured?'已设置':'未设置');}).catch(function(e){wecomBadge('wecom-badge-link','bad','长连接 · 读取失败');var node=document.getElementById('wecom-status');if(node)node.textContent='状态读取失败：'+e.message;});}
  document.getElementById('wecom-config-save').onclick=function(){var body={wecom_ai_token:(document.getElementById('wecom-ai-secret')||{}).value||'',wecom_ai_aes_key:(document.getElementById('wecom-ai-aes')||{}).value||'',wecom_corp_id:(document.getElementById('wecom-corp')||{}).value||'',wecom_agent_id:(document.getElementById('wecom-agent')||{}).value||'',wecom_secret:(document.getElementById('wecom-secret')||{}).value||'',wecom_webhook_url:(document.getElementById('wecom-group-url')||{}).value||'',wecom_bot_id:(document.getElementById('wecom-bot-id')||{}).value||'',wecom_bot_secret:(document.getElementById('wecom-bot-secret')||{}).value||'',wecom_mode:(document.getElementById('wecom-mode')||{}).value||'auto',wecom_ai_enabled:true};api('/api/wecom/config',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)}).then(function(v){wecomOut(v.ok?(v.restart_required?'已保存，需要重启小诺生效':'已保存，立即生效'):'保存失败：'+(v.error||''));if(v.ok&&typeof refreshPushState==='function')refreshPushState();refreshWecomStatus();}).catch(function(e){wecomOut('保存失败：'+e.message);});};
  document.getElementById('wecom-refresh').onclick=refreshWecomStatus;
  document.getElementById('wecom-test-conn').onclick=function(){var button=this;button.disabled=true;wecomOut('正在用当前填写的凭证连接…');api('/api/wecom/test',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({bot_id:(document.getElementById('wecom-bot-id')||{}).value||'',bot_secret:(document.getElementById('wecom-bot-secret')||{}).value||''})}).then(function(v){var a=v.auth||{};wecomOut(a.ok?'连接成功，凭证可用。':'连接失败：'+(a.error||'未知原因'));refreshWecomStatus();}).catch(function(e){wecomOut('测试失败：'+e.message);}).then(function(){button.disabled=false;});};
  document.getElementById('wecom-test').onclick=function(){var button=this;button.disabled=true;api('/api/wecom/chat/test',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({user_id:wecomUserId(),chat_id:(document.getElementById('wecom-chat')||{}).value||'',text:(document.getElementById('wecom-text')||{}).value||''})}).then(function(v){wecomOut(v.reply||JSON.stringify(v));}).catch(function(e){wecomOut('测试失败：'+e.message);}).then(function(){button.disabled=false;});};
  document.getElementById('wecom-persona-save').onclick=function(){api('/api/wecom/personas',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({user_id:wecomUserId(),system_prompt:(document.getElementById('wecom-persona')||{}).value||''})}).then(function(v){wecomOut(v.ok?'人设已保存':'保存失败：'+(v.error||''));}).catch(function(e){wecomOut('保存失败：'+e.message);});};
  document.getElementById('wecom-kb-add').onclick=function(){api('/api/wecom/kb/documents',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({user_id:wecomUserId(),title:(document.getElementById('wecom-kb-title')||{}).value||'',content:(document.getElementById('wecom-kb-content')||{}).value||''})}).then(function(v){wecomOut(v.ok?('已加入，切块 '+v.chunks):'加入失败：'+(v.error||''));}).catch(function(e){wecomOut('加入失败：'+e.message);});};
  document.getElementById('wecom-kb-sync').onclick=function(){api('/api/wecom/kb/sync',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({user_id:wecomUserId()})}).then(function(v){wecomOut(v.ok?('已同步切块 '+v.chunks):'同步失败：'+(v.error||''));}).catch(function(e){wecomOut('同步失败：'+e.message);});};
  document.getElementById('wecom-memory-clear').onclick=function(){api('/api/wecom/memory/clear',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({user_id:wecomUserId()})}).then(function(v){wecomOut(v.ok?('已清空 '+v.removed+' 条记忆'):'清空失败：'+(v.error||''));}).catch(function(e){wecomOut('清空失败：'+e.message);});};
  document.getElementById('wecom-budget-save').onclick=function(){var button=this;button.disabled=true;function num(id){var el=document.getElementById(id);return el?Number(el.value||0):0;}var body={wecom_context_messages:num('wecom-budget-context'),wecom_memory_private:num('wecom-budget-mem-private'),wecom_memory_group:num('wecom-budget-mem-group'),wecom_kb_chunks:num('wecom-budget-kb'),wecom_kb_chunk_chars:num('wecom-budget-kbchars'),wecom_max_tokens:num('wecom-budget-output'),wecom_tool_rounds:num('wecom-budget-tools')};api('/api/wecom/config',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)}).then(function(v){wecomOut(v.ok?(v.restart_required?'已保存，需要重启小诺生效':'已保存，立即生效'):'保存失败：'+(v.error||''));refreshWecomStatus();}).catch(function(e){wecomOut('保存失败：'+e.message);}).then(function(){button.disabled=false;});};
  if (DISABLED_PUSH_CHANNELS.indexOf('wecom') < 0) refreshWecomStatus();
  root.appendChild(hostingBox);
  setupAboutExtras();
   var motionToggle = document.getElementById('pref-motion-enabled');
  motionToggle.checked = !motionPreferencePaused;
  motionToggle.addEventListener('change', function () { setMotionPreference(motionToggle.checked); });
  var displayName = document.getElementById('pref-display-name');
  try { displayName.value = localStorage.getItem('noti.displayName') || ''; }
  catch (_) { displayName.disabled = true; }
  displayName.onchange = function () {
    try { localStorage.setItem('noti.displayName', displayName.value.trim()); }
    catch (_) { showFeedback('浏览器未能保存称呼', 'error'); }
    if (window.NotiBoard) window.NotiBoard.updateDate();
  };
  updateMotionNote();
  // 桌面浮球开关：勾选即存（POST /api/settings {floatball_enabled}），存进本机 .env 并热生效。
  // 契约归后端（webapp.py 的 settings 路由），这里只按字段名读写；不进 preferenceNames 批处理
  // （那套带「保存设置」按钮语义，和勾选即存冲突）。失败走 showFeedback，不再占独立一行。
  var floatballToggle = document.getElementById('pref-floatball-enabled');
  var floatballSaved = false;
  if (floatballToggle) {
    api('/api/settings').then(function (values) {
      floatballSaved = !!(values && values.floatball_enabled);
      floatballToggle.checked = floatballSaved;
    }).catch(function () {});
    floatballToggle.addEventListener('change', function () {
      var enabled = floatballToggle.checked;
      floatballToggle.disabled = true;
      api('/api/settings', {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({floatball_enabled: enabled})}).then(function (result) {
        if (!result || !result.ok) throw new Error((result && result.error) || '保存失败');
        floatballSaved = result.floatball_enabled !== undefined ? !!result.floatball_enabled : enabled;
        showFeedback('桌面浮球已' + (floatballSaved ? '打开' : '关闭'), 'success');
      }).catch(function (error) {
        floatballToggle.checked = floatballSaved;
        showFeedback('桌面浮球设置未保存：' + String((error && error.message) || error), 'error', function () {
          floatballToggle.checked = enabled;
          floatballToggle.dispatchEvent(new Event('change'));
        });
      }).then(function () { floatballToggle.disabled = false; });
    });
  }
  function setHostingResult(text){document.getElementById('hosting-result').textContent=text;}
  var preferenceNames=['auto_on_start','autostart'];
  var savedPreferences=null;
   var savedCatchup=null;
  function readPreferences(){var values={};preferenceNames.forEach(function(name){values[name]=document.getElementById('pref-'+name).checked;});return values;}
  function setPreferences(values){preferenceNames.forEach(function(name){document.getElementById('pref-'+name).checked=!!values[name];});}
  function setPreferencesBusy(busy){preferenceNames.forEach(function(name){document.getElementById('pref-'+name).disabled=busy;});}
  function setCatchup(values, keepDraft) {
    var enabled = document.getElementById('pref-catchup-enabled');
    var days = document.getElementById('pref-catchup-days');
    if (!keepDraft || !enabled.dataset.nhDirty) enabled.checked = !!values.catchup_enabled;
    if (!keepDraft || !days.dataset.nhDirty) days.value = String(values.catchup_days);
  }
   function setCatchupBusy(busy){document.getElementById('pref-catchup-enabled').disabled=busy;document.getElementById('pref-catchup-days').disabled=busy;document.getElementById('pref-catchup-save').disabled=busy;}
   function saveCatchup(){var days=Number(document.getElementById('pref-catchup-days').value);if(!Number.isInteger(days)||days<1||days>365){document.getElementById('pref-catchup-result').textContent='回溯天数必须在 1 到 365 之间。';return;}var values={catchup_enabled:document.getElementById('pref-catchup-enabled').checked,catchup_hours:days*24};setCatchupBusy(true);document.getElementById('pref-catchup-result').textContent='正在保存…';api('/api/settings',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(values)}).then(function(result){if(!result.ok)throw new Error(result.error||'服务端未保存设置');savedCatchup={catchup_enabled:values.catchup_enabled,catchup_days:days};document.getElementById('pref-catchup-result').textContent='已保存。仅在下次启动时应用。';showFeedback('启动回溯设置已保存','success');}).catch(function(error){if(savedCatchup)setCatchup(savedCatchup);document.getElementById('pref-catchup-result').textContent='保存失败：'+error.message;showFeedback('启动回溯设置未保存：'+error.message,'error',saveCatchup);}).then(function(){setCatchupBusy(false);});}
   document.getElementById('pref-catchup-save').onclick=saveCatchup;
  function savePreferences(values){setPreferencesBusy(true);showFeedback('正在保存设置…','loading');return api('/api/settings',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(values)}).then(function(result){if(!result.ok)throw new Error(result.error||'服务端未保存设置');savedPreferences=values;setHostingResult('设置已保存');showFeedback('设置已保存','success');}).catch(function(error){if(savedPreferences)setPreferences(savedPreferences);setHostingResult('保存失败：'+error.message);showFeedback('设置未保存：'+error.message,'error',function(){savePreferences(values);});}).then(function(){setPreferencesBusy(false);});}
  setPreferencesBusy(true);
  api('/api/settings').then(function(values){if(renderSeq!==settingsRenderSeq)return;savedPreferences={};preferenceNames.forEach(function(name){savedPreferences[name]=!!values[name];});setPreferences(savedPreferences);var days=Math.min(365,Math.max(1,Math.ceil(Number(values.catchup_hours||24)/24)));savedCatchup={catchup_enabled:!!values.catchup_enabled,catchup_days:days};setCatchup(savedCatchup,true);setPreferencesBusy(false);setCatchupBusy(false);}).catch(function(error){if(renderSeq!==settingsRenderSeq)return;setHostingResult('设置读取失败：'+error.message);showFeedback('设置读取失败：'+error.message,'error',loadSettings);});
  preferenceNames.forEach(function(name){document.getElementById('pref-'+name).onchange=function(){if(savedPreferences)savePreferences(readPreferences());};});
  function refreshHosting(){return api('/api/hosting/status').then(function(status){document.getElementById('hosting-status').textContent=(status.hosting_active?'托管进行中':'托管未开启')+' · '+(status.engine_running?'服务运行中':'服务未运行')+' · '+(status.engine_online?'QQ 在线':'QQ 未登录');
    // start/stop 是同一个动作的两个方向：按状态只留一个，别让当前不该做的事也当主按钮摆着。
    var startBtn=document.getElementById('hosting-start'),stopBtn=document.getElementById('hosting-stop');
    if(startBtn)startBtn.hidden=!!status.hosting_active;
    if(stopBtn)stopBtn.hidden=!status.hosting_active;
    return status;}).catch(function(error){setHostingResult('状态读取失败：'+error.message);throw error;});}
  function changeHosting(button,path,desired,pending,success){button.disabled=true;setHostingResult(pending);showFeedback(pending,'loading');function retryStatus(){refreshHosting().then(function(status){if(!!status.hosting_active===desired){setHostingResult(success);showFeedback(success,'success');if(desired&&!status.engine_online)showQrAfterAction();}else{showFeedback('托管状态尚未确认','error',retryStatus);}},function(error){showFeedback('状态刷新失败：'+error.message,'error',retryStatus);});}api(path,{method:'POST',headers:{'Content-Type':'application/json'},body:'{}'}).then(function(result){if(!result.ok)throw new Error(result.error||'服务端未确认操作');return refreshHosting().then(function(status){if(!!status.hosting_active!==desired){setHostingResult('服务端回应了，但托管没到预期状态');showFeedback('服务端回应了，但托管没到预期状态','error',retryStatus);return;}setHostingResult(success);showFeedback(success,'success');if(desired&&!status.engine_online)showQrAfterAction();},function(error){showFeedback('服务端已响应，但状态读取失败：'+error.message,'error',retryStatus);});}).catch(function(error){setHostingResult('托管操作未确认：'+error.message);showFeedback('托管操作未确认：'+error.message,'error',function(){changeHosting(button,path,desired,pending,success);});}).then(function(){button.disabled=false;});}
  document.getElementById('hosting-start').onclick=function(){changeHosting(this,'/api/hosting/start',true,'正在开始托管，请稍候…','托管已开始并确认');};
  document.getElementById('hosting-stop').onclick=function(){changeHosting(this,'/api/hosting/stop',false,'正在结束托管，请稍候…','托管已结束并确认');}; refreshHosting().catch(function(){});
  // 每项是 [发给后端的键名, 输入框元素 id]。两边必须写成一张显式对照表：
  // 早先写成 'push-'+name 拼 id，改元素 id 时静默取不到元素、输入值根本发不出去。
  var pushFields=[['wxpusher_app_token','push-wxpusher_key'],['wxpusher_uids','push-wxpusher_uids'],['wxpusher_topic_ids','push-wxpusher_topic_ids'],['serverchan_keys','push-serverchan_keys'],['pushplus_tokens','push-pushplus_key'],['webhook_urls','push-robot-urls']];
  function pushInput(pair){return document.getElementById(pair[1]);}
  // 通道 id 是内部标识符，给用户看的必须是服务名。
  var PUSH_CHANNEL_NAMES={wecom:'企业微信',wxpusher:'WxPusher',serverchan:'Server酱',pushplus:'PushPlus',webhook:'群机器人','qq-bot':'QQ 机器人'};
  var PUSH_CHANNEL_TABS={wecom:'wecom',wxpusher:'wxpusher',serverchan:'serverchan',pushplus:'pushplus',webhook:'custom'};
  var PUSH_CHANNEL_FIELDS={wxpusher:['wxpusher_app_token','wxpusher_uids','wxpusher_topic_ids'],serverchan:['serverchan_keys'],pushplus:['pushplus_tokens'],webhook:['webhook_urls']};
  function pushChannelName(id){return PUSH_CHANNEL_NAMES[id]||String(id||'未知渠道');}
  function renderConfiguredChannels(channels){
    var box=document.getElementById('push-configured');
    var summary=document.getElementById('push-entry-summary');
    var opener=document.getElementById('push-open-manager');
    var list=(channels||[]).slice();
    if(summary)summary.textContent=list.length?('已配置 '+list.length+' 个：'+list.map(pushChannelName).join('、')):'还没配置，推荐先加企业微信机器人';
    if(opener)opener.textContent=list.length?'管理推送渠道':'添加推送渠道';
    if(!box)return;
    box.textContent='';
    if(!list.length){
      var empty=document.createElement('p');empty.className='setting-note';
      empty.textContent='还没有已配置的渠道。在下面选一种，填好后保存。';
      box.appendChild(empty);return;
    }
    var title=document.createElement('h3');title.className='settings-group-title';title.textContent='已配置的渠道';
    box.appendChild(title);
    list.forEach(function(id){
      var row=document.createElement('div');row.className='push-configured-row';
      var name=document.createElement('span');name.className='push-configured-name';name.textContent=pushChannelName(id);
      row.appendChild(name);
      var tab=PUSH_CHANNEL_TABS[id];
      if(tab){
        var edit=document.createElement('button');edit.type='button';edit.className='btn';edit.textContent='编辑';
        edit.setAttribute('aria-label','编辑'+pushChannelName(id));
        edit.onclick=function(){selectPushTab(tab);};
        row.appendChild(edit);
        var remove=document.createElement('button');remove.type='button';remove.className='btn';remove.textContent='移除';
        remove.setAttribute('aria-label','移除'+pushChannelName(id));
        remove.onclick=function(){removePushChannel(id,remove);};
        row.appendChild(remove);
      }else{
        var note=document.createElement('span');note.className='setting-note';note.textContent='由 QQ 接入提供';
        row.appendChild(note);
      }
      box.appendChild(row);
    });
  }
  function refreshPushState(){
    return api('/api/meta').then(function(data){applyPushState(data.push,data.push_channel_ids||data.channels);}).catch(function(){});
  }
  function removePushChannel(id,button){
    if(!window.confirm('确定移除「'+pushChannelName(id)+'」吗？移除后截止提醒不会再发到这个渠道。'))return;
    if(button)button.disabled=true;
    var resultBox=document.getElementById('push-result');
    var request=id==='wecom'
      ? api('/api/wecom/config',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({wecom_clear:true})})
      : api('/api/settings',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(Object.fromEntries((PUSH_CHANNEL_FIELDS[id]||[]).map(function(field){return [field,''];})))});
    request.then(function(result){
      if(!result||!result.ok)throw new Error((result&&result.error)||'服务端没有移除');
      if(id==='wecom'){refreshWecomStatus();return refreshPushState();}
      applyPushState(result.push,result.channels);
    }).then(function(){
      resultBox.textContent='已移除'+pushChannelName(id)+'。';
      showFeedback('已移除'+pushChannelName(id),'success');
    }).catch(function(error){
      resultBox.textContent='移除失败：'+error.message;
      if(button)button.disabled=false;
    });
  }
  function applyPushState(state,channels){if(!state)return;pushFields.forEach(function(pair){var input=pushInput(pair);var item=state[pair[0]];if(!input)return;input.placeholder=(item&&item.set)?('已配置：'+item.masked.join('、')+'（留空不修改）'):'还没设置';});var list=(channels||[]).map(pushChannelName);renderConfiguredChannels(channels||[]);document.getElementById('push-result').textContent='当前通知渠道：'+(list.join('、')||'还没设置')+'。';}
  function savePushSettings(all){var values={};pushFields.forEach(function(pair){var input=pushInput(pair);if(!input)return;var text=input.value.trim();if(text||all)values[pair[0]]=text;});var resultBox=document.getElementById('push-result');if(!Object.keys(values).length){resultBox.textContent='没有要保存的内容：留空的项不会修改，移除渠道请在「已配置的渠道」里点移除。';return;}resultBox.textContent='正在保存…';api('/api/settings',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(values)}).then(function(result){if(!result.ok)throw new Error(result.error||'服务端未保存设置');pushFields.forEach(function(pair){var input=pushInput(pair);if(input)input.value='';});applyPushState(result.push, result.channels);resultBox.textContent='已保存，当前通知渠道：'+(((result.channels||[]).map(pushChannelName)).join('、')||'还没设置')+'。';showFeedback('通知渠道已保存','success');}).catch(function(error){resultBox.textContent='保存失败：'+error.message;showFeedback('通知渠道未保存：'+error.message,'error',function(){savePushSettings(all);});});}
  function applyPushHelp(map){if(!map)return;var links=document.querySelectorAll('a.push-help[data-help]');for(var i=0;i<links.length;i++){var url=safeUrl(map[links[i].getAttribute('data-help')]);if(url){links[i].href=url;links[i].rel='noreferrer';}}}
  function testPush(){var box=document.getElementById('push-result');box.textContent='正在发送测试消息…';return api('/api/settings/test-push',{method:'POST',headers:{'Content-Type':'application/json'},body:'{}'}).then(function(result){var list=result.results||[];if(!list.length){box.textContent=result.error||'还没有配置任何通知渠道：先选一个渠道填好并保存。';return;}var text=list.map(function(item){return (item.ok?'收到：':'失败：')+item.channel+(item.ok?'':(' · '+(item.error||'原因不明')));}).join('；');box.textContent=result.ok?('测试消息已发出——'+text):('有的通道没发成功——'+text);if(result.ok)showFeedback('测试消息已发出','success');}).catch(function(error){box.textContent='测试失败：'+error.message;});}
  document.getElementById('push-save').onclick=function(){savePushSettings(false);};
  document.getElementById('push-test').onclick=function(){testPush();};
  restoreSettingsInputs(settingsUnsaved);
  root.querySelectorAll('[data-setting-anchor]').forEach(function (panel) {
    var states = detailStates[panel.dataset.settingAnchor] || [];
    panel.querySelectorAll('details').forEach(function (details, index) {
      if (index < states.length) details.open = states[index];
    });
  });
  window.nhRefreshSettingsDirectory();
  settingsTab.style.minHeight = '';
  if (!settingsTab.hidden && window.scrollY !== scrollBefore) window.scrollTo({top: scrollBefore, left: 0, behavior: 'instant'});
  api('/api/meta').then(function (data) {
    if (renderSeq !== settingsRenderSeq) return;
    applyPushHelp(data.push_help);
    applyPushState(data.push, data.push_channel_ids || data.channels);
    // 运行信息/纠错提示原来是散在 .settings-body 里的一堆兄弟节点，
    // 既不能定位也不能被搜索命中：各自包成一块带锚点的面板。
    // 服务自检与运行信息合并为一块：运行信息收进自检面板下半部，不再单独占一节。
    var runtimeBox = el('div', 'runtime-merged');
    runtimeBox.dataset.settingAnchor = 'runtime';
    var runtimeGrid = el('div', 'runtime-grid');
    runtimeBox.appendChild(runtimeGrid);
    var startedAt = formatServiceStartedAt(data.started_at);
    // 实际端口：环境变量优先于 .env，启动器还可能在端口被占时往上找一个。所以这里显示的是
    // 「真正听在哪」+ 它从哪来，不是 .env 里写的那一行。字段缺失（老后端）就整行不显示，
    // 不显示「未知」，也不显示 0。
    var webPort = Number(data.web_port);
    var portRow = null;
    if (isFinite(webPort) && webPort > 0) {
      portRow = String(data.web_port_source || '') === 'env'
        ? ['服务端口', webPort + '（来自环境变量，已覆盖 .env）', '', 'web-port']
        : ['服务端口', String(webPort), '', 'web-port'];
    }
    var rows = [
      // 群列表可能很长，而且没填别名时拿到的就是群号：只给数量，别把群号摊出来。
      ['QQ 监控群',
        (data.groups || []).length ? ('已接入 ' + data.groups.length + ' 个群') : '还没设置'],
      ['通知渠道', (data.channels || []).join('、') || '无'],
      ['截止提醒', data.reminders || '未开启'],
      ['推送预算', data.push_budget || '不限'],
      ['夜间静默', data.quiet_hours || '未设置'],
      ['待办统计', '共 ' + data.stats.total + ' 件，未完成 ' + data.stats.open + ' 件'],
      ['服务时间', startedAt.text, startedAt.title],
      ['微信', '读取中…'],
      ['学习通', '读取中…']
    ];
    // 端口这一行只在这台后端真的报出来时才加：老后端 / 取不到就整行不出现，不留「未知」。
    if (portRow) rows.unshift(portRow);
    var rowValue = {};
    rows.forEach(function (row) {
      var kv = el('div', 'kv');
      if (row[3]) kv.dataset.row = row[3];
      kv.appendChild(el('span', '', row[0]));
      var valueSpan = el('span', '', row[1]);
      if (row[2]) valueSpan.title = row[2];
      rowValue[row[0]] = valueSpan;
      kv.appendChild(valueSpan);
      runtimeGrid.appendChild(kv);
    });
    // 版本号不再占顶栏：把 page.html 里服务端替换好的版本徽标节点搬进「运行信息」。
    var versionSlot = document.getElementById('channel-badge-slot');
    if (versionSlot && versionSlot.parentNode !== root) {
      var versionKv = el('div', 'kv');
      versionKv.appendChild(el('span', '', '版本'));
      versionSlot.hidden = false;
      versionKv.appendChild(versionSlot);
      runtimeGrid.appendChild(versionKv);
    }
    if (previousRuntime) previousRuntime.remove();
    var runtimeSlot = document.getElementById('runtime-info-slot');
    (runtimeSlot || root).appendChild(runtimeBox);
    // 微信 / 学习通的状态统一从 /api/overview 拿（后端已经把四个接口的判定合并了）。
    var describeSource = function (src) {
      if (!src) return '读取失败';
      if (src.state === 'off') return src.action || src.detail || '未启用';
      return src.detail || src.action || src.label || '';
    };
    api('/api/overview').then(function (data) {
      var sources = (data && data.sources) || {};
      rowValue['微信'].textContent = describeSource(sources.wechat);
      rowValue['学习通'].textContent = describeSource(sources.chaoxing);
    }).catch(function () {
      rowValue['微信'].textContent = '读取失败';
      rowValue['学习通'].textContent = '读取失败';
    });
    var insights = data.insights || [];
    if (previousInsights) previousInsights.remove();
    if (insights.length) {
      var insightsBox = el('section', 'surface hosting-settings');
      insightsBox.dataset.settingAnchor = 'insights';
      var tipHead = el('div', 'section-head');
      tipHead.appendChild(el('h2', 'section-title', '纠错提示'));
      insightsBox.appendChild(tipHead);
      var tipList = el('ul', 'insight-list');
      insights.forEach(function (text) { tipList.appendChild(el('li', '', text)); });
      insightsBox.appendChild(tipList);
      root.appendChild(insightsBox);
    }
  }).catch(function (error) {
    if (renderSeq !== settingsRenderSeq) return;
    var pushBox = document.getElementById('push-result');
    if (pushBox) pushBox.textContent = '设置信息读取失败：' + error.message + '。请重新打开设置重试。';
  });
}
document.getElementById('cx-load-courses').onclick=loadCxCourses;
initIndependentGroupPickers();

/* ════════════════════════════════════════════════════════════════════
   账号与认证中心（页面启动即初始化，独立于设置页；仿 B 站 / 抖音简洁卡片逻辑）
   支持：未登录态（登录 / 注册切换）、已登录中枢、编辑资料子页、修改密码子页。
   ════════════════════════════════════════════════════════════════════ */
(function () {
  var AVATAR_PRESETS = [
    ['ink', '#182544', '#8CE3D2', '深墨'],
    ['cobalt', '#3466F5', '#FFFFFF', '晴空蓝'],
    ['ice', '#8CE3D2', '#112E37', '冰青'],
    ['teal', '#0D8867', '#FFFFFF', '海盐青'],
    ['indigo', '#4F63D2', '#FFFFFF', '靛蓝'],
    ['coral', '#D9485F', '#FFFFFF', '珊瑚'],
    ['violet', '#6C5CE7', '#FFFFFF', '紫罗兰'],
    ['amber', '#C97A16', '#FFFFFF', '琥珀']
  ];
  var GUEST_SVG = '<svg class="ic" viewBox="0 0 24 24"><circle cx="12" cy="8.5" r="3.6"/><path d="M5.5 19.2c1.2-3.2 3.6-4.7 6.5-4.7s5.3 1.5 6.5 4.7"/></svg>';
  var EYE_OPEN = '<svg class="ic" viewBox="0 0 24 24"><path d="M2.5 12s3.5-6.5 9.5-6.5S21.5 12 21.5 12s-3.5 6.5-9.5 6.5S2.5 12 2.5 12Z"/><circle cx="12" cy="12" r="2.8"/></svg>';
  var EYE_OFF = '<svg class="ic" viewBox="0 0 24 24"><path d="M3 3l18 18"/><path d="M10.6 10.6a2.8 2.8 0 0 0 3.8 3.8"/><path d="M9.9 5.7A9.7 9.7 0 0 1 12 5.5c6 0 9.5 6.5 9.5 6.5a16.8 16.8 0 0 1-3.3 4.2"/><path d="M6.4 6.9C4 8.7 2.5 12 2.5 12s3.5 6.5 9.5 6.5c1.5 0 2.9-.3 4.1-.9"/></svg>';

  var state = {
    initialized: false,
    loggedIn: false,
    username: '',
    lastSyncAt: '',
    lastError: '',
    profile: { nickname: '', gender: '', birthday: '', school: '', class_name: '', grade: '', avatar_preset: 'cobalt' },
    authMode: 'login',
    view: 'auth'
  };

  function presetById(id) {
    for (var i = 0; i < AVATAR_PRESETS.length; i += 1) {
      if (AVATAR_PRESETS[i][0] === id) return AVATAR_PRESETS[i];
    }
    return AVATAR_PRESETS[1];
  }

  function displayHandle() {
    var nick = String((state.profile && state.profile.nickname) || '').trim();
    if (nick) return nick;
    if (state.loggedIn && state.username) return state.username;
    return '小诺用户';
  }

  function avatarInitial() {
    var name = displayHandle();
    return name ? name.charAt(0).toUpperCase() : '诺';
  }

  function formatSyncTime(raw) {
    if (!raw) return '';
    var text = String(raw).replace('T', ' ');
    return text.length >= 16 ? text.slice(5, 16) : text;
  }

  function setAlert(id, text, kind) {
    var node = document.getElementById(id);
    if (!node) return;
    node.textContent = text || '';
    node.dataset.state = kind || '';
    node.hidden = !text;
  }

  function paintAvatarEl(elNode, loggedIn) {
    if (!elNode) return;
    if (!loggedIn) {
      elNode.style.background = '';
      elNode.style.color = '';
      elNode.innerHTML = GUEST_SVG;
      elNode.dataset.member = '0';
      return;
    }
    var p = presetById(state.profile && state.profile.avatar_preset);
    elNode.style.background = p[1];
    elNode.style.color = p[2];
    elNode.textContent = avatarInitial();
    elNode.dataset.member = '1';
  }

  function renderTopAccount() {
    var btn = document.getElementById('campus-account');
    var av = document.getElementById('campus-avatar');
    var label = document.getElementById('campus-account-label');
    var sub = document.getElementById('campus-account-sub');
    var cta = document.getElementById('campus-account-cta');
    if (btn) {
      btn.dataset.auth = state.loggedIn ? 'member' : 'guest';
      btn.title = state.loggedIn ? (displayHandle() + ' · 管理账号') : '登录小诺账号';
    }
    paintAvatarEl(av, state.loggedIn);
    if (label) label.textContent = state.loggedIn ? displayHandle() : '小诺用户';
    if (sub) {
      if (!state.loggedIn) sub.textContent = '未登录';
      else sub.textContent = state.lastSyncAt ? '已同步' : '已登录';
    }
    if (cta) {
      cta.textContent = state.loggedIn ? '›' : '登录';
    }
    syncSettingsCard();
  }

  function syncSettingsCard() {
    var av = document.getElementById('settings-acct-avatar');
    var name = document.getElementById('settings-acct-name');
    var sub = document.getElementById('settings-acct-sub');
    var loginBtn = document.getElementById('settings-acct-login');
    var profBtn = document.getElementById('settings-acct-profile');
    var pwBtn = document.getElementById('settings-acct-password');
    if (!av && !name) return;
    paintAvatarEl(av, state.loggedIn);
    if (name) name.textContent = state.loggedIn ? displayHandle() : '小诺用户';
    if (sub) {
      if (!state.loggedIn) sub.textContent = '未登录 · 登录后可跨端同步待办与资料';
      else sub.textContent = '@' + state.username + (state.lastSyncAt ? (' · 上次同步 ' + formatSyncTime(state.lastSyncAt)) : ' · 已登录');
    }
    if (loginBtn) loginBtn.hidden = state.loggedIn;
    if (profBtn) profBtn.hidden = !state.loggedIn;
    if (pwBtn) pwBtn.hidden = !state.loggedIn;
  }

  function bindEyeToggles(rootNode) {
    Array.prototype.forEach.call(rootNode.querySelectorAll('.acct-eye'), function (btn) {
      btn.innerHTML = EYE_OPEN;
      btn.onclick = function () {
        var input = document.getElementById(btn.getAttribute('data-target'));
        if (!input) return;
        var show = input.type === 'password';
        input.type = show ? 'text' : 'password';
        btn.innerHTML = show ? EYE_OFF : EYE_OPEN;
        btn.setAttribute('aria-label', show ? '隐藏密码' : '显示密码');
      };
    });
  }

  function buildModalMarkup() {
    var body = document.getElementById('account-body');
    if (!body || body.dataset.acctBuilt === '1') return;
    body.dataset.acctBuilt = '1';
    body.innerHTML = ''
      + '<div id="acct-view-auth" class="acct-view">'
      + '  <p class="acct-lead">跨端同步待办、订阅与个人资料</p>'
      + '  <div class="acct-tabs" role="tablist" aria-label="登录或注册">'
      + '    <button id="cloud-tab-login" class="acct-tab is-active" type="button" role="tab" aria-selected="true">密码登录</button>'
      + '    <button id="cloud-tab-register" class="acct-tab" type="button" role="tab" aria-selected="false">注册账号</button>'
      + '  </div>'
      + '  <form id="cloud-login-form" class="acct-form" novalidate>'
      + '    <div class="acct-input-wrap"><svg class="acct-input-ic" viewBox="0 0 24 24"><circle cx="12" cy="8.5" r="3.5"/><path d="M5.5 19c1.2-3 3.6-4.5 6.5-4.5s5.3 1.5 6.5 4.5"/></svg><input id="cloud-username" type="text" autocomplete="username" maxlength="7" placeholder="用户名（1–7 位中英文或数字）" aria-label="用户名"></div>'
      + '    <div class="acct-input-wrap"><svg class="acct-input-ic" viewBox="0 0 24 24"><rect x="4" y="10" width="16" height="10" rx="2.5"/><path d="M8 10V7.5a4 4 0 0 1 8 0V10"/></svg><input id="cloud-password" type="password" autocomplete="current-password" maxlength="20" placeholder="密码（6–20 位）" aria-label="密码"><button type="button" class="acct-eye" data-target="cloud-password" aria-label="显示密码"></button></div>'
      + '    <div id="acct-confirm-wrap" class="acct-input-wrap" hidden><svg class="acct-input-ic" viewBox="0 0 24 24"><rect x="4" y="10" width="16" height="10" rx="2.5"/><path d="M8 10V7.5a4 4 0 0 1 8 0V10"/></svg><input id="cloud-password-confirm" type="password" autocomplete="new-password" maxlength="20" placeholder="再次确认密码" aria-label="确认密码"><button type="button" class="acct-eye" data-target="cloud-password-confirm" aria-label="显示密码"></button></div>'
      + '    <p id="cloud-result" class="acct-alert" role="status" aria-live="polite" hidden></p>'
      + '    <button id="cloud-login" class="btn primary acct-submit" type="submit">登录</button>'
      + '  </form>'
      + '</div>'
      + '<div id="acct-view-hub" class="acct-view" hidden>'
      + '  <div class="acct-hub-hero">'
      + '    <span id="acct-hub-avatar" class="acct-hub-avatar" aria-hidden="true"></span>'
      + '    <div class="acct-hub-info"><strong id="acct-hub-name"></strong><span id="acct-hub-handle"></span><span id="cloud-status" class="acct-hub-sync"></span></div>'
      + '    <button id="cloud-sync-now" class="btn primary sm" type="button">立即同步</button>'
      + '  </div>'
      + '  <p id="acct-hub-alert" class="acct-alert" role="status" aria-live="polite" hidden></p>'
      + '  <div id="cloud-actions" class="acct-menu">'
      + '    <button id="cloud-open-profile" class="acct-menu-row" type="button"><span class="acct-menu-ic"><svg class="ic" viewBox="0 0 24 24"><circle cx="12" cy="8.5" r="3.5"/><path d="M5.5 19c1.2-3 3.6-4.5 6.5-4.5s5.3 1.5 6.5 4.5"/></svg></span><span class="acct-menu-label">编辑资料</span><span class="acct-menu-arrow" aria-hidden="true">›</span></button>'
      + '    <button id="cloud-open-password" class="acct-menu-row" type="button"><span class="acct-menu-ic"><svg class="ic" viewBox="0 0 24 24"><rect x="4" y="10" width="16" height="10" rx="2.5"/><path d="M8 10V7.5a4 4 0 0 1 8 0V10"/></svg></span><span class="acct-menu-label">修改密码</span><span class="acct-menu-arrow" aria-hidden="true">›</span></button>'
      + '  </div>'
      + '  <button id="cloud-logout" class="btn acct-logout" type="button">退出登录</button>'
      + '</div>'
      + '<div id="acct-view-profile" class="acct-view" hidden>'
      + '  <div class="acct-profile-head">'
      + '    <span id="profile-avatar-preview" class="acct-profile-preview" aria-hidden="true">诺</span>'
      + '    <div class="acct-preset-block"><span class="acct-field-label">头像配色</span><div id="profile-avatar-presets" class="acct-presets"></div></div>'
      + '  </div>'
      + '  <div class="acct-profile-form">'
      + '    <label class="acct-field"><span>昵称</span><input id="profile-nickname" type="text" maxlength="32" autocomplete="nickname" placeholder="显示名称"></label>'
      + '    <div class="acct-grid-2">'
      + '      <label class="acct-field"><span>性别</span><select id="profile-gender"><option value="">未填写</option><option value="male">男</option><option value="female">女</option><option value="other">其他</option></select></label>'
      + '      <label class="acct-field"><span>生日</span><input id="profile-birthday" type="date"></label>'
      + '    </div>'
      + '    <label class="acct-field"><span>学校</span><input id="profile-school" type="text" maxlength="64" placeholder="例如：某某大学"></label>'
      + '    <div class="acct-grid-2">'
      + '      <label class="acct-field"><span>年级</span><input id="profile-grade" type="text" maxlength="64" placeholder="例如：大二"></label>'
      + '      <label class="acct-field"><span>班级</span><input id="profile-class-name" type="text" maxlength="64" placeholder="例如：计科 2301"></label>'
      + '    </div>'
      + '    <p id="profile-result" class="acct-alert" role="status" aria-live="polite" hidden></p>'
      + '    <button id="profile-save" class="btn primary acct-submit" type="button">保存资料</button>'
      + '  </div>'
      + '</div>'
      + '<div id="acct-view-password" class="acct-view" hidden>'
      + '  <form id="cloud-password-panel" class="acct-form" novalidate>'
      + '    <label class="acct-field"><span>当前密码</span><div class="acct-input-wrap"><input id="cloud-current-password" type="password" autocomplete="current-password" maxlength="20" placeholder="输入当前密码"><button type="button" class="acct-eye" data-target="cloud-current-password" aria-label="显示密码"></button></div></label>'
      + '    <label class="acct-field"><span>新密码</span><div class="acct-input-wrap"><input id="cloud-new-password" type="password" autocomplete="new-password" maxlength="20" placeholder="6–20 位新密码"><button type="button" class="acct-eye" data-target="cloud-new-password" aria-label="显示密码"></button></div></label>'
      + '    <label class="acct-field"><span>确认新密码</span><div class="acct-input-wrap"><input id="cloud-confirm-new-password" type="password" autocomplete="new-password" maxlength="20" placeholder="再次输入新密码"><button type="button" class="acct-eye" data-target="cloud-confirm-new-password" aria-label="显示密码"></button></div></label>'
      + '    <p id="acct-pw-alert" class="acct-alert" role="status" aria-live="polite" hidden></p>'
      + '    <button id="cloud-change-password" class="btn primary acct-submit" type="submit">确认修改</button>'
      + '  </form>'
      + '</div>';

    bindEyeToggles(body);

    // Build avatar swatches
    var presetBox = document.getElementById('profile-avatar-presets');
    AVATAR_PRESETS.forEach(function (preset) {
      var label = document.createElement('label');
      label.className = 'acct-swatch';
      label.title = preset[3];
      var input = document.createElement('input');
      input.type = 'radio';
      input.name = 'profile-avatar-preset';
      input.value = preset[0];
      input.className = 'sr-only';
      input.setAttribute('aria-label', preset[3]);
      var dot = document.createElement('span');
      dot.style.background = preset[1];
      dot.setAttribute('aria-hidden', 'true');
      input.addEventListener('change', paintProfilePreview);
      label.appendChild(input);
      label.appendChild(dot);
      presetBox.appendChild(label);
    });

    // Wire auth mode tabs
    document.getElementById('cloud-tab-login').onclick = function () { setAuthMode('login'); };
    document.getElementById('cloud-tab-register').onclick = function () { setAuthMode('register'); };

    // Wire auth submit
    document.getElementById('cloud-login-form').onsubmit = function (ev) {
      ev.preventDefault();
      var btn = document.getElementById('cloud-login');
      var u = String(document.getElementById('cloud-username').value || '').trim();
      var p = String(document.getElementById('cloud-password').value || '');
      if (!u) { setAlert('cloud-result', '请输入用户名。', 'error'); document.getElementById('cloud-username').focus(); return; }
      if (p.length < 6) { setAlert('cloud-result', '密码长度需在 6–20 位之间。', 'error'); document.getElementById('cloud-password').focus(); return; }
      if (state.authMode === 'register') {
        var c = String(document.getElementById('cloud-password-confirm').value || '');
        if (p !== c) { setAlert('cloud-result', '两次输入的密码不一致。', 'error'); document.getElementById('cloud-password-confirm').focus(); return; }
      }
      btn.disabled = true;
      setAlert('cloud-result', state.authMode === 'register' ? '正在注册…' : '正在登录…', '');
      api(state.authMode === 'register' ? '/api/cloud/register' : '/api/cloud/login', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ username: u, password: p })
      }).then(function (r) {
        if (!r || !r.ok) throw new Error((r && r.error) || (state.authMode === 'register' ? '注册失败' : '登录失败'));
        document.getElementById('cloud-password').value = '';
        document.getElementById('cloud-password-confirm').value = '';
        applyStatus(r);
        return fetchProfile().then(function () {
          setView('hub');
          var msg = r.sync ? ('已登录并同步（推送 ' + r.sync.pushed + '，拉取 ' + r.sync.pulled + '）') : (r.sync_error ? ('已登录，同步失败：' + r.sync_error) : '登录成功');
          setAlert('acct-hub-alert', msg, r.sync_error ? 'error' : 'ok');
        });
      }).catch(function (e) {
        setAlert('cloud-result', String((e && e.message) || e), 'error');
      }).then(function () { btn.disabled = false; });
    };

    // Wire hub actions
    document.getElementById('cloud-sync-now').onclick = function () {
      var btn = this;
      btn.disabled = true;
      setAlert('acct-hub-alert', '正在同步…', '');
      api('/api/cloud/sync', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: '{}' })
        .then(function (r) {
          if (!r || !r.ok) throw new Error((r && r.error) || '同步失败');
          setAlert('acct-hub-alert', '同步完成（推送 ' + r.pushed + '，拉取 ' + r.pulled + '）', 'ok');
          return refreshAll();
        })
        .catch(function (e) { setAlert('acct-hub-alert', String((e && e.message) || e), 'error'); })
        .then(function () { btn.disabled = false; });
    };
    document.getElementById('cloud-open-profile').onclick = function () { setView('profile'); };
    document.getElementById('cloud-open-password').onclick = function () { setView('password'); };
    document.getElementById('cloud-logout').onclick = function () {
      var btn = this;
      btn.disabled = true;
      api('/api/cloud/logout', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: '{}' })
        .then(function (r) {
          applyStatus(r || { logged_in: false });
          setView('auth');
          setAlert('cloud-result', '已退出登录。', 'ok');
        })
        .catch(function (e) { setAlert('acct-hub-alert', String((e && e.message) || e), 'error'); })
        .then(function () { btn.disabled = false; });
    };

    // Wire profile editor
    document.getElementById('profile-nickname').addEventListener('input', paintProfilePreview);
    document.getElementById('profile-save').onclick = function () {
      var btn = this;
      btn.disabled = true;
      setAlert('profile-result', '正在保存…', '');
      api('/api/cloud/profile', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          nickname: document.getElementById('profile-nickname').value,
          gender: document.getElementById('profile-gender').value,
          birthday: document.getElementById('profile-birthday').value,
          school: document.getElementById('profile-school').value,
          class_name: document.getElementById('profile-class-name').value,
          grade: document.getElementById('profile-grade').value,
          avatar_preset: chosenPreset()
        })
      }).then(function (r) {
        if (!r || !r.ok) throw new Error((r && r.error) || '保存失败');
        fillProfile(r);
        renderTopAccount();
        renderHub();
        setAlert('profile-result', r.sync ? '资料已保存并同步。' : (r.sync_error ? ('已保存至本机，同步失败：' + r.sync_error) : '资料已保存。'), r.sync_error ? 'error' : 'ok');
      }).catch(function (e) {
        setAlert('profile-result', String((e && e.message) || e), 'error');
      }).then(function () { btn.disabled = false; });
    };

    // Wire change password
    document.getElementById('cloud-password-panel').onsubmit = function (ev) {
      ev.preventDefault();
      var btn = document.getElementById('cloud-change-password');
      var cur = document.getElementById('cloud-current-password').value;
      var nw = document.getElementById('cloud-new-password').value;
      var cf = document.getElementById('cloud-confirm-new-password').value;
      if (!cur) { setAlert('acct-pw-alert', '请输入当前密码。', 'error'); return; }
      if (nw.length < 6) { setAlert('acct-pw-alert', '新密码需为 6–20 位。', 'error'); return; }
      if (nw !== cf) { setAlert('acct-pw-alert', '两次输入的新密码不一致。', 'error'); return; }
      btn.disabled = true;
      setAlert('acct-pw-alert', '正在修改…', '');
      api('/api/cloud/change-password', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ current_password: cur, new_password: nw })
      }).then(function (r) {
        if (!r || !r.ok) throw new Error((r && r.error) || '修改失败');
        document.getElementById('cloud-current-password').value = '';
        document.getElementById('cloud-new-password').value = '';
        document.getElementById('cloud-confirm-new-password').value = '';
        setAlert('acct-pw-alert', '密码已修改。', 'ok');
      }).catch(function (e) {
        setAlert('acct-pw-alert', String((e && e.message) || e), 'error');
      }).then(function () { btn.disabled = false; });
    };
  }

  function chosenPreset() {
    var checked = document.querySelector('#profile-avatar-presets input[name="profile-avatar-preset"]:checked');
    return checked ? checked.value : 'cobalt';
  }

  function paintProfilePreview() {
    var p = presetById(chosenPreset());
    var preview = document.getElementById('profile-avatar-preview');
    var nick = String((document.getElementById('profile-nickname') || {}).value || '').trim();
    if (preview) {
      preview.style.background = p[1];
      preview.style.color = p[2];
      preview.textContent = nick ? nick.charAt(0).toUpperCase() : avatarInitial();
    }
    Array.prototype.forEach.call(document.querySelectorAll('#profile-avatar-presets .acct-swatch'), function (label) {
      var input = label.querySelector('input');
      label.classList.toggle('is-selected', !!(input && input.checked));
    });
  }

  function fillProfile(data) {
    var prof = (data && data.profile) || {};
    state.profile = {
      nickname: prof.nickname || '',
      gender: prof.gender || '',
      birthday: prof.birthday || '',
      school: prof.school || '',
      class_name: prof.class_name || '',
      grade: prof.grade || '',
      avatar_preset: prof.avatar_preset || 'cobalt'
    };
    var setVal = function (id, v) { var n = document.getElementById(id); if (n) n.value = v || ''; };
    setVal('profile-nickname', state.profile.nickname);
    setVal('profile-gender', state.profile.gender);
    setVal('profile-birthday', state.profile.birthday);
    setVal('profile-school', state.profile.school);
    setVal('profile-class-name', state.profile.class_name);
    setVal('profile-grade', state.profile.grade);
    var wanted = AVATAR_PRESETS.some(function (x) { return x[0] === state.profile.avatar_preset; }) ? state.profile.avatar_preset : 'cobalt';
    Array.prototype.forEach.call(document.querySelectorAll('#profile-avatar-presets input'), function (input) {
      input.checked = input.value === wanted;
    });
    paintProfilePreview();
  }

  function setAuthMode(mode) {
    state.authMode = mode === 'register' ? 'register' : 'login';
    var isReg = state.authMode === 'register';
    var tLogin = document.getElementById('cloud-tab-login');
    var tReg = document.getElementById('cloud-tab-register');
    var confirmWrap = document.getElementById('acct-confirm-wrap');
    var submit = document.getElementById('cloud-login');
    var pw = document.getElementById('cloud-password');
    var title = document.getElementById('account-title');
    if (tLogin) { tLogin.classList.toggle('is-active', !isReg); tLogin.setAttribute('aria-selected', String(!isReg)); }
    if (tReg) { tReg.classList.toggle('is-active', isReg); tReg.setAttribute('aria-selected', String(isReg)); }
    if (confirmWrap) confirmWrap.hidden = !isReg;
    if (submit) submit.textContent = isReg ? '注册并登录' : '登录';
    if (pw) pw.setAttribute('autocomplete', isReg ? 'new-password' : 'current-password');
    if (title && state.view === 'auth') title.textContent = isReg ? '注册小诺' : '登录小诺';
    setAlert('cloud-result', '', '');
  }

  function renderHub() {
    var av = document.getElementById('acct-hub-avatar');
    var name = document.getElementById('acct-hub-name');
    var handle = document.getElementById('acct-hub-handle');
    var sync = document.getElementById('cloud-status');
    paintAvatarEl(av, true);
    if (name) name.textContent = displayHandle();
    if (handle) handle.textContent = '@' + (state.username || '');
    if (sync) sync.textContent = state.lastSyncAt ? ('上次同步 ' + formatSyncTime(state.lastSyncAt)) : '云端已连接';
  }

  function setView(nextView) {
    state.view = nextView;
    var views = ['auth', 'hub', 'profile', 'password'];
    views.forEach(function (v) {
      var node = document.getElementById('acct-view-' + v);
      if (node) node.hidden = v !== nextView;
    });
    var title = document.getElementById('account-title');
    var back = document.getElementById('account-back');
    var brandDot = document.querySelector('#account-dialog .acct-brand-dot');
    var card = document.querySelector('#account-dialog .acct-card');
    if (card) card.dataset.view = nextView;
    var showBack = state.loggedIn && (nextView === 'profile' || nextView === 'password');
    if (back) back.hidden = !showBack;
    if (brandDot) brandDot.hidden = showBack;
    if (title) {
      title.textContent = nextView === 'profile' ? '编辑资料'
        : nextView === 'password' ? '修改密码'
        : nextView === 'hub' ? '小诺账号'
        : (state.authMode === 'register' ? '注册小诺' : '登录小诺');
    }
    if (nextView === 'hub') renderHub();
    if (nextView === 'profile') { setAlert('profile-result', '', ''); paintProfilePreview(); }
    if (nextView === 'password') setAlert('acct-pw-alert', '', '');
    if (nextView === 'auth') setAlert('cloud-result', '', '');
  }

  function applyStatus(st) {
    st = st || {};
    state.loggedIn = !!st.logged_in;
    state.username = st.username || '';
    state.lastSyncAt = st.last_sync_at || '';
    state.lastError = st.last_error || '';
    renderTopAccount();
    if (state.loggedIn) renderHub();
  }

  function fetchProfile() {
    return api('/api/cloud/profile').then(function (r) {
      if (r) fillProfile(r);
      renderTopAccount();
      if (state.loggedIn) renderHub();
      return r;
    }).catch(function () { return null; });
  }

  function refreshAll() {
    return api('/api/cloud/status').then(function (st) {
      applyStatus(st);
      return fetchProfile();
    }).catch(function () {
      renderTopAccount();
    });
  }

  function openDialog(target) {
    buildModalMarkup();
    var dialog = document.getElementById('account-dialog');
    if (!dialog) return;
    if (target === 'register') {
      setAuthMode('register');
      setView(state.loggedIn ? 'hub' : 'auth');
    } else if (target === 'login') {
      setAuthMode('login');
      setView(state.loggedIn ? 'hub' : 'auth');
    } else if (target === 'profile') {
      setView(state.loggedIn ? 'profile' : 'auth');
    } else if (target === 'password') {
      setView(state.loggedIn ? 'password' : 'auth');
    } else {
      setView(state.loggedIn ? 'hub' : 'auth');
    }
    dialog.hidden = false;
    var focusTarget = state.view === 'auth' ? document.getElementById('cloud-username') : document.getElementById('account-close');
    if (focusTarget && typeof focusTarget.focus === 'function') focusTarget.focus({ preventScroll: true });
    refreshAll().then(function () {
      if (!dialog.hidden && state.view === 'auth' && state.loggedIn) setView('hub');
    });
  }

  function closeDialog() {
    var dialog = document.getElementById('account-dialog');
    if (dialog) dialog.hidden = true;
  }

  function init() {
    if (state.initialized) return;
    state.initialized = true;
    buildModalMarkup();
    var trigger = document.getElementById('campus-account');
    if (trigger) trigger.onclick = function () { openDialog('auto'); };
    var closeBtn = document.getElementById('account-close');
    if (closeBtn) closeBtn.onclick = closeDialog;
    var backBtn = document.getElementById('account-back');
    if (backBtn) backBtn.onclick = function () { setView(state.loggedIn ? 'hub' : 'auth'); };
    var dialog = document.getElementById('account-dialog');
    if (dialog) {
      dialog.addEventListener('click', function (ev) { if (ev.target === dialog) closeDialog(); });
    }
    document.addEventListener('keydown', function (ev) {
      var d = document.getElementById('account-dialog');
      if (ev.key === 'Escape' && d && !d.hidden) { ev.preventDefault(); closeDialog(); }
    });
    renderTopAccount();
    refreshAll();
  }

  window.notiAccountRender = applyStatus;
  window.NotiAccount = {
    init: init,
    open: openDialog,
    close: closeDialog,
    refresh: refreshAll,
    syncSettingsCard: syncSettingsCard
  };
})();
