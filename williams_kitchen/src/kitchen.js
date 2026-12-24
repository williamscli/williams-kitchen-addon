(function(){
  'use strict';
  var bootEl = document.getElementById('boot');
  var cfg = JSON.parse(bootEl.textContent || '{}');
  var book = cfg.book || {};
  var routes = cfg.routes || {};
  var slots = ['Breakfast', 'Lunch', 'Dinner'];
  var MONTHS = ['Jan','Feb','Mar','Apr','May','Jun','Jul','Aug','Sep','Oct','Nov','Dec'];
  var DAYS = ['Sun','Mon','Tue','Wed','Thu','Fri','Sat'];

  var app = {
    view: 'home',
    recipeId: null,
    subview: null,      // null | 'temps' | 'ingredients'
    pos: 0,
    pages: [],
    libPage: 0,
    state: null,
    sseState: 'connecting',
    lastBeat: Date.now(),
    dismissedAlarms: {},
    toastTimer: null
  };

  function $(id){ return document.getElementById(id); }
  function esc(s){
    return String(s == null ? '' : s).replace(/[&<>"']/g, function(c){
      return {'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c];
    });
  }

  function icon(name, size){
    size = size || 20;
    var p = {
      rise: '<path d="M12 3v3M5.6 6.6l2.1 2.1M18.4 6.6l-2.1 2.1M3 16h18M6 16a6 6 0 0 1 12 0"/>',
      sun: '<circle cx="12" cy="12" r="4"/><path d="M12 2v2M12 20v2M4.9 4.9l1.4 1.4M17.7 17.7l1.4 1.4M2 12h2M20 12h2M4.9 19.1l1.4-1.4M17.7 6.3l1.4-1.4"/>',
      moon: '<path d="M21 12.8A9 9 0 1 1 11.2 3a7 7 0 0 0 9.8 9.8Z"/>',
      flame: '<path d="M12 2c2 4 6 6.5 6 11a6 6 0 0 1-12 0c0-2.8 1.5-4.8 3-6.5.2 2 1.2 3 2.5 3C10.5 7.2 11 4.5 12 2Z"/>',
      clock: '<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/>',
      book: '<path d="M4 19.5A2.5 2.5 0 0 1 6.5 17H20"/><path d="M6.5 2H20v20H6.5A2.5 2.5 0 0 1 4 19.5v-15A2.5 2.5 0 0 1 6.5 2Z"/>',
      left: '<path d="M15 18l-6-6 6-6"/>',
      right: '<path d="M9 18l6-6-6-6"/>',
      therm: '<path d="M14 14.8V5a2 2 0 1 0-4 0v9.8a4 4 0 1 0 4 0Z"/>',
      list: '<path d="M8 6h13M8 12h13M8 18h13M3 6h.01M3 12h.01M3 18h.01"/>',
      snow: '<path d="M12 2v20M2 12h20M4.9 4.9l14.2 14.2M19.1 4.9L4.9 19.1"/>',
      cal: '<rect x="3" y="4" width="18" height="18" rx="2"/><path d="M16 2v4M8 2v4M3 10h18"/>',
      bulb: '<path d="M9 18h6M10 22h4M12 2a7 7 0 0 0-4 12.7c.7.6 1 1.4 1 2.3h6c0-.9.3-1.7 1-2.3A7 7 0 0 0 12 2Z"/>',
      cloud: '<path d="M17.5 19H7a5 5 0 0 1-.6-9.96A6.5 6.5 0 0 1 18.8 11 4 4 0 0 1 17.5 19Z"/>'
    }[name] || '';
    return '<svg width="'+size+'" height="'+size+'" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.1" stroke-linecap="round" stroke-linejoin="round">'+p+'</svg>';
  }

  function fit(){
    var w = window.innerWidth, h = window.innerHeight;
    var k = Math.min(w / 1024, h / 600);
    var st = $('stage').style;
    st.left = ((w - 1024 * k) / 2) + 'px';
    st.top = ((h - 600 * k) / 2) + 'px';
    st.transform = 'scale(' + k + ')';
  }
  fit();
  window.addEventListener('resize', fit);

  function toast(msg){
    var el = $('toast');
    el.textContent = msg;
    el.className = 'show';
    if (app.toastTimer) clearTimeout(app.toastTimer);
    app.toastTimer = setTimeout(function(){ el.className = ''; }, 2400);
  }

  function spriteStyle(idx, boxW, boxH){
    if (idx == null || idx < 0 || idx > 8) return '';
    var col = idx % 3, row = Math.floor(idx / 3);
    var cellW = 512, cellH = 1024 / 3;
    var s = Math.max(boxW / cellW, boxH / cellH);
    var bgW = Math.round(1536 * s);
    var bgH = Math.round(1024 * s);
    var offX = Math.round(-col * cellW * s + (boxW - cellW * s) / 2);
    var offY = Math.round(-row * cellH * s + (boxH - cellH * s) / 2);
    return 'background-size:'+bgW+'px '+bgH+'px;background-position:'+offX+'px '+offY+'px;';
  }

  function dishName(k){
    if (!k) return 'Choose a recipe';
    if (routes[k] && routes[k][0]) return routes[k][0];
    if (book[k]) return book[k].title;
    return k;
  }

  function hasRecipe(k){
    return Boolean(k && /^\d\d[a-z]?$/.test(k) && book[k.slice(0,2)]);
  }

  function recipeRows(k){
    var r = routes[k];
    var entry = book[k.slice(0,2)];
    if (!entry) return [];
    var rows = entry.rows || [];
    if (!r || r.length < 3) return rows;
    var reTop = r[2] ? new RegExp(r[2]) : null;
    var reSub = r[3] ? new RegExp(r[3]) : null;
    var filtered = rows.filter(function(row){
      if (reTop && !reTop.test(row[0] || '')) return false;
      if (reSub && !reSub.test(row[1] || '')) return false;
      return true;
    });
    return filtered.length ? filtered : rows;
  }

  function formatMeasure(s){
    var protectedStr = String(s || '').replace(/(\d+[¼½¾⅓⅔⅛⅜⅝⅞]?|[¼½¾⅓⅔⅛⅜⅝⅞])\s+(fl oz|minutes?|mins?|seconds?|secs?|hours?|hrs?|tbsp|tsp|qt|cups?|lb|oz|cloves?|slices?|pints?)\b/gi, function(m){
      return m.replace(/ /g, '\u00a0');
    });
    return esc(protectedStr).replace(/([~≥≤]?(?:\d*[¼½¾⅓⅔⅛⅜⅝⅞]|\d+(?:[.,]\d+)?)(?:[–-]\d+[¼½¾]?)?\s?(?:°F|minutes?|mins?|hours?|hrs?|secs?|lb|oz|qt|cups?|tbsp|tsp|slices?|cloves?|pints?|fl\u00a0oz)\b)/gi, '<b>$1</b>');
  }

  function paginateStep(row){
    var text = row[2] || '';
    var maxLen = 245;
    if (text.length <= maxLen) return [text];
    // Protect common abbreviations (e.g., i.e., approx., vs., Dr., St.) from sentence splitting
    var sentinel = '\u0001';
    var safe = text.replace(/\b(e\.g|i\.e|approx|vs|etc|oz|lb|tbsp|tsp|qt|min|hr|sec|no|ft)\./gi, function(m){
      return m.replace(/\./g, sentinel);
    });
    var parts = safe.match(/[^.!?]+[.!?]+(?:\s+|$)|[^.!?]+$/g) || [safe];
    var chunks = [], cur = '';
    for (var i = 0; i < parts.length; i++){
      var seg = parts[i].replace(/\u0001/g, '.').trim();
      if (!seg) continue;
      if ((cur + ' ' + seg).trim().length <= maxLen){
        cur = (cur + ' ' + seg).trim();
      } else {
        if (cur) chunks.push(cur);
        if (seg.length <= maxLen){
          cur = seg;
        } else {
          var words = seg.split(/\s+/);
          var buf = '';
          for (var w = 0; w < words.length; w++){
            if ((buf + ' ' + words[w]).trim().length <= maxLen){
              buf = (buf + ' ' + words[w]).trim();
            } else {
              if (buf) chunks.push(buf);
              buf = words[w];
            }
          }
          cur = buf;
        }
      }
    }
    if (cur) chunks.push(cur);
    return chunks.length ? chunks : [text];
  }

  function buildPages(k){
    var rows = recipeRows(k);
    var out = [];
    for (var i = 0; i < rows.length; i++){
      var chunks = paginateStep(rows[i]);
      for (var c = 0; c < chunks.length; c++){
        out.push({
          top: rows[i][0] || '',
          sub: rows[i][1] || '',
          text: chunks[c],
          note: Boolean(rows[i][3]),
          timers: rows[i][4] || [],
          partIdx: c + 1,
          partTotal: chunks.length,
          stepNum: i + 1,
          stepTotal: rows.length
        });
      }
    }
    return out;
  }

  function fmtClock(){
    var d = new Date();
    var h = d.getHours(), m = d.getMinutes();
    var ap = h >= 12 ? 'PM' : 'AM';
    var h12 = h % 12 || 12;
    return {
      time: h12 + ':' + (m < 10 ? '0' : '') + m,
      ap: ap,
      date: DAYS[d.getDay()] + ', ' + MONTHS[d.getMonth()] + ' ' + d.getDate()
    };
  }

  function fmtTimer(msLeft){
    var total = Math.max(0, Math.ceil(msLeft / 1000));
    var h = Math.floor(total / 3600);
    var m = Math.floor((total % 3600) / 60);
    var s = total % 60;
    if (h > 0) return h + ':' + (m < 10 ? '0' : '') + m + ':' + (s < 10 ? '0' : '') + s;
    return m + ':' + (s < 10 ? '0' : '') + s;
  }

  function activeTimers(){
    var st = app.state;
    if (!st || !st.timers) return [];
    var now = Date.now() + (st._offset || 0);
    return st.timers.map(function(t){
      if (t.end) {
        var left = t.end - now;
        return { id: t.id || t.name, name: t.name || 'Timer', left: left, done: left <= 0, paused: null };
      }
      return { id: t.id || t.name, name: t.name || 'Timer', left: null, done: false, paused: t.paused || '0:00' };
    });
  }

  function postJSON(url, body, cb){
    try {
      var x = new XMLHttpRequest();
      x.open('POST', url, true);
      x.setRequestHeader('Content-Type', 'application/json');
      x.onreadystatechange = function(){
        if (x.readyState === 4 && cb) cb(x.status === 200, x.responseText);
      };
      x.send(JSON.stringify(body));
    } catch(e){
      if (cb) cb(false, '');
    }
  }

  function saveResume(){
    if (!app.recipeId) return;
    postJSON('/api/resume', {
      id: app.recipeId,
      pos: app.pos,
      open: app.view === 'recipe',
      v: cfg.version || ''
    });
  }

  function doAction(action, label){
    postJSON('/api/action', { action: action, label: label || '' }, function(ok, resp){
      if (ok){
        try {
          var r = JSON.parse(resp || '{}');
          if (r.message) toast(r.message);
        } catch(e){}
      } else {
        toast('Action unavailable right now');
      }
    });
  }

  function openRecipe(k, pos){
    if (!hasRecipe(k)){ app.view = 'library'; render(); return; }
    app.recipeId = k;
    app.pages = buildPages(k);
    app.pos = Math.max(0, Math.min(pos || 0, Math.max(0, app.pages.length - 1)));
    app.subview = null;
    app.view = 'recipe';
    saveResume();
    render();
  }

  function renderHome(){
    var st = app.state || {
      mode: 'preview',
      menu: [
        { meals: ['11','12','01'], prep: ['8 PM · Assemble pancake bake', 'Fridge-thaw pork if frozen'] },
        { meals: ['02a','13','02b'], prep: ['Check pork shoulder thaw'] }
      ],
      events: [['All day', 'Christmas Eve']],
      weather: { temp: '36°', condition: 'Partly cloudy', city: 'Tewksbury' },
      oven: { state: 'Preview', mode: 'Conv. Roast', target: '' },
      timers: []
    };
    var clk = fmtClock();
    var today = (st.menu && st.menu[0]) || { meals: ['11','12','01'], prep: [] };
    var tomorrow = (st.menu && st.menu[1]) || { meals: ['02a','13','02b'], prep: [] };
    var meals = today.meals || ['11','12','01'];
    // Dinner hero (index 2), breakfast & lunch below so Christmas Eve Rib Roast shines front and center!
    var hour = new Date().getHours();
    var heroIdx = hour < 11 ? 0 : (hour < 14 ? 1 : 2);
    var heroKey = meals[heroIdx] || '01';
    var pairIdx = [0,1,2].filter(function(i){ return i !== heroIdx; });

    var timers = activeTimers();
    var oven = st.oven || {};
    var ovenHot = Boolean(oven.target);
    var badgeCls = st.mode === 'live' ? 'live' : (st.stale ? 'warn' : 'preview');
    var badgeText = st.stale ? 'OFFLINE' : (st.mode === 'live' ? 'LIVE HA' : 'PREVIEW');

    var w = st.weather || {};
    var wHtml = w.temp
      ? icon('cloud', 24) + '<span class="wtemp num">'+esc(w.temp)+'</span><span>'+esc(w.condition || '')+'</span><span class="wsep">·</span><span>'+esc(w.city || 'Tewksbury')+'</span>'
      : icon('cloud', 22) + '<span>Tewksbury, MA · Weather pending</span>';

    var timerHtml = '';
    if (timers.length){
      timerHtml = timers.slice(0,2).map(function(t){
        return '<div class="timer-chip '+(t.done ? 'done' : 'active')+'">'
          + '<span class="tname">'+esc(t.name)+'</span>'
          + '<span class="tval">'+(t.done ? 'DONE' : (t.paused || fmtTimer(t.left)))+'</span></div>';
      }).join('');
    } else {
      timerHtml = '<button type="button" class="qbtn primary" data-act="timer_5">+5m</button>'
        + '<button type="button" class="qbtn" data-act="timer_10">+10m</button>'
        + '<button type="button" class="qbtn" data-act="timer_20">+20m</button>'
        + '<span style="flex:1;text-align:right;font-size:14px;color:var(--dim);font-weight:700;">Tap to start</span>';
    }

    var heroArt = (routes[heroKey] && routes[heroKey][1] != null)
      ? '<span class="photo-sprite" style="'+spriteStyle(routes[heroKey][1], 534, 214)+'"></span>'
      : '';
    var heroMeta = heroKey === '01' ? '12 lb default · 3-bone & 1-bone split' : (hasRecipe(heroKey) ? recipeRows(heroKey).length + ' guided steps · US units' : '');

    var pairHtml = pairIdx.map(function(idx){
      var k = meals[idx] || '';
      var art = (routes[k] && routes[k][1] != null)
        ? '<span class="photo-sprite" style="'+spriteStyle(routes[k][1], 261, 150)+'"></span>'
        : '';
      return '<button type="button" class="meal-sm" data-recipe="'+esc(k)+'">'
        + art + '<span class="shade"></span>'
        + '<span class="slot-badge">'+icon(['rise','sun','moon'][idx], 14)+slots[idx]+'</span>'
        + '<span class="meal-caption"><span class="meal-title">'+esc(dishName(k))+'</span>'
        + '<span class="meal-arrow">'+icon('right', 18)+'</span></span></button>';
    }).join('');

    var tomNames = (tomorrow.meals || []).filter(Boolean).map(dishName).slice(0, 2).join(' · ') || 'See upcoming menu';
    var thawText = (today.prep && today.prep[0]) || (tomorrow.prep && tomorrow.prep[0]) || 'Nothing urgent scheduled';
    var prepExtra = today.prep && today.prep.length > 1 ? ' (+' + (today.prep.length - 1) + ' more)' : '';
    var ev = (st.events && st.events[0]) ? st.events[0] : ['Today', 'Family calendar ready'];

    $('view').innerHTML =
      '<div class="home-grid">'
      + '<section class="home-left">'
        + '<div class="clock-block">'
          + '<div class="clock-top">'
            + '<span class="date-line">'+esc(clk.date)+'</span>'
            + '<div class="status-pills">'
              + '<span class="pill '+badgeCls+'">'+badgeText+'</span>'
              + '<a class="diag-link btn" href="/touch-test" title="Touch &amp; Diagnostic Test">T</a>'
            + '</div>'
          + '</div>'
          + '<div class="clock-row"><span id="clock">'+clk.time+'</span><span id="ampm">'+clk.ap+'</span></div>'
          + '<div class="weather-row">'+wHtml+'</div>'
        + '</div>'
        + '<div class="status-card '+(ovenHot?'hot':'')+'">'
          + '<button type="button" class="oven-line" data-nav="oven">'
            + '<div class="oven-main">'
              + '<span style="color:var(--amber)">'+icon('flame', 28)+'</span>'
              + '<div>'
                + '<div class="oven-temp num">'+(ovenHot ? esc(oven.target) : esc(oven.state || 'Standby'))+'</div>'
                + '<div class="oven-meta">'+esc(oven.mode || 'LG LSGL6335X')+'<small>'+(ovenHot ? 'Set temp · not measured probe' : 'ThinQ ready · tap for controls')+'</small></div>'
              + '</div>'
            + '</div>'
            + '<span style="color:var(--dim)">'+icon('right', 22)+'</span>'
          + '</button>'
          + '<div class="timer-strip">'+timerHtml+'</div>'
        + '</div>'
        + '<button type="button" class="tomorrow-btn" data-nav="tomorrow">'
          + '<div class="tomorrow-line">'
            + '<span class="card-eyebrow blue" style="margin:0">'+icon('cal', 14)+' Tomorrow</span>'
            + '<span style="color:var(--dim)">'+icon('right', 18)+'</span>'
          + '</div>'
          + '<div class="tomorrow-meals clip" style="width:100%;margin-top:4px">'+esc(tomNames)+'</div>'
          + '<div class="thaw-line clip" style="width:100%">'+esc(thawText)+'</div>'
        + '</button>'
      + '</section>'
      + '<section class="home-right">'
        + '<div class="menu-header">'
          + '<h1>Today’s Menu</h1>'
          + '<button type="button" class="all-btn" data-nav="library">'+icon('book', 18)+' All 21 Recipes</button>'
        + '</div>'
        + '<button type="button" class="meal-hero" data-recipe="'+esc(heroKey)+'">'
          + heroArt + '<span class="shade"></span>'
          + '<span class="slot-badge">'+icon(['rise','sun','moon'][heroIdx], 15)+slots[heroIdx]+'</span>'
          + '<span class="featured-badge">Featured</span>'
          + '<span class="meal-caption">'
            + '<span><span class="meal-title">'+esc(dishName(heroKey))+'</span>'
            + (heroMeta ? '<span class="meal-sub">'+esc(heroMeta)+'</span>' : '')
            + '</span>'
            + '<span class="meal-arrow">'+icon('right', 20)+'</span>'
          + '</span>'
        + '</button>'
        + '<div class="meals-pair">'+pairHtml+'</div>'
        + '<div class="prep-agenda-row">'
          + '<button type="button" class="prep-btn" data-nav="tomorrow">'
            + '<span class="card-eyebrow blue" style="margin:0">'+icon('snow', 13)+' Prep &amp; Thaw</span>'
            + '<span class="ptext">'+esc(thawText + prepExtra)+'</span>'
          + '</button>'
          + '<button type="button" class="agenda-btn" data-nav="tomorrow">'
            + '<span class="card-eyebrow" style="margin:0">'+icon('cal', 13)+' Family Calendar</span>'
            + '<span class="ptext">'+esc(ev[0] + ' · ' + ev[1])+'</span>'
          + '</button>'
        + '</div>'
      + '</section>'
      + '</div>';
  }

  function fitStepFont(){
    var el = $('step-text');
    if (!el) return;
    var sizes = [42, 39, 36, 33, 32];
    for (var i = 0; i < sizes.length; i++){
      el.style.fontSize = sizes[i] + 'px';
      el.style.lineHeight = Math.round(sizes[i] * 1.19) + 'px';
      if (el.scrollHeight <= el.clientHeight + 2) break;
    }
  }

  function renderRecipe(){
    var k = app.recipeId;
    var entry = book[k.slice(0,2)] || { title: dishName(k), temps: [], ingredients: [], meta: '' };
    var p = app.pages[app.pos] || { top: '', sub: '', text: 'No steps found.', timers: [], stepNum: 1, stepTotal: 1, partIdx: 1, partTotal: 1 };
    var pct = Math.round(((app.pos + 1) / Math.max(1, app.pages.length)) * 100);
    var timers = activeTimers();
    var suggested = (p.timers && p.timers[0]) ? p.timers[0] : null;

    var head = '<div class="reader-head">'
      + '<button type="button" class="back-btn" data-nav="home">'+icon('left', 22)+' Kitchen</button>'
      + '<div class="reader-title-box">'
        + '<div class="reader-title clip">'+esc(dishName(k))+'</div>'
        + (entry.meta ? '<div class="reader-meta clip">'+esc(entry.meta)+'</div>' : '<div class="reader-meta clip" style="color:var(--dim)">'+esc(entry.title)+'</div>')
      + '</div>'
      + '<button type="button" class="tool-btn '+(app.subview==='ingredients'?'active':'')+'" data-sub="ingredients">'+icon('list', 18)+' Ingred.</button>'
      + '<button type="button" class="tool-btn amber '+(app.subview==='temps'?'active':'')+'" data-sub="temps">'+icon('therm', 18)+' Temps</button>'
      + '</div>';

    if (app.subview === 'temps'){
      var temps = entry.temps && entry.temps.length ? entry.temps : [
        ['Whole beef roast', '≥145°F + 3 min rest'],
        ['Poultry / egg bakes / reheats', '≥165°F'],
        ['LG ProBake Convection', 'Auto ON: enter +25°F · Check Air Fry (+50°F manual note)']
      ];
      $('view').innerHTML = head
        + '<div class="info-grid">'
          + '<div class="info-card"><h2>Target Temperatures</h2><ul>'
            + temps.map(function(t){ return '<li><b>'+esc(t[0])+':</b> '+esc(t[1])+'</li>'; }).join('')
          + '</ul></div>'
          + '<div class="info-card"><h2>Kitchen Notes</h2>'
            + '<p><b>LG LSGL6335X Oven:</b> ThinQ exposes set temp, mode, and state (not live cavity temp). Use HA/local timers below for exact countdowns.</p>'
            + '<p><b>Household rule:</b> Strictly shellfish-free. Separate plates/boards for Arielle &amp; twins’ ≥145°F beef roast.</p>'
            + '<button type="button" class="qbtn primary" style="margin-top:auto;height:64px;font-size:20px;" data-sub="close">Back to Steps</button>'
          + '</div>'
        + '</div>';
      return;
    }

    if (app.subview === 'ingredients'){
      var groups = (entry.ingredients || []).slice(0, 2);
      var ingHtml = groups.length ? groups.map(function(g){
        return '<div class="info-card"><h2>'+esc(g.name)+'</h2><ul>'
          + g.items.slice(0, 10).map(function(it){ return '<li>'+esc(it)+'</li>'; }).join('')
          + (g.items.length > 10 ? '<li style="color:var(--dim)">+ '+(g.items.length - 10)+' more in full recipe</li>' : '')
          + '</ul></div>';
      }).join('') : '<div class="info-card"><h2>Ingredients</h2><p>All US-unit measurements are listed inline in every numbered step.</p></div>';
      $('view').innerHTML = head
        + '<div class="info-grid">'+ingHtml+'</div>'
        + '<div class="pager-bar"><span style="color:var(--dim)">US units only · Inline measurements in every step</span>'
        + '<button type="button" data-sub="close">Back to Steps</button></div>';
      return;
    }

    var eyebrow = esc((p.top || 'Steps') + (p.sub ? ' · ' + p.sub : ''));
    var stepLabel = 'Screen ' + (app.pos + 1) + ' / ' + app.pages.length + (p.partTotal > 1 ? ' (Step ' + p.stepNum + ' pt ' + p.partIdx + ')' : '');

    var dockLive = timers.slice(0, 2).map(function(t){
      return '<button type="button" class="dock-timer-live '+(t.done?'done':'')+'" data-act="timer_dismiss">'
        + icon('clock', 22) + '<span>'+(t.done ? 'DONE' : (t.paused || fmtTimer(t.left)))+'</span></button>';
    }).join('');

    $('view').innerHTML = head
      + '<div class="reader-body">'
        + '<div class="step-card '+(p.note?'note':'')+'">'
          + '<div class="step-top">'
            + '<span class="step-eyebrow clip">'+eyebrow+'</span>'
            + '<span class="step-count num">'+stepLabel+'</span>'
          + '</div>'
          + '<div id="step-text"><div>'+formatMeasure(p.text)+'</div></div>'
          + '<div class="step-progress"><div style="width:'+pct+'%"></div></div>'
        + '</div>'
        + '<div class="reader-nav">'
          + '<button type="button" class="nav-next" data-step="1" '+(app.pos >= app.pages.length - 1 ? 'disabled' : '')+'>Next '+icon('right', 30)+'</button>'
          + '<button type="button" class="nav-prev" data-step="-1" '+(app.pos <= 0 ? 'disabled' : '')+'>'+icon('left', 24)+' Prev</button>'
        + '</div>'
      + '</div>'
      + '<div class="reader-dock">'
        + (suggested ? '<button type="button" class="dock-btn suggested" data-act="timer_'+suggested+'">'+icon('clock', 20)+' Start '+suggested+'m</button>' : '')
        + '<button type="button" class="dock-btn" data-act="timer_5">+5m</button>'
        + '<button type="button" class="dock-btn" data-act="timer_10">+10m</button>'
        + '<button type="button" class="dock-btn" data-act="timer_20">+20m</button>'
        + '<div class="dock-timers">'+dockLive+'</div>'
      + '</div>';
    fitStepFont();
  }

  function renderLibrary(){
    var keys = Object.keys(book).sort();
    var perPage = 8;
    var pages = Math.ceil(keys.length / perPage);
    app.libPage = Math.max(0, Math.min(app.libPage, pages - 1));
    var slice = keys.slice(app.libPage * perPage, (app.libPage + 1) * perPage);
    $('view').innerHTML =
      '<div class="reader-head">'
        + '<button type="button" class="back-btn" data-nav="home">'+icon('left', 22)+' Kitchen</button>'
        + '<div class="reader-title-box"><div class="reader-title">All 21 Holiday Recipes</div>'
        + '<div class="reader-meta" style="color:var(--dim)">US units only · 412 guided steps · Shellfish-free</div></div>'
      + '</div>'
      + '<div class="panel-scroll"><div class="lib-grid">'
        + slice.map(function(k){
            return '<button type="button" class="list-item" data-recipe="'+k+'">'
              + '<span class="idx">'+k+'</span>'
              + '<span class="grow clip">'+esc(book[k].title)+'<span class="sub">'+book[k].rows.length+' steps · '+esc(dishName(k))+'</span></span>'
              + '</button>';
          }).join('')
      + '</div></div>'
      + '<div class="pager-bar">'
        + '<button type="button" data-lib="-1" '+(app.libPage===0?'disabled':'')+'>Prev Page</button>'
        + '<span class="num">Page '+(app.libPage+1)+' of '+pages+'</span>'
        + '<button type="button" data-lib="1" '+(app.libPage>=pages-1?'disabled':'')+'>Next Page</button>'
      + '</div>';
  }

  function renderTomorrow(){
    var st = app.state || { menu: [{ meals:[], prep:[] }, { meals:['02a','13','02b'], prep:[] }], events: [] };
    var today = st.menu[0] || { prep: [] };
    var tom = st.menu[1] || { meals: [], prep: [] };
    var meals = tom.meals || [];
    $('view').innerHTML =
      '<div class="reader-head">'
        + '<button type="button" class="back-btn" data-nav="home">'+icon('left', 22)+' Kitchen</button>'
        + '<div class="reader-title-box"><div class="reader-title">Tomorrow &amp; Prep Schedule</div>'
        + '<div class="reader-meta" style="color:var(--blue)">Thaw reminders &amp; Family Google Calendar</div></div>'
      + '</div>'
      + '<div class="info-grid">'
        + '<div class="info-card"><h2>Tomorrow’s Meals</h2><ul>'
          + ['Breakfast','Lunch','Dinner'].map(function(lbl, i){
              var k = meals[i] || '';
              return '<li><b>'+lbl+':</b> '+esc(dishName(k))+'</li>';
            }).join('')
        + '</ul></div>'
        + '<div class="info-card"><h2 style="color:var(--blue)">Prep &amp; Thaw Checklist</h2><ul>'
          + ((today.prep || []).concat(tom.prep || []).slice(0, 6).map(function(p){ return '<li>'+esc(p)+'</li>'; }).join('') || '<li>No thaw or prep reminders right now.</li>')
        + '</ul></div>'
      + '</div>'
      + '<div class="pager-bar" style="height:68px"><span style="font-size:17px;color:var(--dim-2)">'+((st.events && st.events[0]) ? 'Next event: '+esc(st.events[0][0]+' · '+st.events[0][1]) : 'No upcoming Family Calendar events loaded')+'</span>'
      + '<button type="button" data-nav="library">Open Recipes</button></div>';
  }

  function renderOven(){
    var st = app.state || {};
    var oven = st.oven || {};
    var timers = activeTimers();
    var lightOn = st.light === 'on';
    $('view').innerHTML =
      '<div class="reader-head">'
        + '<button type="button" class="back-btn" data-nav="home">'+icon('left', 22)+' Kitchen</button>'
        + '<div class="reader-title-box"><div class="reader-title">LG LSGL6335X Oven &amp; Timers</div>'
        + '<div class="reader-meta" style="color:var(--amber)">Server-side timers survive KeepCast reloads</div></div>'
      + '</div>'
      + '<div class="info-grid">'
        + '<div class="info-card">'
          + '<h2>Oven Status</h2>'
          + '<p style="font-size:44px;font-weight:700;color:var(--amber);line-height:48px;">'+esc(oven.target || oven.state || 'Standby')+'</p>'
          + '<p>'+esc(oven.mode || 'Connect LG ThinQ entities in add-on options')+'</p>'
          + '<p style="font-size:15px;color:var(--dim);margin-top:6px;">Official ThinQ integration reports set temperature, mode &amp; state — not live internal cavity temperature. Check Air Fry (+50°F manual note) before roasting sprouts.</p>'
          + (st.canLight ? '<button type="button" class="qbtn" style="height:64px;margin-top:auto;font-size:20px" data-act="'+(lightOn?'light_off':'light_on')+'">'+icon('bulb',20)+' Kitchen Light: '+(lightOn?'ON':'OFF')+'</button>' : '')
        + '</div>'
        + '<div class="info-card">'
          + '<h2 style="color:var(--blue)">Kitchen Timers</h2>'
          + (timers.length ? timers.map(function(t){
              return '<div class="timer-chip '+(t.done?'done':'active')+'" style="flex:none;padding:12px 16px">'
                + '<span class="tname" style="font-size:18px">'+esc(t.name)+'</span>'
                + '<span class="tval" style="font-size:32px">'+(t.done?'DONE':(t.paused||fmtTimer(t.left)))+'</span></div>';
            }).join('') : '<p style="color:var(--dim)">No active timers running.</p>')
          + '<div class="row" style="gap:10px;margin-top:auto;flex-wrap:wrap">'
            + '<button type="button" class="qbtn primary" style="height:64px;flex:1" data-act="timer_5">+5m</button>'
            + '<button type="button" class="qbtn" style="height:64px;flex:1" data-act="timer_10">+10m</button>'
            + '<button type="button" class="qbtn" style="height:64px;flex:1" data-act="timer_20">+20m</button>'
            + (timers.length ? '<button type="button" class="qbtn" style="height:64px;flex:1;color:var(--red)" data-act="timer_dismiss">Clear</button>' : '')
          + '</div>'
        + '</div>'
      + '</div>';
  }

  function renderAlarm(){
    var timers = activeTimers();
    var done = timers.filter(function(t){ return t.done && !app.dismissedAlarms[t.id]; });
    var al = $('alarm');
    if (done.length){
      $('alarm-label').textContent = done[0].name + ' finished!';
      al.className = 'show';
    } else {
      al.className = '';
    }
  }

  function render(){
    if (app.view === 'home') renderHome();
    else if (app.view === 'recipe') renderRecipe();
    else if (app.view === 'library') renderLibrary();
    else if (app.view === 'tomorrow') renderTomorrow();
    else if (app.view === 'oven') renderOven();
    renderAlarm();
  }

  document.addEventListener('click', function(e){
    var el = e.target;
    while (el && el !== document.body){
      if (el.id === 'alarm-dismiss'){
        activeTimers().forEach(function(t){ if (t.done) app.dismissedAlarms[t.id] = true; });
        doAction('timer_dismiss');
        renderAlarm();
        return;
      }
      if (el.getAttribute){
        var rec = el.getAttribute('data-recipe');
        if (rec !== null){ openRecipe(rec, 0); return; }
        var nav = el.getAttribute('data-nav');
        if (nav){
          app.view = nav;
          app.subview = null;
          if (nav === 'home') saveResume();
          render();
          return;
        }
        var sub = el.getAttribute('data-sub');
        if (sub){
          app.subview = sub === 'close' ? null : (app.subview === sub ? null : sub);
          render();
          return;
        }
        var stp = el.getAttribute('data-step');
        if (stp){
          var n = app.pos + parseInt(stp, 10);
          if (n >= 0 && n < app.pages.length){
            app.pos = n;
            saveResume();
            render();
          }
          return;
        }
        var lib = el.getAttribute('data-lib');
        if (lib){ app.libPage += parseInt(lib, 10); render(); return; }
        var act = el.getAttribute('data-act');
        if (act){ doAction(act); return; }
      }
      el = el.parentNode;
    }
  });

  function applyState(data){
    if (!data) return;
    data._offset = (data.now || Date.now()) - Date.now();
    app.state = data;
    app.lastBeat = Date.now();
    var ch = $('conv-hint');
    if (ch) ch.textContent = data.convAuto === false ? 'Conv. enter exact' : 'Conv. enter +25°F';
    render();
  }

  function pollOnce(){
    try {
      var x = new XMLHttpRequest();
      x.open('GET', '/api/state', true);
      x.onreadystatechange = function(){
        if (x.readyState === 4 && x.status === 200){
          try { applyState(JSON.parse(x.responseText)); } catch(e){}
        }
      };
      x.send();
    } catch(e){}
  }

  function startSSE(){
    if (!window.EventSource){
      app.sseState = 'polling';
      pollOnce();
      setInterval(pollOnce, 5000);
      return;
    }
    try {
      var es = new EventSource('/events');
      es.addEventListener('open', function(){
        app.sseState = 'open';
        app.lastBeat = Date.now();
      });
      es.addEventListener('state', function(ev){
        try {
          applyState(JSON.parse(ev.data));
          app.sseState = 'live';
        } catch(e){}
      });
      es.addEventListener('ping', function(){
        app.lastBeat = Date.now();
      });
      es.addEventListener('error', function(){
        app.sseState = 'reconnecting';
      });
    } catch(e){
      app.sseState = 'polling';
      setInterval(pollOnce, 5000);
    }
  }

  // Initial render from embedded boot data, then connect live SSE + 1s timer tick
  applyState(cfg.initialState || null);
  pollOnce();
  startSSE();

  // Restore last open recipe step after KeepCast reload if server says resume.open
  if (cfg.initialState && cfg.initialState.resume && cfg.initialState.resume.open){
    openRecipe(cfg.initialState.resume.id, cfg.initialState.resume.pos || 0);
  }

  setInterval(function(){
    var clk = fmtClock();
    var cEl = $('clock'), aEl = $('ampm');
    if (cEl && cEl.textContent !== clk.time) cEl.textContent = clk.time;
    if (aEl && aEl.textContent !== clk.ap) aEl.textContent = clk.ap;
    if (activeTimers().length) render();
    // Self-check heartbeat watchdog (60s silence triggers REST refresh)
    if (Date.now() - app.lastBeat > 60000) pollOnce();
  }, 1000);
})();
