---
name: frontend-design-system
description: Use before creating or changing any page, view, style or UI script in this repository (williams_kitchen/src). Reads DESIGN.md, then runs design, develop, render, screenshot, visual review and auto-fix until every viewport passes.
---

# Frontend design workflow

Follow every step for any change that can affect what appears on screen.

## 0. Read

1. Read [DESIGN.md](DESIGN.md) completely. It overrides your own style preferences.
2. Read the views you are touching in `williams_kitchen/src/kitchen.js` and their rules in
   `src/kitchen.css`.
3. Run the visual check before editing, so you know what was already broken:
   `node scripts/visual_qa.mjs --out=visual-qa-output/before`

## 1. Design

State in a few lines: the screen's single focus, what it shows first, second and third, which
existing components and tokens it uses, and how it reflows on tablet and phone. Reuse before
adding. A new token goes into DESIGN.md and `:root` together.

## 2. Develop

- Tokens only: no raw colors, type sizes or spacing in rules.
- Spacing on the 4px ramp; touch targets 48px; text at least 18px on the Hub.
- Define pressed, focus, selected and disabled for anything tappable.
- Plain HTML, CSS and JS. No build step, CDN or dependency in the add-on.
- Keep the product rules in DESIGN.md section 6.

## 3. Render and screenshot

```bash
node scripts/visual_qa.mjs --all
```

It starts the add-on in Preview Mode with throwaway data, clicks through the real UI at
1024×600, 1440×900, 768×1024 and 390×844, writes `visual-qa-output/<viewport>/*.png` and
`report.json`, and audits every recipe tab. A new view or control needs a new entry in
`STEPS` in that script.

## 4. Visual review

A passing audit is necessary, not sufficient. Open and look at the screenshots of every
screen you changed, at all four viewports. Check:

- **Hierarchy:** is the intended focus the first thing seen?
- **Alignment:** do edges and baselines share the grid?
- **Space:** nothing cramped, no large accidental voids, related things grouped.
- **Text:** no awkward wraps, mid-word breaks, collisions or cut-off lines.
- **Contrast over photos:** the audit does not measure it.
- **Consistency:** the same thing looks and sits the same on every screen.

## 5. Fix and repeat

Fix each problem at its cause, then return to step 3. When you find a defect the audit missed,
add a check for it to the script. Stop only when the script exits 0 and the screenshots hold up.

## 6. Verify and report

```bash
cd williams_kitchen && python3 -B -m unittest test_kitchen.py test_timers.py test_hq.py
```

All tests must pass; do not edit a test to make a UI change fit. Report what you changed, the
audit and test results, and anything not checked (the physical Hub, other browsers). Commit no
screenshots and no personal information.
