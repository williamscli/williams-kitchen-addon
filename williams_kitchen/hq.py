"""Kitchen HQ v2.2.0 helpers: read-only Home Assistant parsing, favorites, and US scaling.

All Home Assistant access here is read-only. Callers may query calendar.get_events,
weather.get_forecasts, todo.get_items, and entity states. Never operate appliances
or write calendar/todo items.
"""
from __future__ import annotations

import datetime as dt
import math
import re
from fractions import Fraction
from zoneinfo import ZoneInfo

WEATHER_STALE_MS = 15 * 60 * 1000
LAUNDRY_STALE_MS = 5 * 60 * 1000
TODO_STALE_MS = 15 * 60 * 1000
CALENDAR_STALE_MS = 15 * 60 * 1000

DONE_WORDS = ("complete", "completed", "done", "finished", "finish", "end", "ended")
IDLE_WORDS = ("off", "idle", "standby", "stop", "stopped", "pause", "paused", "ready")
UNAVAILABLE_WORDS = ("unavailable", "unknown", "none", "null", "")

FRAC_GLYPHS = {
    "½": Fraction(1, 2),
    "¼": Fraction(1, 4),
    "¾": Fraction(3, 4),
    "⅓": Fraction(1, 3),
    "⅔": Fraction(2, 3),
    "⅛": Fraction(1, 8),
    "⅜": Fraction(3, 8),
    "⅝": Fraction(5, 8),
    "⅞": Fraction(7, 8),
}
FRAC_TO_GLYPH = {v: k for k, v in FRAC_GLYPHS.items()}
SCALE_UNITS = (
    "fl oz", "cups", "cup", "tbsp", "tablespoons", "tablespoon", "tsp", "teaspoons", "teaspoon",
    "lb", "pounds", "pound", "oz", "qt", "quarts", "quart",
)
UNIT_CANON = {
    "cups": "cups", "cup": "cup",
    "tbsp": "tbsp", "tablespoons": "tbsp", "tablespoon": "tbsp",
    "tsp": "tsp", "teaspoons": "tsp", "teaspoon": "tsp",
    "lb": "lb", "pounds": "lb", "pound": "lb",
    "oz": "oz", "fl oz": "fl oz",
    "qt": "qt", "quarts": "qt", "quart": "qt",
}

LAUNDRY_FIELDS = (
    ("machine_state", ("machine_state", "machine state", "job_state", "job state")),
    ("running", ("running",)),
    ("progress", ("progress", "job_progress", "cycle")),
    ("progress_percent", ("progress_percent", "progress percent", "progress_pct")),
    ("completion_time", ("completion_time", "completion time")),
    ("estimated_finish", ("estimated_finish", "estimated finish", "finish_time")),
)


def clean_text(x, limit: int = 78) -> str:
    return " ".join(str(x or "").split())[:limit]


def is_unavailable_state(val) -> bool:
    return clean_text(val, 32).lower() in UNAVAILABLE_WORDS


def source_status(has_ha: bool, configured: bool, last_ok: int | None, failed: bool, now_ms: int, stale_ms: int, entity_state: str | None = None) -> str:
    """Independent freshness for one HA source. Preview (no HA) is 'preview'."""
    if not has_ha:
        return "preview"
    if not configured:
        return "missing"
    if entity_state is not None and is_unavailable_state(entity_state):
        return "unavailable"
    if last_ok is None:
        return "unavailable" if failed else "missing"
    if now_ms - last_ok > stale_ms:
        return "stale"
    if failed and now_ms - last_ok > stale_ms:
        return "stale"
    return "ok"


def menu_events_only(events: list) -> list[dict]:
    """Keep only calendar events whose summary starts with 'Menu:'."""
    kept = []
    for ev in events or []:
        if not isinstance(ev, dict):
            continue
        summary = clean_text(ev.get("summary") or ev.get("title") or "", 120)
        if summary.startswith("Menu:"):
            kept.append(ev)
    return kept


def menu_title(summary: str) -> str:
    text = clean_text(summary, 120)
    if text.startswith("Menu:"):
        text = text[5:].strip()
    return text


def pick_today_menu(events: list, day: str) -> dict | None:
    """Return the first Menu: event that falls on `day` (YYYY-MM-DD), else None."""
    for ev in menu_events_only(events):
        start = ev.get("start")
        raw = start.get("dateTime") or start.get("date") if isinstance(start, dict) else start
        stamp = str(raw or "")
        if stamp.startswith(day) or (len(stamp) >= 10 and stamp[:10] == day):
            return ev
        # All-day events sometimes use date only on start.
        if isinstance(start, dict) and str(start.get("date") or "").startswith(day):
            return ev
    return None


def discover_weather(states: dict, configured: str = "") -> str:
    if configured:
        return configured
    for eid in sorted(states):
        if eid.startswith("weather."):
            return eid
    return ""


def discover_calendar(states: dict, configured: str = "") -> str:
    if configured:
        return configured
    preferred = []
    others = []
    for eid, obj in states.items():
        if not eid.startswith("calendar."):
            continue
        name = (eid + " " + clean_text((obj or {}).get("attributes", {}).get("friendly_name"), 80)).lower()
        if any(k in name for k in ("menu", "meal", "kitchen", "family")):
            preferred.append(eid)
        else:
            others.append(eid)
    return (sorted(preferred) or sorted(others) or [""])[0]


def discover_todo(states: dict, configured: str = "") -> str:
    if configured:
        return configured
    scored = []
    for eid, obj in states.items():
        if not eid.startswith("todo."):
            continue
        name = (eid + " " + clean_text((obj or {}).get("attributes", {}).get("friendly_name"), 80)).lower()
        score = 0
        if "shop" in name or "grocery" in name:
            score += 3
        if "kitchen" in name:
            score += 1
        scored.append((-score, eid))
    scored.sort()
    return scored[0][1] if scored else ""


def _entity_blob(eid: str, obj: dict) -> str:
    attrs = (obj or {}).get("attributes") or {}
    return (eid + " " + clean_text(attrs.get("friendly_name"), 80)).lower().replace("-", "_")


def _match_field(blob: str, aliases: tuple[str, ...]) -> bool:
    return any(alias.replace(" ", "_") in blob.replace(" ", "_") for alias in aliases)


def discover_laundry(states: dict, kind: str, prefix: str = "") -> dict[str, str]:
    """Map LocalThings washer/dryer fields to entity ids. kind is 'washer' or 'dryer'."""
    found: dict[str, str] = {}
    prefix = (prefix or "").strip().lower()
    kind = kind.lower()
    for eid, obj in (states or {}).items():
        blob = _entity_blob(eid, obj if isinstance(obj, dict) else {})
        if prefix:
            if not (eid.lower().startswith(prefix) or blob.startswith(prefix) or prefix in blob):
                continue
        elif kind not in blob:
            continue
        # Prefer the more specific progress_percent before progress.
        for field, aliases in LAUNDRY_FIELDS:
            if field in found:
                continue
            if field == "progress" and _match_field(blob, ("progress_percent", "progress percent", "progress_pct")):
                continue
            if _match_field(blob, aliases):
                found[field] = eid
    return found


def _num(val):
    try:
        n = float(str(val).replace("%", "").strip())
    except (TypeError, ValueError):
        return None
    return n if math.isfinite(n) else None


def _truthy_running(obj: dict | None) -> bool | None:
    if not obj:
        return None
    state = clean_text(obj.get("state"), 32).lower()
    if state in UNAVAILABLE_WORDS:
        return None
    if state in ("on", "true", "running", "active", "1"):
        return True
    if state in ("off", "false", "idle", "0"):
        return False
    return None


def _explicit_done(*texts: str) -> bool:
    for text in texts:
        low = clean_text(text, 48).lower().replace("_", " ")
        if not low or low in UNAVAILABLE_WORDS:
            continue
        if any(re.search(r"\b" + w + r"\b", low) for w in DONE_WORDS):
            return True
    return False


def finish_clock(value, tz: dt.tzinfo | None = None) -> str:
    """A finish time as a local clock time such as '11:34 AM', or '' when there is none.

    ISO-8601 timestamps are converted to `tz`; one without an offset is already local.
    A value that is already a clock time is kept. Anything else is dropped, so raw
    timestamps and countdowns never reach the screen.
    """
    text = clean_text(value, 64)
    if re.match(r"\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}", text):
        tz = tz or ZoneInfo("America/New_York")
        try:
            when = dt.datetime.fromisoformat(re.sub(r"[Zz]$", "+00:00", text))
            when = when.astimezone(tz) if when.tzinfo else when
        except (ValueError, OverflowError):
            return ""
        return when.strftime("%I:%M %p").lstrip("0")
    text = re.sub(r"^(done|finish(es|ed)?)( at)? ", "", text, flags=re.I)
    clock = r"((today|tonight|tomorrow) (at )?)?([01]?\d|2[0-3]):[0-5]\d( ?[ap]\.?m\.?)?"
    return text if re.fullmatch(clock, text, flags=re.I) else ""


def laundry_snapshot(kind: str, entities: dict[str, str], raw: dict, last_ok: int | None, failed: bool, now_ms: int, memory: dict, tz: dt.tzinfo | None = None) -> dict:
    """Honest washer/dryer readout. Never invent Off/Done when the source is missing."""
    label = "Washer" if kind == "washer" else "Dryer"
    mem = memory.setdefault(kind, {"running": False, "saw_progress": False, "done": False})
    if not entities:
        return {"kind": kind, "label": label, "status": "missing", "state": label + " unavailable", "detail": "Not found"}

    healths = []
    objs = {}
    for field, eid in entities.items():
        obj = raw.get(eid)
        objs[field] = obj
        if obj is None:
            healths.append("missing")
            continue
        st = clean_text(obj.get("state"), 32).lower()
        if st in ("unavailable",):
            healths.append("unavailable")
        elif st in ("unknown", "none", "null", ""):
            healths.append("unknown")
        else:
            healths.append("ok")

    if last_ok is None and (failed or all(h != "ok" for h in healths)):
        status = "unavailable" if any(h == "unavailable" for h in healths) or failed else "unknown"
        word = "unavailable" if status == "unavailable" else "unknown"
        return {"kind": kind, "label": label, "status": status, "state": f"{label} {word}", "detail": "No reading"}
    if last_ok is not None and now_ms - last_ok > LAUNDRY_STALE_MS:
        return {"kind": kind, "label": label, "status": "stale", "state": f"{label} stale", "detail": "Last reading is stale"}
    if all(h in ("unavailable", "missing") for h in healths):
        return {"kind": kind, "label": label, "status": "unavailable", "state": f"{label} unavailable", "detail": "Check the machine"}
    if all(h in ("unknown", "missing", "unavailable") for h in healths):
        return {"kind": kind, "label": label, "status": "unknown", "state": f"{label} unknown", "detail": "State unknown"}

    machine = clean_text((objs.get("machine_state") or {}).get("state"), 40)
    progress = clean_text((objs.get("progress") or {}).get("state"), 40)
    pct_raw = (objs.get("progress_percent") or {}).get("state")
    pct = _num(pct_raw)
    running_flag = _truthy_running(objs.get("running"))
    finish = next(filter(None, (finish_clock((objs.get(f) or {}).get("state"), tz) for f in ("estimated_finish", "completion_time"))), "")
    if is_unavailable_state(machine):
        machine = ""
    if is_unavailable_state(progress):
        progress = ""

    active_progress = bool(pct and pct > 0) or (progress and progress.lower() not in IDLE_WORDS + DONE_WORDS + UNAVAILABLE_WORDS)
    running = bool(running_flag) or (machine and machine.lower() not in IDLE_WORDS + DONE_WORDS + UNAVAILABLE_WORDS and not _explicit_done(machine))
    if running or active_progress:
        mem["running"] = True
        mem["saw_progress"] = mem["saw_progress"] or bool(active_progress or (pct is not None and pct > 0) or running)
        mem["done"] = False

    done = _explicit_done(machine, progress)
    if not done and mem.get("running") and mem.get("saw_progress") and running_flag is False and not running:
        done = True
    if done:
        mem["done"] = True
        mem["running"] = False
        return {
            "kind": kind, "label": label, "status": "done",
            "state": "Done / Check laundry", "detail": machine or progress or "Complete",
            "percent": int(pct) if pct is not None else None, "finish": finish,
        }

    if running or running_flag:
        detail_bits = []
        if pct is not None:
            detail_bits.append(f"{int(round(pct))}%")
        if finish:
            detail_bits.append("Done " + finish)
        return {
            "kind": kind, "label": label, "status": "running",
            "state": "Running",
            "detail": " · ".join(detail_bits) or (progress or machine or "Cycle active"),
            "percent": int(round(pct)) if pct is not None else None,
            "finish": finish,
            "progress": progress or machine,
        }

    raw_state = machine or progress
    if raw_state:
        pretty = raw_state.replace("_", " ").replace("-", " ")
        low = pretty.lower()
        shown = "Off" if low in ("off",) else ("Idle" if low in ("idle", "standby", "ready") else pretty.capitalize())
        mem["running"] = False
        return {"kind": kind, "label": label, "status": "idle", "state": shown, "detail": label, "percent": int(pct) if pct is not None else None}

    if running_flag is False:
        mem["running"] = False
        return {"kind": kind, "label": label, "status": "idle", "state": "Idle", "detail": label}

    return {"kind": kind, "label": label, "status": "unknown", "state": f"{label} unknown", "detail": "State unknown"}


def parse_forecast_high_low(forecast_payload, day: str) -> tuple[int | None, int | None]:
    forecasts = []
    if isinstance(forecast_payload, dict):
        forecasts = forecast_payload.get("forecast") or forecast_payload.get("forecasts") or []
        if not forecasts:
            # service_response keyed by entity
            for val in forecast_payload.values():
                if isinstance(val, dict) and (val.get("forecast") or val.get("forecasts")):
                    forecasts = val.get("forecast") or val.get("forecasts")
                    break
    elif isinstance(forecast_payload, list):
        forecasts = forecast_payload
    high = low = None
    for item in forecasts or []:
        if not isinstance(item, dict):
            continue
        stamp = str(item.get("datetime") or item.get("datetime") or "")
        if day and stamp and not stamp.startswith(day) and day not in stamp:
            # still accept the first daily item if dates are missing
            if high is None and low is None and not stamp:
                pass
            elif stamp[:10] != day:
                continue
        t_hi = item.get("temperature")
        t_lo = item.get("templow")
        unit = item.get("temperature_unit") or ""
        def to_f(v):
            n = _num(v)
            if n is None:
                return None
            if unit in ("°C", "C"):
                n = n * 1.8 + 32
            return int(round(n))
        high = to_f(t_hi) if t_hi is not None else high
        low = to_f(t_lo) if t_lo is not None else low
        if high is not None or low is not None:
            break
    return high, low


def todo_items(payload) -> list[dict]:
    items = []
    raw_items = []
    if isinstance(payload, dict):
        if isinstance(payload.get("items"), list):
            raw_items = payload["items"]
        else:
            for val in payload.values():
                if isinstance(val, dict) and isinstance(val.get("items"), list):
                    raw_items = val["items"]
                    break
                if isinstance(val, list):
                    raw_items = val
                    break
    elif isinstance(payload, list):
        raw_items = payload
    for it in raw_items:
        if not isinstance(it, dict):
            continue
        status = clean_text(it.get("status") or "needs_action", 24).lower()
        if status in ("completed", "done"):
            continue
        summary = clean_text(it.get("summary") or it.get("item") or "", 80)
        if summary:
            items.append({"summary": summary, "status": status or "needs_action"})
    return items


def _parse_number_token(tok: str) -> Fraction | None:
    tok = (tok or "").strip()
    if not tok:
        return None
    if tok in FRAC_GLYPHS:
        return FRAC_GLYPHS[tok]
    m = re.fullmatch(r"(\d+)([½¼¾⅓⅔⅛⅜⅝⅞])", tok)
    if m:
        return Fraction(int(m.group(1))) + FRAC_GLYPHS[m.group(2)]
    m = re.fullmatch(r"(\d+)\s+(\d+)/(\d+)", tok)
    if m:
        return Fraction(int(m.group(1))) + Fraction(int(m.group(2)), int(m.group(3)))
    m = re.fullmatch(r"(\d+)/(\d+)", tok)
    if m:
        return Fraction(int(m.group(1)), int(m.group(2)))
    try:
        if re.fullmatch(r"\d+(?:\.\d+)?", tok):
            return Fraction(tok)
    except Exception:
        return None
    return None


def format_us_amount(value: Fraction) -> str:
    if value <= 0:
        return "0"
    whole = int(value)
    frac = value - whole
    if frac == 0:
        return str(whole)
    # Snap to common kitchen fractions.
    candidates = [Fraction(0)] + list(FRAC_GLYPHS.values()) + [Fraction(1)]
    best = min(candidates, key=lambda c: abs(c - frac))
    if best == 1:
        whole += 1
        best = Fraction(0)
    glyph = FRAC_TO_GLYPH.get(best, "")
    if best == 0:
        return str(whole)
    if whole == 0:
        return glyph or str(best)
    return f"{whole}{glyph}" if glyph else f"{whole} {best.numerator}/{best.denominator}"


_COUNT_UNITS = (
    "fl oz", "cups", "cup", "tbsp", "tablespoons", "tablespoon", "tsp", "teaspoons", "teaspoon",
    "lb", "pounds", "pound", "oz", "qt", "quarts", "quart",
    "cloves", "clove", "slices", "slice", "sprigs", "sprig", "large", "medium", "small",
    "meatballs", "rolls", "roll", "pieces", "piece", "leaves", "leaf", "lemons", "lemon",
    "limes", "lime", "cakes", "cake", "tortillas", "tortilla", "cans", "can", "bags", "bag",
)
_QTY_RE = re.compile(
    r"(?P<num>(?:\d+\s+\d+/\d+)|(?:\d+[½¼¾⅓⅔⅛⅜⅝⅞])|(?:\d+/\d+)|(?:\d+(?:\.\d+)?)|[½¼¾⅓⅔⅛⅜⅝⅞])"
    r"(?P<range>\s*[–-]\s*(?:(?:\d+\s+\d+/\d+)|(?:\d+[½¼¾⅓⅔⅛⅜⅝⅞])|(?:\d+/\d+)|(?:\d+(?:\.\d+)?)|[½¼¾⅓⅔⅛⅜⅝⅞]))?"
    r"(?P<unit>\s*(?:fl oz|cups?|tbsp|tablespoons?|tsp|teaspoons?|lb|pounds?|oz|qt|quarts?|"
    r"cloves?|slices?|sprigs?|large|medium|small|meatballs?|rolls?|pieces?|leaves|leaf|"
    r"lemons?|limes?|cakes?|tortillas?|cans?|bags?))",
    re.I,
)


def _scale_one(num_txt: str, factor: Fraction) -> str:
    parsed = _parse_number_token(num_txt)
    if parsed is None:
        return num_txt
    return format_us_amount(parsed * factor)


def scale_quantity(qty: str, factor: float) -> str:
    """Scale a US recipe quantity. Leaves unscalable notes (%, weights-as-notes) intact."""
    text = str(qty or "")
    if not text or factor == 1:
        return text
    if re.search(r"%|to taste|as needed|adjust|of roast weight", text, re.I):
        return text
    try:
        fac = Fraction(factor).limit_denominator(8)
    except Exception:
        return text

    def repl(m):
        unit = m.group("unit") or ""
        scaled = _scale_one(m.group("num"), fac)
        rng = m.group("range")
        if rng:
            other = re.sub(r"^\s*[–-]\s*", "", rng)
            scaled = scaled + "–" + _scale_one(other, fac)
        # Pluralize cup after scaling.
        unit_s = unit
        if unit_s:
            canon_key = unit_s.strip().lower()
            amount = _parse_number_token(m.group("num"))
            new_amt = (amount * fac) if amount is not None else None
            if canon_key in ("cup", "cups") and new_amt is not None:
                unit_s = " cup" if new_amt <= 1 else " cups"
            elif not unit_s.startswith(" "):
                unit_s = " " + unit_s.strip()
        return scaled + unit_s

    return _QTY_RE.sub(repl, text)


def recipe_categories(recipe: dict) -> list[str]:
    cats = recipe.get("cats")
    if isinstance(cats, list) and cats:
        return [str(c) for c in cats]
    slot = str(recipe.get("slot") or "")
    if slot == "Breakfast":
        return ["Breakfast"]
    if slot == "Dinner":
        return ["Dinner"]
    if slot == "Lunch":
        return ["Sides"]
    return [slot] if slot else []
