"""Timer trust, honest HA states, privacy, and clock-skew tests for Kitchen HQ v2.1.0.
Run with: python3 -B -m unittest -v test_timers.py
"""
import datetime as dt
import http.client
import json
import os
import re
import subprocess
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

BASE = Path(__file__).resolve().parent
import sys
sys.path.insert(0, str(BASE))

from server import KitchenService, compose_menu, create_server, TZ, PLAN, SEED


class FakeHA(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    store = {"states": {}, "events": []}

    def log_message(self, fmt, *args):
        pass

    def _send(self, code, obj):
        body = json.dumps(obj).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path.startswith("/api/states/"):
            ent = self.path.split("/api/states/", 1)[1]
            obj = self.store["states"].get(ent)
            if obj is None:
                return self._send(404, {"message": "missing"})
            return self._send(200, obj)
        return self._send(404, {})

    def do_POST(self):
        length = int(self.headers.get("Content-Length", "0") or 0)
        raw = self.rfile.read(length) if length else b"{}"
        try:
            payload = json.loads(raw.decode("utf-8") or "{}")
        except Exception:
            payload = {}
        if self.path.startswith("/api/events/"):
            self.store["events"].append({"event": self.path.split("/api/events/", 1)[1], "payload": payload})
            return self._send(200, {"ok": True})
        return self._send(200, {"ok": True})


def start_fake_ha():
    FakeHA.store = {"states": {}, "events": []}
    srv = ThreadingHTTPServer(("127.0.0.1", 0), FakeHA)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


class KitchenHarness(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.data = Path(self.tmp.name) / "data"
        self.config = Path(self.tmp.name) / "config"
        self.data.mkdir()
        self.srv, self.svc = create_server(host="127.0.0.1", port=0, data_dir=self.data, config_dir=self.config)
        self.port = self.srv.server_address[1]
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.addCleanup(self.srv.shutdown)
        self.addCleanup(self.srv.server_close)

    def req(self, method, path, body=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=8)
        try:
            raw = json.dumps(body).encode() if body is not None else None
            conn.request(method, path, body=raw, headers={"Content-Type": "application/json"} if raw else {})
            resp = conn.getresponse()
            data = resp.read()
            try:
                parsed = json.loads(data or b"null")
            except Exception:
                parsed = data
            return resp.status, parsed
        finally:
            conn.close()


class TestTimerTrust(KitchenHarness):
    def test_server_now_on_model_and_sse(self):
        st, m = self.req("GET", "/api/model")
        self.assertEqual(st, 200)
        self.assertIn("serverNow", m)
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        try:
            conn.request("GET", "/events")
            resp = conn.getresponse()
            self.assertEqual(resp.fp.readline().strip(), b"event: state")
            payload = json.loads(resp.fp.readline()[6:])
            self.assertIn("serverNow", payload)
        finally:
            conn.close()
        live = (BASE / "src" / "live.js").read_text(encoding="utf-8")
        self.assertNotIn("delete m.now", live)
        self.assertIn("serverNow", live)
        js = (BASE / "src" / "kitchen.js").read_text(encoding="utf-8")
        self.assertIn("performance.now()", js)
        self.assertNotIn("Date.now()", js)

    def test_four_timers_returned_and_fifth_refused(self):
        ids = []
        for i, label in enumerate(["Rice", "Pasta", "Oven", "Sauce"], start=1):
            st, j = self.req("POST", "/api/action", {"name": "timer.start", "detail": {"label": label, "seconds": 300, "id": 2000 + i}})
            self.assertEqual(st, 200, j)
            ids.append(j["model"]["timers"][-1]["id"] if j["model"]["timers"] else 2000 + i)
        st, m = self.req("GET", "/api/model")
        labels = sorted(t["label"] for t in m["timers"])
        self.assertEqual(len(m["timers"]), 4)
        self.assertEqual(labels, ["Oven", "Pasta", "Rice", "Sauce"])
        before = {(t["id"], t["label"], t["end"]) for t in m["timers"]}
        st5, j5 = self.req("POST", "/api/action", {"name": "timer.start", "detail": {"label": "Veg", "seconds": 120, "id": 2005}})
        self.assertEqual(st5, 409)
        self.assertIn("Four timers", j5["message"])
        st, m2 = self.req("GET", "/api/model")
        after = {(t["id"], t["label"], t["end"]) for t in m2["timers"]}
        self.assertEqual(len(m2["timers"]), 4)
        self.assertEqual(before, after)

    def test_client_id_survives_rapid_start_and_cancel(self):
        st, j = self.req("POST", "/api/action", {"name": "timer.start", "detail": {"label": "Carrots", "seconds": 600, "id": 1001}})
        self.assertEqual(st, 200)
        self.assertEqual(j["model"]["timers"][0]["id"], 1001)
        st2, j2 = self.req("POST", "/api/action", {"name": "timer.stop", "detail": {"id": 1001}})
        self.assertEqual(st2, 200)
        self.assertEqual(j2["model"]["timers"], [])
        # retry of the same start id after a lost response must not create a second timer
        st3, j3 = self.req("POST", "/api/action", {"name": "timer.start", "detail": {"label": "Carrots", "seconds": 600, "id": 1001, "req": "abc"}})
        self.assertEqual(st3, 200)
        st4, j4 = self.req("POST", "/api/action", {"name": "timer.start", "detail": {"label": "Carrots", "seconds": 600, "id": 1001, "req": "abc"}})
        self.assertEqual(st4, 200)
        self.assertEqual(len(self.svc.get_model()["timers"]), 1)
        self.assertEqual(self.svc.get_model()["timers"][0]["id"], 1001)

    def test_named_recipe_timer_and_rename(self):
        st, j = self.req("POST", "/api/action", {"name": "timer.start", "detail": {"label": "Rest the roast", "seconds": 180, "id": 3101}})
        self.assertEqual(st, 200)
        self.assertEqual(j["model"]["timers"][0]["label"], "Rest the roast")
        st, j = self.req("POST", "/api/action", {"name": "timer.rename", "detail": {"id": 3101, "label": "Rest"}})
        self.assertEqual(st, 200)
        self.assertEqual(self.svc.get_model()["timers"][0]["label"], "Rest")

    def test_persist_finish_quiet_reload_and_event(self):
        now_ms = int(time.time() * 1000)
        self.svc.local_timers = [{
            "id": 4101, "label": "Sauce", "end": now_ms - 1500, "total": 60,
            "started": now_ms - 61500, "finished_at": now_ms - 1500, "event_sent": False,
            "event_retry_until": now_ms + 600000,
        }]
        self.svc._save_json(self.svc.timers_file, self.svc.local_timers)
        self.svc.refresh(dt.datetime.now(TZ))
        m = self.svc.get_model()
        self.assertEqual(len(m["timers"]), 1)
        self.assertEqual(m["timers"][0]["label"], "Sauce")
        self.assertTrue(m["timers"][0].get("finished_at"))
        self.assertTrue(self.svc.last_finish_event)
        self.assertEqual(self.svc.last_finish_event["timer_id"], 4101)
        self.assertEqual(self.svc.last_finish_event["label"], "Sauce")
        self.assertIn("duration_s", self.svc.last_finish_event)
        self.assertIn("finished_at", self.svc.last_finish_event)

        srv2, svc2 = create_server(host="127.0.0.1", port=0, data_dir=self.data, config_dir=self.config)
        try:
            m2 = svc2.get_model()
            self.assertEqual(len(m2["timers"]), 1)
            self.assertEqual(m2["timers"][0]["id"], 4101)
            self.assertTrue(m2["timers"][0].get("finished_at"))
        finally:
            srv2.server_close()

        js = (BASE / "src" / "kitchen.js").read_text(encoding="utf-8")
        self.assertNotIn("Time is up", js)
        self.assertNotIn("is ready", js)

    def test_ha_event_posted_when_configured(self):
        ha = start_fake_ha()
        self.addCleanup(ha.shutdown)
        self.addCleanup(ha.server_close)
        self.svc.has_ha = True
        self.svc.ha_url = f"http://127.0.0.1:{ha.server_address[1]}"
        self.svc.ha_token = "test-token"
        now_ms = int(time.time() * 1000)
        self.svc.local_timers = [{
            "id": 5101, "label": "Rice", "end": now_ms - 10, "total": 300,
            "started": now_ms - 300010,
        }]
        self.svc._save_json(self.svc.timers_file, self.svc.local_timers)
        self.svc.refresh(dt.datetime.now(TZ))
        self.assertTrue(FakeHA.store["events"])
        ev = FakeHA.store["events"][-1]
        self.assertEqual(ev["event"], "williams_kitchen_timer_finished")
        self.assertEqual(ev["payload"]["timer_id"], 5101)
        self.assertEqual(ev["payload"]["label"], "Rice")
        self.assertEqual(ev["payload"]["duration_s"], 300)
        self.assertIn("finished_at", ev["payload"])


class TestHonestStates(unittest.TestCase):
    def _svc(self, options):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        data = Path(tmp.name) / "data"
        cfg = Path(tmp.name) / "config"
        data.mkdir()
        (data / "options.json").write_text(json.dumps(options), encoding="utf-8")
        svc = KitchenService(options, cfg, data)
        return svc

    def test_unavailable_oven_never_says_off(self):
        ha = start_fake_ha()
        self.addCleanup(ha.shutdown)
        self.addCleanup(ha.server_close)
        FakeHA.store["states"]["sensor.oven_state"] = {"state": "unavailable", "attributes": {}}
        FakeHA.store["states"]["sensor.oven_mode"] = {"state": "unavailable", "attributes": {}}
        FakeHA.store["states"]["sensor.oven_target"] = {"state": "unavailable", "attributes": {"unit_of_measurement": "°F"}}
        opts = {
            "ha_url": f"http://127.0.0.1:{ha.server_address[1]}",
            "ha_token": "tok",
            "range_status": "sensor.oven_state",
            "range_mode": "sensor.oven_mode",
            "range_target": "sensor.oven_target",
            "controls": True,
            "conv_auto_conversion": True,
        }
        svc = self._svc(opts)
        svc.refresh(dt.datetime.now(TZ))
        oven = svc.get_model()["oven"]
        self.assertEqual(oven["status"], "unavailable")
        self.assertEqual(oven["label"], "Oven unavailable")
        self.assertNotEqual(oven.get("state"), "Off")
        self.assertNotIn("400", json.dumps(oven))
        self.assertFalse(svc.get_model().get("haStale"))

    def test_ha_offline_does_not_keep_stale_setpoint(self):
        ha = start_fake_ha()
        self.addCleanup(ha.shutdown)
        self.addCleanup(ha.server_close)
        FakeHA.store["states"]["sensor.oven_state"] = {"state": "cook", "attributes": {}}
        FakeHA.store["states"]["sensor.oven_mode"] = {"state": "convection", "attributes": {}}
        FakeHA.store["states"]["sensor.oven_target"] = {"state": "400", "attributes": {"unit_of_measurement": "°F"}}
        opts = {
            "ha_url": f"http://127.0.0.1:{ha.server_address[1]}",
            "ha_token": "tok",
            "range_status": "sensor.oven_state",
            "range_mode": "sensor.oven_mode",
            "range_target": "sensor.oven_target",
            "controls": True,
            "conv_auto_conversion": False,
        }
        svc = self._svc(opts)
        svc.refresh(dt.datetime.now(TZ))
        oven = svc.get_model()["oven"]
        self.assertEqual(oven.get("set"), 400)
        ha.shutdown()
        svc.refresh(dt.datetime.now(TZ))
        model = svc.get_model()
        oven = model["oven"]
        self.assertIn(oven.get("status"), ("stale", "unavailable"))
        self.assertNotEqual(oven.get("set"), 400)
        self.assertTrue(model["haStale"] or model["stale"])
        self.assertFalse(model["convAuto"])

    def test_empty_day_has_no_invented_menu(self):
        day = dt.datetime(2027, 1, 3, 12, 0, tzinfo=TZ)
        composed = compose_menu(day, PLAN, [], [], SEED, False)
        self.assertEqual(composed["menu"][0]["meals"], ["", "", ""])


class TestSafetyPrivacyAndUi(unittest.TestCase):
    def test_privacy_and_food_safety(self):
        skip = {".webp", ".woff2"}
        blob = []
        scanned = []
        for p in BASE.parent.rglob("*"):
            if not p.is_file() or p.suffix.lower() in skip or p.name == "Dockerfile":
                if p.is_file() and p.suffix.lower() not in skip:
                    pass
                else:
                    continue
            if p.name.startswith("test_"):
                continue
            if p.suffix.lower() in {".py", ".js", ".html", ".css", ".json", ".yaml", ".md", ".txt"} or p.name in {"Dockerfile", "repository.yaml"}:
                scanned.append(p)
                blob.append(p.read_text(encoding="utf-8", errors="ignore"))
        text = "\n".join(blob)
        street = re.compile(r"\b\d{1,5}\s+[A-Z][a-z]+(?:\s+[A-Z][a-z]+)?\s+(?:Street|St\.?|Road|Rd\.?|Avenue|Ave\.?|Lane|Ln\.?|Drive|Dr\.?|Court|Ct\.?|Way|Blvd\.?)\b")
        phone = re.compile(r"\b(?:\+?1[-.\s]?)?(?:\(?\d{3}\)?[-.\s]?)\d{3}[-.\s]?\d{4}\b")
        email = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
        self.assertIsNone(street.search(text), "street-address pattern")
        self.assertIsNone(phone.search(text), "phone-like number")
        for hit in email.findall(text):
            low = hit.lower()
            self.assertTrue("example.com" in low or "noreply" in low, f"email-like address {hit}")
        recipes = (BASE / "recipes_v2.json").read_text(encoding="utf-8")
        book = (BASE / "book.json").read_text(encoding="utf-8")
        details = (BASE / "recipe_details.json").read_text(encoding="utf-8")
        for src in (recipes, book, details):
            self.assertNotIn("128°F", src)
            self.assertNotRegex(src, r"(?i)(?<!alcohol-free )(?<!zero-alcohol )\b(wine|beer|vodka|whiskey|cocktail smash)\b")
            self.assertNotIn("shellfish stock", src.lower())
        self.assertIn("≥145°F", recipes)
        self.assertIn("Indoor LG oven reverse-sear", recipes)
        self.assertIn("alcohol-free cranberry smash", recipes)

    def test_convection_banner_skips_non_convection_steps(self):
        js = (BASE / "src" / "kitchen.js").read_text(encoding="utf-8")
        self.assertIn("no convection needed", js)
        self.assertIn("air fry", js)
        self.assertIn("Auto conversion is off", js)
        self.assertIn("<b>exact</b>", js)
        recipes = json.loads((BASE / "recipes_v2.json").read_text(encoding="utf-8"))
        misfires = []
        for r in recipes:
            for p in r["parts"]:
                for s in p["steps"]:
                    text = s.get("text") or ""
                    if s.get("note"):
                        continue
                    low = text.lower()
                    if ("no convection needed" in low
                            or "does not use convection auto-conversion" in low
                            or "not affected by probake convection" in low):
                        misfires.append(text)
        self.assertGreaterEqual(len(misfires), 3)

    def test_display_has_no_timer_controls(self):
        """Timers will be voice-driven: the API stays, the screen offers none."""
        js = (BASE / "src" / "kitchen.js").read_text(encoding="utf-8")
        for needle in ("timer.start", "quick:", "data-t=", "chime", "AudioContext"):
            self.assertNotIn(needle, js)
        self.assertIn("Oven unavailable", js)

    def test_oven_hint_and_oven_prose(self):
        js = (BASE / "src" / "kitchen.js").read_text(encoding="utf-8")
        start = js.index("function convHint")
        fn = js[start:js.index("\n}\n", start) + 3]
        steps = [
            "Preheat on ProBake Convection Roast set to 300°F, which runs at 275°F actual.",
            "Preheat the oven to an effective 325°F using Convection Bake.",
        ]
        script = fn + "console.log(JSON.stringify(" + json.dumps(steps) + ".map(text => convHint({text}, true))))"
        out = json.loads(subprocess.run(["node", "-e", script], capture_output=True, text=True, check=True).stdout)
        self.assertIn("enter 300°F to run 275°F", out[0])
        self.assertIn("enter 350°F to run 325°F", out[1])
        details = (BASE / "recipe_details.json").read_text(encoding="utf-8")
        self.assertNotIn("Setting · Specification", details)


class TestClockSkewBrowser(KitchenHarness):
    def _chrome(self):
        for cand in ("google-chrome", "google-chrome-stable", "chromium", "chromium-browser"):
            if subprocess.call(["bash", "-lc", f"command -v {cand}"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) == 0:
                return cand
        return None

    def _eval_clock(self, skew_ms):
        chrome = self._chrome()
        if not chrome:
            self.skipTest("Chrome is not available for clock-skew browser checks")
        script = r"""
const {spawn} = require('child_process');
const http = require('http');
const port = process.argv[1];
const skew = Number(process.argv[2]);
const chrome = process.argv[3];
const dbg = 9222 + Math.floor(Math.random()*1000);
const user = '/tmp/kitchen-chrome-' + dbg;
const proc = spawn(chrome, ['--headless=new','--disable-gpu','--no-sandbox','--window-size=1024,600','--remote-debugging-port='+dbg,'--user-data-dir='+user,'about:blank'], {stdio:'ignore'});
function get(url){return new Promise((res,rej)=>{http.get(url, r=>{let d=''; r.on('data',c=>d+=c); r.on('end',()=>res(d));}).on('error', rej);});}
function sleep(ms){return new Promise(r=>setTimeout(r, ms));}
(async () => {
  let wsUrl = null;
  for (let i=0;i<40;i++){
    try {
      const list = JSON.parse(await get('http://127.0.0.1:'+dbg+'/json/list'));
      const page = list.find(x => x.webSocketDebuggerUrl);
      if (page) { wsUrl = page.webSocketDebuggerUrl; break; }
    } catch (e) {}
    await sleep(150);
  }
  if (!wsUrl) throw new Error('chrome debugger not ready');
  const ws = new WebSocket(wsUrl);
  await new Promise((res,rej)=>{ ws.addEventListener('open', res); ws.addEventListener('error', rej); });
  let id = 0; const pending = new Map();
  ws.addEventListener('message', ev => { const m = JSON.parse(ev.data); if (m.id && pending.has(m.id)) pending.get(m.id)(m); });
  function send(method, params){ const n=++id; ws.send(JSON.stringify({id:n, method, params})); return new Promise(res => pending.set(n, res)); }
  await send('Page.enable');
  await send('Runtime.enable');
  await send('Page.addScriptToEvaluateOnNewDocument', {source: 'const R=Date; Date = class extends R { constructor(...a){ a.length ? super(...a) : super(R.now() + ' + skew + '); } static now(){ return R.now() + ' + skew + '; } };'});
  await send('Page.navigate', {url: 'http://127.0.0.1:'+port+'/'});
  await sleep(1200);
  const out = await send('Runtime.evaluate', {expression: 'document.querySelector("[data-clock]").textContent', returnByValue: true});
  console.log(JSON.stringify({text: out.result.result.value}));
  ws.close(); proc.kill();
})().catch(err => { console.error(String(err)); proc.kill(); process.exit(1); });
"""
        proc = subprocess.run(
            ["node", "-e", script, str(self.port), str(skew_ms), chrome],
            capture_output=True, text=True, timeout=25,
        )
        if proc.returncode != 0:
            self.fail(proc.stderr or proc.stdout)
        line = [ln for ln in proc.stdout.splitlines() if ln.startswith("{")][-1]
        return json.loads(line)

    def _assert_server_time(self, skew_ms):
        got = self._eval_clock(skew_ms)
        now = dt.datetime.now()
        near = {f"{(t.hour % 12) or 12}:{t.minute:02d}" for t in (now + dt.timedelta(minutes=m) for m in (-1, 0, 1))}
        self.assertIn(got["text"], near)

    def test_clock_with_hub_behind(self):
        self._assert_server_time(-12 * 60 * 1000 - 34 * 1000)

    def test_clock_with_hub_synced(self):
        self._assert_server_time(0)

    def test_clock_with_hub_ahead(self):
        self._assert_server_time(12 * 60 * 1000 + 34 * 1000)


if __name__ == "__main__":
    unittest.main()
