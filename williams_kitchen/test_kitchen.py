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
        # Recipe 01 preserves BOTH the 3-bone adult medium-rare (~128°F) AND Arielle's ≥145°F 1-bone split
        r01_txt = json.dumps(SEED["01"], ensure_ascii=False)
        self.assertIn("128°F", r01_txt)
        self.assertIn("Adults only", r01_txt)
        self.assertIn("145°F", r01_txt)
        self.assertIn("12 lb roast default", SEED["01"]["meta"])
        self.assertIn("6 tbsp Diamond Crystal", SEED["01"]["meta"])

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
        for name in ("index.html", "kitchen.css", "kitchen.js", "touch_test.html"):
            txt = (src_dir / name).read_text(encoding="utf-8")
            self.assertNotIn("backdrop-filter", txt, f"backdrop-filter forbidden in {name}")
            self.assertNotIn("fonts.googleapis.com", txt, f"External CDN font forbidden in {name}")
            self.assertNotIn("https://cdn.", txt, f"External CDN script forbidden in {name}")
        srv_txt = (BASE / "server.py").read_text(encoding="utf-8")
        self.assertNotIn("eyJhbGci", srv_txt)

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

    def test_html_endpoints_and_safety_strip(self):
        st, hdrs, body = self._req("GET", "/")
        self.assertEqual(st, 200)
        html = body.decode("utf-8")
        self.assertIn("Beef ≥145°F + 3m rest", html)
        self.assertIn("Poultry/Egg Bakes/Reheats ≥165°F", html)
        self.assertIn("Conv. enter +25°F", html)
        self.assertIn("Shellfish-Free", html)
        self.assertIn("data:image/webp;base64,", html)
        self.assertIn("data:font/woff;base64,", html)

        st2, _, body2 = self._req("GET", "/touch-test")
        self.assertEqual(st2, 200)
        t_html = body2.decode("utf-8")
        self.assertIn("TAP HERE TO TEST TOUCH", t_html)
        self.assertIn("1024×600", t_html)
        self.assertIn("/events", t_html)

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
            self.assertEqual(state["timers"][0]["name"], "Rib Roast")
            self.assertGreater(state["timers"][0]["end"], time.time() * 1000 + 500_000)
            self.assertEqual(state["resume"]["id"], "01")
            self.assertEqual(state["resume"]["pos"], 7)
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


if __name__ == "__main__":
    unittest.main()
