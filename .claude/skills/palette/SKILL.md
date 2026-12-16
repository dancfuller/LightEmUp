---
name: palette
description: Make up a new palette or scene for some lights from a description ("a wintry scene on the globe, hexa and rope, no blues, 100%"), put it on the real lights to try, and, only if asked, save it to the palette library and/or add it to a schedule's random set. Use for any "new palette / new scene / try some colors on these lights" request.
---

# New palette: try it, then maybe keep it

The request is usually one sentence plus a few rules (which lights, a level,
colors to avoid). Don't research the codebase for it; everything needed is here.

## 1. Pick the colors (no tool calls)
- 4-6 colors unless told otherwise. Vivid and clearly different from each other:
  two colors a bulb shows alike are merged by the dealer (`led_distinct`), so a
  "dark red + red" pair is wasted. Several shades of ONE color only when that
  color is the theme (Hanukkah blues, Valentine's reds/pinks, St. Patrick's
  greens); otherwise one of each (Christmas = one green, Fourth of July = one blue).
- A light can't show brown, beige, gray or black. A warm white is RGB like
  `#FFC48C`; a cool white is anything bluish-white (avoid when told "no cool whites").
- Honor every stated rule (e.g. "no blues" also rules out cyan, teal, lavender).
- Don't decide which light gets which color: the Pi deals them (neighbors differ,
  segmented lights run them along their segments).

## 2. Try it: one command
```
python tools/paint.py --lights "Globe Lights,Hex Lights,Rope Light" \
    --colors "#FFC48C,#D20028,#FF8C00,#008228,#FF4664" --brightness 100
```
- Names are the app's light names (nicknames), matched like Ask: exact,
  case-insensitive. A wrong name is refused with the list of names, so just run it.
- `--room R` alone paints the whole room (and records "Now showing"); with
  `--lights` it limits the name lookup to that room.
- `--palette Name` tries an existing library palette instead of `--colors`.
- Omit `--brightness` to keep the lights' level.
- It saves nothing and costs nothing (no AI). Named lights are a scoped apply,
  so the room's "Now showing" is left alone.
- **It drives real lights.** If the request didn't name the lights or a room, ask
  first (see "Testing with physical lights" in the root CLAUDE.md).
- Segmented Govee lights fill in over the printed time (one rate-limited cloud
  call per color per light, ~5.5s each). Don't watch the log for it unless
  the user reports something wrong.
- The Hex Lights are color-calibrated: green to violet show softer there on purpose.

Report the colors by name (warm snow white, cranberry, ...) and stop. Don't save.

## 3. Keep it: only when asked
**Add to the library** (`backend/palette_library.json`, the source of truth):
- Pick a name not already used (grep the JSON), and say what you chose.
- Insert it after the last palette of its category, keeping the file's format
  (`json.dumps(d, indent=1, ensure_ascii=False)` reproduces it exactly; check
  that `git diff` shows only the new entry).
- Regenerate: `python tools/build-palette-library.py` (self-checks, must say OK).
- Update the palette count in root `CLAUDE.md` (2 places) and
  `backend/static/js/CLAUDE.md` (1 place).
- A new palette is a patch bump (`backend/version.py`) and needs a deploy
  (restart) before the Pi or the browser knows it.

**Add to a schedule's random set**: `GET /api/schedules`, find it by name,
append the palette name to `action.palettes`, then POST the whole schedule back.
Changing only the palettes keeps an armed end (the sunrise off). The Pi skips
a name it doesn't know yet, so until the deploy the schedule just draws from the
others; say so.

Commit / push / deploy only when the user says so (root CLAUDE.md workflow).
