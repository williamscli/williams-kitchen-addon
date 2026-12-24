"""Kitchen HQ v2.3.2: favorites, Menu: calendar privacy, weather/todo/laundry, scaler, PII.
Run with: python3 -B -m unittest -v test_hq.py
"""
import datetime as dt
import fnmatch
import json
import re
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

BASE = Path(__file__).resolve().parent
import sys
sys.path.insert(0, str(BASE))

from hq import (
    discover_laundry,
    laundry_snapshot,
    menu_events_only,
    pick_today_menu,
    scale_quantity,
    todo_items,
)
from server import TZ, create_server


class FakeHA(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    store = {"states": {}, "events": {}, "forecasts": {}, "todos": {}, "calls": []}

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
        parsed = urlparse(self.path)
        if parsed.path == "/api/states":
            return self._send(200, list(self.store["states"].values()))
        if parsed.path.startswith("/api/states/"):
            ent = parsed.path.split("/api/states/", 1)[1]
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
        parsed = urlparse(self.path)
        self.store["calls"].append({"path": parsed.path, "payload": payload})
        if parsed.path == "/api/services/calendar/get_events":
            ent = payload.get("entity_id")
            events = self.store["events"].get(ent, [])
            return self._send(200, {"changed_states": [], "service_response": {ent: {"events": events}}})
        if parsed.path == "/api/services/weather/get_forecasts":
            ent = payload.get("entity_id")
            fc = self.store["forecasts"].get(ent, [])
            return self._send(200, {"changed_states": [], "service_response": {ent: {"forecast": fc}}})
        if parsed.path == "/api/services/todo/get_items":
            ent = payload.get("entity_id")
            if ent not in self.store["states"] and ent not in self.store["todos"]:
                return self._send(404, {"message": "missing"})
            items = self.store["todos"].get(ent, [])
            return self._send(200, {"changed_states": [], "service_response": {ent: {"items": items}}})
        if parsed.path.startswith("/api/events/"):
            return self._send(200, {"ok": True})
        # Any appliance or write service is a test failure if reached.
        if parsed.path.startswith("/api/services/"):
            return self._send(500, {"error": "write or appliance service blocked in tests"})
        return self._send(200, {"ok": True})


def start_fake_ha():
    FakeHA.store = {"states": {}, "events": {}, "forecasts": {}, "todos": {}, "calls": []}
    srv = ThreadingHTTPServer(("127.0.0.1", 0), FakeHA)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


def ent(eid, state, **attrs):
    attrs.setdefault("friendly_name", eid)
    return {"entity_id": eid, "state": state, "attributes": attrs}


class TestScalerAndFilters(unittest.TestCase):
    def test_us_fraction_scaler(self):
        self.assertEqual(scale_quantity("2 cups", 0.5), "1 cup")
        self.assertEqual(scale_quantity("1 cup", 2), "2 cups")
        self.assertEqual(scale_quantity("1½ cups", 0.5), "¾ cup")
        self.assertEqual(scale_quantity("1 tbsp", 1.5), "1½ tbsp")
        self.assertEqual(scale_quantity("½ tsp", 2), "1 tsp")
        self.assertEqual(scale_quantity("2 lb", 0.5), "1 lb")
        self.assertEqual(scale_quantity("12 oz", 1.5), "18 oz")
        self.assertEqual(scale_quantity("1–1½ cups", 2), "2–3 cups")
        self.assertEqual(scale_quantity("12 lb total: 2×5 lb + 1×2 lb (two 5 lb roasts + one 2 lb roast)", 2), "24 lb total: 2×10 lb + 1×4 lb (two 10 lb roasts + one 4 lb roast)")
        self.assertEqual(scale_quantity("10 cloves", 0.5), "5 cloves")
        self.assertIn("1%", scale_quantity("1% of roast weight (12 lb default: 6 tbsp Diamond Crystal or 4 tbsp Morton)", 2))
        scaled = scale_quantity("2 cups", 2)
        self.assertNotRegex(scaled, r"\b(?:kg|ml|g|°C)\b")

    def test_menu_filter_and_today_pick(self):
        events = [
            {"summary": "Menu: Rib roast dinner", "start": {"date": "2026-12-24"}},
            {"summary": "Dentist", "start": {"dateTime": "2026-12-24T09:00:00-05:00"}},
            {"summary": "Birthday party", "start": {"date": "2026-12-24"}},
        ]
        kept = menu_events_only(events)
        self.assertEqual(len(kept), 1)
        self.assertTrue(kept[0]["summary"].startswith("Menu:"))
        today = pick_today_menu(events, "2026-12-24")
        self.assertEqual(today["summary"], "Menu: Rib roast dinner")
        self.assertIsNone(pick_today_menu(events, "2027-01-02"))

    def test_todo_skips_completed(self):
        items = todo_items({"items": [
            {"summary": "Milk", "status": "needs_action"},
            {"summary": "Eggs", "status": "completed"},
        ]})
        self.assertEqual([x["summary"] for x in items], ["Milk"])


class TestLaundryLogic(unittest.TestCase):
    def test_discover_localthings_fields(self):
        states = {
            "sensor.laundry_washer_machine_state": ent("sensor.laundry_washer_machine_state", "wash"),
            "binary_sensor.laundry_washer_running": ent("binary_sensor.laundry_washer_running", "on"),
            "sensor.laundry_washer_progress": ent("sensor.laundry_washer_progress", "wash"),
            "sensor.laundry_washer_progress_percent": ent("sensor.laundry_washer_progress_percent", "42"),
            "sensor.laundry_washer_completion_time": ent("sensor.laundry_washer_completion_time", "18:40"),
            "sensor.laundry_washer_estimated_finish": ent("sensor.laundry_washer_estimated_finish", "6:40 PM"),
        }
        found = discover_laundry(states, "washer", "")
        self.assertIn("machine_state", found)
        self.assertIn("running", found)
        self.assertIn("progress_percent", found)
        self.assertIn("estimated_finish", found)

    def test_running_done_unavailable_unknown(self):
        now = int(time.time() * 1000)
        ents = {
            "machine_state": "sensor.washer_machine_state",
            "running": "binary_sensor.washer_running",
            "progress": "sensor.washer_progress",
            "progress_percent": "sensor.washer_progress_percent",
            "estimated_finish": "sensor.washer_estimated_finish",
        }
        raw = {
            "sensor.washer_machine_state": {"state": "wash", "attributes": {}},
            "binary_sensor.washer_running": {"state": "on", "attributes": {}},
            "sensor.washer_progress": {"state": "wash", "attributes": {}},
            "sensor.washer_progress_percent": {"state": "55", "attributes": {}},
            "sensor.washer_estimated_finish": {"state": "6:40 PM", "attributes": {}},
        }
        mem = {}
        snap = laundry_snapshot("washer", ents, raw, now, False, now, mem)
        self.assertEqual(snap["status"], "running")
        self.assertEqual(snap["state"], "Running")
        self.assertEqual(snap["percent"], 55)

        raw_done = dict(raw)
        raw_done["sensor.washer_machine_state"] = {"state": "complete", "attributes": {}}
        raw_done["binary_sensor.washer_running"] = {"state": "off", "attributes": {}}
        raw_done["sensor.washer_progress"] = {"state": "finished", "attributes": {}}
        snap = laundry_snapshot("washer", ents, raw_done, now, False, now, mem)
        self.assertEqual(snap["status"], "done")
        self.assertIn("Done", snap["state"])

        mem2 = {"washer": {"running": True, "saw_progress": True, "done": False}}
        raw_off = dict(raw)
        raw_off["sensor.washer_machine_state"] = {"state": "idle", "attributes": {}}
        raw_off["binary_sensor.washer_running"] = {"state": "off", "attributes": {}}
        raw_off["sensor.washer_progress"] = {"state": "idle", "attributes": {}}
        snap = laundry_snapshot("washer", ents, raw_off, now, False, now, mem2)
        self.assertEqual(snap["status"], "done")

        raw_un = {k: {"state": "unavailable", "attributes": {}} for k in ents.values()}
        snap = laundry_snapshot("washer", ents, raw_un, None, True, now, {})
        self.assertEqual(snap["status"], "unavailable")
        self.assertNotEqual(snap["state"], "Off")
        self.assertNotIn("Done", snap["state"])

        raw_unk = {k: {"state": "unknown", "attributes": {}} for k in ents.values()}
        snap = laundry_snapshot("washer", ents, raw_unk, None, False, now, {})
        self.assertIn(snap["status"], ("unknown", "unavailable"))
        self.assertNotEqual(snap.get("state"), "Off")

        snap = laundry_snapshot("washer", ents, raw, now - 6 * 60 * 1000, False, now, {})
        self.assertEqual(snap["status"], "stale")
        self.assertNotEqual(snap["state"], "Off")

        snap = laundry_snapshot("dryer", {}, {}, None, False, now, {})
        self.assertEqual(snap["status"], "missing")
        self.assertNotEqual(snap["state"], "Off")


class TestHqServer(unittest.TestCase):
    def _live(self, extra_opts=None):
        ha = start_fake_ha()
        self.addCleanup(ha.shutdown)
        self.addCleanup(ha.server_close)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        data = Path(tmp.name) / "data"
        cfg = Path(tmp.name) / "config"
        data.mkdir()
        opts = {
            "ha_url": f"http://127.0.0.1:{ha.server_address[1]}",
            "ha_token": "tok",
            "controls": True,
            "conv_auto_conversion": True,
        }
        if extra_opts:
            opts.update(extra_opts)
        (data / "options.json").write_text(json.dumps(opts), encoding="utf-8")
        srv, svc = create_server(host="127.0.0.1", port=0, data_dir=data, config_dir=cfg)
        self.addCleanup(srv.server_close)
        return srv, svc, data, ha

    def test_favorites_persist_atomically_and_survive_restart(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        data = Path(tmp.name) / "data"
        srv, svc = create_server(host="127.0.0.1", port=0, data_dir=data, config_dir=Path(tmp.name) / "config")
        self.addCleanup(srv.server_close)
        ok, msg = svc.handle_ui_action("favorite.toggle", {"recipe": "01"})
        self.assertTrue(ok, msg)
        fav_path = data / "favorites.json"
        self.assertTrue(fav_path.is_file())
        saved = json.loads(fav_path.read_text(encoding="utf-8"))
        self.assertEqual(saved["ids"], ["01"])
        self.assertFalse((data / "favorites.tmp").exists())
        srv2, svc2 = create_server(host="127.0.0.1", port=0, data_dir=data, config_dir=Path(tmp.name) / "config")
        try:
            self.assertEqual(svc2.get_model()["favorites"], ["01"])
        finally:
            srv2.server_close()
        ok, _ = svc.handle_ui_action("favorite.toggle", {"recipe": "01"})
        self.assertTrue(ok)
        self.assertEqual(svc.get_model()["favorites"], [])

    def test_calendar_menu_only_and_no_christmas_fallback(self):
        srv, svc, data, ha = self._live({"calendar_entity": "calendar.family"})
        FakeHA.store["states"]["calendar.family"] = ent("calendar.family", "on", friendly_name="Family")
        FakeHA.store["events"]["calendar.family"] = [
            {"summary": "Menu: Standing rib roast", "start": {"date": dt.datetime.now(TZ).date().isoformat()}},
            {"summary": "Private appointment", "start": {"date": dt.datetime.now(TZ).date().isoformat()}},
            {"summary": "School pickup", "start": {"dateTime": dt.datetime.now(TZ).isoformat()}},
        ]
        svc.refresh(dt.datetime.now(TZ), fetch_cal=True)
        model = svc.get_model()
        self.assertEqual(model["event"], "Standing rib roast")
        blob = json.dumps(model)
        self.assertNotIn("Private appointment", blob)
        self.assertNotIn("School pickup", blob)
        self.assertNotIn("Christmas Eve", model.get("event") or "")

        FakeHA.store["events"]["calendar.family"] = [
            {"summary": "Dentist", "start": {"date": "2027-01-02"}},
        ]
        jan2 = dt.datetime(2027, 1, 2, 12, 0, tzinfo=TZ)
        svc.refresh(jan2, fetch_cal=True)
        model = svc.get_model()
        self.assertEqual(model.get("event") or "", "")
        self.assertNotIn("Christmas Eve", json.dumps(model.get("calendar")))
        self.assertNotEqual(model.get("event"), "Christmas Eve dinner")

        # Unavailable calendar: clean empty event, never Christmas Eve.
        FakeHA.store["events"].pop("calendar.family", None)
        svc.ha_url = "http://127.0.0.1:1"
        svc.refresh(jan2, fetch_cal=True)
        model = svc.get_model()
        self.assertEqual(model.get("event") or "", "")
        self.assertIn(model["calendar"]["status"], ("unavailable", "stale", "missing"))

    def test_weather_todo_laundry_independent_sources(self):
        srv, svc, data, ha = self._live()
        day = dt.datetime.now(TZ).date().isoformat()
        FakeHA.store["states"]["weather.forecast_home"] = ent(
            "weather.forecast_home", "partlycloudy", temperature=36, temperature_unit="°F", friendly_name="Home"
        )
        FakeHA.store["forecasts"]["weather.forecast_home"] = [
            {"datetime": day + "T12:00:00-05:00", "temperature": 42, "templow": 28}
        ]
        FakeHA.store["states"]["todo.shopping_list"] = ent("todo.shopping_list", "2", friendly_name="Shopping list")
        FakeHA.store["todos"]["todo.shopping_list"] = [
            {"summary": "Milk", "status": "needs_action"},
            {"summary": "Butter", "status": "needs_action"},
        ]
        for eid, state, name in (
            ("sensor.laundry_washer_machine_state", "wash", "Washer Machine state"),
            ("binary_sensor.laundry_washer_running", "on", "Washer Running"),
            ("sensor.laundry_washer_progress", "wash", "Washer Progress"),
            ("sensor.laundry_washer_progress_percent", "40", "Washer Progress percent"),
            ("sensor.laundry_washer_estimated_finish", "6:40 PM", "Washer Estimated finish"),
            ("sensor.laundry_dryer_machine_state", "idle", "Dryer Machine state"),
            ("binary_sensor.laundry_dryer_running", "off", "Dryer Running"),
            ("sensor.laundry_dryer_progress", "idle", "Dryer Progress"),
        ):
            FakeHA.store["states"][eid] = ent(eid, state, friendly_name=name)
        svc.refresh(dt.datetime.now(TZ))
        m = svc.get_model()
        self.assertEqual(m["weather"]["status"], "ok")
        self.assertEqual(m["weather"]["temp"], 36)
        self.assertEqual(m["weather"]["high"], 42)
        self.assertEqual(m["weather"]["low"], 28)
        self.assertEqual(m["todo"]["count"], 2)
        self.assertEqual(m["washer"]["status"], "running")
        self.assertEqual(m["washer"]["percent"], 40)
        self.assertIn(m["dryer"]["status"], ("idle", "running"))
        self.assertNotEqual(m["dryer"].get("state"), "Done / Check laundry")

        # Weather stale after 15 min, laundry still independent.
        svc.source_ok_at["weather"] = int(time.time() * 1000) - 16 * 60 * 1000
        svc.hq["weather"]["status"] = "ok"
        # Force stale by aging last-ok then refreshing with weather fetch failure.
        FakeHA.store["states"].pop("weather.forecast_home")
        svc.refresh(dt.datetime.now(TZ))
        m = svc.get_model()
        self.assertIn(m["weather"]["status"], ("stale", "unavailable", "missing"))
        self.assertEqual(m["todo"]["count"], 2)
        self.assertEqual(m["washer"]["status"], "running")

        # Laundry unavailable never becomes Off/Done.
        for eid in list(FakeHA.store["states"]):
            if "washer" in eid:
                FakeHA.store["states"][eid]["state"] = "unavailable"
        svc.source_ok_at.pop("washer", None)
        svc.refresh(dt.datetime.now(TZ))
        washer = svc.get_model()["washer"]
        self.assertIn(washer["status"], ("unavailable", "unknown", "stale"))
        self.assertNotEqual(washer.get("state"), "Off")
        self.assertNotIn("Done", washer.get("state") or "")

        # Zero appliance/calendar write services.
        write_calls = [c["path"] for c in FakeHA.store["calls"] if re.search(r"/(washer|dryer|oven|calendar/(create|update|delete)|todo/(add|update|remove))", c["path"])]
        self.assertEqual(write_calls, [])
        allowed = [c["path"] for c in FakeHA.store["calls"]]
        for path in allowed:
            self.assertNotIn("/services/washer", path)
            self.assertNotIn("/services/dryer", path)
            self.assertNotIn("create_event", path)

    def test_one_source_down_does_not_hide_others(self):
        srv, svc, data, ha = self._live({"weather_entity": "weather.forecast_home"})
        FakeHA.store["states"]["weather.forecast_home"] = ent(
            "weather.forecast_home", "sunny", temperature=40, temperature_unit="°F"
        )
        FakeHA.store["forecasts"]["weather.forecast_home"] = [{"datetime": dt.datetime.now(TZ).date().isoformat(), "temperature": 44, "templow": 30}]
        # todo entity missing -> shopping unavailable, weather still ok
        svc.refresh(dt.datetime.now(TZ))
        m = svc.get_model()
        self.assertEqual(m["weather"]["status"], "ok")
        self.assertIn(m["todo"]["status"], ("unavailable", "missing", "stale"))
        self.assertFalse(m.get("haStale"))


class TestPrivacyAndUi(unittest.TestCase):
    def test_zero_pii_including_tests(self):
        street = re.compile(r"\b\d{1,5}\s+[A-Z][a-z]+(?:\s+[A-Z][a-z]+)?\s+(?:Street|St\.?|Road|Rd\.?|Avenue|Ave\.?|Lane|Ln\.?|Drive|Dr\.?|Court|Ct\.?|Way|Blvd\.?)\b")
        phone = re.compile(r"\b(?:\+?1[-.\s]?)?(?:\(?\d{3}\)?[-.\s]?)\d{3}[-.\s]?\d{4}\b")
        email = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
        # Assemble the decoder name so this test file does not itself contain a decode call.
        decode_name = "b64" + "decode"
        decode_literal = re.compile(rf"{decode_name}\s*\(\s*(?:[bBrRuU]{{0,2}})(['\"])(?:\\.|(?!\1).)*\1", re.S)
        skip_suffix = {".webp", ".woff2", ".pyc"}
        skip_dirs = {".git", "__pycache__"}
        text_suffixes = {".py", ".js", ".html", ".css", ".json", ".yaml", ".yml", ".md", ".txt"}
        extra_names = {"Dockerfile", "repository.yaml", ".dockerignore"}
        root = BASE.parent
        scanned = 0
        for p in root.rglob("*"):
            if not p.is_file() or any(part in skip_dirs for part in p.parts):
                continue
            if p.suffix.lower() in skip_suffix:
                continue
            if p.suffix.lower() not in text_suffixes and p.name not in extra_names:
                continue
            text = p.read_text(encoding="utf-8", errors="ignore")
            scanned += 1
            self.assertIsNone(street.search(text), f"street address in {p}")
            self.assertIsNone(phone.search(text), f"phone-like number in {p}")
            for hit in email.findall(text):
                low = hit.lower()
                self.assertTrue(
                    "example.com" in low or "noreply" in low,
                    f"email address in {p}: {hit}",
                )
            if p.suffix.lower() == ".py":
                self.assertIsNone(
                    decode_literal.search(text),
                    f"{p} calls {decode_name} on a hardcoded string literal",
                )
        self.assertGreater(scanned, 0, "no text files scanned")

    def test_ui_has_library_favorites_scaler_and_no_fake_controls(self):
        js = (BASE / "src" / "kitchen.js").read_text(encoding="utf-8")
        css = (BASE / "src" / "kitchen.css").read_text(encoding="utf-8")
        self.assertIn("Favorites", js)
        self.assertIn("Sweets/Drinks", js)
        self.assertIn("scaleQty", js)
        self.assertIn("Reset", js)
        self.assertIn("library", js)
        self.assertIn("Done / Check laundry", (BASE / "hq.py").read_text(encoding="utf-8"))
        self.assertNotIn("smoker", js.lower())
        self.assertNotIn("voice", js.lower())
        self.assertIn("min-height:76px", css)
        recipes = json.loads((BASE / "recipes_v2.json").read_text(encoding="utf-8"))
        self.assertEqual(len(recipes), 21)
        multi = [s for r in recipes for p in r["parts"] for s in p["steps"] if len(s.get("timers") or []) > 1]
        self.assertEqual(multi, [])
        blob = json.dumps(recipes, ensure_ascii=False)
        self.assertIn("275°F actual", blob)
        self.assertIn("300°F", blob)
        self.assertIn("≥145°F", blob)
        self.assertNotRegex(blob, "(?i)slow[ -]?" + "cooker|crock" + "[ -]?pots?")
        self.assertIn("≥3 min", blob.replace("at least 3 minutes", "≥3 min") or blob)
        self.assertIn("at least 3 minutes", blob)

    def test_config_optional_entities(self):
        cfg = (BASE / "config.yaml").read_text(encoding="utf-8")
        for key in ("calendar_entity", "weather_entity", "todo_entity", "washer_entity_prefix", "dryer_entity_prefix"):
            self.assertIn(key, cfg)
        self.assertIn('version: "2.3.2"', cfg)

    def test_yaml_safe_load_all_yaml_files(self):
        try:
            import yaml
        except ImportError:
            self.skipTest("PyYAML is required for yaml.safe_load checks")
        root = BASE.parent
        files = list(root.rglob("*.yaml")) + list(root.rglob("*.yml"))
        self.assertTrue(files, "no YAML files found")
        for path in files:
            with path.open(encoding="utf-8") as fh:
                loaded = yaml.safe_load(fh)
            self.assertIsNotNone(loaded, path.name)

    def test_full_guide_sections_for_all_recipes(self):
        details = json.loads((BASE / "recipe_details.json").read_text(encoding="utf-8"))
        recipes = json.loads((BASE / "recipes_v2.json").read_text(encoding="utf-8"))
        self.assertEqual(sorted(details), [r["id"] for r in recipes])
        self.assertEqual(len(details), 21)
        for rec in recipes:
            guide = details[rec["id"]]
            self.assertTrue(guide.get("sections"), rec["id"])
            self.assertEqual(len(guide.get("parts") or []), len(rec["parts"]), rec["id"])
            titles = " ".join(s["title"] for s in guide["sections"]).lower()
            self.assertTrue(guide.get("glance") or "glance" in titles or guide.get("headline"), rec["id"])
        r01 = details["01"]
        blob = json.dumps(r01, ensure_ascii=False)
        for needle in (
            "Master timeline",
            "LG LSGL6335X oven settings",
            "Dry-brine salt calculator",
            "Kitchen safety standards",
            "Contingency plan",
            "mise en place",
            "Leftover reservations",
            "Plating",
            "Equipment allocation",
            "275°F",
            "300°F",
            "Diamond Crystal",
            "2×5 lb + 1×2 lb",
            "≥145°F",
            "stovetop",
        ):
            self.assertIn(needle, blob, needle)
        js = (BASE / "src" / "kitchen.js").read_text(encoding="utf-8")
        self.assertIn("Full Guide", js)
        self.assertIn("Mise en place", js)
        self.assertIn("Oven & Prep", js)
        self.assertIn("Contingency & Plating", js)
        self.assertIn("guideScroll", js)

    def test_dockerfile_copy_sources_exist_and_are_not_dockerignored(self):
        """Every Dockerfile COPY source must be on disk and allowed by .dockerignore."""
        dockerfile = (BASE / "Dockerfile").read_text(encoding="utf-8")
        dockerignore = (BASE / ".dockerignore").read_text(encoding="utf-8")
        sources = _dockerfile_copy_sources(dockerfile)
        self.assertTrue(sources, "Dockerfile has no COPY sources")
        rules = _parse_dockerignore(dockerignore)
        missing = []
        ignored = []
        for src in sources:
            path = BASE / src
            if not path.exists():
                missing.append(src)
                continue
            files = [path] if path.is_file() else [p for p in path.rglob("*") if p.is_file()]
            if path.is_dir() and not files:
                missing.append(src)
                continue
            for file_path in files:
                rel = file_path.relative_to(BASE).as_posix()
                if _dockerignore_excludes(rel, rules):
                    ignored.append(rel)
        self.assertEqual(missing, [], f"COPY sources missing on disk: {missing}")
        self.assertEqual(ignored, [], f"COPY sources excluded by .dockerignore: {ignored}")


def _dockerfile_copy_sources(dockerfile_text):
    sources = []
    for raw in dockerfile_text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if not re.match(r"COPY\s+", line, re.I):
            continue
        tokens = line.split()
        args = [tok for tok in tokens[1:] if not tok.startswith("--")]
        if len(args) < 2:
            continue
        sources.extend(args[:-1])
    return sources


def _parse_dockerignore(text):
    rules = []
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        negated = line.startswith("!")
        pattern = line[1:] if negated else line
        pattern = pattern.strip().lstrip("/")
        if pattern:
            rules.append((pattern, negated))
    return rules


def _dockerignore_excludes(rel_path, rules):
    # Docker applies rules in order; the last match wins. `*` ignores the context
    # unless a later `!` exception re-includes the path.
    excluded = False
    for pattern, negated in rules:
        if _dockerignore_match(pattern, rel_path):
            excluded = not negated
    return excluded


def _dockerignore_match(pattern, rel_path):
    rel_path = rel_path.replace("\\", "/").lstrip("./")
    pat = pattern.rstrip("/")
    if pat in {"*", "**", "**/*"}:
        return True
    if fnmatch.fnmatch(rel_path, pat) or fnmatch.fnmatch(Path(rel_path).name, pat):
        return True
    if rel_path == pat or rel_path.startswith(pat + "/"):
        return True
    if pat.endswith("/**"):
        prefix = pat[:-3]
        return rel_path == prefix or rel_path.startswith(prefix + "/")
    if "**" in pat:
        regex = "^" + re.escape(pat).replace(r"\*\*", ".*").replace(r"\*", "[^/]*") + "$"
        return re.match(regex, rel_path) is not None
    return False


if __name__ == "__main__":
    unittest.main()
