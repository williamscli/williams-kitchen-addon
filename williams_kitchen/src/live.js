/* Williams Kitchen v2 live bridge.
   Connects Claude's v2 renderer (Kitchen.mount / ui.update / ui.view / onAction) to the add-on backend:
   GET /api/model (first paint), GET /events (SSE live updates), POST /api/action ({name, detail}).
   Timers and the open recipe step live on the server, so a KeepCast recast restores them.
   Production never sets `now`: the clock is the Hub's own clock. */
(function () {
  'use strict';
  var el = document.getElementById('k');
  function fit() { el.style.transform = 'scale(' + Math.min(innerWidth / 1024, innerHeight / 600) + ')'; }
  fit(); addEventListener('resize', fit);

  var ui = null, restored = false, lastOk = Date.now(), lost = false, pending = 0, pollTimer = null;

  function hm(ms) { var d = new Date(ms); return ((d.getHours() % 12) || 12) + ':' + (d.getMinutes() < 10 ? '0' : '') + d.getMinutes(); }

  function apply(m) {
    if (!m || typeof m !== 'object') return;
    delete m.now;                                   /* production clock is the device clock */
    lastOk = Date.now();
    if (lost) { lost = false; m.stale = null; }
    var resume = m.resume || {}; delete m.resume;
    var firstApply = !restored; restored = true;
    if (!ui) { ui = Kitchen.mount(el, m, { onAction: onAction }); window.kitchenUI = ui; }
    else ui.update(m);
    if (firstApply) {
      if (resume.open && resume.recipe) ui.view({ view: 'recipe', recipe: resume.recipe, part: resume.part || {}, pos: resume.pos || {} });
    }
  }

  function load() {
    return fetch('api/model', { cache: 'no-store' }).then(function (r) { return r.json(); }).then(function (m) { apply(m); })
      .catch(function () { setTimeout(load, 3000); });
  }

  function onAction(name, detail) {
    pending++;
    fetch('api/action', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ name: name, detail: detail || {} }) })
      .then(function (r) { return r.json(); })
      .then(function (j) { if (j && j.model) apply(j.model, false); })
      .catch(function () {})
      .then(function () { pending--; });
  }

  function connect() {
    if (!window.EventSource) { startPolling(); return; }
    var es = new EventSource('events');
    es.addEventListener('state', function (e) { try { apply(JSON.parse(e.data), false); } catch (x) {} });
    es.addEventListener('ping', function () { lastOk = Date.now(); if (lost && ui) { lost = false; ui.update({ stale: null }); } });
    es.onopen = function () { lastOk = Date.now(); };
    es.onerror = function () { /* EventSource reconnects by itself; the watchdog below shows the lost line */ };
  }
  function startPolling() {
    if (pollTimer) return;
    pollTimer = setInterval(function () { if (!pending) load(); }, 5000);
  }
  /* No word from the server for 45 s (3 missed heartbeats): show "Connection lost at h:mm". Timers keep running locally. */
  setInterval(function () {
    if (ui && !lost && Date.now() - lastOk > 45000) { lost = true; ui.update({ stale: hm(lastOk) }); }
  }, 5000);

  load().then(connect);
})();
