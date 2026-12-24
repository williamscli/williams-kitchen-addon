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
  close: '<svg class="i" viewBox="0 0 24 24"><path d="M6 6l12 12M18 6L6 18"/></svg>',
  heart: '<svg class="i heart" viewBox="0 0 24 24"><path d="M12 20s-7-4.4-7-9.2A3.8 3.8 0 0 1 12 8a3.8 3.8 0 0 1 7 2.8C19 15.6 12 20 12 20z"/></svg>'
};
const FILTERS = ['All', 'Favorites', 'Dinner', 'Breakfast', 'Sides', 'Sweets/Drinks'];
const SCALES = [['0.5', '½×'], ['1', '1×'], ['1.5', '1½×'], ['2', '2×']];
const FRAC = {'½': 0.5, '¼': 0.25, '¾': 0.75, '⅓': 1/3, '⅔': 2/3, '⅛': 0.125, '⅜': 0.375, '⅝': 0.625, '⅞': 0.875};
const GLYPH = [[0.125, '⅛'], [0.25, '¼'], [1/3, '⅓'], [0.375, '⅜'], [0.5, '½'], [0.625, '⅝'], [2/3, '⅔'], [0.75, '¾'], [0.875, '⅞']];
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

function parseAmt(tok) {
  tok = String(tok || '').trim();
  if (FRAC[tok] != null) return FRAC[tok];
  let m = /^(\d+)([½¼¾⅓⅔⅛⅜⅝⅞])$/.exec(tok);
  if (m) return (+m[1]) + FRAC[m[2]];
  m = /^(\d+)\s+(\d+)\/(\d+)$/.exec(tok);
  if (m) return (+m[1]) + (+m[2]) / (+m[3]);
  m = /^(\d+)\/(\d+)$/.exec(tok);
  if (m) return (+m[1]) / (+m[2]);
  if (/^\d+(?:\.\d+)?$/.test(tok)) return +tok;
  return null;
}
function formatAmt(n) {
  if (!(n > 0)) return '0';
  const whole = Math.floor(n + 1e-9), frac = n - whole;
  if (frac < 0.04) return String(whole);
  let best = GLYPH[0], dist = 9;
  GLYPH.forEach(g => { const d = Math.abs(g[0] - frac); if (d < dist) { dist = d; best = g; } });
  if (1 - frac < dist) return String(whole + 1);
  return whole ? (whole + best[1]) : best[1];
}
function scaleQty(qty, factor) {
  const text = String(qty || '');
  if (!text || factor === 1) return text;
  if (/%|to taste|as needed|adjust|of roast weight/i.test(text)) return text;
  return text.replace(/((?:\d+\s+\d+\/\d+)|(?:\d+[½¼¾⅓⅔⅛⅜⅝⅞])|(?:\d+\/\d+)|(?:\d+(?:\.\d+)?)|[½¼¾⅓⅔⅛⅜⅝⅞])(\s*[–-]\s*(?:(?:\d+\s+\d+\/\d+)|(?:\d+[½¼¾⅓⅔⅛⅜⅝⅞])|(?:\d+\/\d+)|(?:\d+(?:\.\d+)?)|[½¼¾⅓⅔⅛⅜⅝⅞]))?(\s*(?:fl oz|cups?|tbsp|tablespoons?|tsp|teaspoons?|lb|pounds?|oz|qt|quarts?|cloves?|slices?|sprigs?|large|medium|small|meatballs?|rolls?|pieces?|leaves|leaf|lemons?|limes?|cakes?|tortillas?|cans?|bags?))/gi, (all, num, range, unit) => {
    const a = parseAmt(num); if (a == null) return all;
    let out = formatAmt(a * factor);
    if (range) {
      const other = parseAmt(range.replace(/^\s*[–-]\s*/, ''));
      if (other != null) out += '–' + formatAmt(other * factor);
    }
    if (unit) {
      const u = unit.trim().toLowerCase();
      const scaled = a * factor;
      if (u === 'cup' || u === 'cups') unit = scaled <= 1 ? ' cup' : ' cups';
    }
    return out + (unit || '');
  });
}
function catsOf(r) {
  if (r && r.cats && r.cats.length) return r.cats;
  if (r && r.slot === 'Lunch') return ['Sides'];
  return r && r.slot ? [r.slot] : [];
}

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
  const V = { view: 'home', recipe: null, part: {}, pos: {}, sheet: null, filter: 'All', scale: 1, tab: 'steps', miseOpen: true, guideScroll: 0, ingScroll: 0, jump: null };
  const clock = { server: typeof M.serverNow === 'number' ? M.serverNow : null, perf: performance.now() };
  const now = () => clock.server != null ? clock.server + (performance.now() - clock.perf) : performance.now();
  const route = id => (M.routes && M.routes[id]) || { recipe: id, part: 0 };
  const rec = id => { const rid = route(id).recipe; return (M.recipes || []).filter(r => r.id === rid)[0]; };
  const tell = (name, d, cb) => opt.onAction && opt.onAction(name, d || {}, cb);
  let uid = 1, alarm = null, lastMin = '', alarmAt = 0, notice = '', sheetScroll = 0, finger = false, deferred = null;
  const JUMPS = [['timeline', 'Timeline'], ['safety', 'Safety'], ['oven', 'Oven & Prep'], ['contingency', 'Contingency & Plating']];
  let seenLive = false, chimeOn = false, audioCtx = null, chimed = {};
  try { chimeOn = localStorage.getItem('kitchen-chime') === '1'; } catch (e) {}
  el.classList.add('kitchen');

  const photo = (name, kind) => name ? 'background-image:url(' + (M.photoUrl ? M.photoUrl(name, kind) : M.photos + name + '-' + kind + '.webp') + ')' : '';
  const timer = t => '<button class="timer" data-a="timer:' + t.id + '"><span class="l">' + esc(t.label) + '</span><span class="c n" data-t="' + t.id + '">' + left((t.end - now()) / 1000) + '</span><span class="bar"><u data-b="' + t.id + '"></u></span></button>';
  const UNTIL = { Breakfast: 10, Lunch: 14, Dinner: 20.5 };
  const SAFETY = () => '<footer class="safety"><span>Beef <b>≥145° + 3 min</b></span><span>Ground <b>≥160°</b></span><span>Poultry <b>≥165°</b></span><span>Conv. <b>' + (M.convAuto === false ? 'exact' : '+25°') + '</b></span>' + ((M.recipeSync || {}).source === 'synced' ? '' : '<b class="ok">Shellfish-free</b><b class="ok">Alcohol-free</b>') + '</footer>';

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
    if (o && o.status === 'stale') {
      return '<div class="at oven off"><div><p class="m">Oven disconnected</p><p class="s">Last reading is stale</p></div></div>';
    }
    if ((M.stale || M.haStale) && !(o && (o.set || o.status === 'off' || o.status === 'ok'))) {
      return '<div class="at oven off"><div><p class="m">Oven disconnected</p><p class="s">Home Assistant is not answering</p></div></div>';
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

  function weatherLine() {
    const w = M.weather || {};
    const st = w.status || (w.temp != null ? 'ok' : 'missing');
    if (st === 'unavailable' || st === 'missing' || st === 'unknown') {
      return '<p class="at sky bad">' + I.cloud + '<span>Weather unavailable</span></p>';
    }
    if (w.temp == null) return '<p class="at sky bad">' + I.cloud + '<span>Weather unavailable</span></p>';
    const hl = (w.high != null || w.low != null) ? '<span class="hl">H ' + (w.high != null ? w.high : '–') + '°  L ' + (w.low != null ? w.low : '–') + '°</span>' : '';
    const badge = st === 'stale' ? '<b class="badge">Stale</b>' : '';
    return '<p class="at sky">' + I.cloud + '<b class="n">' + w.temp + '°</b>' + esc(w.text || '') + hl + badge + '</p>';
  }
  function eventLine() {
    const cal = M.calendar || {};
    if (cal.status === 'unavailable' || cal.status === 'stale') return '<p class="at event q">Menu calendar unavailable</p>';
    if (M.event) return '<p class="at event">' + esc(M.event) + '</p>';
    return '<p class="at event q">No menu event</p>';
  }
  function laundryCard(kind) {
    const x = M[kind] || {};
    const label = kind === 'washer' ? 'Washer' : 'Dryer';
    const st = x.status || 'missing';
    let state = x.state || (label + ' unavailable');
    if (st === 'unavailable' || st === 'missing') state = label + ' unavailable';
    if (st === 'unknown') state = label + ' unknown';
    if (st === 'stale') state = label + ' stale';
    const detail = (st === 'running' || st === 'done') ? (x.detail || '') : (x.detail && st === 'idle' ? '' : (x.detail || ''));
    return '<div class="hqcard ' + st + '"><p class="h">' + label + (st === 'stale' || st === 'unavailable' ? ' · ' + st : '') + '</p><p class="b">' + esc(state) + '</p>' + (detail ? '<p class="s">' + esc(detail) + '</p>' : '') + '</div>';
  }
  function shopCard() {
    const t = M.todo || {};
    const st = t.status || 'missing';
    let line = 'List unavailable';
    if (st === 'ok') line = t.count + (t.count === 1 ? ' item' : ' items');
    else if (st === 'empty') line = 'List empty';
    else if (st === 'stale') line = 'List stale';
    else if (st === 'preview') line = 'No list';
    return '<button class="hqcard shop" data-a="sheet:shop"><p class="h">Shopping</p><p class="b">' + esc(line) + '</p></button>';
  }
  function favs() { return (M.favorites || []).map(id => rec(id)).filter(Boolean); }
  function heartBtn(id, on) {
    return '<button class="heartbtn' + (on ? ' on' : '') + '" data-a="fav:' + id + '" aria-label="Favorite">' + I.heart + '</button>';
  }

  function home() {
    const d = new Date(now()), h = d.getHours() + d.getMinutes() / 60;
    const meals = M.meals || [];
    const next = meals.filter(m => h < UNTIL[m.slot])[0] || meals[meals.length - 1], rest = meals.filter(m => m !== next);
    const T = M.timers || [];
    const act = m => m.recipe ? 'data-a="open:' + m.recipe + '"' : 'disabled';
    const empty = !meals.length;
    const F = favs();
    return (next ? '<button class="hero" ' + act(next) + ' style="' + photo(next.photo, 'hero') + '"><span class="t"><span class="slot">' + next.slot + (next.time ? ', ' + next.time : '') + '</span><span class="dish" data-hero>' + esc(next.title) + '</span></span></button>' : '<div class="hero empty"><span class="t"><span class="slot">Today</span><span class="dish">No menu for today</span></span></div>')
      + banners()
      + '<p class="at date">' + d.toLocaleDateString('en-US', { weekday: 'long', month: 'long', day: 'numeric' }) + '</p><time class="at clock n" data-clock>' + hm(d) + '</time>'
      + weatherLine()
      + eventLine()
      + ovenBlock()
      + '<div class="at hqrow">' + shopCard() + laundryCard('washer') + laundryCard('dryer') + '</div>'
      + '<p class="at cap-t">Timer</p><div class="at keys">' + [5, 10, 20].map(m => key('' + m, 'min', 'quick:' + m)).join('') + key(chimeOn ? 'On' : 'Off', 'chime', 'chime', chimeOn ? 'on' : '') + (M.lights && M.lights.show ? key(I.bulb, '', 'lights', M.lights.on ? 'on' : '') : '') + '</div>'
      + (T.length ? '<div class="at also timers' + (T.length > 2 ? ' many' : '') + '">' + T.map(timer).join('') + '</div>'
        : empty ? '<div class="at also"><p class="empty-note">No meals planned for this day.</p></div>'
        : '<div class="at also">' + rest.map(m => '<button class="m1" ' + act(m) + '>' + (m.photo ? '<i style="' + photo(m.photo, 'thumb') + '"></i>' : '') + '<span><span class="slot">' + m.slot + (m.time ? ', ' + m.time : '') + '</span><span class="dish" data-shrink="27,21">' + esc(m.title) + '</span></span></button>').join('') + '</div>')
      + (F.length ? '<div class="at favrow"><p class="h">Favorites</p>' + F.slice(0, 3).map(r => '<button class="favchip" data-a="open:' + r.id + '"><span>' + esc(r.short || r.title) + '</span></button>').join('') + '</div>' : '')
      + '<div class="at notes">' + (M.tonight && !T.length ? '<button class="note" data-a="sheet:prep"><p class="h cold">Tonight</p><p class="b" data-shrink="21,18">' + esc(M.tonight) + '</p></button>' : '')
      + '<button class="note recipes-jump" data-a="library"><p class="h">Recipes</p><p class="b">Browse all ' + (M.recipes || []).length + '</p></button></div>' + SAFETY();
  }

  /* Last-synced time, "Bundled", or an honest error badge. */
  function syncLine() {
    const s = M.recipeSync || {};
    const synced = s.source === 'synced';
    let when = '';
    if (synced && s.lastSync) {
      const d = new Date(s.lastSync);
      when = (iso(d) === iso(new Date(now())) ? '' : d.toLocaleDateString('en-US', { month: 'short', day: 'numeric' }) + ', ') + hm(d) + (d.getHours() < 12 ? ' AM' : ' PM');
    }
    const base = synced ? (when ? 'Synced ' + when : 'Synced recipes') : 'Bundled';
    if (s.syncing) return '<p class="syncline">Refreshing…</p>';
    if (s.error) return '<p class="syncline"><b class="badge">Sync error</b> ' + esc(base) + ' · ' + esc(s.error) + '</p>';
    return '<p class="syncline">' + esc(base) + '</p>';
  }

  function library() {
    const fav = {}; (M.favorites || []).forEach(id => { fav[id] = 1; });
    const filter = V.filter || 'All';
    const list = (M.recipes || []).filter(r => {
      if (filter === 'All') return true;
      if (filter === 'Favorites') return !!fav[r.id];
      return catsOf(r).indexOf(filter) >= 0;
    });
    return banners()
      + '<div class="at bar-top lib"><button class="key s" data-a="home">' + I.back + '</button><span class="libttl">Recipes</span>' + syncLine() + '<button class="chip refresh" data-a="refresh">Refresh</button></div>'
      + '<div class="at chips">' + FILTERS.map(f => '<button class="chip' + (f === filter ? ' on' : '') + '" data-a="filter:' + f + '">' + f + '</button>').join('') + '</div>'
      + '<div class="at cards">' + (list.length ? list.map(r => '<div class="card"><button class="cardmain" data-a="open:' + r.id + '"><span class="slot">' + esc((r.cats || catsOf(r)).join(' · ')) + '</span><span class="dish">' + esc(r.short || r.title) + '</span></button>' + heartBtn(r.id, !!fav[r.id]) + '</div>').join('') : '<p class="empty-note">No recipes in this filter.</p>') + '</div>'
      + SAFETY();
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
  const cur = () => { const r = rec(V.recipe), pi = Math.min(V.part[r.id] || 0, r.parts.length - 1), p = r.parts[pi], k = r.id + '.' + pi; V.part[r.id] = pi; if (V.pos[k] == null) V.pos[k] = firstStep(p); else V.pos[k] = Math.min(V.pos[k], p.steps.length - 1); return { r, pi, p, k, i: V.pos[k], s: p.steps[V.pos[k]] }; };
  const guideOf = r => (r && r.guide) || {};
  function tabs(active, wide) {
    return '<div class="at tabs' + (wide ? ' wide' : '') + '">' + [['steps', 'Steps'], ['ingredients', 'Ingredients'], ['guide', 'Full Guide']].map(t => '<button class="tab' + (t[0] === active ? ' on' : '') + '" data-a="tab:' + t[0] + '">' + t[1] + '</button>').join('') + '</div>';
  }
  function miseCard(p) {
    if (!p) return '';
    const has = p.mise || p.overview || p.ovenNote;
    if (!has) return '';
    const open = V.miseOpen !== false;
    return '<div class="at mise' + (open ? ' open' : '') + (V.tab && V.tab !== 'steps' ? ' wide' : '') + '"><button class="misebtn" data-a="mise"><span>' + (p.mise ? 'Mise en place' : 'Part notes') + '</span><span class="g">' + (open ? 'Hide' : 'Show') + '</span></button>'
      + (open ? '<div class="misebody">'
        + (p.mise ? '<p>' + rich(p.mise) + '</p>' : (p.overview ? '<p class="ov">' + rich(p.overview) + '</p>' : ''))
        + (p.ovenNote ? '<p class="ovenote">' + rich(p.ovenNote) + '</p>' : '')
        + '</div>' : '') + '</div>';
  }
  function blockHtml(b) {
    if (!b) return '';
    if (b.type === 'p') return '<p class="gp">' + rich(b.text) + '</p>';
    if (b.type === 'list') return '<div class="gcard">' + (b.items || []).map(x => '<p>' + rich(x) + '</p>').join('') + '</div>';
    if (b.type === 'steps') return '<ol class="gsteps">' + (b.items || []).map(x => '<li>' + rich(x) + '</li>').join('') + '</ol>';
    if (b.type === 'table') {
      const heads = b.headers || [];
      const hideHead = heads.length === 2 && /^at a glance$/i.test(heads[0] || '') && !(heads[1] || '').trim();
      return '<div class="gtable">' + (hideHead ? '' : '<div class="grow head">' + heads.map(h => '<span>' + esc(h) + '</span>').join('') + '</div>')
        + (b.rows || []).map(row => '<div class="grow">' + row.map((c, i) => '<span' + (i === 0 ? ' class="k"' : '') + '>' + rich(c) + '</span>').join('') + '</div>').join('')
        + '</div>';
    }
    return '';
  }
  function ingredientsView() {
    const c = cur(); let g = null;
    const checked = ((M.checks || {})[c.r.id + '.' + c.pi] || []);
    return '<div class="at side plain"></div>' + banners()
      + '<div class="at bar-top wide">' + key(I.back, '', 'tab:steps', 's') + '<button class="ttl" ' + (c.r.parts.length > 1 ? 'data-a="sheet:parts"' : 'disabled') + '><span class="d">' + esc(c.r.short || c.r.title) + '</span><span class="p">Ingredients</span></button>' + heartBtn(c.r.id, (M.favorites || []).indexOf(c.r.id) >= 0) + '</div>'
      + tabs('ingredients', true)
      + miseCard(c.p)
      + '<div class="at inglist"><div class="scaler">' + SCALES.map(s => '<button class="chip' + (+s[0] === +V.scale ? ' on' : '') + '" data-a="scale:' + s[0] + '">' + s[1] + '</button>').join('')
      + '<button class="chip" data-a="resetchecks">Reset</button></div>'
      + c.p.ingredients.map((x, i) => { const h = x.group !== g && x.group && !/^ingredients/i.test(x.group) ? '<p class="grp">' + esc(x.group) + '</p>' : ''; g = x.group; const on = checked.indexOf(i) >= 0; return h + '<button class="row check' + (on ? ' on' : '') + '" data-a="check:' + i + '"><span class="k">' + esc(scaleQty(x.qty, +V.scale || 1)) + '</span><span>' + esc(x.name) + '</span></button>'; }).join('')
      + '</div>' + SAFETY();
  }
  function guideView() {
    const r = rec(V.recipe), g = guideOf(r);
    const sections = g.sections || [];
    const body = sections.map(sec => '<section class="gsec" id="g-' + esc(sec.id) + '" data-jump="' + esc(sec.jump || 'overview') + '"><h2>' + esc(sec.title) + '</h2>' + (sec.blocks || []).map(blockHtml).join('') + '</section>').join('');
    return banners()
      + '<div class="at bar-top wide">' + key(I.back, '', 'tab:steps', 's') + '<span class="libttl">' + esc(r.short || r.title) + '</span></div>'
      + tabs('guide', true)
      + '<div class="at jumps">' + JUMPS.map(j => '<button class="chip" data-a="jump:' + j[0] + '">' + j[1] + '</button>').join('') + '<button class="chip" data-a="sheet:temps">Temps</button></div>'
      + '<div class="at guide"><div class="list">' + (g.headline ? '<p class="gp lead">' + rich(g.headline) + '</p>' : '') + (body || '<p class="gp">No guide details listed.</p>') + '</div></div>'
      + SAFETY();
  }

  function reader() {
    const tab = V.tab || 'steps';
    if (tab === 'ingredients') return ingredientsView();
    if (tab === 'guide') return guideView();
    const { r, pi, p, i, s } = cur(), g = place(p, i), last = i === p.steps.length - 1, more = pi < r.parts.length - 1, T = M.timers || [];
    const hint = convHint(s, M.convAuto), st = (s.timers || [])[0];
    const mins = st && st.min / 60, big = st && (mins >= 60 ? +(mins / 60).toFixed(1) : +mins.toFixed(1)), unit = mins >= 60 ? 'hr' : 'min';
    const stage = s.note ? 'Good to know' : (g.stage || 'Method').replace(/\s*\([^)]*\)$/, '');
    const favOn = (M.favorites || []).indexOf(r.id) >= 0;
    const miseOpen = V.miseOpen !== false && (p.mise || p.overview || p.ovenNote);
    return '<div class="at side ' + (r.photo ? '' : 'plain') + '" style="' + photo(r.photo, 'side') + '"></div>'
      + banners()
      + '<div class="at bar-top">' + key(I.back, '', 'home', 's') + '<button class="ttl" ' + (r.parts.length > 1 ? 'data-a="sheet:parts"' : 'disabled') + '><span class="d" data-shrink="32,24">' + esc(r.short || r.title) + '</span>' + (r.parts.length > 1 ? '<span class="p">' + esc(p.short || p.name) + ', part ' + (pi + 1) + ' of ' + r.parts.length + '</span>' : '') + '</button>'
      + heartBtn(r.id, favOn) + '</div>'
      + tabs('steps')
      + miseCard(p)
      + '<div class="at stage' + (miseOpen ? ' low' : '') + '"><span>' + esc(stage) + '</span>' + (s.note ? '' : '<b class="n">' + g.at + ' of ' + g.n + (s.cont ? ', continued' : '') + '</b>') + '</div>'
      + '<div class="at step ' + (s.note ? 'aside' : '') + (T.length > 2 ? ' short' : '') + (miseOpen ? ' miseon' : '') + '"><p data-fit>' + (s.lead ? '<b class="lead">' + esc(s.lead) + '.</b> ' : '') + rich(s.text) + '</p>' + hint + '</div>'
      + '<div class="at tray' + (T.length > 2 ? ' many' : '') + '">' + T.map(timer).join('') + (st ? key('' + big, unit, 'start', 'hot') + (T.length ? '' : '<span class="lbl">Start ' + big + ' ' + unit + '</span>') : T.length > 1 ? '' : [5, 10, 20].map(m => key('' + m, 'min', 'quick:' + m, 's')).join('')) + '</div>'
      + dial(last ? (more ? 'Next<br>part' : 'Done') : 'Next', last ? (more ? 'part:' + (pi + 1) : 'home') : 'next', g.n, g.at - 1, 'at')
      + '<button class="at key prev" data-a="prev" ' + (i ? '' : 'disabled') + ' aria-label="Previous step">' + I.back + '</button>' + SAFETY();
  }

  function sheet() {
    const [k, a] = V.sheet.split(':'); let t = '', b = '';
    if (k === 'parts') { const r = rec(V.recipe); t = r.short || r.title; b = r.parts.map((p, i) => '<button class="row ' + (i === (V.part[r.id] || 0) ? 'now' : '') + '" data-a="part:' + i + '"><span class="f">' + esc(p.short || p.name) + '</span><span class="g">' + p.steps.filter(x => !x.note && !x.cont).length + ' steps</span></button>').join(''); }
    if (k === 'ingredients') {
      const c = cur(); let g = null; t = 'Ingredients';
      const checked = ((M.checks || {})[c.r.id + '.' + c.pi] || []);
      b = '<div class="scaler">' + SCALES.map(s => '<button class="chip' + (+s[0] === +V.scale ? ' on' : '') + '" data-a="scale:' + s[0] + '">' + s[1] + '</button>').join('')
        + '<button class="chip" data-a="resetchecks">Reset</button></div>'
        + c.p.ingredients.map((x, i) => { const h = x.group !== g && x.group && !/^ingredients/i.test(x.group) ? '<p class="grp">' + esc(x.group) + '</p>' : ''; g = x.group; const on = checked.indexOf(i) >= 0; return h + '<button class="row check' + (on ? ' on' : '') + '" data-a="check:' + i + '"><span class="k">' + esc(scaleQty(x.qty, +V.scale || 1)) + '</span><span>' + esc(x.name) + '</span></button>'; }).join('');
    }
    if (k === 'shop') {
      t = 'Shopping list';
      const items = ((M.todo || {}).items) || [];
      const st = (M.todo || {}).status;
      if (st === 'unavailable' || st === 'missing') b = '<div class="row q">Shopping list unavailable</div>';
      else if (st === 'stale') b = '<div class="row q">Shopping list stale</div>';
      else if (!items.length) b = '<div class="row q">Shopping list empty</div>';
      else b = items.map(x => '<div class="row"><span>' + esc(x.summary) + '</span></div>').join('');
    }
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
    const glist = el.querySelector('.guide .list');
    if (glist) V.guideScroll = glist.scrollTop;
    const ilist = el.querySelector('.inglist');
    if (ilist) V.ingScroll = ilist.scrollTop;
    markFinished();
    if (V.view === 'recipe' && !rec(V.recipe)) { V.view = 'home'; V.sheet = null; }
    const liveAlarm = (M.timers || []).filter(t => (t.finished_at || t.end <= now()) && !t._quiet)[0] || null;
    if (liveAlarm && (!alarm || alarm.id !== liveAlarm.id)) alarmAt = performance.now();
    alarm = liveAlarm;
    let h;
    if (alarm) h = up(alarm);
    else if (V.view === 'night') h = '<button class="at night" data-a="home"><span class="c n" data-clock>' + hm(new Date(now())) + '</span><span class="m">' + esc(M.tomorrow || '') + '</span></button>';
    else h = (V.view === 'recipe' ? reader() : V.view === 'library' ? library() : home()) + (V.sheet ? sheet() : '');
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
    const GL = el.querySelector('.guide .list');
    if (GL) {
      if (V.jump) {
        const prefer = { oven: /oven settings|salt calculator|oven configuration/i, safety: /safety/i, timeline: /timeline|calendar|countdown/i, contingency: /contingency|plating/i };
        const nodes = Array.from(el.querySelectorAll('.gsec[data-jump="' + V.jump + '"]'));
        const rule = prefer[V.jump];
        const node = (rule && nodes.filter(n => rule.test((n.querySelector('h2') || {}).textContent || ''))[0]) || nodes[0];
        if (node) GL.scrollTop = Math.max(0, node.offsetTop - 8);
        V.jump = null;
      } else GL.scrollTop = V.guideScroll || 0;
    }
    const IL = el.querySelector('.inglist');
    if (IL) IL.scrollTop = V.ingScroll || 0;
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
    open(id) { const rt = route(id), r = rec(id); if (!r) return; V.recipe = r.id; if (rt.part) V.part[r.id] = rt.part; V.view = 'recipe'; V.sheet = null; V.tab = 'steps'; V.guideScroll = 0; V.ingScroll = 0; tell('recipe.open', { recipe: id }); },
    home() { V.view = 'home'; V.sheet = null; tell('home'); },
    library() { V.view = 'library'; V.sheet = null; },
    refresh() { M.recipeSync = Object.assign({}, M.recipeSync, { syncing: true }); tell('recipes.refresh'); },
    filter(name) { V.filter = name; V.view = 'library'; },
    fav(id) {
      const ids = M.favorites || [];
      M.favorites = ids.indexOf(id) >= 0 ? ids.filter(x => x !== id) : ids.concat([id]);
      tell('favorite.toggle', { recipe: id });
    },
    scale(n) { V.scale = +n || 1; V.tab = 'ingredients'; V.sheet = null; },
    check(i) {
      const c = cur(); const key = c.r.id + '.' + c.pi;
      M.checks = M.checks || {};
      const curc = (M.checks[key] || []).slice();
      const n = +i;
      M.checks[key] = curc.indexOf(n) >= 0 ? curc.filter(x => x !== n) : curc.concat([n]);
      tell('checks.toggle', { recipe: c.r.id, part: c.pi, index: n });
    },
    resetchecks() {
      const c = cur();
      M.checks = M.checks || {};
      delete M.checks[c.r.id + '.' + c.pi];
      tell('checks.reset', { recipe: c.r.id, part: c.pi });
    },
    close() { V.sheet = null; notice = ''; },
    sheet(k) { if (k === 'ingredients') { V.tab = 'ingredients'; V.sheet = null; V.ingScroll = 0; return; } V.sheet = k; sheetScroll = 0; },
    tab(name) { V.tab = name || 'steps'; V.sheet = null; if (name === 'guide') V.guideScroll = V.guideScroll || 0; },
    mise() { V.miseOpen = V.miseOpen === false; },
    jump(name) { V.tab = 'guide'; V.jump = name; V.sheet = null; },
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
    if (f === 'filter') { act.filter(a.join(':')); render(); return; }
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
