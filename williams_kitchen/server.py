"""Williams Kitchen Nest Hub Display Service (Home Assistant Add-on & standalone Docker).

Key capabilities:
- Serves custom 1024x600 UI at / and Step 0 Touch & Diagnostic Test at /touch-test
- Streams live updates over Server-Sent Events at GET /events (+ 15s heartbeat)
- Preserves REST polling fallback at GET /api/state and GET /api/snapshot
- Persists up to 4 add-on-owned timers and recipe step positions under /data across KeepCast reloads
- Carries serverNow on every model and SSE payload so Hub clock skew cannot corrupt countdowns
- Fires Home Assistant event williams_kitchen_timer_finished (never Nest Hub TTS)
- Auto-detects SUPERVISOR_TOKEN inside Home Assistant OS / Supervised (no long-lived token needed),
  falls back to HA_URL/HA_TOKEN for standalone Docker, or runs cleanly in Preview Mode out of the box.
- Live Recipe Sync: /data/recipes/ overlay, URL pull and token-protected POST /api/recipes/sync
- Zero secrets hardcoded or ever sent to the browser.
"""
import copy
import datetime as dt
import hashlib
import hmac
import ipaddress
import json
import math
import os
import queue
import re
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib import parse, request
from zoneinfo import ZoneInfo

import overlay
from book import compile_book, encode, version
from build import STATIC_TYPES, load, render, render_touch_test, static_path
from hq import (
    CALENDAR_STALE_MS,
    TODO_STALE_MS,
    WEATHER_STALE_MS,
    discover_calendar,
    discover_laundry,
    discover_todo,
    discover_weather,
    laundry_snapshot,
    menu_events_only,
    menu_title,
    parse_forecast_high_low,
    pick_today_menu,
    recipe_categories,
    source_status,
    todo_items,
)

RECIPES_V2 = load("recipes_v2.json")
RECIPE_DETAILS = load("recipe_details.json")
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
# Home event line comes only from calendar summaries that start with "Menu:".
# Missing or unavailable calendars stay blank instead of inventing a holiday title.
TIMER_KEYS = ("timer_one", "timer_two", "timer_three", "timer_four")
MAX_TIMERS = 4
FINISH_KEEP_MS = 86_400_000
HA_STALE_MS = 60_000
EVENT_RETRY_MS = 600_000
TIMER_EVENT = "williams_kitchen_timer_finished"

TZ = ZoneInfo("America/New_York")
DAY = dt.timedelta(days=1)
ROUTES = load("routes.json")
SEED = load("book.json")
PLAN = load("plan.json")
BUNDLED = {"recipes": RECIPES_V2, "details": RECIPE_DETAILS, "plan": PLAN}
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
            # No plan for this day: show an empty menu rather than inventing meals.
            menu.append({"meals": ["", "", ""], "prep": []})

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

        self.display_toggle = (opts.get("display_toggle") or "").strip()
        self.keepcast_screen = (opts.get("keepcast_screen") or "").strip()
        allowed_raw = (opts.get("allowed_clients") or "").strip()
        self.allowed_clients = {x.strip() for x in allowed_raw.split(",") if x.strip()} if allowed_raw else set()

        self.book = SEED
        self.version = version(self.book)
        self.lock = threading.RLock()
        self._init_recipe_sync()
        self.subscribers: list[queue.Queue] = []
        self.raw_ha: dict = {}
        self.ha_ok_at: dict[str, int] = {}
        self.cals = {"meals": [], "family": []}
        self.errors: set[str] = set()
        self.last_diag: dict = {}
        self.last_rev = ""
        self.snapshot: dict = {}
        self.applied_reqs: list[str] = []

        # Add-on-owned timers persisted under /data (HA helpers are display-only if already running)
        self.timers_file = self.data_dir / "timers.json"
        self.resume_file = self.data_dir / "resume.json"
        self.local_timers: list[dict] = self._load_json(self.timers_file, [])
        self.resume_state: dict = self._load_json(self.resume_file, {})
        self.next_timer_id = 101
        self._migrate_timers()
        self.lost_since: int | None = None
        self.ha_lost_since: int | None = None
        self.last_finish_event: dict | None = None

        self.running_low_file = self.data_dir / "running_low.json"
        saved = self._load_json(self.running_low_file, {})
        entries = saved.get("items") if isinstance(saved, dict) else None
        self.running_low = []
        seen = set()
        for item in entries if isinstance(entries, list) else []:
            if not isinstance(item, dict) or not all(isinstance(item.get(k), str) and item[k].strip()
                                                 for k in ("id", "name", "category")):
                continue
            key = item["name"].casefold()
            if key not in seen and isinstance(item.get("addedAt"), int):
                self.running_low.append(item)
                seen.add(key)
        self.favorites_file = self.data_dir / "favorites.json"
        self.checks_file = self.data_dir / "checks.json"
        self.laundry_file = self.data_dir / "laundry.json"
        fav = self._load_json(self.favorites_file, {"ids": []})
        ids = fav.get("ids") if isinstance(fav, dict) else fav
        self.favorites: list[str] = [x for x in (ids or []) if isinstance(x, str) and re.fullmatch(r"\d\d", x)]
        checks = self._load_json(self.checks_file, {})
        self.checks: dict = checks if isinstance(checks, dict) else {}
        laundry = self._load_json(self.laundry_file, {})
        self.laundry_mem: dict = laundry if isinstance(laundry, dict) else {}
        self.states_cache: dict = {}
        self.source_ok_at: dict[str, int] = {}
        self.source_errors: set[str] = set()
        self.hq = {
            "calendar": {"status": "preview", "event": "", "events": []},
            "weather": {},
            "todo": {"status": "preview", "count": 0, "items": []},
            "washer": {"status": "preview", "state": "", "label": "Washer"},
            "dryer": {"status": "preview", "state": "", "label": "Dryer"},
        }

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

    def _ha_api(self, path: str, payload: dict | None = None, want_json: bool = False):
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
        timeout = 8 if path.startswith("states") else 4
        with request.build_opener(request.ProxyHandler({}), _NoRedirect).open(req, timeout=timeout) as r:
            raw = r.read(8 * 1024 * 1024)
            if payload is not None and not want_json:
                return True
            if not raw:
                return {} if (want_json or payload is None) else True
            return json.loads(raw)

    def _ha_service(self, domain: str, service: str, payload: dict):
        """Read-only HA service call that returns a response body. Never used for appliance control."""
        return self._ha_api(f"services/{domain}/{service}?return_response", payload, want_json=True)

    # ---- Live Recipe Sync ----
    def _init_recipe_sync(self) -> None:
        self.recipes_dir = self.data_dir / "recipes"
        self.sync_url = str(self.opts.get("recipe_sync_url") or "").strip()
        self.sync_token = str(self.opts.get("recipe_sync_token") or "").strip()
        try:
            self.sync_interval_min = max(0, int(self.opts.get("recipe_sync_interval_min", 30)))
        except (TypeError, ValueError):
            self.sync_interval_min = 30
        self.apply_lock = threading.Lock()  # one writer/reloader at a time
        self.pulling = threading.Lock()  # one URL pull at a time
        self.push_count = 0
        self.next_pull = time.monotonic()
        self.sync_file = self.data_dir / "recipe_sync.json"
        saved = self._load_json(self.sync_file, {})
        saved = saved if isinstance(saved, dict) else {}
        self.sync_state = {k: saved.get(k) for k in ("lastSync", "lastAttempt", "via", "error")}
        if not (self.sync_url or self.sync_token):
            self.sync_state["error"] = None  # sync switched off: drop the old badge
        self.files_sig = overlay.signature(self.recipes_dir)
        self.catalog = overlay.Catalog(self.recipes_dir, BUNDLED)

    def recipe_sync_status(self) -> dict:
        cat = self.catalog
        return {
            **self.sync_state,
            "source": "synced" if cat.synced else "bundled",
            "error": self.sync_state.get("error") or cat.error,
            "syncing": self.pulling.locked(),
            "urlConfigured": bool(self.sync_url),
        }

    def reload_recipes(self) -> None:
        """Hot-swap the in-memory catalog from disk and recompose the menu (no HA calls)."""
        self.files_sig = overlay.signature(self.recipes_dir)
        cat = overlay.Catalog(self.recipes_dir, BUNDLED)
        with self.lock:
            self.catalog = cat
            if self.snapshot:
                self.snapshot.update(compose_menu(
                    dt.datetime.now(TZ), cat.plan, self.cals["meals"], self.cals["family"],
                    cat.ids, bool(self.opts.get("show_event_titles", False)),
                ))

    def _record_sync(self, via: str, err: str | None) -> None:
        now_ms = int(time.time() * 1000)
        self.sync_state["lastAttempt"] = now_ms
        self.sync_state["error"] = err
        if not err:
            self.sync_state.update(lastSync=now_ms, via=via)
        try:
            self._save_json(self.sync_file, self.sync_state)
        except OSError:
            pass

    def apply_bundle(self, bundle: dict, via: str) -> None:
        """Write an already validated bundle and reload. Caller holds apply_lock."""
        overlay.write_bundle(self.recipes_dir, bundle)
        self.reload_recipes()
        self._record_sync(via, None)

    def push_recipes(self, raw: bytes) -> tuple[int, dict]:
        with self.apply_lock:
            try:
                bundle = overlay.validate_bundle(overlay.parse_json(raw))
                self.apply_bundle(bundle, "push")
                self.push_count += 1
                status, body = 200, {"ok": True, "recipes": len(self.catalog.recipes), "version": self.catalog.version}
            except overlay.BundleError as exc:
                self._record_sync("push", str(exc))
                status, body = 400, {"ok": False, "error": str(exc)}
            except OSError:
                self._record_sync("push", "Could not save recipes")
                status, body = 500, {"ok": False, "error": "Could not save recipes"}
        self.broadcast("state", self.get_state())
        return status, body

    def _pull(self) -> None:
        """Fetch recipe_sync_url and apply it. Caller holds self.pulling; released here."""
        try:
            pushes = self.push_count
            bundle = err = None
            try:
                bundle = overlay.validate_bundle(overlay.parse_json(overlay.fetch(self.sync_url)))
            except overlay.BundleError as exc:
                err = str(exc)
            except Exception:
                err = "Sync failed"
            with self.apply_lock:
                # A push that landed while we were downloading is newer: keep it.
                if pushes == self.push_count:
                    try:
                        if bundle:
                            self.apply_bundle(bundle, "url")
                        else:
                            self._record_sync("url", err)
                    except OSError:
                        self._record_sync("url", "Could not save recipes")
            if self.sync_state.get("error"):
                print(f"Recipe sync failed (keeping last good recipes): {self.sync_state['error']}", flush=True)
        finally:
            self.pulling.release()
            self.broadcast("state", self.get_state())

    def start_pull(self) -> bool:
        """Pull in the background so a slow download never blocks a tap."""
        if not self.sync_url or not self.pulling.acquire(blocking=False):
            return False
        self.next_pull = time.monotonic() + self.sync_interval_min * 60
        threading.Thread(target=self._pull, daemon=True).start()
        return True

    def sync_tick(self) -> None:
        """Called from the background loop: hand-edited overlay files, then scheduled pulls."""
        if overlay.signature(self.recipes_dir) != self.files_sig and self.apply_lock.acquire(blocking=False):
            try:
                self.reload_recipes()
            finally:
                self.apply_lock.release()
            self.broadcast("state", self.get_state())
        if self.sync_interval_min and time.monotonic() >= self.next_pull:
            self.start_pull()

    def refresh_recipes(self) -> str:
        with self.apply_lock:
            self.reload_recipes()
        started = self.start_pull()
        self.broadcast("state", self.get_state())
        return "Refreshing recipes" if started or self.pulling.locked() else "Recipes reloaded"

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
            if t.get("finished_at") is not None and not isinstance(t.get("finished_at"), (int, float)):
                t.pop("finished_at", None)
                changed = True
            self.next_timer_id = max(self.next_timer_id, int(t["id"]) + 1)
            fixed.append(t)
        self.local_timers = fixed
        if changed:
            self._save_json(self.timers_file, self.local_timers)

    def _next_timer_id(self) -> int:
        tid = self.next_timer_id
        self.next_timer_id += 1
        return tid

    def _entity_health(self, ent: str | None) -> str:
        """Return ok, unavailable, stale, or missing for a configured HA entity."""
        if not ent:
            return "missing"
        now_ms = int(time.time() * 1000)
        obj = self.raw_ha.get(ent)
        last_ok = self.ha_ok_at.get(ent)
        failed = ent in self.errors
        if obj is None:
            return "stale" if failed or self.has_ha else "missing"
        state = clean_text(obj.get("state", ""), 32).lower()
        if state in ("unavailable", "unknown", "none", "null", ""):
            return "unavailable"
        if failed or (last_ok is not None and now_ms - last_ok > HA_STALE_MS) or (last_ok is None and failed):
            return "stale"
        if last_ok is None and self.has_ha and failed:
            return "stale"
        return "ok"

    def _oven_snapshot(self) -> dict:
        """Honest LG oven readout: never report Off when the entity is unavailable or HA is stale."""
        st_ent = self.opts.get("range_status")
        md_ent = self.opts.get("range_mode")
        tg_ent = self.opts.get("range_target")
        if not self.has_ha or not (st_ent or md_ent or tg_ent):
            return {"state": "Standby", "mode": "LG range", "target": "", "status": "preview"}

        healths = [self._entity_health(e) for e in (st_ent, md_ent, tg_ent) if e]
        if any(h == "unavailable" for h in healths):
            return {"state": "Oven unavailable", "mode": "", "target": "", "status": "unavailable"}
        if any(h == "stale" for h in healths) or (self.errors and not any(self.ha_ok_at.get(e) for e in (st_ent, md_ent, tg_ent) if e)):
            lost = self.ha_lost_since or int(time.time() * 1000)
            return {"state": "Oven disconnected", "mode": "", "target": "", "status": "stale", "lostAt": lost}

        oven_state = pretty_state(self.raw_ha.get(st_ent, {})) if st_ent else ""
        oven_mode = pretty_state(self.raw_ha.get(md_ent, {})) if md_ent else ""
        oven_target = fmt_temp(self.raw_ha.get(tg_ent, {})) if tg_ent else ""
        raw_state = clean_text((self.raw_ha.get(st_ent) or {}).get("state", ""), 32).lower() if st_ent else ""
        if raw_state in ("off", "idle", "standby") or oven_state.lower() in ("off", "idle", "standby"):
            return {"state": "Off", "mode": oven_mode or "LG range", "target": "", "status": "off"}
        if not oven_state and not oven_target:
            return {"state": "Oven unavailable", "mode": "", "target": "", "status": "unavailable"}
        return {"state": oven_state or "On", "mode": oven_mode or "LG range", "target": oven_target, "status": "ok"}

    def _active_local_timers(self) -> list[dict]:
        return [t for t in self.local_timers if isinstance(t, dict) and isinstance(t.get("id"), int)]

    def _mark_finished_timers(self, now_ms: int) -> None:
        changed = False
        kept = []
        for t in self.local_timers:
            end = int(t.get("end") or 0)
            finished_at = t.get("finished_at")
            if finished_at and now_ms - int(finished_at) > FINISH_KEEP_MS:
                changed = True
                continue
            if end <= now_ms and not finished_at:
                t["finished_at"] = end
                t.setdefault("event_sent", False)
                t.setdefault("event_retry_until", now_ms + EVENT_RETRY_MS)
                changed = True
            kept.append(t)
        if changed:
            self.local_timers = kept
            self._save_json(self.timers_file, self.local_timers)
        self._emit_finish_events(now_ms)

    def _emit_finish_events(self, now_ms: int) -> None:
        dirty = False
        for t in self.local_timers:
            finished_at = t.get("finished_at")
            if not finished_at or t.get("event_sent"):
                continue
            payload = {
                "timer_id": t["id"],
                "label": t.get("label") or "Timer",
                "duration_s": int(t.get("total") or 0),
                "finished_at": int(finished_at),
            }
            sent = False
            if self.has_ha:
                try:
                    self._ha_api(f"events/{TIMER_EVENT}", payload)
                    sent = True
                except Exception:
                    sent = False
            else:
                sent = True  # preview / tests: record locally without HA
            if sent:
                t["event_sent"] = True
                dirty = True
            elif now_ms > int(t.get("event_retry_until") or 0):
                t["event_sent"] = True  # stop retrying after 10 minutes
                dirty = True
            self.last_finish_event = payload
        if dirty:
            self._save_json(self.timers_file, self.local_timers)

    def _unique_label(self, label: str, skip_id: int | None = None) -> str:
        base = clean_text(label, 26) or "Timer"
        names = {clean_text(t.get("label"), 26) for t in self.local_timers if t.get("id") != skip_id}
        if base not in names:
            return base
        n = 2
        while f"{base} {n}" in names:
            n += 1
        return clean_text(f"{base} {n}", 26)

    def _build_timers_payload(self) -> list[dict]:
        timers: list[dict] = []
        now_ms = int(time.time() * 1000)
        self._mark_finished_timers(now_ms)

        # HA timer helpers are shown only if something else already started them.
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
                    timers.append({"id": n, "label": name, "end": end_ms, "total": total or max(1, round((end_ms - now_ms) / 1000)), "ha": ent})
                except Exception:
                    pass
            elif state == "paused" and attrs.get("remaining"):
                rem = _hms_seconds(attrs.get("remaining")) or 0
                timers.append({"id": n, "label": name, "end": now_ms + rem * 1000, "total": total or max(1, rem), "paused": str(attrs["remaining"]), "ha": ent})

        for t in self.local_timers:
            item = {
                "id": t["id"],
                "label": t.get("label", "Timer"),
                "end": int(t["end"]),
                "total": t.get("total", 60),
            }
            if t.get("finished_at"):
                item["finished_at"] = int(t["finished_at"])
            timers.append(item)

        timers.sort(key=lambda t: t.get("end", float("inf")))
        return timers

    def _mark_source(self, name: str, ok: bool) -> None:
        if ok:
            self.source_ok_at[name] = int(time.time() * 1000)
            self.source_errors.discard(name)
        else:
            self.source_errors.add(name)

    def _service_response(self, payload, entity_id: str):
        if not isinstance(payload, dict):
            return payload
        sr = payload.get("service_response")
        if isinstance(sr, dict):
            if entity_id and entity_id in sr:
                return sr[entity_id]
            if len(sr) == 1:
                return next(iter(sr.values()))
            return sr
        return payload

    def _refresh_hq(self, now: dt.datetime) -> None:
        now_ms = int(time.time() * 1000)
        day = now.astimezone(TZ).date().isoformat()
        if not self.has_ha:
            self.hq = {
                "calendar": {"status": "preview", "event": "", "events": []},
                "weather": {"status": "preview", "temp": 36, "text": "Partly cloudy", "high": 42, "low": 28},
                "todo": {"status": "preview", "count": 0, "items": []},
                "washer": {"kind": "washer", "label": "Washer", "status": "preview", "state": "Preview", "detail": ""},
                "dryer": {"kind": "dryer", "label": "Dryer", "status": "preview", "state": "Preview", "detail": ""},
            }
            return

        try:
            states = self._ha_api("states")
            if isinstance(states, list):
                self.states_cache = {str(x.get("entity_id")): x for x in states if isinstance(x, dict) and x.get("entity_id")}
                self.raw_ha.update(self.states_cache)
        except Exception:
            states = None

        cache = self.states_cache or {}
        cal_ent = discover_calendar(
            cache,
            self.opts.get("calendar_entity") or self.opts.get("meals_calendar") or self.opts.get("family_calendar") or "",
        )
        weather_ent = discover_weather(cache, self.opts.get("weather_entity") or self.opts.get("weather") or "")
        todo_ent = discover_todo(cache, self.opts.get("todo_entity") or "")
        washer_ents = discover_laundry(cache, "washer", self.opts.get("washer_entity_prefix") or "")
        dryer_ents = discover_laundry(cache, "dryer", self.opts.get("dryer_entity_prefix") or "")

        # Calendar: calendar.get_events, Menu: only.
        cal = {"status": "missing", "event": "", "events": [], "entity": cal_ent}
        if cal_ent:
            start = now.astimezone(TZ).replace(hour=0, minute=0, second=0, microsecond=0)
            try:
                raw = self._ha_service("calendar", "get_events", {
                    "entity_id": cal_ent,
                    "start_date_time": start.isoformat(),
                    "end_date_time": (start + DAY * 2).isoformat(),
                })
                body = self._service_response(raw, cal_ent)
                events = body.get("events") if isinstance(body, dict) else body
                if not isinstance(events, list):
                    events = []
                menus = menu_events_only(events)
                today = pick_today_menu(menus, day)
                title = menu_title((today or {}).get("summary") or "") if today else ""
                self._mark_source("calendar", True)
                cal = {
                    "status": "ok",
                    "event": title,
                    "events": [{"summary": menu_title(e.get("summary") or ""), "start": e.get("start")} for e in menus[:6]],
                    "entity": cal_ent,
                }
            except Exception:
                self._mark_source("calendar", False)
                last_ok = self.source_ok_at.get("calendar")
                status = source_status(True, True, last_ok, True, now_ms, CALENDAR_STALE_MS)
                cal = {"status": status if status != "ok" else "unavailable", "event": "", "events": [], "entity": cal_ent}
        else:
            cal = {"status": "missing", "event": "", "events": []}
        if cal.get("status") in ("unavailable", "missing", "stale"):
            cal["event"] = ""
        self.hq["calendar"] = cal

        # Weather: current state + weather.get_forecasts for high/low.
        weather = {"status": "missing"}
        if weather_ent:
            try:
                w_obj = self.raw_ha.get(weather_ent) or self._ha_api(f"states/{weather_ent}")
                if isinstance(w_obj, dict):
                    self.raw_ha[weather_ent] = w_obj
                state = clean_text((w_obj or {}).get("state"), 32)
                if state.lower() in ("unavailable", "unknown", ""):
                    self._mark_source("weather", False)
                    weather = {"status": "unavailable" if state.lower() == "unavailable" else "unknown", "label": "Weather unavailable"}
                else:
                    high = low = None
                    try:
                        fc = self._ha_service("weather", "get_forecasts", {"entity_id": weather_ent, "type": "daily"})
                        high, low = parse_forecast_high_low(self._service_response(fc, weather_ent), day)
                    except Exception:
                        high = low = None
                    temp_s = fmt_temp(w_obj, weather=True)
                    temp = None
                    if temp_s:
                        try:
                            temp = int(round(float(temp_s.replace("°", "").strip())))
                        except ValueError:
                            temp = None
                    self._mark_source("weather", True)
                    weather = {
                        "status": "ok",
                        "temp": temp,
                        "text": pretty_state(w_obj),
                        "high": high,
                        "low": low,
                    }
            except Exception:
                self._mark_source("weather", False)
                last_ok = self.source_ok_at.get("weather")
                status = source_status(True, True, last_ok, True, now_ms, WEATHER_STALE_MS)
                weather = {"status": "stale" if status == "stale" else "unavailable", "label": "Weather unavailable"}
        last_ok = self.source_ok_at.get("weather")
        if weather.get("status") == "ok" and last_ok and now_ms - last_ok > WEATHER_STALE_MS:
            weather["status"] = "stale"
            weather["label"] = "Weather stale"
        self.hq["weather"] = weather

        # Shopping list: todo.get_items, read-only.
        todo = {"status": "missing", "count": 0, "items": []}
        if todo_ent:
            try:
                raw = self._ha_service("todo", "get_items", {"entity_id": todo_ent})
                items = todo_items(self._service_response(raw, todo_ent))
                self._mark_source("todo", True)
                todo = {"status": "ok" if items else "empty", "count": len(items), "items": items, "entity": todo_ent}
            except Exception:
                self._mark_source("todo", False)
                last_ok = self.source_ok_at.get("todo")
                status = source_status(True, True, last_ok, True, now_ms, TODO_STALE_MS)
                todo = {"status": "stale" if status == "stale" else "unavailable", "count": 0, "items": [], "label": "List unavailable"}
        self.hq["todo"] = todo

        # LocalThings laundry: state reads only.
        laundry_ok = True
        for kind, ents in (("washer", washer_ents), ("dryer", dryer_ents)):
            for eid in ents.values():
                obj = cache.get(eid) or self.raw_ha.get(eid)
                if obj is None:
                    try:
                        obj = self._ha_api(f"states/{eid}")
                    except Exception:
                        obj = None
                        laundry_ok = False
                if isinstance(obj, dict):
                    self.raw_ha[eid] = obj
            if ents:
                self._mark_source(kind, laundry_ok or any((self.raw_ha.get(e) or {}).get("state") not in (None, "unavailable") for e in ents.values()))
            snap = laundry_snapshot(
                kind, ents, self.raw_ha, self.source_ok_at.get(kind), kind in self.source_errors, now_ms, self.laundry_mem, TZ
            )
            if not ents:
                snap = {"kind": kind, "label": "Washer" if kind == "washer" else "Dryer", "status": "missing", "state": ("Washer" if kind == "washer" else "Dryer") + " unavailable", "detail": "Not found"}
            self.hq[kind] = snap
        try:
            self._save_json(self.laundry_file, self.laundry_mem)
        except Exception:
            pass

    def refresh(self, now: dt.datetime, fetch_cal: bool = False) -> None:
        if self.has_ha:
            tasks: dict[str, str] = {}
            for k in ENTITY_KEYS:
                ent = self.opts.get(k)
                if ent:
                    tasks[ent] = f"states/{ent}"
            w_ent = self.opts.get("weather_entity") or self.opts.get("weather")
            if w_ent:
                tasks[w_ent] = f"states/{w_ent}"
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
                        self.ha_ok_at[key] = int(time.time() * 1000)
                    self.errors.discard(key)
                except Exception:
                    self.errors.add(key)

            with ThreadPoolExecutor(max_workers=8) as pool:
                list(pool.map(fetch_one, tasks.items()))

        composed = compose_menu(
            now,
            self.catalog.plan,
            self.cals["meals"],
            self.cals["family"],
            self.catalog.ids,
            bool(self.opts.get("show_event_titles", False)),
        )

        oven = self._oven_snapshot()
        self._refresh_hq(now)

        light_ent = self.opts.get("light")
        light_state = pretty_state(self.raw_ha.get(light_ent, {})).lower() if (self.has_ha and light_ent) else ""

        # Oven staleness is independent of weather/calendar/todo/laundry failures.
        oven_ents = [self.opts.get(k) for k in ("range_status", "range_mode", "range_target") if self.opts.get(k)]
        oven_failed = bool(oven_ents) and all(e in self.errors for e in oven_ents)
        ha_stale = bool(self.has_ha and (oven.get("status") == "stale" or oven_failed))
        weather = self.hq.get("weather") or {}
        snap = {
            **composed,
            "mode": "live" if self.has_ha else "preview",
            "stale": ha_stale,
            "haStale": ha_stale,
            "weather": weather,
            "oven": oven,
            "hq": copy.deepcopy(self.hq),
            "favorites": list(self.favorites),
            "checks": copy.deepcopy(self.checks),
            "timers": self._build_timers_payload(),
            "light": light_state if light_state in ("on", "off") else "",
            "canLight": bool(self.has_ha and light_ent and self.opts.get("controls", True)),
            "convAuto": bool(self.opts.get("conv_auto_conversion", True)),
            "version": self.version,
        }
        now_ms = int(time.time() * 1000)
        if snap["stale"]:
            self.lost_since = self.lost_since or now_ms
            self.ha_lost_since = self.ha_lost_since or now_ms
        else:
            self.lost_since = None
            self.ha_lost_since = None
        snap["lostSince"] = self.lost_since
        snap["haLostSince"] = self.ha_lost_since
        rev = hashlib.sha256(encode({k: v for k, v in snap.items() if k != "serverNow"})).hexdigest()[:12]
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
            snap["serverNow"] = int(time.time() * 1000)
            snap["now"] = snap["serverNow"]
            return snap

    def _route_target(self, key: str, cat: overlay.Catalog | None = None) -> tuple[str | None, int]:
        cat = cat or self.catalog
        rid = key[:2]
        rec = next((r for r in cat.recipes if r["id"] == rid), None)
        if rec is None:
            return None, 0
        if key in ROUTE_TARGET and rid in cat.stock_ids:
            part = ROUTE_TARGET[key][1]
        else:
            part = ord(key[2]) - ord("a") if len(key) == 3 and "a" <= key[2] <= "z" else 0
        return rid, max(0, min(part, len(rec["parts"]) - 1))

    def _meal_title(self, key: str, cat: overlay.Catalog) -> str:
        """routes.json names the bundled meals; synced recipes use their own titles."""
        rid = self._route_target(key, cat)[0]
        if rid and (key not in ROUTES or rid not in cat.stock_ids):
            rec = next(r for r in cat.recipes if r["id"] == rid)
            return rec.get("short") or rec["title"]
        return ROUTES.get(key, [key])[0]

    def _meal_time(self, rid: str | None, day: str, slot: str) -> str | None:
        if rid == "01" and day == "2026-12-24" and slot == "Dinner":
            return "6:00"
        if rid == "02" and day == "2026-12-25" and slot == "Breakfast":
            return "9:00"
        return None

    def display_model(self) -> dict:
        configured = bool(self.display_toggle or self.keepcast_screen)
        return {"configured": configured,
                "show": configured and self.has_ha and bool(self.opts.get("controls", True))}

    def pause_display(self) -> tuple[int, dict]:
        if not self.opts.get("controls", True):
            return 403, {"ok": False, "error": "Controls disabled"}
        if not self.display_model()["configured"]:
            return 400, {"ok": False, "error": "Display pause is not configured"}
        if not self.has_ha:
            return 503, {"ok": False, "error": "Home Assistant is not configured"}
        try:
            if self.display_toggle:
                if not re.fullmatch(r"[a-z_][a-z0-9_]*\.[a-z0-9_]+", self.display_toggle):
                    return 400, {"ok": False, "error": "Invalid display toggle entity"}
                domain = self.display_toggle.split(".")[0]
                self._ha_api(f"services/{domain}/turn_off", {"entity_id": self.display_toggle})
            else:
                self._ha_api("events/keepcast_command", {"screen": self.keepcast_screen, "action": "pause"})
        except Exception:
            return 502, {"ok": False, "error": "Home Assistant pause request failed"}
        return 200, {"ok": True, "paused": True}

    def get_model(self, full: bool = True) -> dict:
        """Build the v2 UI model. Every payload carries serverNow so the Hub clock cannot skew timers."""
        with self.lock:
            st = self.get_state()
            cat = self.catalog
            low = self.pending_items()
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
            rid, part = self._route_target(key, cat)
            title = self._meal_title(key, cat)
            meal = {"slot": slot, "title": title, "recipe": key if rid else None, "photo": SLOT_PHOTO[slot]}
            t = self._meal_time(rid if rid in cat.stock_ids else None, day, slot)
            if t:
                meal["time"] = t
            meals.append(meal)

        prep = [clean_text(p, 120) for p in (today_menu.get("prep") or [])]
        tonight = prep[0] if prep else ""
        tom_titles = []
        for key in (next_menu.get("meals") or []):
            if key and key != "none" and (key in ROUTES or self._route_target(key, cat)[0]):
                tom_titles.append(self._meal_title(key, cat))
        tomorrow_line = ", ".join(t.replace(" away", "") for t in tom_titles[:3])

        hq = st.get("hq") or self.hq
        weather = hq.get("weather") if isinstance(hq.get("weather"), dict) else None
        if weather and weather.get("status") in ("ok", "preview", "stale") and weather.get("temp") is not None:
            pass
        elif weather and weather.get("status") in ("unavailable", "missing", "unknown", "stale"):
            pass
        else:
            weather = weather or None

        cal = hq.get("calendar") or {}
        event = cal.get("event") or ""

        o = st.get("oven") or {}
        status = str(o.get("status") or "")
        oven = None
        target = str(o.get("target") or "")
        state_txt = str(o.get("state") or "")
        if status == "unavailable":
            oven = {"status": "unavailable", "label": "Oven unavailable", "mode": "", "state": "Oven unavailable"}
        elif status == "stale":
            oven = {"status": "stale", "label": "Oven disconnected", "mode": "", "state": "Oven disconnected", "lostAt": o.get("lostAt") or st.get("haLostSince")}
        elif status == "off" or state_txt.lower() in ("off",):
            oven = {"status": "off", "label": "Off", "mode": o.get("mode") or "Oven", "state": "Off"}
        elif target and state_txt.lower() not in ("off", "idle", "standby"):
            try:
                oven = {"set": int(round(float(target.replace("°F", "").strip()))), "mode": o.get("mode") or "Oven", "state": state_txt or "On", "status": "ok"}
            except ValueError:
                oven = {"status": "unavailable", "label": "Oven unavailable", "state": "Oven unavailable"}
        elif target:
            try:
                oven = {"set": int(round(float(target.replace("°F", "").strip()))), "mode": o.get("mode") or "Oven", "state": state_txt, "status": "ok"}
            except ValueError:
                oven = None

        timers = []
        for t in st.get("timers") or []:
            if isinstance(t.get("id"), int):
                item = {"id": t["id"], "label": t.get("label") or t.get("name") or "Timer", "end": t["end"], "total": t.get("total") or 60}
                if t.get("finished_at"):
                    item["finished_at"] = t["finished_at"]
                if t.get("ha"):
                    item["ha"] = t["ha"]
                timers.append(item)

        hour = dt.datetime.now(TZ).hour
        dark = hour >= 16 or hour < 7
        lights = {"show": bool(st.get("canLight")) and (dark or oven is not None or bool(timers)), "on": st.get("light") == "on"}

        stale = None
        lost_ms = st.get("lostSince") or st.get("haLostSince")
        if (st.get("stale") or st.get("haStale")) and lost_ms:
            stale = dt.datetime.fromtimestamp(lost_ms / 1000, TZ).strftime("%I:%M").lstrip("0")

        routes = {}
        planned = [k for d in menu for k in d.get("meals", []) if k]
        for key in [*ROUTES, *planned]:
            rid, part = self._route_target(key, cat)
            if rid:
                routes[key] = {"recipe": rid, "part": part}

        resume = None
        rs = st.get("resume")
        if isinstance(rs, dict) and rs.get("id") in cat.ids:
            resume = {
                "open": bool(rs.get("open")),
                "recipe": rs.get("recipe") or rs.get("id"),
                "part": rs.get("parts") or ({rs.get("recipe") or rs.get("id"): rs["part"]} if isinstance(rs.get("part"), int) else {}),
                "pos": rs.get("steps") or {},
            }

        model = {
            "day": day,
            "tomorrowDay": tomorrow,
            "weather": weather,
            "event": event,
            "calendar": cal,
            "todo": hq.get("todo") or {},
            "washer": hq.get("washer") or {},
            "dryer": hq.get("dryer") or {},
            "runningLow": {**low, "catalog": cat.pantry},
            "favorites": list(st.get("favorites") or self.favorites),
            "checks": st.get("checks") or self.checks,
            "meals": meals,
            "tonight": tonight,
            "tomorrow": tomorrow_line,
            "prep": prep,
            "oven": oven,
            "lights": lights,
            "display": self.display_model(),
            "timers": timers,
            "stale": stale,
            "haStale": bool(st.get("haStale")),
            "resume": resume,
            "version": st.get("version"),
            "mode": st.get("mode"),
            "convAuto": bool(self.opts.get("conv_auto_conversion", True)),
            "serverNow": int(st.get("serverNow") or time.time() * 1000),
            "emptyMenu": not meals,
            "recipesVersion": cat.version,
            "recipeSync": self.recipe_sync_status(),
        }
        if full:
            recipes = []
            for rec in cat.recipes:
                item = dict(rec)
                item["cats"] = recipe_categories(rec)
                guide = cat.details.get(rec["id"])
                if guide:
                    item["guide"] = guide
                    parts = []
                    for i, part in enumerate(item.get("parts") or []):
                        merged = dict(part)
                        extra = (guide.get("parts") or [None] * (i + 1))
                        info = extra[i] if i < len(extra) and extra[i] else {}
                        if info.get("overview"):
                            merged["overview"] = info["overview"]
                        if info.get("mise"):
                            merged["mise"] = info["mise"]
                        if info.get("ovenNote"):
                            merged["ovenNote"] = info["ovenNote"]
                        parts.append(merged)
                    item["parts"] = parts
                recipes.append(item)
            model["recipes"] = recipes
            model["routes"] = routes
        return model

    def broadcast(self, event: str, data: dict) -> None:
        if event == "state":
            data = self.get_model(full=False)
        elif event == "ping":
            data = dict(data or {})
            data["serverNow"] = int(time.time() * 1000)
        payload = f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False, separators=(',', ':'))}\n\n".encode("utf-8")
        with self.lock:
            for q in self.subscribers:
                try:
                    q.put_nowait(payload)
                except queue.Full:
                    # Skip to the newest update instead of dropping the subscriber.
                    try:
                        while True:
                            q.get_nowait()
                    except queue.Empty:
                        pass
                    try:
                        q.put_nowait(payload)
                    except queue.Full:
                        pass

    def subscribe(self) -> queue.Queue:
        q: queue.Queue = queue.Queue(maxsize=4)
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
        if not isinstance(rid, str) or not re.fullmatch(r"\d\d[a-z]?", rid) or rid[:2] not in self.catalog.ids:
            return False
        parts_in = data.get("part") if isinstance(data.get("part"), dict) else {}
        steps_in = data.get("pos") if isinstance(data.get("pos"), dict) else {}
        ok_key = lambda k: isinstance(k, str) and re.fullmatch(r"\d\d\.\d{1,2}", k)
        ok_val = lambda v: isinstance(v, int) and not isinstance(v, bool) and 0 <= v <= 5000
        parts = {k.split(".")[0]: v for k, v in parts_in.items() if isinstance(k, str) and k[:2] in self.catalog.ids and ok_val(v)}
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

    def pending_items(self):
        with self.lock:
            return {"count": len(self.running_low), "items": list(self.running_low)}

    def update_running_low(self, action, detail, req=None):
        """Serialize sync acknowledgements and taps, committing to disk before publishing."""
        with self.lock:
            if req and req in self.applied_reqs:
                return True, "Already applied"
            items = self.running_low
            if action == "clear":
                updated = []
            elif action == "ack":
                if set(detail) == {"all"} and detail["all"] is True:
                    updated = []
                elif set(detail) in ({"ids"}, {"names"}):
                    field = next(iter(detail))
                    values = detail[field]
                    if not isinstance(values, list) or not all(isinstance(v, str) and v.strip() for v in values):
                        return False, "Expected a list of identifiers"
                    if field == "ids":
                        ids = set(values)
                        updated = [x for x in items if x["id"] not in ids]
                    else:
                        names = {" ".join(v.split()).casefold() for v in values}
                        updated = [x for x in items if x["name"].casefold() not in names]
                else:
                    return False, "Expected ids, names or all"
            elif action == "remove" and "id" in detail:
                if not isinstance(detail["id"], str) or not detail["id"].strip():
                    return False, "Invalid item id"
                updated = [x for x in items if x["id"] != detail["id"]]
            else:
                try:
                    name = overlay.pantry_text(detail.get("name"))
                    category = overlay.pantry_text(detail.get("category", "Custom"))
                    (name + category).encode()
                except (overlay.BundleError, UnicodeError):
                    return False, "Invalid pantry item"
                updated = [x for x in items if x["name"].casefold() != name.casefold()]
                if len(updated) == len(items) and action in ("add", "toggle"):
                    updated.append({"id": uuid.uuid4().hex, "name": name, "category": category,
                                    "addedAt": int(time.time() * 1000)})
                elif action == "add":
                    updated = items

            changed = updated != items
            if changed:
                self._save_json(self.running_low_file, {"items": updated})
                self.running_low = updated
            if req:
                self._remember_req(req)
        if changed:
            self.broadcast("state", {})
        return True, "Running low updated"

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

        req = detail.get("req")
        if isinstance(req, str) and req:
            if req in self.applied_reqs:
                return True, "Already applied"
        else:
            req = None

        if name == "timer.start":
            secs = as_int(detail.get("seconds"), 1, 24 * 3600)
            if secs is None:
                return False, "Timer out of range"
            label = clean_text(detail.get("label"), 26) or "Timer"
            client_id = as_int(detail.get("id"), 5, 10**12)
            now_ms = int(time.time() * 1000)
            end_ms = now_ms + secs * 1000
            client_end = detail.get("end")
            if isinstance(client_end, (int, float)) and not isinstance(client_end, bool):
                # Late retries keep the original end time when it is still plausible.
                if now_ms - 2000 <= int(client_end) <= now_ms + secs * 1000 + 2000:
                    end_ms = int(client_end)
            with self.lock:
                if client_id is not None:
                    existing = next((x for x in self.local_timers if x.get("id") == client_id), None)
                    if existing:
                        if req:
                            self._remember_req(req)
                        return True, "Timer already started"
                if len(self._active_local_timers()) >= MAX_TIMERS:
                    return False, "Four timers are running"
                tid = client_id if client_id is not None else self._next_timer_id()
                self.next_timer_id = max(self.next_timer_id, tid + 1)
                self.local_timers.append({
                    "id": tid,
                    "label": self._unique_label(label),
                    "end": end_ms,
                    "total": secs,
                    "started": now_ms,
                })
                self._save_json(self.timers_file, self.local_timers)
                if req:
                    self._remember_req(req)
            self.refresh(dt.datetime.now(TZ))
            return True, "Timer started"

        if name == "timer.rename":
            tid = as_int(detail.get("id"), 1, 10**12)
            label = clean_text(detail.get("label"), 26)
            if tid is None or not label:
                return False, "Unknown timer"
            with self.lock:
                t = next((x for x in self.local_timers if x.get("id") == tid), None)
                if t is None:
                    return False, "Unknown timer"
                t["label"] = self._unique_label(label, skip_id=tid)
                self._save_json(self.timers_file, self.local_timers)
                if req:
                    self._remember_req(req)
            self.refresh(dt.datetime.now(TZ))
            return True, "Timer renamed"

        if name in ("timer.add", "timer.stop"):
            tid = as_int(detail.get("id"), 1, 10**12)
            if tid is None:
                return False, "Unknown timer"
            if 1 <= tid <= 4:
                local = next((x for x in self.local_timers if x.get("id") == tid), None)
                if local is None:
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
                    if req:
                        self._remember_req(req)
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
                    t.pop("finished_at", None)
                    t.pop("event_sent", None)
                    t.pop("event_retry_until", None)
                self._save_json(self.timers_file, self.local_timers)
                if req:
                    self._remember_req(req)
            self.refresh(dt.datetime.now(TZ))
            return True, "Timer updated"

        if name == "recipes.refresh":
            msg = self.refresh_recipes()
            if req:
                self._remember_req(req)
            return True, msg

        if name == "lights.set":
            return self.handle_action("light_on" if detail.get("on") else "light_off")

        if name in ("running_low_toggle", "running_low_add", "running_low_remove", "running_low_clear"):
            return self.update_running_low(name.removeprefix("running_low_"), detail, req)

        if name == "favorite.toggle":
            rid = detail.get("recipe")
            if isinstance(rid, str) and rid in ROUTES:
                rid = self._route_target(rid)[0] or rid
            if not isinstance(rid, str) or not re.fullmatch(r"\d\d", rid) or rid not in self.catalog.ids:
                return False, "Unknown recipe"
            with self.lock:
                if rid in self.favorites:
                    self.favorites = [x for x in self.favorites if x != rid]
                else:
                    self.favorites.append(rid)
                self._save_json(self.favorites_file, {"ids": self.favorites})
                if req:
                    self._remember_req(req)
            self.broadcast("state", self.get_state())
            return True, "Favorite updated"

        if name == "checks.toggle":
            rid = detail.get("recipe")
            part = detail.get("part", 0)
            idx = detail.get("index")
            if not isinstance(rid, str) or rid not in self.catalog.ids:
                return False, "Unknown recipe"
            if not isinstance(part, int) or not isinstance(idx, int) or idx < 0:
                return False, "Bad ingredient"
            key = f"{rid}.{part}"
            with self.lock:
                cur = list(self.checks.get(key) or [])
                if idx in cur:
                    cur = [x for x in cur if x != idx]
                else:
                    cur.append(idx)
                    cur.sort()
                self.checks[key] = cur
                self._save_json(self.checks_file, self.checks)
                if req:
                    self._remember_req(req)
            self.broadcast("state", self.get_state())
            return True, "Ingredient updated"

        if name == "checks.reset":
            rid = detail.get("recipe")
            part = detail.get("part", 0)
            if not isinstance(rid, str) or rid not in self.catalog.ids or not isinstance(part, int):
                return False, "Unknown recipe"
            key = f"{rid}.{part}"
            with self.lock:
                self.checks.pop(key, None)
                self._save_json(self.checks_file, self.checks)
                if req:
                    self._remember_req(req)
            self.broadcast("state", self.get_state())
            return True, "Ingredients reset"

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
                    parts[rid[:2]] = self._route_target(key)[1]
                return (True, "Opened") if self.save_resume({"recipe": rid, "open": True, "part": parts, "pos": steps}) else (False, "Bad recipe")
            part = detail.get("part", 0)
            step = detail.get("step")
            if not isinstance(part, int) or not isinstance(step, int):
                return False, "Bad step"
            parts[rid[:2]] = part
            steps[f"{rid[:2]}.{part}"] = step
            return (True, "Step saved") if self.save_resume({"recipe": rid, "open": True, "part": parts, "pos": steps}) else (False, "Bad step")

        return False, "Action not allowed"

    def _remember_req(self, req: str) -> None:
        self.applied_reqs.append(req)
        if len(self.applied_reqs) > 64:
            self.applied_reqs = self.applied_reqs[-64:]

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
            if len(self._active_local_timers()) >= MAX_TIMERS:
                return False, "Four timers are running"
            end_ms = int((time.time() + mins * 60) * 1000)
            tlabel = self._unique_label(clean_text(label, 22) or f"{mins}m timer")
            self.local_timers.append({"id": self._next_timer_id(), "label": tlabel, "end": end_ms, "total": mins * 60, "started": int(time.time() * 1000)})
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
                self.sync_tick()
                if time.monotonic() - last_heartbeat >= 15:
                    self.broadcast("ping", {"ts": int(time.time() * 1000), "serverNow": int(time.time() * 1000)})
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

        if path == "/api/running-low":
            return self._send_json(200, app.pending_items())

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
                "recipes": len(app.catalog.recipes),
                "recipesVersion": app.catalog.version,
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
                # First paint already loaded recipes from GET /api/model; keep the SSE hello slim.
                init_frame = f"event: state\ndata: {json.dumps(app.get_model(full=False), ensure_ascii=False, separators=(',', ':'))}\n\n".encode("utf-8")
                self.wfile.write(init_frame)
                self.wfile.flush()
                while True:
                    try:
                        chunk = q.get(timeout=15)
                        self.wfile.write(chunk)
                        self.wfile.flush()
                    except queue.Empty:
                        ping_frame = f"event: ping\ndata: {json.dumps({'ts': int(time.time()*1000), 'serverNow': int(time.time()*1000)})}\n\n".encode("utf-8")
                        self.wfile.write(ping_frame)
                        self.wfile.flush()
            except (BrokenPipeError, ConnectionResetError, OSError):
                pass
            finally:
                app.unsubscribe(q)
            return

        return self._send(404, b"Not found", "text/plain")

    def _recipe_push(self, app: KitchenService):
        """POST /api/recipes/sync: token first, then the (much larger) body."""
        try:
            length = int(self.headers.get("Content-Length", ""))
        except ValueError:
            length = -1
        deny = None
        if not app.sync_token:
            deny = (403, "Recipe push is disabled: set recipe_sync_token")
        else:
            auth = self.headers.get("Authorization", "")
            sent = [auth[7:] if auth[:7].lower() == "bearer " else "", self.headers.get("X-Sync-Token", "")]
            want = app.sync_token.encode("utf-8")
            # http.server decodes headers as latin-1; this recovers the bytes as sent.
            if not any(s and hmac.compare_digest(s.strip().encode("latin-1", "replace"), want) for s in sent):
                deny = (401, "Missing or wrong sync token")
        if not deny and not 0 < length <= overlay.MAX_BYTES:
            deny = (413 if length > 0 else 411, "Body must be 1 byte to 5 MB with Content-Length")
        self.connection.settimeout(30)
        if deny:
            # Drain a reasonable body so the client can read the refusal, then drop the connection.
            self.close_connection = True
            left = min(max(length, 0), overlay.MAX_BYTES)
            while left > 0:
                chunk = self.rfile.read(min(left, 65536))
                if not chunk:
                    break
                left -= len(chunk)
            return self._send_json(deny[0], {"ok": False, "error": deny[1]})
        raw = self.rfile.read(length)
        self.connection.settimeout(None)
        if len(raw) != length:
            self.close_connection = True
            return self._send_json(400, {"ok": False, "error": "Incomplete body"})
        return self._send_json(*app.push_recipes(raw))

    def do_POST(self):
        if not self._check_client():
            return self._send(403, b"Forbidden", "text/plain")
        app: KitchenService = self.server.kitchen
        path = self.path.split("?", 1)[0]
        if path == "/api/recipes/sync":
            return self._recipe_push(app)
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if not 0 < length <= 4096:
                return self._send_json(400, {"ok": False, "error": "Bad body length"})
            data = json.loads(self.rfile.read(length).decode("utf-8"))
            if not isinstance(data, dict):
                return self._send_json(400, {"ok": False, "error": "Expected JSON object"})
        except Exception:
            return self._send_json(400, {"ok": False, "error": "Invalid JSON"})

        if path == "/api/running-low/ack":
            ok, msg = app.update_running_low("ack", data)
            return self._send_json(200 if ok else 400, {"ok": ok, "message": msg, **app.pending_items()})

        if path in ("/api/resume", "/resume"):
            ok = app.save_resume(data)
            return self._send_json(200 if ok else 400, {"ok": ok})

        if path in ("/api/action", "/control"):
            if path == "/api/action" and data.get("action") == "display.pause":
                return self._send_json(*app.pause_display())
            if "name" in data:
                ok, msg = app.handle_ui_action(data.get("name", ""), data.get("detail"))
            else:
                ok, msg = app.handle_action(data.get("action", ""), data.get("label", ""))
            body = {"ok": ok, "message": msg}
            if ok:
                body["model"] = app.get_model(full=False)
            status = 200 if ok else (409 if msg == "Four timers are running" else 400)
            return self._send_json(status, body)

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
    print(f"Williams Kitchen ready on http://0.0.0.0:{port}/ (mode={'live' if svc.has_ha else 'preview'}, recipes={len(svc.catalog.recipes)})", flush=True)
    srv.serve_forever()
