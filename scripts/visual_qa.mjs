#!/usr/bin/env node
/* Visual QA for the Williams Kitchen UI. See DESIGN.md and SKILL.md.
   Starts the add-on in Preview Mode with a throwaway data folder, drives the real UI
   by clicking it, screenshots every view at four viewports and audits the rendered DOM.

   node scripts/visual_qa.mjs                  all viewports
   node scripts/visual_qa.mjs --only=mobile    one or more viewports (comma separated)
   node scripts/visual_qa.mjs --url=http://127.0.0.1:8099   use a server already running
   node scripts/visual_qa.mjs --out=DIR        default visual-qa-output/
   node scripts/visual_qa.mjs --all            also audit every tab of every recipe and the night screen

   Needs Python 3 and Playwright with Chromium. Exit code 1 means findings or a broken flow. */
import { spawn } from 'node:child_process';
import { createRequire } from 'node:module';
import fs from 'node:fs';
import net from 'node:net';
import os from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const args = Object.fromEntries(process.argv.slice(2).map(a => a.replace(/^--/, '').split('=')));
const OUT = path.resolve(args.out || path.join(ROOT, 'visual-qa-output'));

let chromium;
try { ({ chromium } = createRequire(import.meta.url)('playwright')); }
catch { console.error('Playwright is not available. Install it, then run: npx playwright install chromium'); process.exit(2); }

const VIEWPORTS = [
  { name: 'nest', width: 1024, height: 600, canvas: true, touch: true },
  { name: 'desktop', width: 1440, height: 900, canvas: true, touch: false },
  { name: 'tablet', width: 768, height: 1024, canvas: false, touch: true },
  { name: 'mobile', width: 390, height: 844, canvas: false, touch: true },
].filter(v => !args.only || args.only.split(',').includes(v.name));
if (!VIEWPORTS.length) { console.error('No viewport matches --only=' + args.only); process.exit(2); }

/* Invented, generic household data so the screenshots are repeatable and every row is exercised. */
const FIXTURE = {
  serverNow: Date.UTC(2027, 0, 2, 22, 40),
  meals: [
    { slot: 'Breakfast', title: 'Skillet eggs with herbed potatoes', recipe: '16', photo: 'breakfast' },
    { slot: 'Lunch', title: 'Pulled pork bowls with quick pickled vegetables', recipe: '04a', photo: 'lunch' },
    { slot: 'Dinner', time: '5:30 PM', title: 'Standing rib roast with mushroom-shallot jus and buttery mashed potatoes', recipe: '01', photo: 'dinner' },
  ],
  weather: { status: 'ok', temp: 41, text: 'Partly cloudy', high: 45, low: 31 },
  calendar: { status: 'ok' }, event: 'Soup and bread night with a warm fruit crisp',
  oven: { status: 'on', set: 300, mode: 'Convection roast' },
  todo: { status: 'ok', count: 7, items: ['Eggs', 'Pasteurized whole milk', 'Yukon Gold potatoes', 'Shallots', 'Fresh thyme', 'Unsalted butter', 'Dishwasher detergent'].map(summary => ({ summary })) },
  prep: ['Move the roast to the fridge to thaw', 'Weigh and freeze pork for bowls'],
  washer: { status: 'running', state: 'Washer running', detail: '100% · Done 12:58 PM', percent: 100, finish: '12:58 PM' },
  dryer: { status: 'done', state: 'Dryer done', detail: 'Check laundry' },
  display: { show: true, configured: true },
  lights: { show: true, on: false },
};

const freePort = () => new Promise(res => { const s = net.createServer(); s.listen(0, '127.0.0.1', () => { const p = s.address().port; s.close(() => res(p)); }); });

async function startServer() {
  if (args.url) return { url: args.url.replace(/\/$/, ''), stop() {} };
  const tmp = fs.mkdtempSync(path.join(os.tmpdir(), 'kitchen-qa-'));
  const port = await freePort();
  const env = { PATH: process.env.PATH, KITCHEN_DATA: tmp, KITCHEN_CONFIG: tmp, KITCHEN_PORT: String(port), PYTHONDONTWRITEBYTECODE: '1' };
  const child = spawn('python3', ['server.py'], { cwd: path.join(ROOT, 'williams_kitchen'), env, stdio: ['ignore', 'ignore', 'pipe'] });
  let err = ''; child.stderr.on('data', d => { err += d; });
  const url = 'http://127.0.0.1:' + port;
  const stop = () => { child.kill(); fs.rmSync(tmp, { recursive: true, force: true }); };
  for (let i = 0; i < 100; i++) {
    try { if ((await fetch(url + '/api/health')).ok) return { url, stop }; } catch {}
    await new Promise(r => setTimeout(r, 100));
  }
  stop(); throw new Error('Server did not start: ' + err);
}

/* Runs in the page. Returns a list of findings for the current screen. */
function audit({ canvas, touch }) {
  const out = [];
  const k = document.getElementById('k');
  const scale = k.getBoundingClientRect().width / k.offsetWidth;
  const vw = innerWidth, vh = innerHeight;
  const name = e => e.tagName.toLowerCase() + (typeof e.className === 'string' && e.className ? '.' + e.className.trim().split(/\s+/).join('.') : '') + (e.dataset.a ? '[' + e.dataset.a + ']' : '') + ' "' + (e.textContent || '').trim().slice(0, 36) + '"';
  const all = [...k.querySelectorAll('*')].filter(e => { const r = e.getBoundingClientRect(), s = getComputedStyle(e); return r.width && r.height && s.visibility !== 'hidden' && !e.closest('svg:not(:scope)'); });
  const scrolls = (e, axis) => /(auto|scroll)/.test(getComputedStyle(e)['overflow' + axis]);
  const scroller = (e, axis) => { for (let p = e.parentElement; p && p !== k.parentElement; p = p.parentElement) if (scrolls(p, axis)) return p; return null; };

  if (document.documentElement.scrollWidth > vw + 1) out.push('overflow: page is wider than the viewport');
  const box = k.getBoundingClientRect();
  if (box.left < -1 || box.top < -1 || box.right > vw + 1 || box.bottom > vh + 1) out.push('overflow: app root leaves the viewport ' + [box.left, box.top, box.right, box.bottom].map(Math.round));
  if (canvas && Math.abs(scale - Math.min(vw / 1024, vh / 600)) > 0.01) out.push('layout: canvas is not scaled to fit');
  if (!canvas && (Math.abs(box.width - vw) > 1 || Math.abs(box.height - vh) > 1)) out.push('whitespace: fluid layout does not fill the viewport (' + Math.round(box.width) + 'x' + Math.round(box.height) + ')');

  const custom = k.querySelector('.custom-low');
  if (canvas && custom && custom.getBoundingClientRect().bottom > box.bottom - 32 * scale)
    out.push('pantry: custom entry falls into the scroll fade with the sample catalog');

  /* The bottom edge must really be painted: an ancestor with overflow hidden can cut it off
     while every rectangle still looks correct. */
  for (const x of [0.25, 0.75]) if (!k.contains(document.elementFromPoint(box.left + box.width * x, Math.min(vh, box.bottom) - 3))) { out.push('clipped: the bottom of the screen is cut off'); break; }

  for (const e of all) {
    const r = e.getBoundingClientRect(), s = getComputedStyle(e);
    if (!scroller(e, 'X') && (r.right > box.right + 1 || r.left < box.left - 1)) out.push('overflow-x: ' + name(e));
    if (!scroller(e, 'Y') && (r.bottom > box.bottom + 1 || r.top < box.top - 1)) out.push('clipped below/above screen: ' + name(e));
    const clips = /hidden|clip/.test(s.overflowX + s.overflowY);
    const clamp = s.webkitLineClamp && s.webkitLineClamp !== 'none';
    if (clips && !scrolls(e, 'Y') && e !== k) {
      if (e.scrollWidth > e.clientWidth + 1 && e.textContent.trim()) out.push('truncated horizontally: ' + name(e));
      else if (e.scrollHeight > e.clientHeight + (clamp ? 4 : 2) && e.textContent.trim()) out.push('truncated vertically: ' + name(e));
    }
    /* A flex column or grid that is squeezed lets its children spill over what follows. */
    if (s.overflowY === 'visible' && s.display.match(/flex|grid/) && e.scrollHeight > e.clientHeight + 2) out.push('crushed container: ' + name(e));
  }

  const buttons = [...k.querySelectorAll('button')].filter(b => b.getBoundingClientRect().width);
  const min = touch ? 44 : 32;
  for (const b of buttons) {
    const r = b.getBoundingClientRect();
    if (b.scrollWidth > b.clientWidth + 1 && b.clientWidth) out.push('label wider than its button: ' + name(b));
    if (r.width < min - 0.5 || r.height < min - 0.5) out.push('touch target ' + Math.round(r.width) + 'x' + Math.round(r.height) + ' < ' + min + ': ' + name(b));
  }
  const seen = r => r.bottom > 0 && r.top < vh;
  for (let i = 0; i < buttons.length; i++) for (let j = i + 1; j < buttons.length; j++) {
    if (scroller(buttons[i], 'Y') !== scroller(buttons[j], 'Y')) continue;
    const a = buttons[i].getBoundingClientRect(), b = buttons[j].getBoundingClientRect();
    if (seen(a) && seen(b) && Math.min(a.right, b.right) - Math.max(a.left, b.left) > 1 && Math.min(a.bottom, b.bottom) - Math.max(a.top, b.top) > 1) out.push('overlap: ' + name(buttons[i]) + ' / ' + name(buttons[j]));
  }

  const rgba = c => { const m = c.match(/[\d.]+/g); return m ? [+m[0], +m[1], +m[2], m[3] === undefined ? 1 : +m[3]] : [0, 0, 0, 0]; };
  const lum = c => { const f = v => { v /= 255; return v <= 0.03928 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4; }; return 0.2126 * f(c[0]) + 0.7152 * f(c[1]) + 0.0722 * f(c[2]); };
  const backdrop = e => { for (let p = e; p; p = p.parentElement) { const c = rgba(getComputedStyle(p).backgroundColor); if (c[3] > 0.9) return c; } return [19, 17, 15, 1]; };
  const minText = canvas ? 18 * scale : 14;
  for (const e of all) {
    if (![...e.childNodes].some(n => n.nodeType === 3 && n.textContent.trim())) continue;
    const s = getComputedStyle(e), size = parseFloat(s.fontSize) * scale;
    if (size < minText - 0.1) out.push('text ' + size.toFixed(1) + 'px < ' + minText.toFixed(1) + 'px: ' + name(e));
    if (e.closest('.hero') || e.closest('button:disabled')) continue; /* photo scrim: reviewed by eye */
    const fg = rgba(s.color), bg = backdrop(e), a = lum(fg), b = lum(bg), ratio = (Math.max(a, b) + 0.05) / (Math.min(a, b) + 0.05);
    const large = size >= 24 || (size >= 18.66 && +s.fontWeight >= 600);
    if (ratio < (large ? 3 : 4.5)) out.push('contrast ' + ratio.toFixed(2) + ':1: ' + name(e));
  }

  /* Hierarchy and reading room. */
  const home = k.querySelector('.home');
  if (home) {
    const clock = home.querySelector(".clock");
    if (clock.scrollWidth > clock.clientWidth + 1) out.push("overlap: clock extends into Home controls");
    const px = q => { const e = home.querySelector(q); return e ? parseFloat(getComputedStyle(e).fontSize) : 0; };
    if (!(px('.clock') > px('.hero .dish') && px('.hero .dish') > px('.meal .dish'))) out.push('hierarchy: expected clock > featured dish > later meals');
    const h = home.querySelector('.hero');
    if (h && h.getBoundingClientRect().height < (canvas ? 200 * scale : 200)) out.push('cramped: featured meal photo is under 200px tall');
  }
  const pane = k.querySelector('.reading, .step, .gbody, .inglist, .cards');
  if (pane) {
    const paneH = pane.getBoundingClientRect().height / scale;
    if (paneH < (canvas ? 220 : vh * 0.35)) out.push('cramped: reading pane is only ' + Math.round(paneH) + 'px tall');
    if (parseFloat(getComputedStyle(pane).paddingLeft) < 16) out.push('cramped: reading pane side padding under 16px');
  }

  if (k.querySelector('.timer, [data-a*="timer"]')) out.push('regression: a timer control is on screen');
  const tabs = k.querySelector('.cook .tabs');
  if (tabs) {
    const got = [...tabs.children].map(b => b.textContent.trim()).join(' | ');
    if (got !== 'Overview | Mise en place | Ingredients | Steps | Full Guide | Safety & Temps') out.push('regression: recipe tabs are "' + got + '"');
    if ([...tabs.children].some(b => { const r = b.getBoundingClientRect(); return r.left < -1 || r.right > vw + 1; })) out.push('overflow: a recipe tab is off screen');
  }
  return [...new Set(out)];
}

/* Each step: [screenshot name, action]. Actions click the real controls. */
const click = sel => async p => { await p.locator(sel).first().click(); };
const seq = (...fs) => async p => { for (const f of fs) await f(p); };
const tab = t => click('.tabs [data-a="tab:' + t + '"]');
const STEPS = [
  ['01-home-preview', async () => {}],
  ['02-home-full', async p => { await p.evaluate(f => window.kitchenUI.update(Object.assign({}, f)), FIXTURE); }],
  ['02a-pause', async p => {
    const pause = p.getByRole('button', { name: 'Pause display for music' });
    if (!await pause.evaluate(b => b.offsetWidth === 48 && b.offsetHeight === 48 && b.title === b.getAttribute('aria-label')))
      throw new Error('Pause button size or title');
    await pause.click();
    await p.getByLabel('Pause requested').waitFor({ timeout: 2000 });
  }],
  ['03-shopping', click('[data-a="sheet:shop"]')],
  ['03a-pantry', seq(click('[data-a="close"]'), click('[data-a="sheet:pantry"]'))],
  ['03b-queued', seq(click('[data-a="low:0:0"]'), click('[data-a="low:2:2"]'))],
  ['03b-summary', click('[data-a="close"]')],
  ['03c-custom', seq(click('[data-a="sheet:pantry"]'), click('[data-a="customLow"]'), click('[data-a="type:o"]'), click('[data-a="type:a"]'), click('[data-a="type:t"]'), click('[data-a="type:s"]'))],
  ['03d-added', seq(click('[data-a="addLow"]'), click('[aria-label="Remove Salt"]'))],
  ['03e-cleared', seq(click('[data-a="low:2:2"]'), click('[data-a="clearLow"]'))],
  ['04-recipes', seq(click('[data-a="close"]'), click('[data-a="library"]'))],
  ['05-recipes-search', seq(click('[data-a="search"]'), click('[data-a="type:p"]'), click('[data-a="type:o"]'))],
  ['06-favorites-empty', seq(click('[data-a="search"]'), click('[data-a="filter:Favorites"]'))],
  ['07-overview', seq(click('[data-a="filter:All"]'), click('[data-a="open:01"]'))],
  ['08-mise', tab('mise')],
  ['09-ingredients', seq(tab('ingredients'), click('[data-a="check:0"]'))],
  ['10-steps', tab('steps')],
  ['11-guide', tab('guide')],
  ['12-guide-toc', async p => {
    const top = () => p.evaluate(() => document.querySelector('.gbody').scrollTop);
    const before = await top(), items = p.locator('.toc-item'), n = await items.count();
    await items.nth(Math.min(5, n - 1)).click();
    if (await top() <= before) throw new Error('Table of Contents tap did not scroll the guide');
    if (!await items.nth(Math.min(5, n - 1)).evaluate(e => e.classList.contains('on'))) throw new Error('Table of Contents did not mark the tapped section');
  }],
  ['13-safety', tab('safety')],
  ['14-home-after', click('[data-a="home"]')],
];

const server = await startServer();
let browser, failed = 0;
const report = {};
try {
  browser = await chromium.launch();
  for (const v of VIEWPORTS) {
    const context = await browser.newContext({ viewport: { width: v.width, height: v.height }, hasTouch: v.touch });
    const page = await context.newPage();
    const errors = [];
    page.on('pageerror', e => errors.push('script error: ' + e.message));
    /* Freeze the screen: no live pushes, and taps are not written back. */
    await page.route('**/events', r => r.abort());
    await page.route('**/api/action', r => {
      const payload = r.request().postDataJSON();
      const paused = r.request().method() === 'POST' && JSON.stringify(payload) === '{"action":"display.pause"}';
      return r.fulfill({ json: { ok: true, paused } });
    });
    await page.goto(server.url, { waitUntil: 'load' });
    await page.waitForFunction(() => window.kitchenUI);
    const dir = path.join(OUT, v.name);
    fs.rmSync(dir, { recursive: true, force: true });
    fs.mkdirSync(dir, { recursive: true });
    report[v.name] = {};
    for (const [step, run] of STEPS) {
      let found;
      try {
        await run(page);
        await page.evaluate(() => document.fonts.ready);
        await page.evaluate(() => Promise.all([...document.querySelectorAll('[style*="background-image"]')].map(e => new Promise(r => { const i = new Image(); i.onload = i.onerror = r; i.src = e.style.backgroundImage.slice(5, -2); }))));
        await page.waitForTimeout(60);
        await page.screenshot({ path: path.join(dir, step + '.png') });
        found = await page.evaluate(audit, v);
        if (step === '03b-summary' && !await page.locator('[data-a="sheet:pantry"]').getByText('2 low').count())
          found.push('pantry: incorrect Home count');
        if (step === '03d-added' && !await page.locator('[aria-label="Remove Oats"]').count())
          found.push('pantry: custom item missing');
        if (step === '03e-cleared' && await page.locator('.pending button, .chip.on').count())
          found.push('pantry: selection remained after clearing');
      } catch (e) { found = ['flow failed: ' + e.message.split('\n')[0]]; }
      found = found.concat(errors.splice(0));
      report[v.name][step] = found;
      failed += found.length;
      console.log((found.length ? 'FAIL ' : 'ok   ') + v.name + ' ' + step);
      found.slice(0, 8).forEach(f => console.log('       ' + f));
      if (found.length > 8) console.log('       … ' + (found.length - 8) + ' more in report.json');
    }
    if ('all' in args) {
      const ids = await page.evaluate(() => window.kitchenUI.model().recipes.map(r => r.id));
      const views = ids.flatMap(id => ['overview', 'mise', 'ingredients', 'steps', 'guide', 'safety'].map(t => ({ view: 'recipe', recipe: id, tab: t, sheet: null }))).concat({ view: 'night', sheet: null });
      let bad = 0;
      for (const view of views) {
        await page.evaluate(s => window.kitchenUI.view(s), view);
        const found = (await page.evaluate(audit, v)).concat(errors.splice(0));
        if (found.length) { report[v.name]['sweep ' + (view.recipe || '') + ' ' + (view.tab || view.view)] = found; if (++bad <= 5) console.log('FAIL ' + v.name + ' sweep ' + (view.recipe || '') + ' ' + (view.tab || view.view) + '\n       ' + found.slice(0, 4).join('\n       ')); failed += found.length; }
      }
      console.log((bad ? 'FAIL ' : 'ok   ') + v.name + ' sweep of ' + views.length + ' screens' + (bad ? ', ' + bad + ' with findings' : ''));
    }
    await context.close();
  }
  fs.writeFileSync(path.join(OUT, 'report.json'), JSON.stringify(report, null, 1));
} finally {
  if (browser) await browser.close();
  server.stop();
}
console.log('\n' + (failed ? failed + ' finding(s)' : 'All viewports pass') + '. Screenshots: ' + path.relative(process.cwd(), OUT));
process.exit(failed ? 1 : 0);
