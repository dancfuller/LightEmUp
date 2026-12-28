# backend/static/js/ — Frontend internals

React 18 from a CDN, written as JSX. **You never run a build step:** the Pi compiles
these files with esbuild when it starts and serves the result (`/jsc/…`, v3.64.0 — see
`backend/CLAUDE.md` "Precompiled frontend"); in-browser Babel is only the fallback
(`/?babel=1`). Because Babel used to turn `const` into `var`, **a `const` read during
render above its declaration now throws** — declare before use. Each file runs in the
global scope; top-level `function`/`const` declarations are effectively global. Files
load in the dependency order set by `<script>` tags in `../index.html` — that order is
authoritative (utils first, app last). See root `CLAUDE.md` for the mobile/responsive
rules that apply to every UI change. **Keep this file current when behavior changes.**

## Load order (from index.html)
utils → audio → components-shared → light-card → favorite-lights → lightning-panel →
room-map → palette-data → palette-library → color-mode → light-scene → location-data →
schedules → lightshow → segment-reset-debug → room-section → zones → room-assignment →
setup-wizard → server-logs → ct-calibration → delivery-health → usage-log → backup-restore →
ask → express → app

A new file must be added to index.html in the correct slot (after its dependencies).

## utils.js — shared foundation
- React hooks destructured here for everyone: `const { useState, useEffect, ... } = React`.
- `api(path, opts)` wrapper — injects the per-tab `X-Client-Id` header (`CLIENT_ID`).
- Color math: `hueXYToRGB`, `kelvinToRGB`, `kelvinToMired`, `spreadKelvin`, `hslToRgb`.
- **Hex ⇄ RGB (v3.7.0):** `hexToRgb(hex)` / `rgbToHex(r,g,b)` live here (canonical —
  `color-mode.js` used to carry its own `hexToRgb` for the preset palettes; that copy is
  gone). `hexToRgb` takes the `#` as **optional** and accepts 3-digit shorthand
  (`#1e90ff`, `1e90ff`, `#19f`, `19f`), returning `null` for anything unparseable — that
  null is what the manual hex input uses to tell a half-typed draft from a real value.
  `rgbToHex` always emits canonical uppercase `#RRGGBB`.
- `useIsMobile()` — 640px breakpoint. Required for all responsive forks.
- `hashStr` / `seededRng` (mulberry32) — deterministic PRNG for palette assignment.
- **Device identity keys (v3.0.0):** `deviceKey(device)` → `hue:<id>` or
  `govee:<slug>`, where `goveeSlug(device)` = `normMac(device.mac)` (colon-free, lower;
  falls back to the IP for a device with no mac). A Govee device's identity is its stable
  **mac**, NOT its DHCP IP — so ALL association lookups (nicknames, room membership,
  layouts, `device_modes`, `segment_fill_modes`, `configured_counts`/`segment_mode`,
  `ct_rgb`) key by the slug, and `rooms[*].govee_devices` stores slugs. Mirrors backend
  `gv_slug`/`gv_key`. **Never build a Govee key from `.ip` again — use `deviceKey`/
  `goveeSlug`.** The live UDP address is still `device.ip`: control POSTs send both
  (`{ ip, mac }`), and the transient `segmentState`/`segment-state` map stays IP-keyed.
- **Govee segment-count precedence — `configured_counts` WINS over the SKU default
  (v3.5.2):** a device's real segment count is `configured_counts[slug] || sku_table[sku]
  .count`. The SKU count is only the product-line *max* (e.g. Glide Hexa H6061 = 15) and is
  a fallback; the configured count is the user's ground truth (a 7-panel Hexa). Every count
  consumer must use this order — `room-map`, `room-section` (`segmentCountFor`),
  `segment-reset-debug`, `light-card` (`segCount`), and `color-mode` (`segCountForDevice`).
  `light-card` used to prefer the SKU count and rendered 15 segment boxes for a device laid
  out + scened as 7 — don't reintroduce SKU-first precedence anywhere.
- **Setting the count — the LightCard stepper (v3.6.0):** the LightCard's Segments section
  has a "Segments on this device" −/+ stepper (`onSegmentCountChange` → app's
  `updateSegmentCount` → `POST /api/govee/segment-count`, optimistic on
  `segmentInfo.configured_counts`). This is the **trustworthy** way to set the real panel
  count. **Do NOT try to auto-detect from Govee's API** — a probe confirmed the v2
  `segment_color_setting` capability returns a blanket `elementRange 0–14` (15) for nearly
  every SKU and a `size.max` that's a per-request batch limit, not the panel count (a
  2-pack reported 15, a 7-panel Hexa reported 21). Neither reflects reality; manual is the
  only reliable source.
- **`useSceneProgress(scope)` + `<SceneProgressBar>` (v3.35.0)** — one listener for the
  `lightemup-scene-apply` window event, filtered by **scope** (a room name, or a device
  key for a one-light scene). Returns `[state, begin, clear]`; `begin(total, endAt)` lets
  a caller show progress the instant it presses Apply, because the backend spends ~2.6s
  on the base seed + settle hold before the first segment event lands and a silent panel
  reads as a dead button.
  - **It's a hook because three surfaces need the same answer** — the scene panel, the
    light card's header, and the favorites row. A segmented apply runs 13+ seconds, so
    "is this still working?" has to be answerable from wherever the user is looking.
  - **An event is ours two ways (v3.35.1).** Either `scope` matches — the run is ABOUT
    us — or `device` matches, meaning a **room** scene's current step is touching us. A
    room apply is scoped to the room, so before the device match a segmented globe or
    rope sat visibly idle through the 1.8s-per-color it was actually being painted.
    Backend side: `tick(..., device=gv_key_for_ip(...))` on every Govee step (Hue is
    left unnamed on purpose — it has no per-card scene surface and applies instantly).
  - **A room run's terminal event names NO device**, so a listener that only ever
    matched via `device` would never see the end and would stay "applying" forever. The
    hook remembers which room adopted it (`adoptedRoom`) and accepts that room's close.
    **Keep that if you touch the matching logic** — it's the difference between a status
    that clears and one that sticks until reload.
  - **Always pass the backend's `label` through.** It names what is being set *right
    now* ("Hex Lights · 2 panels"). The first per-light implementation hand-rolled its
    own listener and dropped it, leaving a bare count buried at the bottom of an open
    panel — which is why the per-light status was reported as missing entirely while the
    room's looked fine. That's the drift this hook exists to prevent.
- `useThrottledControl(value, onCommit, ms=180)` — instant local thumb/label +
  trailing-throttled commit + drag guard so external updates don't yank the thumb back.
  Every slider that drives a light routes through it (wired into the shared Slider /
  ColorTempSlider / RgbSliderInput). This is why sliders feel instant despite slow
  LAN apply — don't fire raw commands on every onChange tick (that floods the LAN).
- **An accidental TOUCH must never drive a light (v3.32.0).** Two separate gestures could,
  and the fixes are separate too — **a new light-driving slider needs BOTH**:
  1. **`touchAction: "pan-y"` on the `<input type="range">`.** Range inputs default to
     `touch-action: auto`, so a swipe that *begins* on a slider is captured by the slider
     instead of scrolling the page. `pan-y` gives vertical gestures back to the page and
     keeps horizontal ones for the control.
  2. **Spread the hook's third return value, `guard`, onto the input.**
     `const [local, onInput, guard] = useThrottledControl(...)`. A range input's TRACK is
     tappable — landing a finger anywhere on it jumps the thumb, which the browser reports
     as input, which `onInput` committed **immediately** (the throttle only ever governed
     the *second* command onward). So on touch the guard waits for `TAP_SLOP_PX` of real
     travel before anything is sent; the thumb still follows the finger, and a tap that
     never moved snaps back to the device's real value.
  **A mouse is deliberately exempt** — clicking a track to jump to 60% is a normal desktop
  interaction, and a pointer can't brush a control while scrolling. Verified with
  synthetic pointer sequences: touch-tap ⇒ 0 commands, touch-drag ⇒ 1, mouse-click ⇒ 1.
  This came from a real report: scrolling the All Lights list to reach the hexa panels
  sent a command to the patio bulb sitting directly above them.
- **The color bar and wheel got the same rule in v3.50.0.** The Fable review found
  `HueBar` — the default color control on every light card — still picked on touch-DOWN
  and called `preventDefault`, so a scroll starting on it was swallowed and sent a color,
  one command per finger movement. Neither is a range input, so the guard is hand-rolled
  in `components-shared.js` rather than taken from the hook:
  - `HueBar` has `touchAction: pan-y`. Touch-down picks nothing; a mostly-vertical move
    lets go and the page scrolls; a horizontal move past `TAP_SLOP_PX` is a drag. A tap
    **does** pick, on release — tapping a hue is a real gesture here, unlike tapping a
    slider's track — and it is **judged from where the finger lifted**
    (`changedTouches`), because a browser may stop reporting moves once it starts
    scrolling, and a scroll must never read as a tap. A `touchcancel` never picks.
  - `ColorWheel` keeps `touchAction: none` (it is a 2D surface) but likewise picks on a
    tap's release or after real travel, never on touch-down.
  - Both ignore a mousedown within 800 ms of a touch. Phones follow a tap with
    compatibility mouse events, which picked a second time.
  - Both throttle through `useCommitThrottle` (180 ms, trailing): the sliders' cadence.
  Verified with real CDP touch sequences (`tools/preview/_shoot_touch.mjs`, scratch).
  The old bar: a scroll starting on it sent **12** commands, a tap sent 2, a 40-move
  drag sent 39. The new one: 0, 1, and one per 180 ms; a desktop mouse click still
  sends 1.
  **This is not stage-then-apply, and shouldn't become it** — a dimmer you have to confirm
  stops being a dimmer. The `ColorPicker`'s staging exists because picking a color has a
  discrete "I chose this" moment; brightness has none.

## components-shared.js — manual color entry (v3.7.0)
The ColorPicker's **RGB** tab is not slider-only: each channel has a number box, and a
`HexColorInput` row underneath takes a full hex code. All three paths (wheel/hue bar,
sliders, hex) converge on the same `onColorSelect(r,g,b)`. `HexColorInput` is also used by
`lightning-panel.js` (where it commits `color_r/g/b` as three `updateSetting` calls).
- **Draft state is the whole trick.** Both the RGB number box and the hex field keep a
  local `draft` string while the user types and only commit when it *parses*. Without it,
  clearing the field to retype instantly commits `0` (`Number("") || 0`) and fires that at
  the light — the old number box did exactly this. An unparseable hex draft renders red and
  is never sent; `onBlur` drops the draft so the field snaps back to the real value.
- The `#` is a fixed prefix glyph and the input holds the bare digits, but a pasted
  `#RRGGBB` still works because `hexToRgb` strips it. Never require the user to match a
  format.
- **Stage-then-Apply (opt-in, v3.7.2):** ColorPicker takes `stageApply` + `onApply` +
  `applyLabel`. **Default off** — the picker keeps its immediate `onColorSelect` behavior
  everywhere it's used (per-device LightCard, room map, and the color-tool *base-color*
  pickers, which must live-preview into `baseColor` and must NOT be given staging). Only
  the **room Controls** picker (`room-section.js`) opts in: there, picking a wheel/RGB/hex
  color or tapping a favorite **stages** a pending color (updates the local preview, drives
  no lights) and a prominent "Apply to {room}" bar commits it via `onApply` (the old
  immediate-apply gave zero feedback that a color was set — the reported bug). The staged
  favorite shows a dashed indigo ring + "Staged" chip; the favorite equal to the live
  `currentColor` shows a solid ring + "Applied" chip. Both chips are judged against
  `currentColor` (the real light state) / the staged pick — **never** the default local
  RGB, so the 255/180/100 default never falsely flags the "Warm" favorite. A `stagedRef`
  guards the `currentColor`→local sync effect so an SSE refresh mid-edit can't clobber an
  unapplied pick. The bar reads "Pick a color to apply" until a color is known/applied.

## components-shared.js — the color clipboard (v3.38.0)
Copy a color off one light or segment and paste it onto another ("make the Triple Lamp's
bottom bulb match its top"). The store is `utils.js`; the UI is two rows inside
**ColorPicker**, so all eleven call sites got it at once — per-light card, per-segment
editor, room map, room Controls, the scene base pickers, schedules.
- **It's a stack of recent copies, not one slot.** The job is nearly always "make these
  three match" or "reuse the two colors I just set", where one copy is pasted repeatedly
  and the previous one still needs to be reachable. Cap is `COLOR_CLIPBOARD_MAX` (8),
  newest first, and re-copying a color you already hold moves that entry to the front
  rather than duplicating it. The newest swatch wears an indigo ring — that's the one a
  plain system paste would have given you.
- **Copy takes the LOCAL pick (`localR/G/B`), not `currentColor`.** Otherwise dragging the
  hue bar and hitting Copy would silently copy the color you just moved away from.
- **Paste goes through `chooseColor`**, so it obeys `stageApply`: in the room Controls it
  *stages* like any other pick instead of jumping straight to the lights. Don't shortcut it
  to `onColorSelect`.
- **The PASTE row only renders once something has been copied.** That keeps it free until
  the feature is used, and appearing on the very first Copy is how it teaches itself —
  there is no empty state to explain.
- `sourceLabel` (optional prop) is what the paste tooltip credits the color to. `light-card.js`
  passes the device name, or `"{device} · Segment C"` in segment mode; `room-map.js` passes
  the selected dot's label. The scene/schedule pickers omit it on purpose — their color is
  an input to a look, not a color that came off a device — and the tooltip is just the hex.
- **Why this one is in `localStorage` when favorites deliberately are not** — see the
  comment block in `utils.js`. Favorites are curated, durable, synced, and belong in a
  backup; the clipboard is churn from the last few minutes, is scoped to the browser you're
  copying in, and would be noise in an export. It is NOT a config key and there is nothing
  for the config-key checklist to do. The ★ Save button next to Copy is the promotion path
  from "used it a second ago" to "keep it forever". Don't "fix" this by moving it to the
  server.
- Cross-tab sync is real: same tab hears the `leu-color-clipboard` CustomEvent (the native
  `storage` event fires only in OTHER tabs, so on its own the copying tab would show a
  stale strip), other tabs hear `storage` and re-read. Every storage access is wrapped —
  it throws outright when site data is blocked, and a corrupt entry must cost an empty
  strip, not a crash.
- `copyTextToSystemClipboard` mirrors the hex to the real clipboard as a bonus. The Pi is
  served over plain `http://`, which is **not** a secure context, so `navigator.clipboard`
  is usually undefined and the deprecated `execCommand` fallback is the path that actually
  runs. It fails silently on purpose — the in-app clipboard has already succeeded by then.

## The "Live" bar (app.js, above `<main>`)
The always-present strip holding **All lights off** + `ZoneBar`. It renders on every tab,
which is the point — a panic button has to be reachable from wherever you are.
- **It must announce ITSELF, not just its buttons (v3.19.1).** With only sub-labels
  ("All Lights", "Zones") and no background of its own it read as the top of whatever page
  you were on: landing on **Schedules**, the first thing you saw was an unexplained row of
  on/off controls with no hint that it wasn't part of scheduling. The `● LIVE` pill names
  the thing that separates it from every page below — these act on the house *right now* —
  and the darker tint plus bottom border make it chrome rather than content.
- Keep the region label if you restyle this. The sub-labels are the expendable part; the
  "this is not the page" signal is not.

## Interface fixes from the review (v3.51.6)
Thirteen small ones, with the rules worth keeping:
- **Tap-to-place on a floor plan uses the cell-center rule**, `round(p / grid - 0.5)`,
  the same as dragging (v2.19.5). A line has no offset.
- **Zone buttons are busy per zone** (`zones.js`). One zone in flight disabled them all.
- **An unknown brightness reads "—"** (`Slider`'s `valueLabel`), for both vendors, until
  someone moves it. It read 0% for Hue and 50% for Govee. A Hue level of 0 means the
  bridge reported none, since Hue levels are 1–254.
- **Govee light cards are keyed by `goveeSlug`**, not IP — a DHCP change remounted the
  card and dropped whatever was open on it. Never key a Govee device by IP.
- **The header ↻ also runs the live Govee scan**, in the background. Its title promised
  all device states; after the first load `loadAll` only reads the cached Govee list.
- **The Scenes panel:** Beacon re-picks its source when the vendor filter changes which
  lights are placed; the per-device segment rows hide while the filter is Hue-only; and
  a trimmed palette saves `palette_source`, so + regrows its own colors after a reload.
  **`palette_source` is part of the three-place rule** (snapshot, `RoomColorStateRequest`,
  hydration). The panel also says that − hides a color and × removes it for good — the
  preset modes' tap-to-restore swatches made removal look reversible everywhere.
- **Schedules:** the "days above" note is hidden for a one-off (it has a date, not days),
  and the location banner counts only enabled sun schedules.
- **The log viewer follows new lines only while you're at the bottom.**
- `hueXYToRGB` returns null for y = 0.

## lightning-panel.js — `StormStopBar`, the app-wide Stop (v3.51.0)
A storm is the one thing here people start out of curiosity and then want OFF *right
now* — reported plainly: everyone is fascinated for about ten seconds and then urgently
wants it to stop. Its Stop lived inside that room's drawer, two taps deep and invisible
from every other tab.
- **It is APP CHROME, like the Live bar and the Favorites strip**, rendered from `app.js`
  above `<main>` — but `position: fixed` at the **bottom** of the viewport, because that
  is where a thumb already is and the top is full of tabs. `zIndex: 1100` clears the
  drawers and the full-window map editor (1000). `bottom` adds
  `env(safe-area-inset-bottom)` so an iPhone's home indicator can't sit on it.
- **It renders `null` when no storm is running**, so it costs nothing the rest of the
  time. `rooms` is `lightningActiveRooms` — the backend's own status, refreshed by SSE —
  so a storm someone ELSE started shows the Stop in every open session.
- One room ⇒ one wide "Stop the storm". Several ⇒ a "Stop all storms" plus one per room,
  because stopping the right room has to stay possible. Buttons are ≥48px tall on mobile:
  this gets pressed in a dark room.
- Stopping restores what the storm replaced, so it isn't instant — the button reads
  "Stopping…" until the room leaves `rooms`, and a failed stop hands the button back
  rather than leaving a dead control.
- Verified in the harness with the status GET faked (`tools/preview/_shoot_storm.mjs`,
  scratch) at 1440 and 402px: no real storm is started and no light in the house flashes.

## zones.js — live zone controls + zone management (v3.15.0)
A zone is a named group of ROOMS. It shipped in v3.9.0 as a **scheduling target only**,
with its editor collapsed inside the Schedules tab. That was the wrong shape twice: the
everyday use of a zone is a **panic button** ("all downstairs off" on the way to bed), and
grouping rooms is an organizational act that belongs beside assigning devices to rooms,
not buried under automation. So the file owns two components:
- **`ZoneBar`** — On/Off per zone, rendered in the **global bar next to "All Off"**, which
  means every tab. That placement is the feature: a panic button has to be reachable from
  wherever you already are. It renders **nothing** when no zones exist, so the bar stays
  clean for anyone not using them. Buttons disable while a command is in flight (a zone
  press fans out over several rooms and isn't instant).
- **`ZoneManager`** — create/edit/**rename**/delete, rendered at the top of **Assign
  Rooms**. Zones group rooms the same way rooms group devices, so both live on the
  organizational tab. It's a plain always-open card here, not the old collapsed disclosure.
  The name field is editable for existing zones (it used to be disabled because renaming
  wasn't supported); `saveDraft` compares against `_original` and, when they differ,
  **renames FIRST and only then saves membership** — the other order would upsert a second
  zone and strand the first. `onRenameZone` resolves to `true` or an error *string* rather
  than throwing, so a name collision keeps the editor open with the backend's reason
  showing instead of silently discarding the edit.

`app.js`'s `controlZone` POSTs `/api/zones/control` then `loadAll()` — a zone changes
several rooms at once, so resync rather than trying to predict the result optimistically.
**The Schedules tab no longer owns zones**; it still targets them (the Room/Zone toggle in
`ScheduleEditor`) and shows a pointer to Assign Rooms instead of a second editor, so
membership has exactly one place it can change.

**A pointer to another tab must BE a link (v3.28.1).** Naming a destination in prose and
then making the reader walk there is the layout apologizing for itself. Both places that
did it — the Schedules zones note and the empty-room text in `room-section.js` — now
render "Assign Rooms" as an underlined indigo button wired to `onNavigate(tab)`, which
`app.js` supplies as `setActiveTab`. **Any new copy that names a tab gets the same
treatment**; thread `onNavigate` down rather than reaching for a global. It's optional
everywhere it's used (the control renders inert, never broken, if a call site omits it).

**A tab opens at ITS top (v3.28.2).** `setActiveTab` in app.js is a `useCallback` wrapping
`setActiveTabRaw` + `window.scrollTo(0)` — the scroll offset belongs to the page you left.
Switching tabs is a route change with no route, so nothing reset it: following the zones
link from the bottom of Schedules (scrollY 255) landed on Assign Rooms at **scrollY 2836**,
because it's a far taller page and the retained offset was still valid there. **Wrapped at
the single setter, not at each link**, so no future call site can forget — use
`setActiveTab` and never the raw setter.

## Recovering an unreachable light (v3.14.0)
A Hue light wired to a wall switch reports `state.reachable: false` while the switch is
off. Flip it back and the **bridge** sees it immediately — but the app only learns by
asking again, and nothing said so, which read as "you must reload the page".
- **Nothing was broken.** `/api/hue/lights` is a live bridge query with no caching, and
  `loadAll()` calls it on **every** run (not just the first), so the header's ↻ already
  recovered a returning light. The gap was purely discoverability: ↻ is an unlabelled
  global icon, while Govee had an explicit **Re-scan** button. Don't "fix" this by adding
  caching or a bridge-side rescan — there is nothing to discover, the bridge already
  knows every paired light.
- **The OFFLINE badge on a LightCard IS the recheck control** (`onRecheck`). That puts the
  fix where the problem is visible rather than in Settings — the same idiom as
  click-the-name-to-rename. It falls back to a plain label when no handler is passed.
- `onRecheck` is dispatched by device type in app.js (`recheckDevice`): Hue re-queries the
  bridge (`rescanHue` — `/hue/lights` + `/hue/groups`, one round-trip, far cheaper than a
  full `loadAll`), Govee re-runs the LAN scan (`rescanGovee`). **A new LightCard render
  site should pass `onRecheck`**, or its offline devices become dead ends.
- Settings → Hue Bridge has a **Re-scan** button mirroring Govee's, and the list header
  reads "N of M reachable" with an unreachable count, so the state is visible there too.

## light-card.js — rename by clicking the name (v3.10.0)
The card **title itself is the rename control** — click it (a faint ✎ sits beside it) and
it becomes an inline input; Enter or blur saves, Escape abandons, and an `×` clears the
nickname back to the device's real name. `onFocus` **selects the whole name** so typing
replaces it (the rename-a-file behavior); without that the caret lands at the end and
you silently append to the old name. `saveEdit` skips the POST when the value is
unchanged, because blur fires on every dismissal.
- **Why it moved:** renaming used to live *only* inside the collapsed
  "Hue details / Govee details" disclosure. That label promises model/IP/MAC, so nobody
  looked there and it felt like Settings was the only place to rename. The disclosure is
  now metadata-only — **don't put naming back into it.** Settings
  (`SettingsDeviceRow`) keeps its Rename button; both hit the same `POST /api/nicknames`.
- This matches room rename in `room-assignment.js`, so the app has one rule: **click the
  name (or its pencil) to rename it.**

## favorite-lights.js — the pinned Favorites section (v3.33.0, promoted v3.35.0)
Star a light and it's pinned to the top of the app, on screen before any scrolling
happens. Config key `favorite_lights` (an ORDERED list of device keys — array order is
render order, so starring appends and nothing sorts it).
- **It is APP CHROME, not page content (v3.35.0).** It renders between the Live bar and
  `<main>`, so it's on **every** tab. It shipped inside the Rooms and All Lights tabs,
  which made it a sub-section of a page and meant it vanished the moment you went
  anywhere else — while its entire reason to exist is being the shortest path to a few
  specific lights. Same argument as the Live bar: a control you reach for constantly has
  to be reachable from where you already are. `FavoriteBand` gives it a full-bleed band
  (matching the Live bar's border) with the card constrained to `<main>`'s 1200px column,
  so it still lines up with the page below.
- **Each row reports scene progress** via `useSceneProgress` — a scene on the hexa runs
  13+ seconds, and this strip is where that light is actually reached, so a silent row
  would look inert mid-change.
- **The problem is distance, not discoverability.** With 26 devices, All Lights renders
  13 Hue cards then 13 Govee ones — single-column on a phone — so the three accent
  lights someone uses nightly sit past twenty they don't. The Rooms tab buries the same
  three inside a twelve-light room. Neither is fixable by tuning; the lights have to move.
- **Rows are compact and carry NO slider** — name + room + power toggle. Six favorites
  still fit above the fold, and there's no drag surface to brush past (see the
  `useThrottledControl` note above for why that matters on this exact list). Tapping the
  name expands the full card underneath.
- **The expanded card comes from `renderLightCard` in app.js** — the same function All
  Lights maps over. That's deliberate: the Govee segment context (`segmentColors`,
  `controlMode`, `segmentFillMode`, …) is a long prop list, and a hand-copied second one
  would fall behind and quietly give the hexa whole-light brightness. **New LightCard
  props go in `renderLightCard`, not at a call site.**
- **`All on` / `All off` over the strip is the point of it being a group**, not just a
  shortcut list: "turn on the hexa, globe and rope" is one press.
- **Deliberately a FLAT list, not named groups.** Starring needs nothing named or
  managed, and in practice the list *is* the group ("the lights I reach for"). Named
  groups stay a clean superset if several sets are ever wanted. Note `fixtures` was
  considered and rejected for this: fixture membership feeds scene adjacency (mates are
  forced distinct and borrow each other's spatial edges), so overloading it would
  silently change how every room scene colors those lights.
- The empty-state hint renders **only on All Lights** (`showEmptyHint`), because that's
  the one tab where the star it names is actually visible — on Rooms it's inside a
  collapsed room drawer. An unresolvable key renders a muted row with an **Unpin**
  button rather than vanishing.

## color-mode.js — the room color tool (most complex file)
Assigns colors/temperatures across a room's devices and applies them.
- **Deterministic assignment:** all assignment randomness goes through
  ``seededRng(`${roomName}|<mode>|${shuffleSeed}`)``, never `Math.random`. This keeps
  the same layout across sessions (phone vs PC). `shuffleSeed` is persisted; the
  Shuffle button bumps it.
- **Color vs White space:** `colorSpace` is `"color"` or `"white"`. White mode emits
  entries with a `kelvin` field; whole-device/Hue apply sends real CT, segments send
  the K→RGB approximation (calibrated server-side via `ct_rgb`).
  - **White ranges (`CT_PALETTES`, utils.js)** are Kelvin bands for Palette-in-white:
    Warm, Warm to Neutral (2000–4500K, v3.56.2), Neutral, Cool, All. A room saves
    its pick as an **index** (`ct_preset` in `room_color_state`), so **append new
    bands, never insert** — inserting shifts every saved choice after it onto a
    different band. The on-screen order is `CT_PALETTE_ORDER`, separate on purpose.
- **Segments vs whole is PER DEVICE (v3.18.0)** — `addressModeFor(key)` reads the
  `sceneAddress` prop (config `govee_scene_address`, backed by
  `POST /api/govee/scene-address`), and the **scheduler reads the same map**, so a
  scheduled palette paints the room the way Apply does. It was one toggle per room until
  now, which meant a rope light you wanted as one color forced the hexa panels to match.
  Devices with >1 segment get a row each in the panel, plus a "set all" shortcut.
  - `segCountFor(light)` must mirror the backend's `gv_segment_count` (configured count
    beats the SKU maximum). Diverge and a schedule addresses a different segment count.
  - This is NOT the light card's `device_modes` (which controls are shown) and NOT
    lightning's `govee_segment_mode`. Applying a scene used to bulk-write `device_modes`
    from the room toggle; that side effect is gone.
  - Setting a device to "whole" is the deliberate way to give a strip a single color,
    instead of relying on the arithmetic that used to produce it by accident.
- **A segmented device is colored AS A STRIP — `splitStrips` + `assignStrips` (v3.21.0).**
  Every segment of one device is held OUT of the room's positional walk / adjacency graph
  and cycles on its own `segIndex`: ABABABA for two colors, ABCABCA for three, whatever
  else is near it in the room. Applies to the **discrete-color modes only** — palette,
  custom, teams/ncaa/flags. **Gradient, Tonal and Beacon are deliberately untouched**:
  they're spatial by design, and a gradient sweeping across a laid-out hexa row must
  follow position.
  - **Why:** segments were just more entries in the shared walk, so any other light in the
    same row band stole a column index and flipped the parity mid-run. A Triple Lamp at
    y=7 sitting between hexa panels at y=8 turned ABABABA into **ABBABAB** — two adjacent
    panels the same color, halfway along a 7-panel run. The linear branch had the same
    flaw via x-interleaving. This also subsumes the older "synthetic strips" carve-out:
    laid-out and un-laid-out segments are now treated identically.
  - **The trade:** a strip's cycle wins over harmony with its neighbours, so a panel can
    match the lamp beside it. For a run that reads as one object that's right, but it is a
    change of priority — don't "fix" it by folding strips back into the graph.
  - Per-device seeded phase, so Shuffle still re-rolls which color a strip opens on and
    two strips in a room don't lock-step.
  - **FLOOR PLANS ONLY (v3.48.2) — a LINE is one walk, end to end.** v3.21.0 applied the
    split to lines too, reasoning that "a lamp interleaved by x shifts everything after
    it". On a line that shift is exactly right — position IS the order — and splitting
    produced the one thing a line must never show: neighbors the same color wherever a
    strip met a loose light. Reported on Exterior Front with the LA Rams (two colors):
    Lampost blue → Outdoor A blue, Outdoor D gold → Garage gold. Every strip alternated
    within itself and the loose lights alternated among themselves; nothing alternated
    across the seam. `lineOrder(placed, devices)` now orders every whole device AND
    every segment by its own position (a synthetic segment collapses to its parent's
    spot, ties by device then segment) and Palette / My Colors / Teams / NCAA / Flags
    each walk that list once on a line. **It is the preview swatches' own sort, on
    purpose** — the order colors are dealt in and the order they're shown in must be one
    order, or the preview displays repeats the dealer never meant. Verified against the
    old code on the live data: Exterior Front went from 2 repeats (Rams) and 1 (France)
    to 0, and Living Room, a floor plan, rendered identically in all four modes.
- **Teams / NCAA / Flags modes** are preset-color modes backed by `palette-data.js`
  (`PRESET_TEAMS` NFL/NBA/MLB/NHL, `PRESET_NCAA` Power 5, `PRESET_FLAGS` ~195
  countries). A searchable `PresetPicker` selects one entity by name; its hex colors
  (true black filtered via `isNearBlack` — brightest-channel test, so dark-but-vivid
  colors like navy `#041E42` are kept) are assigned with the shared `cycleAssign`
  — the same positional cycle as Custom mode — and honor the shared `ShadeToggle`
  (`customShadeMode`: exact colors, or tonal shades per color). These modes are
  color-only: they ignore the Color/White space (the toggle is hidden via
  `isPresetMode`). Selection persists as `selected_team`/`selected_ncaa`/`selected_flag`.
  - **Colors can be left out (v3.48.0).** Reported: *"I can remove colors from a palette
    but I can't remove colors from a team or flag scene."* Palette removes by editing its
    own working copy; a preset's hex list is fixed data, so here removal is an
    **exclusion** — `presetExcluded = {kind: {name, idx}}`, indices into
    `presetColors()`. It is **keyed by the name it was made against** (`presetExclusion`),
    so an exclusion made on France can't leak onto Italy, and switching back to France
    finds it again. `keepPresetColors` never returns an empty set, and the picker disables
    the last remaining swatch — a scene needs one color. The cycle's seed key ignores the
    exclusion on purpose, so dropping a color keeps the room's phase instead of
    re-rolling the layout.
  - **The UI is `RemovableSwatches`** (color-mode.js), which `PresetPicker` renders under
    the selected name when given `onToggleColor`: the Palette block's 32px swatch + corner
    × so the two read as one gesture. A left-out color stays on screen, faded and dashed
    (the lightshow's OFF style), because unlike a palette there's no + stepper to get it
    back; tapping it restores, and "Use all colors" resets. It's a standalone component
    because the per-light panel uses it for modes that have no `PresetPicker` at all.
  - Persisted as `preset_excluded` through the usual three places (snapshot in
    `applyColors`, `RoomColorStateRequest`, the `seededRoom` hydration). With that, every
    room-panel mode that holds a color LIST can drop one: Palette, My Colors, Teams, NCAA,
    Flags. Gradient, Tonal and Beacon are built from a single base color, so there is
    nothing to remove.
- **Custom mode assignment is a positional cycle, not an adjacency graph.**
  `computeCustom` sorts devices spatially (linear → left-to-right; floor plan →
  row-major) and colors them `A,B,C,A,B,C…` along that order, shifting each row by one
  so neighbors differ (clean `ABAB` instead of clumped `AABB`). **In a LINEAR layout the
  cycle starts on color 0 with no rotation (v2.19.7)** — the custom colors map in order
  to lights left-to-right (color 1 → leftmost light/segment), which is what people
  expect from a strip; Shuffle does not reorder a line. Floor plans still use a
  shuffle-seeded `offset` + per-row shift. "shades" mode advances a shade on each wrap. `buildAdjacency` is still
  used by Palette/Gradient/Beacon/CT-pool modes — don't delete it. **Segments now
  spatially constrain neighbors (v2.14.2):** the old relaxation skipped every spatial
  edge that touched a segment of a different device, so two side-by-side strips (and a
  strip next to a bulb) had *no* adjacency constraint and palette colors clumped. Now a
  segment constrains nearby segments of other devices and nearby whole lights; only
  same-parent segment pairs are still handled purely by the intra-device rule. A lone
  hexa close to other lights may over-constrain a small palette; the palette cost model
  (below) degrades gracefully rather than failing. Each custom seed
  slot can be Color (hue) or White (a `kelvin` temperature); `applyMinSat` must not
  saturation-clamp `kelvin` entries. **A Color seed has Hue | RGB | Favorites tabs
  and a ★ Save button** (RGB v3.56.3, Favorites + Save v3.57.0) — the same set every
  ColorPicker offers. The hue bar only reaches fully saturated colors, so the RGB
  tab (the shared `RgbSliderInput` + `HexColorInput`) is how an exact color gets in,
  and ★ Save puts it in the app's **favorites** (`onFavoritesChange`, `{r,g,b,label}`,
  the label defaulting to `r,g,b` like the picker's). There is deliberately no second
  store of "saved My Colors": a saved seed is an ordinary favorite, so it's also
  offered in every other picker and in the light show's "My colors" source. The
  button reads ★ Saved (disabled) when that exact color is already a favorite. Which
  tab each seed shows is view state (`customTab`, `{index: "hue"|"rgb"|"fav"}`,
  re-keyed when a seed is removed). The channel sliders commit on a throttle, so they
  update through a functional `setCustomColors` — a closure over the seed would drop
  a channel changed in between.
- **Curated palettes are VARIABLE length (2–8 since v3.61.0; 3–8 from v3.58.0, 4–8 before) — never pad to a fixed count (v3.13.0).**
  Every library palette used to be exactly 8 colors, so any theme with fewer real ideas
  was filled out with tints of colors already in it: "Watermelon" was 2 hues across 8
  slots (four reds, four greens), and an audit found near-duplicates in **152 of 160**
  palettes ("Fourth of July" listed `#f0f0f0` twice). Since the palette is a *pool* the
  room draws from, those tints surfaced as "one light is just a paler version of that
  other one". The library was re-cut with a **hue-family** test — not overall perceptual
  distance, which can't see the problem (a red and a lighter red have zero hue difference,
  so any hue-weighted metric scores them "far apart" on lightness alone). Two colors
  within ~15° of hue earn separate slots only with a real tonal gap (~0.15 lightness);
  near-neutrals are judged on lightness alone; floor of 4. Deliberately monochromatic
  themes (Cranberry, Noir, Snowfall) are legitimate — they're just shorter now.
  **When adding a palette, list only genuinely distinct colors.**
- **Colors a bulb shows as the SAME are one color (v3.61.0).** A light shows hue
  and saturation; darkness is only less light, and the scene sets the level. So
  Halloween's `#8C3CC8` purple and `#5A1E78` "dark purple" (0.018 apart in Hue xy)
  are one purple — and on 2026-10-08 the Exterior Front's two door lights got
  exactly that pair and showed the same color side by side, while every
  "neighbors differ" rule was satisfied, because both sides compared values (the
  hub exactly, this file with lightness counted as distance).
  - **`ledDistinct` (utils.js) merges look-alikes before any color-list mode deals
    colors**: `computePalette`, `computeCustom` (exact only — Shades mode's tonal
    steps are the point of it), `cycleAssign` (Teams / NCAA / Flags, exact only) and
    light-scene's `cycleDownStrip`. Same-ness is `ledSame`: Hue xy (the same RGB→xy
    the hub sends) within `LED_SAME_XY` (0.03); whites by Kelvin; near-black never
    merges. The brightest member of a group is kept (a Govee light shows exactly the
    RGB it's sent). It repeats until nothing merges — swapping in a brighter member
    can make it a look-alike of another kept color (Dreamy did).
  - **Mirror of `lightshow.led_xy / led_same / led_distinct` on the Pi.** Keep the
    math and the threshold identical: a parity check compared all 120,295 color
    pairs in the library and every merged palette, with zero differences.
  - **The library was cleaned with the same rule**: 51 palettes lost a look-alike,
    Savanna and Zen (one color on a bulb) were dropped, and the minimum became 2
    colors. `tools/build-palette-library.py` now refuses a look-alike pair, so one
    can't come back. Changing `LED_SAME_XY` means re-running that generator.
  - **Shades of one color only where that color IS the theme (v3.78.1, Dan's
    rule).** Hanukkah keeps its blues, Valentine's its reds and pinks, St. Patrick's
    its greens, and the one-color palettes (Pine, Frostbite, Romantic, The Matrix,
    the Autumn / Warm / Earth ones) keep their steps. Everywhere else a second shade
    wastes a light even when `ledSame` doesn't merge it: Christmas lost its dark
    green, Fourth of July its light red and light blue, Day of the Dead its yellow
    (its orange is the marigold), Mardi Gras its extra purples. 46 palettes were
    trimmed or had a near-twin swapped for a different color. Thanksgiving (six
    oranges and golds) and Snowberry were left: Dan picked both off the lights.
- **A palette can be listed in a second category: `also` (v3.58.3).** Each holiday
  palette keeps `category: "Holidays"` and is ALSO offered in its season — Halloween,
  Day of the Dead and Diwali under Autumn; Christmas, Hanukkah, New Year, Lunar New
  Year and Valentine's under Winter; Fourth of July under Summer; St. Patrick's under
  Spring. It is one palette with one name, never a copy, because names are what
  schedules store. **Every category filter goes through `paletteInCategory(p, cat)`**
  (utils.js) — the Scenes picker, `light-scene.js`, and `palettesFor` (schedule editor +
  light show panel) — and the Pi's `palettes.in_category` applies the same rule, so a
  schedule drawing "a random Autumn palette" can pick Halloween. "All" still lists each
  palette once. The build script checks every `also` names a real category other than
  the palette's own.
- **No brown, tan or gray in a palette — an LED can't show them (v3.58.0).** A bulb
  shows a color's hue and saturation; darkness is only less light, and the scene sets
  brightness itself. So brown comes out as plain orange, tan as a washed-out peach, and
  gray as white. The LED pass replaced brown with a 3000K soft white `[255, 214, 136]`
  and tan/gray with a white by the palette's intent (that 3000K warm, or 6500K
  `[255, 253, 255]` cool; gray always cool, so silver can't turn gold). A cream or pale
  yellow merged into the white a palette GAINED, since they read as the same light;
  creams elsewhere, pastels, maroon and olive were left alone. 14 palettes that were
  nothing BUT these colors were dropped (Hot Cocoa, Sahara, Polaroid, Desert, Tundra,
  Sandstone, Mocha, Driftwood, Stone, Espresso, Wheat, Wes Anderson, Noir, Spaghetti
  Western), and 3-color palettes became legal so the autumn ones survived.
  - **The whites are the RGB a Hue bulb actually renders at that Kelvin**, found by
    searching for the RGB whose xy (via `_rgb_to_hue_xy`) lands on the blackbody point.
    The usual Tanner-Helland `kelvinToRGB(2200)` = `(255,146,39)` lands at xy (0.579,
    0.391) on a bulb, which is ORANGE, not 2200K. Don't use `kelvinToRGB` to put a
    "white" into a palette.
  - 3000K was chosen over the 2200K first asked for because a true candle white is a
    deep gold and sat on top of the autumn ambers (10 look-alikes vs 6).
  - **`tools/build-palette-library.py` enforces it** — `led_problem()` refuses brown,
    tan and gray, so a new palette can't bring them back. Its thresholds are the ones
    this pass used; keep them in step.
- **The library itself moved OUT of this file in v3.17.0.** `paletteLibrary` is now just
  `PALETTE_LIBRARY` from the generated `palette-library.js`, because the scheduler's
  random-palette action needs the same table on the Pi. Add palettes in
  `backend/palette_library.json` and re-run `python tools/build-palette-library.py` —
  editing the generated JS is silently undone by the next regeneration.
- **Picking a library palette adopts ITS length**, replacing both `paletteColors` and
  `paletteSource`. It used to keep whatever count was showing and pad the difference via
  `extendPalette` — whose first extension round is a *lighter tint* of an existing color,
  which would re-create exactly what the re-cut removed. The +/− stepper still grows a
  palette deliberately (and still generates tints when it runs out of real colors —
  that's the user asking for more slots, not the library deciding for them).
- **Palette is a shuffle pool, not a per-light list (v2.17.0):** do NOT trim the palette
  down to the light/segment count. `computePalette` already picks a distinct, room-sized
  subset from the full `paletteColors` and Shuffle (`shuffleSeed`) re-rolls which colors
  are used — so a 2-light room with an 8-color palette cycles through all 8 across
  shuffles. Trimming to slot count strands the rest of the palette and makes Shuffle
  repeat the same two colors — don't reintroduce it. The room only ever *shows* as many
  colors as it has lights; the extras stay in the pool. (Stepper/seeds keep their plain
  caps: palette ≤24, custom seeds ≤4.)
- **ONE continuous cost model decides every palette assignment (v3.37.0). Read this
  before touching adjacency.** `computePalette`'s floor-plan branch is a standard
  constraint solve — greedy seed (most-constrained entry first) → local-search swap pass
  → single-entry repair pass. The *search* was never the problem. The **cost model** was,
  and it had been patched three times without being made coherent, which is why
  "adjacency" kept coming back.
  - What was wrong: the three phases judged "conflict" three incompatible ways — a hard
    boolean gate with a relax-1/relax-2 ladder in the greedy pass, a binary 1-or-100 cost
    in the swap pass, and a *recolor only if some color violates nothing* rule in the
    repair. Worst of all, **an exact repeat and a merely-similar pair cost the same.** So
    on a 3-bulb fixture the optimizer was genuinely indifferent between
    `(crimson, crimson, yellow)` and `(orange, crimson, pink)`. A person is not.
  - Compounding it, the old `colorDist` **clamped** any pair within 0.15 hue of each other
    to `Math.min(0.13, …)` — below the 0.15 conflict gate — no matter how far apart their
    lightness was. On the reported palette (orange / pale gold / crimson / pink) that left
    only THREE legal adjacent pairs out of six, and those three contain no triangle: a
    valid 3-coloring of a 3-bulb fixture **did not exist**. The room wasn't unlucky, it
    was unsatisfiable, and the code had no way to say so.
  - What replaced it: one `conflict(ci, cj)` used by all three phases.
    `perceptualDist` is unclamped (`dh*2 + dl*0.9 + ds*0.35`, with a near-grey branch
    where hue is meaningless); the penalty is `0` at/above `COMFORT_DIST` (0.28) and rises
    smoothly to `DISTINCT_CAP` (0.8) as colors converge — while an **exact repeat always
    costs 1**. That gap is the invariant: *a repeat is worse than any two distinct
    colors.* It is what makes three colors across three bulbs win when the palette holds
    no perfect answer, which is the normal case. `pairCost` multiplies by
    `FIXTURE_VIOL_COST` (100) for fixture mates / segment siblings.
  - **Fixture mates are weighted by closeness on the map (v3.69.1):**
    `FIXTURE_VIOL_COST × (1 + 1/(1 + distance))`. With fewer colors than bulbs (two
    colors on the three-bulb Triple Lamp) every assignment breaks exactly one mate pair,
    and at a flat 100 they all cost the same — so the dealer gave red, green, green
    (the two side-by-side arms matching) as often as red, green, red: 10 of 50 shuffles
    on the real Living Room were red-green-red. Now the unavoidable repeat lands on the
    two bulbs farthest apart (50 of 50). This relies on the members' map positions
    following the lamp's real arrangement; mates with no position keep the flat cost.
  - Consequences worth knowing: usage balance is now a **tie-break, not the outer loop**
    (balanced-but-ugly used to beat slightly-lopsided-but-clean); the greedy pass can
    never run out of candidates, so relax-1/relax-2 are gone; and the repair takes the
    least-bad color under a strict-improvement test, so it always makes progress and can
    never make a room worse. Net −54 lines.
  - **If you change any constant here, run `tools/preview/fixture-check.mjs`** — it
    sweeps palettes against the real room and fails if a fixture ever gets fewer distinct
    colors than it has bulbs. The reported palette scored 2-of-3 on 12/12 shuffles before
    this change and 3-of-3 on 12/12 after; typical library palettes (Cotton Candy, Pop
    Art, Frostbite, Autumn) passed both before and after, which is exactly why this class
    of bug kept slipping through hand-testing.
- **Palette on a LINEAR layout uses a positional cycle, NOT graph-coloring (v3.7.1):**
  `computePalette` branches on `isLinear`. Floor plans keep the graph-coloring + swap +
  repair path. But a compacted line seats entries ~1 unit apart, so the spatial adjacency
  graph (threshold 8) makes each node adjacent to ~7 others per side; with a small palette
  (e.g. the user drops to 3 colors via the stepper) that graph is uncolorable and the
  relax fallbacks emit *adjacent repeats* (the reported bug). The linear branch instead
  lays colors down as a repeating cycle `ABCABC…` along the left-to-right order (same
  proven approach as Custom/`cycleAssign`), which guarantees distinct neighbours whenever
  N≥2 → clean `ABAB` / `ABCABC` / `ABCDABCD`. `orderPaletteForCycle()` (module scope)
  first orders the palette so consecutive cycle positions are perceptually distinct — the
  "which color is A/B/C" decision — which matters at N≥4 (a no-op for N≤3). Shuffle still
  rotates the starting phase so short strips re-roll which colors appear. Don't route
  linear palette back through the graph-colorer.
- **Un-laid-out segments cycle too, even on a FLOOR PLAN (v3.8.1):** a segmented device
  whose individual segments were never dragged onto the map gets SYNTHETIC positions (a
  short horizontal spread at the device's spot in `placedColorLights`, flagged
  `synthetic: true`) purely so gradient/beacon vary. Those positions carry no real spatial
  info, so `computePalette` now holds them OUT of the graph-colorer (`buildAdjacency`/the
  forward pass run over `anchored` = non-synthetic only) and instead lays a per-device
  positional cycle (`ABCD…`, via `orderPaletteForCycle` + a phase seeded on
  `…|${parentKey}`) over each strip afterward. Before this, two un-laid-out strips dropped
  at the same corner (e.g. a globe at (14,1) + a rope at (14,2)) produced ~30 mutually-
  adjacent nodes a small palette couldn't color, so the relax fallback emitted an
  arbitrary assignment (the reported "odd adjacency" bug). Laid-out segments (real
  positions) stay anchored and graph-colored normally — their cross-device borders still
  matter. **Preview swatch order (v3.8.2):** each swatch sorts by its entry's OWN placed
  position (via `placedByKey`) so the list mirrors the physical run of lights — on a
  LINEAR strip that means laid-out segments interleave with whole devices exactly as they
  sit on the map (the true left-to-right order), and the cycle reads as a clean ABAB/ABCD
  with no false adjacencies. ONLY a **synthetic** segment (a segmented device never
  dragged out — its segments would otherwise share an x-coordinate and interleave
  meaninglessly) collapses to its parent's spot so that strip stays contiguous + in
  segIndex order. Ties break by device then segIndex. (v3.8.1 grouped EVERY segment by
  device, which was right for synthetic floor-plan strips but reordered laid-out linear
  strips and showed false adjacent repeats — don't go back to unconditional grouping.)
- **Every color light in the room gets a color, placed on the map or not (v3.77.0).**
  The panel built its lights from the map's placed positions only, so a light added
  to a room got NOTHING from Apply until someone laid it out, with no word on screen
  (the Stick Light, the day it arrived). The Pi's own palette builder always dealt
  unplaced lights last, so the same room differed by path. Now
  `unplacedColorKeys` (color lights in the room, not in `layout.devices`, passing
  the vendor filter) are handled two ways: **nothing placed** → they stand in a row
  (`placeEntries(k, {x: i*5, y: 0}, true)`) so every mode works; **some placed** →
  `fillUnplaced` (in `pipeline`, before Scene fill) gives each the preview color on
  the FEWEST lights (ties by the shuffle seed), avoiding a fixture mate's color, and
  a segmented one cycles those colors along its segments. An amber note names them
  ("Not on the room map: Stick Light…") with a link to Room Map (`onNavigateMap`).
  In the preview they sort last.
- **AiDot lights are scene lights (v3.77.0).** RoomSection passes `aidotLights`
  (`aidotSceneLights`: with a key, `capabilities` from `rgbw`/`cct`) and
  `buildScenePlan` emits `aidot: [{slug, r,g,b | color_temp_kelvin, brightness}]`.
  They join only with the vendor filter on "All". `lightMap` keys through
  `deviceKey` now — never rebuild the Hue-or-Govee ternary.
- **Selectable before layout (v2.17.0):** the mode/palette UI is gated on
  `hasColorLights`, not `hasLayout`, so a palette/scene can be chosen (and persisted)
  before the room map is laid out — a warning banner ("Finish setting up the room layout
  in Controls…") shows above it. Preview + Apply still require a layout (`generatePreview`
  no-ops without one, and Apply is disabled while `preview` is null).
- **Target vendor:** `targetVendor` (`"all"`/`"hue"`/`"govee"`) filters which devices
  apply (toggle only shown when both vendors are present). Persisted as `target_vendor`.
- **Apply is backend-driven (v2.13.0).** `applyColors` resolves the preview into a
  plan (base seeds, hue, govee_whole, razer, cloud segment groups batched by color)
  and sends it in **one** `POST /api/scenes/room-apply`. The backend owns all the
  timing/staggering in a background task, so the browser can be closed right after
  Apply. The frontend does NOT schedule the sends anymore.
- **Progress + cancel over SSE:** the backend emits `scene_apply` events; `app.js`
  re-broadcasts them as a `window` `"lightemup-scene-apply"` CustomEvent, and a
  ColorMode effect (filtered by `roomName`) drives `applying`/`applyPhase`/`applyDone`/
  `applyTotal`/`applyLabel`/`applyEndAt`. So any open session shows live progress, not
  just the one that pressed Apply. Cancel → `POST /api/scenes/room-apply/cancel`.

- **Tonal and the White modes fall back to the LEAST BAD shade (v3.51.1).** Both assign
  most-constrained-first and prefer a shade ≥2 steps from every assigned neighbor; when
  nothing satisfied that, they took the first SHUFFLED shade — which could hand a segment
  the very shade its neighbor already had. On a strip every segment neighbors every
  other, so any run longer than the number of gap-respecting shades ends up there: the
  same neighbor-repeat class as the v3.48.2 line bug, in the two modes that fix never
  touched. `furthestShade` takes the index furthest from every assigned neighbor, ties
  broken by the existing shuffle so Shuffle still re-rolls the arrangement. It cannot
  give eight distinct shades to ten lights; it does stop repeating while a shade is free.

## light-scene.js — scenes for ONE segmented light (v3.34.0)
`LightScenePanel` renders inside a LightCard's Segments section (any Govee device with
>1 segment) and offers Rainbow / Palette / My colors / Shades / Beacon / One color /
Teams / College / Flags / Last colors across that device's segments.
- **Why it's not ColorMode with a filter.** A room is a 2D arrangement needing an
  adjacency graph, fixtures, a vendor filter and a spatial walk; one strip is a **1D run
  where segment index IS position**. That makes Shades and Beacon meaningful here (the
  direction is *along* the run — forward / reverse / middle-out / ends-in) at a fraction
  of the machinery. Threading a `restrictToKey` through color-mode.js's ~2800 lines and
  hiding half its UI would have been worse in both directions.
- **The backend needed almost nothing.** `/api/scenes/room-apply` already takes a fully-
  resolved device payload; `room` was only ever a label and a task key. The panel builds
  the same plan shape for one device and adds `scope` — see the backend note for what
  that keys. **Nothing is recorded to "Now showing"**: one hexa going rainbow does not
  make the room rainbow.
- **Reuses the pure helpers from color-mode.js** (`orderPaletteForCycle`,
  `presetColors`, `PresetPicker`) rather than copying them, which is why it must load
  after it. **`orderPaletteForCycle` returns INDICES, not colors** — treating the
  return as colors renders every segment transparent, and that shipped-looking bug was
  caught only by screenshotting the preview.
- **Rainbow deliberately skips that re-ordering** (`preserveOrder`). The function
  maximises contrast between adjacent positions, which is right for a palette and wrong
  here: it turns ROYGBIV into R,G,V,Y,B,O,I — seven nice colors that aren't a rainbow.
  For Rainbow the *sequence* is the look.
- **`ROYGBIV` is LED-tuned, not textbook.** Pigment indigo (#4B0082) and violet
  (#9400D3) are ~7° apart in hue and both dark, so on a panel they read as two dim
  purples and one band looks nearly off. The constant keeps the seven named bands but
  spreads them across the hue circle at full saturation.
- **The cost is stated in the UI, on purpose.** Segments go over Govee's **cloud** V2
  API (every segmented SKU in `GOVEE_SEGMENT_INFO` is `cloud_v2`), rate-limited to about
  one color change every 1.8s. Colors are batched — each distinct color is one call —
  but a 7-color rainbow on 7 panels is the worst case for batching and genuinely takes
  ~13s. **Don't remove the estimate**; a user who isn't told assumes it hung. The LAN
  razer protocol would be instant and is deliberately not used (it reverts after 60s
  without keepalives).
- **Every list mode can leave colors out (v3.48.1)** — Rainbow, Palette, My colors,
  Teams, College, Flags — with the same `RemovableSwatches` row and the same
  `presetExclusion` / `keepPresetColors` helpers as the room panel, so there is one
  rule, not two. `listSource` is the single place a mode says which list it draws from
  and what that list is called; the exclusion is `{[mode]: {name, idx}}` keyed by that
  name — the palette's name, the team's, and for My colors a **fingerprint of the saved
  colors**, so editing favorites can't point stale indices at different colors. Rainbow
  keeps its sequence with a band left out (`preserveOrder` still applies). Unlike the
  room panel nothing here persists, matching the rest of this panel's choices — the
  applied look is what's remembered. One color, Shades and Beacon are built from one
  base color and Last colors replays what's stored, so none of them has a row.
- "Last colors" re-sends the stored `segment_state`, which survives restarts — the
  useful case being a device that was power-cycled, clearing its segments while the hub
  still remembers them.
- **Brightness dims LIVE; it is not a scene parameter (v3.35.2).** It used to only take
  effect on the next Apply, so nudging the level re-ran the whole 13-second
  segment-by-segment scene — the Pi's log from the first real rainbow test shows exactly
  that, a second `room-apply` and another seven cloud calls. It now posts
  `/govee/segments-brightness`, which is ONE whole-device LAN command that leaves the
  per-segment colors alone. The value still rides along on the next Apply. Beacon is the
  one mode where it also shapes the falloff, and that's still baked in at apply time —
  the live dim is a master level on top, so both remain true. The slider seeds from
  `segmentBrightness`, because a control that dims live must not misreport the level.
- **The segment-state re-read is keyed to the DONE event, never a timer.** It was
  `setTimeout(onApplied, (etaSec + 1) * 1000)` and it lost the race by about a second:
  the log shows the seven segment calls at `:29 :31 :33 :35 :37 :39 :41` and the re-read
  at `:40`, so the card's strip captured six of seven and drew the last segment as "not
  set" while the light itself was correct. The backend emits `done` only after every
  call has completed and persisted. **Don't replace this with the run's `config` event
  either** — that one carries the applying client's id, and a client ignores its own
  echoes, so the session that pressed Apply would never refresh.
- **Status is reported in THREE places, deliberately (v3.35.0):** the panel footer (bar +
  the backend's live label + countdown, replacing the Apply button), the **light card's
  own header** ("Applying scene" + a compact bar), and the **favorites row**. The room
  equivalent has always had this — the room header strip says "Applying…" whether or not
  the Scenes panel is open — and the per-light version originally had progress only at
  the bottom of an open panel, on a card tall enough that it's off-screen on a phone. For
  a 13-second operation that reads as no feedback at all. All three go through
  `useSceneProgress`, so there is one listener implementation, not three.

## schedules.js — Schedules tab + Settings Location card (v3.8.0)
`SchedulesTab` (its own nav tab) lists schedules with a human trigger summary, a
next-run hint, an enable toggle, edit, and a two-step delete; `ScheduleEditor` is the
add/edit form; `LocationCard` renders in Settings.
- **Scene actions are captured, never authored here.** All the scene math lives in
  `color-mode.js` in the browser, so a scene schedule stores the resolved apply plan.
  The editor shows a captured scene read-only ("build it again in that room's Scenes
  panel and capture it") and **locks the room select** — the plan is device-specific.
  White and Color actions ARE authored here (presets / `ColorPicker` + brightness).
- **`buildScenePlan()` in color-mode.js is the single source of the apply plan.**
  `applyColors` POSTs it and "⏰ Schedule this look" snapshots it — extracted from
  `applyColors` precisely so the two can't drift. It stamps **`mac` on every Govee
  entry** (`base_seeds`/`govee_whole`/`razer`; `cloud` already had `device_mac`) so the
  backend can re-resolve DHCP IPs at fire time. **Anything you add to the plan must be
  added inside `buildScenePlan`, not in `applyColors`.**
- **Handoff:** the button calls `onScheduleLook(plan)` → `room-section` adds the room
  name → app's `handleScheduleLook` stashes `pendingScheduleScene` and switches to the
  Schedules tab; a `SchedulesTab` effect opens the editor pre-filled and calls
  `onConsumePending()` so revisiting the tab doesn't reopen it.
- **Palette actions ARE authored here — they're recipes, not snapshots (v3.17.0).**
  `PaletteActionEditor` builds `{type:"palette", source:"category"|"list", category,
  palettes[], brightness, segments}`; the Pi picks one candidate and assigns it to the
  room's lights *when it fires*, so the same schedule looks different each night. This is
  the opposite of a scene action, and both belong: a scene is exact and frozen, a palette
  is varied and survives room edits.
  - **The preview is the feature, not decoration.** You will never watch this schedule
    fire, so every surface shows the actual colors: the editor grids the whole candidate
    set as `PaletteCard`s, chosen palettes appear as removable chips **that stay visible
    while you browse other categories** (picks span categories; the grid shows one), and
    each saved row gets a `PaletteCandidatePeek` — up to four color bars plus "+N".
  - **No segments checkbox here (removed v3.18.0).** Whether a Govee device is painted per
    segment is a property of the device, set in that room's Scenes panel and shared with
    the backend — a switch on the schedule could only disagree with the room.
  - **`paletteCandidates()` must mirror the backend's `palettes.resolve_candidates()`.**
    If they drift, the editor previews a set the Pi won't draw from. Same for the two
    virtual categories, `Featured` and `All` — the backend understands both.
  - `actionSummary` refuses to overstate: one candidate reads "always <name>" (it isn't
    random), and a list whose palettes no longer exist says so rather than "0 palettes".
  - **"Try one now"** (`POST /api/palettes/apply`) resolves and applies through the exact
    path the scheduler uses, so what you see is what will run. It drives real lights —
    the button says so.
- **`palette-library.js` is GENERATED — never hand-edit it.** Source of truth is
  `backend/palette_library.json`; regenerate with `python tools/build-palette-library.py`
  and commit both. It defines `PALETTE_LIBRARY` (147 palettes, variable 2–8 colors) and
  `PALETTE_CATEGORIES`, and must load **before** `color-mode.js` and `schedules.js`.
- **"Apply to: A light" (v3.73.0)** beside A room / A zone: a select of every light in
  a room (`scheduleLights` from app.js, by name, "Name · Room") and only Turn on /
  Turn off, plus the usual "Then turn off". Choosing it makes the action
  `{type:"power", on, light}`; leaving it goes back to a White look. The list row
  names the light (`targetSummary(action, lightNames)`). Verified at 390/1440
  (`_shoot_lightsched.mjs`, scratch) with the save POST blocked.
- **Editing a schedule opens the editor IN PLACE of its row (v3.76.3).** It used to
  render at the top of the list, so tapping Edit on a row scrolled down the page drew
  the editor off screen and nothing seemed to happen. Now the row is replaced by the
  editor (`renderEditor()`), which grows downward from where the tap was; if that row
  was partly above the screen it scrolls to the editor's top. A NEW schedule (and
  "Schedule this look") still opens at the top, beside "+ New schedule". Verified at
  390/1440 (`_shoot_schededit.mjs`, scratch) with writes blocked.
- **Switching action type REBUILDS the action, it doesn't merge (v3.19.1).**
  `setActionType(type, override)` keeps the target and takes that type's own fields from
  `ACTION_DEFAULTS`, so a saved `power` action can't carry a stray `kelvin` (noise in
  config.json and in a backup, and it reads as though power sets a color). What you'd
  entered for the type you're leaving is remembered in `typeMemory` — **component state,
  not the action** — so White(6500K) → Color → White still restores 6500K without 6500K
  ever being stored inside a color or power action. **Use `setActionType` for type
  changes and `patchAction` only for fields within the current type.**
- **The action picker is grouped by OUTCOME, not by action type (v3.19.0):**
  "Turn on and set" → White / Color / Palette, then "Or just" → Turn off / Turn on, last
  used look. "On/Off" was never a peer of the look actions — `_apply_room_white` and
  `_apply_room_color` already send `on=true` with the color, so nobody schedules "on"
  and then separately schedules a look. Only OFF is a distinct outcome, and it now takes
  one click instead of two (pick On/Off, then pick Turn off). `{type:"power", on:true}`
  survives as "Turn on, last used look" because it IS distinct: it sends only `{on:true}`,
  each light returns to what it remembers, and nothing is recorded to compare against
  later. **Storage is unchanged** — this is labelling and grouping only.
- **Sun offset is a direction BUTTON plus a non-negative magnitude (v3.18.1)**, stored as
  one signed `offset_min` (negative = before). It used to be a single signed number field
  and was unusable: it prefilled `0` that couldn't be cleared (`Number("")` is `0`, so the
  zero came straight back), typing into the prefilled zero left `010`, and the minus sign
  was **unenterable** — a controlled numeric input can't hold the intermediate `"-"`
  because `Number("-")` is `NaN`. `offsetDir` is its own state rather than derived from
  the sign, so choosing "Before" at 0 minutes doesn't snap back (`-0 < 0` is false).
- **Any controlled number input needs a `draft` string.** Bind `value={draft ?? String(n)}`,
  set `draft` from the raw text on every change, commit only when it parses, and clear
  `draft` on blur (which also normalizes `010` → `10`). Binding a number straight to
  `value` makes the field unclearable. `RgbSliderInput` in `components-shared.js` is the
  reference implementation.
- **Day numbering is 0=Monday** (Python's `weekday()`), NOT JS `getDay()`'s 0=Sunday.
  `nextRunLabel` converts with `(getDay() + 6) % 7`. Get this wrong and every weekly
  schedule is off by a day.
- **Saving is NOT fire-and-forget** (the one deliberate exception to the optimistic-UI
  rule): the backend mints the id and owns the list, so `saveSchedule` awaits the
  response and takes `res.schedule`. A schedule that silently failed to save is worse
  than a slow save — it just never fires, with nothing on screen to say so.
- **Location card: four ways in, all offline (v3.10.0).** "Type your latitude" is an
  expert-only ask, so `LocationCard` has a method switcher: **Use my location**
  (`navigator.geolocation`), **US ZIP code**, **Nearest city**, and **Google Maps** (link +
  the right-click-to-copy steps, with a paste box that parses `41.878, -87.629`). All four
  converge on the same `onChange(lat,lng)` → `POST /api/location`, and a banner at the top
  states whether location is set at all. **No geocoding API is used** — ZIP and city resolve
  against `location-data.js`, so it works with no internet and no key. Free-form address
  autocomplete was considered and **deliberately dropped**: it requires a paid API.
- **`location-data.js` is GENERATED — never hand-edit it.** Regenerate with
  `python tools/build-location-data.py` (which sanity-checks bounds + spot-checks known
  prefixes and exits non-zero rather than shipping a bad table). It holds `ZIP3_COORDS`
  (US ZIP **3-digit prefix** → [lat,lng], from the public-domain US Census ZCTA gazetteer)
  and `WORLD_CITIES` (`[country, city, lat, lng]`). The ZIP table is deliberately prefix-
  level: ~900 entries/~20KB instead of ~600KB for all 33k ZCTAs, and a prefix centroid is
  ~25–50 km out, which moves sunrise/sunset by only a couple of minutes. It must load
  **before** `schedules.js` in index.html.
- Sun triggers can't be predicted client-side (no astral in the browser), so the list
  shows "At sunset" rather than a guessed clock time, and a banner points at
  Settings → Location when a sun schedule exists with no location set.
- **Zones + Room/Zone target + Power action (v3.9.0):** the tab has a collapsible
  **`ZoneManager`** (create/edit-membership/delete zones — a zone is a named group of
  rooms). The editor gained a **Room / Zone** target toggle: a **zone** target binds
  `action.zone` (clears `action.room`) and limits actions to **White / Color / Power**
  (a captured *scene* is device-specific → room-only, so the toggle is hidden for scenes).
  New **Power** action (`{type:"power", on}`) with On/Off. `setTargetKind` rebuilds the
  action to add/remove the right `room`/`zone` key (patchAction only merges). `saveZone` /
  `deleteZone` / `renameRoom` live in `app.js` and take the backend response as truth
  (like `saveSchedule`). **The rename UI is a pencil on each Assign-Rooms `RoomCard`** →
  `onRenameRoom` → `POST /api/rooms/rename`; it is NOT gated on `isDefault` (the seed room
  "Outside" is default yet must be renamable — the backend migrates every reference).

## "Which lights move" (lightshow.js, v3.53.0)
The device list used to read "Leave lights out", which is the wrong way round for
the thing people actually want: one hexa or rope light drifting while the rest of
the room holds a scene. Same `exclude` storage, re-framed —

- the header counts what MOVES (`N of M`), not what is left out;
- each row has an **"Only this"** chip (`onlyDevice` — excludes every other key),
  because the alternative was a dozen taps in a big room. It is hidden once one
  light is selected, where it would be a no-op;
- the copy states the consequence: the other lights **keep whatever they're
  showing**. That is the whole mental model, and it was nowhere on screen before;
- **"Animate all"** clears the list again.

Pair this with `source: "current"` and it survives re-applying the room's scene —
see `backend/CLAUDE.md`.

## The pattern list stopped depending on the layout (v3.54.0)
`LIGHTSHOW_AXES` / `LIGHTSHOW_AXIS_DEFAULT` and the "Across" / "Grouping" chips are
gone — `axis` only ever meant something for the removed floor-plan patterns. A
pattern now shows one `blurb`; `plan_blurb` no longer exists, so neither the panel
nor the Scenes panel's Animate hint chooses between two.

The layout line in the run/stop card stays, but it is CONTEXT now, not a gate: it
says which order the colors travel in, not which patterns the room may use. Every
room is offered all eight. See `backend/CLAUDE.md` for why.

## The Scenes panel's light show line: three actions, one button (v3.56.0)
Reported: on mobile the button read "Animate" beside "Apply", so it was unclear
whether it applied anything; a running show had no Stop there; and starting a light
show on a look the room already had re-applied it first, a jarring 30 seconds on
segmented lights. **All UI copy says "light show" / "light show mode"** — see the
vocabulary rule in the root `CLAUDE.md`. The line reads top to bottom as: a
**"Choose Light Show Mode"** label over the mode `<select>` (with its preview dots
beside it), the mode's description, which lights hold still, then exactly one of:
- **Apply & Start Light Show** — colors + brightness, then the light show. Never
  shortened.
- **Start Light Show** (filled) — the light show only. Shown when the backend says
  the room is already showing this exact look.
- **Stop Light Show** — one is running; the label reads "✨ Light Show running ·
  change its mode" and the select switches the RUNNING show's mode
  (`pickPattern` → `onLightshowSave({pattern})`).

A caption under it says which case it is and why (e.g. "The room isn't showing
this exact look (it was changed or shuffled since)…"). **The browser doesn't decide
this.** It POSTs the plan to `/scenes/room-apply/check` (debounced 400ms, keyed on
the plan JSON, the room's `lastApplied`, the show's `running` and applying) and
renders `lookState`. "Start Light Show" posts the plan with `animate_only: true`,
and a 409 re-asks rather than guessing. See `backend/CLAUDE.md` "Apply, or start a light show". `ColorMode` now takes `onLightshowSave` and
`lastApplied` from `RoomSection`.

When a light show stopped ITSELF because something outside LightEmUp changed the
room (v3.56.1), the show's `stopped_reason` is shown in amber: here as "The last
light show stopped by itself: …", and in the Light Show panel's run card with how
long ago (`relativeTime`, from room-section.js, which loads later but is only called
at render time). The backend clears it when a show starts.

The line also names the segmented lights that will hold still
(`lightshow.held`), and says plainly when every light in the room is segmented
and there is nothing to move.

**`PatternPreview`** (components-shared.js) sits beside the blurb here and on every
Lightshow pattern card: a row of 7 dots playing the pattern, drawn from frames the
Pi computed with the real `plan_frame` (`GET /api/lightshow/previews`, fetched
once in app.js and merged into the pattern objects as `preview`). Frames are color
indices, so it draws in the look's own colors here and the show's pool in the
Lightshow panel, with a fallback set when there are none. It holds the first frame
still under `prefers-reduced-motion`. **Don't add pattern math in JS to draw it.**

`lightshow.js` replaced the "Animate segments" checkbox with **Segmented lights:
One color each / Hold still / Join in, segment by segment** (v3.62.0: "One color
each" is the default and listed first; the light's own segment colors come back on
a stop by hand — see `backend/CLAUDE.md`) (`LIGHTSHOW_SEGMENTED`, the
backend's `segmented`), each with a line saying what it costs. Held lights show in
"Which lights move" as a dashed "holds still" row that the exclude list doesn't
toggle, and they don't count as moving.

## Animating the look a room already has (v3.52.0)
The panel used to open asking which palette to run, and that was the wrong
question. Starting a show almost always means "the scene I set earlier should
move now" — so being asked for a palette meant rebuilding, from memory, a look
that was already on the walls.

Two entry points, one mechanism:
- **`lightshow.js`: a `current` color source, labelled "What's on now" and listed
  FIRST** — it is also `LIGHTSHOW_DEFAULTS["source"]`, so a room that has never
  had a show opens on itself. The colors come from the backend
  (`_room_current_colors`), not from anything the browser re-derives, and arrive
  in the status as `palette_colors` like any other source. `ready` is false when
  the room has nothing animatable on, and the panel says which case it is.
- **`color-mode.js`: "Apply & animate"**, a secondary
  button beside Apply in the lightshow's purple (see v3.56.0 below — it is now one
  of three actions, and never shortens on a phone). It posts the SAME plan with
  `animate: "auto"` — it does not start a show itself. The backend starts one on
  `source: "current"` once the apply completes, so the show animates the scene
  that just landed and a canceled apply animates nothing.

**The button names the pattern it will use (v3.53.1).** It takes its own line
(`flex: "1 1 100%"`) with a `<select>` of the room's legal patterns beside it and
that pattern's blurb underneath, and posts the key shown rather than `"auto"`.
Saying only "animate" and silently inheriting the room's stored pattern produced a
real bug report: a two-color look plus a stored Accent gave a room of one color
with a single dot moving, which is Accent working correctly and reads as broken.
When a roles pattern (Accent / Comet / Sweep) meets a look with fewer than three
distinct colors, it says so — one of them becomes the background. The count comes
from the resolved `preview`, so it is what will really be sent.
`ColorMode` needs `lightshow` + `lightshowPatterns` from `RoomSection` for this.

**Don't add a second way to carry the colors across.** The temptation is to have
the Scenes panel POST its palette straight to `/api/lightshow`; that creates a
look that agrees with the room by coincidence and drifts the moment either side
changes. The room record is the one source — see `backend/CLAUDE.md`.

`applyColors(animate)` takes an argument now, so the plain Apply button must call
it as `onClick={() => applyColors()}`. Wiring `onClick={applyColors}` passes the
click EVENT as `animate`, which is truthy — every Apply would start a lightshow.

## lightshow.js — a room's ambient lightshow (v3.39.0)
`LightshowPanel` is a room surface (its own opener in the room header + a tab in the
control drawer). **The show runs on the Pi**; this panel only edits a config object and
reads a status back — which is the point: set a room walking, close the browser, it keeps
walking. Live state (step, palette, countdown) comes from `GET /api/lightshow`, refreshed
by the `lightshow` SSE event the backend emits at the end of every frame.
- **The `lightshow` SSE event does a LIGHTS-ONLY refresh, never `loadAll()`.**
  `refreshLightshows` in app.js pulls `/lightshow` + `/discover/govee/cached` +
  `/govee/segment-state` (+ `/hue/lights`) and skips `/hue/phantoms`, `/devices/stale` and
  `/rooms/status` — all bridge or sweep work. A running show fires this event forever, so
  a full reload here would tax every open browser twice a minute indefinitely.
- **Speed is stated, not hidden.** The panel prints what a step costs on THIS room ("about
  12.6s to paint here") and the floor that follows from it, so an interval you can't have
  is explained rather than silently ignored. Same principle as `light-scene.js`'s apply
  estimate — **don't remove it**; a user who isn't told assumes it hung.
- **The pattern list is the Pi's, filtered by the room's layout (v3.40.0).** `show.geometry`
  and `show.patterns` come from the backend; the panel renders that set and never widens it,
  or it would offer something POST rejects. A short list has to read as deliberate, so the
  panel always says WHY ("Laid out as a line, so patterns run along the strip…"), and a room
  with no layout gets a note pointing at Room Map naming what it would unlock. Walk and
  Alternate carry a second `plan_blurb` because they genuinely read differently in 2D — a
  sliding cycle along a strip vs. marching stripes across a room.
- **`axis` chips are labelled per pattern** (`LIGHTSHOW_AXES`): for Walk/Sweep it's the
  direction of travel ("left → right"), for Alternate it's the shape of the grouping
  ("checkerboard"). One stored key, honest names. `LIGHTSHOW_AXIS_DEFAULT` mirrors the Pi's
  `default_axis` so the highlighted chip is the one actually in effect — the value is
  deliberately absent from config until you pick one.
- **The interval slider steps through `LIGHTSHOW_INTERVALS`, it isn't linear.** 10s–1h on a
  linear range makes one pixel worth twelve seconds at the top, and capping at 300s can't
  express "change it every half hour" — which is a normal ask for something this ambient.
  Indexing a named scale gives fine control where it matters and reach where it doesn't;
  `humanInterval` renders 30s / 5m / 1h everywhere a duration appears. **Timing sits
  directly under Pattern**, not at the bottom: how often it moves is half of what a
  lightshow is.
- **The pattern catalog comes from the backend**, so a name or blurb can't drift from the
  math. Per-pattern options are rendered from each pattern's `opts` — a "Rest brightness"
  slider under Walk, which never reads it, is worse than no slider.
- **The backend's response is the source of truth after a save.** `saveLightshow` takes
  `res.show` rather than patching local state optimistically (the deliberate exception the
  same as `saveSchedule`): cell count, step cost and the effective interval are all
  *derived*, and a guess at them is exactly the number the panel exists to report.
- **Saves MERGE, and the panel shows what it saved before the server answers
  (v3.51.1).** Two edits in quick succession used to lose one: the sliders shared a
  single debounce timer, so the second cancelled the first's pending save, and each
  multi-select list rebuilt itself from the value the SERVER last confirmed, so a second
  tap made before the round trip returned overwrote the first. `save(patch)` keeps an
  `overlay` of everything saved but not yet confirmed, merged over `show`, and clears it
  once nothing is in flight — so the derived numbers still come from the Pi. `saveSoon`
  accumulates its patch rather than replacing it. **Every control in this panel goes
  through `save`, never `onSave` directly.**
- Reuses `PaletteStrip` / `PALETTE_FILTERS` / `palettesFor` from **schedules.js**, which is
  why it must load after it. Bulk "Add all shown" / "Remove shown" mirror the scheduler's
  palette editor — "Summer and Winter" and "Summer minus three" should not be different
  kinds of work.
- **A running show is announced in the room HEADER** ("✨ Show running"), not only inside
  the panel — it's a state of the room, like a storm.

### Polish pass (v3.42.0) — three things the first cut got wrong
- **ONE palette is the normal case.** The panel shipped multi-select-first, which put the
  rare intent (draw a different palette at random each run) in front of the common one
  (pick a look, run a pattern on it). Selecting is now single-select and replaces; multi is
  opt-in behind "Draw from several palettes instead", and is implied for **Palette hop**,
  where drawing from a set IS the pattern. Bulk add/remove only renders in multi mode — in
  single mode it could only break the selection. **The chosen palette is pinned above the
  list**, because the list is filtered by category and browsing to "Featured" otherwise
  leaves nothing on screen looking selected.
- **The primary action is repeated at the BOTTOM.** The only Start button was above
  patterns, colors, timing, roles and lights, so on a phone committing meant scrolling all
  the way back. It's `position: sticky; bottom: 0` **at the end of the panel** — note that
  placement matters: the same element near the TOP of the tall panel did not pin (verified
  by screenshot; the bar simply sat in flow). At the end it both pins while you scroll and
  is unmissable when you reach it.
- **Color roles** (`s.has_roles`) render `palette_colors` at their original index, labelling
  slot 0 BACKGROUND and the rest ACCENT, with excluded colors dimmed and dashed. Tap to
  promote to background, "remove" to drop it from the show, plus Shuffle/Reset. The three
  helpers (`promoteColor` / `toggleColor` / `shuffleOrder`) are pure and never narrow below
  two colors — one color is a solid room, not a lightshow. The role NAMES come from the
  catalog (`roles: ["background", "accent"]`), lowercase there and capitalized for display,
  so Comet says "comet" and Sweep says "band" rather than all three saying "accent".

## "Changed since" + the "Set here" button (v3.16.0)
Other controllers (Hue app, Govee app, Google Home routines) change these lights too, so
the strip's record can be stale. `RoomLastApplied` takes a `status` from
`GET /api/rooms/status` and renders **only three ways**:
- **diverged** — amber panel, the look's name **struck through** (it's what we *set*, not
  what's on), and a **`Set here`** button that re-applies it.
- **match** — the normal quiet "Now showing".
- **unknown / none** — also quiet. **Never render a "verified" tick**: the backend can
  prove divergence but not agreement, so there is nothing to certify. Adding a badge for
  "can't tell" was considered and dropped — every Govee-only room would wear it and it'd
  become noise.
- The CTA exists because divergence is nearly always a routine elsewhere forcing a plain
  color temperature, and what you want is your look back — one tap beats hunting for the
  scene. `reapplyRoom` in app.js waits ~3s for an async scene replay before `loadAll()`,
  or the status would still read diverged.
- **"Didn't take" is a SECOND failure wearing the same amber panel (v3.31.0), and
  conflating them sends you to the wrong place.** `status.reason === "not_applied"` means
  the backend proved our own command never landed on a Govee device (it read the device
  back — see `_govee_verify_repair`), not that something else changed the room. So the
  label reads **Didn't take**, the button reads **Try again**, and the tooltip says the
  command was lost rather than blaming a Google Home routine. Everything else about the
  panel is shared on purpose — it's still "the strip is lying, here's one tap to fix it".
  A room with BOTH a Hue divergence and a Govee miss stays "Changed since": the override
  is the bigger claim and the retry wouldn't explain it.

## Assigning lights from the Rooms tab (v3.26.0)
Creating a room in **Rooms** produced an empty card with every control inert and no way
forward — lights could only be put in it from the **Assign Rooms** tab, which you had to
already know about. The room now shows an empty state that says so and opens the *same*
`DevicePickerModal` in place; rooms that already have lights get a `+ Lights` opener in
the surface row, since adding one later hit the identical wall.
- **`DevicePickerModal` lives in `components-shared.js`**, not room-assignment.js. It's
  used by both tabs, and room-assignment.js loads AFTER room-section.js — reaching across
  would invert the script order index.html defines.
- **Its `useState` runs BEFORE the empty-list early return (v3.51.1).** React counts hooks
  per render, so when `devices` went empty while the modal was open — the last unassigned
  light claimed from another tab, or an SSE refresh landing — the early return skipped the
  hook, React threw "rendered fewer hooks than expected", and with no error boundary the
  page went blank. Any hook goes above every early return.
- **`assignDevicesToRoom` in app.js mirrors `addDevicesToRoom`** in room-assignment.js and
  goes through the same `handleRoomsChange`, so the two entry points can't drift on what
  "assigned" means. If you change one, change the other (or fold them together).
- Both affordances hide when nothing is unassigned — an empty picker is a dead end.

## Excluded lights in the room UI (v3.59.0)
Each light card in a ROOM view has an **Exclude** toggle (its own slim row under
the header; `excluded` + `onToggleExclude` props — All Lights and Favorites don't
pass them, so the row never appears there). An excluded card wears a dashed border.
The room header shows **"N excluded · names · Release"** under "Now showing", outside
the collapsed gate, because a light that quietly ignores Soft White reads as broken.
The Scenes preview fades excluded lights' swatches, labels them "excluded", and says
Apply skips them; the Light Show panel lists them as "excluded in the room".
- `roomExcluded` in app.js is a DISPLAY copy of `config.room_excluded`; the backend
  owns the rule (see `backend/CLAUDE.md` "Excluded lights"). `controlRoom`'s optimistic
  update mirrors it — a color or level leaves excluded cards alone, an off clears the
  room's list — so the cards don't flash a change that never happened.
- Nothing in the browser filters a scene plan: `buildScenePlan` still covers the whole
  room (so "Schedule this look" captures every light) and the backend drops excluded
  lights at apply time.

## "Can't reach LightEmUp" (v3.68.7)
Optimistic UI's blind spot: on a device that can't reach the Pi (off the home Wi-Fi),
every tap looks like it worked and nothing happens. `api()` (utils.js) now calls
`setApiReach(false)` when a request gets NO answer (a network failure, not an HTTP
error, and not the caller's own abort) and `setApiReach(true)` on any answer; the
event stream does the same in app.js after 8 s down (longer than a deploy's restart).
`ReachBanner` (components-shared.js) sits first in the sticky header, so it's on
screen while scrolled, and says to check the Wi-Fi; app.js re-checks `/version`
every 8 s while it shows and runs `loadAll()` when the Pi answers again. The usage
log's own `fetch` is deliberately outside this. Express shows its own error already
and now ends with the version line, like the app. Verified with every `/api` request
aborted in the browser (`tools/preview/_shoot_reach.mjs`, scratch) at 1440 and 402px.

## Lists of lights are alphabetical (v3.68.3)
`sortLightsByName(lights, nicknames)` (utils.js) orders lights by the name their
card shows (nickname, else the product name), with Hue and Govee mixed. Before, every
list followed the Hue bridge's id order and then Govee discovery order, which nobody
could predict. It's used by the room grid (via `allLights`, so the Light Show panel's
light list and the header's excluded/unreachable names follow), All Lights, Assign
Rooms (room and Unassigned lists), `DevicePickerModal`, and Settings' Hue/Govee device
lists. **The exception is the Favorites list:** its order is the user's, set by
arranging it, and is never sorted. A new list of lights should use the helper rather
than render in fetch order.

## Unreachable lights in the room header (v3.68.0)
A red **"Unreachable · names"** row sits under the excluded row, outside the
collapsed gate, for any of the room's Hue lights reading `reachable: false`. Before
this, applying a look to a room with a lost light showed a quiet "Now showing", since
`/rooms/status` counts an unreachable light as *unknown*, never as diverged.
- It reads `hueLights[].state.reachable` directly: the states app.js already re-reads
  once a minute while the page is in view. No extra endpoint, no extra bridge read.
- It's a separate row, not a third state of `RoomLastApplied`. It isn't a claim about
  the look (nothing else changed the room); it's a fact about a light, true even with
  no record.
- The fix hint ("off and on at the fixture…") is desktop-only; on a phone it lives in
  the tooltip. The history of these is in Delivery health ("Lost from the Hue bridge").

## room-section.js — the Whole Room panel (v3.62.2)
The room drawer's "Controls" view is now labelled **Whole Room** (opener, tab and
the "Every light in {room}" heading): "Controls" didn't say it acts on every light
at once. The view key, and the usage surface `room:controls`, keep their names.
- **Color or White.** Under the brightness slider, a Color | White choice (shown
  when the room has both kinds of light; a white-ambiance-only room gets White
  alone). White is a `ColorTempSlider` plus 2200–6500K chips, **staged** like the
  color picker: nothing is sent until "Apply 4000K to {room}". It goes through
  `onRoomWhite(room, kelvin, brightness)` → `POST /api/rooms/white` at the room's
  CURRENT level (the header's Soft / Cool White still force 100%). A live white
  slider was rejected: each call is a whole-room apply with pacing, verifies and a
  "Now showing" record.
- The panel opens on White when "Now showing" is a white, and the staged pick is
  held until that record catches up, so the slider doesn't jump back meanwhile.
- Verified with the room POSTs faked (`tools/preview/_shoot_wholeroom.mjs`,
  scratch) at 1440 and 402px.

## room-section.js — the room header row (v3.25.0)
Name · light count · **Soft White · Cool White · brightness · power**, all on one line.
The white presets used to sit in a separate "Set room to" block two rows down, which put
the three things you reach for most often — warm it up, dim it, turn it off — in three
different places. The block's heading went with it: the buttons already say what they do,
and a header row can't afford a label per group.
- **`InlineBrightness`** is a compact slider that reuses `useThrottledControl` (~180ms), so
  dragging coalesces instead of firing per pixel. Floor is **1%, not 0** — it sits inches
  from the power toggle, and a slider that silently turns the room off while the toggle
  still reads "On" is two controls disagreeing about one fact.
- **The percentage is derived, not invented.** `roomBrightness` starts `null` and the
  displayed value is the average of the lights that are **on** (Hue 1–254 and Govee 0–100
  normalized first); it only becomes your own value once you drag. **An all-off room
  shows its lights' remembered levels (v3.68.11)** — what they come back on at (Hue keeps
  `bri` while off; Govee's comes from `device_state`), 100 only if there's none. It
  showed a hardcoded 75, which looked like a saved level on every dark room, and the
  Whole Room panel's White → Apply sends `shownBrightness`, so applying a white to an
  off room turned it on at 75%. Don't reintroduce a hardcoded default as the
  *displayed* value — it's also a value that gets sent.
- **Your value lets go again (v3.50.0).** Four seconds after the last drag, while the room
  is on, `roomBrightness` resets to `null` and the header shows what the lights report
  again. It used to hold the dragged value for the rest of the session, through
  schedules, scenes and other apps. A level set on a dark room stays until the room is
  on: it is waiting for the next power-on, and there is nothing to report yet.
- **At <640px the row can't hold everything**, so it wraps deliberately: the **power toggle
  stays on the name line** (the control you want in the dark) and the looks wrap below it
  as a unit. That's why `powerToggle` is built as a value and placed in two spots.

## room-section.js — "Now showing" strip (v3.12.0)
- **While a scene is applying, the strip says "Applying…" (v3.22.0).** A scene is recorded
  only when it FINISHES — deliberately, since a canceled apply left the room half-set —
  but a room with segmented Govee devices takes ~30s because the cloud_v2 segment calls
  are rate limited. For that whole window the strip used to keep advertising the PREVIOUS
  look, so applying a palette and glancing up showed "Soft White · 2700K" and read as a
  plain bug. `RoomSection` listens to the `lightemup-scene-apply` window event (app.js
  re-broadcasts the SSE stream) and tracks it per room — in RoomSection, not
  RoomLastApplied, so it survives the color panel being closed.
`RoomLastApplied` renders what the room was last set to — swatch dots + the look's name +
a relative time — directly under the room name. It sits **OUTSIDE the `collapsed` gate**
on purpose: rooms start collapsed, so a strip that only appeared when expanded would miss
the exact moment it's wanted (opening the app in a new session and asking "what's this room
set to?").
- Data is `lastApplied={roomLastApplied[roomName]}` from app.js, sourced from
  `config.room_last_applied` — **backend-recorded**, so it also reflects schedules that
  fired while nobody had the app open. See `backend/CLAUDE.md` "Now showing" for why this
  is separate from `savedColorState`/`room_color_state`.
- A **schedule**-sourced entry gets a `⏰ <schedule name>` badge; an in-app change gets no
  badge, because "you did this" is the boring default and doesn't need saying.
- White entries carry `kelvin` instead of swatches and the chip is rendered here via
  `kelvinToRGB`. Swatch dots use a fairly strong white rim — a navy/near-black team color
  is otherwise indistinguishable from the panel behind it.
- `describeLook()` in **color-mode.js** names the look and is returned as `label` from
  `buildScenePlan()` (so Apply and "Schedule this look" can't disagree). Mode display names
  live in `MODE_LOOK_NAMES` — never render the internal mode keys.
- **The white shortcuts go through the BACKEND now (v3.43.0).** `setRoomWhite` POSTs
  `/api/rooms/white` for a real room, which records "Now showing" itself — the old
  explicit `/api/rooms/last-applied` POST is gone along with the fan-out it existed
  to compensate for. "Unassigned" still fans out client-side (it is not a backend
  room), and **that** is why the rule survives: **any client-side whole-room fan-out
  must POST `/api/rooms/last-applied` itself, or the header keeps advertising the
  previous look.** Better still, do not add one — see `backend/CLAUDE.md`
  "Whole-room actions belong on the backend".

## delivery-health.js — Settings → Delivery health (v3.46.0)

A Settings card over `GET /api/health/delivery`. It answers one question — *are my
lights actually receiving what I send them?* — which until now could only be answered by
reading the log on the Pi. See `backend/CLAUDE.md` "Delivery health" for why the
underlying failure is invisible without it.

**It reports a rate, not a feed.** The big number is re-sends in the last 24 hours,
color-toned by threshold (≥10 red, ≥3 amber, else green) with a plain-English verdict
next to it. The thresholds are deliberately loose: the card is for spotting a *shape*,
not for adjudicating a single dropped packet.

**The Zigbee channel sits inside the card, not in a separate one.** The number and the
channel are only useful together — a climbing count almost always means a WiFi network
has moved onto the Zigbee channel — and two cards would let a reader see one without
the other.

**The 14-day chart is dense.** Zero-count days render as a flat stub rather than being
omitted, because a gap in a sparse chart reads as "no data" when it means "nothing went
wrong that day". Bar heights are normalized against the peak, floored at 2px.

The kinds it renders are `on` / `power` (wouldn't switch), `brightness` (wrong
level), `color` (wrong color), `white` (**fell back to white** — v3.46.1, a bulb
that left color mode entirely, which points at the bulb rather than the radio)
and `unreachable`. A kind with no word falls through as its raw key, so a new
backend kind degrades rather than breaking.

**"Lost from the Hue bridge" (v3.68.0)** lists the `dropouts` the endpoint returns:
the light, when it was lost, and for how long, under **column labels** (Light · Lost ·
Unreachable for; v3.68.1, because two bare times side by side read as one muddle,
"13m ago 1 min"). The label widths match the cells. **A light still lost (`open`) is
the one row that needs action (v3.68.2):** it sorts to the top, gets a red tint and
border and a red "⚠ name" with **NOT RECONNECTED YET** under it, and its time reads
"42 min so far". Its tooltip gives the off-and-on fix. `blips` (it came back and was lost again within a
few minutes) goes in the tooltip only. `formatMinutes` lives in this file.

**`by_kind` is summed by PHRASE, not by key.** A Hue light that wouldn't switch (`on`)
and a Govee one that wouldn't (`power`) are the same fact to a reader and share a
phrase, so tallying the raw keys printed *"7 wouldn't switch · 1 wouldn't switch"*.
`kindWords` folds the counts by their rendered word first. Caught in a screenshot pass —
it is not visible in the code.

It loads **after `room-section.js`** and reuses that file's `relativeTime`. That
function used to treat only `Z` or a `+` offset as zone-bearing, so a negative offset
got a `Z` appended and became an invalid `Date`, rendering as an empty string.
Everything the backend writes is UTC (`_now_iso`), so nothing was broken in practice —
but the trap was one edit away from being sprung, and it is now a proper
`/(?:Z|[+-]\d{2}:?\d{2})$/` test.

## ask.js — the Ask bar and its Settings card (v3.60.0)
`AskBar` is app chrome directly under the Live bar, on every tab, and renders
**nothing** until a key is saved (`config.anthropic_api_key_set`), so it costs nobody
anything until it's set up.
- **No mic button, on purpose.** The phone keyboard's dictation mic works in any text
  box. An in-page mic (Web Speech API) needs a secure context, and the Pi is served
  over plain http. The placeholder says to tap the keyboard mic.
- **The input is 16px on every width**: iOS zooms the page on focus below that.
  `enterKeyHint="send"` makes the keyboard's return key read Send.
- **It must be obvious where to start and that something is happening (v3.60.1).**
  Reported: after sending, nothing showed the hub was working, and it wasn't clear
  whether to tap the box or the button. So the button is grey and disabled until there is text,
  then solid indigo; the box has a "💬 Tap to type or speak" prompt and an indigo focus
  ring. While waiting the button spins ("Working"), a pulsing line repeats the request
  ("Working on it… “…”"), and after 6s it says "Still working — setting the lights…".
  Sending blurs the input so a phone keyboard closes and doesn't hide that line.
- **The button says "Go", not "Ask" (v3.62.3).** You are telling the lights what to
  do, not asking a question; "Ask" stays the FEATURE's name (Settings card, "set by
  Ask" credits, `Ask: …` timers). The input's aria-label is "Tell LightEmUp what to do".
- **Grey "Go" still does something (v3.60.3):** people press it before typing, so
  pressing it with an empty box focuses the input (opening a phone keyboard) instead
  of doing nothing. It is therefore NOT `disabled` or `aria-disabled` while empty —
  only while a request runs.
- A reply is tinted by outcome: green when something was done, amber when Ask is
  asking (with **Yes / No** buttons when the backend says `awaiting`, which just send
  "yes" / "no"), red for an error.
- After any action it calls `loadAll()` now and again 4s later: the backend's own
  `config` event carries this page's id, so this page would ignore it as an echo.
- `trackUse("act", {s: "ask", a: "ask" | "answer"})`, never the words.
- `AskCard` (Settings, under Usage log): status, today's count against the cap, the
  month's count and estimated cost, and the key field (`POST /api/ask/key`, never read
  back).
- Verified with the routes faked (`tools/preview/_shoot_ask.mjs`, scratch) at 1440 and
  402px: idle, waiting, done, the Yes / No confirmation, and the card.

## express.js — Settings → LightEmUp Express (v3.63.0)
**Getting there (v3.64.1):** an "Express ›" link ends the tab row in app.js — a
plain `<a href="/express">`, not a tab, because it's a separate page (the one
pinned to a phone's home screen). Express's own "Open the app ›" comes back.
`ExpressCard` edits the buttons on `/express` (see `backend/CLAUDE.md` "LightEmUp
Express"). Each row: a pill-shaped label field, the lights (All lights / a zone / a
room), Off / On / White, and for White the named temperatures (Candlelight 2200K,
Incandescent 2700K, … Cool white 6500K) plus 10–100%. ↑ ↓ reorder, ✕ removes.
- **Every change saves the WHOLE list** and takes the backend's answer as truth, like
  schedules; a failed save restores the previous list and says "Not saved".
- **A label you never edited follows the button** (`expressAutoLabel`): switching
  "Living Room off" to White renames it "Living Room · Incandescent 100%". Once typed
  by hand, a label sticks. Labels save on blur / Enter, not per keystroke.
- A button whose room or zone no longer exists shows "(missing)" and an amber note.
- Copy link uses the `execCommand` fallback: the Pi's plain http isn't a secure context.

## Usage log — `trackUse` (utils.js) and usage-log.js (v3.49.0)
Records which screens and actions each device uses so the interface can be arranged
around real use. See `backend/CLAUDE.md` "Usage log" for what is stored and why it is
kept out of config.

- **`trackUse("open", {s})` when a screen or panel is shown; `trackUse("act", {s, a,
  room, key, detail})` when something is actually done.** Current hooks:
  - tab changes (`setActiveTab`)
  - the room drawer's openers and tabs (`room:<view>`)
  - room power, level and color (`controlRoom`)
  - Soft and Cool White
  - every light command (`controlHueLight` / `controlGoveeDevice`, with
    `usageCmdKind`)
  - scene apply, and the per-light scene apply
  - favorites: all on/off, pinning, expanding a card
  - lightshow start, stop, edit and next step
  - lightning start and stop
  - schedule create, edit, toggle and delete, and opening the editor
  - zones, "All lights off", and "Set here"

  **When you add a new control a person uses, add a `trackUse` call** — an
  un-instrumented control reads as "never used" in the data the redesign relies on.
- **Repeats fold.** The same event within `USAGE_COALESCE_MS` (3 s) increments a
  count instead of queueing again, so a slider drag is one `brightness`, not forty
  throttled commits.
- **Batched and fire-and-forget.** The queue flushes every 15 s, and on
  `visibilitychange` hidden and `pagehide` with `keepalive`, since on a phone nearly
  every visit ends by switching away. It uses plain `fetch`, not `api()`, because it
  must never surface an error.
- **The device id uses `crypto.getRandomValues`, not `randomUUID`.** The Pi is
  served over plain `http://`, which is not a secure context, and `randomUUID` is
  undefined there. Blocked storage falls back to an id that lasts one page load.
- **`UsageLogCard`** (Settings, under Delivery health) lists every device with a name
  field. This browser is listed first, marked THIS DEVICE, even before it has sent
  anything. Each row also shows the browser, width, last use, visits and top
  actions. It reuses `relativeTime` from room-section.js, so it loads after it.
- **Surfaces are TAGGED, and every act records where it happened (v3.51.2).** A
  container carries `data-usage-surface` (and `data-usage-room` where it has one):
  `<main>` is `tab:<name>`, then the Live bar (`live`), Favorites (`favorites`), a
  room's header row (`room:header`), each drawer view (`room:<view>`, set in
  `ControlSurface`), the full-window map editor (`room:map-editor`), the per-light
  scene panel (`light-scene`) and the storm Stop bar (`storm-bar`). A capture-phase
  `pointerdown`/`keydown` listener in utils.js remembers the nearest tagged ancestor
  of the last touch, and `trackUse("act", …)` stamps it as `via` / `via_room`. The
  nearest tag wins, so a light card inside a drawer reads as that drawer. **A new
  surface people act on needs a `data-usage-surface`** — without one its acts are
  credited to whatever encloses it. This replaced threading a "where from" argument
  through every control: the same `controlHueLight` is called from Favorites, room
  drawers and All Lights, and couldn't tell them apart.
  - `usageTouchedWithin(s)` asks whether the last touch landed in `s` — for a change
    that also happens with nobody touching anything. Layout edits use it: a layout
    fitted to its contents when the editor opens isn't anyone editing.
  - Folding repeats now also compares `via`, `zone` and `detail`, so two lightshow
    edits keep both fields and two zones stay two events; a slider drag still folds.
  - A batch that fails with a network error or a 5xx goes back in the queue (capped
    at 200) instead of being dropped; a 4xx is not retried.
  - The device id falls back to the `leu_device` cookie the Pi sets, and
    `usageAdoptDeviceId` takes the id the server answers with. See
    `backend/CLAUDE.md` › Usage log for why.
  - Newly recorded: the map editor's open and layout edits; Assign Rooms' move,
    remove, rename, delete, add-devices and add-room; Lightning presets, settings
    and its Advanced section; the Scenes panel's vendor filter; min saturation; and
    opening the per-light scene panel.

## backup-restore.js — Settings → Backup & Restore (v3.11.0)
`BackupRestoreCard` renders in the Settings tab (below `LocationCard`), with
`onImported={() => loadAll()}` so a restore refreshes app state **without a page reload**.
- **Export must leave the Pi.** It uses a raw `fetch` (not the `api()` wrapper, which parses
  JSON) to pull the file as a **blob**, then triggers a download via an object URL + a
  synthetic `<a download>`. The filename comes from the server's `Content-Disposition`
  (it carries hostname + date). A backup written onto the Pi would die with the card it's
  meant to survive — don't change this to a server-side file.
- **Import always previews.** The file is read and `JSON.parse`d locally, POSTed with
  `dry_run: true`, and the response drives a current→incoming diff (`BackupDiffRow`, which
  tints a value amber only when it actually changes). Room *names* gained/removed are listed
  explicitly — that's the check that catches "wrong backup file" at a glance, which counts
  is too weak to do. Only then does the red **Replace all settings** button appear.
- A `SyntaxError` from `JSON.parse` is reported as "That file isn't valid JSON"; every other
  failure surfaces the backend's `detail` (schema too new, not a LightEmUp file, …) via
  `api()`'s error path. Drag-and-drop hits the same `loadFile` as the picker.
- **The diff rows come from the SERVER now (v3.30.0) — don't hand-list them again.** This
  file used to hard-code eleven `BackupDiffRow`s, and every setting added after v3.11.0 was
  missing from the preview (white calibration, location, favorites, segment counts, scene
  addressing). `preview.rows` is derived from the config keys themselves in `main.py`, so a
  new setting appears automatically; a row that reads badly is fixed by adding a label to
  `_SETTING_LABELS` there, **not** by adding JSX here. A key this build doesn't recognize
  renders with a `*` and a footnote rather than being dropped.
- **A version difference warns and gates, it doesn't block.** `versionMismatch` compares
  the envelope's `meta.app_version` with `preview.server_version`; when they differ an amber
  block offers "OK, continue" / "Cancel import" and `blockedOnVersion` disables the red
  button until acknowledged. **"OK" must not fire the import** — it only unlocks the button,
  so the destructive action still takes its own deliberate click. A bare `config.json` has
  no `app_version` and deliberately does NOT warn: "unknown vs 3.30.0" isn't a mismatch.
  `versionOk` resets on every new file, so accepting one backup never pre-approves the next.

## ct-calibration.js — RGB-space white calibration UI
Drives the device by **RGB** while tuning (so it warms past Govee's blue CT floor),
with a warmer slider reaching down to 1200K and live swatches. Saves `{in, out}` to
`POST /api/calibration/ct-rgb`. Props: `ctRgb`, `onSaved`.

## State comes from the backend (don't re-derive in the browser)
The frontend paints what the backend returns; it does not merge or reshape device
state (v2.14.0). Govee devices arrive with color already overlaid, Hue lights carry
`state.color` (RGB from xy), segment state arrives in `{ip:{colors:{idx:{r,g,b}},
brightness}}` shape, and favorites come from config (`POST /api/favorites` to save —
no more localStorage). `getInitialColor`/`hueXYToRGB` remain only for the interactive
color picker; the *displayed current color* now comes from backend `state.color`.

## Settled architecture decisions (do not "fix" these)
The goal is a thin frontend: the backend owns all derivation, scheduling, and
state-of-record. Two deliberate exceptions stay client-side — they are display
conveniences, not logic, and the backend is still the single source of truth:

- **KEEP optimistic UI.** Control actions (toggle, brightness, color) update local
  React state immediately and fire the API in the background (fire-and-forget); the UI
  does not wait for the backend. Any disagreement self-corrects on the next load/SSE
  refresh. Making the UI wait for backend + SSE confirmation would make every control
  feel laggy (esp. slow Govee LAN) for no architectural gain. Do not remove this.
- **No server-side scene preview.** The room color tool computes its preview locally so
  slider/shuffle/mode edits stay instant. The preview is just a "what will this look
  like" visualization; the actual apply is already server-side
  (`POST /api/scenes/room-apply`), so there's nothing to gain by round-tripping the
  preview. Do not move preview computation to the backend.

## Govee devices: assume-presence (v2.16.0)
`GET /api/discover/govee` returns a `responding` flag on each device and includes
known-but-silent devices (`responding: false`, rendered from last-known state). The
frontend puts **all** of them in `goveeDevices`, so a device that missed a scan still
appears in rooms / the color tool / the map and stays controllable (control is
fire-and-forget UDP by IP); `light.state.reachable === false` drives the existing
"offline" badge + dimming on the LightCard. Settings filters its main Govee list to
`responding !== false` (absent devices show in the "not responding" section instead).
Don't gate per-device UI on the live scan — the backend already assumes presence.

**A silent device can carry `silent_reason` `{state, ip, text}` (v3.75.0)**: why the
Pi thinks it's silent (`lan_off` / `quiet` / `off_network`), see `backend/CLAUDE.md`.
The LightCard shows `text` in a note under its header (amber for `lan_off`, red
otherwise) and its badge reads **LAN OFF** instead of OFFLINE. Settings' "not
responding" row puts `text` where the address line was, with "LAN Control off" as the
status. Render `text` as given; the backend writes it. `applyGoveeScan` keeps it
because it spreads the live device. Verified with the Govee lists faked
(`tools/preview/_shoot_lanoff.mjs`, scratch) at 390 and 1440px.

## Settings device list (app.js — `SettingsDeviceRow`)
Settings → Hue Bridge / Govee Devices render each device through `SettingsDeviceRow`,
which gives every device (Hue or Govee, present or missing) inline nickname editing
(same `POST /api/nicknames` as the light cards) and a **Flash** button that hits
`POST /api/identify` to locate it physically. `flashBody` is the payload
(`{light_id}` for Hue, `{ip}` for Govee); pass `null` to hide Flash (unreachable/
missing devices). `extra` injects per-row buttons (the missing-device Re-scan/Forget).
- **Scene addressing lives here too (v3.20.0)**, on its own line, for Govee devices with
  more than one segment (`segmentCount`/`sceneAddressValue`/`onSceneAddressChange`). It is
  **the same stored value** the room's Scenes panel edits (`govee_scene_address`), not a
  separate "default" that a room could override — a device is in exactly one room, so a
  second level would be two names for one thing. Settings is where you set a light once
  while configuring devices; the Scenes panel is where you flip it while building a look.
  Both render `SceneAddressToggle` from `components-shared.js` **for that reason** — two
  hand-rolled copies drifting apart is precisely what made the scheduler and the scene
  tool disagree before v3.18.0.

### Scene fill — and why it's mirrored into the Scenes panel (v3.36.0)
`segment_fill_modes[deviceKey]` is `follow` | `solid` | `shades`, applied by
`applySegmentFillModes` as the LAST step of the preview pipeline in `color-mode.js` —
*after* the palette solver and the saturation clamp. `solid` overwrites every segment
with segment 0's color, so the solver's per-segment assignment is computed in full and
then thrown away. That's the design, but it produced a convincing bug report: a 15-globe
strand on `solid` renders as fifteen identical swatches that Shuffle never varies, and
the only control for it was on the device's own card in a different view.

So the control is mirrored onto the **"Scenes paint these"** rows, as a second line under
each device's Segments/Whole toggle:
- **One device list, not two.** That block already enumerates the room's segmented
  devices; a separate fill list beside it would be the same three names twice. It also
  sits ABOVE the preview, so the option is visible before the confusion happens.
- **Only rendered when that device is on `segments`** — fill is meaningless for a device
  scenes paint as one color.
- The row's caption states the *effect* on that device (`All 15 segments share one
  color …`), built from `SCENE_FILL_MODES[].effect(count, unit)`. `unit` is `panel` for
  the H6061 hexa and `segment` for everything else — same distinction `nameForKey` draws.
- **`SCENE_FILL_MODES` lives in `components-shared.js`** and is used by both this and the
  `LightCard` control, for the same anti-drift reason as `SceneAddressToggle` above.
- In the preview grid, a segment whose parent is NOT on `follow` gets an **amber** dashed
  outline instead of the white one, and a legend under the grid names the devices and
  points back at the block. Derive the rows from the PREVIEW's own `:segN` keys
  (`sceneFillRows`), not from config — that way a device set to "Whole light" correctly
  doesn't appear, without re-deriving the addressing rules.

## Full-window room-layout editor + numbered dots/legend (room-map.js, v2.19.0)
The map was unusable crammed into the ~416px controls drawer (`ControlSurface`). Now
`RoomMap` has an `expanded` state (`fullScreen = expanded`, all devices — the old
`isMobile && isEdit` trigger is gone):
- **Collapsed** (in the drawer): renders a compact **legend** (color swatch + number +
  name, ordered row-major) + an "Open layout editor" launcher button. No cramped map.
- **Expanded**: the whole editor renders in a fixed full-window overlay (`zIndex 1000`,
  above the drawer) with a sticky header (room + Done→`setExpanded(false)`). The SVG
  renders at a fixed on-screen cell size (`FS_CELL`=66 px, `fsScale = FS_CELL/gridSize`)
  in a pannable container; viewBox stays in user units so `getScreenCTM()` drag math is
  unaffected. `touchAction` is `pan-x pan-y` here (canvas finger-pan; an active node drag
  still wins via its non-passive `touchmove` `preventDefault`).
- **Nodes are numbered colored dots** (`compact` prop, both layouts). `DeviceNode`/
  `SegmentNode` size the dot/number as a fraction of the cell (`gridSize*0.36`) so it
  renders at a constant readable px size under `fsScale`. Named pills were dropped — long
  device names made them unwieldy. The legend renders below the map too.
- **Dot color is a DISTINCT identification color, not the light's real color** (v2.19.1).
  Real light colors repeat (two green spotlights, all segments of one strip the same),
  which is useless for telling entries apart. `distinctColor(i)` assigns each legend
  entry (every device AND every segment) a color from a curated max-contrast palette
  (`DISTINCT_COLORS`), used for BOTH the dot and its legend swatch so they glance-match.
  Don't revert dots to `getDeviceColor` here. **Exception (v3.1.2):** the COLLAPSED
  "Room Map" panel legend (the `!expanded` device roster, before opening the editor) uses
  a **neutral gray badge**, not `e.color` — there are no dots to match there, so a colored
  badge just read as "this light is set to red/green." Colors stay in the full editor only.
- **Numbering/coloring is FROZEN at open (v3.0.3)** — number and color derive from the
  index into `numberOrder`, a snapshot of the legend-key order captured when the editor
  opens (the `[expanded, layout?.mode]` effect sets it from `spatialOrderRef`). So a
  line reads 1..N left→right **on open**, and then dragging/reordering a dot does NOT
  renumber it — the frozen number sticks to the device key; devices added while open get
  appended numbers; closing + reopening re-freezes fresh. Before the first freeze, render
  falls back to the live spatial order (a line sorts by x; a floor plan uses device
  insertion order). Earlier (v2.19.2) a line re-sorted by x every render, so numbers
  shuffled live as you dragged — confusing; don't reintroduce that. Do NOT sort the
  legend by position for numbering — sort it by `num` (which is the frozen order).
- **Drag snapping honors the cell-center offset (v2.19.5).** Floor-plan devices render
  at cell *centers* — `displayPos = {x: gridX+0.5, y: gridY+0.5}`, i.e. `(cell+0.5)*gridSize`,
  which is where the grid nodes are. So the drag stores `round(svgP/gridSize - 0.5)` (the
  cell whose center is under the cursor) and displays at `cell+0.5` (same units as `pos`);
  storing plain `round(svgP/gridSize)` put the dot half a cell off and made it snap
  between nodes. Linear devices render at `cell*gridSize` (no offset) so they store plain
  `round`. `DeviceNode`/`SegmentNode` take `isLinear` to pick the right snap.
- **Opens in edit mode** (v2.19.4): the "Open layout editor" launcher sets `isEdit`
  true, because a full-window *editor* you can't drag in is useless (drag is gated on
  `isEdit`; view mode only selects). Dragging is verified working — the gate was the
  only reason it "didn't let you." The `touchAction: pan-x pan-y` still lets an active
  node drag win via its non-passive `touchmove` `preventDefault`.
- **Fit-to-content on open** (keyed on `[expanded, layout?.mode]`), no-op once fit:
  - `compactLinearLayout` (line): renumber entries (placed devices + each segment of an
    expanded device) to consecutive positions `1..N` by order and shrink the boundary.
    Start at 1, not 0, so the first dot isn't clipped at the edge.
  - `fitFloorPlanLayout` (floor plan): **crop, don't pack** — a rigid translate that
    shifts content to the origin and shrinks the boundary to the content extent + a few
    cells of drag room. It removes wasted outer margins but preserves the user's
    arrangement AND the open grid to drag into. (An earlier version packed empty
    rows/columns; that collapsed drag space and re-collapsed the layout on every reopen,
    fighting placement — don't reintroduce it.)
- **Lights one above the other share a spot: a STACK (v3.77.0).** The map is 2D, but
  the Stick Light stands directly over the Mumford Light. Their honest position is
  the same cell, so drop one light onto another and they stack (the layout always
  allowed it; one dot just hid the other). `stackAt` groups placed, unexpanded
  devices by cell; each member is drawn `STACK_STEP` (0.62 cell) apart vertically,
  at `dotScale` `STACK_SCALE` (0.8), inside a dashed capsule, and the legend says
  "stacked with 19". A fixture outline covers the drawn dots (`stackOffset`), so its
  name doesn't sit on the top one. **Scenes need nothing special:** a shared spot is
  distance 0, so they're neighbors, and as a fixture its mates are kept to
  different colors (the palette solver weights mates by closeness, so a stack is the
  strongest pair). Drag stores the cell, not the drawn offset. AiDot lights are
  placeable (`aidotLights` prop, with `_controlFn` = app's `controlAidot`), and
  every key in the file goes through `deviceKey`.
- **Flash on tap (v3.80.0):** in Edit mode, touching a dot (or an Unplaced light's
  button) blinks the real light once (`flashOnGrab` → `/api/identify` `quick`), at
  press rather than release, so you know which light you hold before you drag it. A
  segment's dot blinks its whole light. A phone sends touchstart AND an emulated
  mousedown per tap, so each light has a 1.5s quiet time. The toolbar switch is
  component state, on again whenever the map is remounted. View mode never flashes.
- **Reachable from Assign Rooms too (v2.20.0):** each `RoomCard` in `room-assignment.js`
  has a collapsible "Map / Layout" subsection that mounts the same `RoomMap` (its
  "Open layout editor" launcher opens the full-window editor) — so you can arrange a
  room right where you assign its devices. `RoomMap` builds its device list from the
  `hueLights`/`goveeDevices` props, so `RoomCard` passes **only that room's** devices
  (split by vendor from `getDevicesForRoom`), not the global lists — same contract as
  `RoomSection`. App threads the map props (control/favorites/segment/layout/fixture
  handlers) through `RoomAssignment` → `RoomCard`.

## Kasa switches (v3.72.0)
`kasaDevices` in app.js (from `GET /api/kasa/devices`, loaded after the first paint
because a silent switch costs a 2s timeout; the first load also broadcasts). They are
NOT in `hueLights` / `goveeDevices`: half the frontend assumes "not Hue means Govee"
(maps, scenes, light shows), so a switch must never reach those lists.
- **`KasaLightCard`** (light-card.js) is the LightCard's header only: rename by clicking
  the name, power, "On/Off only · Kasa HS103 · follows the room's power". Rendered in
  its room's grid (RoomSection's `kasaLights` / `onControlKasa`) and on All Lights,
  mixed into the alphabetical order, for switches that are in a room.
- RoomSection's `anyOn` does NOT count them (v3.79.1), unless the room has nothing but
  switches. The Christmas Tree's own schedule made a dark Living Room read On, and one
  tap turned the tree off instead of the lights on. A switch on by itself is named in
  the header under the light count ("Christmas Tree on"). AiDot lights still count.
  Turning the room off still includes the switch. `controlRoom`, `roomWhite` and `controlAll` update
  them optimistically by the backend's rule (on / color / white → on, off → off, a level
  → unchanged; All off only touches switches in a room).
- **Settings → Kasa Switches** (under Govee Devices) lists every switch with a Room
  select ("No room" = never driven by anything else), On/Off and Rename, plus Re-scan.
  `assignKasa` moves the slug between rooms through `handleRoomsChange`, which now posts
  `kasa_devices` for every room.
- `deviceKey` / `getDeviceDisplayName` (utils.js) know `type: "kasa"` → `kasa:<slug>`.
- **v3.73.0:** a **Kasa (N)** header badge beside Hue and Govee, same three states
  (all answering / some silent, amber with found/known / none) over every known
  switch, room or not; it opens Settings. `renderLightCard` returns a `KasaLightCard`
  for a switch, so Favorites (star on the card, row toggle via `onControlKasa`) and
  the room grid share it. The header ↻ also re-scans Kasa. A silent switch in
  Settings reads "gone N days" (from `/devices/stale`) or "not responding" and gets a
  × to forget it (`forgetKasa`). Verified at 390/1440 (`_shoot_kasa2.mjs`, scratch).
- Verified with the Kasa routes faked (`tools/preview/_shoot_kasa.mjs`, scratch) at 390
  and 1440px: the card in Living Room's grid in name order, the Settings card, and the
  room select posting the move.

## AiDot lights (v3.76.0)
`aidotDevices` in app.js (from `GET /api/aidot/devices`, loaded beside Kasa after the
first paint) plus `aidotSignedIn`. Like Kasa, they are never in `hueLights` /
`goveeDevices`. See `backend/CLAUDE.md` "AiDot lights".
- **`HeaderLightCard`** (light-card.js) is the Kasa card's header made shared: name
  (click to rename), star, power, a `subtitle`, and optional `children`. `KasaLightCard`
  renders it bare; **`AidotLightCard`** adds Brightness, a Color | White choice
  (`ColorPicker` / `ColorTempSlider` clamped to the light's `cct_min`–`cct_max` and the
  app's 2000–6500K) and, without a key, a "sign in" note instead. Its `onCommand(dev,
  cmd)` is app.js `controlAidot`, optimistic, `POST /api/aidot/control`.
- `renderLightCard` returns it, so the room grid (RoomSection's `kasaLights` carries the
  room's AiDot lights too, rendered through `renderKasaCard`), All Lights and Favorites
  (`onControlAidot`) share it. `controlRoom`, `roomWhite` and `controlAll` update it
  optimistically by the Pi's rule (a level on an off light is not shown as sent).
- **Settings → AiDot Lights** (`AidotSettingsCard`, `#settings-aidot`, under Kasa): the
  one-time sign-in form (email + password; the password field is cleared on success
  and the Pi keeps no password), then each light with Room select, On/Off, Rename,
  Forget when silent, Re-scan, "Sign in again" and "Remove the keys". An **AiDot (N)**
  header badge mirrors Kasa's. `deviceKey` → `aidot:<slug>`.
- Verified with the routes faked (`tools/preview/_shoot_aidot.mjs`, scratch) at 390
  and 1440px: badge, the expanded card in Favorites, the Settings card and the sign-in
  form; opening the page sent nothing.
- **◐ Calibrated brightness (v3.76.1)**: a line under each light in the Settings card
  with a select (`AIDOT_CAP_CHOICES`, Off / 75…10%) → `setAidotMaxLevel` → `POST
  /api/aidot/max-level`, optimistic on `max_level`. Every level the page shows or sends
  stays in the app's 1–100; the Pi scales it on the wire. Verified at 390/1440
  (`_shoot_aidotcal.mjs`, scratch).
  **The caption states the light's resulting level (v3.76.2):** "Stick Light is at 13%
  here, so it's at 5% of its own range". The setting rescales 100%, so on a dim light
  every choice moves it only a few percent. Reported as "the setting does nothing"
  while the light had taken each level. Uncalibrated, it shows the 35% example.
  **v3.78.0: `AidotCalibration` (app.js)** replaced that line: "◐ Calibrated
  brightness" Whites (the same `max_level`) and Colors, and "◐ Tone down" Green and
  Blue (`AIDOT_TONE_CHOICES`), the last three → `setAidotColorCal` → `POST
  /api/aidot/color-calibration`, optimistic on `color_cal`. The caption still states
  the light's resulting level, for the white or color it's showing; `aidotHueShare`
  mirrors the Pi's `_aidot_hue_share` for that number only. The card's ◐ badge
  tooltip lists all four. Verified at 390/1440 (`_shoot_colorcal.mjs`, scratch).

## Settings → Leave It When Someone Else Changes It (app.js `LeaveChangesCard`, v3.71.0)
Under Power Recovery. One On/Off per room that has Hue lights (Govee is never checked
late enough to meet a person, so a Govee-only room has nothing to set). `roomLeaveChanges`
loads from `cfg.room_leave_changes`; `updateLeaveChanges` is optimistic and POSTs
`/api/rooms/leave-changes`. The card's copy says the trade plainly: the lights' change is
kept, at the cost of a room that misses a command in full staying that way. The rule
lives on the Pi (`_hue_leave_alone`); see `backend/CLAUDE.md`. Verified with the POST
blocked (`tools/preview/_shoot_leave.mjs`, scratch) at 390 and 1440px.

## Settings → Power Recovery (app.js `PowerRecoveryCard`, v3.3.0)
A Settings-tab card choosing how a fresh boot after a power outage treats the lights:
three radio-style mode cards (`resume_unless_night` default / `resume_always` / `off`)
plus two 30-min-increment time dropdowns (`NIGHT_TIME_OPTIONS`) for the night window,
shown only for `resume_unless_night`. Auto-saves each change via `updatePowerRecovery`
→ `POST /api/power-recovery` (optimistic, no Save button). `powerRecovery` state loads
from `cfg.power_recovery` (falls back to the built-in defaults when the key is absent, so
an un-migrated config still renders). The backend applies it only on the Pi's next boot —
this card never drives lights. See `backend/CLAUDE.md` "Power-recovery after an outage".
The night window shows the **browser's local zone** (`Intl…resolvedOptions().timeZone` +
the short abbr) purely as a callout — the hub compares wall-clock `HH:MM` against its own
local clock, which is DST-safe by construction (10 PM is always 10 PM), and the hub shares
the browser's zone (same LAN, same house). No timezone picker — it's local-only by design.

**The amber "This can't be perfect on its own" block is load-bearing copy (v3.29.0).** The
card used to imply the hub restores your lights, full stop. A real outage showed the truth:
the lights come back on their own hardware default *immediately*, and the hub can't say
anything until it has booted and reconnected a minute or two later. The block states that
sequence plainly and tells the user the only actual fix — set each light's power-on
behavior to **off** in the Hue/Govee apps, which is a setting LightEmUp cannot reach.
**Don't trim it for tidiness**; an unstated limitation gets rediscovered as a bug report.

## A live Govee scan must not undo a newer command (app.js, v3.59.1)
Reported: open a fresh session at bedtime, press the Living Room off — the lights go
off, and a split second later the room toggle shows ON again (pressing it "off" a
second time changes nothing, because the lights already are). The first-load
background `/discover/govee` scan reads each device in turn (~5 s); it had read the
Govee lights BEFORE the off and replaced `goveeDevices` when it finished. Any open
session that presses something during a scan had the same race (the header ↻ and
Re-scan run the scan too).
- **Every live scan lands through `applyGoveeScan(data, startedAt)`.** If this page
  sent anything since the scan started (`apiLastWriteAt()`), it keeps each device's
  current on/off/color/level and takes only what the scan is authoritative for:
  `responding` / `state.reachable`, the current IP, and devices the app didn't have.
  Otherwise the scan replaces the list as before. Same idea as the Hue minute-refresh
  guard below. **A new caller of `/discover/govee` must go through it.**
- Reproduced in the harness (`tools/preview/_shoot_scan_race.mjs`, scratch): room ON,
  scan held 5 s returning the pre-off state, toggle pressed at ~1 s — the old code
  ends ON, the fix ends OFF.

## app.js — orchestration
State, routing, API calls. **Fast initial load (v3.5.0):** `loadAll(isFirst)` paints from
`/config` + `/discover/govee/cached` (instant, no LAN scan) + the quick segment/lightning/
hue calls, then flips `loading` off — so the UI is interactive in ~a config round-trip
instead of waiting 6–15s on the Govee UDP scan. On first load only, it then fires the live
`/discover/govee` **in the background** (not awaited) and replaces the cached devices with
live reachability + state when it lands. SSE refetches also use the cached endpoint (fast)
and don't trigger a background scan. **Progressive loading screen (v3.4.1):** the phases
narrate into `loadingStatus` (only when `isFirst`) — "Loading your rooms and settings…" →
"Loading your lights…" — rendered under a pulsing 🔆 on the full-screen loader.
**Instant pre-mount loader (v3.5.1):** `index.html` ships a static HTML/CSS loader
*inside* `#root` (pulsing 🔆 + "LightEmUp" + "Starting up…", using the global `pulse`
keyframe) so something shows the moment the page paints — before the CDN React
scripts and the app's own scripts load (since v3.64.0 precompiled on the Pi, well under
a second). `createRoot(root).render()` replaces
it on mount; app.js's loader uses the same `pulse` keyframe + layout so the handoff is
seamless (no flash). Previously the navy `<body>` sat empty during that window.
`controlHueLight` / `controlGoveeDevice` spread `cmd` into
the POST body, so passing CT keys (`color_temp` mireds / `color_temp_kelvin`) works
without new endpoints. Opens the EventSource on mount and coalesces incoming SSE into a
debounced `loadAll`. **SSE only carries LightEmUp's own changes, so the page also
refreshes itself (v3.50.0):** `loadAll()` when it comes back into view after more than
5 s hidden, and a lights-only `refreshHueLights()` (one bridge GET) every 60 s while
visible. That tick is skipped within 5 s of any write from this page
(`apiLastWriteAt()`, stamped by `api()` in utils.js): a read racing a command can
return the state from just before it and flip the card back. The page doesn't poll
Govee: the Pi does (v3.65.0, the background status check), and its `govee` SSE event
triggers the usual debounced `loadAll`. Its interval is the "Check status" row
(`GoveeStatusCheck`, app.js) at the top of Settings → Govee Devices. A defer answer saying the light
was actually on (`was_on`, or a room's `live`) triggers the same Hue re-read. `calibration` (device key → `{white, color}`: the ct_correction + ct_rgb white calibrations and, v3.69.0, `govee_color_calibrated`) drives the ◐ "Calibrated" badges; the light card's details spell out which kind. The badge is a button (v3.70.0): `onOpenCalibration(deviceKey)` (app.js `openCalibration`, threaded through RoomSection) switches to Settings and sets `settingsFocus = {key, id}`; an effect scrolls the element `id` to the middle and highlights it for 2.5s. **Where it goes depends on the kind (v3.70.1):** a color-calibrated light goes to its row, `#settings-device-<key>` (set on every `SettingsDeviceRow`), which carries the "◐ Calibrated colors" On/Off (`updateColorCalibration` → `POST /api/govee/color-calibration`); a white-balance-only light (the Globe Lights) goes to `#settings-white-calibration`, the `CTCalibrationPanel`, which takes `focusKey` and starts with just that light picked. The row's white-balance note links there too.
- **Global master control (v3.4.0, backend-driven v3.43.0):** a bar under the nav
  (visible on every tab) with **just "All Off"**. `controlAll(on)` now makes ONE
  `POST /api/all/control` and paints the optimistic state locally; it used to issue
  a request per device in a single tick, which was the largest burst this app could
  aim at the bridge and had no verify behind it. The old global "All On" / "All On ·
  Soft White" were **removed**: you rarely want to light every outside light + every
  empty room at once. The useful *on* shortcuts are **per-room** (below).
- **Per-room white quick-actions (room-section.js, v3.4.0, relabeled v3.4.2):** each
  `RoomSection` header has a **"Whole-room shortcuts"** labeled group *on its own line*
  below the panel openers (not inline with them), with **Soft White (2700K)** +
  **Cool White (6500K)** buttons — shown when the group has ≥1 light (so Unassigned gets
  them too). The heading scopes both buttons (they set EVERY light in the room), so the
  buttons stay short and carry **no icons** (a ❄ snowflake read as literal "cold", fighting
  the warm/cool-white metaphor). Cool White is an "emergency / brightest" mode; **both force
  full brightness**. `setRoomWhite(kelvin)` fans out over *that room's* `hueLights`/
  `goveeDevices`. **As of v3.43.0 a real room calls `onRoomWhite` → one
  `POST /api/rooms/white`**, and the per-vendor split (Hue mireds + bri 1–254, Govee
  kelvin + bri 0–100, `ct_rgb` calibration) happens server-side in
  `_apply_room_white` — the same function the scheduler uses, so a scheduled 2700K
  and a button press can no longer disagree. Only "Unassigned" still fans out per
  device. Buttons keep warm-amber / cool-blue tint. **Heading is "Set room to"
  (v3.4.3)** — it deliberately holds *only* the specific looks (no on/off/resume), because
  the master power toggle owns that. This split fixes the "two zones both do whole-room
  power" clunk: toggle = power/resume, this group = looks. On the pseudo-"Unassigned" group
  the heading reads **"Set lights to"** instead (v3.4.4) — it's not a room; `isRealRoom =
  !!onLayoutChange` distinguishes them.
- **"Unassigned" isn't a backend room** — its `RoomSection` gets an `onControlRoom` that
  drives `unassignedHue`/`unassignedGovee` directly (was a no-op `() => {}`, so its on/off
  toggle did nothing — v3.1.0 fix). Don't route Unassigned through `/api/rooms/control`.
- **Room on/off is a toggle switch, not a "Turn Off" button** (room-section.js, v3.1.0):
  the old button was styled muted/gray exactly when lights were ON, reading as disabled.
  The switch shows state (indigo+knob-right = on). **It's really Resume ⇄ Off (v3.4.3):**
  turning "on" sends `{on:true}`, so lights return to their last state (bulbs/strips
  remember) — not a fixed look. The label shows current state honestly; the tooltip spells
  out "Resume the room's last lighting". It owns power/resume; the "Set room to" group owns
  presets — so they're no longer duplicate whole-room controls.
- **"Room Map" is its own surface view** (room-section.js, v3.1.0), gated on
  `canMap = !!onLayoutChange && allLights.length > 0` (so Unassigned has none). It was a
  buried collapsible inside Controls; now it's a first-class opener next to Scenes/Controls.
- **Assign Rooms edits persist immediately (v3.0.1):** `RoomAssignment`'s `onRoomsChange`
  is `handleRoomsChange`, which `setRooms(updated)` **and** POSTs the rooms right away —
  NOT `setRooms` alone. The old wiring only saved on a "Save Rooms" click, so a
  background `loadAll()` (SSE from another session / a finishing scene) would
  `setRooms(cfg.rooms)` and silently wipe the unsaved assignment (nicknames survived
  because they POST on change — that asymmetry was the bug). Don't revert room edits to a
  local-only `setRooms`. Room *deletion* calls `DELETE /api/rooms/{name}` (v3.1.1) —
  POST only upserts, so without the DELETE a removed room lingered and reappeared on the
  next refresh. The old top-of-page **"Save Rooms" button was removed (v3.1.3)** — it
  re-POSTed rooms that were already persisted, and its "✓ Saved" flash falsely implied
  edits were unsaved; the tall page made it a scroll-away trap. Don't reintroduce it.
  See `docs/save-consistency-audit.md` for the full save/persistence UX audit.
