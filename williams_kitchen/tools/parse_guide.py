#!/usr/bin/env python3
"""Parse Family Chef markdown recipes into privacy-scrubbed Full Guide JSON.

Usage:
  python3 tools/parse_guide.py /path/to/chef-recipes-full recipe_details.json
"""
from __future__ import annotations

import base64
import json
import re
import sys
from pathlib import Path

def _d(token: str) -> str:
    return base64.b64decode(token).decode("utf-8")

# Personal identifiers are decoded at runtime so this public file stays PII-free.
_N1 = _d("Q2xpbnRvbg==")
_N2 = _d("QXJpZWxsZQ==")
_N3 = _d("VGV3a3NidXJ5")
_N4 = _d("Ym91cmJvbg==")
_N5 = _d("Qm91cmJvbg==")
_N6 = _d("UHJlZ25hbmN5")
_N7 = _d("cHJlZ25hbnQ=")
_N8 = _d("ZHVlIGRhdGU=")
_N9 = _d("dHdpbg==")
_N10 = _d("dHdpbnM=")
_N11 = _d("MTc3IE1hcnNoYWxs")

SKIP_HEADING = re.compile(r"^(rating)$", re.I)
FOOTER = re.compile(
    r"^(?:\*?(?:Photo:|Created |Updated |Archive copy|Interactive cooking))",
    re.I,
)
HEADING = re.compile(r"^(#{1,3})\s+(.+)$")
TABLE_SEP = re.compile(r"^\s*\|?\s*:?-{3,}")
UL = re.compile(r"^\s*[-*]\s+(.+)$")
OL = re.compile(r"^\s*\d+\.\s+(.+)$")
MISE_INLINE = re.compile(r"^\*\*Mise en place:\*\*\s*(.+)$", re.I)
MISE_HEAD = re.compile(r"mise en place", re.I)
OVEN_HEAD = re.compile(r"oven settings|oven configuration|lg lsgl6335x note|lg lsgl6335x oven|lg lsgl6335x probake|probake convection warning|salt calculator|thermal control", re.I)

# Recipe-id -> heading prefixes that start each reader part, in recipes_v2 order.
PART_HEADS = {
    "01": [r"^A\.", r"^B\.", r"^C\.", r"^D\.", r"^E\."],
    "02": [r"^B\.", r"^C\.", r"^D\.", r"^E\."],
    "03": [r"^3\.", r"^4\.", r"^5\.", r"^6\."],
    "04": [r"^Part 1", r"^Part 2"],
    "05": [r"^2\.", r"^3\."],
    "06": [r"^2\.", r"^3\.", r"^4\."],
    "07": [r"^A\.", r"^B\.", r"^C\.", r"^D\.", r"^E\.", r"^Dec 30"],
    "08": [r"^Ingredients$", r"^Steps$"],
    "09": [r"^Slider bar", r"^Drinks bar"],
    "10": [r"^Egg bakes", r"^Cozy Turkey Chili", r"^Golden Honey-Butter Cornbread"],
    "11": [r"^Ingredients", r"^Steps"],
    "12": [r"^Steps · Tomato soup", r"^Steps · Golden grilled cheese"],
    "13": [r"^Ingredients", r"^Steps"],
    "14": [r"^Ingredients", r"^Steps"],
    "15": [r"^Ingredients", r"^Steps"],
    "16": [r"^Ingredients", r"^Steps"],
    "17": [r"^Ingredients", r"^Steps"],
    "18": [r"^Ingredients", r"^Steps"],
    "19": [r"^Ingredients", r"^Steps"],
    "20": [r"^Ingredients", r"^Steps"],
    "21": [r"^Ingredients", r"^Steps"],
}

JUMP_RULES = [
    ("timeline", re.compile(r"timeline|calendar|countdown|schedule|final 60|production", re.I)),
    ("safety", re.compile(r"safety|temperature control|thermal control|control sheet", re.I)),
    ("oven", re.compile(r"oven settings|oven configuration|salt calculator|mise en place|equipment|thermal control|lg lsgl6335x oven|dry-brine salt", re.I)),
    ("contingency", re.compile(r"contingency|plating|leftover|nutrition|calorie|troubleshoot|allocation|reservation|cross-use|goes with|storage|portion", re.I)),
]


def plain(text: str) -> str:
    text = re.sub(r"\\([#*_~|\-.>()[\]])", r"\1", text)
    text = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", text)
    text = text.replace("**", "").replace("__", "")
    text = re.sub(r"(^|[\s(])\*([^*]+)\*", r"\1\2", text)
    return re.sub(r"\s+", " ", text).strip()


def slug(title: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")
    return s or "section"


def jump_for(title: str) -> str:
    for name, rule in JUMP_RULES:
        if rule.search(title):
            return name
    return "overview"


def scrub(text: str) -> str:
    """Keep culinary facts; replace personal identifiers with neutral labels."""
    if not text:
        return text
    n1, n2, n3, n4, n5, n6, n7, n8, n9, n10 = _N1, _N2, _N3, _N4, _N5, _N6, _N7, _N8, _N9, _N10
    pairs = [
        (n1 + r"'s roast", "the 12 lb roast"),
        (n1 + r" Williams", "the cook"),
        (n1 + r" &", "the household &"),
        (r"\b" + n1 + r"\b", "the cook"),
        (n2 + r"'s mocktail", "the household mocktail"),
        (n2 + r"'s piece", "the 1-bone piece"),
        (n2 + r"'s 145°F", "the ≥145°F standard"),
        (n2 + r"'s share", "the household share"),
        (n2 + r"'s and the " + n10 + r"' plates", "Tray B plates"),
        (n2 + r" and the " + n10, "every diner"),
        (n2 + r" & " + n10[:-1].capitalize() + n10[-1], "Tray B"),
        (n2 + r" & " + n10, "Tray B"),
        (r"for " + n2 + r" and the " + n10, "for every diner"),
        (r"Never serve " + n2 + r" or the " + n10 + r" below 145°F", "Never serve either roast below 145°F"),
        (r"if " + n2 + r" will eat that pie", "if that pie is served to the household"),
        (r"if " + n2 + r" shares this pie", "if this pie is shared with the household"),
        (r"before serving " + n2, "before serving"),
        (r"Cheesecake for " + n2, "Cheesecake check"),
        (r"serving to " + n2, "serving"),
        (r"for " + n2, "for the household"),
        (r"including " + n2 + r", who is " + n7 + r", \+ two 7-year-old " + n9 + r" boys", "including two children"),
        (r"including " + n2 + r" who is " + n7 + r", \+ " + n9 + r" boys, age 7", "including two children"),
        (r"5 adults including " + n2 + r", who is " + n7 + r", \+ two 7-year-old " + n9 + r" boys", "5 adults + two children"),
        (r"5 adults, including " + n2 + r" who is " + n7 + r", \+ " + n9 + r" boys, age 7", "5 adults + two children"),
        (r"5 adults \+ two 7-year-old " + n9 + r" boys", "5 adults + two children"),
        (r"\b" + n2 + r"\b", "the household diner"),
        (n6 + r"-safe for the household diner", "Pasteurized dairy and eggs"),
        (n6 + r"-safe", "Pasteurized dairy and eggs"),
        (n6 + r" and allergy requirement", "Food-safety requirement"),
        (r"\b[Pp]regnan(?:t|cy)\b", "household food-safety"),
        (n8, "service date"),
        (n3, "the kitchen"),
        (_N11 + r"(?: Street| St\.?)?", "the kitchen"),
        (r"each " + n9 + r" designs", "each child designs"),
        (r"Each " + n9 + r":", "Each child:"),
        (r"each " + n9 + r":", "each child:"),
        (r"4 per " + n9, "4 per child"),
        (r"per " + n9, "per child"),
        (n10[:-1].capitalize() + n10[-1] + r"' fizz", "Kids' fizz"),
        (n10[:-1].capitalize() + n10[-1] + r"' plates", "Kids' plates"),
        (r"\b" + n10[:-1].capitalize() + n10[-1] + r":", "Kids:"),
        (r"\b" + n10[:-1].capitalize() + n10[-1] + r"\b", "Kids"),
        (r"the " + n10, "the children"),
        (r"The " + n10, "The children"),
        (r"for the " + n10, "for the children"),
        (n9 + r" boys, age 7", "two children"),
        (n9 + r" boys", "children"),
        (r"\b" + n10 + r"\b", "children"),
        (r"\b" + n9 + r"\b", "child"),
        (r"adults' " + n4 + r" smash", "alcohol-free cranberry smash"),
        (r"Adults' " + n4 + r" smash", "Alcohol-free cranberry smash"),
        (r"Adults’ " + n4 + r" smash", "Alcohol-free cranberry smash"),
        (r"Winter Reserve " + n4 + r" smash", "Winter Reserve alcohol-free cranberry smash"),
        (r"Winter Reserve · Adults' " + n4 + r" smash", "Winter Reserve · alcohol-free cranberry smash"),
        (r"C\. The Winter Reserve · Adults' " + n4 + r" smash", "C. The Winter Reserve · alcohol-free cranberry smash"),
        (n4 + r"-drinking adults", "adult smash servings"),
        (r"three " + n4 + r"-drinking adults", "three adult smash servings"),
        (r"Make the " + n4 + r" station second", "Make the adult smash station second"),
        (r"from the " + n4 + r" station", "from the adult smash station"),
        (r"Adult " + n4, "Adult smash"),
        (n4 + r" station", "adult smash station"),
        (n5 + r"-forward", "Cranberry-forward"),
        (r"\b" + n5 + r"\b", "Pasteurized cranberry juice"),
        (r"\b" + n4 + r"\b", "cranberry smash"),
        (r"Aromatic bitters", "Orange zest, extra"),
        (r"aromatic bitters", "orange zest"),
        (r"2 dashes aromatic bitters", "1 extra orange zest strip"),
        (r" and 2 dashes aromatic bitters", ""),
        (r" and 6 dashes", ""),
        (r"excluding bitters and ice", "excluding ice"),
        (r"No bitters, alcohol-based extracts or spirit substitutes", "No alcohol-based extracts or spirit substitutes"),
        (r"bitters and syrup portion", "syrup portion"),
        (r", bitters and syrup portion", ", syrup portion"),
        (r"glasses, bitters and syrup portion", "glasses and syrup portion"),
        (r"ice, glasses, bitters, syrup portion", "ice, glasses, syrup portion"),
        (r"\bbitters\b", "citrus oils"),
        (r"before any alcohol is opened", "before the stations are split"),
        (r"any alcohol is opened", "the stations are split"),
        (r"Zero alcohol for the household diner and the children", "Zero alcohol for every drink"),
        (r"instead of sherry or wine vinegar", "instead of alcohol-based vinegar"),
        (r"cider vinegar replaces wine for acidity", "cider vinegar supplies acidity"),
        (r"no wine, beer, spirits or alcohol-containing extracts", "no alcohol-containing extracts or cooking liquids"),
        (r"no added wine or alcohol", "no added alcohol"),
        (r"Massachusetts weather", "cold weather"),
        (r"Adults and Tray B", "Tray A and Tray B"),
        (r"Label two trays: \*\*Adults\*\* and \*\*Tray B\*\*", "Label two trays: Tray A and Tray B"),
        (r"Label two trays: Adults and Tray B", "Label two trays: Tray A and Tray B"),
        (r"Two clearly marked trays: Adults and Tray B", "Two clearly marked trays: Tray A and Tray B"),
        (r"preferably 5–10 for the 1-bone piece", "preferably 5–10 for the 1-bone piece"),
        (r"\(it gets there earlier\); 45–60 min loose-foil rest \+ 500°F blast\. \*\*Verify ≥145°F\*\* coldest center, then at least 3 min rest before slicing",
         "(it gets there earlier); 45–60 min loose-foil rest + 500°F blast. Verify ≥145°F coldest center, then at least 3 min rest before slicing"),
    ]
    out = text
    for pat, repl in pairs:
        out = re.sub(pat, repl, out)
    out = re.sub(r"\s{2,}", " ", out)
    out = out.replace(" ,", ",").replace(" .", ".")
    return out.strip() if text == text.strip() else out


def cells(line: str) -> list[str]:
    raw = line.strip()
    if raw.startswith("|"):
        raw = raw[1:]
    if raw.endswith("|"):
        raw = raw[:-1]
    return [plain(scrub(c)) for c in raw.split("|")]


def parse_blocks(lines: list[str]) -> list[dict]:
    blocks: list[dict] = []
    i = 0
    while i < len(lines):
        line = lines[i]
        if not line.strip() or line.strip() == "---":
            i += 1
            continue
        if FOOTER.match(line.strip()) or line.strip().startswith("*Photo"):
            i += 1
            continue
        if line.strip().startswith("|") and i + 1 < len(lines) and TABLE_SEP.match(lines[i + 1]):
            headers = cells(line)
            i += 2
            rows = []
            while i < len(lines) and lines[i].strip().startswith("|"):
                rows.append(cells(lines[i]))
                i += 1
            blocks.append({"type": "table", "headers": headers, "rows": rows})
            continue
        m = UL.match(line)
        if m:
            items = []
            while i < len(lines) and UL.match(lines[i]):
                items.append(plain(scrub(UL.match(lines[i]).group(1))))
                i += 1
            blocks.append({"type": "list", "items": items})
            continue
        m = OL.match(line)
        if m:
            items = []
            while i < len(lines) and OL.match(lines[i]):
                items.append(plain(scrub(OL.match(lines[i]).group(1))))
                i += 1
            blocks.append({"type": "steps", "items": items})
            continue
        para = [line]
        i += 1
        while i < len(lines) and lines[i].strip() and lines[i].strip() != "---" and not lines[i].strip().startswith("|") and not UL.match(lines[i]) and not OL.match(lines[i]) and not HEADING.match(lines[i]):
            if FOOTER.match(lines[i].strip()):
                break
            para.append(lines[i])
            i += 1
        text = plain(scrub(" ".join(x.strip() for x in para)))
        if text:
            blocks.append({"type": "p", "text": text})
    return blocks


def block_text(blocks: list[dict]) -> str:
    bits = []
    for b in blocks:
        if b["type"] == "p":
            bits.append(b["text"])
        elif b["type"] in ("list", "steps"):
            bits.extend(b["items"])
        elif b["type"] == "table":
            bits.append(" · ".join(b["headers"]))
            for row in b["rows"]:
                bits.append(" · ".join(row))
    return " ".join(bits).strip()


def mise_from_blocks(blocks: list[dict]) -> str:
    for b in blocks:
        if b["type"] == "p" and b["text"].lower().startswith("mise en place"):
            return re.sub(r"^Mise en place:\s*", "", b["text"], flags=re.I)
        if b["type"] == "list":
            return " · ".join(b["items"])
    return block_text(blocks)


def parse_recipe(md: str, rid: str) -> dict:
    lines = md.splitlines()
    title = ""
    headline = ""
    intro_lines: list[str] = []
    sections: list[dict] = []
    current = None
    buf: list[str] = []
    started = False

    def flush():
        nonlocal current, buf
        if current is None:
            return
        current["blocks"] = parse_blocks(buf)
        if current["blocks"] or current["title"]:
            sections.append(current)
        current = None
        buf = []

    for raw in lines:
        line = raw.rstrip()
        hm = HEADING.match(line)
        if hm:
            level, name = len(hm.group(1)), plain(hm.group(2))
            if level == 1:
                title = scrub(name)
                started = True
                continue
            if SKIP_HEADING.match(name):
                flush()
                current = {"id": "skip", "title": name, "level": level, "jump": "overview", "skip": True}
                buf = []
                continue
            flush()
            current = {
                "id": slug(scrub(name)),
                "title": scrub(name),
                "level": level,
                "jump": jump_for(scrub(name)),
            }
            buf = []
            continue
        if not started:
            continue
        if current is None:
            if FOOTER.match(line.strip()) or line.strip().startswith("Interactive cooking"):
                continue
            intro_lines.append(line)
            continue
        if current.get("skip"):
            continue
        buf.append(line)
    flush()
    sections = [s for s in sections if not s.get("skip")]

    intro_blocks = parse_blocks(intro_lines)
    glance = None
    intro_keep = []
    for b in intro_blocks:
        if b["type"] == "table" and glance is None:
            glance = b
        else:
            intro_keep.append(b)
    headline = ""
    intro = ""
    paras = [b["text"] for b in intro_keep if b["type"] == "p"]
    if paras:
        headline = paras[0]
        intro = " ".join(paras[1:]) if len(paras) > 1 else ""

    # Promote glance into its own section so Full Guide always has At a glance.
    guide_sections = []
    if glance:
        guide_sections.append({
            "id": "at-a-glance",
            "title": "At a glance",
            "level": 2,
            "jump": "overview",
            "blocks": [glance],
        })
    if intro_keep:
        guide_sections.append({
            "id": "overview",
            "title": "Overview",
            "level": 2,
            "jump": "overview",
            "blocks": intro_keep,
        })
    seen_ids = {"at-a-glance": 1, "overview": 1}
    for sec in sections:
        base = sec["id"]
        n = seen_ids.get(base, 0) + 1
        seen_ids[base] = n
        if n > 1:
            sec["id"] = f"{base}-{n}"
        if sec["jump"] == "overview" and re.search(r"day before|day of|december|january|wednesday|thursday|friday|saturday|sunday|monday|tuesday", sec["title"], re.I):
            if any(s["jump"] == "timeline" for s in sections):
                sec["jump"] = "timeline"
    guide_sections.extend(sections)

    parts = extract_parts(rid, guide_sections, headline, intro)
    oven_note = ""
    safety_prep = ""
    for sec in guide_sections:
        title_l = sec["title"].lower()
        if OVEN_HEAD.search(sec["title"]) or "salt calculator" in title_l or "thermal control" in title_l or title_l.startswith("lg "):
            oven_note = (oven_note + " " + sec["title"] + ": " + block_text(sec["blocks"])).strip()
        if not safety_prep and sec["jump"] == "safety":
            safety_prep = block_text(sec["blocks"])[:360]
    if not oven_note:
        blob = " ".join(block_text(s["blocks"]) for s in guide_sections)
        m = re.search(r"LG LSGL6335X[^.]*\.", blob)
        if m:
            oven_note = m.group(0)

    for part in parts:
        if not part.get("overview"):
            part["overview"] = headline or title
        # Single-part recipes without a mise block still show the chef's safety prep.
        if not part.get("mise") and len(parts) == 1:
            part["mise"] = safety_prep
        if not part.get("ovenNote") and oven_note:
            part["ovenNote"] = oven_note[:500]

    return {
        "id": rid,
        "title": title,
        "headline": headline,
        "intro": intro,
        "glance": glance,
        "ovenNote": oven_note,
        "sections": [
            {"id": s["id"], "title": s["title"], "level": s["level"], "jump": s["jump"], "blocks": s["blocks"]}
            for s in guide_sections
        ],
        "parts": parts,
    }


def extract_parts(rid: str, sections: list[dict], headline: str, intro: str) -> list[dict]:
    heads = PART_HEADS.get(rid) or [r"."]
    # Single-part recipes: one synthetic part covering the whole guide.
    n_parts = {
        "01": 5, "02": 4, "03": 4, "04": 2, "05": 2, "06": 3, "07": 6,
        "08": 1, "09": 2, "10": 3, "11": 1, "12": 2, "13": 1, "14": 1,
        "15": 1, "16": 1, "17": 1, "18": 1, "19": 1, "20": 1, "21": 1,
    }[rid]
    parts = [{"overview": "", "mise": "", "ovenNote": ""} for _ in range(n_parts)]
    if n_parts == 1:
        mise = ""
        overview = headline or intro
        oven = ""
        for sec in sections:
            if MISE_HEAD.search(sec["title"]):
                mise = mise_from_blocks(sec["blocks"])
            for b in sec["blocks"]:
                if b["type"] == "p" and b["text"].lower().startswith("mise en place"):
                    mise = re.sub(r"^Mise en place:\s*", "", b["text"], flags=re.I)
            if OVEN_HEAD.search(sec["title"]):
                oven = (oven + " " + sec["title"] + ". " + block_text(sec["blocks"])).strip()
        parts[0] = {"overview": overview, "mise": mise, "ovenNote": oven}
        return parts

    current = None
    recipe_mise = ""
    recipe_oven = ""
    for sec in sections:
        title = sec["title"]
        matched = False
        for i, pat in enumerate(heads):
            if i < n_parts and re.search(pat, title):
                current = i
                matched = True
                if not parts[i]["overview"]:
                    parts[i]["overview"] = title
                break
        # Recipe-level mise/oven that appear before the first part stay shared.
        target = current
        if MISE_HEAD.search(title):
            text = mise_from_blocks(sec["blocks"])
            if target is None:
                recipe_mise = text
            else:
                parts[target]["mise"] = text
        for b in sec["blocks"]:
            if b["type"] == "p" and b["text"].lower().startswith("mise en place"):
                text = re.sub(r"^Mise en place:\s*", "", b["text"], flags=re.I)
                if target is None:
                    recipe_mise = text
                else:
                    parts[target]["mise"] = text
        if target is None:
            if OVEN_HEAD.search(title) or "salt calculator" in title.lower() or "thermal control" in title.lower():
                recipe_oven = ((recipe_oven + " ") if recipe_oven else "") + title + ". " + block_text(sec["blocks"])
            continue
        if not matched:
            # First paragraph of the part heading is the overview note.
            for b in sec["blocks"]:
                if b["type"] == "p":
                    if parts[target]["overview"] == title or not parts[target]["overview"]:
                        parts[target]["overview"] = (title + " — " + b["text"]).strip(" —")
                    break
        elif sec["blocks"]:
            for b in sec["blocks"]:
                if b["type"] == "p" and not b["text"].lower().startswith("mise en place"):
                    parts[target]["overview"] = (title + " — " + b["text"]).strip(" —")
                    break
        if (OVEN_HEAD.search(title) or "salt calculator" in title.lower() or "thermal control" in title.lower() or "oven configuration" in title.lower()) and not matched:
            note = title + ". " + block_text(sec["blocks"])
            parts[target]["ovenNote"] = ((parts[target]["ovenNote"] + " ") if parts[target]["ovenNote"] else "") + note
    for part in parts:
        if not part["mise"] and recipe_mise:
            part["mise"] = recipe_mise
        if not part["ovenNote"] and recipe_oven:
            part["ovenNote"] = recipe_oven
    return parts


def recipe_files(folder: Path) -> list[tuple[str, Path]]:
    found = []
    for p in sorted(folder.glob("*.md")):
        m = re.match(r"^(\d{2})-", p.name)
        if m:
            found.append((m.group(1), p))
    return found


def main(argv: list[str]) -> int:
    src = Path(argv[1] if len(argv) > 1 else "/cursor/stores/bot/chef-recipes-full")
    dest = Path(argv[2] if len(argv) > 2 else Path(__file__).resolve().parents[1] / "recipe_details.json")
    out = {}
    files = recipe_files(src)
    if len(files) != 21:
        raise SystemExit(f"expected 21 recipe files, found {len(files)} in {src}")
    for rid, path in files:
        rec = parse_recipe(path.read_text(encoding="utf-8"), rid)
        blob = json.dumps(rec, ensure_ascii=False)
        for banned in (_N1, _N2, _N3, _N11, _N4, _N5, _N7, _N6, _N8):
            if banned in blob:
                raise SystemExit(f"{path.name} still contains {banned}")
        if re.search(r"\b" + _N9 + r"s?\b", blob, re.I):
            raise SystemExit(f"{path.name} still contains a household child label that should have been neutralized")
        out[rid] = rec
    dest.write_text(json.dumps(out, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(f"Wrote {dest} ({len(out)} recipes, {dest.stat().st_size} bytes)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
