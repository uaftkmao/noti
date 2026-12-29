/* 引导与首次设置 —— 从 page.html 原样搬出，逻辑未改。
   包含：冷启动引导/QQ 引擎安装与群订阅、首次风险提示（onboarding）、
   托管状态胶囊 + 新手引导 journey。
   仍留在 page.html 的部分：上面的 onclick 绑定段、initBrandMark（logo 动画）、
   页尾首次设置向导 IIFE（加载即执行，前移会改变时序）。 */

// —— 冷启动引导：把新用户直接送到二维码入口（纯前端，不新增接口） ——
var COLD_KEY = 'nh_coldstart_guide_closed';
var coldState = {tasks: null, qqOnline: false};
var engineRunning = false;
// QQ 订阅群：选群列表收进弹窗（入口在 QQ 卡里），状态轮询只更新登录态。
var engineOnline = false;
var groupsLoaded = false;
var groupsLoading = false;
var groupsRequestSeq = 0;
var groupPinned = Object.create(null);
var groupPinnedOrder = [];
var groupLastRows = null;
var groupSaved = Object.create(null);
var groupRenderSelection = null;
// 不再有网页二维码：登录发生在 QQ 客户端窗口里。
function applyEngineQrState(running) {
  engineRunning = !!running;
  var box = document.getElementById('qrbox');
  if (box) box.hidden = true;
}
// —— QQ 接入卡：同一时刻只露「一个主按钮 + 至多一个次按钮」。
// 状态来自 /api/engine/status 的 phase。
var QQ_CONNECT_BUTTON_IDS = ['auto-setup', 'go', 'open-qq', 'restart-engine'];
function applyQQConnectState(state, accountLabel, statusOwnsMessage) {
  var plans = {
    pending: { primary: null, secondary: null, engine: '', nextStep: '' },
    engine_missing: { primary: ['auto-setup', '一键接入 QQ'], secondary: null, engine: '尚未初始化 QQ 连接服务', nextStep: '' },
    installed_not_running: { primary: ['go', '一键接入 QQ'], secondary: null, engine: '连接服务未启动', nextStep: '' },
    starting: { primary: null, secondary: ['restart-engine', '重新连接'], engine: '正在启动连接服务…', nextStep: '' },
    waiting_qq: { primary: ['open-qq', '打开 QQ 登录'], secondary: ['restart-engine', '重新连接'], engine: '等待电脑端 QQ 登录', nextStep: '' },
    running_online: { primary: null, secondary: ['restart-engine', '重新连接'], engine: '当前账号：' + (accountLabel || '已登录') + '（保持 QQ 在线以持续接收）', nextStep: '' },
    error: { primary: ['restart-engine', '重新连接'], secondary: null, engine: '连接服务异常，请重试或查看运行日志', nextStep: '' }
  };
  var plan = plans[state] || plans.pending;
  QQ_CONNECT_BUTTON_IDS.forEach(function (id) {
    var button = document.getElementById(id);
    if (!button) return;
    var isPrimary = !!(plan.primary && plan.primary[0] === id);
    var isSecondary = !!(plan.secondary && plan.secondary[0] === id);
    button.hidden = !(isPrimary || isSecondary);
    if (isPrimary) { button.textContent = plan.primary[1]; button.classList.remove('ghost'); button.classList.add('primary'); }
    else if (isSecondary) { button.textContent = plan.secondary[1]; button.classList.remove('ghost'); button.classList.remove('primary'); }
    else button.classList.remove('primary');
  });
  var engineNote = document.getElementById('engine-status');
  if (engineNote) { engineNote.textContent = plan.engine; engineNote.hidden = !plan.engine; }
  var nextStep = document.getElementById('qq-next-step');
  if (nextStep) { nextStep.textContent = plan.nextStep; nextStep.hidden = !plan.nextStep || !!statusOwnsMessage; }
  var statusPill = document.getElementById('status');
  if (statusPill) {
    statusPill.dataset.state = state === 'running_online' ? 'ok' : (state === 'error' ? 'bad' : (state === 'waiting_qq' || state === 'starting' ? 'warn' : 'idle'));
  }
}
function updateColdStartGuide() {
  var bar = document.getElementById('coldstart-guide');
  if (!bar) return;
  var closed = false;
  try { closed = localStorage.getItem(COLD_KEY) === '1'; } catch (error) {}
  bar.hidden = !(coldState.tasks === 0 && !coldState.qqOnline && !closed);
}
function setColdStartTasks(count) {
  coldState.tasks = count;
  updateColdStartGuide();
}
function setColdStartQq(online) {
  coldState.qqOnline = !!online;
  updateColdStartGuide();
}
function pointToConnect() {
  var panel = document.getElementById('connect');
  if (!panel) return;
  var frozen = motionIsPaused();
  // 滚到登录说明本身（#connect 卡片有 3000px 高，滚到卡片顶仍然看不到说明）。
  // block 判据走共用 helper：矮目标 → center；万一回落到整卡也按页头对齐。
  var target = document.getElementById('qq-login-guide') || panel;
  scrollTargetIntoView(target, frozen ? 'auto' : 'smooth');
  if (frozen) return;
  panel.classList.remove('is-spotlight');
  void panel.offsetWidth;
  panel.classList.add('is-spotlight');
  window.setTimeout(function () { panel.classList.remove('is-spotlight'); }, 2000);
}
window.pointToConnect = pointToConnect;
function showQrAfterAction() {
  var box = document.getElementById('qq-login-guide');
  if (box) { box.open = true; scrollTargetIntoView(box, 'smooth'); }
}
function refreshQr() { applyEngineQrState(engineRunning); }
function refreshQrIfStale() {}
function applyQrStaleNote() {}
var setupStatusHoldUntil = 0;
var setupPollInFlight = false;
function holdSetupStatus() { setupStatusHoldUntil = Date.now() + 30000; }
function showFingerprintConfirm() { /* 本地安装包，不再需要确认指纹 */ }
function describeQQStatus(x) {
  if (x.online) return '已接入 · ' + (x.nickname || '在线');
  if (x.ok === false || x.phase === 'error') return x.error || '连接异常';
  if (x.running) return '待登录';
  return '未接入';
}
function checkSetup() {
  if (window.nhInstallInProgress) return;
  var controller = typeof AbortController === 'function' ? new AbortController() : null;
  var timer = controller ? window.setTimeout(function () { controller.abort(); }, 15000) : null;
  var request = {headers: {'X-Token': setupToken}};
  if (controller) request.signal = controller.signal;
  var finish = function () { if (timer !== null) { window.clearTimeout(timer); timer = null; } };
  return fetch('/api/engine/status', request).then(function (r) {
    return r.json().then(function (x) { if (!r.ok) throw Error(x.error || '请求失败'); return x; });
  }).then(function (x) {
    var ok = !!x.online;
    engineOnline = ok;
    setColdStartQq(ok);
    applyEngineQrState(!!x.running || ok);
    var state = !x.installed ? 'engine_missing'
      : (ok ? 'running_online'
        : (!x.running ? 'installed_not_running'
          : (x.phase === 'starting' ? 'starting' : (x.phase === 'error' ? 'error' : 'waiting_qq'))));
    applyQQConnectState(state, x.nickname || x.user_id || '', false);
    var s = document.getElementById('status');
    if (s) s.textContent = describeQQStatus(x);
    var link = document.getElementById('groups-connect-link');
    if (link) link.hidden = ok;
    // 轮询只更新登录状态，不重载群列表：以前每 5 秒重跑一次群列表读取，弹窗里的列表被反复清空重建，看起来一直在闪。
    if (groupPickerOpen()) {
      var msg = document.getElementById('groups-message');
      if (ok && !groupsLoaded && !groupsLoading && msg) msg.textContent = '正在读取群列表…';
      if (!ok && !groupsLoaded && !groupsLoading && msg) msg.textContent = '先登录 QQ 才能读取群列表。';
    }
  }).catch(function (e) {
    var s = document.getElementById('status');
    var reason = e && e.name === 'AbortError' ? '检查引擎状态超时，稍后自动重试' : (e && e.message || e);
    if (s) s.textContent = '连接检查失败：' + reason;
    applyQQConnectState('engine_missing', '', true);
  }).then(finish, finish);
}
function pollSetupStatus() {
  if (window.nhInstallInProgress || setupPollInFlight) return;
  setupPollInFlight = true;
  Promise.resolve(checkSetup()).then(function () { setupPollInFlight = false; }, function () { setupPollInFlight = false; });
}
function showQqMissingGuide() {
  var box = document.getElementById('install-result');
  if (!box) return;
  box.textContent = '';
  var wrap = document.createElement('div');
  wrap.id = 'qq-missing-guide';
  wrap.className = 'setting-note';
  var why = document.createElement('p');
  why.textContent = '先装官方 QQ：引擎不含 QQ.exe，要靠官方 QQ 才能跑。';
  var steps = document.createElement('ol');
  ['打开官方 QQ 下载页，装好 QQ NT', '打开 QQ 并登录要接入的账号', '回到本页点下面的「重新检测」']
    .forEach(function (t) { var li = document.createElement('li'); li.textContent = t; steps.appendChild(li); });
  var link = document.createElement('a');
  link.className = 'btn primary';
  link.href = 'https://im.qq.com/pcqq/index.shtml';
  link.target = '_blank';
  link.rel = 'noopener noreferrer';
  link.textContent = '下载官方 QQ';
  var recheck = document.createElement('button');
  recheck.type = 'button';
  recheck.className = 'btn';
  recheck.id = 'qq-redetect';
  recheck.textContent = '重新检测';
  recheck.onclick = function () { recheck.disabled = true; recheck.textContent = '正在检测…'; checkSetup(); window.setTimeout(function () { recheck.disabled = false; recheck.textContent = '重新检测'; }, 1500); };
  var manual = document.createElement('details');
  manual.className = 'fold';
  var summary = document.createElement('summary');
  summary.textContent = '已经装了 QQ 还是提示找不到？';
  var hint = document.createElement('p');
  hint.textContent = '在 .env 里加一行 NOTI_QQ_EXE=<你的 QQ.exe 完整路径>，重启后再点「重新检测」。';
  manual.appendChild(summary); manual.appendChild(hint);
  wrap.appendChild(why); wrap.appendChild(steps); wrap.appendChild(link); wrap.appendChild(recheck); wrap.appendChild(manual);
  box.appendChild(wrap);
}
var installPollTimer = null;
function formatInstallMegabytes(bytes) {
  var value = Number(bytes);
  if (!isFinite(value) || value < 0 || bytes === null || bytes === undefined) return '';
  return (value / 1048576).toFixed(1) + ' MB';
}
// 纯函数：把状态映射成一句话。缺数据就说缺的那部分，不估算总量、不编百分比。
function describeEngineInstall(status) {
  status = status || {};
  var stage = String(status.stage || '');
  var note = String(status.note || '').trim();
  if (stage === 'error') return '安装失败：' + (note || '没拿到原因，请重试或看日志');
  if (stage === 'complete') return '已安装完成';
  if (stage === 'download') {
    var downloaded = formatInstallMegabytes(status.downloaded_bytes);
    var total = formatInstallMegabytes(status.total_bytes);
    if (!downloaded) return '正在下载引擎…';
    if (!total) return '正在下载引擎：已下载 ' + downloaded;
    var percent = Math.round(Number(status.downloaded_bytes) / Number(status.total_bytes) * 100);
    if (!isFinite(percent)) return '正在下载引擎：' + downloaded + ' / ' + total;
    return '正在下载引擎：' + downloaded + ' / ' + total + '（' + Math.max(0, Math.min(100, percent)) + '%）';
  }
  if (stage === 'verify') return '正在校验安装包';
  if (stage === 'extract') {
    var hasDone = status.done !== null && status.done !== undefined && status.total !== null && status.total !== undefined;
    if (hasDone && Number(status.total) > 0) return '正在解压：' + Number(status.done) + '/' + Number(status.total) + ' 个文件';
    var hasEntries = status.extracted !== null && status.extracted !== undefined && status.entries !== null && status.entries !== undefined;
    if (hasEntries) return '正在解压：' + status.extracted + '/' + status.entries + ' 个文件';
    return '正在解压…';
  }
  if (stage === 'install') return '正在安装';
  if (status.running === true) return '正在安装…';
  return '';
}
function renderEngineInstallProgress(status) {
  var box = document.getElementById('install-result');
  var text = describeEngineInstall(status);
  if (box && text) box.textContent = text;
}
function stopInstallPolling() {
  if (installPollTimer !== null) { window.clearInterval(installPollTimer); installPollTimer = null; }
  window.nhInstallInProgress = false;
}
function pollInstallStatus() {
  if (document.hidden) return;   // 页面在后台就别刷接口，回来再接着跑
  setupApi('/api/engine/install/status', {cache: 'no-store', timeoutMs: 10000}).then(function (status) {
    if (!status || typeof status !== 'object') return;
    var stage = String(status.stage || '');
    if (stage === 'complete' || stage === 'error') {
      renderEngineInstallProgress(status);
      stopInstallPolling();
      if (stage === 'complete' && typeof checkSetup === 'function') checkSetup();
      return;
    }
    if (status.running === true || stage === 'download' || stage === 'verify' || stage === 'extract' || stage === 'install') {
      renderEngineInstallProgress(status);
    }
  }).catch(function () { /* 单次轮询失败不打断安装，下一秒再试 */ });
}
function startInstallPolling() {
  stopInstallPolling();
  window.nhInstallInProgress = true;
  pollInstallStatus();
  installPollTimer = window.setInterval(pollInstallStatus, 1000);
}
function groupCategoryName(category) { return ({course:'课程通知',activity:'活动通知',market:'交易群',chat:'聊天群',other:'其它'})[category] || '其它'; }
// 群/课程可见名清洗与兜底：不把群号或乱码直接端给用户。与 settings.js 各自保留一份，
// 这样两份脚本单独加载或在测试里抽函数时都能用。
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
function pickReadableName(id, candidates) {
  for (var i = 0; i < candidates.length; i += 1) {
    var candidate = cleanDisplayName(candidates[i]);
    if (candidate && !isIdLikeName(candidate, id)) return candidate;
  }
  return '';
}
function groupPickerDialog() { return document.getElementById('group-picker-dialog'); }
function groupPickerOpen() { var dialog = groupPickerDialog(); return !!(dialog && !dialog.hidden); }
function updateGroupSummary(count) {
  var summary = document.getElementById('group-entry-summary');
  if (!summary) return;
  if (typeof count !== 'number' || !isFinite(count)) { summary.textContent = '未选择订阅群'; return; }
  summary.textContent = count > 0 ? ('已订阅 ' + count + ' 个群') : '未选择订阅群';
}
function refreshGroupSummary() {
  if (typeof setupApi !== 'function') return;
  setupApi('/api/settings', {cache: 'no-store'}).then(function (v) {
    var list = v && (v.group_whitelist || v.groups);
    if (Array.isArray(list)) updateGroupSummary(list.length);
  }).catch(function () {});
}
function groupRowSelected(group) {
  if (groupRenderSelection && Object.prototype.hasOwnProperty.call(groupRenderSelection, group.group_id)) {
    return !!groupRenderSelection[group.group_id];
  }
  var saved = groupSaved[group.group_id];
  return (saved && Object.prototype.hasOwnProperty.call(saved, 'selected')) ? !!saved.selected : !!group.suggested;
}
function restoreGroupSelection() {
  if (!Array.isArray(groupLastRows)) return;
  var byId = Object.create(null);
  groupLastRows.forEach(function (g) { byId[g.group_id] = g; });
  document.querySelectorAll('#groups input[type="checkbox"][value]').forEach(function (input) {
    var g = byId[String(input.value)];
    input.checked = g ? groupRowSelected(g) : false;
  });
}
function closeGroupPicker() {
  var dialog = groupPickerDialog();
  if (!dialog || dialog.hidden) return;
  restoreGroupSelection();
  dialog.hidden = true;
  document.body.classList.remove('group-picker-open');
  var opener = document.getElementById('open-group-picker');
  if (opener && typeof opener.focus === 'function') opener.focus({preventScroll: true});
}
function openGroupPicker() {
  var dialog = groupPickerDialog();
  if (!dialog) return;
  dialog.hidden = false;
  document.body.classList.add('group-picker-open');
  var close = document.getElementById('group-picker-close');
  if (close && typeof close.focus === 'function') close.focus({preventScroll: true});
  if (engineOnline) loadGroups();
  else {
    var msg = document.getElementById('groups-message'), link = document.getElementById('groups-connect-link');
    if (!groupsLoaded && msg) msg.textContent = '先登录 QQ 才能读取群列表。';
    if (link) link.hidden = false;
  }
}
window.openGroupPicker = openGroupPicker;
window.closeGroupPicker = closeGroupPicker;
function addGroupRow(list, group, suggested, selected) {
  var row = document.createElement('div');
  row.className = 'group-row';
  row.dataset.suggested = suggested ? 'true' : 'false';
  row.dataset.pinned = group.pinned ? 'true' : 'false';
  row.dataset.active = group.last_active_at ? 'true' : 'false';
  row.dataset.category = group.category || '';
  row.dataset.groupId = group.group_id;
  row.dataset.search = [group.name, group.alias || '', group.remark || '', group.group_id].join(' ').toLocaleLowerCase();
  var label = document.createElement('label');
  label.className = 'group-row-main';
  var input = document.createElement('input');
  input.type = 'checkbox'; input.value = group.group_id; input.checked = selected;
  input.setAttribute('aria-label', '订阅 ' + group.name + '，群号 ' + group.group_id);
  label.appendChild(input);
  var meta = document.createElement('span');
  meta.className = 'group-meta';
  var name = document.createElement('span');
  name.className = 'group-name';
  name.textContent = group.name;
  meta.appendChild(name);
  var category = document.createElement('span');
  category.className = 'category-badge';
  category.textContent = groupCategoryName(group.category);
  if (!group.category) category.hidden = true;
  meta.appendChild(category);
  if (group.pinned || group.savedSelected) {
    var pinBadge = document.createElement('span');
    pinBadge.className = 'pin-badge';
    pinBadge.textContent = group.pinned ? '置顶' : '已订阅';
    meta.appendChild(pinBadge);
  }
  if (group.last_active_at) {
    var activeBadge = document.createElement('span');
    activeBadge.className = 'active-badge';
    activeBadge.textContent = '最近有消息';
    activeBadge.title = '最近收到群消息：' + String(group.last_active_at).replace('T', ' ').slice(0, 16);
    meta.appendChild(activeBadge);
  }
  if (suggested) {
    var suggestBadge = document.createElement('span');
    suggestBadge.className = 'suggest-badge';
    suggestBadge.textContent = '建议订阅';
    meta.appendChild(suggestBadge);
  }
  if (group.reason) {
    var reason = document.createElement('span');
    reason.className = 'suggest-reason';
    reason.textContent = group.reason;
    meta.appendChild(reason);
  }
  label.appendChild(meta);
  row.appendChild(label);
  var pin = document.createElement('button');
  pin.type = 'button';
  pin.className = 'group-pin';
  pin.dataset.pinGroup = group.group_id;
  pin.setAttribute('aria-pressed', group.pinned ? 'true' : 'false');
  pin.setAttribute('aria-label', (group.pinned ? '取消置顶 ' : '置顶 ') + group.name);
  pin.title = group.pinned ? '取消手动置顶' : '手动置顶这个群，排在列表最前面';
  pin.textContent = group.pinned ? '已置顶' : '置顶';
  row.appendChild(pin);
  list.appendChild(row);
}
var groupFilterKey = 'all';
var GROUP_FILTER_LABELS = {all: '全部', suggested: '建议订阅', active: '最近有消息', course: '课程通知', activity: '活动通知', market: '二手', chat: '闲聊', other: '其它'};
function renderQQFilterChips() {
  var root = document.getElementById('qq-group-filters');
  if (!root || !Array.isArray(groupLastRows)) return;
  var present = Object.create(null);
  groupLastRows.forEach(function (g) { if (g.category) present[g.category] = true; });
  var keys = ['all', 'suggested', 'active'];
  ['course', 'activity', 'market', 'chat', 'other'].forEach(function (cat) {
    if (present[cat]) keys.push(cat);
  });
  if (keys.indexOf(groupFilterKey) < 0) groupFilterKey = 'all';
  root.textContent = '';
  keys.forEach(function (key) {
    var button = document.createElement('button');
    button.type = 'button';
    button.className = 'group-filter-chip';
    button.dataset.groupFilter = key;
    button.setAttribute('aria-pressed', groupFilterKey === key ? 'true' : 'false');
    button.textContent = GROUP_FILTER_LABELS[key] || key;
    button.onclick = function () { groupFilterKey = key; renderGroupFilter(); };
    root.appendChild(button);
  });
}
function renderGroupFilter() {
  var input = document.getElementById('group-search');
  var query = input ? String(input.value || '').trim().toLocaleLowerCase() : '';
  var rows = [].slice.call(document.querySelectorAll('#groups .group-row'));
  var shown = 0;
  rows.forEach(function (row) {
    var hitFilter = groupFilterKey === 'all'
      || (groupFilterKey === 'suggested' && row.dataset.suggested === 'true')
      || (groupFilterKey === 'active' && row.dataset.active === 'true')
      || (groupFilterKey !== 'all' && groupFilterKey !== 'suggested' && groupFilterKey !== 'active' && row.dataset.category === groupFilterKey);
    var hitQuery = !query || String(row.dataset.search || '').indexOf(query) >= 0;
    var visible = hitFilter && hitQuery;
    row.hidden = !visible;
    if (visible) shown += 1;
  });
  document.querySelectorAll('#qq-group-filters .group-filter-chip').forEach(function (chip) {
    chip.setAttribute('aria-pressed', chip.dataset.groupFilter === groupFilterKey ? 'true' : 'false');
  });
  document.querySelectorAll('#groups [data-group-section]').forEach(function (section) {
    var hasRows = !!section.querySelector('.group-row');
    var emptySection = section.dataset.emptySection === '1';
    if (!hasRows && !emptySection) { section.hidden = true; return; }
    if (!hasRows && emptySection) { section.hidden = !!(query || groupFilterKey !== 'all'); return; }
    section.hidden = !section.querySelector('.group-row:not([hidden])');
  });
  var nomatch = document.querySelector('#groups [data-group-nomatch]');
  if (nomatch) nomatch.hidden = shown > 0 || !rows.length;
}
function qqOrderValue(group) {
  return (typeof group.qqIndex === 'number' && isFinite(group.qqIndex)) ? group.qqIndex : 999999;
}
function byQqIndex(a, b) {
  var diff = qqOrderValue(a) - qqOrderValue(b);
  return diff || String(a.group_id).localeCompare(String(b.group_id));
}
function appendGroupSection(root, label, rows, extraClass, sectionKey) {
  var section = document.createElement('section');
  section.className = 'group-category' + (extraClass ? ' ' + extraClass : '');
  if (sectionKey) section.dataset.groupSection = sectionKey;
  var heading = document.createElement('h3');
  heading.textContent = label;
  section.appendChild(heading);
  var list = document.createElement('div');
  list.className = 'group-list';
  rows.forEach(function (g) { addGroupRow(list, g, !!g.suggested, groupRowSelected(g)); });
  section.appendChild(list);
  root.appendChild(section);
  return section;
}
// 排序：手动置顶的群按 QQ 返回顺序排在最前；其余全部严格按 QQ 返回顺序。
// 最近有消息只是行内徽标和筛选条件，不再把群提到置顶区。
function renderGroupList() {
  var root = document.getElementById('groups');
  if (!root || !Array.isArray(groupLastRows)) return;
  root.textContent = '';
  var rows = groupLastRows.map(function (g) {
    var saved = groupSaved[g.group_id];
    return Object.assign({}, g, {
      pinned: !!groupPinned[g.group_id],
      savedSelected: !!(saved && saved.selected)
    });
  });
  // 「我的置顶」= 手动置顶 + 已保存订阅（与文档约定一致）；旧版本保存的订阅
  // 不在置顶配置里，也要一打开就进置顶区，不能等再保存一次。
  var pinnedRows = rows.filter(function (g) { return g.pinned || g.savedSelected; }).sort(byQqIndex);
  var allRows = rows.filter(function (g) { return !g.pinned && !g.savedSelected; }).sort(byQqIndex);
  var pinnedSection = document.createElement('section');
  pinnedSection.className = 'group-category pinned-groups';
  pinnedSection.dataset.groupSection = 'pinned';
  var pinnedHeading = document.createElement('h3');
  pinnedHeading.textContent = '我的置顶（' + pinnedRows.length + '）';
  pinnedSection.appendChild(pinnedHeading);
  var pinnedList = document.createElement('div');
  pinnedList.className = 'group-list';
  pinnedRows.forEach(function (g) { addGroupRow(pinnedList, g, !!g.suggested, groupRowSelected(g)); });
  pinnedSection.appendChild(pinnedList);
  if (!pinnedRows.length) {
    pinnedSection.dataset.emptySection = '1';
    var pinnedEmpty = document.createElement('p');
    pinnedEmpty.className = 'group-empty';
    pinnedEmpty.textContent = '暂无置顶或已订阅群聊';
    pinnedSection.appendChild(pinnedEmpty);
  }
  root.appendChild(pinnedSection);
  var allSection = document.createElement('section');
  allSection.className = 'group-category all-groups';
  allSection.dataset.groupSection = 'all';
  var allHeading = document.createElement('h3');
  allHeading.textContent = '全部群聊（' + allRows.length + '）';
  allSection.appendChild(allHeading);
  var allList = document.createElement('div');
  allList.className = 'group-list';
  allRows.forEach(function (g) { addGroupRow(allList, g, !!g.suggested, groupRowSelected(g)); });
  allSection.appendChild(allList);
  root.appendChild(allSection);
  var nomatch = document.createElement('p');
  nomatch.className = 'group-empty gsel-nomatch';
  nomatch.dataset.groupNomatch = '1';
  nomatch.hidden = true;
  nomatch.textContent = '没有符合当前筛选的群。';
  root.appendChild(nomatch);
  renderQQFilterChips();
}
function groupRowName(id, suggestion, saved) {
  var sugName = suggestion ? pickReadableName(id, [suggestion.name, suggestion.group_name]) : '';
  var savedName = saved ? pickReadableName(id, [saved.name, saved.group_name]) : '';
  var extraName = pickReadableName(id, [
    suggestion && suggestion.remark, suggestion && suggestion.group_name,
    saved && saved.remark, saved && saved.group_name
  ]);
  return sugName || savedName || extraName || displayName('', id, '未命名群聊');
}
function groupCategoryOf(value) {
  return ['course','activity','market','chat','other'].indexOf(value) >= 0 ? value : 'other';
}
function groupSuggestedOf(category, value) {
  return value === true && ['course','activity'].indexOf(category) >= 0;
}
function renderGroupSource(state, suggestion, error) {
  var source = document.getElementById('group-source');
  if (!source) return;
  source.textContent = '';
  if (state === 'pending') {
    source.hidden = false;
    source.dataset.source = 'pending';
    source.textContent = '正在识别群类型…';
    return;
  }
  if (state === 'error') {
    source.hidden = false;
    source.dataset.source = 'unavailable';
    var fallback = document.createElement('span');
    fallback.className = 'group-source-error';
    fallback.textContent = '智能分组暂不可用，群列表可照常勾选和保存：' + String(error || '');
    source.appendChild(fallback);
    return;
  }
  source.hidden = false;
  source.dataset.source = suggestion.source === 'llm' || suggestion.source === 'heuristic' ? suggestion.source : 'unknown';
  var sourceName = suggestion.source === 'llm' ? 'AI 识别' : suggestion.source === 'heuristic' ? '按关键词识别' : '来源未提供';
  var strong = document.createElement('strong'); strong.textContent = sourceName; source.appendChild(strong);
  if (suggestion.error) { var note = document.createElement('span'); note.className = 'group-source-error'; note.textContent = ' ' + String(suggestion.error); source.appendChild(note); }
}
function updateRowFromSuggestion(group, item, saved) {
  group.name = groupRowName(group.group_id, item, saved);
  group.alias = String(item.alias || (saved && saved.alias) || '');
  group.remark = String(item.remark || (saved && saved.remark) || '');
  group.category = groupCategoryOf(item.category);
  group.suggested = groupSuggestedOf(group.category, item.suggested);
  group.reason = String(item.reason || '');
}
function updateGroupRowElement(rowEl, group) {
  if (!rowEl) return;
  rowEl.dataset.suggested = group.suggested ? 'true' : 'false';
  rowEl.dataset.category = group.category || '';
  rowEl.dataset.search = [group.name, group.alias || '', group.remark || '', group.group_id].join(' ').toLocaleLowerCase();
  var nameEl = rowEl.querySelector('.group-name');
  if (nameEl) nameEl.textContent = group.name;
  var input = rowEl.querySelector('input[type="checkbox"]');
  if (input) input.setAttribute('aria-label', '订阅 ' + group.name + '，群号 ' + group.group_id);
  var categoryEl = rowEl.querySelector('.category-badge');
  if (categoryEl) {
    categoryEl.textContent = groupCategoryName(group.category);
    categoryEl.hidden = !group.category;
  }
  var meta = rowEl.querySelector('.group-meta');
  if (!meta) return;
  var badge = meta.querySelector('.suggest-badge');
  if (group.suggested) {
    if (!badge) {
      badge = document.createElement('span');
      badge.className = 'suggest-badge';
      badge.textContent = '建议订阅';
      var existingReason = meta.querySelector('.suggest-reason');
      if (existingReason) meta.insertBefore(badge, existingReason); else meta.appendChild(badge);
    }
  } else if (badge) {
    badge.remove();
  }
  var reasonEl = meta.querySelector('.suggest-reason');
  if (group.reason) {
    if (!reasonEl) {
      reasonEl = document.createElement('span');
      reasonEl.className = 'suggest-reason';
      meta.appendChild(reasonEl);
    }
    reasonEl.textContent = group.reason;
  } else if (reasonEl) {
    reasonEl.remove();
  }
}
function rerenderGroupsPreservingDraft() {
  var root = document.getElementById('groups');
  var scrollTop = root ? root.scrollTop : 0;
  var draft = Object.create(null);
  document.querySelectorAll('#groups input[type="checkbox"][value]').forEach(function (input) {
    draft[String(input.value)] = !!input.checked;
  });
  groupRenderSelection = draft;
  try { renderGroupList(); renderGroupFilter(); } finally { groupRenderSelection = null; }
  root = document.getElementById('groups');
  if (root) root.scrollTop = scrollTop;
}
function applyGroupSuggestion(suggestion) {
  var rows = Array.isArray(groupLastRows) ? groupLastRows : [];
  var byId = Object.create(null);
  (suggestion.groups || []).forEach(function (item) {
    if (!item || item.group_id === undefined || item.group_id === null) throw Error('群组数据缺少群号');
    byId[String(item.group_id)] = item;
  });
  var elements = Object.create(null);
  document.querySelectorAll('#groups .group-row').forEach(function (rowEl) {
    elements[rowEl.dataset.groupId] = rowEl;
  });
  var seen = Object.create(null);
  var added = false;
  rows.forEach(function (g) {
    seen[g.group_id] = true;
    var item = byId[g.group_id];
    if (item) updateRowFromSuggestion(g, item, groupSaved[g.group_id]);
  });
  (suggestion.groups || []).forEach(function (item) {
    var id = String(item.group_id);
    if (seen[id]) return;
    seen[id] = true;
    var saved = groupSaved[id] || null;
    var row = {
      group_id: id,
      alias: String((saved && saved.alias) || item.alias || ''),
      remark: String(item.remark || (saved && saved.remark) || ''),
      category: 'other',
      suggested: false,
      reason: '',
      qqIndex: 999999,
      last_active_at: saved && saved.last_active_at ? String(saved.last_active_at) : ''
    };
    updateRowFromSuggestion(row, item, saved);
    rows.push(row);
    added = true;
  });
  groupLastRows = rows;
  renderGroupSource('ready', suggestion);
  if (added) {
    rerenderGroupsPreservingDraft();
    return;
  }
  rows.forEach(function (g) {
    if (elements[g.group_id]) updateGroupRowElement(elements[g.group_id], g);
  });
  renderQQFilterChips();
  renderGroupFilter();
}
function loadGroupSuggestions(seq) {
  setupApi('/api/groups/suggest', {cache: 'no-store', timeoutMs: 180000}).then(function (suggestion) {
    if (seq !== groupsRequestSeq) return;
    if (!suggestion || suggestion.ok === false || !Array.isArray(suggestion.groups)) {
      throw Error((suggestion && suggestion.error) || '群组建议暂不可用');
    }
    applyGroupSuggestion(suggestion);
  }).catch(function (e) {
    if (seq !== groupsRequestSeq) return;
    renderGroupSource('error', null, (e && e.message) || e);
  });
}
function loadGroups() {
  if (groupsLoading) return;
  var message = document.getElementById('groups-message'), controls = document.getElementById('groupbox-controls');
  groupsLoading = true;
  var seq = ++groupsRequestSeq;
  // 已有列表时静默刷新：不清空旧行、不藏按钮，避免弹窗里的列表闪一下。
  if (!groupsLoaded) {
    if (message) message.textContent = '正在读取群列表…';
    if (controls) controls.hidden = true;
  }
  setupApi('/api/engine/groups', {cache: 'no-store'}).then(function (persisted) {
    if (seq !== groupsRequestSeq) return;
    if (!persisted || !persisted.ok || !Array.isArray(persisted.groups)) {
      var reason = (persisted && persisted.error) || '引擎接口没应答';
      if (typeof friendlyError === 'function') reason = friendlyError(reason);
      throw Error(reason);
    }
    var previous = Object.create(null);
    (groupLastRows || []).forEach(function (g) { previous[g.group_id] = g; });
    var saved = Object.create(null), pinned = Object.create(null), normalized = [];
    var pinnedOrder = Array.isArray(persisted.pinned_groups)
      ? persisted.pinned_groups.map(function (id) { return String(id); }) : [];
    pinnedOrder.forEach(function (id) { pinned[id] = true; });
    persisted.groups.forEach(function (g, index) {
      if (!g || g.group_id === undefined || g.group_id === null) return;
      var id = String(g.group_id);
      saved[id] = g;
      if ((g.manual_pinned || g.pinned) && !pinned[id]) { pinned[id] = true; pinnedOrder.push(id); }
      var old = previous[id] || null;
      normalized.push({
        group_id: id,
        name: groupRowName(id, null, g),
        alias: String((old && old.alias) || g.alias || ''),
        remark: String(g.remark || ''),
        category: old && old.category ? old.category : '',
        suggested: !!(old && old.suggested),
        reason: old && old.reason ? old.reason : '',
        qqIndex: (typeof g.source_index === 'number' && isFinite(g.source_index)) ? g.source_index : index,
        last_active_at: g.last_active_at ? String(g.last_active_at) : ''
      });
    });
    if (!normalized.length) throw Error('暂未读取到群组，请确认 QQ 已登录后重试。');
    // 已订阅/已置顶但引擎这次没返回的群也要占位显示，保存时不能把它们误删。
    var present = Object.create(null);
    normalized.forEach(function (g) { present[g.group_id] = true; });
    var missingIds = [];
    (Array.isArray(persisted.selected_groups) ? persisted.selected_groups : []).forEach(function (id) {
      id = String(id); if (!present[id] && missingIds.indexOf(id) < 0) missingIds.push(id);
    });
    pinnedOrder.forEach(function (id) {
      if (!present[id] && missingIds.indexOf(id) < 0) missingIds.push(id);
    });
    missingIds.forEach(function (id, offset) {
      var old = previous[id] || null;
      var isSelected = Array.isArray(persisted.selected_groups)
        && persisted.selected_groups.map(String).indexOf(id) >= 0;
      saved[id] = {group_id: id, selected: isSelected, pinned: !!pinned[id], name: old ? old.name : ''};
      normalized.push({
        group_id: id,
        name: (old && old.name) || displayName('', id, '未命名群聊'),
        alias: '', remark: '', category: '', suggested: false,
        reason: '这次没从 QQ 读到这个群，先保留订阅状态',
        qqIndex: 900000 + offset, last_active_at: ''
      });
    });
    groupSaved = saved;
    groupPinned = pinned;
    groupPinnedOrder = pinnedOrder;
    groupLastRows = normalized;
    renderGroupList(); renderGroupFilter();
    if (controls) controls.hidden = false;
    groupsLoaded = true;
    groupsLoading = false;
    var link = document.getElementById('groups-connect-link');
    if (link) link.hidden = true;
    updateGroupSummary(normalized.filter(groupRowSelected).length);
    if (message) message.textContent = '群组 ' + normalized.length + ' 个；已订阅状态已载入。';
    renderGroupSource('pending');
    loadGroupSuggestions(seq);
  }).catch(function (e) {
    if (seq !== groupsRequestSeq) return;
    groupsLoading = false;
    if (message) message.textContent = '群列表读取失败：' + e.message;
    var link = document.getElementById('groups-connect-link');
    if (link) link.hidden = false;
    if (controls) controls.hidden = false;
  });
}
function saveGroupSelection() {
  var save = document.getElementById('save');
  if (!save || save.disabled) return;
  var groups = [].slice.call(document.querySelectorAll('#groups input:checked')).map(function (input) { return input.value; });
  if (!groups.length && !window.confirm('未选择任何群，将清空所有订阅。确认继续？')) return;
  save.disabled = true;
  var result = document.getElementById('result');
  if (result) result.textContent = '正在保存…';
  setupApi('/api/subscriptions', {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({groups: groups})}).then(function (payload) {
    if (!payload || !payload.applied) throw Error((payload && payload.error) || '服务端未保存订阅');
    if (result) result.textContent = '已保存订阅（共 ' + groups.length + ' 个群）。';
    updateGroupSummary(groups.length);
    var next = Object.create(null);
    (groupLastRows || []).forEach(function (g) { next[g.group_id] = {selected: groups.indexOf(g.group_id) >= 0, name: g.name, last_active_at: g.last_active_at}; });
    groupSaved = next;
    // 后端在保存订阅时会把本次勾选的群合并进置顶列表并返回最新 pinned；
    // 必须用返回的 pinned 重渲染，勾选的订阅群才能立刻出现在「我的置顶」区。
    var pinnedIds = Array.isArray(payload.pinned) ? payload.pinned : groupPinnedOrder.concat(groups);
    var pinned = Object.create(null);
    groupPinnedOrder = [];
    pinnedIds.forEach(function (id) {
      id = String(id);
      if (!pinned[id]) { pinned[id] = true; groupPinnedOrder.push(id); }
    });
    groupPinned = pinned;
    renderGroupList(); renderGroupFilter();
  }).catch(function (error) {
    if (result) result.textContent = '保存失败：' + ((error && error.message) || error);
  }).then(function () { save.disabled = false; });
}
function onGroupPinClick(event) {
  var pin = event.target && event.target.closest ? event.target.closest('.group-pin') : null;
  if (!pin || pin.disabled) return;
  event.preventDefault();
  var id = pin.getAttribute('data-pin-group');
  if (!id) return;
  var next = groupPinnedOrder.filter(function (key) { return key !== id; });
  if (!groupPinned[id]) next.push(id);
  pin.disabled = true;
  var result = document.getElementById('result');
  setupApi('/api/subscriptions', {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({pinned: next})}).then(function (payload) {
    if (!payload || !payload.applied) throw Error((payload && payload.error) || '服务端没有保存置顶');
    var savedList = Array.isArray(payload.pinned) ? payload.pinned : next;
    var pinned = Object.create(null);
    groupPinnedOrder = [];
    savedList.forEach(function (item) {
      item = String(item);
      if (!pinned[item]) { pinned[item] = true; groupPinnedOrder.push(item); }
    });
    groupPinned = pinned;
    rerenderGroupsPreservingDraft();
    if (result) result.textContent = pinned[id] ? '已置顶，排在最上面。' : '已取消置顶。';
    var moved = [].slice.call(document.querySelectorAll('#groups .group-pin')).filter(function (button) { return button.getAttribute('data-pin-group') === id; })[0];
    if (moved && typeof moved.focus === 'function') moved.focus({preventScroll: true});
  }).catch(function (error) {
    pin.disabled = false;
    if (result) result.textContent = '置顶保存失败：' + ((error && error.message) || error);
  });
}
function initGroupPicker() {
  var dialog = groupPickerDialog();
  if (!dialog) return;
  var opener = document.getElementById('open-group-picker');
  if (opener) opener.onclick = openGroupPicker;
  var close = document.getElementById('group-picker-close');
  if (close) close.onclick = closeGroupPicker;
  dialog.addEventListener('click', function (event) { if (event.target === dialog) closeGroupPicker(); });
  document.addEventListener('keydown', function (event) {
    if (event.key === 'Escape' && groupPickerOpen()) { event.preventDefault(); closeGroupPicker(); }
  });
  var link = document.getElementById('groups-connect-link');
  if (link) link.onclick = function (event) { event.preventDefault(); closeGroupPicker(); if (typeof pointToConnect === 'function') pointToConnect(); };
  var search = document.getElementById('group-search');
  if (search) {
    search.addEventListener('input', function (event) { if (!event.isComposing) renderGroupFilter(); });
    search.addEventListener('compositionend', renderGroupFilter);
  }
  var retry = document.getElementById('retry-groups');
  if (retry) retry.onclick = loadGroups;
  var selectSuggested = document.getElementById('select-suggested');
  if (selectSuggested) selectSuggested.onclick = function () {
    document.querySelectorAll('#groups .group-row[data-suggested="true"]').forEach(function (row) {
      if (row.hidden) return;
      var input = row.querySelector('input[type="checkbox"]');
      if (input) input.checked = true;
    });
  };
  var clear = document.getElementById('clear-groups');
  if (clear) clear.onclick = function () { document.querySelectorAll('#groups input[type="checkbox"]').forEach(function (input) { input.checked = false; }); };
  var save = document.getElementById('save');
  if (save) save.onclick = saveGroupSelection;
  var root = document.getElementById('groups');
  if (root) root.addEventListener('click', onGroupPinClick);
}
function runAutoSetup() {
  var button = document.getElementById('auto-setup'), steps = document.getElementById('steps');
  if (!button) return;
  button.disabled = true;
  startInstallPolling();
  if (steps) steps.textContent = '正在安装 QQ 引擎…';
  setupApi('/api/engine/install', {method: 'POST', body: '{}', headers: {'Content-Type': 'application/json'}, timeoutMs: 0})
    .then(function (result) {
      stopInstallPolling();
      if (!result.ok) throw Error(result.error || '安装失败');
      if (steps) steps.textContent = '引擎已装好，正在启动…';
      return setupApi('/api/engine/launch', {method: 'POST', body: '{}', headers: {'Content-Type': 'application/json'}, timeoutMs: 120000});
    })
    .then(function (launched) {
      if (steps) steps.textContent = launched && launched.ok ? '引擎已启动。请打开 QQ 并登录。' : '引擎启动未完成：' + ((launched && launched.error) || '未知原因');
      checkSetup();
    })
    .catch(function (error) { holdSetupStatus(); if (steps) steps.textContent = '安装失败：' + ((error && error.message) || error); })
    .then(function () { stopInstallPolling(); button.disabled = false; });
}
function run() {
  var button = document.getElementById('go');
  if (!button) return;
  button.disabled = true;
  var steps = document.getElementById('steps');
  if (steps) steps.textContent = '正在启动引擎…';
  setupApi('/api/engine/launch', {method: 'POST', body: '{}', headers: {'Content-Type': 'application/json'}, timeoutMs: 120000})
    .then(function (x) {
      if (!x.ok) throw Error(x.error || '启动失败');
      if (steps) steps.textContent = x.waiting_for_login ? '引擎已就绪，请打开 QQ 并登录。' : '引擎已启动。';
      checkSetup();
    })
    .catch(function (e) { holdSetupStatus(); if (steps) steps.textContent = '启动失败：' + e.message; })
    .then(function () { button.disabled = false; });
}
function runRestart() {
  var button = document.getElementById('restart-engine'), steps = document.getElementById('steps');
  if (!button) return;
  button.disabled = true;
  if (steps) steps.textContent = '正在重启引擎…';
  setupApi('/api/engine/restart', {method: 'POST', body: '{}', headers: {'Content-Type': 'application/json'}, timeoutMs: 120000})
    .then(function (x) {
      if (!x.ok) throw Error(x.error || '重启失败');
      if (steps) steps.textContent = x.waiting_for_login ? '引擎已重启，请打开 QQ 并登录。' : '引擎已重启。';
      checkSetup();
    })
    .catch(function (e) { holdSetupStatus(); if (steps) steps.textContent = '重启失败：' + e.message; })
    .then(function () { button.disabled = false; });
}
function runOpenQq() {
  var button = document.getElementById('open-qq');
  if (!button || button.disabled) return;
  button.disabled = true;
  var steps = document.getElementById('steps');
  if (steps) steps.textContent = '正在打开 QQ…';
  setupApi('/api/engine/open-qq', {method: 'POST', body: '{}', headers: {'Content-Type': 'application/json'}, timeoutMs: 60000})
    .then(function (x) {
      if (!x.ok) throw Error(x.error || '打开 QQ 失败');
      if (steps) steps.textContent = '已打开 QQ，请登录；登录后小诺会自动接入。';
      checkSetup();
    })
    .catch(function (e) { holdSetupStatus(); if (steps) steps.textContent = '打开 QQ 失败：' + e.message; })
    .then(function () { button.disabled = false; });
}
function initOnboarding() {
  var modal=document.getElementById('onboarding');
  var button=document.getElementById('onboarding-accept');
  var close=document.getElementById('onboarding-close');
  if(!modal||!button)return;
  var accepted=false;
  // 这是「风险提示」，不是要用户签的协议：所以只留一个「我知道了」。
  // 从哪条路关掉（按钮 / × / Esc / 点遮罩）都算看过了，都记一次，不会下次再弹；
  // 旧版那两个按钮（一个假装要同意 + 一个「以后再说」）等于不同意也能用，是假门，已删。
  function persistAccept(){
    if(accepted)return;
    accepted=true;
    function send(attempt){
      fetch('/api/onboarding/accept',{method:'POST',headers:{'Content-Type':'application/json'},body:'{}'}).then(function(response){if(!response.ok)throw Error('accept failed');}).catch(function(error){
        if(attempt<2){window.setTimeout(function(){send(attempt+1);},2000);}
        else if(window.console&&window.console.warn)window.console.warn('Onboarding acceptance could not be saved:',error);
      });
    }
    send(1);
  }
  function closeOnboarding(){modal.hidden=true;persistAccept();}
  function openOnboarding(){modal.hidden=false;button.disabled=false;}
  if(close)close.onclick=closeOnboarding;
  modal.addEventListener('click',function(event){if(event.target===modal)closeOnboarding();});
  document.addEventListener('keydown',function(event){if(event.key==='Escape'&&!modal.hidden)closeOnboarding();});
  button.onclick=function(){button.disabled=true;closeOnboarding();};
  // 首屏不再自动弹风险提示（用户要求「不要弹窗」）：入口在「设置 → 关于与支持」的「使用须知」，点了才开。
  var opener=document.getElementById('onboarding-open');
  if(opener)opener.onclick=openOnboarding;
}

// 托管状态胶囊 + 新手引导：让「启动引擎 → 登录 QQ → 选群」这条路径自己找上门。
// CTA 只收起当前页面的引导；刷新页面或主动点托管胶囊可以重新打开。
var journeyPaused=false;
function journeyDismissed(){try{return localStorage.getItem('qq_digest_journey_hidden')==='1';}catch(error){return false;}}
function applyHostingState(status){
  var pill=document.getElementById('host-state'), label=document.getElementById('host-state-label'), quick=document.getElementById('host-quick');
  if(!pill||!quick)return;
  var reachable=!!(status&&status.ok), active=!!(status&&status.hosting_active), running=!!(status&&status.engine_running)||active, online=!!(status&&status.engine_online);
  pill.setAttribute('data-state',reachable?(active?'active':(running?'idle':'offline')):'offline');
  if(label){
    if(!reachable)label.textContent='读不到本机服务';
    else if(active)label.textContent=online?'托管中':'托管已开启，等待登录 QQ';
    else if(running)label.textContent=online?'已登录，未开启托管':'引擎已启动，未登录';
    else label.textContent='未托管';
  }
  quick.setAttribute('data-desired',active?'stop':'start');
  quick.textContent=active?'结束托管':'开始托管';
  quick.setAttribute('aria-label',active?'结束托管：停止引擎':'开始托管：启动引擎');
  quick.disabled=!reachable;
}
function startHostingAction(desired,trigger){
  var quick=document.getElementById('host-quick');
  if(quick)quick.disabled=true;
  if(trigger&&trigger!==quick)trigger.disabled=true;
  api('/api/hosting/'+desired,{method:'POST',headers:{'Content-Type':'application/json'},body:'{}'}).then(function(result){
    if(result&&result.ok===false)throw new Error(result.error||'托管操作没有生效');
    showFeedback(desired==='start'?(result&&result.engine_online?'已开始托管：QQ 已连接，可在右栏 QQ 订阅群。':'已开始托管：引擎已启动，接下来按页面提示完成 QQ 登录。'):'已结束托管：引擎已停止。','success');
    return fetchHostingStatus().then(function(status){if(desired==='start'&&status&&status.hosting_active&&!status.engine_online)showQrAfterAction();});
  }).catch(function(error){
    showFeedback('托管操作失败：'+friendlyError((error&&error.message)||error),'error',function(){startHostingAction(desired,trigger);});
  }).then(function(){if(quick)quick.disabled=false; if(trigger&&trigger!==quick)trigger.disabled=false;});
}
function fetchHostingStatus(){
  return api('/api/hosting/status').then(function(status){
    applyHostingState(status);
    renderJourney(status);
    return status;
  }).catch(function(){applyHostingState({ok:false}); renderJourney({ok:false}); return null;});
}
function highlightTarget(target){if(!target)return; target.classList.add('journey-target'); window.setTimeout(function(){target.classList.remove('journey-target');},2400); scrollTargetIntoView(target,'smooth');}
function showSettingsTab(){var button=document.getElementById('tab-settings-button'); if(button)button.click();}
function renderJourney(status){
  var box=document.getElementById('journey'); if(!box)return;
  if(journeyPaused||journeyDismissed()){box.hidden=true; return;}
  // 别的全屏对话框正开着就先不画：欢迎框和选群弹窗自带遮罩，叠在一起按钮会被挡住。
  function overlayAhead(id){var el=document.getElementById(id); return !!(el&&!el.hidden);}
  if(overlayAhead('onboarding')||overlayAhead('group-picker-dialog')){box.hidden=true; return;}
  var reachable=!!(status&&status.ok);
  var steps=[
    {label:'启动引擎',hint:'让引擎接管群消息',done:reachable&&(!!status.hosting_active||!!status.engine_running)},
    {label:'登录 QQ',hint:'打开 QQ 并登录',done:reachable&&!!status.engine_online},
    {label:'选择 QQ 订阅群',hint:'勾选要转成待办的群',done:reachable&&Number(status.groups_selected||0)>0}
  ];
  var current=-1;
  steps.forEach(function(step,index){if(current<0&&!step.done)current=index;});
  if(current<0){box.hidden=true; return;}
  box.hidden=false;
  var list=document.getElementById('journey-steps');
  if(list){
    list.textContent='';
    steps.forEach(function(step,index){
      var item=document.createElement('li');
      item.className='journey-step';
      item.dataset.state=step.done?'done':(index===current?'current':'todo');
      var badge=document.createElement('b'); badge.textContent=step.done?'✓':String(index+1);
      var body=document.createElement('span'); body.appendChild(document.createTextNode(step.label));
      var hint=document.createElement('small'); hint.textContent=step.hint; body.appendChild(hint);
      item.appendChild(badge); item.appendChild(body); list.appendChild(item);
    });
  }
  var titles=['先启动引擎，QQ 消息才能被接手','打开 QQ 并登录','挑出要订阅的 QQ 群'];
  var texts=[
    '在「设置 → 托管设置」里点「开始托管」启动引擎；你自己的 QQ 不会被关掉。',
    '到「设置 → 消息源 → QQ」点「打开 QQ」，在 QQ 里登录后会自动接入。',
    '在「设置 → 消息源 → QQ」里点「选择订阅群」，勾选要变成待办的群，再点「保存订阅」。'
  ];
  var labels=['去开启托管','去登录 QQ','去选群'];
  var title=document.getElementById('journey-title'); if(title)title.textContent='第 '+(current+1)+' 步 · '+titles[current];
  var next=document.getElementById('journey-next'); if(next)next.textContent=texts[current];
  var action=document.getElementById('journey-action');
  if(action){action.textContent=labels[current]; action.dataset.step=String(current);}
}
function initJourney(){
  var action=document.getElementById('journey-action'), dismiss=document.getElementById('journey-dismiss'), pill=document.getElementById('host-state'), quick=document.getElementById('host-quick');
  if(action){
    action.onclick=function(){
      var step=Number(action.dataset.step);
      var targets=[['hosting-status','host-quick'],['qq','qq-login-guide'],['qq','open-group-picker']];
      var target=targets[step];
      journeyPaused=true;
      var box=document.getElementById('journey'); if(box)box.hidden=true;
      if(!target||!window.nhOpenSetting(target[0],target[1])){showFeedback('此设置项尚未就绪，请检查 QQ 登录状态后重试。','error');return;}
      if(step===2&&typeof openGroupPicker==='function')openGroupPicker();
    };
  }
  if(dismiss)dismiss.onclick=function(){try{localStorage.setItem('qq_digest_journey_hidden','1');}catch(error){} var box=document.getElementById('journey'); if(box)box.hidden=true;};
  if(pill)pill.onclick=function(){journeyPaused=false;try{localStorage.removeItem('qq_digest_journey_hidden');}catch(error){} fetchHostingStatus();};
  if(quick)quick.onclick=function(){startHostingAction(quick.getAttribute('data-desired')==='stop'?'stop':'start',quick);};
}
