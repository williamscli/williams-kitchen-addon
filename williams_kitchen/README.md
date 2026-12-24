# Williams Kitchen v2.0.0: Claude Luxury UI on the live add-on backend

v2 replaces the v1 page with Claude Opus 5.6 High's luxury UI (`src/kitchen.css`, `src/kitchen.js`, `src/touch-test.*`,
Newsreader + Geist in `src/fonts/`). The Python backend (`server.py`, `book.py`, `plan.json`, `book.json`) is unchanged in its
Home Assistant polling, SSE stream and persistence, and now also speaks the v2 model.

- `GET /` serves `src/index.html`; `src/live.js` loads `GET /api/model`, listens to `GET /events` (SSE `state` events carry the v2 model)
  and posts taps to `POST /api/action` as `{name, detail}` (`timer.start`, `timer.add`, `timer.stop`, `lights.set`, `recipe.open`, `recipe.step`, `home`).
  The v1 `{action, label}` body is still accepted.
- Timers (with integer ids and total length) and the open recipe, part and step are saved under `/data`, so a KeepCast recast restores them.
- `recipes_v2.json` holds the 21 recipes in Claude's v2 reader model (parts, stages, dated stages, stage timers), parsed from the verified US-unit Markdown.
- Production never sends `now`; the Hub uses its own clock.
- Photos in `src/img/` are the original v1 food photos (from `src/meals.webp`, identical in the ChatGPT zip), graded with `tools/grade_photos.py`.
- `GET /touch-test` serves Claude's touch dial, which measures real tap-to-screen latency.

Tests: `python3 -B -m unittest -v test_kitchen.py`

---

# Williams Kitchen — Nest Hub Home Assistant Add-on

A unified **1024×600** landscape kitchen dashboard and messy-hands recipe reader designed specifically for Clinton & Arielle's **1st-gen Google Nest Hub** via **KeepCast** (`mode: url`).

Combines:
- **Madelena-inspired across-the-room typography:** giant **148 px** tabular clock, bold **40–42 px** step text (never under 32 px), crisp bundled fonts (`DM Sans` + local Unicode fraction subset for `⅓ ⅔ ⅛ ≥ ≤ °`) — **zero external CDN calls**.
- **Mattias-inspired solid dark restraint:** `#0B0D10` canvas, `#151920` elevated cards, crisp 1 px `#262C36` borders, warm amber `#F59E0B` active cooking/timer accent, **zero `backdrop-filter: blur`** so 1st-gen Nest Hub Cast stays silky smooth.
- **Photographic meal tiles:** bundled `meals.webp` 3×3 sprite sheet with exact cover-crop centering.
- **Server-Sent Events (`GET /events`):** instant live push updates + 15 s keepalive heartbeat + automatic polling fallback.
- **Server-side persistence:** active timers and open recipe steps survive KeepCast reloads and server restarts.
- **Zero token exposure:** inside Home Assistant OS/Supervised, authenticates automatically via `SUPERVISOR_TOKEN`. No Home Assistant token is ever sent to the Nest Hub.

---

## 3-Step Install

### 1. Install the Add-on (or run in Docker)
**Home Assistant OS / Supervised:**
1. Copy `williams_kitchen/` into `/addons/williams_kitchen/` on your HA host (or add `https://github.com/williamscli/fanily-kitchen` under **Settings → Add-ons → Add-on Store → ⋮ → Repositories** once merged).
2. Click **Williams Kitchen → Install → Start** (enable **Start on boot** & **Watchdog**).
3. It starts immediately on **`http://<HA-IP>:8099/`** (Preview Mode out of the box, or Live HA Mode automatically when you fill in your weather/calendar/oven entity IDs).

**Standalone Docker alternative:**
```bash
cd williams_kitchen
docker build -t williams-kitchen .
docker run -d --name williams-kitchen -p 8099:8099 \
  -e HA_URL="http://<HA-IP>:8123" \
  -e HA_TOKEN="<your-long-lived-token>" \
  -v $(pwd)/data:/data \
  --restart unless-stopped williams-kitchen
```

### 2. Run Step 0 Touch Test in KeepCast First
Open **KeepCast → `keepcast.yaml`** and temporarily set `mode: url` under your existing kitchen Hub screen key:
```yaml
screens:
  kitchen:
    mode: url
    url: "http://<HA-IP>:8099/touch-test"
    reload_minutes: 360
```
Tap the giant amber box on your physical Nest Hub to confirm:
- Taps register every time (counter increments + latency readout)
- Viewport reports **`1024×600`**
- Live FPS is smooth and **SSE: Live** is green

### 3. Switch KeepCast to the Full Kitchen Hub
Once Step 0 passes, change `/touch-test` to `/`:
```yaml
screens:
  kitchen:
    mode: url
    url: "http://<HA-IP>:8099/"
    reload_minutes: 360
```

---

## Optional Live Home Assistant Wiring

In **Add-on Configuration**, wire any entities you already have (leave blank to omit):
- `weather`: e.g. `weather.forecast_home`
- `family_calendar`: your Family Google Calendar entity ID
- `meals_calendar`: optional dedicated Meals calendar entity ID
- `range_status`, `range_mode`, `range_target`: LG ThinQ entities for your **LG LSGL6335X**
- `timer_one` … `timer_four`: optional HA `timer.*` helpers (`restore: true` recommended)
- `light`: optional kitchen `light.*` toggle
- `conv_auto_conversion`: `true` shows **`Conv. enter +25°F`** in the bottom safety strip; `false` shows **`Conv. enter exact`**

> **LG LSGL6335X ThinQ Reality Check:** LG's official Home Assistant integration exposes the oven's **set temperature, mode, and state** — not live internal cavity temperature or the range's own countdown timer. The dashboard labels the readout as **Set temp** and uses Home Assistant / server-side timers for countdowns. Also verify LG **Air Fry** on the range panel (+50°F manual note) before roasting Brussels sprouts.

---

## Verified Household Safety Accuracy
- **Recipe 01 (Standing Rib Roast, 12 lb default):** Rain-day indoor LG oven reverse sear for both butcher-split pieces (3-bone ~9 lb and 1-bone ~3 lb). Pull each piece at **138–140°F** coldest center from the **250°F** oven, rest 45–60 min, blast at **500°F**, then verify **BOTH** pieces **≥145°F** coldest center + ≥3 min rest.
- **Recipe 16 (Scrambled Eggs):** Preserves **160°F** firm curds, no liquid egg (USDA standard for plain scrambled eggs). Egg bakes, poultry, and reheats stay **≥165°F**.
- **Shellfish-Free:** Highlighted in the persistent 42 px bottom safety strip across every screen.
- **100% US Units:** `book.py` rejects accidental metric units (`g`, `kg`, `ml`, `°C`) during compilation.

---

## Updating Recipes
Run `sync_recipes.py` to atomically validate and copy updated `01-*.md`..`21-*.md` recipes into `/config/williams_kitchen/recipes/`, or recompile `book.json` directly:
```bash
python3 book.py /path/to/recipes book.json
```

## Local Tests
```bash
python3 -B -m unittest -v test_kitchen.py
```
