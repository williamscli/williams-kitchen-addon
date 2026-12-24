"""Williams Kitchen Nest Hub Display Service (Home Assistant Add-on & standalone Docker).

Key capabilities:
- Serves custom 1024x600 UI at / and Step 0 Touch & Diagnostic Test at /touch-test
- Streams live updates over Server-Sent Events at GET /events (+ 15s heartbeat)
- Preserves REST polling fallback at GET /api/state and GET /api/snapshot
- Persists active timers and recipe step positions server-side across KeepCast reloads
- Auto-detects SUPERVISOR_TOKEN inside Home Assistant OS / Supervised (no long-lived token needed),
  falls back to HA_URL/HA_TOKEN for standalone Docker, or runs cleanly in Preview Mode out of the box.
- Zero secrets hardcoded or ever sent to the browser.
"""
import copy
import datetime as dt
import hashlib
import ipaddress
import json
import math
import os
import queue
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib import parse, request
from zoneinfo import ZoneInfo

from book import compile_book, encode, version
from build import load, render, render_touch_test

TZ = ZoneInfo("America/New_York")
DAY = dt.timedelta(days=1)
ROUTES = load("routes.json")
SEED = load("book.json")
PLAN = load("plan.json")
SLOTS = ["breakfast", "lunch", "dinner"]
ENTITY_KEYS = (
    "weather",
    "range_status",
    "range_mode",
    "range_target",
    "timer_one",
    "timer_two",
    "timer_three",
    "timer_four",
    "light",
)


def parse_local(val) -> dt.datetime:
    if isinstance(val, dict):
        val = val.get("dateTime") or val.get("date")
    if not isinstance(val, str):
        raise ValueError("Invalid datetime")
    obj = dt.datetime.fromisoformat(val.replace("Z", "+00:00"))
    return obj.astimezone(TZ) if obj.tzinfo else obj.replace(tzinfo=TZ)


def clean_text(x, limit: int = 78) -> str:
    return " ".join(str(x or "").split())[:limit]


def fmt_temp(obj: dict, weather: bool = False) -> str:
    attrs = obj.get("attributes", {})
    unit = attrs.get("temperature_unit") if weather else attrs.get("unit_of_measurement")
    raw = attrs.get("temperature") if weather else obj.get("state")
    try:
        num = float(raw)
    except (TypeError, ValueError):
        return ""
    if unit in ("°C", "C"):
        num = num * 1.8 + 32
    elif unit not in ("°F", "F"):
        return ""
    if not math.isfinite(num) or not -150 < num < 1200:
        return ""
    return f"{round(num)}{'°' if weather else '°F'}"


def pretty_state(obj: dict) -> str:
    s = clean_text(obj.get("state", ""), 32)
    if s.lower() in ("unknown", "unavailable", "none", "null", ""):
        return ""
    return s.replace("_", " ").replace("-", " ").capitalize()


def load_options(data_dir: Path) -> dict:
    opts: dict = {}
    opt_file = data_dir / "options.json"
    if opt_file.is_file():
        try:
            opts = json.loads(opt_file.read_text(encoding="utf-8"))
        except Exception:
            opts = {}
    # Env overrides for Docker / local testing
    if os.environ.get("HA_URL"):
        opts["ha_url"] = os.environ["HA_URL"]
    if os.environ.get("HA_TOKEN"):
        opts["ha_token"] = os.environ["HA_TOKEN"]
    if os.environ.get("SUPERVISOR_TOKEN") and not opts.get("ha_token"):
        opts["ha_url"] = opts.get("ha_url") or "http://supervisor/core"
        opts["ha_token"] = os.environ["SUPERVISOR_TOKEN"]
    opts.setdefault("controls", True)
    opts.setdefault("conv_auto_conversion", True)
    opts.setdefault("preview_fallback", True)
    return opts


def compose_menu(now: dt.datetime, plan: dict, meals_events: list, family_events: list, book: dict, show_titles: bool) -> dict:
    base = now.astimezone(TZ).replace(hour=0, minute=0, second=0, microsecond=0)
    stop = base + DAY * 2
    menu = []
    for i in range(2):
        iso = (base + i * DAY).date().isoformat()
        if iso in plan:
            menu.append(copy.deepcopy(plan[iso]))
        else:
            # Outside the holiday schedule window: keep a clean default menu preview
            menu.append({"meals": ["11", "12", "01"] if i == 0 else ["02a", "13", "02b"], "prep": []})

    events = []
    for ev in meals_events:
        try:
            start = parse_local(ev.get("start"))
            end = parse_local(ev.get("end"))
        except Exception:
            continue
        summary = clean_text(ev.get("summary"), 78)
        m = re.fullmatch(r"(breakfast|lunch|dinner|prep|thaw)\s*:\s*(.+)", summary, re.I)
        if not m:
            continue
        slot, value = m[1].lower(), m[2].strip()
        for i in (0, 1):
            if start >= base + DAY * (i + 1) or end <= base + DAY * i:
                continue
            if slot in ("prep", "thaw"):
                line = ("Fridge-thaw " if slot == "thaw" else "") + value
                if line not in menu[i]["prep"]:
                    menu[i]["prep"].append(line)
            else:
                k = value.split()[0].lower()
                if k in ROUTES or k[:2] in book:
                    menu[i]["meals"][SLOTS.index(slot)] = k

    for ev in family_events:
        try:
            start = parse_local(ev.get("start"))
            end = parse_local(ev.get("end"))
        except Exception:
            continue
        if end <= now or start >= stop:
            continue
        title = clean_text(ev.get("summary")) if show_titles else "Family event"
        raw_start = ev.get("start")
        all_day = ("date" in raw_start) if isinstance(raw_start, dict) else (isinstance(raw_start, str) and len(raw_start) == 10)
        when = "All day" if all_day else ("Now" if start <= now else start.strftime("%I:%M %p").lstrip("0"))
        if start.date() > base.date():
            when = "Tomorrow · " + when
        events.append((all_day, start, [when, title or "Family event"]))

    events.sort(key=lambda x: (max(base.date(), x[1].date()), x[0], x[1]))
    return {"day": base.date().isoformat(), "menu": menu, "events": [e[2] for e in events[:8]]}


class _NoRedirect(request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


class KitchenService:
    def __init__(self, opts: dict, config_dir: Path, data_dir: Path):
        self.opts = opts
        self.config_dir = Path(config_dir)
        self.data_dir = Path(data_dir)
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.ha_url = (opts.get("ha_url") or "").rstrip("/")
        self.ha_token = opts.get("ha_token") or ""
        self.has_ha = bool(self.ha_url and self.ha_token)

        allowed_raw = (opts.get("allowed_clients") or "").strip()
        self.allowed_clients = {x.strip() for x in allowed_raw.split(",") if x.strip()} if allowed_raw else set()

        self.book = SEED
        self.version = version(self.book)
        self.plan = PLAN
        self.lock = threading.RLock()
        self.subscribers: list[queue.Queue] = []
        self.raw_ha: dict = {}
        self.cals = {"meals": [], "family": []}
        self.errors: set[str] = set()
        self.last_diag: dict = {}
        self.last_rev = ""
        self.snapshot: dict = {}

        # Server-side persistent local timers (for preview mode or when HA timers aren't wired)
        self.timers_file = self.data_dir / "timers.json"
        self.resume_file = self.data_dir / "resume.json"
        self.local_timers: list[dict] = self._load_json(self.timers_file, [])
        self.resume_state: dict = self._load_json(self.resume_file, {})

        self.touch_html = render_touch_test()
        self.refresh(dt.datetime.now(TZ), fetch_cal=False)
        self.index_html = render(self.book, self.get_state())

    def _load_json(self, path: Path, default):
        if path.is_file():
            try:
                return json.loads(path.read_text(encoding="utf-8"))
            except Exception:
                return default
        return default

    def _save_json(self, path: Path, obj) -> None:
        tmp = path.with_suffix(".tmp")
        tmp.write_bytes(encode(obj))
        os.replace(tmp, path)

    def is_allowed(self, ip_str: str) -> bool:
        if self.allowed_clients:
            return ip_str in self.allowed_clients
        try:
            ip = ipaddress.ip_address(ip_str)
            return ip.is_loopback or ip.is_private or ip.is_link_local
        except ValueError:
            return False

    def _ha_api(self, path: str, payload: dict | None = None):
        if not self.has_ha:
            raise RuntimeError("HA not configured")
        headers = {
            "Authorization": "Bearer " + self.ha_token,
            "Content-Type": "application/json",
        }
        req = request.Request(
            f"{self.ha_url}/api/{path}",
            headers=headers,
            data=None if payload is None else encode(payload),
        )
        with request.build_opener(request.ProxyHandler({}), _NoRedirect).open(req, timeout=4) as r:
            if payload is not None:
                return True
            return json.loads(r.read(1024 * 1024))

    def _scan_recipes(self) -> None:
        folder = self.config_dir / "recipes"
        if not folder.is_dir() or (self.config_dir / "sync-in-progress").exists():
            return
        try:
            updated = compile_book(folder, SEED)
            v = version(updated)
            if v != self.version:
                with self.lock:
                    self.book = updated
                    self.version = v
                    self.index_html = render(self.book, self.get_state())
        except Exception as exc:
            print(f"Recipe sync skipped (retaining last good copy): {exc}", flush=True)

    def _build_timers_payload(self) -> list[dict]:
        timers: list[dict] = []
        # HA timers first if configured
        for k in ("timer_one", "timer_two", "timer_three", "timer_four"):
            ent = self.opts.get(k)
            if not ent or ent not in self.raw_ha:
                continue
            obj = self.raw_ha[ent]
            attrs = obj.get("attributes", {})
            state = clean_text(obj.get("state", ""), 16).lower()
            name = clean_text(attrs.get("friendly_name", ent), 26)
            if state == "active" and attrs.get("finishes_at"):
                try:
                    end_ms = int(parse_local(attrs["finishes_at"]).timestamp() * 1000)
                    timers.append({"id": ent, "name": name, "end": end_ms})
                except Exception:
                    pass
            elif state == "paused" and attrs.get("remaining"):
                timers.append({"id": ent, "name": name, "paused": str(attrs["remaining"])})

        # Add server-side local countdown timers (keep up to 24h after finish until dismissed)
        now_ms = int(time.time() * 1000)
        kept = [t for t in self.local_timers if t.get("end", 0) > now_ms - 86_400_000]
        if len(kept) != len(self.local_timers):
            self.local_timers = kept
            self._save_json(self.timers_file, kept)
        for t in self.local_timers:
            timers.append(dict(t))

        timers.sort(key=lambda t: t.get("end", float("inf")))
        return timers[:4]

    def refresh(self, now: dt.datetime, fetch_cal: bool = False) -> None:
        if self.has_ha:
            tasks: dict[str, str] = {}
            for k in ENTITY_KEYS:
                ent = self.opts.get(k)
                if ent:
                    tasks[ent] = f"states/{ent}"
            if fetch_cal:
                start = now.astimezone(TZ).replace(hour=0, minute=0, second=0, microsecond=0)
                q = parse.urlencode({"start": start.isoformat(), "end": (start + DAY * 2).isoformat()})
                for ck, opt_name in (("meals", "meals_calendar"), ("family", "family_calendar")):
                    ent = self.opts.get(opt_name)
                    if ent:
                        tasks[f"cal:{ck}"] = f"calendars/{ent}?{q}"

            def fetch_one(item):
                key, path = item
                try:
                    res = self._ha_api(path)
                    if key.startswith("cal:"):
                        if isinstance(res, list):
                            self.cals[key[4:]] = res
                    elif isinstance(res, dict):
                        self.raw_ha[key] = res
                    self.errors.discard(key)
                except Exception:
                    self.errors.add(key)

            with ThreadPoolExecutor(max_workers=8) as pool:
                list(pool.map(fetch_one, tasks.items()))

        composed = compose_menu(
            now,
            self.plan,
            self.cals["meals"],
            self.cals["family"],
            self.book,
            bool(self.opts.get("show_event_titles", False)),
        )

        # Weather
        w_ent = self.opts.get("weather")
        if self.has_ha and w_ent and w_ent in self.raw_ha:
            w_obj = self.raw_ha[w_ent]
            weather = {"temp": fmt_temp(w_obj, weather=True), "condition": pretty_state(w_obj), "city": "Tewksbury"}
        else:
            weather = {"temp": "36°", "condition": "Partly cloudy", "city": "Tewksbury"} if not self.has_ha else {}

        # Oven (LG ThinQ reports set temp, mode, and state — never live cavity probe)
        st_ent = self.opts.get("range_status")
        md_ent = self.opts.get("range_mode")
        tg_ent = self.opts.get("range_target")
        if self.has_ha and (st_ent or md_ent or tg_ent):
            oven_state = pretty_state(self.raw_ha.get(st_ent, {})) if st_ent else ""
            oven_mode = pretty_state(self.raw_ha.get(md_ent, {})) if md_ent else ""
            oven_target = fmt_temp(self.raw_ha.get(tg_ent, {})) if tg_ent else ""
            if oven_state.lower() in ("off", "idle", "standby"):
                oven_target = ""
            oven = {"state": oven_state or "Standby", "mode": oven_mode or "LG LSGL6335X", "target": oven_target}
        else:
            oven = {"state": "Standby", "mode": "LG LSGL6335X", "target": ""}

        if not self.has_ha and not composed["events"]:
            composed["events"] = [["All day", "Christmas Eve Dinner · Family"]]

        light_ent = self.opts.get("light")
        light_state = pretty_state(self.raw_ha.get(light_ent, {})).lower() if (self.has_ha and light_ent) else ""

        snap = {
            **composed,
            "mode": "live" if self.has_ha else "preview",
            "stale": bool(self.has_ha and len(self.errors) > 0 and not self.raw_ha),
            "weather": weather,
            "oven": oven,
            "timers": self._build_timers_payload(),
            "light": light_state if light_state in ("on", "off") else "",
            "canLight": bool(self.has_ha and light_ent and self.opts.get("controls", True)),
            "convAuto": bool(self.opts.get("conv_auto_conversion", True)),
            "version": self.version,
        }
        rev = hashlib.sha256(encode(snap)).hexdigest()[:12]
        with self.lock:
            changed = rev != self.last_rev
            self.last_rev = rev
            self.snapshot = snap
        if changed:
            self.broadcast("state", self.get_state())

    def get_state(self) -> dict:
        with self.lock:
            snap = copy.deepcopy(self.snapshot)
            snap["resume"] = copy.deepcopy(self.resume_state) if self.resume_state else None
            snap["now"] = int(time.time() * 1000)
            return snap

    def broadcast(self, event: str, data: dict) -> None:
        payload = f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False, separators=(',', ':'))}\n\n".encode("utf-8")
        with self.lock:
            alive: list[queue.Queue] = []
            for q in self.subscribers:
                try:
                    q.put_nowait(payload)
                    alive.append(q)
                except queue.Full:
                    pass
            self.subscribers = alive

    def subscribe(self) -> queue.Queue:
        q: queue.Queue = queue.Queue(maxsize=12)
        with self.lock:
            self.subscribers.append(q)
        return q

    def unsubscribe(self, q: queue.Queue) -> None:
        with self.lock:
            if q in self.subscribers:
                self.subscribers.remove(q)

    def save_resume(self, data: dict) -> bool:
        rid = data.get("id")
        pos = data.get("pos", 0)
        is_open = bool(data.get("open", False))
        if not isinstance(rid, str) or not re.fullmatch(r"\d\d[a-z]?", rid) or rid[:2] not in self.book:
            return False
        if not isinstance(pos, int) or pos < 0 or pos > 5000:
            return False
        self.resume_state = {
            "id": rid,
            "pos": pos,
            "open": is_open,
            "v": self.version,
            "at": int(time.time() * 1000),
        }
        self._save_json(self.resume_file, self.resume_state)
        return True

    def handle_action(self, action: str, label: str = "") -> tuple[bool, str]:
        if not isinstance(action, str):
            return False, "Invalid action"
        if action == "timer_dismiss":
            self.local_timers = []
            self._save_json(self.timers_file, self.local_timers)
            self.refresh(dt.datetime.now(TZ))
            return True, "Timers cleared"

        m = re.fullmatch(r"timer_(\d{1,3})", action)
        if m:
            mins = int(m.group(1))
            if not 1 <= mins <= 240:
                return False, "Timer out of range"
            # Try an idle HA timer first if configured & connected
            if self.has_ha and self.opts.get("controls", True):
                for k in ("timer_one", "timer_two", "timer_three", "timer_four"):
                    ent = self.opts.get(k)
                    if not ent:
                        continue
                    try:
                        if clean_text(self._ha_api(f"states/{ent}").get("state", "")).lower() == "idle":
                            self._ha_api("services/timer/start", {"entity_id": ent, "duration": mins * 60})
                            self.refresh(dt.datetime.now(TZ))
                            return True, f"Started {mins}m HA timer"
                    except Exception:
                        pass
            # Fallback to persistent server-side timer
            end_ms = int((time.time() + mins * 60) * 1000)
            tlabel = clean_text(label, 22) or f"{mins}m timer"
            tid = f"local-{int(time.time() * 1000)}"
            self.local_timers.append({"id": tid, "name": tlabel, "end": end_ms})
            self.local_timers = self.local_timers[-4:]
            self._save_json(self.timers_file, self.local_timers)
            self.refresh(dt.datetime.now(TZ))
            return True, f"Started {mins}m timer"

        if action in ("light_on", "light_off") and self.has_ha and self.opts.get("light") and self.opts.get("controls", True):
            try:
                svc = "turn_on" if action == "light_on" else "turn_off"
                self._ha_api(f"services/light/{svc}", {"entity_id": self.opts["light"]})
                self.refresh(dt.datetime.now(TZ))
                return True, f"Light {svc.replace('turn_', '')}"
            except Exception:
                return False, "Light command failed"

        return False, "Action not allowed"

    def record_ping(self, data: dict) -> bool:
        self.last_diag = {
            "at": int(time.time() * 1000),
            "page": clean_text(data.get("page", ""), 24),
            "w": data.get("w"),
            "h": data.get("h"),
            "fps": data.get("fps"),
            "taps": data.get("taps"),
            "lastEvent": clean_text(data.get("lastEvent", ""), 24),
            "latencyMs": data.get("latencyMs"),
            "ua": clean_text(data.get("ua", ""), 180),
        }
        print(f"Hub diagnostic ping: {self.last_diag['w']}x{self.last_diag['h']} fps={self.last_diag['fps']} taps={self.last_diag['taps']} evt={self.last_diag['lastEvent']}", flush=True)
        return True

    def background_loop(self) -> None:
        count = 0
        last_heartbeat = time.monotonic()
        while True:
            try:
                fetch_cal = (count % 30 == 0)
                if fetch_cal:
                    self._scan_recipes()
                self.refresh(dt.datetime.now(TZ), fetch_cal=fetch_cal)
                if time.monotonic() - last_heartbeat >= 15:
                    self.broadcast("ping", {"ts": int(time.time() * 1000)})
                    last_heartbeat = time.monotonic()
            except Exception as exc:
                print(f"Background refresh error: {exc}", flush=True)
            count += 1
            time.sleep(5)


class KitchenHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):
        pass

    def _send(self, status: int, body: bytes = b"", content_type: str = "text/html; charset=utf-8"):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        if body:
            self.wfile.write(body)

    def _send_json(self, status: int, obj: dict):
        self._send(status, encode(obj), "application/json; charset=utf-8")

    def _check_client(self) -> bool:
        return self.server.kitchen.is_allowed(self.client_address[0])

    def do_GET(self):
        if not self._check_client():
            return self._send(403, b"Forbidden", "text/plain")
        app: KitchenService = self.server.kitchen
        path = self.path.split("?", 1)[0]

        if path == "/favicon.ico":
            return self._send(204, b"", "image/x-icon")

        if path in ("/", "/index.html"):
            state = app.get_state()
            with app.lock:
                book_ref = app.book
            return self._send(200, render(book_ref, state))

        if path in ("/touch-test", "/touch-test.html"):
            return self._send(200, app.touch_html)

        if path in ("/api/state", "/api/snapshot", "/state"):
            return self._send_json(200, app.get_state())

        if path == "/api/health":
            return self._send_json(200, {
                "ok": True,
                "mode": "live" if app.has_ha else "preview",
                "recipes": len(app.book),
                "version": app.version,
                "lastDiag": app.last_diag,
            })

        if path in ("/events", "/api/events"):
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream; charset=utf-8")
            self.send_header("Cache-Control", "no-cache, no-store")
            self.send_header("Connection", "keep-alive")
            self.send_header("X-Accel-Buffering", "no")
            self.end_headers()

            q = app.subscribe()
            try:
                init_frame = f"event: state\ndata: {json.dumps(app.get_state(), ensure_ascii=False, separators=(',', ':'))}\n\n".encode("utf-8")
                self.wfile.write(init_frame)
                self.wfile.flush()
                while True:
                    try:
                        chunk = q.get(timeout=15)
                        self.wfile.write(chunk)
                        self.wfile.flush()
                    except queue.Empty:
                        ping_frame = f"event: ping\ndata: {json.dumps({'ts': int(time.time()*1000)})}\n\n".encode("utf-8")
                        self.wfile.write(ping_frame)
                        self.wfile.flush()
            except (BrokenPipeError, ConnectionResetError, OSError):
                pass
            finally:
                app.unsubscribe(q)
            return

        return self._send(404, b"Not found", "text/plain")

    def do_POST(self):
        if not self._check_client():
            return self._send(403, b"Forbidden", "text/plain")
        app: KitchenService = self.server.kitchen
        path = self.path.split("?", 1)[0]
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if not 0 < length <= 4096:
                return self._send_json(400, {"ok": False, "error": "Bad body length"})
            data = json.loads(self.rfile.read(length).decode("utf-8"))
            if not isinstance(data, dict):
                return self._send_json(400, {"ok": False, "error": "Expected JSON object"})
        except Exception:
            return self._send_json(400, {"ok": False, "error": "Invalid JSON"})

        if path in ("/api/resume", "/resume"):
            ok = app.save_resume(data)
            return self._send_json(200 if ok else 400, {"ok": ok})

        if path in ("/api/action", "/control"):
            ok, msg = app.handle_action(data.get("action", ""), data.get("label", ""))
            return self._send_json(200 if ok else 400, {"ok": ok, "message": msg})

        if path == "/api/ping":
            ok = app.record_ping(data)
            return self._send_json(200, {"ok": ok})

        return self._send_json(404, {"ok": False, "error": "Not found"})


def create_server(host: str = "0.0.0.0", port: int = 8099, data_dir: Path | None = None, config_dir: Path | None = None) -> tuple[ThreadingHTTPServer, KitchenService]:
    d_dir = Path(data_dir or os.environ.get("KITCHEN_DATA", "/data"))
    c_dir = Path(config_dir or os.environ.get("KITCHEN_CONFIG", "/config"))
    opts = load_options(d_dir)
    service = KitchenService(opts, c_dir, d_dir)
    server = ThreadingHTTPServer((host, port), KitchenHandler)
    server.daemon_threads = True
    server.kitchen = service
    return server, service


if __name__ == "__main__":
    port = int(os.environ.get("KITCHEN_PORT", "8099"))
    srv, svc = create_server(port=port)
    t = threading.Thread(target=svc.background_loop, daemon=True)
    t.start()
    print(f"Williams Kitchen ready on http://0.0.0.0:{port}/ (mode={'live' if svc.has_ha else 'preview'}, recipes={len(svc.book)})", flush=True)
    srv.serve_forever()
