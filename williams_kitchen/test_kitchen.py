"""Comprehensive automated tests for Williams Kitchen Nest Hub HA Add-on.
Run with: python3 -B -m unittest -v test_kitchen.py
"""
import datetime as dt
import http.client
import json
import re
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import Mock
from pathlib import Path

BASE = Path(__file__).resolve().parent
sys.path.insert(0, str(BASE))

from book import compile_book, version
from server import PLAN, ROUTES, SEED, TZ, compose_menu, create_server, fmt_temp


class TestBookAndSafety(unittest.TestCase):
    def test_21_recipes_and_ingredients(self):
        self.assertEqual(len(SEED), 21)
        total_steps = sum(len(v["rows"]) for v in SEED.values())
        self.assertGreaterEqual(total_steps, 400)
        total_ing = sum(len(g["items"]) for v in SEED.values() for g in v["ingredients"])
        self.assertGreater(total_ing, 300)

    def test_all_routes_resolve(self):
        for k, r in ROUTES.items():
            if k[:2] not in SEED:
                continue
            rows = SEED[k[:2]]["rows"]
            if len(r) >= 3 and r[2]:
                rows = [a for a in rows if re.search(r[2], a[0] or "")]
            if len(r) >= 4 and r[3]:
                rows = [a for a in rows if re.search(r[3], a[1] or "")]
            self.assertTrue(rows, f"Route {k} matched no rows")
        for day, info in PLAN.items():
            dt.date.fromisoformat(day)
            self.assertEqual(len(info["meals"]), 3)
            for m in info["meals"]:
                self.assertTrue(not m or m in ROUTES, f"Unknown meal key {m} on {day}")

    def test_verified_safety_accuracy(self):
        # Recipe 01 staggered indoor plan: 2×5 lb + 1×2 lb, 300°F ProBake = 275°F actual,
        # no-thermometer cues, stovetop jus simmer to ≥145°F, 100% stovetop mash.
        r01_txt = json.dumps(SEED["01"], ensure_ascii=False)
        self.assertIn("2×5 lb + 1×2 lb", r01_txt)
        self.assertIn("275°F", r01_txt)
        self.assertIn("145°F", r01_txt)
        self.assertIn("jus", r01_txt.lower())
        self.assertNotIn("128°F", r01_txt)
        self.assertNotIn("118–120°F", r01_txt)
        self.assertNotIn("138–140°F", r01_txt)
        self.assertNotIn("Masterbuilt", r01_txt)
        self.assertIn("12 lb roast default", SEED["01"]["meta"])
        self.assertIn("6 tbsp Diamond Crystal", SEED["01"]["meta"])
        recipes = (BASE / "recipes_v2.json").read_text(encoding="utf-8")
        details = (BASE / "recipe_details.json").read_text(encoding="utf-8")
        for src in (r01_txt, recipes, details):
            self.assertIn("2×5 lb + 1×2 lb", src)
            self.assertIn("300°F", src)
            self.assertIn("275°F actual", src)
            self.assertIn("stovetop", src.lower())
        repo = BASE.parent
        slow = re.compile("(?i)slow[ -]?" + "cooker|crock" + "[ -]?pots?")
        for p in repo.rglob("*"):
            if not p.is_file() or p.suffix.lower() not in {".py", ".js", ".html", ".css", ".json", ".yaml", ".yml", ".md", ".txt"}:
                continue
            hit = slow.search(p.read_text(encoding="utf-8", errors="ignore"))
            self.assertIsNone(hit, f"forbidden appliance mention in {p}: {hit.group(0) if hit else ''}")

        # Recipe 16 preserves 160°F firm curds (USDA plain scrambled eggs) while clarifying bakes ≥165°F
        r16_txt = json.dumps(SEED["16"], ensure_ascii=False)
        self.assertIn("160°F", r16_txt)
        self.assertIn("165°F", r16_txt)

    def test_zero_metric_units_in_steps(self):
        for k, rec in SEED.items():
            for row in rec["rows"]:
                m = re.search(r"\b\d+(?:\.\d+)?\s*(?:kg|g|ml|°C)\b", row[2], re.I)
                self.assertIsNone(m, f"Metric unit {m.group(0) if m else ''} found in recipe {k}: {row[2][:80]}")

    def test_zero_hardcoded_secrets_or_cdn_or_blur(self):
        src_dir = BASE / "src"
        for name in ("index.html", "kitchen.css", "kitchen.js", "live.js", "touch-test.html", "touch-test.js"):
            txt = (src_dir / name).read_text(encoding="utf-8")
            no_comments = re.sub(r"/\*.*?\*/", "", txt, flags=re.S)
            self.assertNotIn("backdrop-filter", no_comments, f"backdrop-filter forbidden in {name}")
            self.assertNotIn("fonts.googleapis.com", txt, f"External CDN font forbidden in {name}")
            self.assertNotIn("https://cdn.", txt, f"External CDN script forbidden in {name}")
        srv_txt = (BASE / "server.py").read_text(encoding="utf-8")
        self.assertNotIn("eyJhbG" "ci", srv_txt)

    def test_temp_conversion_helper(self):
        self.assertEqual(fmt_temp({"state": "200", "attributes": {"unit_of_measurement": "°C"}}), "392°F")
        self.assertEqual(fmt_temp({"attributes": {"temperature": 2, "temperature_unit": "°C"}}, weather=True), "36°")


class TestLiveServerAndPersistence(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.srv, self.svc = create_server(
            host="127.0.0.1",
            port=0,
            data_dir=Path(self.tmp.name) / "data",
            config_dir=Path(self.tmp.name) / "config",
        )
        self.port = self.srv.server_address[1]
        self.thread = threading.Thread(target=self.srv.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self.srv.shutdown)
        self.addCleanup(self.srv.server_close)

    def _req(self, method: str, path: str, body: dict | None = None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        try:
            headers = {}
            raw = None
            if body is not None:
                raw = json.dumps(body).encode("utf-8")
                headers["Content-Type"] = "application/json"
            conn.request(method, path, body=raw, headers=headers)
            resp = conn.getresponse()
            data = resp.read()
            return resp.status, dict(resp.getheaders()), data
        finally:
            conn.close()

    def _pause(self, expected_status):
        status, _, body = self._req("POST", "/api/action", {"action": "display.pause"})
        self.assertEqual(status, expected_status)
        if status == 403 and body == b"Forbidden":
            return
        result = json.loads(body)
        if expected_status == 200:
            self.assertEqual(result, {"ok": True, "paused": True})
        else:
            self.assertFalse(result["ok"])
            self.assertTrue(result["error"])

    def _display(self, configured, show):
        status, _, body = self._req("GET", "/api/model")
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body)["display"], {"configured": configured, "show": show})

    def test_display_toggle_precedes_screen(self):
        self.svc.has_ha = True
        self.svc.keepcast_screen = "kitchen"
        for domain in ("input_boolean", "switch"):
            with self.subTest(domain=domain):
                self.svc._ha_api = Mock()
                self.svc.display_toggle = domain + ".kitchen_display_on"
                self._display(True, True)
                self._pause(200)
                self.svc._ha_api.assert_called_once_with(
                    f"services/{domain}/turn_off", {"entity_id": self.svc.display_toggle})

    def test_display_event_and_ha_failure(self):
        self.svc.has_ha = True
        self.svc.keepcast_screen = "kitchen"
        self.svc._ha_api = Mock()
        self._display(True, True)
        self._pause(200)
        self.svc._ha_api.assert_called_once_with(
            "events/keepcast_command", {"screen": "kitchen", "action": "pause"})
        self.svc._ha_api.side_effect = OSError()
        self._pause(502)

    def test_display_configuration_and_access(self):
        self.svc._ha_api = Mock()
        self.svc.has_ha = True
        self._display(False, False)
        self._pause(400)
        self.svc.display_toggle = "input_boolean.kitchen_display_on"
        self._display(True, True)
        self.svc.has_ha = False
        self._display(True, False)
        self._pause(503)
        self.svc.has_ha = True
        self.svc.opts["controls"] = False
        self._display(True, False)
        self._pause(403)
        self.svc.opts["controls"] = True
        self.svc.allowed_clients = {"::1"}
        self.assertEqual(self._req("GET", "/api/model")[0], 403)
        self._pause(403)
        self.svc._ha_api.assert_not_called()

    def test_html_endpoints_and_safety_strip(self):
        st, hdrs, body = self._req("GET", "/")
        self.assertEqual(st, 200)
        html = body.decode("utf-8")
        # v2 serves Claude's page plus its assets (fonts, photos, scripts) as separate files
        self.assertIn('src="kitchen.js"', html)
        self.assertIn('src="live.js"', html)
        self.assertIn('href="kitchen.css"', html)
        js = self._req("GET", "/kitchen.js")[2].decode("utf-8")
        self.assertIn("<b>≥145°F + 3 min</b>", js)
        self.assertIn("<b>≥160°F</b>", js)
        self.assertIn("<b>≥165°F</b>", js)
        self.assertIn("−25°F", js)
        self.assertIn("Safety &amp; Temps", js)
        self.assertIn("Shellfish-free", js)
        self.assertIn("Alcohol-free", js)
        css = self._req("GET", "/kitchen.css")[2].decode("utf-8")
        for hexcode in ("#13110f", "#f5efe6", "#d99b66", "#e2805a", "#8ca89b", "#a9c0c6"):
            self.assertIn(hexcode, css)
        for asset, ctype in (("/fonts/geist.woff2", "font/woff2"), ("/fonts/newsreader.woff2", "font/woff2"),
                             ("/img/dinner-hero.webp", "image/webp"), ("/live.js", "javascript")):
            st_a, h_a, body_a = self._req("GET", asset)
            self.assertEqual(st_a, 200, asset)
            self.assertIn(ctype, h_a.get("Content-Type", ""))
            self.assertGreater(len(body_a), 100)

        st2, _, body2 = self._req("GET", "/touch-test")
        self.assertEqual(st2, 200)
        t_html = body2.decode("utf-8")
        self.assertIn("touch-test.js", t_html)
        tt = self._req("GET", "/touch-test.js")[2].decode("utf-8")
        self.assertIn("Tap anywhere, 10 times", tt)
        self.assertIn("performance.now() - t", tt)   # measures real tap-to-screen latency

    def test_api_state_and_health(self):
        st, _, raw = self._req("GET", "/api/state")
        self.assertEqual(st, 200)
        state = json.loads(raw)
        self.assertEqual(state["mode"], "preview")
        self.assertEqual(len(state["menu"]), 2)
        self.assertTrue(state["convAuto"])

        st2, _, raw2 = self._req("GET", "/api/health")
        self.assertEqual(st2, 200)
        health = json.loads(raw2)
        self.assertTrue(health["ok"])
        self.assertEqual(health["recipes"], 21)

    def test_sse_stream_initial_event(self):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        try:
            conn.request("GET", "/events")
            resp = conn.getresponse()
            self.assertEqual(resp.status, 200)
            self.assertIn("text/event-stream", resp.getheader("Content-Type", ""))
            chunk = resp.fp.readline().decode("utf-8")
            self.assertEqual(chunk.strip(), "event: state")
            data_line = resp.fp.readline().decode("utf-8")
            self.assertTrue(data_line.startswith("data: "))
            parsed = json.loads(data_line[6:])
            self.assertEqual(parsed["mode"], "preview")
        finally:
            conn.close()

    def test_timer_and_resume_persist_across_restart(self):
        # Start a 10-minute server-side timer and save recipe step
        st, _, _ = self._req("POST", "/api/action", {"action": "timer_10", "label": "Rib Roast"})
        self.assertEqual(st, 200)
        st2, _, _ = self._req("POST", "/api/resume", {"id": "01", "pos": 7, "open": True})
        self.assertEqual(st2, 200)

        # Simulate KeepCast reload / service restart with the same data_dir
        srv2, svc2 = create_server(
            host="127.0.0.1",
            port=0,
            data_dir=Path(self.tmp.name) / "data",
            config_dir=Path(self.tmp.name) / "config",
        )
        try:
            state = svc2.get_state()
            self.assertEqual(len(state["timers"]), 1)
            self.assertEqual(state["timers"][0]["label"], "Rib Roast")
            self.assertGreater(state["timers"][0]["end"], time.time() * 1000 + 500_000)
            self.assertEqual(state["resume"]["id"], "01")
            self.assertEqual(state["resume"]["steps"], {"01.0": 7})
            self.assertTrue(state["resume"]["open"])
        finally:
            srv2.server_close()

        # Clear timers
        st3, _, _ = self._req("POST", "/api/action", {"action": "timer_dismiss"})
        self.assertEqual(st3, 200)
        self.assertEqual(len(self.svc.get_state()["timers"]), 0)

    def test_action_allowlist_and_ping(self):
        st, _, _ = self._req("POST", "/api/action", {"action": "oven_turn_on"})
        self.assertEqual(st, 400)
        st2, _, _ = self._req("POST", "/api/ping", {"page": "touch-test", "w": 1024, "h": 600, "fps": 60, "taps": 3, "lastEvent": "click", "latencyMs": 4, "ua": "NestHub"})
        self.assertEqual(st2, 200)
        health = json.loads(self._req("GET", "/api/health")[2])
        self.assertEqual(health["lastDiag"]["taps"], 3)
        self.assertEqual(health["lastDiag"]["w"], 1024)


class TestV2LuxuryModel(unittest.TestCase):
    """v2.0.0: Claude luxury UI wired to the live backend."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.data = Path(self.tmp.name) / "data"
        self.srv, self.svc = create_server(host="127.0.0.1", port=0, data_dir=self.data, config_dir=Path(self.tmp.name) / "config")
        self.port = self.srv.server_address[1]
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.addCleanup(self.srv.shutdown)
        self.addCleanup(self.srv.server_close)

    def _req(self, method, path, body=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        try:
            raw = json.dumps(body).encode() if body is not None else None
            conn.request(method, path, body=raw, headers={"Content-Type": "application/json"} if raw else {})
            resp = conn.getresponse()
            return resp.status, json.loads(resp.read() or b"null")
        finally:
            conn.close()

    def test_version_is_2(self):
        cfg = (BASE / "config.yaml").read_text(encoding="utf-8")
        self.assertIn('version: "2.7.0"', cfg)

    def test_model_shape_and_server_now(self):
        st, m = self._req("GET", "/api/model")
        self.assertEqual(st, 200)
        self.assertIn("serverNow", m)
        self.assertIsInstance(m["serverNow"], int)
        self.assertEqual(len(m["recipes"]), 21)
        for key in ("weather", "event", "meals", "tonight", "tomorrow", "prep", "oven", "lights", "timers", "stale", "resume", "routes"):
            self.assertIn(key, m)
        self.assertEqual(m["routes"]["02b"], {"recipe": "02", "part": 3})
        # Rib roast: yesterday's dry-brine stage is dated, so the reader can skip it
        r01 = m["recipes"][0]
        self.assertEqual(r01["parts"][0]["steps"][0]["day"], "2026-12-23")
        self.assertEqual(r01["parts"][0]["steps"][8]["stage"], "Season with the garlic-pepper rub (~2:30–2:50 PM)")

    def test_sse_sends_v2_model(self):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        try:
            conn.request("GET", "/events")
            resp = conn.getresponse()
            self.assertEqual(resp.fp.readline().strip(), b"event: state")
            m = json.loads(resp.fp.readline()[6:])
            self.assertIn("serverNow", m)
            self.assertIn("timers", m)
            self.assertNotIn("recipes", m)
        finally:
            conn.close()

    def test_v2_timers_and_recipe_step_persist(self):
        st, j = self._req("POST", "/api/action", {"name": "timer.start", "detail": {"label": "Mushroom jus", "seconds": 600, "id": 1001}})
        self.assertEqual(st, 200)
        self.assertEqual(len(j["model"]["timers"]), 1)
        tid = j["model"]["timers"][0]["id"]
        self.assertIsInstance(tid, int)
        st, j = self._req("POST", "/api/action", {"name": "timer.add", "detail": {"id": tid, "seconds": 60}})
        self.assertEqual(st, 200)
        self.assertGreater(j["model"]["timers"][0]["end"], time.time() * 1000 + 600_000)
        self.assertEqual(self._req("POST", "/api/action", {"name": "recipe.open", "detail": {"recipe": "02b"}})[0], 200)
        self.assertEqual(self._req("POST", "/api/action", {"name": "recipe.step", "detail": {"recipe": "02", "part": 3, "step": 2}})[0], 200)

        srv2, svc2 = create_server(host="127.0.0.1", port=0, data_dir=self.data, config_dir=Path(self.tmp.name) / "config")
        try:
            m = svc2.get_model()
            self.assertEqual(len(m["timers"]), 1)
            self.assertEqual(m["timers"][0]["label"], "Mushroom jus")
            self.assertEqual(m["timers"][0]["id"], tid)
            self.assertTrue(m["resume"]["open"])
            self.assertEqual(m["resume"]["recipe"], "02")
            self.assertEqual(m["resume"]["part"], {"02": 3})
            self.assertEqual(m["resume"]["pos"], {"02.3": 2})
        finally:
            srv2.server_close()

        self.assertEqual(self._req("POST", "/api/action", {"name": "home", "detail": {}})[0], 200)
        self.assertFalse(self.svc.get_model()["resume"]["open"])
        st, j = self._req("POST", "/api/action", {"name": "timer.stop", "detail": {"id": tid}})
        self.assertEqual(st, 200)
        self.assertEqual(j["model"]["timers"], [])

    def test_v2_action_allowlist(self):
        self.assertEqual(self._req("POST", "/api/action", {"name": "oven.set", "detail": {}})[0], 400)
        self.assertEqual(self._req("POST", "/api/action", {"name": "timer.start", "detail": {"seconds": -5}})[0], 400)
        self.assertEqual(self._req("POST", "/api/action", {"name": "recipe.open", "detail": {"recipe": "../../x"}})[0], 400)

    def test_static_path_traversal_blocked(self):
        for p in ("/../server.py", "/fonts/../../server.py", "/src/server.py", "/tools/grade_photos.py"):
            conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
            conn.request("GET", p)
            self.assertEqual(conn.getresponse().status, 404, p)
            conn.close()

    def test_zero_metric_units_everywhere(self):
        metric = re.compile(r"\d+(?:\.\d+)?\s?(?:kg|g|mg|ml|cl|cm|mm|km|°C)")
        files = [BASE / "recipes_v2.json", BASE / "recipe_details.json", BASE / "book.json", BASE / "plan.json"] + sorted((BASE / "src").rglob("*.js")) + sorted((BASE / "src").rglob("*.html"))
        for f in files:
            hit = metric.search(f.read_text(encoding="utf-8"))
            self.assertIsNone(hit, f"Metric unit {hit.group(0) if hit else ''} in {f.name}")
        m = json.dumps(self.svc.get_model(), ensure_ascii=False)
        self.assertIsNone(metric.search(m))

    def test_zero_secrets_or_addresses(self):
        secret = re.compile(r"eyJhbG" "ci|BEGIN [A-Z ]*PRIVATE KEY|password\s*[:=]\s*\S+|\b\d{1,5}\s+[A-Z][a-z]+\s+(?:Street|St|Road|Rd|Avenue|Ave|Lane|Drive)\b")
        for f in [p for p in BASE.rglob("*") if p.is_file() and p.suffix in (".py", ".js", ".html", ".css", ".json", ".yaml", ".md", ".txt") or p.name == "Dockerfile"]:
            hit = secret.search(f.read_text(encoding="utf-8", errors="ignore"))
            self.assertIsNone(hit, f"Secret/address pattern in {f}")


if __name__ == "__main__":
    unittest.main()
