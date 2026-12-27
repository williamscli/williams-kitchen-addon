# Pause display for music in v2.7.0

To free the Nest Hub for Spotify, tap the music note beside the Home header’s
light control. A check mark means Home Assistant accepted the request.
Once KeepCast releases the screen, select the Hub in Spotify.

Both `display_toggle` and `keepcast_screen` default to blank. The button requires
Home Assistant, enabled `controls` and an allowed client. Leave both options
blank to hide it. The add-on uses the Supervisor token on the server.

## Pause and resume with a helper

1. In Home Assistant, create a Toggle helper with entity ID
   `input_boolean.kitchen_display_on` and turn it on.
2. Set the add-on’s `display_toggle` to that entity ID and restart the add-on.
3. Create this automation in Home Assistant’s YAML editor. Replace `kitchen`
   with the screen ID configured in KeepCast.

```yaml
alias: Control kitchen display
triggers:
  - trigger: state
    entity_id: input_boolean.kitchen_display_on
    to: "off"
    id: pause
  - trigger: state
    entity_id: input_boolean.kitchen_display_on
    to: "on"
    id: resume
actions:
  - event: keepcast_command
    event_data:
      screen: kitchen
      action: "{{ trigger.id }}"
mode: queued
```

Tapping the note turns the helper off, triggering `pause`. Turn the helper
back on in Home Assistant to send `resume` and restore the dashboard.

If KeepCast already provides a switch that pauses and resumes the display,
set `display_toggle` to that switch (for example, `switch.keepcast_kitchen_enabled`)
and skip the helper and automation. The toggle takes priority when both options
are set.

## Direct event

Alternatively, leave `display_toggle` blank and set `keepcast_screen` to the
screen ID, for example `kitchen`. The button fires `keepcast_command` with
`action: pause`. To restore the dashboard, fire the same event from Home
Assistant with the same `screen` and `action: resume`.

# Running low

Tap **Pantry** below Shopping. Tap a chip to mark it low, then tap it again
or use × to remove it. **Something else…** opens the recipe search keyboard.
The queue lives in `/data/running_low.json` and stays separate from Shopping.

## Optional recipe feed field

Add a top-level `pantry` field to the live recipe bundle to replace the quick taps.
For example, use `"pantry": {"Spices": ["Sumac", "Cumin"], "Baking": ["Yeast"]}`
or `"pantry": ["Rice", {"name": "Basil", "category": "Herbs"}]`.
Plain array entries go under Pantry staples. Labels accept up to 80 characters.
Omitting the field or supplying an empty list restores the built-in groups.
Catalog changes leave queued items intact.

## Sync a shopping service

1. Read `GET /api/running-low` for `count` and `items`. Each item has an
   `id`, `name`, `category` and `addedAt` in Unix milliseconds.
2. After syncing, send `POST /api/running-low/ack` with `{"ids":["…"]}` for
   the successful items. IDs protect items removed and added again during sync.
   Alternatively, use `{"names":["Milk"]}` for case-insensitive matching or
   `{"all":true}` to remove everything currently pending.

`GET /api/model` includes this queue and the grouped `catalog` under `runningLow`.
Use `POST /api/action` with `{"name":"running_low_add","detail":{"name":"Milk"}}`.
Add and `running_low_toggle` accept an optional category. Use `running_low_remove`
with an ID or name, or `running_low_clear` with empty detail.

---

# Williams Kitchen v2.5.2: clean laundry finish times

- A washer or dryer finish timestamp now shows as a local clock time, such as **Done 11:34 AM**. Missing or unreadable values are left out, and countdowns are not shown. On Home, the finish time replaces the word "running" and the percent, so each machine fits on one line.

---

# Williams Kitchen v2.5.1: design tokens, visual QA, and Nest Hub polish

- Unified Material 3 + Apple HIG design tokens in `kitchen.css`, documented in `DESIGN.md`.
- Agent workflow in `SKILL.md` (and matching `AGENTS.md` / `CLAUDE.md` pointers).
- Visual QA tooling: `node scripts/visual_qa.mjs` screenshots and audits the UI at Hub, desktop, tablet, and phone sizes.
- Nest Hub photo scrim and responsive layout polish so text stays readable and the canvas reflows on smaller screens.

---

# Williams Kitchen v2.5.0: a calmer Kitchen HQ for the 1st-gen Nest Hub

- **Home:** clock, date and weather, one featured meal, later meals, and a quiet list: Menu, Oven (only when on or unavailable), Recipes, Favorites, Shopping, Prep, Laundry. Recipe sync status and **Refresh** sit in the header.
- **Recipe:** **Overview**, **Mise en place**, **Ingredients**, **Steps**, **Full Guide** (with a tappable contents list) and **Safety & Temps**, plus part pills.
- **No timers on the screen.** Voice timers are planned. The timer API and the `williams_kitchen_timer_finished` event still work, but the display does not show, start or announce timers.
- **Safety & Temps** holds the food temperatures, oven conversion and the shellfish-free and alcohol-free rules. The add-on does not check synced recipes for those two, and the page says so.

---

# Williams Kitchen v2.4.0: Live Recipe Sync

Add or edit recipes without a commit or a rebuild. Synced recipes live in `/data/recipes/` on the device, so personal recipes never need to be in this public repository.

## Live Recipe Sync

The add-on reads `recipes_v2.json`, `recipe_details.json`, and `plan.json` from `/data/recipes/` when each is present and valid, and uses the bundled file otherwise. Changes apply without a restart, and the Nest Hub reloads by itself. The Recipe Library header has a **Refresh** button and shows the last sync time, **Bundled**, or **Sync error** with the reason.

Both sync paths take one JSON bundle:

```json
{
  "recipes": [
    {"id": "01", "title": "Skillet eggs", "cats": ["Breakfast"],
     "parts": [{"name": "Skillet",
                "ingredients": [{"name": "Eggs", "qty": "4 large"}],
                "steps": [{"text": "Cook until firm, 160°F."}]}]}
  ],
  "details": {},
  "plan": {"2027-01-02": {"meals": ["01", "", ""], "prep": []}}
}
```

- `recipes` is required and has the shape of `recipes_v2.json`: 1 to 100 recipes, each with a two-digit `id`.
- `details` (shape of `recipe_details.json`) and `plan` (shape of `plan.json`) are optional.
- **A bundle replaces the whole overlay.** Leaving out `details` or `plan` removes the earlier synced one.
- Bundled guides and bundled plan days apply only to recipes that keep the bundled `id` and `title`.
- **Safety & Temps** always shows the shellfish-free and alcohol-free rules, and notes that synced recipes are not checked for them.
- A failed or invalid sync keeps the last good recipes. The limit is 5 MB.

### Option A: pull from a URL or Google Drive
Set `recipe_sync_url` to a link that returns the bundle. A Google Drive share link (`https://drive.google.com/file/d/<ID>/view`) works if it is shared with **anyone with the link**, which also means anyone who has the link can read your recipes. `recipe_sync_interval_min` (default `30`) sets how often to check; `0` turns polling off, and **Refresh** still pulls.

### Option B: push from your computer
Set `recipe_sync_token` to a long random string (push is disabled while it is empty), then:

```bash
curl -X POST "http://<HA-IP>:8099/api/recipes/sync" \
  -H "Authorization: Bearer <token>" \
  --data-binary @bundle.json
```

`X-Sync-Token: <token>` works too. The connection is plain HTTP, so push only over your home network. If `allowed_clients` is set, it must include the computer you push from. If `recipe_sync_url` is also set, the next pull replaces what you pushed, so use one path.

---

# Williams Kitchen v2.3.2: Full Guide recipe details on the Nest Hub reader

v2.3.2 keeps the luxury 1024×600 Nest Hub UI, trusted timers, recipe library, and read-only Kitchen HQ widgets, and restores the full recipe details for all 21 recipes.

- Browse all 21 recipes from Home, with All / Favorites / Dinner / Breakfast / Sides / Sweets/Drinks chips and a ♥ favorite toggle. Favorites persist in `/data/favorites.json` across KeepCast recasts.
- Home shows Menu: calendar events only, weather with high/low, a read-only shopping list, and LocalThings washer/dryer status. Each source has its own freshness. Unavailable sources never fake Off, Done, or a holiday title.
- Recipe reader tabs: **Steps**, **Ingredients**, and **Full Guide**. Steps and Ingredients show the active part's mise en place, overview, and oven note. Full Guide includes at-a-glance, safety, oven settings, salt calculator, timelines, contingency, leftovers, plating, equipment, and nutrition, with jump pills for Timeline, Safety, Oven & Prep, and Contingency & Plating.
- Recipe reader: checkable ingredients with Reset, ½× / 1× / 1½× / 2× US-unit scaling, and one primary timer per step.
- Calendar, weather, shopping, and laundry are read-only. The add-on never operates the oven, washer, or dryer and never writes calendar events.

- `GET /` serves `src/index.html`; `src/live.js` loads `GET /api/model`, listens to `GET /events`, and posts taps to `POST /api/action`.
- Every `/api/model` and SSE payload includes `serverNow` (epoch ms). The page counts with `performance.now()` plus that server clock, so Hub clock skew cannot turn a 5-minute timer into 17:34.
- If the LG oven entity is `unavailable` or `unknown`, the screen says **Oven unavailable**, never **Oven Off**. If Home Assistant stops answering, the oven reading is marked disconnected instead of keeping an old setpoint.
- Recipe 01 is the indoor LG oven reverse sear for 2×5 lb + 1×2 lb: ProBake Convection Roast set to 300°F (275°F actual), staggered finish ~5:00–5:10 PM, then a 500°F standard Bake sear. With no meat thermometer, use timing and visual cues, then simmer sensitive diners' slices 1–2 min in hot stovetop jus until ≥145°F. Mashed potatoes are 100% stovetop.

Tests: `python3 -B -m unittest -v test_kitchen.py test_timers.py test_hq.py`

---

# Williams Kitchen — Nest Hub Home Assistant Add-on

A unified **1024×600** landscape kitchen dashboard and messy-hands recipe reader for a **1st-gen Google Nest Hub** via **KeepCast** (`mode: url`).

- Photography, Newsreader + Geist, and warm editorial theme stay on device. Fonts are bundled; there are no CDN calls and no `backdrop-filter`.
- Server-Sent Events (`GET /events`) push live updates, with a 15 s heartbeat and polling fallback.
- Active timers and the open recipe step survive KeepCast reloads and add-on restarts.
- Inside Home Assistant OS/Supervised the add-on authenticates with `SUPERVISOR_TOKEN`. No Home Assistant token is sent to the Nest Hub.

## 3-Step Install

### 1. Install the Add-on (or run in Docker)
**Home Assistant OS / Supervised:**
1. Add `https://github.com/williamscli/williams-kitchen-addon` under **Settings → Add-ons → Add-on Store → ⋮ → Repositories**.
2. Click **Williams Kitchen → Install → Start** (enable **Start on boot** & **Watchdog**).
3. Open **`http://<HA-IP>:8099/`**. Preview Mode works out of the box; Live HA Mode starts when weather, calendar, or oven entity IDs are filled in.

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
Open **KeepCast → `keepcast.yaml`** and temporarily set `mode: url`:
```yaml
screens:
  kitchen:
    mode: url
    url: "http://<HA-IP>:8099/touch-test"
    reload_minutes: 360
```
Tap the giant box on the physical Nest Hub to confirm taps register, the viewport is **1024×600**, and FPS is smooth.

### 3. Switch KeepCast to the Full Kitchen Hub
```yaml
screens:
  kitchen:
    mode: url
    url: "http://<HA-IP>:8099/"
    reload_minutes: 360
```

## Optional Live Home Assistant Wiring

In **Add-on Configuration**, wire any entities you already have (leave blank to omit):
- `weather` / `weather_entity`: e.g. `weather.forecast_home` (blank auto-discovers the first `weather.*`)
- `family_calendar` / `calendar_entity`: calendar used for **Menu:** events only
- `meals_calendar`: optional dedicated Meals calendar entity ID
- `todo_entity`: shopping/grocery `todo.*` (blank auto-discovers a shopping or grocery list)
- `washer_entity_prefix` / `dryer_entity_prefix`: optional LocalThings prefixes; blank auto-discovers washer/dryer entities
- `range_status`, `range_mode`, `range_target`: LG ThinQ entities for the range
- `timer_one` … `timer_four`: optional HA `timer.*` helpers (shown if something else starts them; the add-on keeps its own 4 timers)
- `light`: optional kitchen `light.*` toggle
- `conv_auto_conversion`: `true` shows which temperature to enter (25°F above the chamber temperature) on real convection steps; `false` shows **enter exact**

Example automation (phone or a speaker that is not the kitchen Hub):
```yaml
alias: Kitchen timer finished
trigger:
  - platform: event
    event_type: williams_kitchen_timer_finished
action:
  - service: notify.mobile_app_phone
    data:
      title: "Check {{ trigger.event.data.label }}"
      message: "Kitchen timer finished"
```

> **LG ThinQ note:** the official integration exposes set temperature, mode, and state — not live cavity temperature. The dashboard labels the readout as **Set temp**. If the entity is unavailable, the Hub says **Oven unavailable**.

## Food safety
- **Recipe 01 (Standing Rib Roast, 12 lb default: 2×5 lb + 1×2 lb):** indoor LG oven reverse sear. Two 5 lb roasts go in at 3:00 PM and the 2 lb roast at 3:50 PM on **ProBake Convection Roast set to 300°F** (**275°F actual**). All three come out ~5:00–5:10 PM, rest 35–45 min, then sear at **500°F standard Bake**. No meat thermometer: use timing and visual cues, then simmer sensitive diners' slices **1–2 min** in hot stovetop mushroom-shallot jus until steaming and no longer pink or red (**≥145°F**). Rest **≥3 min**. Mashed potatoes are cooked, held, and rewarmed on the stovetop.
- **Recipe 16:** **160°F** firm curds for plain scrambled eggs. Egg bakes, poultry, and reheats stay **≥165°F**.
- Shared collection is shellfish-free and alcohol-free. Use pasteurized dairy.
- **100% US units.**

## Updating the bundled recipes
```bash
python3 book.py /path/to/recipes book.json
```

## Local Tests
```bash
python3 -B -m unittest -v test_kitchen.py test_timers.py test_hq.py
```
