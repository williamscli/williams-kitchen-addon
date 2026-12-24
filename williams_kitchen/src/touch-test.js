/* Step 0: does this Hub deliver taps, and how fast? */
(function (root) {
'use strict';
function mount(el, opt) {
  opt = opt || {}; el.classList.add('kitchen');
  let taps = 0, lag = null, fps = 0, slowest = 99, loads = '1', live = true;
  try { loads = String(+(localStorage.getItem('kitchen-loads') || 0) + 1); localStorage.setItem('kitchen-loads', loads); } catch (e) { loads = 'not stored'; }
  const G = 10;                                              /* taps needed to pass */
  el.innerHTML = '<p class="at tt-title">Touch test</p><div class="at tt-dial" data-d><span data-s></span><div class="face"></div><div class="num n" data-n>0</div><div class="say" data-m></div></div>'
    + '<div class="at tt-rows"><div class="r"><span>Window</span><b class="n" data-w></b></div><div class="r"><span>Frames per second</span><b class="n" data-f></b></div><div class="r"><span>Tap to screen</span><b class="n" data-l></b></div><div class="r"><span>Page loads on this Hub</span><b class="n" data-p></b></div></div>'
    + '<p class="at tt-ua" data-u></p><div class="at tt-go"><button class="key on" data-go><b style="font-size:26px;font-weight:500">Open</b></button><button class="key" data-r><b style="font-size:26px">Reset</b></button><span class="q" data-g></span></div>';
  const $ = k => el.querySelector('[data-' + k + ']');
  function draw() {
    $('s').innerHTML = root.Kitchen.scale(61, Math.min(60, taps * 6), 432, 180);
    $('n').textContent = taps; $('m').textContent = taps >= G ? 'Touch works' : taps ? (G - taps) + ' more, anywhere' : 'Tap anywhere, 10 times';
    $('m').style.color = taps >= G ? 'var(--sage)' : '';
    const okW = innerWidth === 1024 && innerHeight === 600;
    $('w').textContent = innerWidth + ' × ' + innerHeight; $('w').className = 'n' + (okW ? ' ok' : '');
    $('f').textContent = fps || 'measuring'; $('f').className = 'n' + (fps >= 50 ? ' ok' : '');
    $('l').textContent = lag == null ? 'waiting' : lag + ' ms'; $('l').className = 'n' + (lag != null && lag <= 100 ? ' ok' : '');
    $('p').textContent = loads; $('u').textContent = navigator.userAgent;
    $('g').textContent = taps >= G && okW && fps >= 50 ? 'All checks passed' : 'Pass at 10 taps and 50 fps';
  }
  el.addEventListener('pointerdown', e => {
    if (e.target.closest('button')) return;
    const t = e.timeStamp, b = el.getBoundingClientRect(), k = b.width / 1024, m = document.createElement('i');
    taps++; m.className = 'tt-mark'; m.style.left = (e.clientX - b.left) / k + 'px'; m.style.top = (e.clientY - b.top) / k + 'px'; el.appendChild(m);
    const old = el.querySelectorAll('.tt-mark'); if (old.length > 12) old[0].remove();
    $('d').classList.add('down'); setTimeout(() => $('d').classList.remove('down'), 110); draw();
    requestAnimationFrame(() => setTimeout(() => { lag = Math.max(1, Math.round(performance.now() - t)); draw(); }, 0));
  });
  $('r').addEventListener('click', () => { taps = 0; lag = null; el.querySelectorAll('.tt-mark').forEach(x => x.remove()); draw(); });
  $('go').addEventListener('click', () => opt.onOpen && opt.onOpen());
  let n = 0, t0 = performance.now(); const loop = t => { if (!live) return; n++; if (t - t0 >= 1000) { fps = Math.round(n * 1000 / (t - t0)); n = 0; t0 = t; draw(); } requestAnimationFrame(loop); }; requestAnimationFrame(loop);
  draw(); return { destroy() { live = false; } };
}
root.TouchTest = { mount };
})(window);
