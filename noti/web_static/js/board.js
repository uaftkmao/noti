/* Campus shell: a projection of the native task board. No second task store. */
(() => {
  'use strict';
  const byId = id => document.getElementById(id);
  const all = selector => Array.from(document.querySelectorAll(selector));
  const root = document.documentElement, body = document.body;
  const narrow = matchMedia('(max-width:960px)');
  const motion = matchMedia('(prefers-reduced-motion: reduce)');
  const paused = () => motion.matches || root.dataset.motion === 'paused';
  const behavior = () => paused() ? 'instant' : 'smooth';
  const button = (label, run) => {
    const node = document.createElement('button');
    node.type = 'button';
    node.textContent = label;
    node.onclick = run;
    return node;
  };
  const views = {
    home: ['今日概览','home'], list: ['待办事项','todo'], calendar: ['日历','calendar'],
    inbox: ['收件箱','inbox'], notices: ['最近推送','campus'], xiaonuo: ['小诺','home'],
    settings: ['设置','settings'],
    academic: ['课程学习','study'], urgent: ['紧急事项','life'], info: ['通知提醒','maker'],
    pinned: ['置顶日程','calendar']
  };
  const lists = {
    academic: t => t.category === 'academic',
    urgent: t => t.effective_urgent || t.category === 'urgent',
    info: t => t.category === 'info',
    pinned: t => t.pinned
  };
  const isOpen = t => !t.done && t.status !== 'candidate';
  const crew = window.createPocketCrew?.(byId('crewLane'), motion);
  const card = byId('crew-card'), buddy = byId('crewBuddy');
  const rail = byId('rail'), menu = byId('menu');
  let view = 'home', filter = 'all', requestedView;
  let data, rows = new Map(), soon = new Set();
  const stack = matchMedia('(max-width:820px)');
  const inlineCalendar = () => stack.matches && view === 'home' && filter === 'all';
  const agenda = byId('agenda');
  agenda.append(byId('pinned-panel'), byId('rail-summary'));
  // 将「★ 星标」筛选合入主工具条，避免在「全部 | 待完成...」下再堆一行重复的「全部」
  const starBtn = byId('task-filter-star');
  const sortEl = document.querySelector('.board-tools .board-sort');
  if (starBtn && sortEl) sortEl.before(starBtn);
  function placeCalendar() {
    const panel = byId('calendar-panel');
    if (inlineCalendar()) {
      const anchor = document.querySelector('#tab-tasks [data-period=today]');
      if (panel.parentNode !== byId('tab-tasks')) {
        if (anchor) anchor.after(panel);
        else byId('tab-tasks').prepend(panel);
      }
    } else if (panel.parentNode !== agenda) agenda.prepend(panel);
  }
  stack.addEventListener('change', placeCalendar);
  const setMotion = () => crew?.mode(paused());
  new MutationObserver(setMotion).observe(root,{attributes:true,attributeFilter:['data-motion']});
  motion.addEventListener('change', setMotion);
  setMotion();

  // The drawer stays separate from the four native tabs on small screens.
  function setRail(open) {
    root.classList.toggle('fold', !narrow.matches && !open);
    root.classList.toggle('drawer', narrow.matches && open);
    byId('scrim').hidden = !(narrow.matches && open);
    menu.setAttribute('aria-expanded', String(open));
    rail.inert = !narrow.matches && !open;
    document.querySelector('.campus-top').inert = narrow.matches && open;
    document.querySelector('main').inert = narrow.matches && open;
    if (narrow.matches && open) rail.querySelector('[data-view]').focus();
  }
  function hideDrawer() {
    if (!root.classList.contains('drawer')) return;
    setRail(false);
    menu.focus({preventScroll:true});
  }
  setRail(!narrow.matches);
  narrow.addEventListener('change', () => setRail(!narrow.matches));
  menu.onclick = () => setRail(menu.getAttribute('aria-expanded') !== 'true');
  byId('scrim').onclick = hideDrawer;
  byId('brand-home').addEventListener('click', () => go('home'));
  document.querySelector('[data-act="replay"]')?.addEventListener('click', () => {
    if (root.classList.contains('fold')) setRail(true);
  });

  function updateDate() {
    const date = new Date(), h = date.getHours();
    byId('date').textContent = date.toLocaleDateString('zh-CN', {dateStyle:'long'}) +
      '　星期' + '日一二三四五六'[date.getDay()];
    let name = '同学';
    try {name = localStorage.getItem('noti.displayName')?.trim().slice(0,12) || name;} catch {}
    byId('greet').textContent = (h < 5 ? '夜深了' : h < 12 ? '早上好' :
      h < 14 ? '中午好' : h < 18 ? '下午好' : '晚上好') + '，' + name + '！';
  }
  function matches(task) {
    if (lists[view] && !lists[view](task)) return false;
    if (filter === 'open') return isOpen(task);
    if (filter === 'soon') return soon.has(task);
    if (filter === 'candidate') return task.status === 'candidate';
    if (filter === 'done') return task.done;
    return true;
  }
  function applyFilter(activate = false) {
    placeCalendar();
    all('.board-tools [data-filter]').forEach(b => b.setAttribute('aria-pressed', String(b.dataset.filter === filter)));
    const isList = view === 'list' || lists[view];
    byId('board-title').textContent = isList ? views[view][0] : '待办事项';
    if (!data) return;
    let shown = 0;
    for (const group of all('#tab-tasks > .section')) {
      let count = 0;
      for (const item of group.querySelectorAll('li.task')) {
        const task = rows.get(item.id);
        item.hidden = !!task && !matches(task);
        if (!item.hidden) count++;
      }
      group.hidden = !count;
      group.querySelector('.count-pill').textContent = count + ' 件';
      if (count && group.tagName === 'DETAILS' && (filter !== 'all' || lists[view]) &&
          (activate || group.dataset.autoOpen !== 'yes')) {
        group.open = true;
        group.dataset.autoOpen = 'yes';
      }
      shown += count;
    }
    const nativeEmpty = document.querySelector('#tab-tasks > .empty');
    byId('board-count').textContent = shown;
    if (nativeEmpty) nativeEmpty.hidden = filter !== 'all' || !!lists[view];
    const empty = byId('board-empty');
    empty.hidden = shown > 0 || !!(nativeEmpty && !nativeEmpty.hidden);
    empty.textContent = lists[view] ? views[view][0] + '中暂无符合条件的事项' : '当前筛选下没有事项';
  }
  // Only reorder cards within a native group. Keep originals and their handlers.
  function sortRows() {
    const mode = byId('board-order').value;
    const byTime = task => railParseDate(task.deadline)?.getTime() ?? Infinity;
    for (const list of all('#tab-tasks > .section > ul')) {
      const items = Array.from(list.children);
      items.forEach((item,i) => {item.dataset.rank ??= String(i);});
      items.sort((a,b) => {
        const x = rows.get(a.id), y = rows.get(b.id);
        const initial = a.dataset.rank - b.dataset.rank;
        if (!x || !y || mode === 'default') return initial;
        if (mode === 'pin') return Number(!!y.pinned) - Number(!!x.pinned) || initial;
        if (mode === 'name') return (x.summary||x.text||'').localeCompare(y.summary||y.text||'', 'zh-CN');
        return byTime(x)-byTime(y) || initial;
      });
      list.append(...items);
    }
  }
  byId('board-order').onchange = sortRows;
  byId('board-density').onclick = () => {
    const compact = byId('tab-tasks').classList.toggle('compact');
    byId('board-density').setAttribute('aria-pressed',String(compact));
  };
  byId('show-all-tasks').onclick = () => go('list');
  function arrangeRow(item) {
    const info = item.querySelector('.body'), label = info?.querySelector('.t');
    const chips = info?.querySelector('.chips');
    if (!label || !chips || info.querySelector('.task-caption')) return;
    const caption = button('', () => {
      extra.hidden = !extra.hidden;
      caption.setAttribute('aria-expanded',String(!extra.hidden));
    });
    caption.className = 'task-caption';
    caption.title = '展开详情与纠错';
    caption.setAttribute('aria-expanded','false');
    const tag = chips.querySelector('.task-category');
    const title = document.createElement('span');
    title.className = 't';
    title.textContent = label.textContent;
    caption.append(title);
    if (tag) caption.append(tag);
    label.replaceWith(caption);
    const extra = document.createElement('div');
    extra.className = 'task-extra';
    extra.id = item.id + '-extra';
    extra.hidden = true;
    caption.setAttribute('aria-controls',extra.id);
    for (const details of Array.from(info.querySelectorAll(':scope > details'))) extra.append(details);
    info.append(extra);
    const stamp = chips.querySelector('.task-time');
    if (stamp) stamp.insertAdjacentHTML('afterbegin','<svg class="ic" aria-hidden="true"><use href="#i-clock"/></svg>');
  }
  function render(payload) {
    const previous = data?.stats;
    data = payload;
    rows = new Map(railCollectTasks(data).map(t => ['task-' + t.id, t]));
    const cutoff = Date.now() + 8*3600000;
    soon = new Set([...rows.values()].filter(t =>
      isOpen(t) && (t.overdue || railParseDate(t.deadline)?.getTime() <= cutoff)
    ));
    const stats = data.stats || {};
    const counts = {
      open: stats.open ?? [...rows.values()].filter(isOpen).length,
      soon: soon.size,
      candidate: stats.candidate ?? data.candidates?.length ?? 0,
      done: stats.done ?? data.done?.length ?? 0
    };
    all('#stats .metric').forEach(b => b.querySelector('b').textContent = counts[b.dataset.filter]);
    byId('nav-count').textContent = counts.open || '';
    const brief = byId('day-brief');
    const count = value => {
      const number = document.createElement('b');
      number.textContent = value;
      return number;
    };
    if (counts.open) {
      brief.replaceChildren('还有 ', count(counts.open), ' 项待办');
      if (counts.soon) brief.append('，', count(counts.soon), ' 项需优先处理。');
      else brief.append('，按自己的节奏来吧。');
    } else brief.textContent = counts.candidate ? '还有 ' + counts.candidate + ' 条消息待确认。' : counts.done ? '所有待办都完成了，休息一下吧。' : '新建待办，安排今天的第一件事。';
    brief.parentNode.classList.add('has-brief');
    all('#tab-tasks .task').forEach(arrangeRow);
    sortRows();
    for (const actions of all('#tab-tasks .acts')) {
      const pin = actions.querySelector('.pin-toggle');
      if (!pin || actions.querySelector('.task-menu')) continue;
      const menu = document.createElement('details');
      menu.className = 'task-menu';
      const trigger = document.createElement('summary');
      trigger.textContent = '•••';
      trigger.setAttribute('aria-label','更多待办操作');
      const buttons = document.createElement('div');
      pin.title = pin.textContent;
      pin.innerHTML = '<svg class="ic" aria-hidden="true" viewBox="0 0 24 24"><path d="M12 17v5"/><path d="M9 10.76a2 2 0 0 1-1.11 1.79l-1.78.9A2 2 0 0 0 5 15.24V16a1 1 0 0 0 1 1h12a1 1 0 0 0 1-1v-.76a2 2 0 0 0-1.11-1.79l-1.78-.9A2 2 0 0 1 15 10.76V7a1 1 0 0 1 1-1 2 2 0 0 0 0-4H8a2 2 0 0 0 0 4 1 1 0 0 1 1 1z"/></svg>';
      for (const control of Array.from(actions.children)) {
        if (control !== pin) buttons.append(control);
      }
      buttons.append(button('详情与纠错', () => {
        const caption = actions.closest('.task').querySelector('.task-caption');
        if (!caption) return;
        if (caption.getAttribute('aria-expanded') === 'false') caption.click();
        caption.focus();
      }));
      menu.append(trigger, buttons);
      actions.append(menu);
    }
    updateDate();
    applyFilter();
    if (previous && stats.done > previous.done) crew?.play();
  }
  function tab(name) {
    hideDrawer();
    closeCrew();
    view = name === 'tasks' ? requestedView || 'home' : name;
    filter = 'all';
    body.dataset.view = view;
    const meta = views[view] || ['小诺','home'];
    byId('title').textContent = meta[0];
    if (view !== 'home' && view !== 'notices') {
      byId('title').setAttribute('role','heading');
      byId('title').setAttribute('aria-level','1');
    } else {
      byId('title').removeAttribute('role');
      byId('title').removeAttribute('aria-level');
    }
    const tasksBtn = byId('tab-tasks-button');
    if (tasksBtn) tasksBtn.classList.toggle('is-home-active', view === 'home');
    all('#rail [data-view],#rail [data-list]').forEach(b => {
      if (view === (b.dataset.view || b.dataset.list)) b.setAttribute('aria-current','page');
      else b.removeAttribute('aria-current');
    });
    applyFilter(true);
    if (view === 'calendar' && byId('calendar-panel').classList.contains('calendar-collapsed')) {
      byId('calendar-toggle').click();
    }
    crew?.select(meta[1]);
  }
  function go(next) {
    const native = ['inbox','notices','xiaonuo','settings'].includes(next) ? next : 'tasks';
    requestedView = next;
    try { byId('tab-' + native + '-button').click(); }
    finally { requestedView = null; }
    window.scrollTo({top:0, behavior:'instant'});
  }
  all('#rail [data-view],#rail [data-list]').forEach(b => {
    b.onclick = () => go(b.dataset.view || b.dataset.list);
  });
  all('#stats [data-filter],.board-tools [data-filter]').forEach(b => {
    b.onclick = () => {
      const sb = byId('task-filter-star');
      if (sb && sb.getAttribute('aria-pressed') === 'true') byId('task-filter-all')?.click();
      filter = b.dataset.filter;
      applyFilter(true);
      crew?.play();
      if (b.classList.contains('metric')) {
        const target = document.querySelector('.board-tools [aria-pressed=true]');
        target.focus({preventScroll:true});
        byId('rail-actions').scrollIntoView({block:'start',behavior:behavior()});
      }
    };
  });
  byId('rail-new-form').addEventListener('submit', () => {
    if (lists[view]) go('list');
    filter = 'all';
    applyFilter();
  });
  const more = document.querySelector('.rail-more');
  document.addEventListener('click', e => {
    if (!more.contains(e.target) || e.target.closest('button')) more.open = false;
    all('.task-menu[open]').forEach(d => {
      if (!d.contains(e.target) || e.target.closest('button')) d.open = false;
    });
  });
  function settings(anchor) {
    if (view !== 'settings') go('settings');
    const search = byId('settings-search');
    if (search.value) { search.value=''; search.dispatchEvent(new Event('input')); }
    document.querySelector('[data-goto="' + anchor + '"]')?.click();
  }

  // Search the currently returned task groups. Message queries go through loadInboxTab.
  const finder = byId('finder'), query = finder.querySelector('input');
  function results() {
    const term = query.value.trim(), lower = term.toLocaleLowerCase();
    const found = byId('found-items');
    found.replaceChildren();
    const append = (label,fn) => found.append(button(label,() => {finder.close(); fn();}));
    if (term) append('在收件箱搜索「' + term + '」', () => {
      byId('inbox-search').value = term;
      inboxState.q = term;
      go('inbox');
    });
    const label = document.createElement('p');
    found.append(label);
    let hits = 0;
    for (const [id,t] of rows) {
      const text = t.summary || t.text || '';
      if (term && ![text, ...(t.groups || [])].join(' ').toLocaleLowerCase().includes(lower)) continue;
      hits++;
      append(text, () => revealTask(id));
    }
    label.textContent = !data ? '正在读取待办…' : hits ? '当前清单 · ' + hits + ' 件' : '当前清单没有匹配的待办';
  }
  function revealTask(id) {
    const item = byId(id);
    if (!item) { window.notiToast('当前清单里找不到这条待办，请刷新后重试。'); return; }
    go('list');
    const group = item.closest('details.section');
    if (group) group.open = true;
    item.tabIndex = -1;
    item.focus({preventScroll:true});
    scrollTargetIntoView(item,behavior());
  }
  byId('pinned-list').addEventListener('click', e => {
    const link = e.target.closest('.pinned-summary');
    if (!link || e.metaKey || e.ctrlKey || e.shiftKey) return;
    e.preventDefault();
    revealTask(link.hash.slice(1));
  });
  query.oninput = results;
  query.onkeydown = e => {
    if (e.key === 'Enter' && !e.isComposing) byId('found-items').querySelector('button')?.click();
  };
  byId('campus-search').onclick = () => {
    closeCrew();
    query.value = '';
    results();
    finder.showModal();
    query.focus();
  };

  // The buddy offers different, real shortcuts for each destination.
  function closeCrew() {
    card.hidden = true;
    buddy.setAttribute('aria-expanded','false');
  }
  function openCrew() {
    crew?.play('tap');
    const actions = card.querySelector('div');
    actions.replaceChildren();
    const action = (label,fn) => actions.append(button(label,() => {
      closeCrew();
      buddy.focus({preventScroll:true});
      fn();
    }));
    let note = data?.headline || '正在读取待办…';
    switch (view) {
      case 'inbox':
        note = '当前筛选 · ' + inboxState.total + ' 条消息';
        action('查找群消息', () => byId('inbox-search').focus());
        action('查看待确认事项', () => {go('list'); document.querySelector('.board-tools [data-filter=candidate]').click();});
        break;
      case 'notices':
        note = '已载入 ' + noticeState.entries.length + ' 条推送';
        if (byId('notice-search')) action('查找推送', () => byId('notice-search').focus());
        else action('刷新推送', () => loadNotices());
        action('通知与公告', () => byId('announce-bell').click());
        break;
      case 'calendar':
        note = byId('calendar-title').textContent;
        action('回到本月', () => byId('cal-today').click());
        action('导出日历 .ics', () => byId('rail-export-ics').click());
        break;
      case 'settings':
        note = '在这里调整主题、字号和动效。';
        action('主题与外观', () => settings('appearance'));
        action('服务自检', () => settings('health'));
        break;
      default:
        if (lists[view]) note = '当前清单 · ' + [...rows.values()].filter(matches).length + ' 件';
        action('新建待办', () => {
          if (lists[view]) go('list');
          if (byId('rail-new-form').hidden) byId('rail-new-task').click();
          byId('rail-new-summary').focus();
        });
        if (view === 'academic') action('开始专注', () => {if (!endTime) byId('clock-play').click();setRail(true);});
        else if (view === 'home') action('复制今日清单', () => byId('rail-copy-today').click());
        else action('查看日历', () => go('calendar'));
    }
    byId('crew-heading').textContent = views[view][0];
    card.querySelector('p').textContent = note;
    card.hidden = false;
    buddy.setAttribute('aria-expanded','true');
    const rect = buddy.getBoundingClientRect();
    card.style.left = Math.max(12, Math.min(rect.left + rect.width/2 - card.offsetWidth/2,
      root.clientWidth - 12 - card.offsetWidth)) + 'px';
    actions.firstElementChild.focus({preventScroll:true});
  }
  buddy.onclick = () => { closeCrew(); document.getElementById('tab-xiaonuo-button')?.click(); };
  document.addEventListener('pointerdown', e => {
    if (!card.contains(e.target) && !buddy.contains(e.target)) closeCrew();
  });
  document.addEventListener('focusin', e => {
    if (!card.contains(e.target) && !buddy.contains(e.target)) closeCrew();
  });
  window.addEventListener('resize',closeCrew);
  byId('calendar-panel').addEventListener('click', () => crew?.play());
  document.addEventListener('keydown', e => {
    if (e.key === 'Escape') {
      if (!card.hidden) {closeCrew();buddy.focus();}
      all('.task-menu[open],.rail-more[open]').forEach(d => {
        d.open = false;
        d.querySelector('summary').focus({preventScroll:true});
      });
      hideDrawer();
    }
    if (e.key.toLowerCase() === 'k' && (e.metaKey || e.ctrlKey) &&
        !root.classList.contains('launch') && !all('dialog[open],[role=dialog],#onboarding').some(d => d.getClientRects().length)) {
      e.preventDefault();
      hideDrawer();
      byId('campus-search').click();
    }
  });

  // Compute from a wall-clock deadline so background timer throttling cannot add minutes.
  const timer = byId('timer-dialog'), clock = byId('clock-time'), play = byId('clock-play');
  let minutes = 25, remaining = minutes*60, endTime = 0, handle;
  function paintClock() {
    clock.textContent = [Math.floor(remaining/60), remaining%60].map(n => String(n).padStart(2,'0')).join(':');
    play.setAttribute('aria-label',endTime ? '暂停专注' : '开始专注');
    play.querySelector('use').setAttribute('href', endTime ? '#i-pause' : '#i-play');
    document.querySelector('.clock-track i').style.transform = 'scaleX(' + (1-remaining/(minutes*60)) + ')';
    crew?.focus(!!endTime);
  }
  function resetClock() {
    clearInterval(handle);
    endTime = 0;
    remaining = minutes*60;
    paintClock();
  }
  function tick() {
    if (!endTime) return;
    remaining = Math.max(0,Math.ceil((endTime-Date.now())/1000));
    if (!remaining) {resetClock();window.notiToast('专注完成，休息一下吧。');return;}
    paintClock();
  }
  play.onclick = () => {
    if (endTime) {tick();clearInterval(handle);endTime = 0;}
    else {endTime = Date.now() + remaining*1000;handle = setInterval(tick, 1000);}
    paintClock();
  };
  byId('clock-reset').onclick = resetClock;
  clock.onclick = () => {
    timer.returnValue = '';
    timer.querySelector('input').value = minutes;
    timer.showModal();
  };
  timer.onclose = () => {
    if (timer.returnValue !== 'save') return;
    minutes = Number(timer.querySelector('input').value);
    resetClock();
  };
  document.addEventListener('visibilitychange', tick);
  const toast = document.createElement('div');
  toast.id = 'campus-toast';
  toast.setAttribute('role','status');
  toast.hidden = true;
  body.append(toast);
  let toastTimer;
  window.notiToast = text => {
    clearTimeout(toastTimer);
    toast.textContent = text;
    toast.hidden = false;
    toastTimer = setTimeout(() => toast.hidden = true, 3000);
  };
  window.NotiBoard = {render,tab,inlineCalendar,updateDate};
  tab(body.dataset.tab || 'tasks');
  updateDate();
  if (window.latestTasks) render(window.latestTasks);
})();
