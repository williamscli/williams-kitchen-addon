"""Compile the 21 US-unit Markdown recipes into inert, versioned reader data.
Python 3.11+ required. Zero external dependencies.

Verified household safety notes preserved faithfully:
- Recipe 01 (Standing Rib Roast): indoor LG oven reverse sear for 2×5 lb + 1×2 lb.
  ProBake Convection Roast set to 300°F runs at 275°F actual. Two 5 lb roasts
  go in at 3:00 PM and the 2 lb roast at 3:50 PM; all three finish ~5:00–5:10 PM,
  rest 35–45 min, then sear at 500°F standard Bake. No meat thermometer: use
  timing and visual cues, then simmer sensitive diners' slices 1–2 min in hot
  stovetop jus until ≥145°F, and rest ≥3 min.
- Recipe 16 (Scrambled Eggs): preserves 160°F firm curds, no liquid egg
  (USDA standard for plain eggs), while egg bakes / poultry / reheats stay ≥165°F.
- Rejects accidental metric units (g, kg, ml, °C) so the Hub stays 100% US-unit.
"""
import hashlib
import json
import os
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent


def clean(s: str) -> str:
    s = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", s)
    return s.replace("**", "").replace("*", "").replace("`", "").strip()


def extract_timers(text: str) -> list[int]:
    """Extract conservative quick-start durations (minutes) from a step.
    For ranges like '8–10 minutes', picks the lower bound (8 min) so the cook checks early.
    """
    found: list[int] = []
    for m in re.finditer(r"\b(\d{1,3})(?:\s*[–-]\s*\d{1,3})?\s*(minutes?|mins?|hours?|hrs?)\b", text, re.I):
        val = int(m.group(1))
        unit = m.group(2).lower()
        mins = val * 60 if unit.startswith(("hour", "hr")) else val
        if 1 <= mins <= 180 and mins not in found:
            found.append(mins)
    return found[:3]


def parse_temps(source: str) -> list[list[str]]:
    """Extract key temperature targets from the recipe's safety/temps table."""
    temps: list[list[str]] = []
    in_table = False
    for line in source.splitlines():
        if re.match(r"^\|\s*(Item|Roast|Food|Target|Stage|Component)\b", line, re.I):
            in_table = True
            continue
        if in_table:
            if not line.startswith("|"):
                in_table = False
                continue
            if re.match(r"^\|\s*[-:]+", line):
                continue
            cols = [clean(c) for c in line.strip("|").split("|")]
            if len(cols) >= 2 and ("°F" in " ".join(cols) or "≥" in " ".join(cols)):
                temps.append([cols[0][:44], cols[1][:52]])
            if len(temps) >= 6:
                break
    return temps


def parse_ingredients(source: str) -> list[dict]:
    """Extract compact ingredient groups for both ## Ingredients and ### Ingredients layouts."""
    groups: list[dict] = []
    top = ""
    current = None
    in_ing = False
    in_table = False
    for line in source.splitlines():
        if line.startswith("## "):
            top = clean(line[3:])
            in_table = False
            if re.search(r"\bingredient", top, re.I):
                in_ing = True
                current = {"name": top[:48], "items": []}
                groups.append(current)
            else:
                in_ing = False
                current = None
            continue
        if line.startswith("### "):
            sub = clean(line[4:])
            in_table = False
            if re.search(r"\bingredient", sub, re.I):
                in_ing = True
                label = f"{top[:22]} · {sub}" if top and len(top) <= 32 else (top[:38] if top else sub)
                current = {"name": label[:52], "items": []}
                groups.append(current)
            elif in_ing and re.search(r"step|method|stage|mise|equip|thermal|calc|timeline|bake|safety|rating|calor|nutrit|note|tip|serve|timer", sub, re.I):
                in_ing = False
                current = None
            elif in_ing:
                current = {"name": sub[:52], "items": []}
                groups.append(current)
            continue
        if not in_ing or current is None:
            continue
        if line.startswith("|"):
            if re.match(r"^\|\s*[-:]+", line):
                in_table = True
                continue
            if re.match(r"^\|\s*(Ingredient|Item|Component|Cut|Qty|Amount)\b", line, re.I):
                in_table = True
                continue
            if in_table:
                cols = [clean(c) for c in line.strip("|").split("|")]
                if len(cols) >= 2 and cols[0]:
                    qty = cols[1]
                    if re.search(r"\b\d+(?:\.\d+)?\s*(?:kg|g|ml|°C)\b", qty, re.I):
                        raise ValueError(f"Metric unit in ingredient table: {qty}")
                    current["items"].append(f"{cols[0]} — {qty}" if qty else cols[0])
        elif line.startswith("- "):
            item = clean(line[2:])
            if item:
                current["items"].append(item)
    return [g for g in groups if g["items"]][:10]


def parse(path: Path) -> dict:
    num = path.name[:2]
    source = path.read_text(encoding="utf-8-sig")
    title_match = re.search(r"^# (.+)", source, re.M)
    if not title_match:
        raise ValueError(path.name + " needs a title")

    top = ""
    sub = ""
    rows: list[list] = []

    for line in source.splitlines():
        if line.startswith("## "):
            top = clean(line[3:])
            sub = ""
            continue
        if line.startswith("### "):
            sub = clean(line[4:])
            continue
        m = re.match(r"^(\d+)\.\s+(.+)", line)
        extra = (
            num == "04"
            and sub in ("Pickled onions, crema, tortillas", "Taco construction")
            and (line.startswith("- ") or line.startswith("Each adult"))
        )
        protocol = (
            num == "07"
            and sub == "Masterbuilt baking protocol"
            and line.startswith(("| 0:", "| 2:", "| 3:", "| Rest", "| Recovery"))
        )
        if num == "08" and top == "Steps" and sub[:2] in ("1.", "2.", "5.", "6.", "7.") and len(line) > 45:
            extra = True
        if num in ("03", "06") and "Mise en place" in (sub or top) and line.startswith("- "):
            extra = True
        if num == "05" and top.startswith("4. Optional") and line.startswith("For seven"):
            extra = True
        if not (m or extra or protocol):
            continue

        step = clean(m[2] if m else line.lstrip("- "))
        if protocol:
            step = " · ".join(x.strip() for x in step.strip("|").split("|"))
        if len(step) > 1200 or not step:
            raise ValueError("Review step length in " + path.name)

        # Reject stray metric units in displayed cooking steps
        if re.search(r"\b\d+(?:\.\d+)?\s*(?:kg|g|ml|°C)\b", step, re.I):
            raise ValueError("Non-US unit detected in " + path.name + ": " + step[:80])

        # Annotate LG ProBake convection instruction clearly (never overwrite source markdown)
        note = False
        if num == "01" and "≥145°F" in step and (
            "jus" in step.lower() or "sensitive diners" in step.lower() or "coldest center" in step.lower()
        ):
            note = True
        if num == "16" and "160°F" in step:
            step = step.replace("(about 160°F)", "(about 160°F · plain eggs USDA std; bakes ≥165°F)")
            note = True

        conv = re.search(r"(?:actual|effective(?: chamber temperature of)?)\s+(\d{3})°F", step)
        if conv and "convect" in step.lower() and "preheat" in step.lower() and "conversion" not in step.lower():
            target = int(conv[1])
            step += f" [LG Conv. Auto ON: enter {target + 25}°F · OFF: enter {target}°F.]"

        rows.append([top, sub, step, note, extract_timers(step)])

    if not rows:
        raise ValueError("No steps for " + path.name)

    temps = parse_temps(source)
    if num == "01":
        temps = [
            ["Two 5 lb roasts", "In 3:00 PM · Out ~5:00–5:10 PM · Finish ≥145°F"],
            ["One 2 lb roast", "In 3:50 PM · Out ~5:00–5:10 PM · Finish ≥145°F"],
            ["Sensitive diners / children", "Jus simmer 1–2 min until steaming, ≥145°F"],
            ["Mashed potatoes / jus holding", "Served hot; jus steaming (165°F+)"],
            ["Maple-Dijon sprouts & carrots", "425°F actual · optional Air Fry 400°F"],
        ]
    elif num == "16":
        temps = [
            ["Plain scrambled eggs", "160°F · firm curds, no liquid egg"],
            ["Egg bakes / casseroles", "≥165°F center (house rule)"],
            ["Refrigerator", "≤40°F"],
        ]

    meta = ""
    if num == "01":
        meta = "12 lb roast default: 6 tbsp Diamond Crystal or 4 tbsp Morton kosher salt (2×5 lb + 1×2 lb)."

    return {
        "title": clean(title_match[1]),
        "meta": meta,
        "temps": temps,
        "ingredients": parse_ingredients(source),
        "rows": rows,
    }


def compile_book(folder: Path, seed: dict | None = None) -> dict:
    book: dict = {}
    for p in sorted(folder.glob("[0-9][0-9]-*.md")):
        k = p.name[:2]
        if k in book:
            raise ValueError("Duplicate recipe ID " + k)
        book[k] = parse(p)
    if not all(f"{i:02d}" in book for i in range(1, 22)):
        missing = [f"{i:02d}" for i in range(1, 22) if f"{i:02d}" not in book]
        raise ValueError("Missing recipes: " + ", ".join(missing))
    if seed:
        for k, v in seed.items():
            if k not in book or len(book[k]["rows"]) < len(v["rows"]):
                raise ValueError("Review removed steps in " + k)
    return book


def encode(obj) -> bytes:
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":")).encode("utf-8")


def version(book: dict) -> str:
    return hashlib.sha256(encode(book)).hexdigest()[:12]


if __name__ == "__main__":
    src_dir = Path(sys.argv[1])
    out = Path(sys.argv[2]) if len(sys.argv) > 2 else HERE / "book.json"
    result = compile_book(src_dir)
    tmp = out.with_suffix(".tmp")
    tmp.write_bytes(encode(result))
    os.replace(tmp, out)
    print(f"Compiled {len(result)} recipes, {sum(len(x['rows']) for x in result.values())} steps, version {version(result)}")
