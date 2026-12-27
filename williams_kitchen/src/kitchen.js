/* Williams Kitchen renderer. No dependencies, no build step.
   const ui = Kitchen.mount(element, model, { onAction(name, detail) {} });  ui.update({ oven, weather, ... });
   The model is described in README.md. The clock uses serverNow + performance.now(), never the Hub clock. */
(function (root) {
'use strict';
const esc = s => String(s == null ? '' : s).replace(/[&<>"']/g, c => '&#' + c.charCodeAt(0) + ';');
const pad = n => (n < 10 ? '0' : '') + n;
const hm = d => ((d.getHours() % 12) || 12) + ':' + pad(d.getMinutes());
const iso = d => d.getFullYear() + '-' + pad(d.getMonth() + 1) + '-' + pad(d.getDate());
const I = {
  back: '<svg class="i" viewBox="0 0 24 24"><path d="M14.5 5.5L8 12l6.5 6.5"/></svg>',
  cloud: '<svg class="i" viewBox="0 0 24 24"><path d="M7 18.5a4 4 0 0 1-.4-8 5.5 5.5 0 0 1 10.6 1.2 3.4 3.4 0 0 1-.2 6.8z"/></svg>',
  music: '<svg class="i" viewBox="0 0 24 24"><circle cx="6" cy="18" r="3"/><circle cx="17" cy="16" r="3"/><path d="M9 18V6l11-2v12"/></svg>',
  sent: '<svg class="i" viewBox="0 0 24 24"><path d="M4 12l5 5L20 6"/></svg>',
  bulb: '<svg class="i" viewBox="0 0 24 24"><path d="M9.5 18h5M10.5 21h3M8.5 14.5a6 6 0 1 1 7 0c-.7.6-1 1.200-1 2h-5c0-.8-.3-1.400-1-2z"/></svg>',
  search: '<svg class="i" viewBox="0 0 24 24"><circle cx="11" cy="11" r="6.5"/><path d="M16 16l4 4"/></svg>',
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

/** Tick marks on a 270 degree arc. done = brass, here = long bone, rest = hairline. */
function scale(n, at, size, r, cls) {
  let s = ''; const c = size / 2;
  for (let i = 0; i < n; i++) {
    const a = (n === 1 ? 0 : -135 + 270 * i / (n - 1)) * Math.PI / 180, here = i === at, L = here ? 16 : 9;
    const x = Math.sin(a), y = -Math.cos(a);
    s += '<line x1="' + (c + x * r).toFixed(1) + '" y1="' + (c + y * r).toFixed(1) + '" x2="' + (c + x * (r + L)).toFixed(1) + '" y2="' + (c + y * (r + L)).toFixed(1) + '" style="stroke:' + (cls ? 'currentColor' : here ? 'var(--color-on-surface)' : i < at ? 'var(--color-tick-done)' : 'var(--color-tick-rest)') + '" stroke-width="' + (here ? 4 : 2.5) + '" stroke-linecap="round"/>';
  }
  return '<svg class="scale ' + (cls || '') + '" viewBox="0 0 ' + size + ' ' + size + '" aria-hidden="true">' + s + '</svg>';
}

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

/* LG ProBake shows the entered temperature but runs 25°F lower. The hint names both numbers,
   starting from the chamber temperature the step calls for. */
function convHint(step, convAuto) {
  if (!step || step.note) return '';
  const text = step.text || '';
  if (/air fry/i.test(text)) return '';
  if (/no convection|does not use convection|not affected by .{0,40}convection|convection auto-conversion/i.test(text) && !/preheat|bake at|roast/i.test(text)) return '';
  if (/no convection needed|does not use convection auto-conversion|not affected by ProBake convection/i.test(text)) return '';
  if (!/convection/i.test(text)) return '';
  const actual = /(\d{3})°F actual|(?:actual(?: chamber temperature of)?|effective) (\d{3})°F/i.exec(text);
  const m = actual || /(\d{3})°F/.exec(text);
  if (!m) return '';
  const t = +(m[1] || m[2]);
  if (convAuto === false) return '<p class="hint">Auto conversion is off: enter ' + t + '°F</p>';
  return '<p class="hint">With auto conversion on, enter ' + (t + 25) + '°F to run ' + t + '°F</p>';
}

/* Recipe text may arrive from a synced file: drop markdown marks before it is shown. */
const clean = t => String(t == null ? '' : t).replace(/\*\*|__|`/g, '').replace(/^\s*(?:#{1,6}|>)\s*/, '').replace(/^\s*\|?[\s:|-]*-{3}[\s:|-]*\|?\s*$/gm, '').replace(/^\s*\||\|\s*$/gm, '').replace(/\s*\|\s*/g, ' · ').trim();
const prose = t => rich(clean(t));
const sentences = t => clean(t).replace(/^Oven configuration[.:]\s*/i, '').split(/(?<=\.)\s+(?=[A-Z])|(?<=;)\s+/).filter(Boolean);
const labelled = t => { const m = /^([^:.]{3,60}):\s+(.+)$/.exec(t); return m ? '<b class="lab">' + esc(m[1]) + '</b><span>' + rich(m[2].replace(/(?<!min|hr)\.$/, '')) + '</span>' : '<span>' + rich(t) + '</span>'; };
const PART_PILLS = 6;
const TABS = [['overview', 'Overview'], ['mise', 'Mise en place'], ['ingredients', 'Ingredients'], ['steps', 'Steps'], ['guide', 'Full Guide'], ['safety', 'Safety &amp; Temps']];

function mount(el, model, opt) {
  opt = opt || {};
  const M = Object.assign({ meals: [], recipes: [], photos: 'img/', convAuto: true }, model);
  const V = { view: 'home', recipe: null, part: {}, pos: {}, sheet: null, filter: 'All', query: '', search: false, scale: 1, tab: 'steps', guideScroll: 0, scroll: {}, section: null, toPart: false };
  const clock = { server: typeof M.serverNow === 'number' ? M.serverNow : null, perf: performance.now() };
  const now = () => clock.server != null ? clock.server + (performance.now() - clock.perf) : performance.now();
  const route = id => (M.routes && M.routes[id]) || { recipe: id, part: 0 };
  const rec = id => { const rid = route(id).recipe; return (M.recipes || []).filter(r => r.id === rid)[0]; };
  const tell = (name, d, cb) => opt.onAction && opt.onAction(name, d || {}, cb);
  let lastMin = '', finger = false, deferred = null;
  el.classList.add('kitchen', 'app');

  const photo = (name, kind) => name ? 'background-image:url(' + (M.photoUrl ? M.photoUrl(name, kind) : M.photos + name + '-' + kind + '.webp') + ')' : '';
  const btn = (action, inner, cls, extra) => '<button class="' + (cls || 'pill') + '" data-a="' + action + '"' + (extra || '') + '>' + inner + '</button>';
  const UNTIL = { Breakfast: 10, Lunch: 14, Dinner: 20.5 };
  const synced = () => (M.recipeSync || {}).source === 'synced';

  function syncClock(m) {
    if (m && typeof m.serverNow === 'number') {
      clock.server = m.serverNow;
      clock.perf = performance.now();
    }
  }
  const alerts = () => M.stale ? '<p class="alert">Connection lost at ' + esc(M.stale) + '.</p>' : M.haStale ? '<p class="alert">Home Assistant disconnected. Oven reading may be stale.</p>' : '';
  const screen = (cls, head, body) => '<div class="screen ' + cls + '"><header class="head">' + head + '</header>' + alerts() + body + '</div>';
  function heartBtn(id, on) {
    return btn('fav:' + id, I.heart, 'icon heartbtn' + (on ? ' on' : ''), ' aria-label="Favorite" aria-pressed="' + !!on + '"');
  }
  const backBtn = (action, label) => btn(action, I.back, 'icon', ' aria-label="' + label + '"');

  /* Last-synced time, "Bundled", or an honest error. */
  function syncText() {
    const s = M.recipeSync || {};
    let when = '';
    if (s.source === 'synced' && s.lastSync) {
      const d = new Date(s.lastSync);
      when = (iso(d) === iso(new Date(now())) ? '' : d.toLocaleDateString('en-US', { month: 'short', day: 'numeric' }) + ', ') + hm(d) + (d.getHours() < 12 ? ' AM' : ' PM');
    }
    return { base: s.source === 'synced' ? (when ? 'Synced ' + when : 'Synced recipes') : 'Bundled', error: s.error, busy: s.syncing };
  }

  /* ---- Home ---- */
  function weatherLine() {
    const w = M.weather || {};
    const st = w.status || (w.temp != null ? 'ok' : 'missing');
    if (w.temp == null || st === 'unavailable' || st === 'missing' || st === 'unknown') return '<p class="sky">Weather unavailable</p>';
    const hl = (w.high != null || w.low != null) ? ' · H ' + (w.high != null ? w.high : '–') + '° L ' + (w.low != null ? w.low : '–') + '°' : '';
    return '<p class="sky"><b class="n">' + w.temp + '°</b> ' + esc(w.text || '') + '<span class="n">' + hl + '</span>' + (st === 'stale' ? ' <em>Stale</em>' : '') + '</p>';
  }
  /* The oven appears only when there is something to say. */
  function ovenState() {
    const o = M.oven;
    if (o && o.status === 'unavailable') return ['warn', 'Oven unavailable'];
    if (o && o.status === 'stale') return ['warn', 'Oven disconnected'];
    if (o && o.status !== 'off' && o.set) return ['hot', o.set + '°F · ' + (o.mode || 'Oven')];
    return null;
  }
  function laundryText(kind) {
    const x = M[kind] || {};
    const label = kind === 'washer' ? 'Washer' : 'Dryer';
    const st = x.status || 'missing';
    let state = x.state || (label + ' unavailable');
    if (st === 'unavailable' || st === 'missing') state = label + ' unavailable';
    if (st === 'unknown') state = label + ' unknown';
    if (st === 'stale') state = label + ' stale';
    const detail = (st === 'running' || st === 'done') && x.detail ? ' · ' + x.detail : '';
    let line = label + ' ' + state.replace(new RegExp('^' + label + ' '), '').toLowerCase() + detail;
    /* A finish time replaces "running" and the percent, so the line fits the Hub column. */
    if (st === 'running' && x.finish) line = label + ' · Done ' + x.finish;
    return '<span class="laundry ' + st + '">' + esc(line) + '</span>';
  }
  function shopText() {
    const t = M.todo || {};
    const st = t.status || 'missing';
    if (st === 'ok') return t.count + (t.count === 1 ? ' item' : ' items');
    if (st === 'empty') return 'List empty';
    if (st === 'stale') return 'List stale';
    if (st === 'preview') return 'No list';
    return 'List unavailable';
  }
  let pauseState = '';
  function homeControls() {
    const light = M.lights && M.lights.show ? btn('lights', I.bulb, 'icon' + (M.lights.on ? ' on' : ''), ' aria-label="Kitchen light"') : '';
    if (!M.display || !M.display.show) return light;
    const label = pauseState || 'Pause display for music';
    const icon = pauseState === 'Pause requested' ? I.sent : pauseState === 'Pause failed' ? I.close : pauseState ? '…' : I.music;
    return '<div class="home-controls" aria-live="polite">' + light
      + btn('pauseDisplay', icon, 'icon' + (pauseState ? ' on' : ''), ' aria-label="' + label + '" title="' + label + '"' + (pauseState ? ' disabled' : '')) + '</div>';
  }

  function home() {
    const d = new Date(now()), h = d.getHours() + d.getMinutes() / 60;
    const meals = M.meals || [];
    const next = meals.filter(m => h < UNTIL[m.slot])[0] || meals[meals.length - 1], rest = meals.filter(m => m !== next).slice(0, 2);
    const act = m => m.recipe ? 'data-a="cook:' + m.recipe + '"' : 'disabled';
    const slot = m => esc(m.slot) + (m.time ? ' · ' + esc(m.time) : '');
    const s = syncText(), favs = (M.favorites || []).map(rec).filter(Boolean).length, cal = M.calendar || {}, oven = ovenState(), prep = (M.prep || []).length;
    const head = '<time class="clock n" data-clock>' + hm(d) + '</time><div class="today"><p class="date">' + d.toLocaleDateString('en-US', { weekday: 'long', month: 'long', day: 'numeric' }) + '</p>' + weatherLine() + '</div>'
      + btn('refresh', '<span class="' + (s.error ? 'warn' : '') + '">' + (s.busy ? 'Refreshing…' : s.error ? 'Sync error' : esc(s.base)) + '</span><b>↻ Refresh</b>', 'sync')
      + homeControls();
    const hero = next
      ? '<button class="hero" ' + act(next) + ' style="' + photo(next.photo, 'hero') + '"><span class="slot">' + slot(next) + '</span><span class="dish" data-hero>' + esc(next.title) + '</span>' + (next.recipe ? '<span class="go">Start cooking</span>' : '') + '</button>'
      : '<div class="hero empty"><span class="slot">Today</span><span class="dish">No menu for today</span></div>';
    const others = rest.length ? '<div class="others">' + rest.map(m => '<button class="meal" ' + act(m) + '><span class="slot">' + slot(m) + '</span><span class="dish two">' + esc(m.title) + '</span></button>').join('') + '</div>' : '';
    const row = (label, value, action, cls) => {
      const inner = '<span class="h">' + label + '</span><span class="v ' + (cls || '') + '">' + value + '</span>';
      return action ? btn(action, inner, 'row go-row') : '<div class="row">' + inner + '</div>';
    };
    const menu = cal.status === 'unavailable' || cal.status === 'stale' ? '<span class="two q">Calendar unavailable</span>' : M.event ? '<span class="two">' + esc(M.event) + '</span>' : '<span class="q">No menu event</span>';
    const lowCount = lowItems().length;
    const list = row('Menu', menu)
      + (oven ? row('Oven', esc(oven[1]), null, oven[0]) : '')
      + row('Recipes', 'All ' + (M.recipes || []).length, 'library')
      + row('Favorites', favs ? favs + ' saved' : 'None yet', 'filter:Favorites')
      + row('Shopping', esc(shopText()), 'sheet:shop')
      + row('Pantry', lowCount ? lowCount + ' low' : 'Tap to log', 'sheet:pantry', 'n')
      + (prep ? row(M.tonight ? 'Tonight' : 'Prep', prep + (prep === 1 ? ' task' : ' tasks'), 'sheet:prep') : '')
      + row('Laundry', laundryText('washer') + laundryText('dryer'));
    return screen('home', head, '<main class="bento" data-keep="home"><section class="left">' + hero + others + '</section><section class="essentials">' + list + '</section></main>');
  }

  const keyboard = () => '<nav class="keys">' + 'abcdefghijklmnopqrstuvwxyz'.split('').map(k => btn('type:' + k, k.toUpperCase(), 'kbd')).join('') + btn('type:space', 'Space', 'kbd wide') + btn('type:back', '⌫', 'kbd wide', ' aria-label="Delete"') + '</nav>';

  /* ---- Library ---- */
  function library() {
    const fav = {}; (M.favorites || []).forEach(id => { fav[id] = 1; });
    const filter = V.filter || 'All', q = V.search ? V.query.trim().toLowerCase() : '';
    const list = (M.recipes || []).filter(r => V.search
      ? (r.title + ' ' + (r.short || '') + ' ' + catsOf(r).join(' ')).toLowerCase().indexOf(q) >= 0
      : filter === 'All' ? true : filter === 'Favorites' ? !!fav[r.id] : catsOf(r).indexOf(filter) >= 0);
    const s = syncText();
    const head = backBtn('home', 'Back') + '<h1>Recipes</h1>'
      + '<p class="syncline">' + (s.busy ? 'Refreshing…' : s.error ? '<em>Sync error</em> ' + esc(s.base) + ' · ' + esc(s.error) : esc(s.base)) + '</p>' + btn('refresh', '↻ Refresh', 'quiet-btn');

    const tools = V.search
      ? '<div class="searchbar"><p class="query">' + (V.query ? esc(V.query) : '<em>Type a recipe name</em>') + '</p><b class="n">' + list.length + ' found</b>' + btn('type:clear', 'Clear') + btn('search', 'Close search') + '</div>' + keyboard()
      : '<nav class="tabs">' + FILTERS.map(f => btn('filter:' + f, f, 'tab' + (f === filter ? ' on' : ''))).join('') + btn('search', I.search + 'Search', 'tab') + '</nav>';
    const body = tools
      + '<main class="scroll cards" data-keep="lib.' + esc(V.search ? 'q.' + q : filter) + '">' + (list.length ? list.map(r => '<div class="card">' + btn('open:' + r.id, '<span class="dish two">' + esc(r.short || r.title) + '</span><span class="slot">' + esc(catsOf(r).join(' · ')) + '</span>', 'cardmain') + heartBtn(r.id, !!fav[r.id]) + '</div>').join('') : '<p class="empty-note">' + (V.search ? 'No recipe matches.' : filter === 'Favorites' ? 'Tap ♥ on a recipe to keep it here.' : 'No recipes in this filter.') + '</p>') + '</main>';
    return screen('library', head, body);
  }

  /* ---- Recipe ---- */
  function firstStep(p) {
    const today = iso(new Date(now()));
    for (let i = 0; i < p.steps.length; i++) if (!p.steps[i].day || p.steps[i].day >= today) return i;
    return 0;
  }
  const cur = () => { const r = rec(V.recipe), pi = Math.min(V.part[r.id] || 0, r.parts.length - 1), p = r.parts[pi], k = r.id + '.' + pi; V.part[r.id] = pi; if (V.pos[k] == null) V.pos[k] = firstStep(p); else V.pos[k] = Math.min(V.pos[k], p.steps.length - 1); return { r, pi, p, k, i: V.pos[k], s: p.steps[V.pos[k]] }; };
  const realSteps = p => p.steps.filter(x => !x.note && !x.cont).length;

  function cook(tab, body, withParts) {
    const c = cur(), r = c.r;
    const head = backBtn('home', 'Home') + '<div class="title"><h1 data-shrink="28,18">' + esc(r.short || r.title) + '</h1>' + (withParts && r.parts.length > 1 ? '<p class="two">' + esc(c.p.short || c.p.name) + '</p>' : '') + '</div>'
      + heartBtn(r.id, (M.favorites || []).indexOf(r.id) >= 0);
    const tabs = '<nav class="tabs">' + TABS.map(t => btn('tab:' + t[0], t[1], 'tab' + (t[0] === tab ? ' on' : ''))).join('') + '</nav>';
    return screen('cook ' + tab, head, tabs + (withParts ? partPills(r, c.pi) : '') + body);
  }
  /* One pill per part. Long synced recipes show a window of parts plus the full list. */
  function partPills(r, pi) {
    const n = r.parts.length;
    if (n < 2) return '';
    const over = n > PART_PILLS, from = over ? Math.max(0, Math.min(pi - 2, n - PART_PILLS + 1)) : 0;
    const shown = r.parts.slice(from, over ? from + PART_PILLS - 1 : n);
    return '<nav class="parts">' + shown.map((p, j) => btn('part:' + (from + j), '<span class="two">' + esc(p.short || p.name) + '</span>', 'part' + (from + j === pi ? ' on' : ''))).join('') + (over ? btn('sheet:parts', '<span>All ' + n + ' parts</span>', 'part') : '') + '</nav>';
  }

  function stepsView() {
    const { r, pi, p, i, s } = cur(), last = i === p.steps.length - 1, more = pi < r.parts.length - 1;
    const real = realSteps(p), at = p.steps.slice(0, i + 1).filter(x => !x.note && !x.cont).length;
    const count = s.note ? 'Good to know' : 'Step ' + Math.max(1, at) + ' of ' + real + (s.cont ? ', continued' : '');
    const body = '<div class="progress"><p><b class="n">' + count + '</b><span class="two">' + esc(clean(s.stage || 'Method')) + '</span></p><i><u style="width:' + (100 * (i + 1) / p.steps.length).toFixed(1) + '%"></u></i></div>'
      + '<main class="step' + (s.note ? ' aside' : '') + '" data-keep="step.' + r.id + '.' + pi + '.' + i + '"><p class="text">' + (s.lead ? '<b class="lead">' + esc(clean(s.lead)) + '.</b> ' : '') + prose(s.text) + '</p>' + convHint(s, M.convAuto) + '</main>'
      + '<div class="actions">' + btn('prev', I.back + '<span>Previous</span>', 'nav prev', i ? '' : ' disabled')
      + btn(last ? (more ? 'part:' + (pi + 1) : 'home') : 'next', last ? (more ? 'Next part' : 'Done') : 'Next', 'nav next') + '</div>';
    return cook('steps', body, true);
  }

  function ingredientsView() {
    const c = cur(); let g = null;
    const checked = ((M.checks || {})[c.r.id + '.' + c.pi] || []);
    const rows = c.p.ingredients.map((x, i) => {
      const h = x.group !== g && x.group && !/^ingredients$/i.test(x.group) ? '<h3>' + esc(clean(x.group)) + '</h3>' : ''; g = x.group;
      const on = checked.indexOf(i) >= 0;
      return h + btn('check:' + i, '<i></i><span><b class="k">' + esc(scaleQty(x.qty, +V.scale || 1)) + '</b> ' + esc(clean(x.name)) + '</span>', 'check' + (on ? ' on' : ''), ' aria-pressed="' + on + '"');
    }).join('');
    const body = '<main class="scroll inglist" data-keep="ing.' + c.k + '"><div class="scaler">' + SCALES.map(s => btn('scale:' + s[0], s[1], 'pill' + (+s[0] === +V.scale ? ' on' : ''))).join('') + btn('resetchecks', 'Reset') + '</div>'
      + (rows || '<p class="empty-note">No ingredients for this part.</p>') + '</main>';
    return cook('ingredients', body, true);
  }

  function miseView() {
    const c = cur(), p = c.p;
    let h = p.overview ? '<p class="gp lead">' + prose(p.overview) + '</p>' : '';
    if (p.mise) {
      const items = clean(p.mise).split(' · ');
      h += '<h3>Mise en place</h3>' + (items.length > 1 ? '<ul class="plain">' + items.map(x => '<li>' + rich(x) + '</li>').join('') + '</ul>' : '<p class="gp">' + rich(items[0]) + '</p>');
    }
    if (p.ovenNote) h += '<h3>Oven setup</h3><ul class="facts">' + sentences(p.ovenNote).map(x => '<li>' + labelled(x) + '</li>').join('') + '</ul>';
    return cook('mise', '<main class="scroll reading" data-keep="mise.' + c.k + '">' + (h || '<p class="gp">No setup listed for this part.</p>') + '</main>', true);
  }

  /* The guide heading that shares the most words with a part's name. */
  const words = t => clean(t).toLowerCase().match(/[a-z0-9]+/g) || [];
  function partSection(titles, part) {
    let best = -1, score = 0;
    [part.name, part.short || ''].forEach(name => {
      const want = words(name);
      titles.forEach((t, i) => { const have = words(t), s = want.length ? want.filter(w => have.indexOf(w) >= 0).length / want.length : 0; if (s > score) { score = s; best = i; } });
    });
    return score >= 0.5 ? best : -1;
  }
  function blockHtml(b) {
    if (!b) return '';
    if (b.type === 'p') return /^\s*#/.test(b.text) ? '<h3>' + prose(b.text) + '</h3>' : '<p class="gp">' + prose(b.text) + '</p>';
    if (b.type === 'list') return '<ul class="glist">' + (b.items || []).map(x => '<li>' + prose(x) + '</li>').join('') + '</ul>';
    if (b.type === 'steps') return '<ol class="glist">' + (b.items || []).map(x => '<li>' + prose(x) + '</li>').join('') + '</ol>';
    if (b.type === 'table') {
      const heads = b.headers || [];
      const hideHead = heads.length === 2 && /^at a glance$/i.test(heads[0] || '') && !(heads[1] || '').trim();
      return '<table class="gtable">' + (hideHead ? '' : '<tr>' + heads.map(h => '<th>' + esc(clean(h)) + '</th>').join('') + '</tr>')
        + (b.rows || []).map(row => '<tr>' + row.map(c => '<td>' + prose(c) + '</td>').join('') + '</tr>').join('') + '</table>';
    }
    return '';
  }
  /* Guide prose is shown once: a paragraph repeating the headline is not printed again. */
  const sectionHtml = (sec, said) => '<section class="gsec"><h2>' + esc(clean(sec.title)) + '</h2>' + (sec.blocks || []).filter(b => !(b.type === 'p' && clean(b.text) === said)).map(blockHtml).join('') + '</section>';

  function overviewView() {
    const c = cur(), r = c.r, g = r.guide || {}, said = g.headline ? clean(g.headline) : null;
    const top = (g.sections || []).filter(s => s.id === 'at-a-glance' || s.id === 'overview');
    const all = JSON.stringify(g.sections || []);
    const h = '<h2 class="full">' + esc(r.title) + '</h2>' + (g.headline ? '<p class="gp lead">' + prose(g.headline) + '</p>' : '')
      + (g.intro && all.indexOf(JSON.stringify(g.intro).slice(1, -1)) < 0 ? '<p class="gp">' + prose(g.intro) + '</p>' : '')
      + (r.parts.length > 1 ? '<h3>Parts</h3><div class="partlist">' + r.parts.map((p, i) => btn('start:' + i, '<span>' + esc(p.name) + '</span><em>' + realSteps(p) + ' steps ›</em>', 'choice')).join('') + '</div>' : '')
      + top.map(s => sectionHtml(s, said)).join('');
    return cook('overview', '<main class="scroll reading" data-keep="over.' + r.id + '">' + h + '</main>', false);
  }

  function guideView() {
    const r = rec(V.recipe), g = r.guide || {}, said = g.headline ? clean(g.headline) : null, secs = g.sections || [];
    const toc = '<nav class="toc" data-keep="toc.' + r.id + '">' + secs.map((s, i) => btn('sec:' + i, '<span>' + esc(clean(s.title)) + '</span>', 'toc-item' + (s.level > 2 ? ' sub' : ''))).join('') + '</nav>';
    const body = '<main class="scroll gbody">' + (g.headline ? '<p class="gp lead">' + prose(g.headline) + '</p>' : '') + (secs.map(s => sectionHtml(s, said)).join('') || '<p class="gp">No guide details listed.</p>') + '</main>';
    return cook('guide', '<div class="split">' + toc + body + '</div>', true);
  }

  function safetyView() {
    const c = cur(), r = c.r, g = r.guide || {}, said = g.headline ? clean(g.headline) : null;
    const fact = (k, v) => '<li><b class="lab">' + k + '</b><span>' + v + '</span></li>';
    const h = '<h2>Food safety</h2><ul class="facts">' + fact('Beef', '<b>≥145°F + 3 min</b> rest') + fact('Ground meat', '<b>≥160°F</b>') + fact('Poultry', '<b>≥165°F</b>')
      + fact('Oven conversion', M.convAuto === false ? 'Auto conversion is off: enter the <b>exact</b> temperature.' : 'LG auto conversion runs <b>−25°F</b>: enter 25°F above the chamber temperature on convection.')
      + fact('Shellfish', '<b class="ok">Shellfish-free</b> kitchen') + fact('Alcohol', '<b class="ok">Alcohol-free</b> kitchen') + '</ul>'
      + (synced() ? '<p class="gp warn">These recipes are synced. The add-on has not checked them for shellfish or alcohol.</p>' : '')
      + ((r.targets || []).length ? '<h3>This recipe</h3><ul class="facts">' + r.targets.map(x => fact(esc(clean(x.name)), prose(x.rule))).join('') + '</ul>' : '')
      + (g.ovenNote ? '<h3>Oven notes</h3>' + sentences(g.ovenNote).map(x => '<p class="gp">' + rich(x) + '</p>').join('') : '')
      + (g.sections || []).filter(s => s.jump === 'safety').map(s => sectionHtml(s, said)).join('');
    return cook('safety', '<main class="scroll reading" data-keep="safe.' + r.id + '">' + h + '</main>', false);
  }

  const VIEWS = { overview: overviewView, mise: miseView, ingredients: ingredientsView, steps: stepsView, guide: guideView, safety: safetyView };
  const reader = () => (VIEWS[V.tab] || stepsView)();

  // Replay unsent taps over live snapshots so a slower reply cannot undo a later tap.
  const lowEdits = [];

  const lowKey = name => name.toLowerCase();
  function lowItems() {
    let items = (M.runningLow || {}).items || [];
    for (const edit of lowEdits) {
      if (edit.action === 'clear') items = [];
      else {
        const matches = x => lowKey(x.name) === lowKey(edit.item.name);
        if (edit.action === 'remove') items = items.filter(x => !matches(x));
        else if (!items.some(matches)) items = items.concat(edit.item);
      }
    }
    return items;
  }
  function changeLow(action, item) {
    const edit = { action, item };
    lowEdits.push(edit);
    tell('running_low_' + action, Object.assign({}, item), (ok, reply) => {
      if (ok && !reply.model) M.runningLow.items = lowItems();
      lowEdits.splice(lowEdits.indexOf(edit), 1);
      render();
    });
  }

  function pantry() {
    const items = lowItems(), catalog = (M.runningLow || {}).catalog || {};
    const selected = new Set(items.map(x => lowKey(x.name)));
    const queue = items.map((x, i) => btn('removeLow:' + i, esc(x.name) + ' ×', 'pill chip',
      ' aria-label="Remove ' + esc(x.name) + '"')).join('');
    const groups = Object.keys(catalog).map((category, group) => {
      const chips = catalog[category].map((name, i) => {
        const on = selected.has(lowKey(name));
        return btn('low:' + group + ':' + i, esc(name), 'pill chip' + (on ? ' on' : ''),
          ' aria-pressed="' + on + '"');
      }).join('');
      return '<section><h2>' + esc(category) + '</h2><div class="chips">' + chips + '</div></section>';
    }).join('');
    return '<div class="chips pending">' + (queue ? queue + btn('clearLow', 'Clear all', 'quiet-btn q') : 'All stocked') + '</div>'
      + '<div class="pantry-groups">' + groups + '</div>' + btn('customLow', 'Something else…', 'pill custom-low');
  }

  function sheet() {
    const k = V.sheet; let t = '', b = '';
    const line = x => '<p class="line">' + x + '</p>';
    if (k === 'parts') { const r = rec(V.recipe); t = r.short || r.title; b = r.parts.map((p, i) => btn('part:' + i, '<span>' + esc(p.short || p.name) + '</span><em>' + realSteps(p) + ' steps</em>', 'choice' + (i === (V.part[r.id] || 0) ? ' on' : ''))).join(''); }
    if (k === 'pantry') { t = 'Running low'; b = pantry(); }
    if (k === 'custom') {
      const bar = '<div class="searchbar"><p class="query">' + (V.query ? esc(V.query) : '<em>Item name</em>') + '</p>'
        + btn('type:clear', 'Clear') + btn('addLow', 'Add', 'pill on', V.query.trim() ? '' : ' disabled') + '</div>';
      return screen('sheet', '<h1>Something else…</h1>' + btn('close', I.close, 'icon', ' aria-label="Cancel"'), bar + keyboard());
    }
    if (k === 'shop') {
      t = 'Shopping list';
      const items = ((M.todo || {}).items) || [];
      const st = (M.todo || {}).status;
      if (st === 'unavailable' || st === 'missing') b = line('Shopping list unavailable');
      else if (st === 'stale') b = line('Shopping list stale');
      else if (!items.length) b = line('Shopping list empty');
      else b = '<div class="cols">' + items.map(x => line(esc(x.summary))).join('') + '</div>';
    }
    if (k === 'prep') { t = 'Prep & thaw'; b = (M.prep || []).map(x => line(esc(clean(x)))).join(''); }
    if (!t) return '';
    return screen('sheet', '<h1 data-shrink="32,18">' + esc(t) + '</h1>' + btn('close', I.close, 'icon', ' aria-label="Close"'), '<main class="scroll reading" data-keep="sheet.' + esc(k) + '">' + (b || line('Nothing listed')) + '</main>');
  }

  /* Shrink a name until its box holds it; reading text is never resized. */
  const fits = x => x.scrollHeight <= x.clientHeight + 1 && x.scrollWidth <= x.clientWidth + 1;
  function fitText() {
    const C = el.querySelector('.cards');
    if (C) { const gap = parseFloat(getComputedStyle(C).rowGap) || 0, rows = Math.max(1, Math.floor((C.clientHeight + gap) / (84 + gap))); C.style.setProperty('--card-min', (C.clientHeight - gap * (rows - 1)) / rows + 'px'); }
    el.querySelectorAll('[data-shrink]').forEach(x => {
      const [a, b] = x.dataset.shrink.split(',').map(Number);
      for (let z = a; z >= b; z--) { x.style.fontSize = z + 'px'; if (fits(x)) break; }
    });
    const H = el.querySelector('[data-hero]');
    if (H) { H.style.fontSize = ''; for (let z = parseFloat(getComputedStyle(H).fontSize); z >= 24; z -= 2) { H.style.fontSize = z + 'px'; if (fits(H.parentNode)) break; } }
    /* A step longer than the screen (synced text) fades at the edge and scrolls. */
    const S = el.querySelector('.step');
    if (S) S.classList.toggle('more', !fits(S));
  }

  /* Rects are in screen pixels and scrollTop is not: undo the canvas scale. */
  const topIn = (G, n) => { const g = G.getBoundingClientRect(); return (n.getBoundingClientRect().top - g.top) * (G.offsetHeight / g.height || 1) + G.scrollTop; };
  /* Marks the contents entry for the section at the top of the guide. */
  function spy() {
    const G = el.querySelector('.gbody'), T = el.querySelector('.toc');
    if (!G || !T) return;
    let at = 0;
    G.querySelectorAll('.gsec').forEach((n, i) => { if (topIn(G, n) <= G.scrollTop + 24) at = i; });
    T.querySelectorAll('.toc-item').forEach((b, i) => b.classList.toggle('on', i === at));
    const b = T.children[at];
    if (b && (b.offsetTop < T.scrollTop || b.offsetTop + b.offsetHeight > T.scrollTop + T.clientHeight)) T.scrollTop = b.offsetTop;
  }

  function render() {
    if (finger) { deferred = true; return; }
    el.querySelectorAll('[data-keep]').forEach(x => { V.scroll[x.dataset.keep] = x.scrollTop; });
    const glist = el.querySelector('.gbody');
    if (glist) V.guideScroll = glist.scrollTop;
    if (V.view === 'recipe' && !rec(V.recipe)) { V.view = 'home'; V.sheet = null; }
    let h = '';
    if (V.view === 'night') h = '<button class="night" data-a="home"><span class="c n" data-clock>' + hm(new Date(now())) + '</span><span class="m">' + esc(M.tomorrow || '') + '</span></button>';
    else {
      if (V.sheet) h = sheet();
      if (!h) h = V.view === 'recipe' ? reader() : V.view === 'library' ? library() : home();
    }
    el.innerHTML = h;
    fitText();
    const query = el.querySelector('.query');
    if (query) query.scrollLeft = query.scrollWidth;
    el.querySelectorAll('[data-keep]').forEach(x => { x.scrollTop = V.scroll[x.dataset.keep] || 0; });
    const G = el.querySelector('.gbody');
    if (G) {
      const nodes = Array.from(G.querySelectorAll('.gsec'));
      let at = V.section;
      if (V.toPart) { const r = rec(V.recipe); at = partSection(nodes.map(n => n.querySelector('h2').textContent), r.parts[V.part[r.id] || 0]); }
      G.scrollTop = at != null && at >= 0 && nodes[at] ? topIn(G, nodes[at]) - 8 : V.guideScroll || 0;
      V.section = null; V.toPart = false;
      spy();
    }
    lastMin = hm(new Date(now()));
  }
  function tick() {
    const m = hm(new Date(now())); if (m !== lastMin) { lastMin = m; const c = el.querySelector('[data-clock]'); if (c) c.textContent = m; }
  }
  const move = d => { const c = cur(); V.pos[c.k] = Math.max(0, Math.min(c.p.steps.length - 1, c.i + d)); tell('recipe.step', { recipe: c.r.id, part: c.pi, step: V.pos[c.k] }); };
  function openRecipe(id, tab) {
    const rt = route(id), r = rec(id); if (!r) return;
    V.recipe = r.id; if (rt.part) V.part[r.id] = rt.part;
    V.view = 'recipe'; V.sheet = null; V.tab = tab; V.guideScroll = 0; V.scroll = {};
    tell('recipe.open', { recipe: id });
  }
  const act = {
    open(id) { openRecipe(id, 'overview'); },
    cook(id) { openRecipe(id, 'steps'); },
    home() { V.view = 'home'; V.sheet = null; tell('home'); },
    library() { V.view = 'library'; V.search = false; V.filter = 'All'; V.sheet = null; },
    refresh() { M.recipeSync = Object.assign({}, M.recipeSync, { syncing: true }); tell('recipes.refresh'); },
    filter(name) { V.filter = name; V.search = false; V.view = 'library'; },
    search() { V.search = !V.search; V.query = ''; },
    type(k) { V.query = k === 'clear' ? '' : k === 'back' ? V.query.slice(0, -1) : (V.query + (k === 'space' ? ' ' : k)).slice(0, 30); },
    low(group, index) {
      const catalog = M.runningLow.catalog, category = Object.keys(catalog)[group];
      const name = catalog[category][index];
      const match = lowItems().find(x => lowKey(x.name) === lowKey(name));
      changeLow(match ? 'remove' : 'add', match || { name, category });
    },
    removeLow(index) { changeLow('remove', lowItems()[index]); },
    clearLow() { changeLow('clear'); },
    customLow() { V.query = ''; V.sheet = 'custom'; },
    addLow() {
      const name = V.query.trim().replace(/ +/g, ' ');
      if (name) changeLow('add', { name: name[0].toUpperCase() + name.slice(1), category: 'Custom' });
      V.query = '';
      act.sheet('pantry');
    },
    fav(id) {
      const ids = M.favorites || [];
      M.favorites = ids.indexOf(id) >= 0 ? ids.filter(x => x !== id) : ids.concat([id]);
      tell('favorite.toggle', { recipe: id });
    },
    scale(n) { V.scale = +n || 1; },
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
    close() { V.sheet = V.sheet === 'custom' ? 'pantry' : null; },
    sheet(k) { V.sheet = k; delete V.scroll['sheet.' + k]; },
    tab(name) { V.tab = name || 'steps'; V.sheet = null; },
    sec(i) { V.section = +i; },
    part(i) { V.part[V.recipe] = +i; V.sheet = null; V.toPart = V.tab === 'guide'; const k = V.recipe + '.' + (+i); tell('recipe.step', { recipe: V.recipe, part: +i, step: V.pos[k] == null ? firstStep(rec(V.recipe).parts[+i]) : V.pos[k] }); },
    start(i) { act.part(i); V.tab = 'steps'; },
    next() { move(1); }, prev() { move(-1); },
    pauseDisplay() {
      if (pauseState) return;
      pauseState = 'Pausing…';
      tell('display.pause', {}, ok => {
        pauseState = ok ? 'Pause requested' : 'Pause failed';
        render();
        setTimeout(() => { pauseState = ''; render(); }, 2200);
      });
    },
    lights() { M.lights.on = !M.lights.on; tell('lights.set', { on: M.lights.on }); }
  };
  const lift = () => { finger = false; if (deferred) { deferred = null; setTimeout(render, 0); } };
  el.addEventListener('pointerdown', () => { finger = true; }, true);
  el.addEventListener('pointerup', lift, true);
  el.addEventListener('pointercancel', lift, true);
  el.addEventListener('scroll', e => { if (e.target.classList && e.target.classList.contains('gbody')) spy(); }, true);
  el.addEventListener('click', e => {
    const b = e.target.closest('[data-a]'); if (!b || b.disabled || !el.contains(b)) return;
    const raw = b.dataset.a; const [f, ...a] = raw.split(':');
    if (f === 'filter') act.filter(a.join(':'));
    else if (act[f]) act[f](...a);
    else return;
    render();
  });
  const beat = setInterval(tick, 1000);
  const slow = setInterval(() => { if (V.view === 'home' && !V.sheet) render(); }, 60000);
  syncClock(M);
  render(); if (document.fonts && document.fonts.ready) document.fonts.ready.then(render);
  return {
    update(m) {
      Object.assign(M, m); syncClock(m);
      if (finger) { deferred = true; return; }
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
