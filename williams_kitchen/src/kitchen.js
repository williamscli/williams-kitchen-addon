/* Williams Kitchen renderer. No dependencies, no build step.
   const ui = Kitchen.mount(element, model, { onAction(name, detail) {} });  ui.update({ oven, timers, ... });
   The model is described in README.md. Timers use serverNow + performance.now(), never the Hub clock. */
(function (root) {
'use strict';
const esc = s => String(s == null ? '' : s).replace(/[&<>"']/g, c => '&#' + c.charCodeAt(0) + ';');
const pad = n => (n < 10 ? '0' : '') + n;
const hm = d => ((d.getHours() % 12) || 12) + ':' + pad(d.getMinutes());
const iso = d => d.getFullYear() + '-' + pad(d.getMonth() + 1) + '-' + pad(d.getDate());
const left = s => { s = Math.max(0, Math.ceil(s)); const h = Math.floor(s / 3600), m = Math.floor(s % 3600 / 60); return h ? h + ':' + pad(m) + ':' + pad(s % 60) : m + ':' + pad(s % 60); };
const I = {
  back: '<svg class="i" viewBox="0 0 24 24"><path d="M14.5 5.5L8 12l6.5 6.5"/></svg>',
  cloud: '<svg class="i" viewBox="0 0 24 24"><path d="M7 18.5a4 4 0 0 1-.4-8 5.5 5.5 0 0 1 10.6 1.2 3.4 3.4 0 0 1-.2 6.8z"/></svg>',
  bulb: '<svg class="i" viewBox="0 0 24 24"><path d="M9.5 18h5M10.5 21h3M8.5 14.5a6 6 0 1 1 7 0c-.7.6-1 1.200-1 2h-5c0-.8-.3-1.400-1-2z"/></svg>',
  close: '<svg class="i" viewBox="0 0 24 24"><path d="M6 6l12 12M18 6L6 18"/></svg>'
};
/* Amounts, times and temperatures read brighter than the words around them. */
const QTY = /(~?(?:\d[\d,.]*\s?[½¼¾⅓⅔⅛⅜⅝⅞]?|[½¼¾⅓⅔⅛⅜⅝⅞])(?:\s?[–-]\s?(?:\d[\d.]*[½¼¾⅓⅔⅛⅜⅝⅞]?|[½¼¾⅓⅔⅛⅜⅝⅞]))?[\s-]?(?:packed )?(?:cups?|tbsp|tablespoons?|tsp|teaspoons?|lb|pounds?|fl oz|oz|qt|quarts?|cloves?|slices?|sprigs?|seconds?|minutes?|min|hours?|hr|inch(?:es)?|°F)(?![a-z]))/g;
const rich = t => esc(t).replace(/([≥≤])\s?/g, '$1').replace(QTY, '<b>$1</b>');
const PRESETS = ['Rice', 'Pasta', 'Oven', 'Sauce', 'Rest', 'Veg'];
const MAX_TIMERS = 4;
const GUARD_MS = 800;

/** Tick marks on a 270 degree arc. done = brass, here = long bone, rest = hairline. */
function scale(n, at, size, r, cls) {
  let s = ''; const c = size / 2;
  for (let i = 0; i < n; i++) {
    const a = (n === 1 ? 0 : -135 + 270 * i / (n - 1)) * Math.PI / 180, here = i === at, L = here ? 16 : 9;
    const x = Math.sin(a), y = -Math.cos(a);
    s += '<line x1="' + (c + x * r).toFixed(1) + '" y1="' + (c + y * r).toFixed(1) + '" x2="' + (c + x * (r + L)).toFixed(1) + '" y2="' + (c + y * (r + L)).toFixed(1) + '" stroke="' + (cls ? 'currentColor' : here ? '#f1eadc' : i < at ? '#cfb07c' : '#c9bba4') + '" stroke-width="' + (here ? 4 : 2.5) + '" stroke-linecap="round"/>';
  }
  return '<svg class="scale ' + (cls || '') + '" viewBox="0 0 ' + size + ' ' + size + '" aria-hidden="true">' + s + '</svg>';
}
const dial = (label, action, n, at, cls) => '<button class="dial ' + (cls || '') + '" data-a="' + action + '">' + scale(n, at, 256, 105, cls === 'ringing' ? 'ring' : '') + '<span class="cap"><span>' + label + '</span></span></button>';
const key = (big, small, action, cls) => '<button class="key ' + (cls || '') + '" data-a="' + action + '">' + (big[0] === '<' ? big : '<b class="n">' + big + '</b>') + (small ? '<small>' + small + '</small>' : '') + '</button>';

function convHint(step, convAuto) {
  if (!step || step.note) return '';
  const text = step.text || '';
  if (/air fry/i.test(text)) return '';
  if (/no convection|does not use convection|not affected by .{0,40}convection|convection auto-conversion/i.test(text) && !/preheat|bake at|roast/i.test(text)) return '';
  if (/no convection needed|does not use convection auto-conversion|not affected by ProBake convection/i.test(text)) return '';
  if (!/convection/i.test(text)) return '';
  const m = /(\d{3})°F/.exec(text);
  if (!m) return '';
  const t = +m[1];
  if (convAuto === false) return '<p class="hint">Auto conversion is off: enter ' + t + '°</p>';
  return '<p class="hint">With auto conversion on, enter ' + (t + 25) + '° to run ' + t + '°</p>';
}

function mount(el, model, opt) {
  opt = opt || {};
  const M = Object.assign({ meals: [], recipes: [], timers: [], photos: 'img/', convAuto: true }, model);
  const V = { view: 'home', recipe: null, part: {}, pos: {}, sheet: null };
  const clock = { server: typeof M.serverNow === 'number' ? M.serverNow : null, perf: performance.now() };
  const now = () => clock.server != null ? clock.server + (performance.now() - clock.perf) : performance.now();
  const route = id => (M.routes && M.routes[id]) || { recipe: id, part: 0 };
  const rec = id => { const rid = route(id).recipe; return (M.recipes || []).filter(r => r.id === rid)[0]; };
  const tell = (name, d, cb) => opt.onAction && opt.onAction(name, d || {}, cb);
  let uid = 1, alarm = null, lastMin = '', alarmAt = 0, notice = '', sheetScroll = 0, finger = false, deferred = null;
  let seenLive = false, chimeOn = false, audioCtx = null, chimed = {};
  try { chimeOn = localStorage.getItem('kitchen-chime') === '1'; } catch (e) {}
  el.classList.add('kitchen');

  const photo = (name, kind) => name ? 'background-image:url(' + (M.photoUrl ? M.photoUrl(name, kind) : M.photos + name + '-' + kind + '.webp') + ')' : '';
  const timer = t => '<button class="timer" data-a="timer:' + t.id + '"><span class="l">' + esc(t.label) + '</span><span class="c n" data-t="' + t.id + '">' + left((t.end - now()) / 1000) + '</span><span class="bar"><u data-b="' + t.id + '"></u></span></button>';
  const UNTIL = { Breakfast: 10, Lunch: 14, Dinner: 20.5 };
  const SAFETY = () => '<footer class="safety"><span>Beef <b>≥145° + 3 min</b></span><span>Ground <b>≥160°</b></span><span>Poultry <b>≥165°</b></span><span>Conv. <b>' + (M.convAuto === false ? 'exact' : '+25°') + '</b></span><b class="ok">Shellfish-free</b><b class="ok">Alcohol-free</b></footer>';

  function syncClock(m) {
    if (m && typeof m.serverNow === 'number') {
      clock.server = m.serverNow;
      clock.perf = performance.now();
    }
  }
  function running() { return (M.timers || []).filter(t => t.end > now() && !t.finished_at); }
  function finished() { return (M.timers || []).filter(t => t.finished_at || t.end <= now()); }
  function ago(ms) { const m = Math.max(0, Math.round(ms / 60000)); return m <= 0 ? 'just now' : m + ' min ago'; }

  function ovenBlock() {
    const o = M.oven;
    if (o && o.status === 'unavailable') {
      return '<div class="at oven off"><div><p class="m">Oven unavailable</p><p class="s">Check the range itself</p></div></div>';
    }
    if (M.stale || M.haStale) {
      return '<div class="at oven off"><div><p class="m">Oven disconnected</p><p class="s">Home Assistant is not answering</p></div></div>';
    }
    if (o && o.status === 'stale') {
      return '<div class="at oven off"><div><p class="m">Oven disconnected</p><p class="s">Last reading is stale</p></div></div>';
    }
    if (o && o.status === 'off') {
      return '<div class="at oven off"><p class="m">Oven</p><p class="m q">Off</p></div>';
    }
    if (o && o.set) {
      return '<div class="at oven"><span class="set n">' + o.set + '°</span><div><p class="m">' + esc(o.mode) + '</p><p class="s">' + esc(o.state) + ', set temp</p></div></div>';
    }
    return '<div class="at oven off"><p class="m">Oven</p><p class="m q">Off</p></div>';
  }

  function banners() {
    let h = '';
    if (M.stale) h += '<p class="at lost">Connection lost at ' + esc(M.stale) + '. Timers still run here.</p>';
    else if (M.haStale) h += '<p class="at lost">Home Assistant disconnected. Oven reading may be stale.</p>';
    if (notice) h += '<p class="at notice">' + esc(notice) + '</p>';
    const quiet = finished().filter(t => t._quiet);
    if (quiet.length && !alarm) {
      h += quiet.map(t => '<div class="at quiet"><span>' + esc(t.label) + ' finished ' + ago(now() - (t.finished_at || t.end)) + '</span><button class="qdone" data-a="stop:' + t.id + '">Done</button></div>').join('');
    }
    return h;
  }

  function home() {
    const d = new Date(now()), h = d.getHours() + d.getMinutes() / 60;
    const meals = M.meals || [];
    const next = meals.filter(m => h < UNTIL[m.slot])[0] || meals[meals.length - 1], rest = meals.filter(m => m !== next);
    const T = M.timers || [];
    const act = m => m.recipe ? 'data-a="open:' + m.recipe + '"' : 'disabled';
    const empty = !meals.length;
    return (next ? '<button class="hero" ' + act(next) + ' style="' + photo(next.photo, 'hero') + '"><span class="t"><span class="slot">' + next.slot + (next.time ? ', ' + next.time : '') + '</span><span class="dish" data-hero>' + esc(next.title) + '</span></span></button>' : '<div class="hero empty"><span class="t"><span class="slot">Today</span><span class="dish">No menu for today</span></span></div>')
      + banners()
      + '<p class="at date">' + d.toLocaleDateString('en-US', { weekday: 'long', month: 'long', day: 'numeric' }) + '</p><time class="at clock n" data-clock>' + hm(d) + '</time>'
      + (M.weather ? '<p class="at sky">' + I.cloud + '<b class="n">' + M.weather.temp + '°</b>' + esc(M.weather.text) + '</p>' : '')
      + (M.event ? '<p class="at event">' + esc(M.event) + '</p>' : '')
      + '<i class="rule" style="left:36px;top:300px;width:320px"></i>'
      + ovenBlock()
      + '<p class="at cap-t">Timer</p><div class="at keys">' + [5, 10, 20].map(m => key('' + m, 'min', 'quick:' + m)).join('') + key(chimeOn ? 'On' : 'Off', 'chime', 'chime', chimeOn ? 'on' : '') + (M.lights && M.lights.show ? key(I.bulb, '', 'lights', M.lights.on ? 'on' : '') : '') + '</div>'
      + (T.length ? '<div class="at also timers' + (T.length > 2 ? ' many' : '') + '">' + T.map(timer).join('') + '</div>'
        : empty ? '<div class="at also"><p class="empty-note">No meals planned for this day.</p></div>'
        : '<div class="at also">' + rest.map(m => '<button class="m1" ' + act(m) + '>' + (m.photo ? '<i style="' + photo(m.photo, 'thumb') + '"></i>' : '') + '<span><span class="slot">' + m.slot + (m.time ? ', ' + m.time : '') + '</span><span class="dish" data-shrink="27,21">' + esc(m.title) + '</span></span></button>').join('') + '</div>')
      + (T.length ? '<div class="at notes slim">' + key('All', (M.recipes || []).length, 'sheet:recipes', 's') + '</div>'
        : '<div class="at notes">' + (M.tonight ? '<button class="note" data-a="sheet:prep"><p class="h cold">Tonight</p><p class="b" data-shrink="21,18">' + esc(M.tonight) + '</p></button>' : '')
        + (M.tomorrow ? '<button class="note" data-a="sheet:recipes"><p class="h">Tomorrow</p><p class="b" data-shrink="21,18">' + esc(M.tomorrow) + '</p></button>' : '')
        + key('All', (M.recipes || []).length, 'sheet:recipes', 's') + '</div>') + SAFETY();
  }

  function place(p, i) {
    const s = p.steps[i], real = x => !x.note && !x.cont; let a = i, b = i;
    while (a > 0 && p.steps[a - 1].stage === s.stage) a--;
    while (b < p.steps.length - 1 && p.steps[b + 1].stage === s.stage) b++;
    const g = p.steps.slice(a, b + 1);
    return { stage: s.stage, n: g.filter(real).length, at: p.steps.slice(a, i + 1).filter(real).length };
  }
  function firstStep(p) {
    const today = iso(new Date(now()));
    for (let i = 0; i < p.steps.length; i++) if (!p.steps[i].day || p.steps[i].day >= today) return i;
    return 0;
  }
  const cur = () => { const r = rec(V.recipe), pi = V.part[r.id] || 0, p = r.parts[pi], k = r.id + '.' + pi; if (V.pos[k] == null) V.pos[k] = firstStep(p); return { r, pi, p, k, i: V.pos[k], s: p.steps[V.pos[k]] }; };

  function reader() {
    const { r, pi, p, i, s } = cur(), g = place(p, i), last = i === p.steps.length - 1, more = pi < r.parts.length - 1, T = M.timers || [];
    const hint = convHint(s, M.convAuto), st = (s.timers || [])[0];
    const mins = st && st.min / 60, big = st && (mins >= 60 ? +(mins / 60).toFixed(1) : +mins.toFixed(1)), unit = mins >= 60 ? 'hr' : 'min';
    const stage = s.note ? 'Good to know' : (g.stage || 'Method').replace(/\s*\([^)]*\)$/, '');
    return '<div class="at side ' + (r.photo ? '' : 'plain') + '" style="' + photo(r.photo, 'side') + '"></div>'
      + banners()
      + '<div class="at bar-top">' + key(I.back, '', 'home', 's') + '<button class="ttl" ' + (r.parts.length > 1 ? 'data-a="sheet:parts"' : 'disabled') + '><span class="d" data-shrink="32,24">' + esc(r.short || r.title) + '</span>' + (r.parts.length > 1 ? '<span class="p">' + esc(p.short || p.name) + ', part ' + (pi + 1) + ' of ' + r.parts.length + '</span>' : '') + '</button>'
      + '<button class="txt" data-a="sheet:ingredients"><span>Ingredients</span></button><button class="txt" data-a="sheet:temps"><span>Temps</span></button></div>'
      + '<div class="at stage"><span>' + esc(stage) + '</span>' + (s.note ? '' : '<b class="n">' + g.at + ' of ' + g.n + (s.cont ? ', continued' : '') + '</b>') + '</div>'
      + '<div class="at step ' + (s.note ? 'aside' : '') + (T.length > 2 ? ' short' : '') + '"><p data-fit>' + (s.lead ? '<b class="lead">' + esc(s.lead) + '.</b> ' : '') + rich(s.text) + '</p>' + hint + '</div>'
      + '<div class="at tray' + (T.length > 2 ? ' many' : '') + '">' + T.map(timer).join('') + (st ? key('' + big, unit, 'start', 'hot') + (T.length ? '' : '<span class="lbl">Start ' + big + ' ' + unit + '</span>') : T.length > 1 ? '' : [5, 10, 20].map(m => key('' + m, 'min', 'quick:' + m, 's')).join('')) + '</div>'
      + dial(last ? (more ? 'Next<br>part' : 'Done') : 'Next', last ? (more ? 'part:' + (pi + 1) : 'home') : 'next', g.n, g.at - 1, 'at')
      + '<button class="at key prev" data-a="prev" ' + (i ? '' : 'disabled') + ' aria-label="Previous step">' + I.back + '</button>' + SAFETY();
  }

  function sheet() {
    const [k, a] = V.sheet.split(':'); let t = '', b = '';
    if (k === 'parts') { const r = rec(V.recipe); t = r.short || r.title; b = r.parts.map((p, i) => '<button class="row ' + (i === (V.part[r.id] || 0) ? 'now' : '') + '" data-a="part:' + i + '"><span class="f">' + esc(p.short || p.name) + '</span><span class="g">' + p.steps.filter(x => !x.note && !x.cont).length + ' steps</span></button>').join(''); }
    if (k === 'ingredients') { let g = null; t = 'Ingredients'; b = cur().p.ingredients.map(x => { const h = x.group !== g && x.group && !/^ingredients/i.test(x.group) ? '<p class="grp">' + esc(x.group) + '</p>' : ''; g = x.group; return h + '<div class="row"><span class="k">' + esc(x.qty) + '</span><span>' + esc(x.name) + '</span></div>'; }).join(''); }
    if (k === 'temps') { t = 'Temperatures'; b = cur().r.targets.map(x => '<div class="row"><span class="k dim">' + esc(x.name) + '</span><span>' + rich(x.rule) + '</span></div>').join(''); }
    if (k === 'prep') { t = 'Prep and thaw'; b = (M.prep || []).map(x => '<div class="row"><span>' + esc(x) + '</span></div>').join(''); }
    if (k === 'recipes') { t = 'Recipes'; let d = ''; b = (M.recipes || []).slice().sort((x, y) => (x.on + x.ord < y.on + y.ord ? -1 : 1)).map(r => { const h = r.on !== d ? '<p class="grp"' + (r.on === iso(new Date(now())) ? ' data-today' : '') + '>' + new Date(r.on + 'T12:00').toLocaleDateString('en-US', { weekday: 'long', month: 'long', day: 'numeric' }) + '</p>' : ''; d = r.on; return h + '<button class="row" data-a="open:' + r.id + '"><span class="f">' + esc(r.short || r.title) + '</span><span class="g">' + esc(r.slot || '') + '</span></button>'; }).join(''); }
    if (k === 'timer') {
      const x = (M.timers || []).filter(q => q.id === +a)[0]; if (!x) return '';
      t = x.label;
      b = '<p class="grp">Rename</p><div class="presets">' + PRESETS.map(n => '<button class="preset" data-a="rename:' + a + ':' + n + '">' + n + '</button>').join('') + '</div>'
        + '<button class="row" data-a="add:' + a + ':60"><span class="f">Add 1 minute</span></button><button class="row" data-a="add:' + a + ':300"><span class="f">Add 5 minutes</span></button><button class="row" data-a="stop:' + a + '"><span class="f">Cancel this timer</span></button>';
    }
    if (k === 'full') { t = 'Four timers are running'; b = '<div class="row"><span>Finish or cancel a timer before starting another. Nothing was deleted.</span></div>'; }
    return '<section class="at sheet"><div class="top">' + key(I.close, '', 'close', 's') + '<span>' + esc(t) + '</span></div><div class="list">' + (b || '<div class="row q">Nothing listed</div>') + '</div></section>';
  }

  const up = t => '<section class="at up"><p class="s">Check ' + esc(t.label) + '</p><p class="t">' + esc(t.label) + '</p>' + dial('Done', 'stop:' + t.id, 41, 41, 'ringing') + key('+2', 'min', 'add:' + t.id + ':120') + (M.timers || []).filter(x => x !== t && x.end > now()).slice(0, 1).map(x => '<p class="o n">' + esc(x.label) + ', <span data-t="' + x.id + '"></span> left</p>').join('') + '</section>';

  function markFinished() {
    (M.timers || []).forEach(t => {
      if (t.end <= now()) {
        if (!t.finished_at) t.finished_at = t.end;
        if (!seenLive) t._quiet = true;
      }
    });
  }

  function render() {
    if (finger) { deferred = true; return; }
    const list = el.querySelector('.sheet .list');
    if (list) sheetScroll = list.scrollTop;
    markFinished();
    const liveAlarm = (M.timers || []).filter(t => (t.finished_at || t.end <= now()) && !t._quiet)[0] || null;
    if (liveAlarm && (!alarm || alarm.id !== liveAlarm.id)) alarmAt = performance.now();
    alarm = liveAlarm;
    let h;
    if (alarm) h = up(alarm);
    else if (V.view === 'night') h = '<button class="at night" data-a="home"><span class="c n" data-clock>' + hm(new Date(now())) + '</span><span class="m">' + esc(M.tomorrow || '') + '</span></button>';
    else h = (V.view === 'recipe' ? reader() : home()) + (V.sheet ? sheet() : '');
    el.innerHTML = h;
    const p = el.querySelector('[data-fit]');
    if (p) for (let z = 54; z >= 30; z -= 2) { p.style.fontSize = z + 'px'; const c = p.parentNode; if (c.scrollHeight <= c.clientHeight && c.scrollWidth <= c.clientWidth) break; }
    const H = el.querySelector('[data-hero]');
    if (H) { let z = 60; H.style.whiteSpace = 'nowrap'; do { z -= 2; H.style.fontSize = z + 'px'; } while (z > 46 && H.scrollWidth > H.clientWidth); if (H.scrollWidth > H.clientWidth) { H.style.whiteSpace = ''; H.style.fontSize = '54px'; } }
    el.querySelectorAll('[data-shrink]').forEach(x => { const [a, b] = x.dataset.shrink.split(',').map(Number); for (let z = a; z >= b; z--) { x.style.fontSize = z + 'px'; if (x.scrollHeight <= x.clientHeight + 1 && x.scrollWidth <= x.clientWidth) break; } });
    const L = el.querySelector('.sheet .list');
    if (L) {
      if (V.sheet === 'recipes' && !sheetScroll) { const g = el.querySelector('[data-today]'); if (g) L.scrollTop = g.offsetTop; }
      else L.scrollTop = sheetScroll;
    }
    tick();
    seenLive = true;
  }
  function tick() {
    (M.timers || []).forEach(t => { const s = (t.end - now()) / 1000, c = el.querySelector('[data-t="' + t.id + '"]'), b = el.querySelector('[data-b="' + t.id + '"]'); if (c) { c.textContent = left(s); c.classList.toggle('long', s > 3599); } if (b) b.style.transform = 'scaleX(' + Math.max(0, Math.min(1, s / t.total)) + ')'; });
    const m = hm(new Date(now())); if (m !== lastMin) { lastMin = m; const c = el.querySelector('[data-clock]'); if (c) c.textContent = m; }
  }
  function unlockAudio() {
    try {
      audioCtx = audioCtx || new (window.AudioContext || window.webkitAudioContext)();
      if (audioCtx.state === 'suspended') audioCtx.resume();
    } catch (e) {}
  }
  function chime() {
    if (!chimeOn) return;
    try {
      unlockAudio();
      if (!audioCtx) return;
      const o = audioCtx.createOscillator(), g = audioCtx.createGain();
      o.type = 'sine'; o.frequency.value = 880;
      g.gain.value = 0.0001;
      o.connect(g); g.connect(audioCtx.destination);
      const t = audioCtx.currentTime;
      g.gain.exponentialRampToValueAtTime(0.08, t + 0.02);
      g.gain.exponentialRampToValueAtTime(0.0001, t + 0.45);
      o.start(t); o.stop(t + 0.5);
    } catch (e) {}
  }
  function nextId() {
    uid += 1;
    return 100000 + uid * 1000 + Math.floor(performance.now() % 1000);
  }
  function add(label, s) {
    notice = '';
    if ((M.timers || []).length >= MAX_TIMERS) { V.sheet = 'full'; notice = 'Four timers are running'; render(); return; }
    const id = nextId();
    const t = { id: id, label: label, end: now() + s * 1000, total: s, pending: true };
    M.timers.push(t); M.timers.sort((a, b) => a.end - b.end);
    tell('timer.start', { label: label, seconds: s, id: id, end: Math.round(t.end) }, (ok, j) => {
      if (!ok) {
        M.timers = M.timers.filter(x => x.id !== id);
        notice = (j && j.message) || 'Four timers are running';
        V.sheet = 'full';
        render();
      }
    });
  }
  const move = d => { const c = cur(); V.pos[c.k] = Math.max(0, Math.min(c.p.steps.length - 1, c.i + d)); tell('recipe.step', { recipe: c.r.id, part: c.pi, step: V.pos[c.k] }); };
  const act = {
    open(id) { const rt = route(id), r = rec(id); if (!r) return; V.recipe = r.id; if (rt.part) V.part[r.id] = rt.part; V.view = 'recipe'; V.sheet = null; tell('recipe.open', { recipe: id }); },
    home() { V.view = 'home'; V.sheet = null; tell('home'); },
    close() { V.sheet = null; notice = ''; },
    sheet(k) { V.sheet = k; sheetScroll = 0; },
    part(i) { V.part[V.recipe] = +i; V.sheet = null; const k = V.recipe + '.' + (+i); tell('recipe.step', { recipe: V.recipe, part: +i, step: V.pos[k] == null ? firstStep(rec(V.recipe).parts[+i]) : V.pos[k] }); },
    next() { move(1); }, prev() { move(-1); },
    lights() { M.lights.on = !M.lights.on; tell('lights.set', { on: M.lights.on }); },
    chime() { unlockAudio(); chimeOn = !chimeOn; try { localStorage.setItem('kitchen-chime', chimeOn ? '1' : '0'); } catch (e) {} if (chimeOn) chime(); },
    timer(id) { V.sheet = 'timer:' + id; sheetScroll = 0; },
    quick(m) { add(m + ' min', m * 60); },
    start() { const c = cur(), t = c.s.timers[0]; add(c.s.lead || c.p.short || c.p.name || c.r.short, t.min); },
    rename(id, label) { M.timers.forEach(t => { if (t.id === +id) t.label = label; }); V.sheet = null; tell('timer.rename', { id: +id, label: label }); },
    add(id, s) { M.timers.forEach(t => { if (t.id === +id) { t.end = Math.max(t.end, now()) + s * 1000; t.total = Math.max(t.total, (t.end - now()) / 1000); t.finished_at = null; t._quiet = false; delete chimed[t.id]; } }); V.sheet = null; tell('timer.add', { id: +id, seconds: +s }); },
    stop(id) { M.timers = M.timers.filter(t => t.id !== +id); V.sheet = null; tell('timer.stop', { id: +id }); }
  };
  el.addEventListener('pointerdown', () => { finger = true; unlockAudio(); }, true);
  el.addEventListener('pointerup', () => { finger = false; if (deferred) { deferred = null; render(); } }, true);
  el.addEventListener('pointercancel', () => { finger = false; if (deferred) { deferred = null; render(); } }, true);
  el.addEventListener('click', e => {
    const b = e.target.closest('[data-a]'); if (!b || b.disabled || !el.contains(b)) return;
    if (alarm && performance.now() - alarmAt < GUARD_MS) return;
    const raw = b.dataset.a; const [f, ...a] = raw.split(':');
    if (f === 'rename') { act.rename(a[0], a.slice(1).join(':')); render(); return; }
    if (act[f]) { act[f](...a); render(); }
  });
  const beat = setInterval(() => {
    const just = (M.timers || []).filter(t => t.end <= now());
    just.forEach(t => { if (!chimed[t.id]) { chimed[t.id] = 1; if (seenLive) chime(); } });
    if (!alarm && (M.timers || []).some(t => t.end <= now() && !t._quiet)) { V.sheet = null; render(); }
    else tick();
  }, 250);
  const slow = setInterval(() => { if (V.view === 'home' && !V.sheet && !alarm) render(); }, 60000);
  syncClock(M);
  render(); if (document.fonts && document.fonts.ready) document.fonts.ready.then(render);
  return {
    update(m) {
      if (finger) { deferred = true; Object.assign(M, m); syncClock(m); return; }
      const quietIds = {};
      (M.timers || []).forEach(t => { if (t._quiet) quietIds[t.id] = 1; });
      Object.assign(M, m); syncClock(m);
      (M.timers || []).forEach(t => { if (quietIds[t.id] || (!seenLive && (t.finished_at || t.end <= now()))) t._quiet = true; });
      render();
    },
    view(v) { Object.assign(V, v); render(); },
    state: () => V,
    model: () => M,
    destroy() { clearInterval(beat); clearInterval(slow); }
  };
}
root.Kitchen = { mount, scale };
})(window);
