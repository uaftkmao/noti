/* Campus / Pocket Sky opening animation & interactive mascot.
   Self-contained: starts immediately on frame 1 using inlined NotiSkin assets,
   never depends on first-screen data or missing globals, skippable anytime,
   and protected by a hard timeout so cold start can never hang. */
(() => {
  'use strict';
  const $ = s => document.querySelector(s);
  const root = document.documentElement;
  const stage = $('#splash');
  const shell = $('#shell');
  const curtain = $('#curtain');
  const brand = $('#brand-home');
  const flight = $('#flight');
  const tag = $('#splashTag');
  const sky = $('#splashSky');
  const scene = $('#campusStage');
  const skip = $('#skip');
  const hero = $('#hero');
  const mark = $('#brand-mark');
  const mascot = $('#mascot');
  if (!stage || !shell || !brand || !flight || !hero || !mascot) return;

  const mobile = matchMedia('(max-width:960px)');
  const motion = matchMedia('(prefers-reduced-motion: reduce)');
  const paused = () => motion.matches || root.dataset.motion === 'paused';
  const blocked = () => !!document.querySelector('#onboarding:not([hidden]),#token-hint:not([hidden]),#announce-modal:not([hidden])');
  const clamp = (v, lo = 0, hi = 1) => Math.max(lo, Math.min(hi, v));
  const smooth = t => t * t * (3 - 2 * t);
  const shift = (x, y, s = 1) => 'translate3d(' + x.toFixed(2) + 'px,' + y.toFixed(2) + 'px,0) scale(' + s.toFixed(4) + ')';
  const ready = img => (img && typeof img.decode === 'function' ? img.decode().catch(() => {}) : Promise.resolve());

  let running = false;
  let timelines = [];
  let frameID = 0;
  let waveID = 0;
  let idleID = 0;
  let focusBefore = null;
  let queued = 0;
  let waitingForTab = false;
  let target = 0.5;
  let current = 0.5;

  const home = () => (mobile.matches ? $('#mobileSlot') : $('#brandSlot')) || $('#brandSlot');
  const place = () => {
    const slot = home();
    if (slot && brand.parentNode !== slot) slot.append(brand);
    const fSlot = $('#flightSlot');
    if (fSlot && flight.parentNode !== fSlot) fSlot.append(flight);
  };

  /* Progressive 3D multi-angle mascot sprite loader (enhances hover/wave/intro when campus-film loads;
     never required for rendering or opening animation). */
  function createModel(element, name) {
    const still = element ? element.querySelector('img') : null;
    const canvas = document.createElement('canvas');
    const atlas = new Image();
    const ctx = canvas.getContext('2d');
    let prev = -1;
    let loaded = false;
    let loadedAt = 0;
    if (element && still) {
      canvas.setAttribute('aria-hidden', 'true');
      canvas.hidden = true;
      element.append(canvas);
    }
    function fitFrame(size) {
      if (canvas.width !== size) canvas.width = size;
      if (canvas.height !== size) canvas.height = size;
    }
    function load() {
      if (!ctx || !still || atlas.src || !window.NotiSkin) return;
      atlas.onload = async () => {
        await ready(atlas);
        const n = atlas.naturalWidth / 7;
        if (!n || n % 1 || n * 3 !== atlas.naturalHeight) return;
        loadedAt = performance.now();
        loaded = true;
      };
      const src = NotiSkin.images[name + '-poses'];
      if (src) atlas.src = src;
      else NotiSkin.load('campus-film').then(ok => { if (ok && !atlas.src) load(); });
    }
    function pose(amount) {
      if (!loaded || !still || paused()) return;
      const reveal = running ? smooth(clamp((performance.now() - loadedAt) / 140)) : 1;
      const position = Math.round(clamp(0.5 + (amount - 0.5) * reveal) * 20 * 32) / 32;
      if (prev === position) return;
      prev = position;
      const n = atlas.naturalWidth / 7;
      fitFrame(n);
      const base = Math.floor(position);
      const frac = position - base;
      const sample = id => ctx.drawImage(atlas, (id % 7) * n, Math.floor(id / 7) * n, n, n, 0, 0, n, n);
      if (position !== 10) {
        ctx.clearRect(0, 0, n, n);
        ctx.globalAlpha = 1 - frac;
        sample(base);
        if (frac) {
          ctx.globalCompositeOperation = 'lighter';
          ctx.globalAlpha = frac;
          sample(base + 1);
          ctx.globalCompositeOperation = 'source-over';
        }
        ctx.globalAlpha = 1;
      }
      still.hidden = position !== 10;
      canvas.hidden = position === 10;
    }
    return {
      pose,
      load,
      reset() {
        prev = -1;
        if (still) still.hidden = false;
        canvas.hidden = true;
      }
    };
  }

  const bot = createModel(mascot, 'mascot');

  function tween(node, frames, duration, delay = 0, easing = 'cubic-bezier(.22,.74,.18,1)') {
    if (!node || typeof node.animate !== 'function') return null;
    const anim = node.animate(frames, { duration, delay, easing, fill: 'both' });
    timelines.push(anim);
    return anim;
  }

  /* Lightweight 60fps atmospheric sparkles + luminous sky glow on #campusStage */
  function createScenery(W, H) {
    if (!scene) return null;
    const ctx = scene.getContext('2d', { alpha: true });
    if (!ctx) return null;
    const dpr = Math.min(window.devicePixelRatio || 1, 2);
    scene.width = Math.max(1, Math.round(W * dpr));
    scene.height = Math.max(1, Math.round(H * dpr));
    ctx.setTransform(scene.width / W, 0, 0, scene.height / H, 0, 0);

    const sparks = Array.from({ length: 16 }, (_, i) => {
      const angle = (i / 16) * Math.PI * 2 + 0.35;
      const dist = 0.16 + ((i * 37) % 100) / 360;
      return {
        x: W * (0.5 + Math.cos(angle) * dist * 1.15),
        y: H * (0.42 + Math.sin(angle) * dist * 0.72),
        r: 4 + (i % 4) * 2.4,
        phase: (i * 0.61) % (Math.PI * 2),
        drift: 10 + (i % 3) * 8,
        mint: i % 5 === 0
      };
    });

    function drawStar4(x, y, r, alpha, color) {
      if (alpha <= 0.01) return;
      ctx.save();
      ctx.globalAlpha = alpha;
      ctx.fillStyle = color;
      ctx.beginPath();
      ctx.moveTo(x, y - r);
      ctx.quadraticCurveTo(x + r * 0.14, y - r * 0.14, x + r, y);
      ctx.quadraticCurveTo(x + r * 0.14, y + r * 0.14, x, y + r);
      ctx.quadraticCurveTo(x - r * 0.14, y + r * 0.14, x - r, y);
      ctx.quadraticCurveTo(x - r * 0.14, y - r * 0.14, x, y - r);
      ctx.closePath();
      ctx.fill();
      ctx.restore();
    }

    return function render(t) {
      ctx.clearRect(0, 0, W, H);
      const fadeIn = smooth(clamp(t / 320));
      const fadeOut = 1 - smooth(clamp((t - 1220) / 520));
      const master = fadeIn * fadeOut;
      if (master <= 0.005) return;

      // Soft ambient halo behind center stage
      const glow = ctx.createRadialGradient(W * 0.5, H * 0.42, 16, W * 0.5, H * 0.42, Math.min(W, H) * 0.44);
      glow.addColorStop(0, 'rgba(255, 255, 255, ' + (0.36 * master).toFixed(3) + ')');
      glow.addColorStop(0.55, 'rgba(140, 227, 210, ' + (0.12 * master).toFixed(3) + ')');
      glow.addColorStop(1, 'rgba(255, 255, 255, 0)');
      ctx.fillStyle = glow;
      ctx.fillRect(0, 0, W, H);

      // Gentle twinkling sparkles
      for (let i = 0; i < sparks.length; i++) {
        const s = sparks[i];
        const pulse = 0.45 + 0.55 * Math.sin(t * 0.0052 + s.phase);
        const dy = -s.drift * smooth(clamp(t / 1600));
        drawStar4(s.x, s.y + dy, s.r * (0.72 + 0.28 * pulse), master * pulse * 0.85, s.mint ? '#8ce3d2' : '#ffffff');
      }
    };
  }

  function stop() {
    queued++;
    clearTimeout(window.notiSafety);
    cancelAnimationFrame(frameID);
    frameID = 0;
    timelines.forEach(a => { try { a.cancel(); } catch (_) {} });
    timelines = [];
    bot.reset();
    place();
    const mSlot = $('#mobileSlot');
    if (mSlot) mSlot.style.removeProperty('width');
    brand.inert = false;
    flight.inert = false;
    flight.style.removeProperty('width');
    flight.style.removeProperty('height');
    if (sky) {
      sky.style.removeProperty('width');
      sky.style.removeProperty('height');
      sky.style.removeProperty('bottom');
      sky.style.removeProperty('right');
    }
    if (tag) {
      tag.style.removeProperty('top');
      tag.style.removeProperty('left');
    }
    current = target = 0.5;
    waveID = idleID = 0;
    shell.inert = false;
    running = false;
    root.classList.remove('launch');
    stage.classList.remove('ready');
    if (scene) {
      scene.hidden = true;
      scene.width = 1;
      scene.height = 1;
    }
    if (!blocked()) {
      const next = $('#journey:not([hidden]) #journey-action') || focusBefore;
      if (next && next.isConnected && typeof next.focus === 'function') {
        next.focus({ preventScroll: true });
      }
    }
    focusBefore = null;
  }

  function play() {
    if (running || paused() || typeof stage.animate !== 'function') {
      if (!running) stop();
      return;
    }
    const W = window.innerWidth;
    const H = window.innerHeight;
    if (blocked() || H < 340 || W < 300 || hero.closest('[hidden]') || document.hidden) {
      stop();
      return;
    }

    cancelAnimationFrame(waveID);
    cancelAnimationFrame(idleID);
    waveID = idleID = 0;
    running = true;

    if (document.activeElement && document.activeElement.id === 'skip') {
      document.activeElement.blur();
    }
    clearTimeout(window.notiSafety);
    // Hard safety timeout: guarantees cold start always enters the workspace
    window.notiSafety = setTimeout(stop, 3400);

    root.classList.add('launch');
    window.scrollTo({ top: 0, left: 0, behavior: 'instant' });
    focusBefore = document.activeElement && document.activeElement !== document.body ? document.activeElement : null;

    const h = hero.getBoundingClientRect();
    const b = brand.getBoundingClientRect();
    const f = flight.getBoundingClientRect();
    if (!h.width || !b.width || !f.width) {
      stop();
      return;
    }

    const TOTAL = 2300;
    const DOCK = 1280;
    const DOCK_DUR = TOTAL - DOCK;
    const glide = 'cubic-bezier(.56,0,.18,1)';
    const spring = 'cubic-bezier(.22,.86,.26,1)';

    shell.inert = true;
    if (skip) skip.focus({ preventScroll: true });
    if (mobile.matches && $('#mobileSlot')) $('#mobileSlot').style.width = b.width + 'px';

    stage.append(brand, flight);
    brand.inert = true;
    flight.inert = true;

    // Sky starts full-bleed then morphs cleanly into the exact #hero rectangle
    const ratio = Math.max(W / h.width, H / h.height) * 1.03;
    const skyX0 = (W - h.width * ratio) * 0.52;
    const skyY0 = (H - h.height * ratio) * 0.5;
    const skyStart = shift(skyX0, skyY0, ratio);
    const skyZoom = shift(skyX0 - h.width * 0.025, skyY0 - h.height * 0.025, ratio * 1.045);
    const heroRadius = getComputedStyle(hero).borderRadius || '18px';
    if (sky) {
      sky.style.width = h.width + 'px';
      sky.style.height = h.height + 'px';
      sky.style.bottom = 'auto';
      sky.style.right = 'auto';
    }

    // Center-stage hero flight (mascot + glider + stars)
    const flightScale = clamp(Math.min((W * 0.52) / f.width, (H * 0.36) / f.height), 1.08, 1.85);
    const flightBase = Math.max(1, flightScale);
    flight.style.width = (f.width * flightBase) + 'px';
    flight.style.height = (f.height * flightBase) + 'px';
    const fx = W * 0.5 - (f.width * flightScale) * 0.53;
    const fy = H * 0.40 - (f.height * flightScale) * 0.5;

    // Center-stage brand lockup (小诺 Noti)
    const lock = brand.getBoundingClientRect();
    const letter = mark ? mark.getBoundingClientRect() : { width: lock.width };
    const brandScale = clamp(Math.min((W * 0.42) / Math.max(1, lock.width), 1.5), 1.05, 1.5);
    const bx = W * 0.5 - (lock.width * brandScale) * 0.5;
    const by = Math.min(H * 0.64, fy + f.height * flightScale + 18);
    const destBrand = mobile.matches
      ? shift(b.left + (b.width - letter.width) / 2, b.top + (b.height - lock.height) / 2, 1)
      : shift(b.left, b.top, 1);

    if (tag) {
      tag.style.left = (W * 0.5) + 'px';
      tag.style.top = (by + lock.height * brandScale + 16) + 'px';
    }

    let drawScenery = null;
    try { drawScenery = createScenery(W, H); } catch (_) { drawScenery = null; }
    if (scene) scene.hidden = !drawScenery;

    // Reveal animated stage immediately on frame 1
    stage.classList.add('ready');

    // 1. Sky subtle breath -> morph into #hero -> crossfade out
    if (sky) {
      tween(sky, [
        { transform: skyZoom, borderRadius: '0px', offset: 0 },
        { transform: skyStart, borderRadius: '0px', offset: DOCK / TOTAL, easing: glide },
        { transform: shift(h.left, h.top, 1), borderRadius: heroRadius, offset: 1 }
      ], TOTAL, 0, 'ease-out');
      tween(sky, [{ opacity: 1 }, { opacity: 0 }], 240, TOTAL - 250, 'ease-out');
    }

    // 2. Flight group: smooth arrival -> gentle float -> seamless dock into #flightSlot
    const enter = tween(flight, [
      { transform: shift(fx, fy + 26, (flightScale * 0.88) / flightBase), opacity: 0, offset: 0 },
      { transform: shift(fx, fy, flightScale / flightBase), opacity: 1, offset: 0.24, easing: 'ease-in-out' },
      { transform: shift(fx, fy - 7, flightScale / flightBase), opacity: 1, offset: DOCK / TOTAL, easing: glide },
      { transform: shift(f.left, f.top, 1 / flightBase), opacity: 1, offset: 1 }
    ], TOTAL, 0, spring);

    // 3. Brand lockup: rises cleanly below mascot -> docks smoothly into top-left #brandSlot
    tween(brand, [
      { transform: shift(bx, by + 20, brandScale * 0.92), opacity: 0, offset: 0 },
      { transform: shift(bx, by, brandScale), opacity: 1, offset: 0.26, easing: 'ease-in-out' },
      { transform: shift(bx, by, brandScale), opacity: 1, offset: DOCK / TOTAL, easing: glide },
      { transform: destBrand, opacity: 1, offset: 1 }
    ], TOTAL, 0, spring);
    if (mobile.matches) {
      const strong = brand.querySelector('strong');
      if (strong) tween(strong, [{ opacity: 1 }, { opacity: 0 }], 320, DOCK + 140);
    }

    // 4. Tagline fade in & out cleanly before docking finishes
    if (tag) {
      tween(tag, [
        { opacity: 0, transform: 'translate3d(-50%, 10px, 0)', offset: 0 },
        { opacity: 1, transform: 'translate3d(-50%, 0px, 0)', offset: 0.26 },
        { opacity: 1, transform: 'translate3d(-50%, 0px, 0)', offset: 0.78 },
        { opacity: 0, transform: 'translate3d(-50%, -6px, 0)', offset: 1 }
      ], 1080, 260, 'ease-out');
    }

    // 5. Mascot playful bounce, paper glider sweep, twin starlets pop
    tween(mascot, [
      { transform: 'translate3d(0, 8%, 0) rotate(-4deg) scale(.94)', offset: 0 },
      { transform: 'translate3d(0, -4%, 0) rotate(3deg) scale(1.03)', offset: 0.36 },
      { transform: 'translate3d(0, 1%, 0) rotate(-2deg) scale(1)', offset: 0.72 },
      { transform: 'translate3d(0, 0, 0) rotate(0deg) scale(1)', offset: 1 }
    ], 1250, 80, 'ease-in-out');

    const glider = flight.querySelector('.glider');
    if (glider) {
      tween(glider, [
        { opacity: 0, transform: shift(-46, 18, 0.84), clipPath: 'inset(0 100% 0 0)' },
        { opacity: 1, transform: shift(0, 0, 1), clipPath: 'inset(0 0% 0 0)' }
      ], 680, 220, spring);
    }

    flight.querySelectorAll('.starlet').forEach((el, i) => {
      tween(el, [
        { opacity: 0, scale: '0.2', rotate: '-45deg' },
        { opacity: 1, scale: '1.14', rotate: '8deg', offset: 0.65 },
        { opacity: 1, scale: '1', rotate: '0deg' }
      ], 460, 340 + i * 130, 'ease-out');
    });

    // 6. Curtain dissolves & workspace elements glide smoothly into view
    if (curtain) tween(curtain, [{ opacity: 1 }, { opacity: 0 }], 520, DOCK + 140, 'ease-out');
    const helloEl = $('.hello');
    if (helloEl) tween(helloEl, [{ opacity: 0, transform: shift(0, 12) }, { opacity: 1, transform: shift(0, 0) }], 420, DOCK + 460, spring);
    const statsEl = $('#stats');
    if (statsEl) tween(statsEl, [{ opacity: 0, transform: shift(0, 14) }, { opacity: 1, transform: shift(0, 0) }], 460, DOCK + 280, spring);
    const dashEl = $('.dash');
    if (dashEl) tween(dashEl, [{ opacity: 0, transform: shift(0, 16) }, { opacity: 1, transform: shift(0, 0) }], 480, DOCK + 380, spring);
    if (skip) tween(skip, [{ opacity: 1 }, { opacity: 0 }], 220, DOCK + 420, 'ease-out');

    // Non-blocking background load for 3D mascot turn poses
    bot.load();

    const startTime = performance.now();
    const tick = () => {
      if (!running) return;
      const t = enter && typeof enter.currentTime === 'number' ? enter.currentTime : (performance.now() - startTime);
      if (drawScenery) {
        try { drawScenery(t); } catch (_) { drawScenery = null; if (scene) scene.hidden = true; }
      }
      if (t < DOCK + 180) {
        bot.pose(0.5 + 0.34 * Math.sin(Math.PI * 2 * clamp(t / 1300)));
      } else {
        bot.reset();
      }
      if (t < TOTAL) frameID = requestAnimationFrame(tick);
    };
    tick();

    if (enter) enter.onfinish = stop;
    else window.setTimeout(stop, TOTAL + 40);
  }

  function startWhenVisible() {
    if (document.hidden) {
      waitingForTab = true;
      clearTimeout(window.notiSafety);
      root.classList.remove('launch');
    } else {
      begin();
    }
  }

  async function begin() {
    if (running) return;
    if (paused() || blocked()) { stop(); return; }
    if (!root.classList.contains('launch') && window.NotiSkin && NotiSkin.measureGutter) {
      NotiSkin.measureGutter();
    }
    const token = ++queued;
    waitingForTab = false;
    root.classList.add('launch');
    clearTimeout(window.notiSafety);
    window.notiSafety = setTimeout(stop, 3600);

    // Wait ONLY for the already-inlined mascot image (1 frame, ~10ms), NEVER for 1.9MB campus-film.js or /api/tasks
    const mascotImg = mascot.querySelector('img');
    await Promise.race([ready(mascotImg), new Promise(r => setTimeout(r, 120))]);
    if (token !== queued || !root.classList.contains('launch')) return;
    if (document.hidden) { startWhenVisible(); return; }
    try { play(); } catch (err) { console.warn('Noti intro fallback:', err); stop(); }
  }

  place();
  if (skip) skip.onclick = e => { e.stopPropagation(); stop(); };
  stage.addEventListener('click', stop);

  const guard = new MutationObserver(() => {
    if (root.classList.contains('launch') && (blocked() || paused() || !hero.getClientRects().length)) stop();
    if (paused()) {
      cancelAnimationFrame(idleID);
      cancelAnimationFrame(waveID);
      idleID = waveID = 0;
      bot.reset();
    }
  });
  document.querySelectorAll('#onboarding,#announce-modal,#token-hint').forEach(node => {
    guard.observe(node, { attributes: true, attributeFilter: ['hidden'] });
  });
  guard.observe(root, { attributes: true, attributeFilter: ['data-motion'] });
  guard.observe(document.body, { attributes: true, attributeFilter: ['data-tab', 'data-view'] });

  document.addEventListener('keydown', event => {
    if (root.classList.contains('launch') && ['Escape', 'Enter', ' '].includes(event.key)) {
      event.preventDefault();
      stop();
    }
  }, true);

  window.addEventListener('pagehide', () => { if (running || root.classList.contains('launch')) stop(); });
  let initialW = window.innerWidth;
  let initialH = window.innerHeight;
  window.addEventListener('resize', () => {
    const changed = Math.abs(window.innerWidth - initialW) > 16 || Math.abs(window.innerHeight - initialH) > 120;
    if (running && changed) stop();
    initialW = window.innerWidth;
    initialH = window.innerHeight;
  });
  mobile.addEventListener('change', () => { if (running) stop(); else place(); });
  motion.addEventListener('change', () => { if (running) stop(); bot.reset(); });
  document.addEventListener('visibilitychange', () => {
    if (document.hidden && running) { stop(); waitingForTab = true; }
    else if (!document.hidden && waitingForTab) startWhenVisible();
  });

  const replayBtn = $('[data-act="replay"]');
  if (replayBtn) {
    replayBtn.onclick = () => {
      if (paused()) {
        if (window.notiToast) window.notiToast('已暂停动效，可在外观或系统设置中开启');
        return;
      }
      begin();
    };
  }

  // Interactive mascot idle follow & click wave
  function follow() {
    current += (target - current) * 0.22;
    bot.pose(current);
    if (Math.abs(current - target) > 0.006) idleID = requestAnimationFrame(follow);
    else { idleID = 0; current = target; bot.pose(current); }
  }
  hero.addEventListener('pointermove', e => {
    if (running || paused() || waveID || e.pointerType === 'touch') return;
    bot.load();
    const r = hero.getBoundingClientRect();
    target = clamp(0.5 + (e.clientX - r.left - r.width * 0.76) / Math.min(r.width, 390));
    if (!idleID) idleID = requestAnimationFrame(follow);
  });
  hero.addEventListener('pointerleave', () => {
    if (running || waveID || paused()) return;
    target = 0.5;
    if (!idleID) idleID = requestAnimationFrame(follow);
  });
  mascot.onclick = () => {
    if (running || waveID) return;
    if (window.notiToast) {
      window.notiToast('嗨，我是小诺！' + (window.latestTasks && window.latestTasks.headline ? window.latestTasks.headline : '今天也一起加油。'));
    }
    if (paused() || typeof mascot.animate !== 'function') return;
    bot.load();
    cancelAnimationFrame(idleID);
    idleID = 0;
    target = current = 0.5;
    mascot.animate([
      { translate: '0 0' },
      { translate: '0 -7%', rotate: '-5deg', offset: 0.32 },
      { translate: '0 0' }
    ], { duration: 640, easing: 'ease-in-out' });
    const start = performance.now();
    function wave(now) {
      const p = clamp((now - start) / 760);
      bot.pose(0.5 + 0.44 * Math.sin(Math.PI * 4 * p) * Math.sin(Math.PI * p));
      waveID = p >= 1 ? 0 : requestAnimationFrame(wave);
    }
    waveID = requestAnimationFrame(wave);
  };

  window.NotiIntro = { replay: begin, stop };
  if (root.classList.contains('launch')) startWhenVisible();
})();
