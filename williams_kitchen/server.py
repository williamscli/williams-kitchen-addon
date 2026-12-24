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
from build import STATIC_TYPES, load, render, render_touch_test, static_path

RECIPES_V2 = load("recipes_v2.json")
SLOT_NAMES = ["Breakfast", "Lunch", "Dinner"]
SLOT_PHOTO = {"Breakfast": "breakfast", "Lunch": "lunch", "Dinner": "dinner"}
# Meal-plan route key -> (recipe id, part index to open on). Parts follow Claude's v2 recipe model.
ROUTE_TARGET = {
    "02a": ("02", 0), "02b": ("02", 3),
    "03a": ("03", 0), "03b": ("03", 3),
    "04a": ("04", 0), "04b": ("04", 1),
    "05a": ("05", 0), "05b": ("05", 1),
    "06a": ("06", 0), "06b": ("06", 2),
    "07a": ("07", 0),
    "09a": ("09", 0),
    "10a": ("10", 0), "10b": ("10", 0), "10c": ("10", 1),
}
EVENT_BY_DAY = {
    "2026-12-24": "Christmas Eve dinner",
    "2026-12-25": "Christmas Day",
    "2026-12-31": "New Year's Eve",
    "2027-01-01": "New Year's Day",
}
TIMER_KEYS = ("timer_one", "timer_two", "timer_three", "timer_four")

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


def _hms_seconds(val) -> int:
    """HA timer duration strings look like '0:10:00'."""
    try:
        parts = [float(x) for x in str(val or "").split(":")]
    except ValueError:
        return 0
    secs = 0.0
    for p in parts:
        secs = secs * 60 + p
    return int(round(secs)) if parts and str(val or "").strip() else 0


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
        self.next_timer_id = 101
        self._migrate_timers()
        self.recipes_v2 = RECIPES_V2
        self.lost_since: int | None = None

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

    def _migrate_timers(self) -> None:
        """Give every server timer a small integer id and a total length (v2 dial/progress model)."""
        changed = False
        fixed = []
        for t in self.local_timers if isinstance(self.local_timers, list) else []:
            if not isinstance(t, dict) or not isinstance(t.get("end"), (int, float)):
                changed = True
                continue
            t = dict(t)
            if not isinstance(t.get("id"), int):
                t["id"] = self._next_timer_id()
                changed = True
            t["label"] = clean_text(t.get("label") or t.get("name") or "Timer", 26)
            if not isinstance(t.get("total"), (int, float)) or t["total"] <= 0:
                t["total"] = max(1, round((t["end"] - t.get("started", t["end"] - 60000)) / 1000))
                changed = True
            self.next_timer_id = max(self.next_timer_id, t["id"] + 1)
            fixed.append(t)
        self.local_timers = fixed
        if changed:
            self._save_json(self.timers_file, self.local_timers)

    def _next_timer_id(self) -> int:
        tid = self.next_timer_id
        self.next_timer_id += 1
        return tid

    def _build_timers_payload(self) -> list[dict]:
        timers: list[dict] = []
        # HA timers first if configured (fixed ids 1-4 by slot)
        for n, k in enumerate(TIMER_KEYS, start=1):
            ent = self.opts.get(k)
            if not ent or ent not in self.raw_ha:
                continue
            obj = self.raw_ha[ent]
            attrs = obj.get("attributes", {})
            state = clean_text(obj.get("state", ""), 16).lower()
            name = clean_text(attrs.get("friendly_name", ent), 26)
            total = _hms_seconds(attrs.get("duration")) or 0
            if state == "active" and attrs.get("finishes_at"):
                try:
                    end_ms = int(parse_local(attrs["finishes_at"]).timestamp() * 1000)
                    timers.append({"id": n, "label": name, "end": end_ms, "total": total or max(1, round((end_ms - time.time() * 1000) / 1000)), "ha": ent})
                except Exception:
                    pass
            elif state == "paused" and attrs.get("remaining"):
                rem = _hms_seconds(attrs.get("remaining")) or 0
                timers.append({"id": n, "label": name, "end": int(time.time() * 1000) + rem * 1000, "total": total or max(1, rem), "paused": str(attrs["remaining"]), "ha": ent})

        # Server-side local countdown timers (kept up to 24 h after finishing until dismissed)
        now_ms = int(time.time() * 1000)
        kept = [t for t in self.local_timers if t.get("end", 0) > now_ms - 86_400_000]
        if len(kept) != len(self.local_timers):
            self.local_timers = kept
            self._save_json(self.timers_file, kept)
        for t in self.local_timers:
            timers.append({"id": t["id"], "label": t.get("label", "Timer"), "end": int(t["end"]), "total": t.get("total", 60)})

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
        if snap["stale"]:
            self.lost_since = self.lost_since or int(time.time() * 1000)
        else:
            self.lost_since = None
        snap["lostSince"] = self.lost_since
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

    def _route_target(self, key: str) -> tuple[str | None, int]:
        if key in ROUTE_TARGET:
            return ROUTE_TARGET[key]
        rid = key[:2]
        if any(r["id"] == rid for r in self.recipes_v2):
            return rid, 0
        return None, 0

    def _recipe(self, rid: str) -> dict | None:
        return next((r for r in self.recipes_v2 if r["id"] == rid), None)

    def _meal_time(self, rid: str | None, day: str, slot: str) -> str | None:
        if rid == "01" and day == "2026-12-24" and slot == "Dinner":
            return "6:00"
        if rid == "02" and day == "2026-12-25" and slot == "Breakfast":
            return "9:00"
        return None

    def get_model(self) -> dict:
        """Build the Claude v2 UI model from live state. `now` is deliberately omitted in production."""
        st = self.get_state()
        day = st.get("day") or dt.datetime.now(TZ).date().isoformat()
        tomorrow = (dt.date.fromisoformat(day) + DAY).isoformat()
        menu = st.get("menu") or [{}, {}]
        today_menu = menu[0] if menu else {}
        next_menu = menu[1] if len(menu) > 1 else {}

        meals = []
        for i, key in enumerate((today_menu.get("meals") or ["", "", ""])[:3]):
            slot = SLOT_NAMES[i]
            if not key or key in ("none",):
                continue
            rid, part = self._route_target(key)
            title = ROUTES.get(key, [key])[0]
            if key == "away":
                rid = None
            meal = {"slot": slot, "title": title, "recipe": key if rid else None, "photo": SLOT_PHOTO[slot]}
            t = self._meal_time(rid, day, slot)
            if t:
                meal["time"] = t
            meals.append(meal)

        prep = [clean_text(p, 120) for p in (today_menu.get("prep") or [])]
        tonight = prep[0] if prep else ""
        tom_titles = []
        for key in (next_menu.get("meals") or []):
            if key and key in ROUTES and key != "none":
                tom_titles.append(ROUTES[key][0])
        tomorrow_line = ", ".join(t.replace(" away", "") for t in tom_titles[:3])

        # Weather (always deg F on the Hub)
        w = st.get("weather") or {}
        weather = None
        if w.get("temp"):
            try:
                weather = {"temp": int(round(float(str(w["temp"]).replace("°", "").strip()))), "text": w.get("condition", "")}
            except ValueError:
                weather = None

        events = st.get("events") or []
        if self.opts.get("show_event_titles") and events:
            event = events[0][1]
        else:
            event = EVENT_BY_DAY.get(day, events[0][1] if events and events[0][1] != "Family event" else "")

        o = st.get("oven") or {}
        oven = None
        target = str(o.get("target") or "")
        state_txt = str(o.get("state") or "")
        if target and state_txt.lower() not in ("off", "idle", "standby"):
            try:
                oven = {"set": int(round(float(target.replace("°F", "").strip()))), "mode": o.get("mode") or "Oven", "state": state_txt or "On"}
            except ValueError:
                oven = None
        elif target:
            try:
                oven = {"set": int(round(float(target.replace("°F", "").strip()))), "mode": o.get("mode") or "Oven", "state": state_txt}
            except ValueError:
                oven = None

        timers = []
        for t in st.get("timers") or []:
            if isinstance(t.get("id"), int):
                timers.append({"id": t["id"], "label": t.get("label") or t.get("name") or "Timer", "end": t["end"], "total": t.get("total") or 60})

        hour = dt.datetime.now(TZ).hour
        dark = hour >= 16 or hour < 7
        lights = {"show": bool(st.get("canLight")) and (dark or oven is not None or bool(timers)), "on": st.get("light") == "on"}

        stale = None
        if st.get("stale") and st.get("lostSince"):
            stale = dt.datetime.fromtimestamp(st["lostSince"] / 1000, TZ).strftime("%I:%M").lstrip("0")

        routes = {}
        for key in ROUTES:
            rid, part = self._route_target(key)
            if rid:
                routes[key] = {"recipe": rid, "part": part}

        resume = None
        rs = st.get("resume")
        if isinstance(rs, dict) and rs.get("id"):
            resume = {
                "open": bool(rs.get("open")),
                "recipe": rs.get("recipe") or rs.get("id"),
                "part": rs.get("parts") or ({rs.get("recipe") or rs.get("id"): rs["part"]} if isinstance(rs.get("part"), int) else {}),
                "pos": rs.get("steps") or {},
            }

        return {
            "recipes": self.recipes_v2,
            "routes": routes,
            "day": day,
            "tomorrowDay": tomorrow,
            "weather": weather,
            "event": event,
            "meals": meals,
            "tonight": tonight,
            "tomorrow": tomorrow_line,
            "prep": prep,
            "oven": oven,
            "lights": lights,
            "timers": timers,
            "stale": stale,
            "resume": resume,
            "version": st.get("version"),
            "mode": st.get("mode"),
        }

    def broadcast(self, event: str, data: dict) -> None:
        if event == "state":
            data = self.get_model()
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
        rid = data.get("recipe") or data.get("id")
        is_open = bool(data.get("open", False))
        if not isinstance(rid, str) or not re.fullmatch(r"\d\d[a-z]?", rid) or rid[:2] not in self.book:
            return False
        parts_in = data.get("part") if isinstance(data.get("part"), dict) else {}
        steps_in = data.get("pos") if isinstance(data.get("pos"), dict) else {}
        ok_key = lambda k: isinstance(k, str) and re.fullmatch(r"\d\d\.\d{1,2}", k)
        ok_val = lambda v: isinstance(v, int) and not isinstance(v, bool) and 0 <= v <= 5000
        parts = {k.split(".")[0]: v for k, v in parts_in.items() if isinstance(k, str) and k[:2] in self.book and ok_val(v)}
        if isinstance(data.get("part"), int) and ok_val(data["part"]):
            parts[rid[:2]] = data["part"]
        steps = {k: v for k, v in steps_in.items() if ok_key(k) and ok_val(v)}
        if isinstance(data.get("pos"), int) and ok_val(data["pos"]):
            steps[f"{rid[:2]}.0"] = data["pos"]
        self.resume_state = {
            "id": rid[:2],
            "recipe": rid[:2],
            "parts": parts,
            "steps": steps,
            "open": is_open,
            "v": self.version,
            "at": int(time.time() * 1000),
        }
        self._save_json(self.resume_file, self.resume_state)
        self.broadcast("state", self.get_state())
        return True

    # ---- Claude v2 UI actions: {name, detail} ----
    def handle_ui_action(self, name: str, detail) -> tuple[bool, str]:
        detail = detail if isinstance(detail, dict) else {}
        if not isinstance(name, str):
            return False, "Invalid action"

        def as_int(v, lo, hi):
            if isinstance(v, bool):
                return None
            try:
                n = int(v)
            except (TypeError, ValueError):
                return None
            return n if lo <= n <= hi else None

        if name == "timer.start":
            secs = as_int(detail.get("seconds"), 1, 24 * 3600)
            if secs is None:
                return False, "Timer out of range"
            label = clean_text(detail.get("label"), 26) or "Timer"
            # Prefer an idle HA timer for whole-minute timers when controls are enabled
            if secs % 60 == 0 and self.has_ha and self.opts.get("controls", True):
                for k in TIMER_KEYS:
                    ent = self.opts.get(k)
                    if not ent:
                        continue
                    try:
                        if clean_text(self._ha_api(f"states/{ent}").get("state", "")).lower() == "idle":
                            self._ha_api("services/timer/start", {"entity_id": ent, "duration": secs})
                            self.refresh(dt.datetime.now(TZ))
                            return True, "Started HA timer"
                    except Exception:
                        pass
            now_ms = int(time.time() * 1000)
            with self.lock:
                self.local_timers.append({"id": self._next_timer_id(), "label": label, "end": now_ms + secs * 1000, "total": secs, "started": now_ms})
                running = sorted(self.local_timers, key=lambda t: t["end"])
                self.local_timers = running[-4:] if len(running) > 4 else self.local_timers
                self._save_json(self.timers_file, self.local_timers)
            self.refresh(dt.datetime.now(TZ))
            return True, "Timer started"

        if name in ("timer.add", "timer.stop"):
            tid = as_int(detail.get("id"), 1, 10**9)
            if tid is None:
                return False, "Unknown timer"
            if 1 <= tid <= 4:
                ent = self.opts.get(TIMER_KEYS[tid - 1])
                if not (ent and self.has_ha and self.opts.get("controls", True)):
                    return False, "Unknown timer"
                try:
                    if name == "timer.stop":
                        self._ha_api("services/timer/cancel", {"entity_id": ent})
                    else:
                        add = as_int(detail.get("seconds"), 1, 24 * 3600)
                        if add is None:
                            return False, "Bad duration"
                        cur = self._ha_api(f"states/{ent}")
                        rem = _hms_seconds(cur.get("attributes", {}).get("remaining")) or 0
                        self._ha_api("services/timer/start", {"entity_id": ent, "duration": rem + add})
                except Exception:
                    return False, "HA timer command failed"
                self.refresh(dt.datetime.now(TZ))
                return True, "HA timer updated"
            with self.lock:
                t = next((x for x in self.local_timers if x.get("id") == tid), None)
                if t is None:
                    return False, "Unknown timer"
                if name == "timer.stop":
                    self.local_timers = [x for x in self.local_timers if x.get("id") != tid]
                else:
                    add = as_int(detail.get("seconds"), 1, 24 * 3600)
                    if add is None:
                        return False, "Bad duration"
                    now_ms = int(time.time() * 1000)
                    t["end"] = max(int(t["end"]), now_ms) + add * 1000
                    t["total"] = max(int(t.get("total") or 0), round((t["end"] - now_ms) / 1000))
                self._save_json(self.timers_file, self.local_timers)
            self.refresh(dt.datetime.now(TZ))
            return True, "Timer updated"

        if name == "lights.set":
            return self.handle_action("light_on" if detail.get("on") else "light_off")

        if name in ("recipe.open", "recipe.step", "home"):
            with self.lock:
                rs = dict(self.resume_state) if isinstance(self.resume_state, dict) else {}
            parts = dict(rs.get("parts") or {})
            steps = dict(rs.get("steps") or {})
            if name == "home":
                rid = rs.get("recipe") or rs.get("id") or "01"
                return (True, "Home") if self.save_resume({"recipe": rid, "open": False, "part": parts, "pos": steps}) else (False, "Bad resume")
            rid = detail.get("recipe")
            if isinstance(rid, str) and rid in ROUTES:
                rid = self._route_target(rid)[0] or rid
            if not isinstance(rid, str):
                return False, "Unknown recipe"
            if name == "recipe.open":
                key = detail.get("recipe")
                if isinstance(key, str) and key in ROUTE_TARGET:
                    parts[rid[:2]] = ROUTE_TARGET[key][1]
                return (True, "Opened") if self.save_resume({"recipe": rid, "open": True, "part": parts, "pos": steps}) else (False, "Bad recipe")
            part = detail.get("part", 0)
            step = detail.get("step")
            if not isinstance(part, int) or not isinstance(step, int):
                return False, "Bad step"
            parts[rid[:2]] = part
            steps[f"{rid[:2]}.{part}"] = step
            return (True, "Step saved") if self.save_resume({"recipe": rid, "open": True, "part": parts, "pos": steps}) else (False, "Bad step")

        return False, "Action not allowed"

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
            self.local_timers.append({"id": self._next_timer_id(), "label": tlabel, "end": end_ms, "total": mins * 60, "started": int(time.time() * 1000)})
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
            return self._send(200, render(None, None))

        if path in ("/touch-test", "/touch-test.html"):
            return self._send(200, app.touch_html)

        if path in ("/api/state", "/api/snapshot", "/state"):
            return self._send_json(200, app.get_state())

        if path == "/api/model":
            return self._send_json(200, app.get_model())

        target = static_path(path)
        if target is not None:
            if not target.is_file():
                return self._send(404, b"Not found", "text/plain")
            ctype = STATIC_TYPES.get(target.suffix.lower(), "application/octet-stream")
            return self._send(200, target.read_bytes(), ctype)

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
                init_frame = f"event: state\ndata: {json.dumps(app.get_model(), ensure_ascii=False, separators=(',', ':'))}\n\n".encode("utf-8")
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
            if "name" in data:
                ok, msg = app.handle_ui_action(data.get("name", ""), data.get("detail"))
            else:
                ok, msg = app.handle_action(data.get("action", ""), data.get("label", ""))
            body = {"ok": ok, "message": msg}
            if ok:
                body["model"] = app.get_model()
            return self._send_json(200 if ok else 400, body)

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
