# LightEmUp — Claude Code Context

This file helps Claude Code (or any AI coding assistant) understand the project structure, conventions, and gotchas. If you're a developer using Claude Code on this repo, this context is loaded automatically.

## Project Overview

LightEmUp is a local-network web app for unified control of Philips Hue (Zigbee) and Govee (LAN/UDP) smart lights. FastAPI backend + React frontend, fully local with no cloud dependency.

## Workflow Rules (every session — not optional)

These conventions are already established. A fresh session must follow them without
being re-told. Nested `CLAUDE.md` files document subsystem internals:
`backend/CLAUDE.md` (server) and `backend/static/js/CLAUDE.md` (frontend). Read those
instead of spelunking, and **update them when you change how something works.**

### Vocabulary — use the app's own nouns, don't invent new ones
The domain has exactly these: **lights**, **segments**, **rooms**, **zones**,
**fixtures**, plus **favorites** (colors) and **favorite lights**. A Govee hexa or
rope is a *light* that has *segments*. Say "a segmented light", not a strip, a
bar, a run, a panel set or a chain.

**"Light show" and "light show mode" (v3.56.0).** A room's timed re-arrangement of
its colors is a **light show** (two words), and Walk / Swap / Accent… are its
**light show modes**. In UI copy never say "animate", "animation" or "lightshow",
and don't call a mode a "pattern". Buttons and labels are title case: "Start Light
Show", "Stop Light Show", "Apply & Start Light Show", "Choose Light Show Mode", the
"✨ Light Show" panel. Code identifiers (`lightshow`, `/api/lightshow`, `pattern`,
`animate_only`) keep their names; this rule is about what a person reads.

**"Strip" is already taken** and means a horizontal UI band — the Favorites strip,
the "Now showing" strip, `PaletteStrip`. Using it for a device overloads a word
the codebase already spends, which is worse than a merely unfamiliar term.

This applies to UI copy, commit messages, comments and these CLAUDE.md files
alike: docs are where a stray word gets learned and repeated. If a concept
genuinely has no name yet, say so and ask rather than coining one — a new noun in
a shipped string is a decision the user should make.

### Versioning
- SemVer `X.Y.Z`. Single source of truth: `backend/version.py` (`__version__`).
- **Bump the version on every functional commit.** Claude decides the bump:
  - **Z (patch)**: bug fixes, small UI refinements, internal cleanup.
  - **Y (minor)**: meaningful new user-visible feature or capability.
  - **X (major)**: breaking config-schema change, removed/renamed endpoint, UX rework.
- Include the new version in the commit subject as a `(vX.Y.Z)` suffix.
- **Non-functional commits don't bump and carry no suffix** — a docs-only edit, a
  comment fix, or a workflow-rule change ships as e.g. `Update commit trailer rule…`
  with no `(vX.Y.Z)`. Only a change to shipped behavior earns a version.

### Adding a setting — the config-key checklist (every session)
Any feature that persists something new writes a key into `backend/config.json`, and
that key is now part of the user's **backup**. Run this checklist in the *same commit*
that starts writing the key. It exists because six keys (`favorites`,
`lightning_scenes`, `govee_segment_counts`, `govee_segment_mode`, `room_presets`,
`schema_version`) were being written for months while `DEFAULT_CONFIG` never mentioned
them, and the restore preview couldn't see half the settings in the app.

1. **Declare it in `DEFAULT_CONFIG`** (`backend/main.py`) with a one-line comment.
   That dict is the registry of what settings exist — not just a defaults table.
   Import merges a backup over it, so an undeclared key is *absent* after restoring a
   backup that predates the feature.
2. **Give it a label in `_SETTING_LABELS`** so the restore preview names it in
   English. This is cosmetic only: the preview derives its rows from the config keys,
   so an unlabelled key still appears — it just reads as `Govee scene address`
   instead of `Segments-or-whole per device`. Add a `_render_setting` case if a raw
   count would be meaningless (see `location`, `power_recovery`).
3. **Is it derived/runtime state rather than a setting?** Then add it to
   `_SETTING_INTERNAL` instead, so the preview doesn't list churn nobody would miss.
4. **Room- or zone-name-keyed?** Add it to `rename_room`, `delete_room` and
   `rename_zone` too, or a rename silently orphans it.
5. **Needs a migration?** Only if existing configs must be rewritten; guard it on the
   key's presence, not its contents.

**The export itself needs nothing** — `_export_envelope` deep-copies the whole live
config, so every key ships automatically. **Keep it that way.** If you ever find
yourself hand-listing keys to export, that's the bug this checklist exists to prevent.

### Commits
- Subject: imperative summary + ` (vX.Y.Z)`, e.g.
  `Batch cloud_v2 segment apply by color to stop dropped segments (v2.10.0)`.
- Body: explain the **why** (the problem) and the approach.
- Always end with exactly one co-author trailer, naming **the model actually writing
  the commit** — this varies by session, so use the current one rather than copying
  the previous commit's:
  `Co-Authored-By: Claude <model name> <noreply@anthropic.com>`
  e.g. `Co-Authored-By: Claude Opus 5 <noreply@anthropic.com>`. The history is
  therefore intentionally mixed (Opus 4.8 through v3.10.0, Opus 5 from v3.10.1) — an
  accurate attribution beats a uniform one. Nothing else goes in the trailer block.
- **Never commit**: `backend/config.json` (gitignored — local IPs/creds), the
  untracked `mockups/` directory, or any secret/.env. Stage only the files your change
  touched — don't `git add -A` blindly.
- **Push only when the user explicitly says to** ("push", "commit and push").

### Deploy / restart
- Runs on a Raspberry Pi as the `lightemup` systemd service.
- To deploy after pushing, the user runs (in their PowerShell):
  `ssh -t pi@lightemup '~/lightemup/deploy/update.sh'`
  (git pull --ff-only → pip install → reinstall unit if changed → restart → verify).
- **The restart needs sudo, and that has bitten twice.** Run it from a real terminal;
  the `!` prefix in Claude Code is NOT a terminal, so `ssh -t` can't allocate a PTY and
  sudo has nothing to prompt on. One-time fix so it works unattended:
  `ssh -t pi@lightemup 'sudo ~/lightemup/deploy/install-sudoers.sh'` — installs a
  narrowly-scoped `/etc/sudoers.d/lightemup` (restart / daemon-reload / status only;
  writing the unit file still needs a password, since that's equivalent to root).
  **Once that's installed, deploys run unattended** — no `-t`, no terminal:
  `ssh pi@lightemup '~/lightemup/deploy/update.sh'`. (v3.17.1: the script's
  can-I-finish probe asks `sudo -l` about the *restart command specifically*. It used
  to ask `sudo -n true`, which the narrow rule correctly denies — so a correctly
  configured box was refused its own deploy.)
- `update.sh` **checks it can finish before it changes anything** (v3.15.1). A deploy
  that pulls new files and then can't restart leaves the worst state — new frontend on
  disk, old backend running, so the browser calls endpoints that don't exist yet. It
  also ends by printing `/api/version` next to the expected git hash, so a stale process
  is obvious rather than silent. **Always confirm the deployed version afterwards** —
  a deploy has raced a push and landed a commit short before.
- **After every code change, state the deploy impact:** frontend `static/js/*` change
  = the running deploy just needs a normal page load; any backend `*.py` change = server
  restart required. Emit the ssh command only when a restart is needed, and only after
  pushing. (v2.19.8+: `GET /` cache-busts the `js/*.js` script tags with the build hash,
  so after a deploy — which restarts and bumps the hash — browsers auto-load fresh JS.
  No more manual hard-refresh. The one exception is the *first* load after upgrading
  from a pre-2.19.8 build, where the old cached shell must be hard-refreshed once.)
- **Python packages never update themselves.** `backend/requirements.txt` pins the six
  direct packages exactly, and `update.sh`'s `pip install -r` only installs what those
  pins *force* — the packages underneath them (starlette, pydantic, anyio, certifi…)
  stay at whatever was resolved when they were first installed. That's how starlette sat
  18 months stale. To update: bump the pins, test the new set locally (old-vs-new route
  smoke + the backend test scripts — see v3.66.1), commit, deploy, then bring the rest
  current once on the Pi with
  `ssh pi@lightemup 'cd ~/lightemup && backend/venv/bin/pip install --upgrade --upgrade-strategy eager -r backend/requirements.txt && ./deploy/update.sh'`
  (no sudo needed for pip; `update.sh` does the restart and version check). The OS
  (`apt full-upgrade`) is separate and needs Dan's sudo password.

### Testing with physical lights
- Before running any debug/diagnostic test that drives real lights, **ask which room**
  it should run in. (Dan works in the living room at night; a stray test once lit the
  bedroom/study/stairs and woke the house.)

### Verifying UI changes (screenshot before you ship)
- **Don't declare a frontend/UI change done without looking at it.** There is no build
  step, so a change can transpile fine and still render wrong (this repo's room-map UI
  took several blind iterations before this was set up). Use `tools/preview/`:
  it serves the working-tree frontend and proxies `/api` to the Pi (read-only — it never
  writes to the Pi), so you render **your uncommitted changes against real data** and
  screenshot them headlessly (Edge via Playwright). Read the PNG, iterate, *then* hand
  it off to deploy. See `tools/preview/README.md`. Verify both desktop (~1440) and
  mobile (~390) widths for layout changes.
- The Pi stays the single server of record; the preview harness is a stateless local
  dev tool. Don't run the real backend on Windows just to look at the UI.

## Architecture

- **Backend**: Python FastAPI in `backend/main.py`, device layer in `backend/discovery.py`, scene engine in `backend/scenes.py`
- **Frontend**: Modular React app — `backend/static/index.html` is a thin shell that loads ~27 component files from `backend/static/js/` via `<script type="text/babel" src="...">` tags. React 18 loads from a CDN. **The Pi compiles the JSX with esbuild when the server starts** and `GET /` serves the compiled scripts from `/jsc/` (v3.64.0); in-browser Babel is only the fallback (esbuild missing, or `/?babel=1`). Nobody runs a build step by hand. See `backend/CLAUDE.md` "Precompiled frontend".
- **Config**: `backend/config.json` (gitignored) stores bridge credentials, room assignments, nicknames, room layouts, and scene settings. Copy `config.json.example` to get started.
- **Server**: Runs on port 8420 (`http://localhost:8420`)

## File Structure

```
backend/
  main.py              # FastAPI app — all API endpoints
  discovery.py         # Hue REST + Govee UDP discovery & control
  scenes.py            # Lightning storm scene engine
  palettes.py          # Palette library loader + candidate resolution / random pick
                       # for the scheduler's "random palette" action (v3.17.0)
  lightshow.py         # PURE pattern math for room lightshows (v3.39.0) — cell
                       # POSITIONS + colors + step → a color and a level per cell.
                       # Knows nothing about devices; main.py turns cells into
                       # Hue/Govee calls. Each pattern declares which room GEOMETRY
                       # it suits (line / floor plan), v3.40.0. Also owns ColorDealer
                       # (shared with the palette scheduler)
  ask.py               # Ask (v3.60.0): natural-language control via Claude Haiku
                       # 5.5 (v3.62.1). Owns the prompt, the action (tool) list, the loop,
                       # a few minutes of per-browser memory, the house-wide
                       # confirmation and the daily cap. Never touches a device —
                       # main.py's _ask_* actions do, on the buttons' own paths
  presets.py           # Team / college / flag colors for the Pi, PARSED from
                       # static/js/palette-data.js (one copy of the data, v3.60.0)
  kasa.py              # TP-Link Kasa switches (v3.72.0): the local protocol (TCP/UDP
                       # 9999, XOR "encryption", no login). get_state / set_power /
                       # discover; knows nothing about rooms. main.py owns the rest
  aidot.py             # AiDot lights (v3.76.0): their local protocol (TCP 10000,
                       # AES per light, UDP 6666 discovery) + the ONE cloud sign-in
                       # that fetches each light's key. Knows nothing about rooms
  usage_log.py         # Usage log (v3.49.0): which screens and actions each device
                       # uses. Writes usage_log.jsonl + usage_devices.json beside it
                       # (gitignored runtime data, NOT config.json, NOT in backups)
  palette_library.json # SOURCE OF TRUTH for the 147 curated palettes, shared by the
                       # server and (via a generated JS file) the browser
  config.json          # LOCAL ONLY (gitignored) — user config
  config.json.example  # Template for config.json
  static/
    index.html         # HTML shell — CSS, CDN imports, script tags
    express.html       # /express — LightEmUp Express (v3.63.0): big buttons for a phone's
                       # home screen. Plain HTML + a few lines of JS, NO React/Babel/CDN.
                       # Opening it changes nothing. An Ask box tops it (v3.67.0, same
                       # /api/ask as the app). express-icon.png is its icon
    js/                   # Load order is set by <script> tags in index.html (authoritative)
      utils.js            # React hooks, api() wrapper, color math, useIsMobile, useThrottledControl,
                          # the color clipboard (copyColorToClipboard/useColorClipboard — the
                          # ONE piece of color state kept in localStorage, not config),
                          # seeded PRNG, goveeSlug/goveeSegmentCount (mirror of the backend's
                          # gv_slug/gv_segment_count — keep them in step)
      audio.js            # Thunder synth (WebAudio), fart sounds (preloaded MP3s)
      components-shared.js # ColorPicker (incl. the Copy button + PASTE strip every picker in
                          # the app inherits), ColorWheel, Slider, ColorTempSlider, StatusBadge,
                          # RgbSliderInput, SceneAddressToggle, SCENE_FILL_MODES — the
                          # controls the light card and the Scenes panel BOTH render, so
                          # the two can't drift into describing one setting differently
      light-card.js       # LightCard — per-device control (toggle, brightness, color, nickname)
      favorite-lights.js  # FavoriteLightsBar — the starred-lights section, APP CHROME above
                          # <main> so it's on every tab (v3.35.0), making three lights out
                          # of 26 reachable without scrolling from anywhere. Compact rows +
                          # set-level All on/off + live scene progress per row; a row
                          # expands into app.js's renderLightCard (the SAME card All Lights
                          # shows — don't build a second prop list)
      lightning-panel.js  # LightningPanel — storm scene UI with presets and SSE sync.
                          # Also StormStopBar (v3.51.0): the fixed, app-wide Stop that
                          # shows on EVERY tab while any storm runs (app chrome, rendered
                          # from app.js) — a storm is started out of curiosity and then
                          # wanted off immediately
      room-map.js         # RoomMap — interactive SVG floor plan & linear layout editor
      palette-data.js     # Static color datasets for Teams/NCAA/Flags modes (PRESET_TEAMS/NCAA/FLAGS)
      palette-library.js  # GENERATED (tools/build-palette-library.py) — PALETTE_LIBRARY +
                          # PALETTE_CATEGORIES, the 147 curated palettes. Never hand-edit;
                          # edit backend/palette_library.json and regenerate.
      color-mode.js       # Room color tool — palette/gradient/beacon/custom/teams/ncaa/flags + apply pipeline
      light-scene.js      # LightScenePanel — the same libraries (rainbow/palette/teams/
                          # flags/shades/beacon) applied to ONE segmented light, from its
                          # card. 1D maths (segment index IS position), applied through a
                          # `scope`d room-apply. Loads after color-mode.js: reuses its pure
                          # helpers from the shared scope
      location-data.js    # GENERATED (tools/build-location-data.py) — ZIP3 + world city
                          # coordinates for offline location entry. Never hand-edit.
      schedules.js        # SchedulesTab (time-based automation, incl. the random-palette
                          # action + its swatch previews) + Settings LocationCard
      lightshow.js        # LightshowPanel — a room's ambient lightshow (v3.39.0). Edits a
                          # config object and reads a status back; the show itself runs on
                          # the Pi. Loads after schedules.js (reuses its PaletteStrip /
                          # PALETTE_FILTERS / palettesFor)
      zones.js            # ZoneBar (live On/Off per zone, in the global bar on every
                          # tab) + ZoneManager (create/edit, in Assign Rooms)
      segment-reset-debug.js # Debug panel for segment reset behavior
      room-section.js     # RoomSection — room grouping with controls, map, lightning toggles
      room-assignment.js  # RoomAssignment — device-to-room assignment UI
      setup-wizard.js     # SetupWizard — Hue Bridge discovery and pairing
      server-logs.js      # ServerLogs — live server log viewer
      ct-calibration.js   # CTCalibrationPanel — RGB-space white calibration UI
      delivery-health.js  # DeliveryHealthCard — Settings card showing how often commands
                          # had to be RE-SENT (v3.46.0). The one place radio trouble is
                          # visible without reading journalctl on the Pi. Loads after
                          # room-section.js: reuses its relativeTime
      usage-log.js        # UsageLogCard — Settings card to name each device and see what
                          # it uses (v3.49.0). The recording is trackUse() in utils.js
      ask.js              # AskBar (app chrome under the Live bar; a text box the
                          # phone keyboard's mic can dictate into) + AskCard (Settings:
                          # the Anthropic key and what Ask has cost), v3.60.0
      express.js          # ExpressCard — Settings card that edits the Express buttons
                          # (v3.63.0); the page itself is static/express.html
      backup-restore.js   # BackupRestoreCard — Settings export/import of every setting
                          # (downloads to the browser; import previews then replaces)
      app.js              # App component — state, routing, SSE client, API orchestration
    sounds/farts/       # 15 MP3 files (each under 3s of audible sound) for "funny mode" thunder replacement
deploy/
  update.sh            # Pull → pip → reinstall unit if changed → restart → verify.
                       # Aborts BEFORE pulling if it can't sudo (no TTY), so a deploy
                       # never half-lands.
  install-sudoers.sh   # One-time: narrow NOPASSWD rule so deploys need no terminal.
  install-esbuild.sh   # Puts the pinned esbuild binary (the frontend compiler) at
                       # .tools/esbuild (gitignored). update.sh runs it every deploy;
                       # idempotent, sha256-checked, never fatal (v3.64.0)
  lightemup.service    # systemd unit
tools/
  build-palette-library.py # Regenerates backend/static/js/palette-library.js from
                       # backend/palette_library.json (the single source of truth for
                       # palettes, shared by the browser and the scheduler on the Pi).
                       # Self-verifying: structural checks + spot-checks, exits non-zero.
  build-location-data.py # Regenerates backend/static/js/location-data.js from the
                       # public-domain US Census ZCTA gazetteer (+ a curated city list).
                       # Self-verifying: sanity/spot checks, exits non-zero on bad data.
  hex_calibration.py   # Interactive: sets the Living Room to ROYGBIV at 75/50/25/5%
                       # (--low: 5 colors at 10/5/2%), you dim the Hex Lights to
                       # taste, it reads their level back and writes
                       # hex_calibration*.csv (gitignored). Drives REAL lights; run
                       # it from a terminal. Puts the room's previous look back at the end
  paint.py             # Try colors on named lights NOW via POST /api/paint: no AI, no
                       # cost, nothing saved. Drives REAL lights. The /palette skill
                       # (.claude/skills/palette/) is the whole new-palette workflow
  preview/             # Read-only harness to SEE the web UI without deploying:
                       # serves the working-tree frontend + proxies /api to the Pi,
                       # then screenshots it headlessly (Edge via Playwright). See
                       # tools/preview/README.md.
```

## Frontend Conventions

- **No build step to run**: All JS is in `backend/static/js/*.js` as JSX. The server compiles it at startup (esbuild, file by file, no bundling) — edit, restart, reload. Files share the global scope and must be loaded in dependency order (defined by script tags in `index.html`).
- **Declare a `const` above its first use during render.** In-browser Babel turned `const` into `var`, so an early read was a silent `undefined`; compiled, it throws and blanks the app (v3.64.0 found one in `color-mode.js`).
- **React hooks at top of utils.js**: `const { useState, useEffect, useCallback, useRef } = React;` — available to all files.
- **Global functions**: Components and utilities are plain `function` declarations at file top level (not `export`). They're global because each file runs as a classic script in the same page scope.
- **Optimistic UI**: All device control actions update local state immediately without waiting for API response. API calls are fire-and-forget with `.catch()` for logging.
- **Color spaces**: Hue devices report CIE `xy` coordinates — use `hueXYToRGB()` for accurate conversion. Govee devices use direct RGB. `getInitialColor()` handles both.
- **Device keys**: `hue:{light_id}` or `govee:{ip_address}` — used for nicknames, room layouts, and state tracking.

## UI/UX: Mobile + Desktop Responsive Design (REQUIRED)

Every UI change must work well on both desktop (16:9) and modern phones in portrait mode (iPhone 17 ~402px wide, Galaxy S26 ~384px wide — targeting 18:9/19:9 aspect ratios).

**Rules — apply to every UI change:**

1. **Always use `useIsMobile()`** from `utils.js` for width-conditional styling. The breakpoint is 640px. Never hardcode pixel widths for layout — always fork on `isMobile`.

2. **Padding**: Use `isMobile ? 12 : 20` or `isMobile ? 14 : 20` for card/panel padding. Never a fixed 20-24px on all screens.

3. **Button rows**: Always add `flexWrap: "wrap"` so buttons reflow onto a second line rather than overflow. Shorten labels on mobile (e.g. `isMobile ? "Controls" : "Room Controls"`).

4. **Grids**: Use `gridTemplateColumns: isMobile ? "1fr" : "repeat(auto-fill, minmax(260px, 1fr))"` — single column on phones.

5. **Font sizes**: Reduce on mobile (e.g. `isMobile ? 17 : 20` for section headers, `isMobile ? 11 : 12` for buttons).

6. **Avoid fixed widths/minWidths on flex children**: Use `flex: "1 1 auto"` or `flex: "1 1 120px"` instead of `minWidth: 140` on narrow screens.

7. **Top-level containers**: Reduce outer margin/padding on mobile (e.g. wizard container uses `margin: isMobile ? "20px auto" : "80px auto"`).

8. **Test both viewports mentally before finishing**: Would this render correctly at 390px wide (portrait phone)? At 1280px wide (desktop)?

## Backend Conventions

- **Config persistence**: `config.json` is read at startup and written on every mutation (rooms, nicknames, layouts, settings). Use the helper pattern in `main.py`.
- **Govee UDP constraints**: Only one socket can bind port 4002 at a time. State queries (`devStatus`) must be sequential, not parallel. Control commands are fire-and-forget.
- **Static file serving**: `index.html` is served via a dedicated `GET /` route. The `js/` and `sounds/` directories are mounted as `StaticFiles`.

## Key Gotchas

1. **Govee port 4002 conflicts**: If the server holds a socket on 4002 (e.g. during discovery), concurrent requests will fail. The discovery code uses `SO_REUSEADDR` and falls back to a random port.
1b. **Govee discovery is lossy; presence is assumed (v2.16.0)**: a Govee device's identity is its stable device id, not its IP (which is DHCP). One rescan re-broadcasts several times and known-but-silent devices still surface (badged offline) and stay controllable. `GET /api/discover/govee` returns each device with a `responding` flag. **Identity is now MAC-keyed (v3.0.0):** every Govee association is stored under a colon-free slug of the device's stable mac and the IP is resolved at send time, so a DHCP IP change no longer orphans associations. A one-time `schema_version`→2 migration re-keyed the config (backed up to `config.json.pre-mac-migration.bak`). See `backend/CLAUDE.md` for the helpers and the identity-vs-address boundary. **A Govee light that re-pairs with the Wi-Fi (a power cut can trigger it) comes back at a new IP with LAN Control OFF**: the Govee app shows it online, LightEmUp can't reach it. Since v3.75.0 the status check finds a silent light by its learned network hardware address and says so ("refusing local control", a LAN OFF badge). Only the Govee app can turn LAN Control back on. See `backend/CLAUDE.md` "Why a silent Govee light is silent".
2. **Razer protocol 60s timeout**: Per-segment control via the Razer protocol auto-disables after 60 seconds with no LED data. The scene engine sends keepalive packets.
3. **Script order matters**: The `<script>` tags in `index.html` must be in dependency order. `utils.js` first (defines hooks, API, color utils), `app.js` last (uses everything).
4. **config.json is gitignored**: It contains local network IPs and credentials. Always use `config.json.example` as the template.
5. **Hue bridge pairing**: Requires physical button press on the bridge within 30 seconds of the pair API call.
6. **Never insert a function between an `@app.…` decorator and its `def` (v3.58.2).** A
   decorator binds to the NEXT `def`. v3.57.2 put a helper between
   `@app.post("/api/hue/light")` and `control_hue_light`, so every Hue light card
   failed with 422 for three days — and nothing else noticed, because scenes,
   schedules and room controls call `control_hue_light` directly. `_check_routes()`
   at the end of `main.py` now refuses to start if any `/api` route is bound to a
   `_private` helper, so the deploy's version check catches it. When adding a helper
   near an endpoint, put it ABOVE the decorator.

## Running Locally

```bash
cd backend
python -m venv venv
# Windows: .\venv\Scripts\Activate.ps1
# Linux/Mac: source venv/bin/activate
pip install -r requirements.txt
python main.py
```

Open `http://localhost:8420`. Internet required on first load only (CDN scripts).

## API Structure

All endpoints are under `/api/`. Key groups:
- `/api/config` — full config read
- `/api/config/export` — download EVERY setting as one JSON envelope (browser attachment,
  so the backup leaves the Pi — its SD card is the thing you're insuring against);
  `?include_credentials=false` strips the bridge token. `/api/config/import` replaces all
  settings from such a file (`dry_run` previews; writes a `config.json.pre-import-*.bak`
  first; no restart needed). See `backend/CLAUDE.md` "Backup / restore"
- `/express` (a page, not under /api) + `/api/express` — LightEmUp Express (v3.63.0): big
  buttons for a phone's home screen ("All lights off", "Living Room · Incandescent
  100%"). `GET`/`POST /api/express` read and replace the button list (config key
  `express_buttons`); `POST /api/express/press {id}` runs one through the same paths
  as the room toggle, Soft White, the zone bar and "All lights off". Edited in
  Settings → LightEmUp Express. See `backend/CLAUDE.md` "LightEmUp Express"
- `/api/ask` — one turn of Ask (v3.60.0): `{text}` in, `{reply, actions, awaiting}`
  out. Claude Haiku 5.5 picks from a fixed list of actions (`ask.build_tools`) and the
  Pi runs them through the existing room/zone/scene/light-show paths with
  `source: "ask"`. `/api/ask/status` (count, cap, month's cost) and `/api/ask/key`
  (config key `anthropic_api_key`, a credential). See `backend/CLAUDE.md` "Ask"
- `/api/discover/govee`, `/api/discover/hue` — device discovery (live LAN/network scan)
- `/api/hue/phantoms` — rooms listing Hue ids the bridge no longer has (a re-paired light
  comes back with a new id and the old one lingers forever). `POST /api/hue/phantoms/remove`
  purges one from every room/layout/nickname/record. **Both refuse if the bridge can't be
  read or returns no lights** — that would look like "everything is a phantom". Detection
  is automatic, removal is always an explicit click. See `backend/CLAUDE.md` "Phantom Hue lights"
- `/api/health/delivery` — how often commands had to be re-sent lately, and on which
  lights (v3.46.0). Counts over 24h/7d, a dense 14-day series, worst offenders, and the
  Hue **Zigbee channel** alongside — because the usual cause of a rising count is a WiFi
  AP wandering onto it, and the two facts are only useful together. Config key
  `repair_log` (internal — diagnostic history, not a setting). Also `dropouts`
  (v3.68.0): each time the bridge lost a room's Hue light and for how long, from a
  once-a-minute check on the Pi (config key `hue_dropouts`, internal). See
  `backend/CLAUDE.md` "Delivery health"
- `/api/usage/events`, `/api/usage/device`, `/api/usage/summary` — the usage log
  (v3.49.0): batches of "opened this screen" / "did this" events per browser, a
  name per browser, and a per-device summary including how often a screen was opened
  and then left unused. Stored beside `usage_log.py`, **never in config** and never
  published over SSE. See `backend/CLAUDE.md` "Usage log"
- `/api/devices/stale` — Hue + Govee devices missing 5+ days (config key `hue_missing_since`
  for Hue; Govee reuses `last_seen`). Drives the header's third badge, which is a
  deliberately different claim from "not responding" — see `backend/CLAUDE.md` "Gone N days"
- `/api/discover/govee/cached` — instant Govee list from `known_devices` + last-known
  `device_state`, **no LAN scan** (used for the fast initial paint; the client then
  refreshes with the live `/api/discover/govee` in the background)
- `/api/hue/light`, `/api/govee/control` — individual device control
- `/api/rooms`, `/api/rooms/control` — room CRUD and bulk control
- `/api/rooms/exclude`, `/api/rooms/exclude/clear` — a room's **excluded** lights
  (v3.59.0, config key `room_excluded`): its looks (scenes, whites, colors, the room
  level, zones, light shows) leave them alone; power and **schedules** still reach
  them; turning the room off clears them. See `backend/CLAUDE.md` "Excluded lights"
- `/api/rooms/leave-changes` — a room's "Leave it when someone else changes it" (v3.71.0,
  config key `room_leave_changes`, Settings card under Power Recovery): the Hue re-checks
  don't reverse a change that reached every light of the room (Alexa, Google, the Hue
  app); a partial miss is still re-sent. In every room, a check re-sends at most once to
  lights changed back again. See `backend/CLAUDE.md` "The re-checks must not fight a person"
- `/api/rooms/white` — set a whole room to a white temperature (the Soft White /
  Cool White header buttons). Same `_apply_room_white` the scheduler uses, so a
  scheduled 2700K and a button press are one code path (v3.43.0)
- `/api/all/control` — every light in the house, the Live bar's "All lights off".
  Drives each room through `control_room`, then the devices in no room. Both
  replaced browser-side fan-outs that issued one request per light in a single
  tick with no verify — see `backend/CLAUDE.md` "Whole-room actions belong on the
  backend"
- `/api/rooms/last-applied` — record what a room is "Now showing" (the strip in each room
  header). The backend records this itself on every whole-room path incl. schedule fires;
  this endpoint is only for looks the frontend fans out client-side. Config key
  `room_last_applied`. See `backend/CLAUDE.md` "Now showing"
- `/api/rooms/status` — has anything ELSE changed each room since LightEmUp set it? (The
  Hue/Govee apps and Google Home routines all drive these lights, so the record goes
  stale.) Proves divergence where it can, reports `unknown` where it can't, and **never
  certifies a match**. Since v3.31.0 it also reports a Govee device that provably didn't
  take a power command (`reason: "not_applied"`) — read from evidence the verify already
  gathered, so the endpoint still touches no Govee device. `/api/rooms/reapply` is the
  "Set here" / "Try again" button that puts the stored look back. See `backend/CLAUDE.md`
  "Detecting that something ELSE changed a room" + "Govee verify-and-repair"
- `/api/room-layouts` — floor plan / line layout CRUD (auto-saved from frontend)
- `/api/nicknames` — device nickname CRUD
- `/api/identify` — flash a device to locate it (Hue native `alert`; Govee on/off blink then restore).
  `quick: true` is one short blink, the room map's "Flash on tap" (v3.80.0)
- `/api/favorites` — favorite colors (stored in config, synced across sessions)
- `/api/favorite-lights` — GET/POST the ordered list of device keys pinned to the
  Favorites strip (config key `favorite_lights`). Whole-list replace; the array order
  IS the render order, so never sort it server-side. Unrelated to `/api/favorites`
  despite the name — one is colors, the other is lights
- `/api/power-recovery` — how a fresh boot after a power outage treats the lights
  (resume last state / stay off overnight); applied on the Pi's next boot only
- `/api/schedules` — time-based schedules CRUD (GET list, POST upsert-by-id,
  `DELETE /{id}`); `/api/location` — lat/lng for sunrise/sunset triggers. Config keys
  `schedules` + `location` are additive. The hub fires these on its own via a
  once-a-minute background loop — see `backend/CLAUDE.md` "Time-based schedules"
- `/api/paint` — colors (or a library palette) on named lights or a whole room, right
  now, through Ask's "these lights, these colors" path with no model (v3.74.0).
  `tools/paint.py` wraps it; `.claude/skills/palette/SKILL.md` is the workflow for
  "make me a new palette" requests (try it, then save it / add it to a schedule)
- `/api/palettes` — the shared palette library as the *Pi* sees it (the browser has the
  same data statically in `palette-library.js`; this endpoint exists so the two copies
  can be checked for drift). `POST /api/palettes/apply` — resolve a palette action's
  candidates, pick one at random, and apply it to a room/zone right now; it's the
  scheduler editor's "Try one now", and the same path a `palette` schedule fires. See
  `backend/CLAUDE.md` "Random palettes in the scheduler"
- `/api/zones` — zone CRUD (GET list, POST upsert-by-name, `DELETE /{name}`). A zone is a
  named group of rooms (config key `zones`, additive) that fans a white/color/power action
  over every member room (scenes stay room-only). `POST /api/zones/control` drives one
  live — the "all downstairs off" button in the global bar — via the same
  `_apply_action_to_room` path a zone schedule uses. `POST /api/zones/rename` migrates the
  key plus every reference (schedules + "Now showing" attribution); a plain upsert would
  orphan them.
- `/api/rooms/rename` — safe room rename that migrates every room-name-keyed structure +
  schedule/zone references (a plain `POST /api/rooms` upsert would orphan them). See
  `backend/CLAUDE.md` "Zones + safe room rename + Power action"
- `/api/scenes/lightning/*` — lightning storm scene start/stop/settings
- `/api/scenes/room-apply` — backend-driven room color-scene apply (staggered in a
  background task so the browser can close); `/cancel` to stop. Progress via SSE.
  **Optional `scope` (v3.34.0)** narrows it to one device: it becomes the task key and
  the SSE channel, so a scene painted on one hexa doesn't cancel its room's scene, no
  room UI reports itself as applying, and nothing is written to "Now showing" (one
  light isn't the room). Absent = a whole-room apply, which is every other caller.
  **Optional `animate` (v3.52.0)** — a pattern key or `"auto"` — starts the room's
  lightshow on the look this apply just landed, once it COMPLETES. It's the Scenes
  panel's "Apply & Start Light Show", and it runs through the same `source: "current"` the
  Lightshow panel offers rather than passing colors along a second path.
  **`animate_only: true` (v3.56.0)** applies NOTHING and just starts the show — the
  Scenes panel's "Start Light Show". The backend re-checks that the room is showing
  this exact look and answers 409 if not. `POST /api/scenes/room-apply/check` asks
  that question without acting (the panel calls it whenever its preview changes).
  See `backend/CLAUDE.md` "Apply, or start a light show"
- `/api/lightshow` — room lightshows (v3.39.0): a slow, ambient re-arrangement of a
  room's colors on a timer. **Every room is offered all eight patterns** — Walk /
  Alternate / Shuffle / Swap / Palette hop / Accent / Wipe / Comet (v3.54.0). The
  layout no longer gates them; it only sets the ORDER the colors travel in. Colors
  move along the room's cell sequence. **Segmented lights join as ONE COLOR each
  by default (v3.62.0)** — the show's `segmented` setting (`whole` / `hold` /
  `segments`); never `segments` by default, because a light moving segment by
  segment flashes a single color on every step. Their own segment colors are saved
  when the show starts and put back when it's stopped by hand. When set to
  `segments`, a segmented light is ONE unit for the pattern and shows the palette
  repeating along its segments, sliding one per step (v3.55.0).
  **A light show stops itself when any Hue light in it is changed outside
  LightEmUp (v3.56.1)**, e.g. Google Home setting a white, and says why
  (`stopped_reason`). See `backend/CLAUDE.md` "Something else CHANGED the room".
  `GET /api/lightshow/previews` is each pattern's little animated preview, computed
  by the real pattern math and fetched once per page. Ripple and Sweep were removed. `GET` returns every room's show
  (with its `geometry` and the patterns it may run) plus the full catalog; `POST` PATCHes
  one room's show (and starts/stops/restarts it); `POST /api/lightshow/step` advances a
  step now; `DELETE /api/lightshow/{room}` removes it. Config key `lightshows`,
  room-name-keyed. It runs on the Pi and resumes after a restart. `color_order`
  (v3.42.0) picks which palette color is the BACKGROUND for the patterns that have
  one (Accent / Comet / Sweep) and, by omission, narrows the palette.
  **`source: "current"` (v3.52.0) is the default**: the show animates the colors the
  room is already showing, read from `room_last_applied`, so starting one doesn't
  mean rebuilding a look that's already on. See `backend/CLAUDE.md` "Room lightshows"
  + "Animating what a room already shows"
- `/api/kasa/devices`, `/api/kasa/control` — Kasa switches (v3.72.0): a switch IN A
  ROOM (`rooms[*].kasa_devices`, mac slugs) is a light with On/Off only that follows the
  room's power (on / a white / a color / a scene → on, off → off, a level → nothing), so
  zones, schedules, Express, Ask and All lights off reach it. A switch in no room (the
  printer's outlet) is never touched by any of them. Identity in `known_devices.kasa`;
  `?scan=true` broadcasts. Settings → Kasa Switches picks the room. `DELETE /api/kasa/{slug}`
  forgets one. v3.73.0 made them first-class: header badge, the background status check,
  Delivery health, "gone N days", Favorites and Ask. See `backend/CLAUDE.md` "Kasa switches"
- `/api/aidot/devices`, `/api/aidot/control`, `/api/aidot/signin`, `/api/aidot/signout`,
  `DELETE /api/aidot/{slug}` — AiDot lights (v3.76.0), the Living Room's Smart Light
  Stick Pro. Settings → AiDot Lights signs in ONCE (the Pi passes the password to AiDot
  and keeps only each light's key, config `aidot_account`, a credential); control is
  then local. In a room (`rooms[*].aidot_devices`, mac slugs) it follows the room's
  power, level, whites and single colors, and since v3.77.0 it is an ordinary scene
  light: in the Scenes preview, on the room map, and in the plan
  (`room-apply`'s `aidot` list; palettes, schedules and Ask include it). No
  segments, light shows or storms. `POST /api/aidot/max-level`
  is its "◐ Calibrated brightness" (v3.76.1, config `aidot_max_level`): the light's own
  level at 100% here, for a light far brighter than the room; since v3.78.0 that's the
  cap for whites, and `POST /api/aidot/color-calibration` (config `aidot_color_cal`) sets
  a separate cap for colors plus how far green and blue are toned down. Same first-class treatment
  as Kasa (badge, status check, Delivery health, stale, Favorites, Ask, one-light
  schedules). See `backend/CLAUDE.md` "AiDot lights"
- Schedules can target ONE light (v3.73.0): `action.light` = a device key, power only
  (`{type:"power", on, light}` + the usual optional `end`), for any Hue, Govee or Kasa
  light in a room — the Christmas Tree on a timer without the rest of Living Room. See
  `backend/CLAUDE.md` "Time-based schedules"
- `/api/govee/status-refresh` — the Govee status check (v3.65.0): how often the Pi
  re-reads every Govee light's power + level in the background (config key
  `govee_status_refresh_min`, default 5, 0 = off), so changes made by Alexa / Google
  Home are on the first paint. Settings → Govee Devices. See `backend/CLAUDE.md`
  "Render-ready state"
- `/api/govee/color-calibration` — which Govee lights are "Calibrated" for color:
  some colors are brighter than others on them, so green → violet are sent toned
  down to match the Hue lights (v3.69.0, config key `govee_color_calibrated`; on for
  the Hex Lights). Same ◐ badge as white-balance calibration. On/Off per light in
  Settings → Govee Devices; tapping a ◐ badge jumps there (v3.70.0). A room or light
  level change re-tones the colors for the new level once it settles (v3.70.2). See
  `backend/CLAUDE.md` "Color calibration"
- `/api/govee/segment-*` — per-segment mode and count config (the `segment-mode` one is
  the **lightning** scene's switch, not the color tool's)
- `/api/govee/scene-address` — per-device "do room scenes paint this as segments or as
  one color?" (config key `govee_scene_address`). Read by BOTH the browser's scene apply
  and the scheduler's palette action, so a schedule matches a hand-applied look. Replaced
  the room-level toggle in v3.18.0. See `backend/CLAUDE.md` "Scene addressing"

## Room Map System

The room map (`room-map.js`) is the most complex frontend component:
- **Two modes**: "Floor Plan" (2D grid) and "Line" (linear strip). Each mode's layout is preserved independently when toggling.
- **Full-window editor + numbered dots + legend (v2.19.0)**: the map no longer lives
  crushed inside the ~416px controls drawer. `RoomMap` has an `expanded` state:
  collapsed, the drawer shows a readable numbered **legend** (color swatch + number +
  name) and an "Open layout editor" launcher; expanded, the whole editor renders in a
  fixed full-window overlay (all devices, view + edit) with a sticky header + Done. On
  the canvas, every device/segment is a **numbered colored dot** (`compact` prop on
  `DeviceNode`/`SegmentNode`) sized as a fraction of the grid cell (`gridSize*0.36`) so
  it renders large under the overlay's fixed on-screen cell size (`FS_CELL`/`fsScale`);
  the number is the identifier, the color lets you glance-match a dot to its legend row.
  Both Line and Floor Plan use this (named pills got unwieldy with long names). The
  viewBox stays in user units so `getScreenCTM()` drag math is unaffected by scale.
- **Auto-save**: Layouts save to backend 600ms after any change (debounced).
- **Reference items**: Furniture/landmark items can be placed on the map for spatial context.
- **Tonal mode**: Generates harmonious color schemes across devices using HSL manipulation — supports random shade variation and spatial gradient modes.
