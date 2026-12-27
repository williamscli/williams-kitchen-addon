/* Williams Kitchen v2 live bridge.
   Connects the renderer (Kitchen.mount / ui.update / ui.view / onAction) to the add-on backend:
   GET /api/model (first paint), GET /events (SSE live updates), POST /api/action ({name, detail}).
   Timers and the open recipe step live on the server, so a KeepCast recast restores them.
   The page never uses the Hub clock for timers: every payload carries serverNow, anchored to performance.now(). */
(function () {
  'use strict';
  var el = document.getElementById('k');
  /* Hub and desktop: the 1024x600 canvas, scaled and centred. Smaller windows: the fluid layout
     in kitchen.css, which uses this same query. */
  var fluid = matchMedia('(max-width:921px), (max-height:539px)'), sizing = null;
  function fit() {
    if (fluid.matches) { el.style.transform = ''; return; }
    var s = Math.min(innerWidth / 1024, innerHeight / 600);
    el.style.transform = 'translate(' + Math.round((innerWidth - 1024 * s) / 2) + 'px,' + Math.round((innerHeight - 600 * s) / 2) + 'px) scale(' + s + ')';
  }
  fit();
  addEventListener('resize', function () {
    fit();
    /* Names are re-fitted to their new boxes. */
    clearTimeout(sizing); sizing = setTimeout(function () { if (window.kitchenUI) window.kitchenUI.view({}); }, 150);
  });

  var ui = null, restored = false, lastOk = performance.now(), lost = false, pollTimer = null;
  var finger = false, deferred = null, recipes = null, routes = null;
  var queue = [], pumping = false, seq = 1;
  var loadedRecipes = null, reloading = false, sync = null;

  function syncClock(m) {
    if (m && typeof m.serverNow === 'number') {
      m._perfAt = performance.now();
    }
    return m;
  }

  function hmFromServer(serverNow, perfAt) {
    var ms = (typeof serverNow === 'number' && typeof perfAt === 'number')
      ? serverNow + (performance.now() - perfAt)
      : (typeof serverNow === 'number' ? serverNow : 0);
    var d = new Date(ms);
    return ((d.getHours() % 12) || 12) + ':' + (d.getMinutes() < 10 ? '0' : '') + d.getMinutes();
  }

  function apply(m) {
    if (!m || typeof m !== 'object') return;
    /* Cache the catalog before any deferral, so a later slim update cannot drop it. */
    if (m.recipes) { recipes = m.recipes; loadedRecipes = m.recipesVersion; }
    if (m.routes) routes = m.routes;
    /* A slow action reply must not overwrite a newer sync result. */
    if (m.recipeSync) {
      if (sync && (m.recipeSync.lastAttempt || 0) < (sync.lastAttempt || 0)) m.recipeSync = sync;
      else sync = m.recipeSync;
    }
    /* Recipes changed on the server: fetch the full model once. */
    if (!m.recipes && loadedRecipes && m.recipesVersion && m.recipesVersion !== loadedRecipes) reloadRecipes();
    if (finger) { deferred = m; return; }
    if (recipes) m.recipes = recipes;
    if (routes) m.routes = routes;
    if (ui) {
      var prev = ui.model();
      if (m.favorites == null && prev.favorites) m.favorites = prev.favorites;
      if (m.checks == null && prev.checks) m.checks = prev.checks;
    }
    syncClock(m);
    lastOk = performance.now();
    if (lost) { lost = false; m.stale = m.stale || null; }
    var resume = m.resume || {}; delete m.resume;
    var firstApply = !restored; restored = true;
    if (!ui) { ui = Kitchen.mount(el, m, { onAction: onAction }); window.kitchenUI = ui; }
    else ui.update(m);
    if (firstApply) {
      if (resume.open && resume.recipe) ui.view({ view: 'recipe', recipe: resume.recipe, part: resume.part || {}, pos: resume.pos || {} });
    }
  }

  function lift() {
    finger = false;
    if (deferred) { var m = deferred; deferred = null; apply(m); }
  }
  el.addEventListener('pointerdown', function () { finger = true; }, true);
  el.addEventListener('pointerup', lift, true);
  el.addEventListener('pointercancel', lift, true);

  function load() {
    return fetch('api/model', { cache: 'no-store' }).then(function (r) { return r.json(); }).then(function (m) { apply(m); })
      .catch(function () { setTimeout(load, 3000); });
  }

  function reloadRecipes() {
    if (reloading) return;
    reloading = true;
    fetch('api/model', { cache: 'no-store' }).then(function (r) { return r.json(); })
      .then(function (m) { reloading = false; apply(m); })
      .catch(function () { reloading = false; /* the next state update retries */ });
  }

  function onAction(name, detail, done) {
    // A late retry could interrupt a resumed dashboard.
    if (name === 'display.pause') {
      fetch('api/action', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ action: name }) })
        .then(function (r) { return r.json(); })
        .then(function (j) { done(j.ok && j.paused); }, function () { done(false); });
      return;
    }
    detail = detail || {};
    if (!detail.req) detail.req = 'r' + (seq++) + '-' + Math.round(performance.now());
    queue.push({ name: name, detail: detail, done: done, tries: 0 });
    pump();
  }

  function pump() {
    if (pumping || !queue.length) return;
    pumping = true;
    var item = queue[0];
    fetch('api/action', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ name: item.name, detail: item.detail }) })
      .then(function (r) { return r.json().then(function (j) { return { status: r.status, body: j }; }); })
      .then(function (res) {
        var j = res.body || {};
        if (j.ok) {
          queue.shift();
          pumping = false;
          if (j.model) apply(j.model);
          if (item.done) item.done(true, j);
          pump();
          return;
        }
        /* Visible refusal (e.g. fifth timer) is not retried. */
        if (res.status === 409 || (j.message && /four timers/i.test(j.message))) {
          queue.shift();
          pumping = false;
          if (item.done) item.done(false, j);
          pump();
          return;
        }
        retry(item);
      })
      .catch(function () { retry(item); });
  }

  function retry(item) {
    item.tries++;
    pumping = false;
    /* Keep the optimistic timer on screen and retry; never let a failed start vanish. */
    setTimeout(pump, 2000);
  }

  function connect() {
    if (!window.EventSource) { startPolling(); return; }
    var es = new EventSource('events');
    es.addEventListener('state', function (e) { try { apply(JSON.parse(e.data)); } catch (x) {} });
    es.addEventListener('ping', function (e) {
      lastOk = performance.now();
      try {
        var p = JSON.parse(e.data);
        if (ui && typeof p.serverNow === 'number') ui.update({ serverNow: p.serverNow });
      } catch (x) {}
      if (lost && ui) { lost = false; ui.update({ stale: null }); }
    });
    es.onopen = function () { lastOk = performance.now(); };
    es.onerror = function () { /* EventSource reconnects by itself; the watchdog below shows the lost line */ };
  }
  function startPolling() {
    if (pollTimer) return;
    pollTimer = setInterval(function () { if (!queue.length) load(); }, 5000);
  }
  /* No word from the server for 45 s (3 missed heartbeats): show "Connection lost". Timers keep running on the server clock. */
  setInterval(function () {
    if (ui && !lost && performance.now() - lastOk > 45000) {
      lost = true;
      var m = ui.model();
      ui.update({ stale: hmFromServer(m.serverNow, m._perfAt) });
    }
  }, 5000);

  load().then(connect);
})();
