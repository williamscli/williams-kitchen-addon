# Williams Kitchen design system

The contract for every page in `williams_kitchen/src/`. Read it before changing UI code.
The workflow that enforces it is in [SKILL.md](SKILL.md).

## 1. Product and users

A calm, touch-first kitchen display: a 1024×600 first-generation Google Nest Hub, read from
about arm's length (2 to 4 feet) by a household that is cooking, often with busy or messy
hands. The same pages must also work in desktop, tablet and phone browsers. It ships as a
Home Assistant add-on: a Python backend and plain HTML, CSS and JavaScript, with no build
step, no CDN and no framework.

## 2. Chosen system

**Primary: Material Design 3.** Its rules match the constraints here:

- Tonal surfaces give depth without shadows or blur, which the Hub renders poorly.
- Semantic color roles (`primary`, `on-surface`, `outline`) keep a dark theme consistent.
- 48dp touch targets suit cooking hands.
- Window size classes give a principled way to adapt one canvas to phone and tablet.

Only the principles and token structure are adopted. No Material components, library or
Roboto-first type: the warm palette and the Newsreader + Geist pairing are the product's own.

**Complements**

| From | What we take |
|---|---|
| Apple Human Interface Guidelines | One focal point per screen, content before chrome, generous whitespace, the same control in the same place, 44pt as the absolute touch floor |
| Microsoft Fluent 2 | The 4px spacing ramp; every interactive element defines rest, pressed, focus, selected and disabled |
| IBM Carbon | Dense recipe data as ruled rows and tables on a shared column grid, a quiet label column, no boxes around cells |

**How the guidelines were read.** `m3.material.io`, `fluent2.microsoft.design` and
`carbondesignsystem.com` could not be reached from the authoring environment, and Apple's
pages render only with JavaScript. Numbers were taken from the vendors' published packages
(`@material/web`, `@fluentui/tokens`, `@carbon/layout`) and web search results. The Apple
principles, the 48dp target and the narrative guidance are from general knowledge of those
documents, not a fresh reading. Check the live pages before citing this as compliance.

Where a guideline and this product disagree, the product wins: no timers on screen, no
drop shadows, no `backdrop-filter`, and an 18px text floor on the Hub.

## 3. Architecture

| File | Owns |
|---|---|
| `src/kitchen.css` | All tokens (`:root`), all styling, all breakpoints |
| `src/kitchen.js` | Markup for every view; adds `kitchen app` to the root |
| `src/live.js` | Server connection; scales the canvas or hands over to the fluid layout |
| `src/index.html`, `src/touch-test.*` | Shells only, no inline styles |
| `scripts/visual_qa.mjs` | Screenshots and layout, contrast and touch audit |

Two layout modes, one stylesheet:

- **Canvas** (Hub, desktop, landscape tablet): a fixed 1024×600 layout, scaled by
  `min(width/1024, height/600)` and centred.
- **Fluid** (`max-width: 921px` or `max-height: 539px`, where the scale would drop below
  0.9): the layout reflows and fills the window. The query appears in `kitchen.css` and
  `live.js`; change both together.

## 4. Tokens

`kitchen.css` is the source of truth. Do not write a raw color, type size or spacing value
in a rule; use a token, or add one here and there first.

### 4.1 Color and contrast

WCAG 2.x ratios against `bg` / `surface-1` / `surface-2`. Text needs 4.5:1, large text 3:1.

| Token | Value | Role | Contrast |
|---|---|---|---|
| `--color-bg` | `#13110f` | canvas | |
| `--color-surface-1` | `#1c1916` | buttons, keys | |
| `--color-surface-2` | `#25211d` | selected | |
| `--color-outline` / `-strong` | 10% / 18% of ink | rules; decorative only | |
| `--color-on-surface` | `#f5efe6` | text | 16.5 / 15.3 / 14.0 |
| `--color-on-surface-variant` | `#bfb6a8` | secondary text | 9.4 / 8.7 / 8.0 |
| `--color-primary` | `#d99b66` | now: primary action, progress, selection | 7.9 / 7.4 / 6.7 |
| `--color-on-primary` | `#1d130b` | text on primary | 7.7 on primary |
| `--color-success` | `#8ca89b` | safe, done | 7.3 / 6.8 / 6.2 |
| `--color-heat` | `#e2805a` | heat, warnings, errors | 6.7 / 6.2 / 5.7 |
| `--color-cold` | `#a9c0c6` | fridge, freezer, thaw | 9.9 / 9.2 / 8.4 |
| `--color-night-ink` on `-night-bg` | `#8a7f6c` / `#0b0a09` | night clock | 5.0 |

- State is never color alone: pair it with a word, a mark or a shape.
- Text over photos needs `--scrim-photo` and `--shadow-photo-text`. The audit cannot measure
  it, so check it by eye.

### 4.2 Type

`--font-serif` (Newsreader) for names, clock and section heads; `--font-sans` (Geist) for
everything read while cooking. Both are bundled. Weights: 300, 400, 500, 600.
Numbers that change use tabular figures (`.n`).

| Token | Canvas | Fluid ≥600 | Phone <600 | Use |
|---|---|---|---|---|
| `--type-label` | 18 | 16 | 16 | slots, meta, captions, tables |
| `--type-body` | 20 | 18 | 18 | lists, rows, tabs |
| `--type-reading` | 22 | 20 | 20 | step text, lines, choices |
| `--type-title-s` | 24 | 24 | 20 | card names, section heads |
| `--type-title` | 28 | 28 | 24 | screen titles |
| `--type-headline` | 32 | 32 | 32 | large readouts |
| `--type-hero` | 44 | 44 | 32 | featured dish |
| `--type-clock` | 84 | 72 | 56 | home clock |
| `--type-night` / `-night-note` | 232 / 32 | 28vw / 32 | 28vw / 24 | night screen |

Line height: `--leading-tight` 1.15 (titles), `-snug` 1.3 (lists), `-body` 1.5 (reading).
Phone tabs use `--type-label` so six labels fit in two rows.

### 4.3 Spacing

4px ramp with an 8px rhythm: `--space-1` 4, `-2` 8, `-3` 12, `-4` 16, `-5` 20, `-6` 24,
`-8` 32, `-10` 40, `-12` 48, `-16` 64. The number is the multiple of 4px. Group with space
first, a hairline second, a surface last.

### 4.4 Grid and layout

| Screen | Margin | Columns | Gutter |
|---|---|---|---|
| Home, canvas | 40 | `560px 1fr` | 40 |
| Recipe, canvas | 32 (reading inset 64, measure 800) | 1 | |
| Full Guide | 32 | contents 272 + text | 24 |
| Library, ingredients, lists | 24 to 32 | 2 equal | 32 |
| Fluid ≥600 | 24 | home 1, lists 2, guide 232 + text | |
| Phone | 16 | 1; guide contents above text | |

### 4.5 Shape and elevation

Radius: `--radius-s` 8, `-m` 12 (keys), `-l` 24 (photo), `-full` (buttons, pills, checks).
Strokes: `--stroke` 1, `--stroke-strong` 2, `--stroke-indicator` 4 (tab, focus).

Elevation is tonal only: `bg` → `surface-1` → `surface-2`. No box shadows, no blur. The one
shadow is the text shadow over photography.

### 4.6 Component and touch sizes

| Component | Size |
|---|---|
| Smallest touch target (`--size-touch`) | 48 (never below 44 on screen) |
| Icon button, primary pill, row (`--size-control`) | 56 |
| Tab (`--size-tab`) | 52, phone 48 |
| Previous / Next (`--size-nav`) | 76 high, 224 / 320 wide; phone 64 |
| Page head / home head | 76 / 128 |
| Icon and check mark (`--size-icon`) | 24 |

Two values are written as literals because `test_hq.py` pins them: `.nav{height:76px` and
the ingredient row `min-height:56px`.

### 4.7 States

| State | Treatment |
|---|---|
| Pressed | brightness 1.25 |
| Focus (keyboard) | 4px `primary` ring, inside the control |
| Selected | tab underline, or `surface-2` + `primary` text; checkbox filled `success` + strikethrough |
| Disabled | 38% opacity |

No hover-only affordances: the Hub has no pointer. Honor `prefers-reduced-motion`.

## 5. Breakpoints

| Target | Viewport | Mode |
|---|---|---|
| Nest Hub (primary) | 1024×600 | canvas, scale 1 |
| Desktop | 1440×900 | canvas, scaled and centred |
| Tablet portrait | 768×1024 | fluid, medium |
| Phone | 390×844 | fluid, compact (`max-width: 599px`) |

Short windows (`max-height: 539px`) trim the chrome so navigation stays on screen.

## 6. Product rules that must not regress

1. No timer UI: nothing shows, starts or announces a timer.
2. The recipe tabs are exactly **Overview | Mise en place | Ingredients | Steps | Full Guide |
   Safety & Temps**, all visible without scrolling sideways.
3. The Full Guide has a tappable contents list that shows full titles and marks the section
   in view.
4. Home has one focus: clock, then the featured meal, then a quiet list.
5. Reading text is never shrunk to fit; panes scroll instead.
6. No CDN, external fonts or `backdrop-filter`.
7. The repository is public: no personal details, addresses, health notes, schedules or
   secrets in code, docs, fixtures or screenshots.
