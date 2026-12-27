"""Live Recipe Sync: the /data/recipes/ overlay, bundle validation and URL pull.

The display builds HTML from recipe fields, so everything from a bundle or an overlay
file is rebuilt here from known keys with checked types. Bundled files are trusted.
Error messages are shown on the display: they never include a URL or a token.
"""
from __future__ import annotations

import json
import os
import re
import time
from pathlib import Path
from urllib import error, parse, request

from book import encode, version

FILES = {"recipes": "recipes_v2.json", "details": "recipe_details.json", "plan": "plan.json", "pantry": "pantry.json"}
MAX_BYTES = 5 * 1024 * 1024
FETCH_TIMEOUT_S = 20
FETCH_DEADLINE_S = 60

# Recipe ids are two digits everywhere (favorites, checks, resume keys, meal keys).
_ID = re.compile(r"[0-9]{2}")
_DAY = re.compile(r"\d{4}-\d{2}-\d{2}")
_MEAL = re.compile(r"|none|away|[0-9]{2}[a-z]?")
_PHOTO = re.compile(r"[a-z0-9_-]{0,32}")


class BundleError(ValueError):
    pass


# ---- schema ----
def _dict(v, where):
    if not isinstance(v, dict):
        raise BundleError(f"{where} must be an object")
    return v


def _list(v, where, lo=0, hi=1000):
    if not isinstance(v, list) or not lo <= len(v) <= hi:
        raise BundleError(f"{where} must be a list of {lo} to {hi} items")
    return v


def _str(v, where, required=False, limit=10000):
    if v is None and not required:
        return ""
    if not isinstance(v, str) or len(v) > limit or (required and not v.strip()):
        raise BundleError(f"{where} must be {'non-empty ' if required else ''}text")
    return v


def _num(v, where):
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not 0 <= v <= 10**7:
        raise BundleError(f"{where} must be a positive number")
    return v


def _strs(v, where):
    return [_str(x, where) for x in _list([] if v is None else v, where)]


def _timer(t, where):
    t = _dict(t, where)
    out = {"min": _num(t.get("min"), where + ".min")}
    if t.get("max") is not None:
        out["max"] = _num(t["max"], where + ".max")
    out["label"] = _str(t.get("label"), where + ".label")
    return out


def _step(s, where, n):
    s = _dict(s, where)
    out = {
        "n": int(_num(s.get("n", n), where + ".n")),
        "stage": _str(s.get("stage"), where + ".stage"),
        "lead": _str(s.get("lead"), where + ".lead") or None,
        "cont": bool(s.get("cont", False)),
        "text": _str(s.get("text"), where + ".text", required=True),
        "timers": [_timer(t, where + ".timers") for t in _list(s.get("timers") or [], where + ".timers", hi=10)],
    }
    if s.get("day"):
        out["day"] = _str(s["day"], where + ".day", limit=10)
    if s.get("note"):
        out["note"] = True
    return out


def _part(p, where):
    p = _dict(p, where)
    ingredients = []
    for x in _list(p.get("ingredients") or [], where + ".ingredients"):
        x = _dict(x, where + ".ingredients")
        ingredients.append({
            "name": _str(x.get("name"), where + ".ingredients.name", required=True),
            "qty": _str(x.get("qty"), where + ".ingredients.qty"),
            "group": _str(x.get("group"), where + ".ingredients.group"),
        })
    out = {
        "name": _str(p.get("name"), where + ".name", required=True),
        "ingredients": ingredients,
        "steps": [_step(s, f"{where}.steps[{i}]", i + 1) for i, s in enumerate(_list(p.get("steps"), where + ".steps", lo=1))],
    }
    if p.get("short"):
        out["short"] = _str(p["short"], where + ".short")
    return out


def validate_recipes(value) -> list[dict]:
    out, seen = [], set()
    for i, r in enumerate(_list(value, "recipes", lo=1, hi=100)):
        where = f"recipes[{i}]"
        r = _dict(r, where)
        rid = r.get("id")
        if not isinstance(rid, str) or not _ID.fullmatch(rid):
            raise BundleError(f"{where}.id must be two digits, like \"01\"")
        if rid in seen:
            raise BundleError(f"Duplicate recipe id {rid}")
        seen.add(rid)
        title = _str(r.get("title"), where + ".title", required=True, limit=200)
        photo = r.get("photo") or ""
        if not isinstance(photo, str) or not _PHOTO.fullmatch(photo):
            raise BundleError(f"{where}.photo must be a short lowercase name or empty")
        rec = {
            "id": rid,
            "title": title,
            "short": _str(r.get("short"), where + ".short", limit=200) or title,
            "photo": photo,
            "on": _str(r.get("on"), where + ".on", limit=10),
            "slot": _str(r.get("slot"), where + ".slot", limit=40),
            "ord": int(_num(r.get("ord", 0), where + ".ord")),
            "parts": [_part(p, f"{where}.parts[{j}]") for j, p in enumerate(_list(r.get("parts"), where + ".parts", lo=1, hi=100))],
            "targets": [],
            "cats": _strs(r.get("cats"), where + ".cats"),
        }
        for t in _list(r.get("targets") or [], where + ".targets"):
            t = _dict(t, where + ".targets")
            rec["targets"].append({
                "name": _str(t.get("name"), where + ".targets.name"),
                "rule": _str(t.get("rule"), where + ".targets.rule"),
            })
        out.append(rec)
    return out


def _rows(v, where):
    return [_strs(row, where) for row in _list(v or [], where)]


def _block(b, where):
    b = _dict(b, where)
    kind = b.get("type")
    if kind == "p":
        return {"type": kind, "text": _str(b.get("text"), where + ".text")}
    if kind in ("list", "steps"):
        return {"type": kind, "items": _strs(b.get("items"), where + ".items")}
    if kind == "table":
        return {"type": kind, "headers": _strs(b.get("headers"), where + ".headers"), "rows": _rows(b.get("rows"), where + ".rows")}
    raise BundleError(f"{where}.type must be p, list, steps or table")


def validate_details(value) -> dict:
    out = {}
    for rid, d in _dict(value, "details").items():
        where = f"details[{rid[:8]!r}]"
        if not _ID.fullmatch(rid):
            raise BundleError(f"{where}: keys must be two-digit recipe ids")
        d = _dict(d, where)
        item = {"id": rid}
        for k in ("title", "headline", "intro", "ovenNote"):
            item[k] = _str(d.get(k), f"{where}.{k}")
        item["glance"] = None
        if d.get("glance"):
            item["glance"] = _block(d["glance"], where + ".glance")
        item["sections"] = []
        for sec in _list(d.get("sections") or [], where + ".sections"):
            sec = _dict(sec, where + ".sections")
            item["sections"].append({
                "id": _str(sec.get("id"), where + ".sections.id"),
                "title": _str(sec.get("title"), where + ".sections.title"),
                "jump": _str(sec.get("jump"), where + ".sections.jump", limit=40),
                "blocks": [_block(b, where + ".blocks") for b in _list(sec.get("blocks") or [], where + ".blocks")],
            })
        parts = []
        for p in _list(d.get("parts") or [], where + ".parts", hi=100):
            p = {} if p is None else _dict(p, where + ".parts")
            parts.append({k: _str(p.get(k), f"{where}.parts.{k}") for k in ("overview", "mise", "ovenNote")})
        item["parts"] = parts
        out[rid] = item
    return out


def validate_plan(value) -> dict:
    out = {}
    for day, d in _dict(value, "plan").items():
        if not _DAY.fullmatch(day):
            raise BundleError("plan keys must be YYYY-MM-DD dates")
        d = _dict(d, f"plan[{day}]")
        meals = _strs(d.get("meals"), f"plan[{day}].meals")
        if len(meals) > 3 or not all(_MEAL.fullmatch(m) for m in meals):
            raise BundleError(f"plan[{day}].meals must be up to 3 recipe ids, \"away\", \"none\" or \"\"")
        out[day] = {"meals": meals + [""] * (3 - len(meals)), "prep": _strs(d.get("prep"), f"plan[{day}].prep")}
    return out


DEFAULT_PANTRY = {
    "Everyday spices": ["Salt", "Smoked paprika", "Black pepper", "Chili powder",
                        "Garlic powder", "Onion powder", "Cumin", "Italian seasoning"],
    "Herbs & baking": ["Oregano", "Basil", "Thyme", "Cinnamon", "Flour", "Sugar",
                       "Baking powder", "Vanilla"],
    "Pantry staples": ["Olive oil", "Butter", "Eggs", "Milk", "Garlic", "Onions",
                       "Rice", "Pasta", "Beans", "Stock"],
}


def pantry_text(value):
    return " ".join(_str(value, "Pantry label", required=True, limit=80).split())


def validate_pantry(value):
    """Normalize flat items and category lists into ordered, distinct chip groups."""
    groups, seen = {}, set()
    if isinstance(value, list):
        value = {"Pantry staples": value}
    for label, entries in _dict(value, "pantry").items():
        label = pantry_text(label)
        for entry in _list(entries, "pantry items"):
            category = label
            if isinstance(entry, dict):
                category = pantry_text(entry.get("category", label))
                entry = entry.get("name")
            name = pantry_text(entry)
            if name.casefold() not in seen:
                groups.setdefault(category, []).append(name)
                seen.add(name.casefold())
    return groups or DEFAULT_PANTRY


VALIDATORS = {"recipes": validate_recipes, "details": validate_details, "plan": validate_plan, "pantry": validate_pantry}


def _reject_constant(_):
    raise BundleError("NaN and Infinity are not valid JSON")


def parse_json(raw: bytes):
    if len(raw) > MAX_BYTES:
        raise BundleError("Larger than 5 MB")
    try:
        return json.loads(raw.decode("utf-8-sig"), parse_constant=_reject_constant)
    except BundleError:
        raise
    except (ValueError, RecursionError):
        if raw.lstrip()[:1] == b"<":
            raise BundleError("Got a web page, not JSON (is the file link shared?)") from None
        raise BundleError("Not valid JSON") from None


def validate_bundle(value) -> dict:
    """Return {recipes, details|None, plan|None, pantry|None}, or raise BundleError."""
    value = _dict(value, "bundle")
    out = {"recipes": validate_recipes(value.get("recipes"))}
    ids = {r["id"] for r in out["recipes"]}
    for key in ("details", "plan", "pantry"):
        out[key] = None if value.get(key) is None else VALIDATORS[key](value[key])
    if out["details"] and set(out["details"]) - ids:
        raise BundleError("details has an id that is not in recipes")
    for day, d in (out["plan"] or {}).items():
        if any(m[:2].isdigit() and m[:2] not in ids for m in d["meals"]):
            raise BundleError(f"plan[{day}] uses a recipe id that is not in recipes")
    try:
        encode(out)
    except UnicodeError:
        raise BundleError("Text contains an invalid character") from None
    return out


# ---- catalog ----
class Catalog:
    """One immutable view of bundled files plus whatever overlay files are valid."""

    def __init__(self, data_dir: Path, bundled: dict):
        found: dict = {}
        errors = []
        for key, name in FILES.items():
            path = Path(data_dir) / name
            try:
                if not path.is_file():
                    continue
                if path.stat().st_size > MAX_BYTES:
                    raise BundleError("Larger than 5 MB")
                found[key] = VALIDATORS[key](parse_json(path.read_bytes()))
                encode(found[key])
            except (BundleError, OSError, UnicodeError) as exc:
                found.pop(key, None)
                errors.append(f"{name} ignored, using bundled: {exc if isinstance(exc, BundleError) else 'unreadable'}")
        self.error = "; ".join(errors) or None
        self.synced = "recipes" in found
        self.recipes = found.get("recipes", bundled["recipes"])
        self.ids = {r["id"] for r in self.recipes}

        # A bundled recipe is "still here" when its id keeps the bundled title. Bundled
        # guides and plan days must never attach to a different recipe reusing an id.
        titles = {r["id"]: r["title"] for r in bundled["recipes"]}
        self.stock_ids = {r["id"] for r in self.recipes if r["title"] == titles.get(r["id"])}

        self.details = {k: v for k, v in bundled["details"].items() if k in self.stock_ids}
        self.details.update({k: v for k, v in found.get("details", {}).items() if k in self.ids})

        if "plan" in found:
            self.plan = found["plan"]
        else:
            self.plan = {
                day: d for day, d in bundled["plan"].items()
                if all(m[:2] in self.stock_ids for m in d.get("meals", []) if m[:2].isdigit())
            }
        self.pantry = found.get("pantry", DEFAULT_PANTRY)
        self.version = version([self.recipes, self.details, self.plan, self.pantry])


def write_bundle(data_dir: Path, bundle: dict) -> None:
    """Write each part atomically; all temp files are written before any is swapped in."""
    data_dir = Path(data_dir)
    data_dir.mkdir(parents=True, exist_ok=True)
    staged = []
    try:
        for key, name in FILES.items():
            if bundle[key] is not None:
                tmp = data_dir / (name + ".tmp")
                staged.append((tmp, data_dir / name))
                with tmp.open("wb") as fh:
                    fh.write(encode(bundle[key]))
                    fh.flush()
                    os.fsync(fh.fileno())
        for tmp, target in staged:
            os.replace(tmp, target)
        # A bundle is the whole overlay: a part it omits goes back to bundled.
        for key, name in FILES.items():
            if bundle[key] is None:
                (data_dir / name).unlink(missing_ok=True)
    finally:
        for tmp, _ in staged:
            tmp.unlink(missing_ok=True)


def signature(data_dir: Path) -> tuple:
    """Cheap change detector for overlay files."""
    sig = []
    for name in FILES.values():
        try:
            st = (Path(data_dir) / name).stat()
            sig.append((st.st_mtime_ns, st.st_size))
        except OSError:
            sig.append(None)
    return tuple(sig)


# ---- URL pull ----
def normalize_url(url: str) -> str:
    """Turn a Google Drive file share link into its direct download link."""
    url = (url or "").strip()
    try:
        p = parse.urlsplit(url)
    except ValueError:
        return url
    if p.hostname == "drive.google.com":
        m = re.match(r"/file/(?:u/\d+/)?d/([A-Za-z0-9_-]+)", p.path)
        file_id = m[1] if m else (parse.parse_qs(p.query).get("id", [""])[0] if p.path == "/open" else "")
        if re.fullmatch(r"[A-Za-z0-9_-]+", file_id):
            out = f"https://drive.google.com/uc?export=download&id={file_id}"
            key = parse.parse_qs(p.query).get("resourcekey", [""])[0]
            return out + ("&resourcekey=" + parse.quote(key) if key else "")
    return url


def fetch(url: str) -> bytes:
    url = normalize_url(url)
    if not url.lower().startswith(("http://", "https://")):
        raise BundleError("recipe_sync_url must start with http:// or https://")
    deadline = time.monotonic() + FETCH_DEADLINE_S
    try:
        req = request.Request(url, headers={"User-Agent": "kitchen-recipe-sync", "Cache-Control": "no-cache"})
        with request.urlopen(req, timeout=FETCH_TIMEOUT_S) as resp:
            chunks, size = [], 0
            while size <= MAX_BYTES:
                chunk = resp.read1(65536)
                if not chunk:
                    break
                if time.monotonic() > deadline:
                    raise BundleError("Download took too long")
                chunks.append(chunk)
                size += len(chunk)
            return b"".join(chunks)
    except BundleError:
        raise
    except error.HTTPError as exc:
        raise BundleError(f"Download failed: HTTP {exc.code}") from None
    except Exception:
        raise BundleError("Download failed: could not reach the server") from None
