# LightEmUp

A self-hosted control hub for the smart lights in a house: **Philips Hue**, **Govee**, **TP-Link Kasa** switches and **AiDot** lights in one web app. It organizes them into rooms and zones, paints rooms with scenes and palettes, runs light shows and lightning storms, and follows schedules (including sunrise and sunset). You can also ask for a look in plain English. It runs on your own network, typically on a Raspberry Pi, and keeps working with the browser closed.

![Python](https://img.shields.io/badge/Python-3.10+-blue) ![FastAPI](https://img.shields.io/badge/FastAPI-0.162-009688) ![React](https://img.shields.io/badge/React-18-61dafb) ![License](https://img.shields.io/badge/License-MIT-green)

## What It Does

### Lights from four makers, one app
- **Philips Hue** through the Hue Bridge's local API (pair once with the bridge's button).
- **Govee** over the LAN protocol (UDP), including segmented lights such as hexa panels, globe and rope lights, and outdoor spotlights. Devices are identified by their MAC address, so a DHCP address change orphans nothing.
- **TP-Link Kasa** switches (the local protocol, no account). A switch placed in a room acts like a light that only turns on and off, so the room's on/off, zones and schedules reach it.
- **AiDot** lights (e.g. the Smart Light Stick Pro). You sign in once to fetch each light's local key, and control is local after that. They take part in scenes like any other color light, with **calibrated brightness**: separate caps for whites and colors, plus how far greens and blues are toned down, so a very bright light matches the room.

### Rooms, zones and fixtures
- **Rooms** group lights; each has on/off, a level, Soft White / Cool White, a color, and a **"Now showing"** line saying what it was last set to and by whom (a person, a schedule, Ask).
- **Zones** group rooms ("Downstairs", "Outside") for one-tap on/off, whites and colors from a bar on every tab.
- **Fixtures** mark lights that share a housing (a triple lamp, front-door lights and the lamp post beside them) so scenes give them different colors and storms flash them as one.
- **Room maps**: a floor plan or a line, drag-and-drop, with numbered dots and a legend. Positions drive gradients, beacons, palette dealing and light shows. Lights can be stacked at one spot.
- **Excluded lights**: leave chosen lights out of a room's looks while power and schedules still reach them.
- **"Leave it when someone else changes it"**: per room, don't undo a change made from Alexa, Google Home or the Hue app.

### Scenes and colors
- **Scenes panel** per room: **Palette** (146 curated palettes in 16 categories, holidays also listed in their season), **Gradient**, **Tonal**, **Beacon**, **My Colors**, **Teams**, **NCAA** and **Flags**, previewed on the map before applying.
- Applying is done by the server in the background: lights fill in even if the browser is closed, with progress shown live.
- Segmented Govee lights can be painted **per segment or as one color**, per light, with solid / shades fill per light.
- Colors two bulbs would show alike are merged before dealing, neighbors never repeat a color, and fixtures never repeat within the housing.
- **Favorite colors** and **favorite lights** (pinned rows at the top of every tab) sync across devices.
- **Calibration**: Govee white balance (Govee whites run bluer than Hue), Govee color calibration (greens to violets toned down to match Hue bulbs), and AiDot calibrated brightness.

### Light shows and storms
- **Light shows**: a slow, ambient re-arrangement of a room's colors on a timer, in eight modes: Walk, Alternate, Shuffle, Swap, Palette hop, Accent, Wipe and Comet. A show runs on the server, survives a restart, and stops itself if someone changes the room from another app.
- **Lightning storm**: randomized flash bursts with presets from a distant summer storm to strobe, optional thunder audio synced over Server-Sent Events (and a "funny mode"), and a start delay. Segmented Govee lights can flash per panel.

### Schedules
- Triggers: weekly at a time, once, or relative to **sunrise/sunset** (needs a location; city and ZIP lookup work offline).
- Actions: a saved scene, **a random palette from a set you choose**, fixed colors, a white, a color, or on/off, for a room, a zone, or one light (power only).
- An optional **end** ("sunset−10 until sunrise+10", "for 90 minutes") makes one schedule an on/off pair. A span that should be running is resumed after an outage.

### Ask, Express and Paint
- **Ask**: type or dictate "make the living room cozy" or "turn off everything except the Christmas tree". Claude Haiku picks from a fixed set of actions, and the server runs them through the same paths as the buttons. Optional: needs your own Anthropic API key, with a daily cap and a monthly cost shown in Settings.
- **LightEmUp Express** (`/express`): a tiny, React-free page of big buttons ("All lights off", "Living Room · Incandescent 100%") for a phone's home screen, with an Ask box. You edit the buttons in Settings.
- **Paint** (`POST /api/paint`, `tools/paint.py`): try colors on named lights right now, no AI, nothing saved.

### Reliability
- **Hue verify-and-repair**: the bridge says "200" when it queues a command, not when a bulb gets it, so the server reads lights back afterwards and re-sends what didn't land, without undoing a newer command or a person's change. Hue sends are spaced to avoid bursts, whole-room on/off uses one bridge group command, and bulbs known to miss commands get early repeats.
- **Govee power and level checks** read each light back after an on/off, and a background status check (every 5 minutes by default) picks up changes made by Alexa, Google Home or the Govee app. It also tells you when a light dropped off the network or re-paired with **LAN Control switched off**.
- **Delivery health** (Settings): how often commands had to be re-sent, on which lights, how long Hue lights dropped out, and the Hue Zigbee channel.
- **Power recovery**: after a real outage (not a planned reboot), resume the last state or keep the lights off overnight.
- **Housekeeping**: Hue lights that were re-paired under a new id ("phantoms") can be removed in one click, and a light gone for 5+ days gets a header badge.

### Settings and admin
- **Backup / restore**: export every setting as one JSON file to your browser, and import it with a preview of what changes (works across versions).
- **Usage log**: which screens and actions each browser actually uses, named per device.
- Server logs viewer, version and build hash in About, restart/shut down, nicknames, and Govee status-check interval.
- Responsive throughout, from a 390px phone to a desktop.

## Quick Start

### 1. Clone and install

```bash
git clone https://github.com/dancfuller/LightEmUp.git
cd LightEmUp/backend
python -m venv venv
```

**Windows (PowerShell):**
```powershell
.\venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

**Linux/macOS:**
```bash
source venv/bin/activate
pip install -r requirements.txt
```

### 2. Start the server

```bash
python main.py
```

Open `http://localhost:8420`.

### 3. Connect your lights

- **Hue**: the setup wizard finds the bridge; press its link button when asked.
- **Govee**: discovered automatically once **LAN Control** is on for each light in the Govee Home app. Per-segment colors on most segmented lights go through the Govee Platform API v2, which needs a free Govee developer API key (`govee_api_key` in `config.json`).
- **Kasa**: Settings → Kasa Switches scans the network; pick a room for each switch. Only switches on Kasa's original local protocol work (newer firmware that requires a login doesn't).
- **AiDot**: Settings → AiDot Lights → sign in once with your AiDot account. Only the lights' keys are kept, never the password. Then pick a room.
- **Ask** (optional): Settings → Ask → paste an Anthropic API key.

### Desktop shortcut (Windows)

```powershell
powershell -ExecutionPolicy Bypass -File install-shortcut.ps1
```

Creates a Desktop / Start Menu shortcut that starts the server silently (if needed) and opens the browser.

## Raspberry Pi Deployment

The `deploy/` directory runs LightEmUp 24/7 as a systemd service (tested on a Pi 4B with Pi OS Lite 64-bit):

```bash
git clone https://github.com/dancfuller/LightEmUp.git ~/lightemup
bash ~/lightemup/deploy/install.sh
```

`install.sh` installs the apt dependencies, the venv, the `lightemup` systemd unit (`Restart=always`) and an Avahi advertisement so the Pi answers as `lightemup.local`.

Updates from a dev machine:

```bash
ssh -t pi@lightemup '~/lightemup/deploy/update.sh'
```

`update.sh` checks it can restart **before** changing anything, then pulls, installs the pinned Python packages, installs the frontend compiler (esbuild), restarts, and prints the running version next to the expected git hash. Run `sudo ~/lightemup/deploy/install-sudoers.sh` once to allow the restart without a password, after which deploys run unattended (`ssh pi@lightemup '~/lightemup/deploy/update.sh'`). See `deploy/README.md`.

## Architecture

```
backend/
  main.py              # FastAPI app: every endpoint, config persistence, the scheduler,
                       # verify-and-repair, status checks, power recovery
  discovery.py         # Hue REST + Govee LAN/Razer/cloud v2 discovery and control
  scenes.py            # Lightning storm engine
  lightshow.py         # Light show pattern math (pure: positions + colors + step)
  palettes.py          # Palette library loader + random pick for schedules
  palette_library.json # SOURCE OF TRUTH for the 146 palettes (browser copy is generated)
  presets.py           # Team / college / flag colors for the server, parsed from the JS data
  ask.py               # Ask: prompt, action list, loop, daily cap (Claude Haiku)
  kasa.py              # Kasa local protocol (TCP/UDP 9999)
  aidot.py             # AiDot local protocol (TCP 10000, AES) + the one-time sign-in
  usage_log.py         # Usage log (its own files, not config.json)
  razer_keeper.py      # Keeps Razer-mode segment colors alive (the protocol times out at 60s)
  segment_state.py     # Last-known per-segment colors
  version.py           # The app version (single source of truth)
  config.json          # LOCAL ONLY (gitignored): bridge credentials, rooms, settings
  static/
    index.html         # Shell: CSS, React from CDN, component scripts
    express.html       # /express: big-button page, no React
    js/                # ~28 component files (rooms, light cards, scenes, map, schedules,
                       # light shows, zones, Ask, Express, backups, delivery health, ...)
deploy/                # install.sh, update.sh, install-sudoers.sh, install-esbuild.sh,
                       # systemd unit, Avahi service
tools/
  build-palette-library.py  # Regenerates static/js/palette-library.js from the JSON (self-checking)
  build-location-data.py    # Regenerates offline ZIP/city coordinates
  hex_calibration.py        # Interactive Govee color calibration against Hue bulbs
  paint.py                  # Try colors on named lights via /api/paint
  preview/                  # Headless screenshot harness for the UI against live data
```

- **Backend**: Python FastAPI. All the logic lives on the server: scenes are applied, schedules fired, light shows run and lights verified there, so browsers are just views. Live updates reach every open page over Server-Sent Events (`/api/events`).
- **Frontend**: React 18 from a CDN, written as plain JSX files with no build step to run. The server compiles them with esbuild at startup and falls back to in-browser Babel if esbuild isn't installed.
- **Config**: one `config.json`, written atomically with rolling backups so a power cut can't truncate it.

## API Overview

Every endpoint is under `/api/`. Main groups:

| Area | Endpoints |
|------|-----------|
| Discovery | `GET /discover/hue`, `/discover/govee` (live scan), `/discover/govee/cached` (instant), `/discover/all` |
| Hue | `POST /hue/pair`, `GET /hue/lights`, `POST /hue/light`, `GET /hue/groups`, `GET /hue/phantoms`, `POST /hue/phantoms/remove` |
| Govee | `POST /govee/control`, segment endpoints (`/govee/segment-*`, `/govee/segments-*`), `/govee/scene-address`, `/govee/color-calibration`, `/govee/status-refresh`, `DELETE /govee/known/{mac}` |
| Kasa | `GET /kasa/devices`, `POST /kasa/control`, `DELETE /kasa/{slug}` |
| AiDot | `GET /aidot/devices`, `POST /aidot/control`, `/aidot/signin`, `/aidot/signout`, `/aidot/max-level`, `/aidot/color-calibration`, `DELETE /aidot/{slug}` |
| Rooms | `GET/POST /rooms`, `/rooms/control`, `/rooms/white`, `/rooms/rename`, `/rooms/exclude`, `/rooms/leave-changes`, `GET /rooms/status`, `/rooms/reapply`, `DELETE /rooms/{room}`; `POST /all/control` |
| Zones | `GET/POST /zones`, `/zones/control`, `/zones/rename`, `DELETE /zones/{zone}` |
| Layouts and fixtures | `/room-layouts`, `/fixtures` |
| Scenes and palettes | `POST /scenes/room-apply` (+ `/cancel`, `/check`), `GET /palettes`, `POST /palettes/apply`, `POST /paint` |
| Light shows | `GET/POST /lightshow`, `/lightshow/step`, `/lightshow/previews`, `DELETE /lightshow/{room}` |
| Lightning | `/scenes/lightning/start`, `/stop`, `/status`, `/settings`, `/events/{room}` (SSE) |
| Schedules | `GET/POST /schedules`, `DELETE /schedules/{id}`, `GET/POST /location` |
| Ask and Express | `POST /ask`, `GET /ask/status`, `POST /ask/key`; `GET/POST /express`, `/express/press` |
| Favorites | `/favorites` (colors), `/favorite-lights` |
| Health and devices | `GET /health/delivery`, `GET /devices/stale`, `POST /identify`, `/power-recovery` |
| Settings | `GET /config`, `GET /config/export`, `POST /config/import`, `/nicknames`, `/ui-prefs`, `/calibration/*` |
| Server | `GET /version`, `GET /logs`, `GET /events` (SSE), `/usage/*`, `/server/restart`, `/server/shutdown` |

## Govee Segments

- Most segmented Govee lights (hexa panels, globe, rope, outdoor spotlights) take per-segment colors through the **Govee Platform API v2**, a cloud API limited to roughly one call per second. LightEmUp groups segments by color into as few calls as possible, so a palette on a 7-panel hexa takes a few seconds, shown as progress. Changing a level is one local command and doesn't repaint.
- The **Razer LAN protocol** (local, the whole segment array in one packet) is used for per-panel lightning flashes. The light reverts after ~60 seconds without data, so `razer_keeper` re-sends while it's in use.

## Firewall

To reach the app from other devices:

```powershell
New-NetFirewallRule -DisplayName "LightEmUp" -Direction Inbound -Protocol TCP -LocalPort 8420 -Action Allow
```

If Govee lights aren't discovered, allow the LAN ports:

```powershell
New-NetFirewallRule -DisplayName "Govee LAN Discovery" -Direction Inbound -Protocol UDP -LocalPort 4001,4002 -Action Allow
```

## Requirements

- **Python 3.10+** with the packages in `backend/requirements.txt` (FastAPI, Uvicorn, httpx, astral, anthropic, cryptography).
- Internet on the first page load (React comes from a CDN). After that, internet is needed only for: Govee per-segment colors (Govee cloud), the one-time AiDot sign-in, and Ask (Anthropic API).
- Any of: a Philips Hue Bridge, Govee lights with LAN Control on, Kasa switches on the original local protocol, AiDot lights.

### Windows notes

- If PowerShell says "running scripts is disabled": `Set-ExecutionPolicy RemoteSigned -Scope CurrentUser`.
- When installing Python from python.org, check "Add python.exe to PATH".

## Troubleshooting

| Problem | Solution |
|---------|----------|
| UI is blank | The first load needs internet for React. Check the connection and reload. |
| Port 8420 in use | `netstat -ano \| findstr :8420` and close the conflicting process. |
| Govee lights not found | Turn on LAN Control in the Govee Home app; allow UDP 4001/4002. |
| A Govee light shows "LAN OFF" | It re-paired with Wi-Fi (often after a power cut) and LAN Control was switched off. Turn it back on in the Govee Home app. |
| Can't reach the UI from a phone | Allow TCP 8420 through the firewall (see [Firewall](#firewall)). |
| A light missed a command | Settings → Delivery health shows which lights need re-sends. Persistent misses are usually a weak Zigbee link (or the Zigbee channel shared with Wi-Fi), not the app. |

## Known Limitations

- Govee LAN commands get no acknowledgment, and color can't be read back, so only power and level are checked.
- Govee per-segment colors need the cloud API and are rate-limited.
- Govee lights animate color changes slowly, so they hold a glow rather than flash in storms by default.
- AiDot effects (flame and other light scripts) can't be started locally; use the AiDot app for those.
- Kasa switches with newer, login-only firmware aren't supported.
- After a real outage the lights come back on their own power-on setting before the server boots; for a seamless resume, set each light to power on **off** in its maker's app.

## License

MIT. See [LICENSE](LICENSE).
