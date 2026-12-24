/* Shared by the page and the tests. No dependencies, no lookbehind, Chromium 80+ safe. */
(function (root) {
  'use strict';
  const MEALS = ['breakfast', 'lunch', 'dinner'];
  const MON = { jan: 1, feb: 2, mar: 3, apr: 4, may: 5, jun: 6, jul: 7, aug: 8, sep: 9, oct: 10, nov: 11, dec: 12 };
  // Headings whose numbered lists or tables are reference material, not cooking steps.
  const SKIP = /troubleshoot|nutrition|calories|rating|contingency|equipment allocation|goes with|control sheet|^plating$|safety/i;
  const clean = s => s.replace(/\\([#*_~|\-.>()[\]])/g, '$1').replace(/\[([^\]]+)\]\([^)]+\)/g, '$1').replace(/\s+$/, '');
  const plain = s => clean(s).replace(/\*\*|__/g, '').replace(/(^|[\s(])\*([^*]+)\*/g, '$1$2').trim();
  const cells = l => l.replace(/^\s*\|/, '').replace(/\|\s*$/, '').split('|').map(plain);

  /** "8–10 minutes" -> {min:480,max:600}. Ranges start at the low end: check early, then add time. */
  function durations(text) {
    const out = [], re = /(\d+(?:\.\d+)?)(?:\s*(?:–|-|to)\s*(\d+(?:\.\d+)?))?[\s-]*(seconds?|secs?|minutes?|mins?|hours?|hrs?|hr)\b/gi;
    let m;
    while ((m = re.exec(text))) {
      const u = m[3][0].toLowerCase(), k = u === 's' ? 1 : u === 'm' ? 60 : 3600;
      const lo = +m[1] * k, hi = m[2] ? +m[2] * k : lo;
      if (lo >= 60 && hi <= 12 * 3600) out.push({ min: lo, max: hi, label: m[0].replace(/\s+/g, ' ') });
    }
    return out;
  }
  function temps(text) {
    const out = [], re = /([≥≤~]?\s?\d{2,3}(?:–\d{2,3})?)\s?°F/g; let m;
    while ((m = re.exec(text))) out.push(m[1].replace(/\s/g, '') + '°F');
    return out.filter((t, i) => out.indexOf(t) === i);
  }
  function dates(head, year) {
    const out = [], re = /\b(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\.? (\d{1,2})(?:, (\d{4}))?/g; let m;
    const marks = [];
    while ((m = re.exec(head))) marks.push({ at: m.index, end: re.lastIndex, mo: MON[m[1].toLowerCase()], d: +m[2], y: m[3] && +m[3] });
    marks.forEach((k, i) => {
      const seg = head.slice(k.end, i + 1 < marks.length ? marks[i + 1].at : undefined).toLowerCase();
      const y = k.y || (k.mo < 6 ? year + 1 : year);
      const iso = y + '-' + String(k.mo).padStart(2, '0') + '-' + String(k.d).padStart(2, '0');
      const meals = MEALS.filter(x => seg.indexOf(x) >= 0);
      const t = /(\d{1,2}):(\d{2}) ?(AM|PM)/i.exec(seg);
      meals.forEach(meal => out.push({ date: iso, meal, time: meals.length === 1 && t ? t[0].toUpperCase() : null }));
    });
    return out;
  }

  /** A step too long for one screen becomes two or more, cut at a sentence end, or failing that a semicolon. No text is lost. */
  function pieces(t) {
    if (t.length <= 240) return [t];
    const cut = re => { let best = -1, m; while ((m = re.exec(t))) { const e = m.index + m[1].length; if (e > 40 && t.length - e > 40 && Math.abs(e - t.length / 2) < Math.abs(best - t.length / 2)) best = e; } return best; };
    let c = cut(/([.)!])\s+(?=[A-Z])/g); if (c < 0) c = cut(/(;)\s+/g); if (c < 0) c = cut(/(,)\s+/g);
    return c < 0 ? [t] : pieces(t.slice(0, c).trim()).concat(pieces(t.slice(c).trim()));
  }
  /** Timeline cell + the heading above it -> local "YYYY-MM-DDTHH:MM", or null if the day or time is unclear. */
  function when(day, cell, r) {
    const t = /(\d{1,2})(?::(\d{2}))? ?(AM|PM)/i.exec(cell); if (!t) return null;
    const y = r.served[0] ? +r.served[0].date.slice(0, 4) : new Date().getFullYear(), re = /\b(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\.? (\d{1,2})/;
    const d = re.exec(cell) || re.exec(day), days = r.served.map(s => s.date).filter((x, i, a) => a.indexOf(x) === i);
    const date = d ? y + '-' + String(MON[d[1].toLowerCase()]).padStart(2, '0') + '-' + String(d[2]).padStart(2, '0') : days.length === 1 ? days[0] : null;
    const h = (+t[1] % 12) + (/pm/i.test(t[3]) ? 12 : 0);
    return date && date + 'T' + String(h).padStart(2, '0') + ':' + (t[2] || '00');
  }

  function parseRecipe(md, id, year) {
    const L = md.split(/\r?\n/).map(clean);
    const r = { id, title: '', headline: '', served: [], parts: [], timeline: [], targets: [], stepCount: 0, noteCount: 0 };
    let h2 = '', h3 = '', skip2 = false, skip3 = false, part = null, table = null, day = '';
    const getPart = () => {
      const name = plain(h2).replace(/^(?:[A-Z]\.|\d+\.|Part \d+\s*—)\s*/, '').replace(/^Steps\s*·\s*(?:(?:Mon|Tue|Wed|Thu|Fri|Sat|Sun) \w+ \d+ \w+$)?/, '').replace(/^Steps$/, '') || r.title;
      part = r.parts.filter(p => p.key === h2)[0];
      if (!part) r.parts.push(part = { key: h2, name, ingredients: [], steps: [] });
      return part;
    };
    const step = (n, text) => {
      const t = plain(text), b = /^\*\*(.+?)\*\*\s*/.exec(clean(text));
      const lead = b && b[1].length < 60 && /[.:]$/.test(b[1]) && clean(text).length > b[0].length ? b[1].replace(/[.:]$/, '') : null;
      const body = lead ? plain(clean(text).slice(b[0].length)) : t;
      const stage = h3 ? plain(h3).replace(/^(Step|Stage) \d+\s*[—–-]\s*/, '').replace(/^\d+\.\s*/, '') : '', dest = getPart().steps;
      pieces(body || lead).forEach((x, i) => dest.push({ n, stage, lead: i ? null : lead, cont: i > 0, text: x, timers: durations(x), temps: temps(x) }));
      r.stepCount++;
    };
    for (let i = 0; i < L.length; i++) {
      const l = L[i]; let m;
      if ((m = /^# (.+)/.exec(l))) { r.title = plain(m[1]); continue; }
      if (!r.headline && r.title && l.trim()) { r.headline = plain(l); r.served = dates(r.headline, year); continue; }
      if ((m = /^## (.+)/.exec(l))) { h2 = m[1]; h3 = ''; skip2 = SKIP.test(plain(h2)); skip3 = false; table = null; day = plain(h2); continue; }
      if ((m = /^#{3,4} (.+)/.exec(l))) {
        h3 = m[1]; skip3 = SKIP.test(plain(h3)); table = null; day = plain(h3);
        // Recipe 08 numbers its headings and writes the step as a paragraph beneath.
        if (/^\d+\. /.test(h3) && !skip2) {
          const body = []; let j = i + 1;
          for (; j < L.length && !/^#/.test(L[j]) && !/^\s*\d+\. /.test(L[j]); j++) if (L[j].trim() && !/^\|/.test(L[j])) body.push(L[j].replace(/^[-*] /, ''));
          if (body.length && !/^\s*\d+\. /.test(L[j] || '')) step(+/^\d+/.exec(h3)[0], body.join(' '));
        }
        continue;
      }
      if (/^\s*\|/.test(l)) {
        const c = cells(l);
        if (/^[-: |]+$/.test(l)) continue;
        if (!table) { table = { head: c.map(x => x.toLowerCase()) }; continue; }
        const h = table.head;
        if (/^ingredient/.test(h[0]) && !skip2) { getPart().ingredients.push({ name: c[0], qty: c[1] || '', group: h3 ? plain(h3) : '' }); }
        else if (/^(time|when|clock)/.test(h[0]) && c.length > 1) { const at = when(day, c[0], r); if (at) r.timeline.push({ at, task: c[1], detail: c[2] || '' }); }
        else if (/safety/i.test(plain(h2)) && c.length > 1) r.targets.push({ name: c[0], rule: c.slice(1).filter(Boolean).join(' · ') });
        continue;
      }
      if (l.trim()) table = null;
      if ((m = /^\s*(\d+)\. (.+)/.exec(l)) && !skip2 && !skip3) { step(+m[1], m[2]); continue; }
      // Paragraphs after a stage's steps carry the warnings and the what-if advice. Keep them as note cards.
      const own = part && part.key === h2 && part.steps.length, t = plain(l);
      if (own && !skip2 && !skip3 && t && !/^-{3,}$/.test(t) && !/^\*?(Active|Serves|Yield)/.test(t)) {
        part.steps.push({ note: true, stage: part.steps[part.steps.length - 1].stage, text: t.replace(/^[-*•] /, ''), timers: [], temps: temps(t) }); r.noteCount++;
      }
    }
    // An ingredients-only section feeds the parts that follow it.
    const shared = r.parts.filter(p => !p.steps.length && p.ingredients.length);
    const cook = r.parts.filter(p => p.steps.length);
    if (shared.length && cook.length) {
      const all = [].concat.apply([], shared.map(p => p.ingredients));
      cook.forEach(p => { if (!p.ingredients.length) p.ingredients = all; });
    }
    r.parts = cook; r.parts.forEach(p => delete p.key);
    return r;
  }

  /** First clause of a menu line, short enough for a tile. "No. 1" is not a sentence end. */
  function short(t) {
    t = t.replace(/\bNo\. /g, 'No.\u00a0').split(/ - | \(|, |; |\. /)[0].replace(/\.$/, '');
    return t.charAt(0).toUpperCase() + t.slice(1);
  }
  /** Reads the all-day "Menu: …" event exactly as the Family calendar writes it today. */
  function parseMenu(ev) {
    const out = { title: ev.summary.replace(/^Menu:\s*/i, ''), meals: {}, extras: [], prep: [], tonight: [], safety: [], recipes: [], source: 'prose' };
    let mode = 'meals';
    (ev.description || '').split(/\r?\n/).forEach(raw => {
      const l = raw.trim(); let m;
      if (!l) return;
      if (/^MENU-DATA/i.test(l)) { mode = 'data'; out.source = 'data'; return; }
      if (/^PREP/i.test(l)) { mode = 'prep'; return; }
      if (/^SAFETY/i.test(l)) { mode = 'safety'; return; }
      if (/^RECIPE/i.test(l)) { mode = 'links'; return; }
      if (mode === 'data' && (m = /^(breakfast|lunch|dinner|tonight):\s*(\S+)(?:\s*@\s*(\d{1,2}):(\d{2}))?/i.exec(l))) {
        const h = m[3] && +m[3], v = { recipe: m[2], time: m[3] ? ((h % 12) || 12) + ':' + m[4] + (h < 12 ? ' AM' : ' PM') : null };
        out.meals[m[1].toLowerCase()] = Object.assign(out.meals[m[1].toLowerCase()] || {}, v); return;
      }
      if (mode === 'meals' && (m = /^([A-Z][A-Z /']+?)(?:\s*\(~?([^)]*)\))?:\s*(.+)$/.exec(l))) {
        const key = MEALS.filter(x => m[1].toLowerCase().indexOf(x) === 0)[0], planned = !/^not planned/i.test(m[3]);
        const text = short(m[3]);
        if (key) out.meals[key] = { text, full: m[3], time: m[2] || null, planned }; else out.extras.push({ label: m[1], text: m[3] });
        return;
      }
      const b = l.replace(/^- /, '');
      if (mode === 'prep') ((/^(tonight|evening|(?:[4-9]|1[01]):\d{2} PM)\b/i.test(b)) ? out.tonight : out.prep).push(b);
      else if (mode === 'safety') { if (!/^Always:/.test(b)) out.safety.push(b); }
      else if (mode === 'links' && (m = /^(.+?) \(Recipe (\d+)(?:, ([^)]+))?\)/.exec(b))) out.recipes.push({ id: m[2], name: m[1], note: m[3] || '' });
    });
    return out;
  }

  /** MENU-DATA block > calendar text > date in the recipe's own headline. */
  function buildDay(date, ev, recipes) {
    const menu = ev ? parseMenu(ev) : { meals: {}, prep: [], tonight: [], recipes: [] }, day = { date, meals: {}, tonight: menu.tonight, prep: menu.prep, conflicts: [] };
    MEALS.forEach(meal => {
      const c = menu.meals[meal];
      const dated = recipes.filter(r => r.served.some(s => s.date === date && s.meal === meal))[0];
      const byData = c && c.recipe && recipes.filter(r => r.id === c.recipe)[0];
      const noted = recipes.filter(r => menu.recipes.some(x => x.id === r.id && x.note.toLowerCase().indexOf(meal) >= 0))[0];
      const r = byData || dated || noted || null, s = r && r.served.filter(x => x.date === date && x.meal === meal)[0];
      if (c && c.planned === false && dated) day.conflicts.push(meal);
      const text = c && c.planned !== false && c.text;
      if (r || text) day.meals[meal] = { title: byData || (!text && r) ? r.title : text, recipe: r && r.id, time: (c && c.time) || (s && s.time) || null };
    });
    return day;
  }
  root.KitchenParse = { MEALS, parseRecipe, parseMenu, buildDay, durations, temps };
})(typeof window !== 'undefined' ? window : module.exports);
