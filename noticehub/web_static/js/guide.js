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
var groupLastRows = null;
var groupSaved = Object.create(null);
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
    pending: { primary: null, secondary: null, engine: '正在检查 QQ 引擎…', nextStep: '' },
    engine_missing: { primary: ['auto-setup', '安装引擎'], secondary: null, engine: '还没装 QQ 引擎。', nextStep: '点「安装引擎」，装好会自动启动。' },
    installed_not_running: { primary: ['go', '启动引擎'], secondary: null, engine: '引擎已安装，还没启动。', nextStep: '点「启动引擎」，然后打开你电脑上的 QQ 并登录。' },
    starting: { primary: null, secondary: ['restart-engine', '重启引擎'], engine: '引擎正在启动…', nextStep: '等几秒，状态会自动刷新；一直不动就点「重启引擎」。' },
    waiting_qq: { primary: ['open-qq', '打开 QQ'], secondary: ['restart-engine', '重启引擎'], engine: '引擎已就绪，等待 QQ 登录。', nextStep: '在你电脑上打开 QQ 并登录；登录后群务台会自动接入，不用再点别处。' },
    running_online: { primary: null, secondary: ['restart-engine', '重启引擎'], engine: 'QQ 已接入。', nextStep: '已接入：' + (accountLabel || '当前账号') + '，等通知就行。' },
    error: { primary: ['restart-engine', '重启引擎'], secondary: null, engine: '引擎状态异常。', nextStep: '点「重启引擎」；还不行就看设置页里的引擎日志。' }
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
  if (engineNote) engineNote.textContent = plan.engine;
  var nextStep = document.getElementById('qq-next-step');
  if (nextStep) { nextStep.textContent = plan.nextStep; nextStep.hidden = !plan.nextStep || !!statusOwnsMessage; }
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
function holdSetupStatus() { setupStatusHoldUntil = Date.now() + 30000; }
function showFingerprintConfirm() { /* 本地安装包，不再需要确认指纹 */ }
function checkSetup() {
  if (window.nhInstallInProgress) return;
  fetch('/api/engine/status', {headers: {'X-Token': setupToken}}).then(function (r) {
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
    if (s) s.textContent = ok ? ('QQ 已连接：' + (x.nickname || '在线')) : (x.error || '等待 QQ 登录');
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
    if (s) s.textContent = '连接检查失败：' + (e && e.message || e);
    applyQQConnectState('engine_missing', '', true);
  });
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
  var summary = document.createElement('summary');
  summary.textContent = '已经装了 QQ 还是提示找不到？';
  var hint = document.createElement('p');
  hint.textContent = '在 .env 里加一行 NOTICEHUB_QQ_EXE=<你的 QQ.exe 完整路径>，重启后再点「重新检测」。';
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
function groupPickerDialog() { return document.getElementById('group-picker-dialog'); }
function groupPickerOpen() { var dialog = groupPickerDialog(); return !!(dialog && !dialog.hidden); }
function updateGroupSummary(count) {
  var summary = document.getElementById('group-entry-summary');
  if (!summary) return;
  if (typeof count !== 'number' || !isFinite(count)) { summary.textContent = '还没选择要订阅的群'; return; }
  summary.textContent = count > 0 ? ('已订阅 ' + count + ' 个群') : '还没选择要订阅的群';
}
function refreshGroupSummary() {
  if (typeof setupApi !== 'function') return;
  setupApi('/api/settings', {cache: 'no-store'}).then(function (v) {
    var list = v && (v.group_whitelist || v.groups);
    if (Array.isArray(list)) updateGroupSummary(list.length);
  }).catch(function () {});
}
function closeGroupPicker() {
  var dialog = groupPickerDialog();
  if (!dialog || dialog.hidden) return;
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
  row.dataset.groupId = group.group_id;
  row.dataset.search = (group.name + ' ' + group.group_id).toLocaleLowerCase();
  var label = document.createElement('label');
  label.className = 'group-row-main';
  var input = document.createElement('input');
  input.type = 'checkbox'; input.value = group.group_id; input.checked = selected;
  input.setAttribute('aria-label', '订阅 ' + group.name + '，群号 ' + group.group_id);
  label.appendChild(input);
  var meta = document.createElement('span');
  meta.className = 'group-meta';
  meta.appendChild(document.createElement('span')).className = 'group-name';
  meta.lastChild.textContent = group.name + '（' + group.group_id + '）';
  meta.appendChild(document.createElement('span')).className = 'category-badge';
  meta.lastChild.textContent = groupCategoryName(group.category);
  if (group.pinned) { meta.appendChild(document.createElement('span')).className = 'pin-badge'; meta.lastChild.textContent = '置顶'; }
  if (group.last_active_at) {
    meta.appendChild(document.createElement('span')).className = 'active-badge';
    meta.lastChild.textContent = '最近活跃';
    meta.lastChild.title = '最近收到群消息：' + String(group.last_active_at).replace('T', ' ').slice(0, 16);
  }
  if (suggested) { meta.appendChild(document.createElement('span')).className = 'suggest-badge'; meta.lastChild.textContent = '建议订阅'; }
  if (group.reason) { var reason = document.createElement('span'); reason.className = 'suggest-reason'; reason.textContent = group.reason; meta.appendChild(reason); }
  label.appendChild(meta);
  row.appendChild(label);
  var pin = document.createElement('button');
  pin.type = 'button';
  pin.className = 'group-pin';
  pin.dataset.pinGroup = group.group_id;
  pin.setAttribute('aria-pressed', group.pinned ? 'true' : 'false');
  pin.setAttribute('aria-label', (group.pinned ? '取消置顶 ' : '置顶 ') + group.name);
  pin.title = group.pinned ? '取消置顶' : '置顶这个群，排在列表最前面';
  pin.textContent = group.pinned ? '已置顶' : '置顶';
  row.appendChild(pin);
  list.appendChild(row);
}
function renderGroupFilter() {
  var input = document.getElementById('group-search');
  if (!input) return;
  var query = input.value.trim().toLocaleLowerCase();
  var details = document.querySelector('#groups details.other-groups');
  if (details) details.open = !!query;
  document.querySelectorAll('#groups .group-row').forEach(function (row) {
    row.hidden = !!query && row.dataset.search.indexOf(query) < 0;
  });
  document.querySelectorAll('#groups .group-category').forEach(function (section) {
    section.hidden = !section.querySelector('.group-row:not([hidden])');
  });
  if (details) details.hidden = !details.querySelector('.group-row:not([hidden])');
}
function groupRowSelected(group) {
  var saved = groupSaved[group.group_id];
  return (saved && Object.prototype.hasOwnProperty.call(saved, 'selected')) ? !!saved.selected : !!group.suggested;
}
function appendGroupSection(root, label, rows, extraClass) {
  var section = document.createElement('section');
  section.className = 'group-category' + (extraClass ? ' ' + extraClass : '');
  var heading = document.createElement('h3');
  heading.textContent = label;
  section.appendChild(heading);
  var list = document.createElement('div');
  list.className = 'group-list';
  rows.forEach(function (g) { addGroupRow(list, g, !!g.suggested, groupRowSelected(g)); });
  section.appendChild(list);
  root.appendChild(section);
}
// 排序优先级：手动置顶 → 最近来消息的活跃群（按时间倒序）→ 其余按 QQ 返回顺序（QQ 列表越靠前越靠前）。
function renderGroupList() {
  var root = document.getElementById('groups');
  if (!root || !Array.isArray(groupLastRows)) return;
  var previousOther = root.querySelector('details.other-groups');
  var otherWasOpen = !!(previousOther && previousOther.open);
  root.textContent = '';
  var rows = groupLastRows.map(function (g) {
    return Object.assign({}, g, {pinned: !!groupPinned[g.group_id]});
  });
  function byQq(a, b) { return (a.qqIndex - b.qqIndex) || String(a.group_id).localeCompare(String(b.group_id)); }
  var pinnedRows = rows.filter(function (g) { return g.pinned; }).sort(byQq);
  var activeRows = rows.filter(function (g) { return !g.pinned && g.last_active_at; }).sort(function (a, b) {
    var diff = Date.parse(b.last_active_at) - Date.parse(a.last_active_at);
    return diff || byQq(a, b);
  });
  var hoisted = Object.create(null);
  pinnedRows.concat(activeRows).forEach(function (g) { hoisted[g.group_id] = true; });
  if (pinnedRows.length || activeRows.length) {
    appendGroupSection(root, '置顶与活跃（' + (pinnedRows.length + activeRows.length) + '）', pinnedRows.concat(activeRows), 'priority-groups');
  }
  var suggested = rows.filter(function (g) { return g.suggested && !hoisted[g.group_id]; });
  ['course', 'activity'].forEach(function (category) {
    var members = suggested.filter(function (g) { return g.category === category; }).sort(byQq);
    if (!members.length) return;
    appendGroupSection(root, groupCategoryName(category) + '（' + members.length + '）', members);
  });
  var others = rows.filter(function (g) { return !g.suggested && !hoisted[g.group_id]; }).sort(byQq);
  if (others.length) {
    var details = document.createElement('details');
    details.className = 'group-category other-groups';
    details.open = otherWasOpen;
    var summary = document.createElement('summary');
    summary.textContent = '其它 ' + others.length + ' 个群（默认不订阅）';
    details.appendChild(summary);
    var list = document.createElement('div');
    list.className = 'group-list';
    others.forEach(function (g) { addGroupRow(list, g, false, groupRowSelected(g)); });
    details.appendChild(list);
    root.appendChild(details);
  }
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
  Promise.all([setupApi('/api/groups/suggest', {cache: 'no-store'}), setupApi('/api/engine/groups', {cache: 'no-store'})]).then(function (results) {
    if (seq !== groupsRequestSeq) return;
    var suggestion = results[0], persisted = results[1];
    if (!suggestion.ok) throw Error(suggestion.error || '群组建议暂不可用');
    if (!Array.isArray(suggestion.groups) || !persisted.ok || !Array.isArray(persisted.groups)) throw Error('群组数据格式无效');
    var saved = Object.create(null), pinned = Object.create(null), order = Object.create(null);
    persisted.groups.forEach(function (g, index) {
      if (!g || g.group_id === undefined || g.group_id === null) return;
      var id = String(g.group_id);
      saved[id] = g;
      order[id] = index;
      if (g.pinned) pinned[id] = true;
    });
    groupSaved = saved;
    groupPinned = pinned;
    var normalized = suggestion.groups.map(function (g) {
      if (!g || g.group_id === undefined || g.group_id === null) throw Error('群组数据缺少群号');
      return { group_id: String(g.group_id), name: String(g.name || g.group_id), category: ['course','activity','market','chat','other'].indexOf(g.category) >= 0 ? g.category : 'other', suggested: g.suggested === true && ['course','activity'].indexOf(g.category) >= 0, reason: String(g.reason || '') };
    });
    var ids = Object.create(null);
    normalized.forEach(function (g) { ids[g.group_id] = true; });
    Object.keys(saved).forEach(function (id) { if (!ids[id]) normalized.push({ group_id: id, name: String(saved[id].name || id), category: 'other', suggested: false, reason: '' }); });
    if (!normalized.length) throw Error('暂未读取到群组，请确认 QQ 已登录后重试。');
    normalized.forEach(function (g) {
      var s = saved[g.group_id];
      g.qqIndex = Object.prototype.hasOwnProperty.call(order, g.group_id) ? order[g.group_id] : 999999;
      g.last_active_at = s && s.last_active_at ? String(s.last_active_at) : '';
    });
    groupLastRows = normalized;
    var source = document.getElementById('group-source');
    if (source) {
      source.textContent = ''; source.hidden = false;
      source.dataset.source = suggestion.source === 'llm' || suggestion.source === 'heuristic' ? suggestion.source : 'unknown';
      var sourceName = suggestion.source === 'llm' ? 'AI 识别' : suggestion.source === 'heuristic' ? '按关键词识别' : '来源未提供';
      var strong = document.createElement('strong'); strong.textContent = sourceName; source.appendChild(strong);
      if (suggestion.error) { var error = document.createElement('span'); error.className = 'group-source-error'; error.textContent = ' ' + String(suggestion.error); source.appendChild(error); }
    }
    renderGroupList(); renderGroupFilter();
    if (controls) controls.hidden = false;
    groupsLoaded = true;
    var selectedCount = normalized.filter(groupRowSelected).length;
    updateGroupSummary(selectedCount);
    if (message) message.textContent = '群组 ' + normalized.length + ' 个；已订阅状态已载入。';
  }).catch(function (e) {
    if (seq !== groupsRequestSeq) return;
    if (message) message.textContent = '群列表读取失败：' + e.message;
    var link = document.getElementById('groups-connect-link');
    if (link) link.hidden = false;
    if (controls) controls.hidden = false;
  }).then(function () { if (seq === groupsRequestSeq) groupsLoading = false; });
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
    if (result) result.textContent = '订阅已保存并生效';
    updateGroupSummary(groups.length);
    var next = Object.create(null);
    (groupLastRows || []).forEach(function (g) { next[g.group_id] = {selected: groups.indexOf(g.group_id) >= 0, name: g.name}; });
    groupSaved = next;
    if (Array.isArray(payload.pinned)) {
      var pinned = Object.create(null);
      payload.pinned.forEach(function (id) { pinned[String(id)] = true; });
      groupPinned = pinned;
    }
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
  var next = Object.keys(groupPinned).filter(function (key) { return key !== id; });
  if (!groupPinned[id]) next.push(id);
  pin.disabled = true;
  var result = document.getElementById('result');
  setupApi('/api/subscriptions', {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({pinned: next})}).then(function (payload) {
    if (!payload || !payload.applied) throw Error((payload && payload.error) || '服务端没有保存置顶');
    var savedList = Array.isArray(payload.pinned) ? payload.pinned : next;
    var pinned = Object.create(null);
    savedList.forEach(function (item) { pinned[String(item)] = true; });
    groupPinned = pinned;
    renderGroupList(); renderGroupFilter();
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
  if (selectSuggested) selectSuggested.onclick = function () { document.querySelectorAll('#groups .group-row[data-suggested="true"] input').forEach(function (input) { input.checked = true; }); };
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
      if (steps) steps.textContent = launched && launched.ok ? '引擎已启动。请打开你电脑上的 QQ 并登录。' : '引擎启动未完成：' + ((launched && launched.error) || '未知原因');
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
      if (steps) steps.textContent = x.waiting_for_login ? '引擎已就绪，请打开你电脑上的 QQ 并登录。' : '引擎已启动。';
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
      if (steps) steps.textContent = '已打开 QQ，请登录；登录后群务台会自动接入。';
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

// 托管状态胶囊 + 新手引导：让「启动引擎 → 登录 QQ → 选群 → 订阅日历」这条路径自己找上门。
var journeyCalendarReady=false, journeyCalendarChecked=false;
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
    if(!journeyCalendarReady&&!journeyCalendarChecked&&!journeyDismissed()&&status&&status.engine_online&&Number(status.groups_selected||0)>0){
      journeyCalendarChecked=true;
      api('/api/sync/info').then(function(info){journeyCalendarReady=!!(info&&Array.isArray(info.calendars)&&info.calendars.length); renderJourney(status);}).catch(function(){journeyCalendarChecked=false;});
    }
    renderJourney(status);
    return status;
  }).catch(function(){applyHostingState({ok:false}); renderJourney({ok:false}); return null;});
}
function highlightTarget(target){if(!target)return; target.classList.add('journey-target'); window.setTimeout(function(){target.classList.remove('journey-target');},2400); scrollTargetIntoView(target,'smooth');}
function showSettingsTab(){var button=document.getElementById('tab-settings-button'); if(button)button.click();}
function renderJourney(status){
  var box=document.getElementById('journey'); if(!box)return;
  if(journeyPaused||journeyDismissed()){box.hidden=true; return;}
  // 别的全屏对话框正开着就先不画：升级引导页、首装向导、欢迎框都自带遮罩，叠在一起按钮会被挡住。
  function overlayAhead(id){var el=document.getElementById(id); return !!(el&&!el.hidden);}
  if(overlayAhead('update-guide')||overlayAhead('platform-setup-wizard')||overlayAhead('onboarding')||overlayAhead('group-picker-dialog')){box.hidden=true; return;}
  var reachable=!!(status&&status.ok);
  var steps=[
    {label:'启动引擎',hint:'让引擎接管群消息',done:reachable&&(!!status.hosting_active||!!status.engine_running)},
    {label:'登录 QQ',hint:'在你电脑上打开 QQ 并登录',done:reachable&&!!status.engine_online},
    {label:'选择 QQ 订阅群',hint:'勾选要转成待办的群',done:reachable&&Number(status.groups_selected||0)>0},
    {label:'订阅日历',hint:'把 .ics 地址加到手机日历',done:journeyCalendarReady}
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
  var titles=['先启动引擎，QQ 消息才能被接手','在你电脑上打开 QQ 并登录','挑出要订阅的 QQ 群','把日历订阅到手机'];
  var texts=[
    '在「设置 → 托管设置」里点「开始托管」启动引擎；你自己的 QQ 不会被关掉。',
    '到「设置 → QQ 接入」点「打开 QQ」，在 QQ 窗口里登录；登录后群务台会自动接入。',
    '在「设置 → QQ 接入」里点「选择订阅群」，勾选要变成待办的群，再点「保存订阅」。',
    '在「设置 → iPhone 日历订阅」里选一个地址，用手机相机扫二维码，或复制链接到手机日历订阅。'
  ];
  var labels=['去开启托管','去登录 QQ','去选群','去订阅'];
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
      var targets=[['hosting-status','host-quick'],['qq','qq-login-guide'],['qq','open-group-picker'],['calendar','sync-url']];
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

// —— 社区在线数：第三方的免费计数器。上报开关关着时也要留一行「未开启」并告诉用户开关在哪，
// 藏起来等于这个功能不存在（用户 2026-10-28 报的）。请求失败才说「暂不可用」，绝不编数字 ——
// 这个接口要鉴权，必须走 api() 带上 X-Token；直接 fetch 会 401，整行永远「暂不可用」。
// 另外 guide.js 是同步加载在 page.html 内联脚本之前的，api() 还没定义，所以必须等 DOM 就绪再跑。
// 开关状态只信 /api/settings 的 community_telemetry，不靠「两个数都是 null」去猜。
function initCommunityCounts(){
  var line=document.getElementById('rail-community');
  if(!line)return;
  if(typeof api!=='function'){return;}
  var closedText='社区在线：未开启（在「设置 → 支持开发者」里打开）';
  function showClosed(){line.hidden=false;line.textContent=closedText;}
  function showUnavailable(){line.hidden=false;line.textContent='社区在线：暂不可用';}
  function load(attempt){
    api('/api/community/counts',{cache:'no-store'}).then(function(data){
      var counts=(data&&data.counts)||{};
      var online=counts.online;
      var today=counts.today;
      var hasOnline=online!==null&&online!==undefined;
      var hasToday=today!==null&&today!==undefined;
      if(!hasOnline&&!hasToday){
        // 后端如实返回双 null（刚打开、还没攒出数）：不编数字，也不无限重试。
        showUnavailable();
        return;
      }
      var parts=[];
      if(hasOnline)parts.push('社区在线：'+online+' 人在用');
      if(hasToday)parts.push('今日 '+today+' 次打开');
      line.hidden=false;
      line.textContent=parts.join(' · ');
    }).catch(function(){
      if(attempt<1){window.setTimeout(function(){load(attempt+1);},1500);return;}
      showUnavailable();
    });
  }
  api('/api/settings',{cache:'no-store'}).then(function(settings){
    // 关闭态不发计数请求：后端只会返回双 null，这一行直接说「未开启」。
    if(settings&&settings.community_telemetry===false){showClosed();return;}
    load(0);
  }).catch(function(){
    // 设置读不到就按老行为去取数：取不到说「暂不可用」，别拿「未开启」冤枉用户。
    load(0);
  });
}
if(document.readyState==='loading'){document.addEventListener('DOMContentLoaded',initCommunityCounts);}else{initCommunityCounts();}
