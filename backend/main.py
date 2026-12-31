"""
LightEmUp - FastAPI backend for controlling Hue and Govee lights.
"""

import asyncio
import json
import logging
import math
import os
import random
import sys
import subprocess
import time
from logging.handlers import TimedRotatingFileHandler
from pathlib import Path
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse, StreamingResponse, HTMLResponse, Response
from pydantic import BaseModel
from typing import Optional

from discovery import (
    discover_hue_bridge,
    pair_hue_bridge,
    get_hue_lights,
    get_hue_groups,
    set_hue_light_state,
    hue_no_echo_scope,
    set_hue_group_action,
    schedule_hue_echo,
    note_hue_write,
    hue_write_seq,
    hue_repair_scope,
    hue_supported_state,
    govee_write_seq,
    govee_repair_scope,
    govee_level_sent,
    govee_level_seq,
    discover_govee_lan,
    govee_lan_turn,
    govee_lan_brightness,
    govee_lan_color,
    govee_lan_color_temp,
    govee_lan_get_state,
    govee_cloud_get_devices,
    govee_get_segment_info,
    govee_v2_segment_color,
    govee_v2_segments_color,
    govee_v2_segment_brightness,
    govee_razer_enable,
    govee_razer_set_segments,
    GOVEE_SEGMENT_INFO,
)
from scenes import scene_manager, LightningSettings
from razer_keeper import razer_keeper
import lightshow
import palettes
import presets   # team / college / flag colors, read from palette-data.js (v3.60.0)
import ask       # Ask: natural-language control (v3.60.0)
import usage_log
import kasa      # TP-Link Kasa switches, local protocol (v3.72.0)
import aidot     # AiDot (Linkind) Wi-Fi lights, local protocol (v3.76.0)
import httpx
from fastapi import Request
from version import __version__ as APP_VERSION, GIT_HASH, GIT_DATE, version_string
import segment_state

# Module logger, defined early: config load + the one-time Govee MAC migration run
# at import (below), before the fuller handler setup further down — and both call
# `log`. getLogger is idempotent by name, so the handlers attached later flow
# through this same object. (Without this, migrate_govee_to_mac's log.warning
# raised NameError at import and crash-looped the service.)
log = logging.getLogger("lightemup.main")

# ─── Config ──────────────────────────────────────────────────────────────────

# Module-relative, NOT cwd-relative (v3.40.1). It was `Path("config.json")`, so
# running main.py from anywhere but backend/ silently created and read a
# DIFFERENT config — a fresh empty one, which looks exactly like losing every
# room. systemd sets WorkingDirectory to backend/ so production resolved to the
# same file either way; a dev box or a REPL import did not.
CONFIG_PATH = Path(__file__).parent / "config.json"
DEFAULT_CONFIG = {
    "hue_bridge_ip": None,
    "hue_username": None,
    "govee_api_key": None,
    "anthropic_api_key": None,   # Ask (v3.60.0): a credential — never echoed, and a
                                 # backup export strips it like the other two
    "aidot_account": None,       # AiDot lights (v3.76.0): a credential. { user_id, seed,
                                 # lights: { slug: { id, aes_key, password,
                                 # simple_version } } } — each light's local key, fetched
                                 # once by signing in. The account password is never kept
    "ask_usage": {},             # Ask's daily count and monthly cost tally; runtime
                                 # state, so _SETTING_INTERNAL
    "rooms": {},
    "nicknames": {},
    "room_layouts": {},
    "fixtures": {},  # fixture_id → { name, members: [device_key, ...] }
    "device_modes": {},  # device_key → "whole" | "segments" (LightCard preference:
                          # which CONTROLS the card shows. Not scene addressing —
                          # that's govee_scene_address below.)
    "hue_missing_since": {},  # hue light id → ISO date it was FIRST seen absent
                               # from the bridge (v3.23.1). Cleared the moment it
                               # comes back. Govee's equivalent is
                               # known_devices.govee[mac].last_seen.
    "govee_scene_address": {},  # govee slug → "segments" | "whole" (v3.18.0)
                                # Does a room scene paint this device per segment or
                                # as one color? Set per device in the Scenes panel
                                # and read by BOTH the browser's scene apply and the
                                # scheduler's palette action, so a scheduled look
                                # matches a hand-applied one. Absent = "segments"
                                # for any device with >1 segment (the old default).
    "aidot_max_level": {},   # aidot slug → 5–100 (v3.76.1): "Calibrated brightness" —
                             # the light's own level at 100% here, for a light far
                             # brighter than the Hue lights beside it. Since v3.78.0
                             # the cap for WHITES only
    "aidot_color_cal": {},   # aidot slug → {max_level, green, blue} (v3.78.0):
                             # "Calibrated colors" — the cap for colors (absent = the
                             # whites cap) and how far green / blue are toned from it
    "govee_color_calibrated": {},  # govee slug → true (v3.69.0): "Calibrated" — some
                             # colors are brighter than others on this light, so
                             # green → violet are sent toned down where Hue is weak
                             # and the light doesn't outshine the Hue lights around
                             # it. See _color_cal_share
    "segment_fill_modes": {},  # device_key → "follow" | "solid" | "shades"
                                # how the device's segments are filled by room scenes
    "known_devices": {  # devices we've seen before; surface as "missing" when absent
        "govee": {},    # keyed by MAC: { mac: { ip, sku, name, last_seen } }
        "kasa": {},     # Kasa switches (v3.72.0), keyed by mac slug:
                        # { slug: { mac, ip, alias, model, last_seen } }. Seen on the
                        # LAN is not controlled: only a switch in a room's
                        # kasa_devices is ever driven by a room, zone or schedule
        "aidot": {},    # AiDot lights (v3.76.0), keyed by mac slug: { slug: { id, mac,
                        # ip, name, model, rgbw, cct, cct_min, cct_max, last_seen } }.
                        # Their keys live in aidot_account (a credential), not here
    },
    "device_state": {},  # "govee:<ip>" → last state set via LightEmUp:
                          # { on, brightness, r, g, b, color_temp_kelvin, updated_at }
                          # Display-only: lets a second browser show accurate Govee
                          # status (Govee LAN devStatus reports color unreliably).
    "room_color_state": {},  # room name → last color-tool selection applied, so
                              # every scene MODE rehydrates a fresh UI (not just
                              # palette). See RoomColorStateRequest for the full
                              # field set (mode/palette/base_color + per-mode:
                              # custom_colors, custom_shade_mode, beacon_source_key,
                              # max_kelvin, ct_preset, selected_team/ncaa/flag, …).
    "segment_state": {},  # "govee:<ip>" → { colors: {idx:[r,g,b]}, brightness }
                           # config-backed mirror of segment_state.py for restart
                           # durability (in-memory module is the live source).
    "ct_correction": {},  # "govee:<ip>" → [{ in: requestedK, out: correctedK }, ...]
                           # Per-device white-balance calibration: Govee CT renders
                           # bluer than Hue, so we send a warmer corrected Kelvin to
                           # match a Hue reference. Interpolated in mired space.
    "ct_rgb": {},         # "govee:<ip>" → [{ in: requestedK, out: effectiveK }, ...]
                           # RGB-space white calibration. Govee's *native* CT can't go
                           # warm enough (still blue at its warmest), so instead of a
                           # CT command we send kelvin_to_rgb(out) as an RGB color —
                           # not bounded by the device's white LEDs. Takes precedence
                           # over ct_correction when present. Same {in,out} shape /
                           # mired interpolation; out is an *effective* warm Kelvin.
    "ui_prefs": {       # UI-only preferences shared across browsers
        "color_picker_style": "huebar",  # "huebar" | "wheel"
        "min_saturation_enabled": True,  # clamp generated colors to a floor
        "min_saturation_pct": 35,        # 0..100; saturation in HSL terms
    },
    "power_recovery": {   # how a fresh boot after a power outage treats the lights
        "mode": "resume_unless_night",   # "resume_unless_night" | "resume_always" | "off"
        "night_start": "22:00",          # 24h HH:MM — start of the "stay off overnight" window
        "night_end": "07:00",            # 24h HH:MM — end of it (window wraps past midnight)
    },
    "schedules": [],      # time-based schedules; list of schedule objects. Each:
                          #   { id, name, enabled, last_fired,
                          #     trigger: { type: weekly|oneoff|sun, ... },
                          #     action:  { type: scene|white|color, room, ... } }
                          # Scene actions store a fully-resolved room-apply payload
                          # (scene math is browser-only); the scheduler re-resolves
                          # each Govee entry's IP from its mac at fire time. See
                          # _scheduler_loop / _schedule_due / _fire_schedule.
    "room_last_applied": {},  # room name → what that room was last set to, for the
                          # "Now showing" strip in the room header:
                          #   { kind, label, swatches: [[r,g,b],…], kelvin, at,
                          #     source: "app"|"schedule", source_detail }
                          # DISTINCT from room_color_state, which stores the Scenes
                          # panel's *recipe* so its controls rehydrate. This stores the
                          # resolved RESULT, is written by every whole-room path
                          # (including schedules firing server-side), and is the only
                          # one that can answer "what is this room set to right now".
    "location": {},       # { lat, lng } — for sun-relative (sunrise/sunset) triggers
    "zones": {},          # name-keyed groups of rooms: { zoneName: { rooms: [name,…] } }
                          # A zone is a scheduling target that fans a white/color/power
                          # action out over every device in every member room. Scenes
                          # stay room-only (a scene is a device-specific snapshot).
    # The five below were written by their features but never declared here — found
    # by diffing DEFAULT_CONFIG against a live export (v3.30.0). A key missing from
    # this dict is invisible to the restore preview and absent after importing an
    # older backup that predates it, so THIS DICT IS THE REGISTRY OF WHAT SETTINGS
    # EXIST. Add a key here in the same commit that starts writing it.
    "favorites": [],      # saved colors [[r,g,b],…]. Empty is falsy on purpose:
                          # /api/config falls back to DEFAULT_FAVORITES (defined much
                          # further down, so it can't be referenced from here).
    "govee_status_refresh_min": 5,  # Govee status check (v3.65.0): minutes between the
                            # Pi's background reads of every Govee light's power +
                            # level, so changes made by Alexa / Google Home show up
                            # on the next page open. 0 = off. GOVEE_STATUS_CHOICES
    "express_buttons": [],  # LightEmUp Express (v3.63.0): the big buttons on /express,
                            # in the user's order. Each: {id, label, target: "all" |
                            # "room" | "zone", name, action: {type: "power", on} |
                            # {type: "white", kelvin, brightness}}. Room/zone-NAME
                            # keyed by value, so rename/delete carry them.
    "favorite_lights": [],  # device keys ("hue:12" / "govee:<slug>") pinned to the
                            # Favorites strip at the top of Rooms and All Lights
                            # (v3.33.0). ORDER IS THE USER'S — it's the order the
                            # strip renders in, so append on star and never sort.
                            # Deliberately NOT a room-level or zone-level thing:
                            # the point is reaching three specific lights out of 26
                            # without scrolling past the other 23.
    "lightning_scenes": {},      # room name → saved storm settings
    "govee_segment_counts": {},  # govee slug → real panel count (a 7-panel Hexa, not
                                 # the SKU's 15). User ground truth; beats the SKU table.
    "govee_segment_mode": {},    # govee slug → bool: per-segment LIGHTNING. NOT scene
                                 # addressing (that's govee_scene_address above).
    "room_presets": {},          # room name → saved preset list (GET/POST /api/room-presets)
    "repair_log": [],            # rolling record of commands that DIDN'T TAKE and had
                                 # to be re-sent (v3.46.0). Each: {at, key, label, kind}.
                                 # Bounded by REPAIR_LOG_MAX / REPAIR_LOG_DAYS. This is
                                 # the only way to see radio trouble WITHOUT reading
                                 # journalctl — see Settings → Delivery health.
    "hue_dropouts": [],          # each time the Hue bridge lost a room light (v3.68.0):
                                 # {key, label, start, end (None while still lost),
                                 # blips}. Written by the once-a-minute check in the
                                 # scheduler loop; bounded by HUE_DROPOUT_DAYS/_MAX.
    "pending_brightness": {},    # device key → level (%) chosen while the device was
                                 # OFF, applied the next time it is turned on and
                                 # then cleared (v3.45.0). Dragging a level must
                                 # never be what switches a light on.
    # One-shot marker for migrate_lightshow_segments (v3.55.0), not a setting.
    "lightshow_segments_reset": False,
    # One-shot marker for migrate_lightshow_whole (v3.62.0), not a setting.
    "lightshow_segmented_whole": False,
    "room_leave_changes": {},    # room name → True: "Leave it when someone else changes
                                 # it" (v3.71.0). The Hue re-checks don't reverse a change
                                 # that reached EVERY light of the room (Alexa, Google,
                                 # the Hue app); a partial miss is still re-sent.
    "room_excluded": {},         # room name → device keys EXCLUDED from that room's
                                 # whole-room looks (v3.59.0): scenes, whites, colors,
                                 # the room level, zones and light shows skip them;
                                 # power and SCHEDULES never do. Cleared when the room
                                 # is turned off — "leave these alone for tonight".
                                 # Runtime state, so it's in _SETTING_INTERNAL.
    "lightshows": {},            # room name → the room's ambient lightshow (v3.39.0):
                                 #   { enabled, pattern, interval_s, brightness, segments,
                                 #     source, palettes, colors, exclude, + per-pattern opts }
                                 # `enabled` is the RUNNING flag, persisted on purpose so a
                                 # show survives a restart (it resumes behind _recovery_done).
                                 # See LIGHTSHOW_DEFAULTS / _lightshow_loop.
    # NOT here on purpose: "schema_version". It's a migration marker, not a setting.
    # Defaulting it to the current version would make an ancient backup that carries
    # no schema_version look already-migrated, so migrate_govee_to_mac would skip an
    # IP-keyed config and silently orphan every Govee association.
}


def _config_backups() -> list[Path]:
    """All backup files for config.json, newest first (rolling .bak + any manual
    .recovered-*.bak safety copies), so we can restore the freshest good one."""
    parent = CONFIG_PATH.parent
    baks = list(parent.glob(CONFIG_PATH.name + "*.bak"))
    return sorted(baks, key=lambda p: p.stat().st_mtime, reverse=True)


def load_config() -> dict:
    """Load config.json, tolerating a truncated/corrupt file.

    A power loss during save could leave config.json empty or half-written. In
    that case DON'T silently fall back to DEFAULT_CONFIG — that would wipe the
    user's rooms/nicknames the moment the next mutation persisted. Instead restore
    from the most recent valid backup; only use defaults if there is genuinely
    nothing to load (fresh install)."""
    if CONFIG_PATH.exists():
        try:
            with open(CONFIG_PATH) as f:
                return json.load(f)
        except (json.JSONDecodeError, ValueError, OSError):
            log.error("config.json is unreadable/corrupt (power loss?); trying backups")
    for bak in _config_backups():
        try:
            with open(bak) as f:
                data = json.load(f)
            log.warning("Restored config from backup %s", bak.name)
            return data
        except Exception:
            continue
    if CONFIG_PATH.exists():
        log.error("config.json corrupt and no valid backup found; using defaults")
    # A DEEP copy (v3.51.4). A shallow one shares every nested dict and list with
    # DEFAULT_CONFIG, so on a fresh install the first room or schedule added would
    # have been written into the defaults themselves.
    import copy
    return copy.deepcopy(DEFAULT_CONFIG)


def save_config(config: dict):
    """Atomically persist config so a power loss can never truncate config.json.

    The old path opened the real file in "w" mode, which truncates it to zero
    *before* writing — a crash mid-write left an empty/corrupt config. Instead:
    write a temp file in the same directory, fsync it, keep the prior good file
    as a rolling .bak, then os.replace() (atomic rename) over config.json, and
    fsync the directory so the rename itself survives a power cut."""
    import tempfile, shutil
    CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp_fd, tmp_path = tempfile.mkstemp(
        dir=str(CONFIG_PATH.parent) or ".",
        prefix=CONFIG_PATH.name + ".", suffix=".tmp",
    )
    try:
        with os.fdopen(tmp_fd, "w") as f:
            json.dump(config, f, indent=2)
            f.flush()
            os.fsync(f.fileno())
        # Keep the last good file as a rolling backup before replacing it.
        if CONFIG_PATH.exists():
            try:
                shutil.copy2(CONFIG_PATH, CONFIG_PATH.parent / (CONFIG_PATH.name + ".bak"))
            except Exception:
                log.exception("Could not refresh config backup")
        os.replace(tmp_path, CONFIG_PATH)  # atomic on POSIX & Windows
        tmp_path = None
        # Durably commit the directory entry (the rename) too.
        try:
            dir_fd = os.open(str(CONFIG_PATH.parent) or ".", os.O_RDONLY)
            try:
                os.fsync(dir_fd)
            finally:
                os.close(dir_fd)
        except (OSError, AttributeError):
            pass  # unsupported on some platforms (e.g. Windows) — rename is still atomic
    finally:
        if tmp_path and os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except OSError:
                pass


# ─── Govee identity: MAC-keyed associations, IP resolved at send time ─────────
# Govee's LAN "device id" (stored as `mac`) is the stable identity; the IP is a
# DHCP lease that a router reboot can reassign. So every association (rooms,
# nicknames, layouts, segment config, calibration, last-known state) is keyed by a
# colon-free *slug* of the mac, and the current IP is resolved from
# known_devices.govee at send time. See backend/CLAUDE.md.

def gv_slug(mac: str) -> str:
    """Colon/dash-free lowercase device identity — safe as a JSON key / URL seg
    (no ':' to collide with key.split(':') or the seg regex)."""
    return (mac or "").replace(":", "").replace("-", "").lower()


def gv_key(mac: str) -> str:
    """Canonical prefixed association key, e.g. 'govee:2d3acc323233095a'."""
    return "govee:" + gv_slug(mac)


def _known_govee() -> dict:
    return config.get("known_devices", {}).get("govee", {})


def gv_mac_for_ip(ip: str):
    """Reverse-lookup a live IP to its stored mac via known_devices (or None)."""
    if not ip:
        return None
    for m, info in _known_govee().items():
        if info.get("ip") == ip:
            return m
    return None


def gv_key_for_ip(ip: str, mac: str = None) -> str:
    """Prefixed key for a device we're addressing by IP. Prefer an explicit mac;
    else reverse-lookup the IP; else fall back to the raw IP (unknown device)."""
    mac = mac or gv_mac_for_ip(ip)
    return gv_key(mac) if mac else f"govee:{ip}"


def gv_slug_for_ip(ip: str, mac: str = None) -> str:
    """Bare slug (no 'govee:' prefix) for a device addressed by IP — for the
    bare-keyed maps (room membership, segment mode/counts)."""
    mac = mac or gv_mac_for_ip(ip)
    return gv_slug(mac) if mac else ip


def gv_ip_for_slug(slug: str):
    """Current IP for a stored device slug (room membership / segment config).
    Resolves via known_devices; a slug that is itself an IP (legacy/unknown)
    resolves to itself. Returns None when unresolvable (device never seen)."""
    if not slug:
        return None
    for m, info in _known_govee().items():
        if gv_slug(m) == slug:
            return info.get("ip")
    return slug if slug.count(".") == 3 else None


def migrate_govee_to_mac(cfg: dict) -> bool:
    """One-time: re-key every Govee association from IP to the stable mac slug.

    Guarded by `schema_version` so it runs exactly once. Resolves each IP via
    known_devices.govee (mac→last-seen-IP); associations whose IP can't be
    resolved (device offline / IP changed at migration time) are dropped and
    logged — so power on all Govee lights + rescan before deploying. Returns True
    if it migrated (caller persists)."""
    if cfg.get("schema_version", 1) >= 2:
        return False

    known = cfg.get("known_devices", {}).get("govee", {})
    ip_to_slug = {info.get("ip"): gv_slug(m) for m, info in known.items() if info.get("ip")}
    dropped = set()

    # Safety: if we have no IP→mac map at all but the config clearly holds IP-keyed
    # Govee associations, migrating now would drop ALL of them. Defer (don't set
    # schema_version) so a later boot — after a scan repopulates known_devices —
    # migrates for real, instead of wiping the user's rooms/nicknames.
    has_assoc = any(r.get("govee_devices") for r in cfg.get("rooms", {}).values()) or \
        any(str(k).startswith("govee:") for k in cfg.get("nicknames", {}))
    if not ip_to_slug and has_assoc:
        log.warning("Govee MAC migration deferred: known_devices is empty but IP-keyed "
                    "associations exist. Run a Govee scan, then restart to migrate.")
        return False

    def slug_for_ip(ip):
        s = ip_to_slug.get(ip)
        if not s:
            dropped.add(ip)
        return s

    def rekey_prefixed(d):
        """Re-key a { 'govee:<ip>'|'hue:<id>': v } dict to mac slugs."""
        if not isinstance(d, dict):
            return d
        out = {}
        for k, v in d.items():
            if k.startswith("govee:"):
                s = slug_for_ip(k[len("govee:"):])
                if s:
                    out["govee:" + s] = v
            else:
                out[k] = v  # hue: keys untouched
        return out

    def rekey_member(k):
        if not isinstance(k, str) or not k.startswith("govee:"):
            return k
        s = slug_for_ip(k[len("govee:"):])
        return "govee:" + s if s else None

    # Back up the pre-migration file (belt-and-suspenders on top of the .bak the
    # atomic save keeps) so a bad migration is fully recoverable.
    try:
        if CONFIG_PATH.exists():
            import shutil
            shutil.copy2(CONFIG_PATH, CONFIG_PATH.parent / (CONFIG_PATH.name + ".pre-mac-migration.bak"))
    except Exception:
        log.exception("Could not write pre-migration backup")

    # 1) Prefixed 'govee:<ip>' dicts
    for key in ("nicknames", "device_state", "segment_state", "ct_correction",
                "ct_rgb", "device_modes", "segment_fill_modes"):
        if key in cfg:
            cfg[key] = rekey_prefixed(cfg[key])

    # 2) Bare-IP lists (room membership)
    for room in cfg.get("rooms", {}).values():
        gd = room.get("govee_devices")
        if isinstance(gd, list):
            room["govee_devices"] = [s for ip in gd for s in (slug_for_ip(ip),) if s]

    # 3) Bare-IP dicts (segment mode / counts / scene addressing)
    for key in ("govee_segment_mode", "govee_segment_counts", "govee_scene_address"):
        d = cfg.get(key)
        if isinstance(d, dict):
            cfg[key] = {s: v for ip, v in d.items() for s in (slug_for_ip(ip),) if s}

    # 4) Room layouts: devices + segments are 'govee:<ip>'/'hue:<id>' keyed
    for layout in cfg.get("room_layouts", {}).values():
        for sub in ("devices", "segments"):
            if sub in layout:
                layout[sub] = rekey_prefixed(layout[sub])

    # 5) Fixtures: members is a list of device keys
    for fx in cfg.get("fixtures", {}).values():
        members = fx.get("members")
        if isinstance(members, list):
            fx["members"] = [m for k in members for m in (rekey_member(k),) if m]

    cfg["schema_version"] = 2
    if dropped:
        log.warning("Govee MAC migration: dropped %d unresolvable IP(s) (offline / "
                    "IP changed): %s", len(dropped), ", ".join(sorted(dropped)))
    log.warning("Govee MAC migration complete (schema_version=2)")
    return True


def migrate_lightshow_segments(cfg: dict) -> bool:
    """One-time: clear a stored `segments: False` from every lightshow (v3.55.0).

    `segments` is a room-level narrowing — False forces every device in the room
    to one flat color — and it has always DEFAULTED to True. But a show carrying
    an explicit False from an earlier experiment made every segmented light
    animate as a single block, which is indistinguishable from the engine being
    broken, and was reported as such. Until v3.54.0 it also genuinely was broken
    on a floor plan, so a False stored before then says nothing about what anyone
    wanted.

    Guarded by the KEY's presence, not its contents, so turning it off again in
    the panel sticks."""
    if cfg.get("lightshow_segments_reset"):
        return False
    cfg["lightshow_segments_reset"] = True
    cleared = [room for room, show in (cfg.get("lightshows") or {}).items()
               if isinstance(show, dict) and show.get("segments") is False]
    for room in cleared:
        cfg["lightshows"][room].pop("segments", None)
    if cleared:
        log.info("Lightshow: cleared a stored 'whole devices only' from %s — "
                 "segmented lights animate per segment again", ", ".join(cleared))
    return True


def migrate_lightshow_whole(cfg: dict) -> bool:
    """One-time: a show set to "Hold still" for segmented lights becomes "One
    color each" (v3.62.0). Asked for plainly: "Govee lights with segments are set
    to one color per light, and that color matches the light show's colors." Hold
    was the default until now, so a stored "hold" mostly records the old default
    rather than a choice. Guarded by the marker KEY, so choosing Hold again in the
    panel afterwards sticks."""
    if cfg.get("lightshow_segmented_whole"):
        return False
    cfg["lightshow_segmented_whole"] = True
    moved = [room for room, show in (cfg.get("lightshows") or {}).items()
             if isinstance(show, dict) and show.get("segmented") == "hold"]
    for room in moved:
        cfg["lightshows"][room]["segmented"] = "whole"
    if moved:
        log.info("Lightshow: segmented lights now join as one color each in %s",
                 ", ".join(moved))
    return True


def migrate_scene_address(cfg: dict) -> bool:
    """One-time: turn the old ROOM-level "address segmented devices individually /
    as a unit" scene setting into the per-device `govee_scene_address` map.

    Before v3.18.0 the choice was one switch per room, stored in
    `room_color_state[room].address_segments`, and only the browser could read it —
    which is why a scheduled palette and a hand-applied one disagreed about the
    same device. Now it's per device and shared with the backend.

    Only rooms that opted OUT ("unit") need a record: absent means "segments",
    which is what "individual" (the default) meant. Guarded by the key's presence,
    not its contents, so a legitimately empty result doesn't re-migrate forever."""
    if "govee_scene_address" in cfg:
        return False

    mapping = {}
    for room_name, state in (cfg.get("room_color_state") or {}).items():
        if (state or {}).get("address_segments") != "unit":
            continue
        room = (cfg.get("rooms") or {}).get(room_name) or {}
        for slug in room.get("govee_devices", []):
            mapping[slug] = "whole"

    cfg["govee_scene_address"] = mapping
    if mapping:
        log.warning("Scene addressing migrated: %d device(s) kept on whole-device "
                    "(from a room set to 'address as a unit')", len(mapping))
    return True


config = load_config()
if migrate_govee_to_mac(config):
    save_config(config)
if migrate_scene_address(config):
    save_config(config)
if migrate_lightshow_segments(config):
    save_config(config)
if migrate_lightshow_whole(config):
    save_config(config)


# ─── Debounced config persistence ─────────────────────────────────────────────
# Device/room state can be written on every brightness drag or palette apply.
# Writing config.json synchronously on each would hammer the Pi's SD card, so
# coalesce rapid mutations into one disk write ~2s after the last change.

_SAVE_DEBOUNCE_S = 2.0
_save_handle: "asyncio.TimerHandle | None" = None
_save_pending = False


def _flush_save():
    global _save_handle, _save_pending
    _save_handle = None
    _save_pending = False
    try:
        save_config(config)
    except Exception:
        log.exception("Debounced config save failed")


def schedule_save():
    """Persist config soon, coalescing bursts. Falls back to an immediate
    synchronous save when no event loop is running (e.g. at import time)."""
    global _save_handle, _save_pending
    _save_pending = True
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        _flush_save()
        return
    if _save_handle is not None:
        _save_handle.cancel()
    _save_handle = loop.call_later(_SAVE_DEBOUNCE_S, _flush_save)


def flush_save_now():
    """Force any pending debounced save to disk immediately (shutdown hook)."""
    global _save_handle
    if _save_handle is not None:
        _save_handle.cancel()
        _save_handle = None
    if _save_pending:
        _flush_save()


# How much delivery history to keep. Repairs are supposed to be RARE, so this is
# sized to cover a fortnight of them and still stay small on an SD card; a mesh
# that is genuinely struggling hits the count cap first, which is itself the signal.
REPAIR_LOG_MAX = 400
REPAIR_LOG_DAYS = 14


def record_repair(key: str, label: str, kind: str):
    """Note that one command had to be re-sent, or couldn't be.

    A dropped Zigbee command used to leave no trace anywhere — the bridge returns
    200, the light stays wrong, and nothing in the app disagrees. The verify passes
    now catch these, but they only said so in the log, which means noticing drift
    required someone to go and read journalctl. This is the same information kept
    where it can be looked at.

    Best-effort by construction: a diagnostic that can break a light command is
    worse than no diagnostic."""
    from datetime import datetime, timedelta
    try:
        log_ = config.setdefault("repair_log", [])
        log_.append({"at": _now_iso(), "key": key, "label": label, "kind": kind})
        cutoff = (datetime.now().astimezone() - timedelta(days=REPAIR_LOG_DAYS))
        kept = []
        for e in log_[-REPAIR_LOG_MAX:]:
            try:
                if datetime.fromisoformat(e["at"]) >= cutoff:
                    kept.append(e)
            except (ValueError, TypeError, KeyError):
                continue
        config["repair_log"] = kept
        schedule_save()      # debounced; a burst of repairs costs one write
    except Exception:
        log.exception("Could not record a repair (continuing)")


# Dropouts (v3.68.0): how long each Hue light stays lost from the bridge, which the
# repair log can't say: it only sees a light when a command is sent to it. The
# Driveway sat unreachable through a whole evening and the only trace was re-sends
# at the moment someone applied a look. Kept long enough to compare weeks.
HUE_DROPOUT_DAYS = 60
HUE_DROPOUT_MAX = 300
# A light that comes back and is lost again within this long is ONE dropout. The
# bridge's `reachable` flag flaps on a marginal link (13 reads in 20, once), and
# each flap as its own entry would bury the real ones.
HUE_DROPOUT_MERGE_S = 180


def _track_hue_dropouts(states: dict, now=None) -> bool:
    """Open or close a dropout for each room light from one bridge read
    ({light id: state}, as _hue_states_by_id returns). Returns True if anything
    changed. An empty read records nothing: a bridge that can't be read is not
    every light in the house being lost. A light missing from the read entirely
    is a phantom (re-paired, removed), not a dropout, and is left alone."""
    from datetime import datetime, timedelta, timezone
    if not states:
        return False
    now = now or datetime.now(timezone.utc)
    stamp = now.isoformat(timespec="seconds")
    log_ = config.setdefault("hue_dropouts", [])
    claimed = {f"hue:{i}" for room in (config.get("rooms", {}) or {}).values()
               for i in room.get("hue_light_ids", [])}
    open_ = {e["key"]: e for e in log_ if e.get("end") is None}
    changed = False
    for key in sorted(claimed):
        st = states.get(key[4:])
        if st is None:
            continue
        down = st.get("reachable") is False
        if down and key not in open_:
            label = _device_label(key, st.get("name") or key)
            last = next((e for e in reversed(log_) if e["key"] == key), None)
            try:
                recent = last is not None and \
                    (now - datetime.fromisoformat(last["end"])).total_seconds() <= HUE_DROPOUT_MERGE_S
            except (ValueError, TypeError, KeyError):
                recent = False
            if recent:
                last["end"] = None
                last["blips"] = int(last.get("blips") or 0) + 1
            else:
                log_.append({"key": key, "label": label, "start": stamp, "end": None, "blips": 0})
                log.info("Hue bridge lost %s (%s)", label, key)
            changed = True
        elif not down and key in open_:
            open_[key]["end"] = stamp
            log.info("Hue bridge has %s (%s) back", open_[key].get("label"), key)
            changed = True
    for key, e in open_.items():
        if key not in claimed:          # moved out of every room while lost
            e["end"] = stamp
            changed = True
    if changed:
        cutoff = now - timedelta(days=HUE_DROPOUT_DAYS)
        kept = []
        for e in log_:
            try:
                if e.get("end") is None or datetime.fromisoformat(e["end"]) >= cutoff:
                    kept.append(e)
            except (ValueError, TypeError):
                continue
        config["hue_dropouts"] = kept[-HUE_DROPOUT_MAX:]
    return changed


def pending_brightness(key: str) -> Optional[int]:
    """A level the user set while this device was OFF, waiting for its next on."""
    try:
        v = (config.get("pending_brightness") or {}).get(key)
        return int(v) if v is not None else None
    except (TypeError, ValueError):
        return None


def set_pending_brightness(key: str, pct: Optional[int], applied: bool = False):
    """Remember (or clear) a level for the next power-on.

    Cleared whenever a real brightness reaches the device, so it can never
    resurrect an old level after a scene or a preset has set a new one.
    `applied` says the level is being sent with a power-on right now.

    Every change is logged (v3.68.9): rooms were reported coming on at 75%,
    which is what an OFF room's slider shows, and a brush of that slider saves
    a level silently. The log is how to tell whether that's where it came from."""
    store = config.setdefault("pending_brightness", {})
    if pct is None:
        old = store.pop(key, None)
        if old is None:
            return
        if applied:
            log.info("Saved level: %s turned on at its saved %s%%", key, old)
        else:
            log.info("Saved level: %s's %s%% dropped, a newer level reached it", key, old)
    else:
        if store.get(key) == int(pct):
            return
        store[key] = int(pct)
        log.info("Saved level: %s will come on at %d%% (set while it was off)", key, int(pct))
    schedule_save()


def record_govee_state(ip: str, mac: str = None, **fields):
    """Record the last state set on a Govee device via LightEmUp so a second
    browser can render accurate status. Display-only — never issues commands.
    A whole-device color clears any prior color_temp_kelvin and vice-versa.
    Keyed by the stable mac slug (resolved from the IP when not passed)."""
    store = config.setdefault("device_state", {})
    key = gv_key_for_ip(ip, mac)
    entry = store.get(key, {})
    # A color, a white or a level WAKES a Govee light, so record it as on (v3.65.0).
    # Only an explicit `on` used to be recorded, and a scene's base seed sends color
    # + level with no `on` — so a light turned on that way stayed recorded as OFF,
    # and every page load painted it off until the live scan corrected it.
    if fields.get("on") is None and (
            fields.get("r") is not None or fields.get("color_temp_kelvin") is not None
            or (fields.get("brightness") or 0) > 0):
        fields["on"] = True
    if fields.get("r") is not None:
        entry.pop("color_temp_kelvin", None)
    if fields.get("color_temp_kelvin") is not None:
        for k in ("r", "g", "b"):
            entry.pop(k, None)
    for k, v in fields.items():
        if v is not None:
            entry[k] = v
    entry["updated_at"] = _now_iso()
    store[key] = entry
    schedule_save()
    publish_event("govee", key=key)


# ─── Color calibration for Govee lights next to Hue (v3.69.0) ───────────────
# Hue color bulbs are weak in green, blue and violet; a Govee light runs its
# LEDs at full output in every color. So in a blue look the Hex Lights, seen up
# close, outshone the rest of the Living Room at the same level. Measured by eye
# with tools/hex_calibration.py (2026-11-10): the Hex's level as a share of the
# room's that looked right, by hue —
#               room 75%   room 10%
#   red/orange    100%       100%     (no gap at any level)
#   yellow         61%       100%
#   green          33%        50%
#   blue           25%        30%
#   indigo/violet  15%        30%
# and no gap at all at a room level of 2%. Mixed looks (orange + blue hexagons)
# can't be fixed by the light's one level, so the calibration goes into each COLOR as
# it's sent: the three send functions below are wrapped, which covers every path
# in this file (light card, room color, schedules, scenes, segments, light
# shows, Ask, power recovery). device_state and segment_state keep the color
# that was ASKED for, so the page, "Now showing" and the verify are unaffected.
_CAL_HUES = [  # (hue°, share at room 75%, share at room 10%)
    (0, 1.0, 1.0), (30, 1.0, 1.0), (60, 0.61, 1.0), (120, 0.33, 0.50),
    (240, 0.25, 0.30), (260, 0.15, 0.30), (280, 0.15, 0.30), (360, 1.0, 1.0)]
# How a level share becomes a color multiplier: share ** (1 / _CAL_GAMMA). 2.2 is
# the curve _scale_colors uses for the Hex's own dimming (blue at 75% → 136/255).
# NOT measured for this: lower it toward 1.0 for a stronger cut (1.0 sends that
# blue at 64/255), raise it for a gentler one.
_CAL_GAMMA = 2.2


def _color_cal_share(rgb, level) -> float:
    """The level share (0–1] this color should have, from the table above:
    interpolated by hue, then by the light's level, then weighted by saturation
    (white is never toned down; a pastel only partly)."""
    r, g, b = (max(0, min(255, int(c))) for c in rgb)
    mx, mn = max(r, g, b), min(r, g, b)
    if mx == 0 or mx == mn or (level is not None and level <= 2):
        return 1.0
    sat = (mx - mn) / mx
    d = mx - mn
    if mx == r:
        hue = (60 * (g - b) / d) % 360
    elif mx == g:
        hue = 60 * (b - r) / d + 120
    else:
        hue = 60 * (r - g) / d + 240
    for (h0, hi0, lo0), (h1, hi1, lo1) in zip(_CAL_HUES, _CAL_HUES[1:]):
        if h0 <= hue <= h1:
            t = (hue - h0) / (h1 - h0)
            at75, at10 = hi0 + (hi1 - hi0) * t, lo0 + (lo1 - lo0) * t
            break
    lv = 75 if level is None else max(10, min(75, level))
    share = at10 + (at75 - at10) * (lv - 10) / 65
    return 1 - sat * (1 - share)


def _color_calibrate(key: str, rgb):
    """The color to SEND a light: toned down when the light is color-calibrated, else
    unchanged. The share is a share of LEVEL; sent as a color it goes through the
    same perceptual curve as _scale_colors (a Govee level of p looks like color
    values × p^(1/2.2)). The light's level is the last one recorded, so a color
    sent with a new level is toned down for the previous one — it only matters for
    yellow and green, whose share depends on the level."""
    if not _color_calibrated(key):
        return tuple(rgb)
    level = _cal_level(key)
    _cal_toned_at[key] = level
    f = _color_cal_share(rgb, level) ** (1 / _CAL_GAMMA)
    return tuple(round(c * f) for c in rgb)


def _color_calibrated(key: str) -> bool:
    return bool((config.get("govee_color_calibrated") or {}).get(key.split(":", 1)[-1]))


def _cal_level(key: str):
    """The light's level now: the last one SENT (a segmented light's dimmer
    records none in device_state), else the recorded one."""
    ip = gv_ip_for_slug(key.split(":", 1)[-1])
    sent = govee_level_sent(ip) if ip else None
    if sent:
        return sent[0]
    return (config.get("device_state", {}).get(key) or {}).get("brightness")


# ─── Re-toning after a level change (v3.70.2) ───────────────────────────────
# How far a color is toned down depends on the level (yellow 61% at a bright
# room, none at 10%; nothing at all at 2%). A level change alone sends no color,
# so a look applied at 80% and dragged down to 10% kept its 80% toning: blues
# and greens on the Hex ended up dimmer than the Hue lights. So once a calibrated
# light's level has been still for CAL_RETONE_SETTLE_S, its current colors are
# sent again toned for the new level — only when that changes some color by
# CAL_RETONE_MIN or more (80% → 50% doesn't; 80% → 10% or 2% does), never
# mid-drag, and not while a scene, storm or light show is painting it (those
# send their own colors through the same wrappers). Segmented lights go as a
# scoped scene apply, so the cloud pacing and the card's progress come with it.
CAL_RETONE_SETTLE_S = 2.0
CAL_RETONE_MIN = 0.05
_cal_toned_at: dict = {}      # device key → the level its last colors were toned for
_cal_retone_tasks: dict = {}  # device key → pending re-tone


def _cal_retone_soon(ip):
    key = gv_key_for_ip(ip)
    if not _color_calibrated(key) or key not in _cal_toned_at:
        return
    old = _cal_retone_tasks.get(key)
    if old and not old.done():
        old.cancel()
    _cal_retone_tasks[key] = asyncio.create_task(_cal_retone(key))


def _cal_room_of(slug: str):
    for name, room in (config.get("rooms") or {}).items():
        if slug in room.get("govee_devices", []):
            return name
    return None


async def _cal_retone(key: str):
    slug = key.split(":", 1)[-1]
    try:
        await asyncio.sleep(CAL_RETONE_SETTLE_S)
        room = _cal_room_of(slug)
        for _ in range(60):                     # wait out an apply that's painting
            show = _lightshow_tasks.get(room) if room else None
            if (show and not show.done()) or (room and scene_manager.active_scenes.get(room)):
                return                          # it repaints its own colors
            if not any(t and not t.done() for t in _scene_tasks.values()):
                break
            await asyncio.sleep(CAL_RETONE_SETTLE_S)
        else:
            return
        ip = gv_ip_for_slug(slug)
        ds = config.get("device_state", {}).get(key) or {}
        if not ip or ds.get("on") is False or not _color_calibrated(key):
            return
        old, new = _cal_toned_at.get(key), _cal_level(key)
        entry = segment_state.get(ip)
        seg_colors = (entry or {}).get("colors") or {}
        if seg_colors:
            colors = set(tuple(c[:3]) for c in seg_colors.values())
        elif all(ds.get(c) is not None for c in "rgb"):
            colors = {(ds["r"], ds["g"], ds["b"])}
        else:
            return
        f = lambda c, lv: _color_cal_share(c, lv) ** (1 / _CAL_GAMMA)
        if not any(abs(f(c, new) / f(c, old) - 1) >= CAL_RETONE_MIN for c in colors):
            return
        label = _device_label(key, slug)
        log.info("Calibrated colors: %s re-toned for %s%% (they were toned for %s%%)",
                 label, new, old)
        if not seg_colors:
            await govee_lan_color(ip, *next(iter(colors)))
            return
        dev = next((d for d in _lightshow_segmented_devices(room) if d["key"] == key), None) if room else None
        if not dev or dev["protocol"] != "cloud_v2":
            return
        by_color: dict = {}
        for i in sorted(seg_colors):
            by_color.setdefault(tuple(seg_colors[i][:3]), []).append(int(i))
        await scene_room_apply(SceneApplyRequest(
            room=room, scope=key, label="Calibrated colors for the new level",
            cloud=[SceneCloudDevice(
                ip=ip, sku=dev["sku"], device_mac=dev["mac"], label=dev["label"],
                unit="panel" if dev["sku"] == "H6061" else "segment",
                groups=[SceneCloudGroup(segments=idx, r=c[0], g=c[1], b=c[2])
                        for c, idx in by_color.items()])]))
    except asyncio.CancelledError:
        pass
    except Exception as e:
        log.warning("Calibrated colors: re-toning %s failed: %s", key, e)


_raw_lan_color = govee_lan_color
_raw_v2_segment_color = govee_v2_segment_color
_raw_v2_segments_color = govee_v2_segments_color


async def govee_lan_color(ip, r, g, b):
    return await _raw_lan_color(ip, *_color_calibrate(gv_key_for_ip(ip), (r, g, b)))


async def govee_v2_segment_color(api_key, sku, device_mac, segment_idx, r, g, b):
    return await _raw_v2_segment_color(api_key, sku, device_mac, segment_idx,
                                       *_color_calibrate(gv_key(device_mac), (r, g, b)))


async def govee_v2_segments_color(api_key, sku, device_mac, segments, r, g, b):
    return await _raw_v2_segments_color(api_key, sku, device_mac, segments,
                                        *_color_calibrate(gv_key(device_mac), (r, g, b)))


# Every level change in this file goes through here too, so a calibrated light's
# colors can follow it (see "Re-toning after a level change" above).
_raw_lan_brightness = govee_lan_brightness


async def govee_lan_brightness(ip, brightness):
    res = await _raw_lan_brightness(ip, brightness)
    _cal_retone_soon(ip)
    return res


def record_hue_state(light_id: str, state: dict):
    """Mirror the last state we sent a Hue light into device_state under
    'hue:<id>', so power-recovery can replay it. Stores the Hue-native fields we
    sent (on/bri/xy/ct/hue/sat). Color (xy/hue/sat) and CT are mutually
    exclusive — a new color clears a prior ct and vice-versa. Display-only for
    the browser (Hue lights render from live bridge state); this exists purely so
    a fresh boot can restore the last intended state."""
    store = config.setdefault("device_state", {})
    key = f"hue:{light_id}"
    entry = store.get(key, {})
    if any(k in state for k in ("xy", "hue", "sat")):
        entry.pop("ct", None)
    if "ct" in state:
        for k in ("xy", "hue", "sat"):
            entry.pop(k, None)
    for k in ("on", "bri", "xy", "ct", "hue", "sat"):
        if state.get(k) is not None:
            entry[k] = state[k]
    entry["updated_at"] = _now_iso()
    store[key] = entry
    schedule_save()


def persist_segments():
    """Mirror the in-memory segment_state into config for restart durability.
    snapshot() is keyed by bare IP; config uses the "govee:<ip>" key form."""
    snap = segment_state.snapshot()
    config["segment_state"] = {gv_key_for_ip(ip): e for ip, e in snap.items()}
    schedule_save()
    publish_event("segments")


def _now_iso() -> str:
    from datetime import datetime, timezone
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def correct_kelvin(ip: str, kelvin: int) -> int:
    """Map a requested Kelvin to this device's calibrated output Kelvin.

    Govee LAN devices render the same Kelvin bluer than Hue; the calibration
    panel records {in, out} sample points (out is warmer/lower). We interpolate
    piecewise-linearly in mired space (1e6/K) — the same perceptual spacing the
    palette generator uses — and clamp outside the sampled range. Identity when
    the device has no calibration."""
    pts = config.get("ct_correction", {}).get(gv_key_for_ip(ip))
    if not pts or kelvin is None:
        return kelvin
    samples = sorted(
        ({"m_in": 1e6 / p["in"], "m_out": 1e6 / p["out"]} for p in pts if p.get("in") and p.get("out")),
        key=lambda s: s["m_in"],
    )
    if not samples:
        return kelvin
    m = 1e6 / kelvin
    if m <= samples[0]["m_in"]:
        return int(round(1e6 / samples[0]["m_out"]))
    if m >= samples[-1]["m_in"]:
        return int(round(1e6 / samples[-1]["m_out"]))
    for a, b in zip(samples, samples[1:]):
        if a["m_in"] <= m <= b["m_in"]:
            span = b["m_in"] - a["m_in"]
            f = 0 if span == 0 else (m - a["m_in"]) / span
            m_out = a["m_out"] + (b["m_out"] - a["m_out"]) * f
            return int(round(1e6 / m_out))
    return kelvin


def kelvin_to_rgb(kelvin: int):
    """Kelvin → approximate RGB (Tanner Helland). Mirror of utils.js kelvinToRGB
    so the device shows the same warm tint the UI previews."""
    t = max(1000, min(40000, kelvin)) / 100.0
    if t <= 66:
        r = 255.0
        g = 99.4708025861 * math.log(t) - 161.1195681661
        b = 0.0 if t <= 19 else 138.5177312231 * math.log(t - 10) - 305.0447927307
    else:
        r = 329.698727446 * ((t - 60) ** -0.1332047592)
        g = 288.1221695283 * ((t - 60) ** -0.0755148492)
        b = 255.0
    clamp = lambda v: max(0, min(255, int(round(v))))
    return clamp(r), clamp(g), clamp(b)


def ct_rgb_color(ip: str, kelvin):
    """If this device has an RGB-space white calibration, return the RGB tuple to
    send for a requested Kelvin (interpolated effective-K, then kelvin_to_rgb).
    Returns None when the device has no ct_rgb calibration — caller falls back to
    the native CT path. Same mired-space interpolation as correct_kelvin."""
    pts = config.get("ct_rgb", {}).get(gv_key_for_ip(ip))
    if not pts or kelvin is None:
        return None
    samples = sorted(
        ({"m_in": 1e6 / p["in"], "m_out": 1e6 / p["out"]} for p in pts if p.get("in") and p.get("out")),
        key=lambda s: s["m_in"],
    )
    if not samples:
        return None
    m = 1e6 / kelvin
    if m <= samples[0]["m_in"]:
        eff = 1e6 / samples[0]["m_out"]
    elif m >= samples[-1]["m_in"]:
        eff = 1e6 / samples[-1]["m_out"]
    else:
        eff = None
        for a, b in zip(samples, samples[1:]):
            if a["m_in"] <= m <= b["m_in"]:
                span = b["m_in"] - a["m_in"]
                f = 0 if span == 0 else (m - a["m_in"]) / span
                m_out = a["m_out"] + (b["m_out"] - a["m_out"]) * f
                eff = 1e6 / m_out
                break
        if eff is None:
            return None
    return kelvin_to_rgb(int(round(eff)))


# ─── Live-sync event bus ──────────────────────────────────────────────────────
# A global pub/sub so every open session stays in sync. Mutating endpoints
# publish a lightweight "what changed" signal; each client's EventSource (see
# /api/events) reacts by re-fetching the affected slice. We send the change
# kind plus the originating client id so a client can ignore its own echoes.

from contextvars import ContextVar

_event_subscribers: "list[asyncio.Queue]" = []
# Per-request client id (from the X-Client-Id header), so an event carries the
# id of the session that caused it and that session can ignore its own echo.
_current_client_id: ContextVar[str] = ContextVar("client_id", default="")
# Set inside a background scene-apply task to suppress the per-call device
# events it would otherwise emit on every step (one refresh is sent at the end).
# scene_apply progress events are exempt by type. Per-task ContextVar, so it
# never affects normal concurrent requests.
_suppress_publish: ContextVar[bool] = ContextVar("suppress_publish", default=False)

# Set by bulk paths that drive control_hue_light in a loop AND register their own
# verify batch at the end. Without it, a staggered scene apply would register each
# light as it goes and trigger a read-back every settle window for the whole run;
# the batch at the end covers them all in one. Per-task, so single-light requests
# from the UI are unaffected and still self-verify.
_in_bulk_hue: ContextVar[bool] = ContextVar("in_bulk_hue", default=False)


def publish_event(event_type: str, **fields):
    """Broadcast a change signal to all connected sessions. Best-effort:
    a full subscriber queue is skipped rather than blocking the request."""
    if _suppress_publish.get() and event_type not in ("scene_apply", "lightshow"):
        return
    evt = {"type": event_type, "source": _current_client_id.get(), **fields}
    for q in list(_event_subscribers):
        try:
            q.put_nowait(evt)
        except asyncio.QueueFull:
            pass


# ─── Logging ────────────────────────────────────────────────────────────────
# Hourly rotating log file kept for 48 hours. Console output is preserved so
# `journalctl -u lightemup` still works under systemd. /api/logs serves the
# concatenated tail of these files to the web UI.

LOG_DIR = Path(__file__).parent / "logs"
LOG_DIR.mkdir(exist_ok=True)
LOG_FILE = LOG_DIR / "server.log"

_log_formatter = logging.Formatter(
    "%(asctime)s %(levelname)-7s %(name)s %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)
_root_logger = logging.getLogger()
_root_logger.setLevel(logging.INFO)
if not any(isinstance(h, TimedRotatingFileHandler) for h in _root_logger.handlers):
    _fh = TimedRotatingFileHandler(LOG_FILE, when="H", interval=1, backupCount=48, encoding="utf-8")
    _fh.setFormatter(_log_formatter)
    _root_logger.addHandler(_fh)
if not any(isinstance(h, logging.StreamHandler) and not isinstance(h, TimedRotatingFileHandler)
           for h in _root_logger.handlers):
    _ch = logging.StreamHandler()
    _ch.setFormatter(_log_formatter)
    _root_logger.addHandler(_ch)
# httpx logs every request URL at INFO, and a Hue v1 URL carries the bridge's
# username, a credential (v3.68.5). Hide it in every line, and drop the plain
# reads (GET): they're the once-a-minute dropout check and the verifies, pure
# noise. Writes (PUT) stay: "PUT .../lights/28/state" is the record of what was
# actually sent, and it's how a missed command gets traced afterwards.
class _HttpxLogFilter(logging.Filter):
    import re as _re
    _user = _re.compile(r"(/api/)[A-Za-z0-9_-]{20,}")

    def filter(self, record):
        try:
            msg = record.getMessage()
        except Exception:
            return True
        if '"GET http' in msg or "Request: GET " in msg:
            return False
        record.msg, record.args = self._user.sub(r"\1<user>", msg), None
        return True


logging.getLogger("httpx").addFilter(_HttpxLogFilter())

log = logging.getLogger("lightemup.main")


# ─── Power-recovery (graceful handling of a power outage → boot) ──────────────
# A sudden power loss + restore reboots the Pi, the Hue bridge, and the Govee
# devices together. The lights come back to their *hardware/bridge* default —
# often full-on — which at 3am lights the whole house. So on a genuine fresh
# boot we either replay the last-known lighting (daytime) or force everything
# off (overnight), per the user's power_recovery settings.
#
# CRITICAL: only act on an actual boot. A normal deploy / service restart (the
# machine has been up for hours) must NOT touch the lights — otherwise deploying
# at night would kill lights that are intentionally on. /proc/uptime is the
# discriminator: a power event restarts the service within minutes of boot; a
# deploy restart happens long after. On non-Linux dev boxes /proc/uptime is
# absent, so recovery simply never fires there.

FRESH_BOOT_MAX_UPTIME_S = 600   # service up within 10 min of boot ⇒ treat as power event
RECOVERY_SETTLE_S = 45          # wait for the bridge + Govee to rejoin the LAN first
# Clean-shutdown marker: written when the lifespan shutdown hook runs (a planned
# reboot / `systemctl restart` sends SIGTERM, so it runs) and consumed on the next
# startup. Present at boot ⇒ we were stopped cleanly (planned reboot — always
# resume, even overnight). Absent ⇒ the process was killed without a clean stop
# (a power outage), so the overnight "stay off" guard applies. This is how a
# planned nightly reboot differs from a 3am outage.
SHUTDOWN_MARKER = CONFIG_PATH.parent / ".clean_shutdown"


def _system_uptime_s():
    """Seconds since the machine booted, or None if unknowable (non-Linux)."""
    try:
        with open("/proc/uptime") as f:
            return float(f.read().split()[0])
    except Exception:
        return None


def _parse_hhmm(s, default_h=-1, default_m=-1):
    """Parse 'HH:MM' → (hour, minute); returns the defaults on any bad input."""
    try:
        h, m = str(s).split(":")
        return int(h) % 24, int(m) % 60
    except Exception:
        return default_h, default_m


def _in_night_window(now, start_s, end_s):
    """Is local time `now` inside the [start, end) overnight window? The window
    wraps past midnight (e.g. 22:00→07:00). Equal start==end ⇒ never night."""
    sh, sm = _parse_hhmm(start_s, 22, 0)
    eh, em = _parse_hhmm(end_s, 7, 0)
    cur = now.hour * 60 + now.minute
    a, b = sh * 60 + sm, eh * 60 + em
    if a == b:
        return False
    if a < b:
        return a <= cur < b
    return cur >= a or cur < b   # wraps midnight


async def _recovery_all_off():
    """Overnight recovery: force every Hue light and known Govee device off."""
    ip = config.get("hue_bridge_ip")
    username = config.get("hue_username")
    hue_n = govee_n = 0
    if ip and username:
        try:
            lights = await get_hue_lights(ip, username)
        except Exception:
            lights = []
        for light in lights:
            try:
                await set_hue_light_state(ip, username, str(light["id"]), {"on": False})
                record_hue_state(str(light["id"]), {"on": False})
                hue_n += 1
            except Exception:
                pass
    for mac, info in list(_known_govee().items()):
        dip = info.get("ip")
        if not dip:
            continue
        try:
            await govee_lan_turn(dip, False)
            record_govee_state(dip, mac=mac, on=False)
            govee_n += 1
        except Exception:
            pass
    log.info("Power recovery: forced OFF %d Hue + %d Govee", hue_n, govee_n)


async def _recovery_resume():
    """Daytime recovery: replay the last state we set on each device."""
    ds = config.get("device_state", {})
    ip = config.get("hue_bridge_ip")
    username = config.get("hue_username")
    hue_n = govee_n = 0
    for key, st in list(ds.items()):
        if key.startswith("hue:") and ip and username:
            replay = {k: st[k] for k in ("on", "bri", "xy", "ct", "hue", "sat") if k in st}
            if not replay:
                continue
            try:
                await set_hue_light_state(ip, username, key[len("hue:"):], replay)
                hue_n += 1
            except Exception:
                pass
        elif key.startswith("govee:"):
            dip = gv_ip_for_slug(key[len("govee:"):])
            if not dip:
                continue
            # Default to OFF when the on-state was never recorded — after an outage
            # a Govee device powers back on at its hardware default, so an unknown
            # state must NOT be treated as "turn it on".
            on = st.get("on", False)
            try:
                await govee_lan_turn(dip, bool(on))
                if on:
                    if st.get("brightness") is not None:
                        await govee_lan_brightness(dip, st["brightness"])
                    if st.get("r") is not None and st.get("g") is not None and st.get("b") is not None:
                        await govee_lan_color(dip, st["r"], st["g"], st["b"])
                    elif st.get("color_temp_kelvin") is not None:
                        await govee_lan_color_temp(dip, st["color_temp_kelvin"])
                govee_n += 1
            except Exception:
                pass
    log.info("Power recovery: resumed %d Hue + %d Govee", hue_n, govee_n)


async def _apply_power_recovery(clean_shutdown: bool):
    """One-shot background task, launched only on a fresh boot. Decides whether the
    lights actually lost power, and if so resumes or forces-off per settings.

    KEY INSIGHT: the Pi does NOT power the Hue/Govee lights — they run on their own
    wall power. So a plain Pi reboot (`sudo reboot`, `systemctl`, a deploy) leaves
    the lights untouched; they keep their real state across the reboot and there is
    NOTHING to recover. Actively driving them would be wrong (it would turn ON lights
    that were off — the v3.4.4 bug). The ONLY event that actually de-powers the
    lights is a house/circuit outage — and that also kills the Pi *without* a clean
    shutdown, so the clean-shutdown marker is absent.

    Therefore: `clean_shutdown` True ⇒ planned reboot ⇒ do NOTHING (leave the lights
    exactly as they were — this is the truest "resume", and never wakes the house).
    Only an *unclean* boot (real outage) applies the policy: resume the last-known
    lighting during the day, or force everything off overnight. Lightning storms are
    never resumed (the scene engine bypasses device_state)."""
    from datetime import datetime
    settings = config.get("power_recovery", {})
    mode = settings.get("mode", "resume_unless_night")
    if mode == "off":
        log.info("Power recovery: disabled (mode=off) — leaving lights as-is")
        return
    if clean_shutdown:
        log.info("Power recovery: clean shutdown (planned reboot) — the lights kept "
                 "their state through the reboot (the Pi doesn't power them), so "
                 "there's nothing to recover; leaving them untouched")
        return

    # Only a genuine power outage (unclean boot) reaches here.
    await asyncio.sleep(RECOVERY_SETTLE_S)

    now = datetime.now()   # Pi runs in the user's local timezone
    night = _in_night_window(now, settings.get("night_start", "22:00"),
                             settings.get("night_end", "07:00"))
    stay_off = (mode == "resume_unless_night") and night
    log.info("Power recovery: OUTAGE detected — mode=%s local=%s night=%s → %s", mode,
             now.strftime("%H:%M"), night, "ALL OFF" if stay_off else "RESUME")

    # DHCP may have handed out new Govee IPs on reboot — refresh before addressing.
    try:
        await discover_govee()
    except Exception:
        log.exception("Power recovery: Govee refresh failed (continuing anyway)")

    try:
        if stay_off:
            await _recovery_all_off()
        else:
            await _recovery_resume()
    except Exception:
        log.exception("Power recovery: apply failed")


async def _recover_then_release(clean_shutdown: bool):
    """Run power recovery, then release the span catch-up that's waiting on it.
    The `finally` matters: every early return in _apply_power_recovery (mode=off,
    clean shutdown) must still release, or the catch-up sits out its full timeout
    for no reason."""
    try:
        await _apply_power_recovery(clean_shutdown)
    finally:
        if _recovery_done is not None:
            _recovery_done.set()


# ─── Time-based scheduler ──────────────────────────────────────────────────────
# Fire a room "look" at a wall-clock time. The three trigger types (weekly,
# one-off, sunrise/sunset) all resolve to a target HH:MM on a matching day and are
# compared against naive Pi-local time — DST-safe by construction (7am is always
# 7am). Color-scene assignment is browser-only, so a scheduled scene stores a
# fully-resolved room-apply payload and we re-resolve each Govee entry's DHCP IP
# from its stable mac at fire time (mirrors the v3.0 MAC-keying fix). No catch-up:
# a schedule whose minute passed while the Pi was off does NOT retro-fire.

_scheduler_task: "asyncio.Task | None" = None
_scheduler_stop: "asyncio.Event | None" = None
_catchup_task: "asyncio.Task | None" = None
_lightshow_resume_task: "asyncio.Task | None" = None
# Set once power recovery has finished (or immediately, when none is scheduled).
# The span catch-up waits on this so the two can't fight over the same lights —
# see _catch_up_spans for why the schedule deliberately gets the last word.
_recovery_done: "asyncio.Event | None" = None

SPAN_CATCHUP_LOOKBACK_DAYS = 2   # how far back to look for a still-running span
RECOVERY_WAIT_MAX_S = 180        # give up waiting on power recovery after this


def _hhmm_matches(hhmm: str, now) -> bool:
    """Does the given 'HH:MM' equal the minute of `now`?"""
    h, m = _parse_hhmm(hhmm)
    return h >= 0 and now.hour == h and now.minute == m


def _sun_hhmm(event: str, d, lat, lng, offset_min: int = 0):
    """Local wall-clock (hour, minute) of sunrise/sunset on date `d` at lat/lng,
    shifted by `offset_min`. Returns None if astral is missing or inputs are bad.
    astral is imported lazily so the module loads on dev boxes without it."""
    try:
        from astral import LocationInfo
        from astral.sun import sun as _astral_sun
        from datetime import datetime as _dt, timedelta
        tz = _dt.now().astimezone().tzinfo   # the Pi's local zone
        loc = LocationInfo(latitude=float(lat), longitude=float(lng))
        t = _astral_sun(loc.observer, date=d, tzinfo=tz).get(event)
        if t is None:
            return None
        t = t + timedelta(minutes=int(offset_min or 0))
        return t.hour, t.minute
    except Exception:
        log.debug("Scheduler: sun time unavailable", exc_info=True)
        return None


def _schedule_due(sched: dict, now, location: dict = None, sun_resolver=None) -> bool:
    """PURE (unit-testable): is this schedule due in the minute containing `now`?
    Deduped against `last_fired` so it fires at most once per minute-occurrence.
    `now` is naive Pi-local. `sun_resolver(event, date, offset) -> (h, m)|None` is
    injectable for tests; it defaults to astral via _sun_hhmm."""
    if not sched.get("enabled"):
        return False
    trig = sched.get("trigger") or {}
    ttype = trig.get("type")
    if sched.get("last_fired") == now.strftime("%Y-%m-%d %H:%M"):
        return False   # already fired this exact minute-occurrence

    if ttype == "weekly":
        days = trig.get("days") or []
        return now.weekday() in days and _hhmm_matches(trig.get("time"), now)

    if ttype == "oneoff":
        return (trig.get("date") == now.strftime("%Y-%m-%d")
                and _hhmm_matches(trig.get("time"), now))

    if ttype == "sun":
        days = trig.get("days")
        if days and now.weekday() not in days:
            return False
        loc = location or {}
        lat, lng = loc.get("lat"), loc.get("lng")
        if lat is None or lng is None:
            return False
        resolver = sun_resolver or (lambda ev, dt, off: _sun_hhmm(ev, dt, lat, lng, off))
        hm = resolver(trig.get("event", "sunrise"), now.date(), trig.get("offset_min", 0))
        return bool(hm) and now.hour == hm[0] and now.minute == hm[1]

    return False


def _rehome_hue_entries(room: str, hue: list) -> list:
    """Point a stored scene's Hue entries at the room's lights AS THEY ARE NOW
    (v3.67.2). A light_id is stable for the bulb, not for the spot: swap the
    Driveway bulb with the Dining Room Lamp's and rename them in the Hue app, and a
    replay by id paints the Living Room lamp with the Driveway's color and misses
    the Driveway entirely. So each entry goes to the room light that now carries the
    entry's recorded name (`label`, the nickname when the look was set). With no
    such light it keeps its id while that light is still in the room, and is
    dropped once it isn't: a replay never drives a light outside its room."""
    members = [str(i) for i in ((config.get("rooms", {}) or {}).get(room) or {})
               .get("hue_light_ids", [])]
    if not members:
        return hue
    by_name = {}
    for lid in members:
        nm = _device_label(f"hue:{lid}", "")
        if nm:
            by_name.setdefault(nm, []).append(lid)
    kept, taken = [], set()
    for h in hue:
        old = str(h.get("light_id"))
        named = by_name.get(h.get("label") or "") or []
        lid = named[0] if len(named) == 1 else (old if old in members else None)
        if lid is None or lid in taken:
            log.info("Scene replay in %s: %r (light %s) is no longer in the room; skipped",
                     room, h.get("label"), old)
            continue
        if lid != old:
            log.info("Scene replay in %s: %r is light %s now (was %s)",
                     room, h.get("label"), lid, old)
        taken.add(lid)
        kept.append({**h, "light_id": lid})
    return kept


def _freshen_scene_payload(payload: dict):
    """Copy a stored scene room-apply payload with every Govee entry's IP
    re-resolved from its mac (DHCP-robust). Govee entries whose device can't be
    resolved (never seen / gone) are dropped. Hue entries are re-pointed at the
    room's current lights by name (_rehome_hue_entries). Returns None if nothing
    addressable remains."""
    if not payload:
        return None
    import copy
    p = copy.deepcopy(payload)
    if p.get("room") and not p.get("scope"):
        p["hue"] = _rehome_hue_entries(p["room"], p.get("hue") or [])
    for listname, mac_field in (("base_seeds", "mac"), ("govee_whole", "mac"),
                                ("razer", "mac"), ("cloud", "device_mac")):
        kept = []
        for entry in p.get(listname, []) or []:
            mac = entry.get(mac_field)
            if not mac:
                # No device identity (v3.51.5). Falling back to the stored IP would
                # address whatever device DHCP has since given that address, so the
                # entry is dropped like any other that can't be resolved. Plans have
                # carried `mac` since v3.8.0; a scene captured before that needs
                # capturing again.
                log.warning("Scene snapshot: a %s entry for %s has no mac; dropped",
                            listname, entry.get("ip"))
                continue
            ip = gv_ip_for_slug(gv_slug(mac))
            if not ip:
                continue   # unresolved — drop this device
            entry["ip"] = ip
            kept.append(entry)
        p[listname] = kept
    has_any = bool(p.get("hue")) or any(
        p.get(k) for k in ("base_seeds", "govee_whole", "razer", "cloud"))
    return p if has_any else None


def _white_label(kelvin: int) -> str:
    """Name a white temperature the way the room header's shortcuts do, so a
    schedule firing 2700K reads the same as pressing Soft White."""
    if kelvin <= 2800:
        return f"Soft White · {kelvin}K"
    if kelvin >= 5000:
        return f"Cool White · {kelvin}K"
    return f"White · {kelvin}K"


# ─── Excluded lights (v3.59.0) ──────────────────────────────────────────────
# A room's EXCLUDED lights keep whatever they're showing while the rest of the
# room changes: "keep the globe, hexa and rope on my custom colors, put the rest
# of the living room on Incandescent". One rule, applied here and nowhere else:
#   - every whole-room LOOK skips them — scenes, whites, colors, the room level,
#     zone buttons, "Set here", light shows;
#   - POWER never does: "living room off" at bedtime turns everything off;
#   - SCHEDULES never do: a schedule sets every light, so what it does stays
#     predictable;
#   - turning the room OFF clears them ("for tonight"), so a forgotten exclusion
#     can't quietly block next week's looks.

def _room_excluded(room_name: str) -> set:
    """Device keys ("hue:12", "govee:<slug>") excluded in this room."""
    return set((config.get("room_excluded", {}) or {}).get(room_name) or [])


def _honors_exclusions(source: Optional[str]) -> bool:
    """Everything except a schedule leaves excluded lights alone."""
    return (source or "app") != "schedule"


def _clear_room_excluded(room_name: str, reason: str) -> bool:
    store = config.get("room_excluded", {}) or {}
    if not store.get(room_name):
        return False
    store.pop(room_name, None)
    schedule_save()
    publish_event("config")
    log.info("Room %r: exclusions cleared (%s)", room_name, reason)
    return True


def _room_light_keys(room_name: str) -> set:
    """Every scene-able light in a room as device keys: Hue, Govee and (v3.77.0)
    AiDot. Kasa switches aren't here: they have no color and no place in a plan."""
    room = (config.get("rooms", {}) or {}).get(room_name) or {}
    return ({f"hue:{lid}" for lid in room.get("hue_light_ids", [])}
            | {f"govee:{s}" for s in room.get("govee_devices", [])}
            | {f"aidot:{s}" for s in room.get("aidot_devices", [])})


def _filter_plan_excluded(req, excluded: set) -> int:
    """Drop excluded devices from a resolved scene plan, in place. Returns how
    many devices were dropped. Govee entries are keyed by mac (falling back to the
    IP's known mac), the same identity room membership uses."""
    if not excluded:
        return 0
    aidot = list(getattr(req, "aidot", None) or [])
    before = (len(req.hue) + len(req.govee_whole) + len(req.razer) + len(req.cloud) + len(aidot))
    keep_gv = lambda ip, mac: gv_key_for_ip(ip, mac) not in excluded
    if aidot:
        req.aidot = [t for t in aidot if f"aidot:{t.slug}" not in excluded]
    req.hue = [t for t in req.hue if f"hue:{t.light_id}" not in excluded]
    req.govee_whole = [t for t in req.govee_whole if keep_gv(t.ip, t.mac)]
    req.razer = [t for t in req.razer if keep_gv(t.ip, t.mac)]
    req.cloud = [d for d in req.cloud if keep_gv(d.ip, d.device_mac)]
    req.base_seeds = [s for s in req.base_seeds if keep_gv(s.ip, s.mac)]
    return before - (len(req.hue) + len(req.govee_whole) + len(req.razer) + len(req.cloud)
                     + len(getattr(req, "aidot", None) or []))


async def _apply_room_white(room_name: str, kelvin: int, brightness_pct: int,
                            source: str = "app", source_detail: Optional[str] = None,
                            leave: frozenset = frozenset()):
    """Set every light in a room to a white color temperature at a brightness %.
    Mirrors the frontend setRoomWhite fan-out (Hue in mireds, Govee in kelvin)."""
    room = config.get("rooms", {}).get(room_name)
    if not room:
        log.warning("Scheduler: white action — room %r not found", room_name)
        return
    resume = await _stop_lightshow_for_apply(room_name, "room set to white")
    await stop_room_storm(room_name, "room set to white", restore=False)
    mireds = max(153, min(500, round(1_000_000 / max(1, kelvin))))
    bri254 = max(1, min(254, round(brightness_pct * 254 / 100)))
    skip = _room_excluded(room_name) if _honors_exclusions(source) else set()
    skip = set(skip) | set(leave)        # this command only, e.g. lights already on
    sent = {}
    _in_bulk_hue.set(True)
    try:
        for light_id in room.get("hue_light_ids", []):
            if f"hue:{light_id}" in skip:
                continue
            res = await control_hue_light(HueLightStateRequest(
                light_id=str(light_id), on=True, brightness=bri254, color_temp=mireds))
            if res.get("success") and res.get("state"):
                sent[str(light_id)] = res["state"]
    finally:
        _in_bulk_hue.set(False)
    # Each light's write count as of THESE writes; the checks below compare against
    # it so a newer command in the meantime is left alone.
    since = {lid: hue_write_seq(lid) for lid in sent}
    schedule_hue_verify(sent, since=since)
    govee_sent = {}
    for slug in room.get("govee_devices", []):
        if f"govee:{slug}" in skip:
            continue
        ip = gv_ip_for_slug(slug)
        if ip:
            await control_govee(GoveeCommandRequest(
                ip=ip, mac=slug, on=True, brightness=brightness_pct,
                color_temp_kelvin=kelvin))
            govee_sent[ip] = (True, room_name)
    _kasa_room_power_soon(room_name, True, f"{room_name} set to white")
    _aidot_room_soon(room_name, on=True, brightness=brightness_pct, kelvin=kelvin,
                     why=f"{room_name} set to white", skip=frozenset(skip))
    # Power-only read-back, the same one control_room registers. This path used to
    # skip it purely because it was written for the scheduler; a white preset is
    # just as capable of not landing.
    schedule_govee_verify(govee_sent)
    # No swatch: the frontend renders the chip from `kelvin` via kelvinToRGB, so
    # the backend doesn't need discovery's color math just for a label.
    record_room_applied(room_name, "white", _white_label(kelvin), kelvin=kelvin,
                        source=source, source_detail=source_detail, expect=sent)
    if resume:
        # A source="current" show follows whatever the room was just set to, a
        # white included — which it animates as shades of that white.
        await _animate_current(room_name, reset_order=False)
    # Govee here is a LAN datagram, not a rate-limited cloud call, so nothing
    # above delayed this — but there is still no reason to wait 25s to look at a
    # bulb that was written a second ago. See HUE_COLOR_VERIFY_S.
    schedule_hue_late_verify(
        sent, source_detail or ("a schedule" if source == "schedule" else "a room preset"),
        delay=HUE_COLOR_VERIFY_S, since=since)
    # ...and a longer backstop, for a light that takes the command and then drifts.
    schedule_hue_late_verify(
        sent, source_detail or ("a schedule" if source == "schedule" else "a room preset"),
        delay=HUE_LATE_VERIFY_S if source == "schedule" else HUE_APPLY_VERIFY_S, since=since)


async def _apply_room_color(room_name: str, r: int, g: int, b: int, brightness_pct: int,
                            source: str = "app", source_detail: Optional[str] = None,
                            leave: frozenset = frozenset()):
    """Set every light in a room to one RGB color at a brightness %."""
    room = config.get("rooms", {}).get(room_name)
    if not room:
        log.warning("Scheduler: color action — room %r not found", room_name)
        return
    resume = await _stop_lightshow_for_apply(room_name, "room set to a solid color")
    await stop_room_storm(room_name, "room set to a solid color", restore=False)
    bri254 = max(1, min(254, round(brightness_pct * 254 / 100)))
    skip = _room_excluded(room_name) if _honors_exclusions(source) else set()
    skip = set(skip) | set(leave)        # this command only, e.g. lights already on
    sent = {}
    _in_bulk_hue.set(True)
    try:
        for light_id in room.get("hue_light_ids", []):
            if f"hue:{light_id}" in skip:
                continue
            res = await control_hue_light(HueLightStateRequest(
                light_id=str(light_id), on=True, brightness=bri254, r=r, g=g, b=b))
            if res.get("success") and res.get("state"):
                sent[str(light_id)] = res["state"]
    finally:
        _in_bulk_hue.set(False)
    # Each light's write count as of THESE writes; the checks below compare against
    # it so a newer command in the meantime is left alone.
    since = {lid: hue_write_seq(lid) for lid in sent}
    schedule_hue_verify(sent, since=since)
    govee_sent = {}
    for slug in room.get("govee_devices", []):
        if f"govee:{slug}" in skip:
            continue
        ip = gv_ip_for_slug(slug)
        if ip:
            await control_govee(GoveeCommandRequest(
                ip=ip, mac=slug, on=True, brightness=brightness_pct, r=r, g=g, b=b))
            govee_sent[ip] = (True, room_name)
    _kasa_room_power_soon(room_name, True, f"{room_name} set to a color")
    _aidot_room_soon(room_name, on=True, brightness=brightness_pct, color=(r, g, b),
                     why=f"{room_name} set to a color", skip=frozenset(skip))
    schedule_govee_verify(govee_sent)
    record_room_applied(room_name, "color", "Solid color", swatches=[[r, g, b]],
                        source=source, source_detail=source_detail, expect=sent)
    if resume:
        await _animate_current(room_name, reset_order=False)
    # Govee here is a LAN datagram, not a rate-limited cloud call, so nothing
    # above delayed this — but there is still no reason to wait 25s to look at a
    # bulb that was written a second ago. See HUE_COLOR_VERIFY_S.
    schedule_hue_late_verify(
        sent, source_detail or ("a schedule" if source == "schedule" else "a room preset"),
        delay=HUE_COLOR_VERIFY_S, since=since)
    # ...and a longer backstop, for a light that takes the command and then drifts.
    schedule_hue_late_verify(
        sent, source_detail or ("a schedule" if source == "schedule" else "a room preset"),
        delay=HUE_LATE_VERIFY_S if source == "schedule" else HUE_APPLY_VERIFY_S, since=since)


# ─── Palette actions (v3.17.0) ───────────────────────────────────────────────
# A palette schedule stores a SOURCE, not a snapshot: "a random palette from
# Summer" or "a random one of these four". The look is resolved at fire time,
# which is the whole point — the same schedule has to produce a different scene
# each evening. That means the Pi does the color-to-device assignment itself,
# where the browser normally would.
#
# Why not snapshot ten payloads in the browser and pick one? Because a category
# is ten devices-worth of resolved JSON per palette, it would bloat config.json
# (rewritten on every mutation, on an SD card) by an order of magnitude, it goes
# stale the moment a light is added to the room, and it would freeze each
# palette into one arrangement forever. Storing the intent instead is smaller,
# survives room edits, and re-arranges every night.
#
# The assignment here is deliberately simpler than the browser's adjacency
# solver: deal a shuffled pool round-robin over devices sorted by their position
# in the room layout. That gives the two properties that actually matter — no
# two neighbours share a color, and the arrangement differs each fire.

# The dealer itself lives in `lightshow.py` (v3.39.0): room lightshows need the
# same "shuffle so no two neighbors match" rule, and two copies of a shuffle rule
# that must agree is exactly the drift this codebase keeps paying for elsewhere.
_ColorDealer = lightshow.ColorDealer


def _palette_device_order(room_name: str, keys: list[str]) -> list[str]:
    """Device keys in room-layout order (left to right, then top to bottom).

    Dealing colors in this order is what makes "no two neighbours match" mean
    anything spatially. Devices with no placement sort last, in config order —
    a room that was never laid out still gets a valid, if arbitrary, spread."""
    positions = ((config.get("room_layouts", {}) or {}).get(room_name) or {}).get("devices") or {}
    def sort_key(item):
        i, key = item
        p = positions.get(key)
        if not p:
            return (1, 0.0, 0.0, i)
        return (0, float(p.get("x", 0)), float(p.get("y", 0)), i)
    return [k for _, k in sorted(enumerate(keys), key=sort_key)]


def _gv_info_for_slug(slug: str):
    """(mac, info) from known_devices for a stored device slug, or (None, None)."""
    for mac, info in _known_govee().items():
        if gv_slug(mac) == slug:
            return mac, info
    return None, None


def gv_segment_count(slug: str, sku: Optional[str]) -> int:
    """How many segments this device is treated as having: the count configured
    for it (a 7-panel Hexa) beats the SKU's maximum (15). Mirrors the browser's
    `segCountForDevice` — the two MUST agree or a scheduled scene addresses a
    different number of segments than the same look applied by hand."""
    configured = (config.get("govee_segment_counts", {}) or {}).get(slug)
    if configured:
        return int(configured)
    return int((GOVEE_SEGMENT_INFO.get(sku) or {}).get("count") or 0)


def gv_scene_address(slug: str, sku: Optional[str]) -> str:
    """"segments" or "whole" — how a room scene paints this device (v3.18.0).

    THE single answer to that question, shared by the browser's scene apply and
    the scheduler's palette action. Before this existed the browser used a
    room-level toggle it kept to itself and the scheduler read `govee_segment_mode`
    (which only the LIGHTNING panel ever writes), so the same device could be
    painted per-segment by hand and as one color on a schedule.

    A device with one segment is always "whole" regardless of what's stored —
    there is nothing to spread a palette across."""
    if gv_segment_count(slug, sku) <= 1:
        return "whole"
    stored = (config.get("govee_scene_address", {}) or {}).get(slug)
    return "whole" if stored == "whole" else "segments"


def _device_label(key: str, fallback: str) -> str:
    return (config.get("nicknames", {}) or {}).get(key) or fallback


# ─── Scene fill, mirrored from the browser (v3.51.5) ─────────────────────────
# `segment_fill_modes[device key]` ("follow" | "solid" | "shades") is applied by the
# Scenes panel as the LAST step of its preview (`applySegmentFillModes`,
# color-mode.js). The scheduler's palette builder never read it, so a strip set to
# "solid" came out one color by hand and per segment on a schedule. These mirror
# `applySegmentFillModes`, `generateTonalShades`, `rgbToHsl` and `hslToRgb` — change
# one side, change the other. `_js_round` is Math.round (Python rounds halves to
# even; JS rounds them up).
def _js_round(v: float) -> int:
    return int(math.floor(v + 0.5))


def _rgb_to_hsl(r, g, b):
    r, g, b = r / 255, g / 255, b / 255
    mx, mn = max(r, g, b), min(r, g, b)
    light = (mx + mn) / 2
    if mx == mn:
        return 0.0, 0.0, light
    d = mx - mn
    s = d / (2 - mx - mn) if light > 0.5 else d / (mx + mn)
    if mx == r:
        h = ((g - b) / d + (6 if g < b else 0)) / 6
    elif mx == g:
        h = ((b - r) / d + 2) / 6
    else:
        h = ((r - g) / d + 4) / 6
    return h, s, light


def _hsl_to_rgb(h, s, light):
    if s == 0:
        r = g = b = light
    else:
        def hue2rgb(p, q, t):
            if t < 0:
                t += 1
            if t > 1:
                t -= 1
            if t < 1 / 6:
                return p + (q - p) * 6 * t
            if t < 1 / 2:
                return q
            if t < 2 / 3:
                return p + (q - p) * (2 / 3 - t) * 6
            return p
        q = light * (1 + s) if light < 0.5 else light + s - light * s
        p = 2 * light - q
        r, g, b = hue2rgb(p, q, h + 1 / 3), hue2rgb(p, q, h), hue2rgb(p, q, h - 1 / 3)
    return (_js_round(r * 255), _js_round(g * 255), _js_round(b * 255))


def _tonal_shades(r, g, b, count: int) -> list:
    h = _rgb_to_hsl(r, g, b)[0]
    out = []
    for i in range(count):
        t = 0 if count == 1 else i / (count - 1)
        s_v = 1.0 - t * 0.80
        l_h = 1 - s_v / 2
        out.append(_hsl_to_rgb((h + (t - 0.5) * 0.03) % 1, 1, l_h))
    return out


def _apply_fill_mode(device_key: str, seg_colors: list) -> list:
    mode = (config.get("segment_fill_modes") or {}).get(device_key) or "follow"
    if mode == "follow" or not seg_colors:
        return seg_colors
    base = tuple(seg_colors[0])
    if mode == "solid":
        return [base] * len(seg_colors)
    if mode == "shades":
        return _tonal_shades(base[0], base[1], base[2], len(seg_colors))
    return seg_colors


def _fixture_repair(room_name: str, units: list, dealt: dict, colors: list, rng=None,
                    reach: int = 1) -> int:
    """Make the members of each FIXTURE in this room different colors (v3.61.0).

    The Scenes panel has always forced fixture mates apart; this builder never
    looked at fixtures, so a schedule, Ask or "Try one now" could give two bulbs of
    the Triple Lamp the same color (6 runs in 20 in a replay against the real room).
    A fixture is the general way to say "these lights read as one group" — e.g. two
    front-door lights and a lamp post right beside them — so it has to mean the same
    thing whichever path paints the room.

    `units` is the dealing order (the line order on a line), `dealt` maps unit →
    color, `colors` the palette with look-alikes already merged. Members are walked
    in that order; one whose color a bulb would show the same as an earlier member's
    gets a color no earlier member has — preferring one that also differs from its
    own neighbors in the order, so fixing the fixture doesn't make a new repeat next
    door. If the palette has fewer colors than the fixture has members, the rest are
    left as dealt. Only whole lights count; a segmented device's segments already
    differ along it. `reach` is how far either side counts as a neighbor (2 on a
    line, matching the dealer's spacing). Returns how many lights it changed."""
    rng = rng or random
    present = {k for k, i in units if i is None}
    index = {u: n for n, u in enumerate(units)}
    changed = 0
    for fx in (config.get("fixtures") or {}).values():
        members = [m for m in fx.get("members") or [] if m in present]
        if len(members) < 2:
            continue
        members.sort(key=lambda m: index[(m, None)])
        used = []
        for m in members:
            unit = (m, None)
            cur = dealt[unit]
            if any(lightshow.led_same(cur, u) for u in used):
                n = index[unit]
                near = [dealt[units[j]] for j in range(n - reach, n + reach + 1)
                        if j != n and 0 <= j < len(units)]
                free = [c for c in colors if not any(lightshow.led_same(c, u) for u in used)]
                best = [c for c in free if not any(lightshow.led_same(c, x) for x in near)]
                pick = best or free
                if pick:
                    dealt[unit] = cur = tuple(rng.choice(pick))
                    changed += 1
            used.append(cur)
    return changed


def _build_palette_scene(room_name: str, palette: dict, brightness: int = 100,
                         rng=None):
    """Resolve a palette into a SceneApplyRequest for one room.

    Whether each Govee device is painted per-segment or as one color comes from
    `gv_scene_address` — the SAME setting the Scenes panel writes — so a schedule
    fires the look the room is configured for rather than a second opinion.

    Returns None when the room has nothing addressable — the scheduler then logs
    and skips rather than firing an empty scene."""
    room = config.get("rooms", {}).get(room_name)
    if not room:
        return None
    colors = list(palette.get("colors") or [])
    if not colors:
        return None

    brightness = max(1, min(100, int(brightness)))
    on_line = _lightshow_geometry(room_name) == "line"
    # On a line, no color repeats either of the two before it (v3.62.5): a light
    # standing in front of the wall, like the Exterior Front's lamp post, sits
    # BETWEEN two wall lights on the line while all three look adjacent.
    dealer = _ColorDealer(colors, rng, spacing=2 if on_line else 1)

    hue_keys = [f"hue:{lid}" for lid in room.get("hue_light_ids", [])]
    govee_keys = [f"govee:{slug}" for slug in room.get("govee_devices", [])]
    # AiDot lights take one color each, like a whole Govee light (v3.77.0);
    # only those with a key and color (a light with no key can't be driven).
    aidot_keys = [f"aidot:{slug}" for slug in room.get("aidot_devices", [])
                  if _aidot_light(slug) and (_aidot_known().get(slug) or {}).get("rgbw", True)]
    ordered = _palette_device_order(room_name, hue_keys + govee_keys + aidot_keys)

    bri254 = max(1, min(254, round(brightness * 254 / 100)))

    hue, govee_whole, razer, cloud, base_seeds = [], [], [], [], []

    # Resolve every device first — what it is, and how many colors it takes —
    # so the DEALING below can happen in whatever order the room's shape calls
    # for, separately from building the payload.
    plan = []   # (key, kind, details) in device order; kind: hue | whole | segments
    aidot = []
    for key in ordered:
        if key.startswith("hue:"):
            plan.append((key, "hue", None))
            continue
        if key.startswith("aidot:"):
            plan.append((key, "aidot", None))
            continue
        slug = key[6:]
        mac, info = _gv_info_for_slug(slug)
        ip = (info or {}).get("ip") or gv_ip_for_slug(slug)
        if not ip:
            continue                      # never seen / gone — nothing to address
        sku = (info or {}).get("sku")
        count = gv_segment_count(slug, sku)
        protocol = (GOVEE_SEGMENT_INFO.get(sku) or {}).get("protocol")
        segmented = gv_scene_address(slug, sku) == "segments" and count > 0 and protocol
        plan.append((key, "segments" if segmented else "whole", {
            "slug": slug, "mac": mac, "ip": ip, "sku": sku, "count": count,
            "protocol": protocol,
            "label": _device_label(key, (info or {}).get("name") or slug)}))

    # The units colors are dealt to: a Hue light, a whole Govee device, or ONE
    # segment. `_ColorDealer` never repeats consecutively — but only in the order
    # it is DEALT, so that order has to be the order the lights physically sit.
    #
    # On a LINE it wasn't (v3.48.2). Devices were sorted by their layout node and
    # a strip's colors dealt in one block at that spot, while on the real Exterior
    # Front line one strip's node sits at x=33 and the two segments it owns are
    # laid out at x=2 and x=3. Replaying this function against that room, a
    # two-color palette put the same color on x=1/x=2 and again on x=3/x=4 —
    # the nightly "Exterior On" palette paints exactly this room. The browser had
    # the same bug by a different route (see lineOrder in color-mode.js); both
    # now walk a line end to end, strips included, by each unit's OWN position.
    #
    # A floor plan keeps the device-order deal exactly as before: a strip stays
    # one run there, the same choice the Scenes panel makes (splitStrips).
    units = []
    for key, kind, d in plan:
        if kind == "segments":
            units.extend((key, i) for i in range(d["count"]))
        else:
            units.append((key, None))
    if on_line:
        dev_pos, seg_pos = _lightshow_positions(room_name)

        def at(key, idx):
            p = (seg_pos.get((key, idx)) if idx is not None else None) or dev_pos.get(key)
            try:
                return (float(p["x"]), float(p["y"])) if p else None
            except (TypeError, ValueError, KeyError):
                return None
        cells = [{"key": k, "idx": i, "pos": at(k, i)} for k, i in units]
        units = [(c["key"], c["idx"]) for c in _lightshow_order(cells, "line")]
    dealt = {}
    for unit in units:                    # one next() per unit, in THIS order
        dealt[unit] = dealer.next()
    # Fixture members apart, as the Scenes panel does (v3.61.0).
    _fixture_repair(room_name, units, dealt, dealer.colors, dealer.rng,
                    reach=dealer.spacing)

    for key, kind, d in plan:
        if kind == "hue":
            r, g, b = dealt[(key, None)]
            hue.append(SceneHueTarget(light_id=key[4:], on=True, r=r, g=g, b=b,
                                      brightness=bri254,
                                      label=_device_label(key, f"Light {key[4:]}")))
            continue
        if kind == "aidot":
            r, g, b = dealt[(key, None)]
            aidot.append(SceneAidot(slug=key[6:], on=True, r=r, g=g, b=b,
                                    brightness=brightness, label=_aidot_name(key[6:])))
            continue

        slug, mac, ip, sku = d["slug"], d["mac"], d["ip"], d["sku"]
        label, count, protocol = d["label"], d["count"], d["protocol"]

        if kind == "segments":
            seg_colors = [dealt[(key, i)] for i in range(count)]
            seg_colors = _apply_fill_mode(key, seg_colors)   # scene fill, as Apply does
            if protocol == "razer":
                razer.append(SceneRazer(ip=ip, mac=mac or slug, sku=sku,
                                        colors=[list(c) for c in seg_colors],
                                        brightness=brightness, label=label))
            else:
                # cloud_v2 is rate-limited, so segments are batched BY COLOR —
                # one V2 call per distinct color instead of one per segment.
                by_color: dict = {}
                for idx, c in enumerate(seg_colors):
                    by_color.setdefault(c, []).append(idx)
                cloud.append(SceneCloudDevice(
                    ip=ip, sku=sku, device_mac=mac or slug,
                    unit="panel" if sku == "H6061" else "segment", label=label,
                    groups=[SceneCloudGroup(segments=idxs, r=c[0], g=c[1], b=c[2])
                            for c, idxs in by_color.items()]))
                # Seed the whole strip with its own middle color first, so it
                # reads as the scene immediately instead of flashing white while
                # the rate-limited segment calls trickle in.
                seed = seg_colors[len(seg_colors) // 2]
                base_seeds.append(SceneBaseSeed(ip=ip, mac=mac or slug,
                                                r=seed[0], g=seed[1], b=seed[2],
                                                brightness=brightness))
        else:
            r, g, b = dealt[(key, None)]
            govee_whole.append(SceneGoveeWhole(ip=ip, mac=mac or slug, on=True,
                                               r=r, g=g, b=b,
                                               brightness=brightness, label=label))

    if not (hue or govee_whole or razer or cloud or aidot):
        return None
    # Colors that stand for a WHITE (v3.81.0): dealt as their RGB so the dealer can
    # tell them apart, then sent as a real color temperature.
    whites = palette.get("kelvins") or {}
    if whites:
        for t in (*hue, *govee_whole, *aidot, *base_seeds, *(g for d in cloud for g in d.groups)):
            k = whites.get((t.r, t.g, t.b))
            if not k:
                continue
            if isinstance(t, SceneHueTarget):
                t.color_temp, t.r, t.g, t.b = max(153, min(500, round(1_000_000 / k))), None, None, None
            else:
                t.color_temp_kelvin = k
                if not isinstance(t, SceneCloudGroup):   # a group keeps its RGB for the UI
                    t.r = t.g = t.b = None
    return SceneApplyRequest(room=room_name, brightness=brightness,
                             base_seeds=base_seeds, hue=hue, govee_whole=govee_whole,
                             razer=razer, cloud=cloud, aidot=aidot,
                             label=f"Palette · {palette['name']}")


def _retune_lightshow_brightness(room_name: str, pct: int) -> bool:
    """A level dragged on a room whose show is RUNNING retunes the show, rather
    than being quietly undone by it or killing it outright (v3.53.2).

    The show repaints at its own brightness every step, so setting the room to
    80% while the show sat at 16% showed 80% for a few seconds and then went dim
    again with nothing to explain it — the room's slider said 80%, the bulbs and
    the Hue app said otherwise. While a show is running, that slider means "how
    bright is this animation", so the show keeps running at the new level.

    The loop re-reads its config each step, so this needs no restart."""
    if not lightshow_running(room_name):
        return False
    show = config.setdefault("lightshows", {}).setdefault(room_name, {})
    show["brightness"] = max(1, min(100, int(pct)))
    schedule_save()
    publish_event("lightshow", room=room_name, running=True)
    log.info("Lightshow %r: brightness retuned to %d%% from the room's level",
             room_name, show["brightness"])
    return True


async def _stop_lightshow_for_apply(room_name: str, reason: str) -> bool:
    """Stop the room's show for an incoming whole-room apply, and say whether it
    should be brought back once that apply lands (v3.53.0).

    `source: "current"` is a standing instruction — "this room animates whatever
    is on it" — so a new scene RE-SEEDS the show rather than ending it. That is
    what lets one hexa keep moving in an otherwise static room across a re-apply
    of the room's scene, which used to silently kill it (the stop also
    `_lightshow_disable`s the show, so it did not even survive as paused).

    Any other source names a palette of its own, and replacing the room's look
    genuinely does end it — bringing that one back would repaint the room in the
    old palette seconds after the new one landed."""
    resume = (lightshow_running(room_name)
              and _lightshow_cfg(room_name).get("source") == "current")
    await stop_lightshow(room_name, reason)
    return resume


async def _animate_current(room_name: str, pattern: Optional[str] = None,
                           reset_order: bool = True,
                           brightness: Optional[int] = None) -> str:
    """Start `room_name`'s lightshow on the colors it is showing right now.

    Deliberately the SAME mechanism as the panel's "What's on now" source rather
    than a second path: the caller has just written `room_last_applied`, so a show
    with source="current" resolves to the look that landed a moment ago.

    What segmented lights do is the show's own `segmented` setting and is NOT
    overridden here (v3.56.0): it defaults to holding still, and the Scenes panel
    says which lights will hold before you press anything. v3.54.0 forced
    per-segment animation from this path, which is what made them flash."""
    show = config.setdefault("lightshows", {}).setdefault(room_name, {})
    geo = _lightshow_geometry(room_name)
    want = pattern if pattern and pattern != "auto" else show.get("pattern")
    chosen = (want if want and lightshow.pattern_ok(want, geo)
              else lightshow.fallback_pattern(geo))
    show.update({"enabled": True, "source": "current", "pattern": chosen})
    if brightness is not None:
        # "Animate this look" means its BRIGHTNESS too (v3.53.2). The show repaints
        # at its own stored level every step, so inheriting one set long ago — a
        # room applied at 80% then animated at a forgotten 16% — dimmed the room
        # seconds after the apply, with nothing on screen to explain it. That is
        # the bug this fixes; a RESUME still keeps the level the panel was set to.
        show["brightness"] = max(1, min(100, int(brightness)))
    if reset_order:
        # A role order indexes a SPECIFIC palette, and this one just changed.
        # A RESUME keeps it: the show was already running on "current", where the
        # palette changes under it by design, so wiping the roles on every scene
        # apply would make them impossible to keep.
        show["color_order"] = []
    schedule_save()
    await start_lightshow(room_name)
    publish_event("lightshow", room=room_name, running=lightshow_running(room_name))
    return chosen


async def _start_scene_apply(req):
    """Run a scene in the background, replacing any apply already running in that
    room. Two applies fighting over the same lights is the one thing worse than
    a slow one, so the outgoing task is awaited to completion after cancelling —
    it must have let go of the Govee socket before the new one grabs it."""
    resume = await _stop_lightshow_for_apply(req.room, "a scene was applied")
    await stop_room_storm(req.room, "a scene was applied", restore=False)
    existing = _scene_tasks.get(req.room)
    if existing and not existing.done():
        existing.cancel()
        try:
            await existing
        except BaseException:
            pass
        # Its last Govee datagram has a fire-and-forget duplicate 0.12s behind it
        # that cancelling cannot stop; let that land before the new apply starts
        # writing the same devices. Same reason stop_lightshow settles.
        await asyncio.sleep(LIGHTSHOW_SETTLE_S)
    _scene_tasks[req.room] = asyncio.create_task(
        _run_scene_apply(req, resume_current=resume))
    return _scene_tasks[req.room]


async def _apply_room_palette(room_name: str, palette: dict, brightness: int = 100,
                              source: str = "app", source_detail: Optional[str] = None) -> bool:
    """Put one already-chosen palette on a room. The choice is made by the
    caller so that a ZONE gets one coherent palette across every member room
    rather than a different random one per room."""
    req = _build_palette_scene(room_name, palette, brightness)
    if req is None:
        log.warning("Palette action: room %r has no addressable devices, skipped", room_name)
        return False
    req.source = source
    req.source_detail = source_detail
    await _start_scene_apply(req)
    return True


async def _apply_room_power(room_name: str, on: bool,
                            source: str = "app", source_detail: Optional[str] = None):
    """Turn a whole room on (resume last state) or off, via the normal room
    control fan-out (Hue + Govee, incl. segment-clear on off)."""
    try:
        await control_room(RoomStateRequest(room_name=room_name, on=bool(on)))
        if source != "app":
            # control_room already recorded this, but as an in-app action. Restamp
            # it so the header credits the schedule that actually did it.
            record_room_applied(room_name, "power",
                                "Resumed last lighting" if on else "Turned off",
                                source=source, source_detail=source_detail, on=bool(on))
        # The delayed checks are armed by control_room itself since v3.50.0, for
        # a hand-pressed off as much as a scheduled one; this block used to arm
        # them for schedules only. See _arm_power_backstops.
    except HTTPException:
        log.warning("Scheduler: power action — room %r not found", room_name)


async def _apply_action_to_room(room: str, action: dict,
                                source: str = "app", source_detail: Optional[str] = None):
    """Fan a non-scene action (white / color / power) out to a single room.
    Shared by room-targeted and zone-targeted schedules."""
    atype = action.get("type")
    if atype == "white":
        await _apply_room_white(room, int(action.get("kelvin", 2700)),
                                int(action.get("brightness", 100)), source, source_detail)
    elif atype == "color":
        rgb = action.get("rgb") or {}
        await _apply_room_color(room, int(rgb.get("r", 255)), int(rgb.get("g", 255)),
                                int(rgb.get("b", 255)), int(action.get("brightness", 100)),
                                source, source_detail)
    elif atype == "power":
        await _apply_room_power(room, bool(action.get("on", True)), source, source_detail)


# ─── Room lightshows (v3.39.0) ───────────────────────────────────────────────
# "Neat — the last time I looked at the house, these lights were different
# colors." A lightshow slowly re-arranges a room's colors on a timer. It is NOT
# synced to anything and deliberately can't be: a cloud_v2 segment call costs
# ~1.8s and the V2 rate limit is per-account, so a hexa's worth of segments is
# seconds of wall clock. Segment addressing sets the tempo, which is why the
# interesting cadence here is 20–60 SECONDS and every pattern is designed to
# look deliberate at a standstill rather than to animate.
#
# Division of labor, same split as palettes: `lightshow.py` is pure math
# (cells + colors + step → a color and a level per cell) and knows nothing about
# devices; everything below turns cells into Hue/Govee calls.
#
# Three things make it affordable:
#  1. A frame DIFFS against the previous one, so Swap repaints two segments
#     rather than fourteen. A full repaint happens on (re)start, when the room's
#     device list changes, and every LIGHTSHOW_FULL_REPAINT_EVERY frames so the
#     show self-heals if something else moved a light.
#  2. cloud_v2 segments are batched by color, exactly as a scene apply does.
#  3. Per-device events are suppressed for the whole run; one `lightshow` event
#     per frame tells the browsers to do a LIGHT refresh (lights + segment
#     state) instead of a full reload every 30 seconds forever.

LIGHTSHOW_MIN_INTERVAL_S = 10       # floor, whatever the cost model says
LIGHTSHOW_MAX_INTERVAL_S = 3600
LIGHTSHOW_INTERVAL_HEADROOM_S = 5   # slack between "painting done" and "next step"
# Never let a missed command persist longer than this. Wall clock, not frames:
# staleness is something a person experiences in minutes, and a show stepping
# every 5 minutes would otherwise go an hour and a half between resyncs.
LIGHTSHOW_RESYNC_S = 900
# A Hue command is a ZIGBEE transmission and a bulb NVRAM write, and the mesh is
# shared by every light in the house — so a show that includes Hue bulbs gets a
# higher interval floor than the Govee cost model alone would ask for. See
# _lightshow_floor for the incident that produced this number.
LIGHTSHOW_HUE_MIN_INTERVAL_S = 60
# After cancelling a show we wait this long before driving the same lights.
# `govee_lan_send` schedules its duplicate datagram as an INDEPENDENT task
# (GOVEE_RESEND_DELAY_S later), so cancelling the show does not cancel it — a
# straggler "on + color" would otherwise land just after a room-off and switch
# that light back on. See stop_lightshow.
LIGHTSHOW_SETTLE_S = 0.3
# How long after painting a frame we look again. The top-of-loop check catches an
# off that landed while the show was sleeping; this one catches an off that landed
# while the show was PAINTING, which the top check structurally cannot — see
# _lightshow_overridden.
LIGHTSHOW_POST_PAINT_CHECK_S = 4.0
# Gap between a show's Hue commands, ~8/s — under the bridge's ~10/s ceiling
# (v3.57.1). Back to back, a 9-bulb step went out in under a second and bulbs
# missed steps. See _lightshow_judge_light.
LIGHTSHOW_HUE_GAP_S = 0.12   # every Hue send is also spaced >=0.15s globally since v3.60.4 (discovery.HUE_SEND_GAP_S)
# How many recent sends per bulb are remembered, to recognize a missed step.
LIGHTSHOW_HUE_HISTORY = 6

LIGHTSHOW_DEFAULTS = {
    "enabled": False,
    "pattern": lightshow.DEFAULT_PATTERN,
    "interval_s": 30,
    "brightness": 80,
    # Room-level narrowing, NOT a second opinion: True means "address devices the
    # way this room already addresses them" (gv_scene_address per device), False
    # forces every device in the room to one color. A per-device switch here
    # could only disagree with the Scenes panel's.
    # SUPERSEDED by `segmented` (v3.56.0); kept so an old config or client still
    # validates. Nothing reads it.
    "segments": True,
    # What a light the Scenes panel paints PER SEGMENT does during a show:
    #   whole    — it takes part as ONE color, like a bulb (the default, v3.62.0)
    #   hold     — nothing; it keeps the scene
    #   segments — the palette slides along its segments
    # Never `segments` by default: its segments change one color per rate-limited
    # cloud call (~2s apart), so a moving one FLASHES a single color every step.
    # `whole` is one fast LAN command per step and matches the show's colors; the
    # light's own segment colors are saved when the show starts and put back when
    # it is stopped by hand (_lightshow_save_segments / _lightshow_restore_segments).
    "segmented": "whole",
    # current | palettes | favorites | custom. "current" is the default because
    # of what starting a show actually means (v3.52.0): a scene was set, maybe
    # hours ago, and the room should now MOVE. Asking for a palette first made
    # the panel feel like it was starting over from nothing — see
    # _room_current_colors.
    "source": "current",
    "palettes": [],                  # library names; one is drawn per run (per STEP for hop)
    "colors": [],                    # source=custom
    "exclude": [],                   # device keys left out of the show entirely
    "direction": "forward",          # walk / wipe / ripple
    "axis": None,                    # walk / alternate / sweep, floor plans only.
                                     # Absent on purpose — see lightshow.plan_frame:
                                     # each pattern resolves its own natural axis,
                                     # and a stored default would deny Alternate the
                                     # checkerboard it exists for.
    "groups": 2,                     # alternate
    "rest": "dim",                   # alternate: dim | off
    "rest_pct": 15,                  # alternate / comet / sweep: how dim "resting" is
    "swaps": 2,                      # swap
    "tail": 3,                       # comet
    "band": 2,                       # sweep
    # Indices into the resolved palette, picking which color plays which role and
    # (by omission) which are used at all. Index 0 is the BACKGROUND for Accent /
    # Comet / Sweep. Empty = use the palette as it comes. Reset whenever the
    # palette selection changes, since the indices point into THAT palette.
    "color_order": [],
    # Why the show stopped ITSELF, and when (v3.56.1): turned off or changed
    # outside LightEmUp. Written by the loop, cleared when a run starts; the
    # panels show it so a show that stopped doesn't just look broken.
    "stopped_reason": None,
    "stopped_at": None,
}

_lightshow_tasks: "dict[str, asyncio.Task]" = {}
# Serializes start/stop per room. Both have an `await` before they register their
# task, so two concurrent starts (the panel auto-saves each control you touch, so
# two quick edits are two overlapping POSTs) could each get past it, both create a
# task, and the second would overwrite the first in _lightshow_tasks — orphaning a
# loop that keeps painting forever and that nothing can ever stop.
_lightshow_locks: "dict[str, asyncio.Lock]" = {}
_lightshow_stops: "dict[str, asyncio.Event]" = {}
_lightshow_nudges: "dict[str, asyncio.Event]" = {}
_lightshow_runtime: "dict[str, dict]" = {}


def _lightshow_cfg(room_name: str) -> dict:
    """A room's show, defaults filled in. Missing keys are normal — the config is
    additive and older entries predate whatever option was added last."""
    stored = (config.get("lightshows", {}) or {}).get(room_name) or {}
    return {**LIGHTSHOW_DEFAULTS, **stored}


def _lightshow_geometry(room_name: str) -> str:
    """"line" | "plan" | "none" — the shape of the space this room's show runs in.

    A line and a floor plan are not the same space, and the patterns that read
    well in one are not the ones that read well in the other (see lightshow.py's
    module docstring). A room with no layout is "none": it gets only the
    patterns that never look at a position, because it hasn't got any."""
    layout = (config.get("room_layouts", {}) or {}).get(room_name) or {}
    if not layout.get("devices"):
        return "none"
    return "line" if layout.get("mode") == "linear" else "plan"


def _lightshow_positions(room_name: str) -> tuple[dict, dict]:
    """(device positions, segment positions) from the room layout.

    Segment positions are stored per DEVICE as
    `segments[deviceKey] = {expanded, positions: {"<idx>": {x, y}}}` — not under a
    per-segment key. Get that wrong and every segment silently falls back to its
    parent's spot."""
    layout = (config.get("room_layouts", {}) or {}).get(room_name) or {}
    devices = layout.get("devices") or {}
    segments = {}
    for dev_key, entry in (layout.get("segments") or {}).items():
        for idx, pos in ((entry or {}).get("positions") or {}).items():
            try:
                segments[(dev_key, int(idx))] = pos
            except (TypeError, ValueError):
                continue
    return devices, segments


def _lightshow_order(cells: list[dict], geometry: str) -> list[dict]:
    """Cells in the order they physically run, each sorted by ITS OWN position.

    Deliberately not `_palette_device_order`, which sorts DEVICES and would then
    keep a device's segments together behind it. Real layouts don't cooperate: on
    the Exterior Front line, one rope's node sits at x=33 while the segments it
    actually owns are laid out at x=2 and x=3. Ordering by the device would put
    that strip at the wrong end of the run and make Walk crawl through it in the
    wrong place. Same rule `color-mode.js` settled on for its preview swatches.

    A segment that was never dragged onto the map has no position of its own, so
    it collapses to its parent's spot and ties break on segment index — which
    keeps an un-laid-out strip contiguous and in order rather than interleaved
    meaninglessly with whatever else shares that coordinate."""
    def sort_key(item):
        i, c = item
        if c.get("pos") is None:
            return (1, 0.0, 0.0, i, c.get("idx") or 0)   # unplaced sort last, config order
        x, y = c["pos"]
        # A line runs left to right; a floor plan reads row-major, which is the
        # order a person would walk the room in.
        primary, secondary = (x, y) if geometry == "line" else (y, x)
        return (0, primary, secondary, i, c.get("idx") or 0)
    return [c for _, c in sorted(enumerate(cells), key=sort_key)]


def _lightshow_cells(room_name: str, show: dict,
                     held: Optional[list] = None) -> list[dict]:
    """The addressable units of a room's show, in the order they physically run.

    A cell is one Hue light, one whole Govee device, or ONE SEGMENT of one, and
    each carries its `pos` from the room layout — the patterns need positions,
    not just indices, or a Walk on a floor plan is only a rotation of an
    arbitrary reading order. Excluded devices drop out entirely (and take their
    segments with them), which is the point of excluding them.

    A light the Scenes panel paints per segment is left out too unless the show
    says otherwise (`segmented`, v3.56.0) — it HOLDS the scene. Pass a list as
    `held` to be told which ones those were, as `{key, label}`."""
    room = config.get("rooms", {}).get(room_name) or {}
    # The show's own "which lights move" list, plus the ROOM's excluded lights
    # (v3.59.0): an excluded light keeps what it's showing, and a show repainting
    # it would contradict that.
    exclude = set(show.get("exclude") or []) | _room_excluded(room_name)
    segmented = show.get("segmented") or LIGHTSHOW_DEFAULTS["segmented"]
    geometry = _lightshow_geometry(room_name)
    dev_pos, seg_pos = _lightshow_positions(room_name)

    def at(entry):
        if not entry:
            return None
        try:
            return (float(entry.get("x", 0)), float(entry.get("y", 0)))
        except (TypeError, ValueError):
            return None

    hue_keys = [f"hue:{lid}" for lid in room.get("hue_light_ids", [])]
    gv_keys = [f"govee:{slug}" for slug in room.get("govee_devices", [])]
    cells: list[dict] = []
    for key in hue_keys + gv_keys:
        if key in exclude:
            continue
        if key.startswith("hue:"):
            cells.append({"kind": "hue", "key": key, "device": key,
                          "light_id": key[4:], "pos": at(dev_pos.get(key)),
                          "label": _device_label(key, f"Light {key[4:]}")})
            continue
        slug = key[6:]
        mac, info = _gv_info_for_slug(slug)
        ip = (info or {}).get("ip") or gv_ip_for_slug(slug)
        if not ip:
            continue                     # never seen / gone — nothing to address
        sku = (info or {}).get("sku")
        label = _device_label(key, (info or {}).get("name") or slug)
        count = gv_segment_count(slug, sku)
        protocol = (GOVEE_SEGMENT_INFO.get(sku) or {}).get("protocol")
        scene_segmented = (gv_scene_address(slug, sku) == "segments"
                           and count > 1 and bool(protocol))
        if scene_segmented and segmented == "hold":
            if held is not None:
                held.append({"key": key, "label": label})
            continue
        per_segment = scene_segmented and segmented == "segments"
        if per_segment:
            for idx in range(count):
                cells.append({"kind": "segment", "key": f"{key}#{idx}", "device": key,
                              "ip": ip, "mac": mac or slug, "sku": sku,
                              "protocol": protocol, "idx": idx, "count": count,
                              "pos": at(seg_pos.get((key, idx))) or at(dev_pos.get(key)),
                              "label": f"{label} · {idx + 1}"})
        else:
            cells.append({"kind": "govee", "key": key, "device": key, "ip": ip,
                          "mac": mac or slug, "pos": at(dev_pos.get(key)),
                          "label": label})
    return _lightshow_order(cells, geometry)


def _lightshow_is_partial(room_name: str, cells: list[dict]) -> bool:
    """Does this show animate only SOME of the room's devices? (v3.53.0)

    One hexa moving while the rest of the room holds a scene is the point of
    leaving lights out, and it is NOT a claim about the room — so it must not
    overwrite "Now showing", which would replace an accurate record of the scene
    everything else is still displaying. The room header's own ✨ badge already
    says a show is running, so nothing is lost by staying quiet here."""
    room = config.get("rooms", {}).get(room_name) or {}
    in_room = ({f"hue:{lid}" for lid in room.get("hue_light_ids", [])}
               | {f"govee:{slug}" for slug in room.get("govee_devices", [])})
    return bool(in_room - {c["device"] for c in cells})


def _lightshow_step_cost(cells: list[dict], palette_size: int) -> float:
    """Worst-case seconds for ONE full repaint of these cells.

    Worst case because it assumes no diffing: a cloud_v2 device needs one call
    per distinct color, capped by its segment count and by the palette size.
    This is what the interval floor is derived from — a show whose step takes
    longer than its interval would just be a queue of overlapping repaints."""
    whole = sum(1 for c in cells if c["kind"] == "govee")
    has_hue = any(c["kind"] == "hue" for c in cells)
    groups = 0
    razer_devices = set()
    seg_by_dev: dict = {}
    for c in cells:
        if c["kind"] == "segment":
            seg_by_dev.setdefault(c["device"], []).append(c)
    for dev, group in seg_by_dev.items():
        if group[0]["protocol"] == "razer":
            razer_devices.add(dev)       # one LAN packet for the whole strip
        else:
            groups += min(len(group), max(1, palette_size))
    return (groups * SCENE_SEG_STAGGER_S
            + whole * SCENE_GOVEE_STAGGER_S
            + len(razer_devices) * 0.3
            + (0.4 if has_hue else 0.0))


def _lightshow_floor(cells: list[dict], palette_size: int) -> int:
    """The shortest interval this room can actually sustain.

    TWO different costs, and v3.39-v3.40 only modelled one of them:
    - **Time.** A step that takes longer than the interval is just a queue of
      overlapping repaints. That's `_lightshow_step_cost`, and it's driven by the
      Govee cloud rate limit.
    - **Writes.** Every Hue command is a Zigbee transmission and a bulb NVRAM
      write, on a mesh shared by every light in the house. This cost is invisible
      to a wall-clock model, and ignoring it did real damage: an Exterior Front
      show at ~40s steps wrote its two outdoor bulbs **924 times each** over two
      nights, against a house-wide baseline of 15-42 Hue writes PER DAY. Scenes
      then started applying to only some lights and a scheduled off left lights
      on — the classic signature of a congested mesh.

    So a show that touches Hue bulbs floors at LIGHTSHOW_HUE_MIN_INTERVAL_S. At
    60s that is still ~1,440 writes per bulb per day, which is why the panel also
    states the number outright rather than leaving it to be discovered."""
    floor = max(LIGHTSHOW_MIN_INTERVAL_S,
                int(math.ceil(_lightshow_step_cost(cells, palette_size)))
                + LIGHTSHOW_INTERVAL_HEADROOM_S)
    if any(c["kind"] == "hue" for c in cells):
        floor = max(floor, LIGHTSHOW_HUE_MIN_INTERVAL_S)
    return floor


def _lightshow_should_full(rt: dict, keys: list) -> bool:
    """Repaint EVERY cell this frame? Only on a genuine resync.

    v3.40.1 made this "whenever a full repaint is cheap", measuring cheapness in
    SECONDS. That was the wrong unit. A repaint is cheap in time and expensive in
    writes, and writes are what wear a Zigbee mesh — see `_lightshow_floor`. The
    correctness problem it was solving is now handled by re-asserting one step's
    worth of changes (`_lightshow_write_set`) instead of the whole room."""
    return (rt.get("cells") != keys                        # the room changed
            or rt.get("frame_map") is None                 # first paint of a run
            or time.time() - (rt.get("last_full") or 0) >= LIGHTSHOW_RESYNC_S)


def _lightshow_write_set(desired: dict, prev: dict, prev_changed: set,
                         full: bool) -> tuple:
    """Which cells this frame actually writes.

    A send can silently not land — Govee LAN is unacknowledged UDP and a Hue 200
    only means the bridge *queued* it — and `frame_map` records what we MEANT to
    send. A pure diff therefore never retries a lost command, which is what left
    two lights wearing the accent (v3.40.1).

    The answer is not to repaint the room every step; that cost 924 writes per
    bulb in two nights. It is to **re-assert exactly the previous step's writes,
    once**. A command that didn't land is corrected one step later, and the cost
    is one extra write per changed cell rather than one per cell in the room —
    for Accent, 4 writes a step instead of 12, and it self-heals just as fast.

    Returns (write, changed). The re-assert set must be what genuinely CHANGED,
    never simply what was written: after a full repaint every cell was written,
    and feeding that back would make the next step write the whole room too — and
    the one after that, forever. A full repaint therefore hands back an empty
    re-assert set, because it has already asserted everything, and a cell whose
    send failed is dropped from `frame_map` and so reappears in `changed` on its
    own."""
    changed = {k for k, v in desired.items() if prev.get(k) != v}
    if full:
        return set(desired), set()
    return changed | (prev_changed & desired.keys()), changed


def _lightshow_interval(show: dict, cells: list[dict], palette_size: int) -> int:
    """The interval actually used: the user's, floored by what a step costs."""
    want = int(show.get("interval_s") or LIGHTSHOW_DEFAULTS["interval_s"])
    return max(_lightshow_floor(cells, palette_size),
               min(LIGHTSHOW_MAX_INTERVAL_S, want))


def _lightshow_pattern(show: dict, geometry: str) -> str:
    """The pattern this room will actually run.

    Switching a room from Line to Floor Plan in the map can leave a show holding
    a pattern that no longer suits it (a Comet needs a run to travel). Rather
    than refuse to start, fall back to one that fits and say so — the alternative
    is a show that silently stops working after an unrelated layout edit."""
    want = show.get("pattern") or lightshow.DEFAULT_PATTERN
    if lightshow.pattern_ok(want, geometry):
        return want
    return lightshow.fallback_pattern(geometry)


# A room showing ONE solid color becomes this many tonal shades when animated.
# A Walk over a single color is a still picture; the shades are the same ones the
# Scenes panel's "shades" fill uses, so it still reads as that color.
LIGHTSHOW_SHADES_FROM_ONE = 5


def _room_current_colors(room_name: str) -> tuple:
    """The colors a room is showing RIGHT NOW, as a palette a show can animate.

    This is the answer to the awkward part of the panel (v3.52.0). The reason to
    start a show is almost never "pick me a fresh palette" — it's "the look I set
    earlier should move now". `room_last_applied` already holds what was set,
    including a scene's resolved swatches, so the show reads the room instead of
    asking the user to rebuild it.

    A show that is already running recorded ITSELF there, with the pool it drew,
    so re-resolving mid-run returns the same colors rather than drifting.

    Returns ([], "Nothing on") when there is nothing to animate — a room that is
    off, or showing a storm. Painting that room would be inventing a look nobody
    asked for, so the panel refuses to start instead."""
    entry = (config.get("room_last_applied", {}) or {}).get(room_name) or {}
    cols = [tuple(int(v) for v in c[:3]) for c in (entry.get("swatches") or [])
            if isinstance(c, (list, tuple)) and len(c) >= 3]
    if not cols and entry.get("kelvin"):
        # A white is recorded as a Kelvin, not swatches; it's still a color.
        cols = [tuple(kelvin_to_rgb(int(entry["kelvin"])))]
    if not cols:
        return [], "Nothing on"
    # A running show records ITSELF here, so re-resolving wrapped its label again
    # every restart: "Lightshow · Accent · Lightshow · Accent · My Colors", growing
    # without bound (v3.53.2). Peel those wrappers off and keep the look the colors
    # actually came from. (`re` is not imported at module level here.)
    label = entry.get("label") or "What's on now"
    # "Light Show · " since v3.56.0; records written before that say "Lightshow · ".
    prefix = next((p for p in ("Light Show · ", "Lightshow · ") if label.startswith(p)), None)
    while prefix:
        rest = label[len(prefix):]
        if " · " not in rest:
            break                    # "Light Show · Walk" — no look name to recover
        label = rest.split(" · ", 1)[1]
        prefix = next((p for p in ("Light Show · ", "Lightshow · ") if label.startswith(p)), None)
    if len(cols) == 1:
        return [tuple(c) for c in _tonal_shades(*cols[0], LIGHTSHOW_SHADES_FROM_ONE)], label
    return cols, label


def _lightshow_pool(room_name: str, show: dict, rt: dict, rng=None) -> tuple:
    """(colors, label) actually used this step — the palette AFTER the user's
    role ordering (see lightshow.apply_color_order).

    Palette hop is exempt: it draws a different palette every step, so an order
    stored against one of them means nothing."""
    raw, label = _lightshow_palette(room_name, show, rt, rng)
    pool = raw if show.get("pattern") == "hop" else lightshow.apply_color_order(raw, show.get("color_order"))
    # Look-alikes merged (v3.61.0): a show trading two colors a bulb shows as one
    # changes nothing anyone can see. Kept as-is if merging would leave one color —
    # a show needs two, and the panel says what it's working with.
    merged = lightshow.led_distinct(list(pool))
    return (merged if len(merged) >= 2 else pool), label


def _lightshow_palette(room_name: str, show: dict, rt: dict, rng=None) -> tuple:
    """(colors, label) as the palette itself defines them, before any ordering.
    This is what the role editor shows you, so its swatches keep their original
    index no matter how they have been rearranged.

    Palette hop redraws every step — that IS the pattern. Every other pattern
    draws ONCE per run and keeps it, so picking three palettes means "surprise me
    with one of these tonight" rather than a look that changes underneath the
    pattern you chose."""
    src = show.get("source")
    if src == "current":
        # Resolved live rather than frozen into `colors` at save time, so a room
        # that is restored after a restart animates what it is actually showing.
        return _room_current_colors(room_name)
    if src == "custom":
        cols = [tuple(int(v) for v in c[:3]) for c in (show.get("colors") or [])
                if isinstance(c, (list, tuple)) and len(c) >= 3]
        return cols, "Custom colors"
    if src == "favorites":
        cols = [tuple(int(v) for v in c[:3])
                for c in (config.get("favorites") or DEFAULT_FAVORITES)
                if isinstance(c, (list, tuple)) and len(c) >= 3]
        return cols, "My colors"
    candidates = [p for p in (palettes.by_name(n) for n in (show.get("palettes") or [])) if p]
    if not candidates:
        return [], "No palette"
    if show.get("pattern") == "hop" or not rt.get("palette_name"):
        chosen = palettes.pick(candidates, avoid=rt.get("palette_name"), rng=rng)
        rt["palette_name"] = chosen["name"]
        return list(chosen["colors"]), chosen["name"]
    held = palettes.by_name(rt["palette_name"]) or candidates[0]
    return list(held["colors"]), held["name"]


def _lightshow_dim(rgb, level: float):
    """A segment carries no brightness of its own (a cloud_v2 segment call is
    color-only), so a resting segment is dimmed in RGB. Gamma-corrected via the
    same helper the razer bulk path uses, so 15% looks like 15%."""
    if level >= 1.0:
        return (int(rgb[0]), int(rgb[1]), int(rgb[2]))
    if level <= 0:
        return (0, 0, 0)
    return _scale_colors([(int(rgb[0]), int(rgb[1]), int(rgb[2]))],
                         max(1, int(round(level * 100))))[0]


def _lightshow_units(cells: list[dict]) -> list[list[int]]:
    """Cell indices grouped by DEVICE, in room order (v3.55.0).

    The room's pattern runs over UNITS — one Hue light, one whole Govee device,
    or one segmented light ENTIRE — not over every segment. A segmented light is
    one thing in the room, not seven things: Shuffle dealing its segments
    independently reads as noise rather than a pattern, and Accent spends seven
    steps inside one light before it moves on. Grouping by device key (rather
    than assuming segments are contiguous) also survives a light whose segments
    were dragged apart on the map."""
    units: list[list[int]] = []
    seen: dict = {}
    for i, c in enumerate(cells):
        dev = c["device"]
        if dev in seen:
            units[seen[dev]].append(i)
        else:
            seen[dev] = len(units)
            units.append([i])
    return units


def _lightshow_expand(cells: list[dict], units: list[list[int]], unit_frame: list,
                      colors: list, step: int) -> list:
    """The per-cell frame, from the per-unit one (v3.55.0).

    A single light takes its unit's color. A SEGMENTED device ignores that color
    and shows the palette repeating along its segments, sliding one segment per
    step — `colors[(u + j + step) % k]`. So a segmented light always shows that
    repeat (A B C A B C A becoming B C A B C A B) no matter which pattern is
    running, while single lights do whatever the pattern says. That is the rule
    this room was asked for.

    It keeps the unit's LEVEL, so the pattern still controls that light's
    brightness — Alternate can rest it, Comet can hold it at the base level.

    Under Walk the two halves agree exactly rather than merely coexisting: Walk
    gives unit `u` the color `(u + step)`, so `(u + j + step)` continues the
    room's own sequence straight through its segments."""
    k = len(colors)
    out: list = [None] * len(cells)
    for u, idxs in enumerate(units):
        r, g, b, level = unit_frame[u]
        if cells[idxs[0]]["kind"] != "segment":
            out[idxs[0]] = (r, g, b, level)
            continue
        for j, ci in enumerate(idxs):
            c = colors[(u + j + step) % k]
            out[ci] = (c[0], c[1], c[2], level)
    return out


async def _lightshow_paint(room_name: str, show: dict, cells: list[dict],
                           frame: list, write: set, seed: bool = False,
                           hue_sent: Optional[dict] = None,
                           hue_hist: Optional[dict] = None) -> set:
    """A frame's Hue writes get no early repeats (v3.61.1): the show re-sends a
    missed step itself, and repeating every step would double its Zigbee traffic."""
    with hue_no_echo_scope():
        return await _lightshow_paint_frame(room_name, show, cells, frame, write, seed,
                                            hue_sent, hue_hist)


async def _lightshow_paint_frame(room_name: str, show: dict, cells: list[dict],
                                 frame: list, write: set, seed: bool = False,
                                 hue_sent: Optional[dict] = None,
                                 hue_hist: Optional[dict] = None) -> set:
    """Put one frame on the lights. Returns the cell keys that FAILED to send.

    The caller drops those from its record of what's painted, so the next frame
    retries them instead of believing a command landed because it was issued.
    That only catches errors we can see — a Govee LAN send is unacknowledged UDP
    and a Hue 200 only means "queued" — which is exactly why the real defense is
    `_lightshow_should_full` repainting everything whenever that's affordable.

    No Hue verify-and-repair here, deliberately: it compares only `on` and `bri`,
    never color (the bridge gamut-clamps, so comparing color re-repairs forever),
    and a show's whole content is color. Re-asserting the frame is the cheaper
    and more direct answer."""
    bri = max(1, min(100, int(show.get("brightness") or 80)))
    failed: set = set()
    desired = {c["key"]: tuple(frame[i]) for i, c in enumerate(cells)}

    def moved(key):
        return key in write

    # Hue first: instant, and the bulk guard keeps each light from booking its
    # own read-back for the length of the frame.
    hue_cells = [c for c in cells if c["kind"] == "hue" and moved(c["key"])]
    if hue_cells:
        _in_bulk_hue.set(True)
        try:
            for c in hue_cells:
                r, g, b, level = desired[c["key"]]
                try:
                    if level <= 0:
                        res = await control_hue_light(HueLightStateRequest(
                            light_id=c["light_id"], on=False))
                    else:
                        res = await control_hue_light(HueLightStateRequest(
                            light_id=c["light_id"], on=True, r=int(r), g=int(g), b=int(b),
                            brightness=max(1, min(254, round(bri * level * 254 / 100)))))
                    if not (res or {}).get("success"):
                        failed.add(c["key"])
                        if hue_sent is not None:
                            hue_sent.pop(str(c["light_id"]), None)
                    elif hue_sent is not None:
                        # Exactly what went to the bridge, and the light's write
                        # count right after it — see _lightshow_outside_change.
                        st = (res or {}).get("state") or {}
                        hue_sent[str(c["light_id"])] = (st, hue_write_seq(c["light_id"]))
                        if hue_hist is not None:
                            # Recent sends, so a bulb that missed a step is
                            # recognized as showing one of OURS (v3.57.1).
                            h = hue_hist.setdefault(str(c["light_id"]), [])
                            h.append(st)
                            del h[:-LIGHTSHOW_HUE_HISTORY]
                except Exception as e:
                    log.warning("Lightshow %r: hue %s failed: %s", room_name, c["light_id"], e)
                    failed.add(c["key"])
                    if hue_sent is not None:
                        hue_sent.pop(str(c["light_id"]), None)
                # Paced (v3.57.1). Back to back, nine bulbs went out in under a
                # second — the bridge's whole ~10 commands/second — and bulbs
                # missed steps. Missing one is harmless now (it is re-sent), but
                # not provoking it is better.
                await asyncio.sleep(LIGHTSHOW_HUE_GAP_S)
        finally:
            _in_bulk_hue.set(False)

    # Whole Govee devices: fast LAN, lightly staggered.
    for c in [c for c in cells if c["kind"] == "govee" and moved(c["key"])]:
        r, g, b, level = desired[c["key"]]
        try:
            if level <= 0:
                await control_govee(GoveeCommandRequest(ip=c["ip"], mac=c["mac"], on=False))
            else:
                await control_govee(GoveeCommandRequest(
                    ip=c["ip"], mac=c["mac"], on=True, r=int(r), g=int(g), b=int(b),
                    brightness=max(1, min(100, round(bri * level)))))
        except Exception as e:
            log.warning("Lightshow %r: govee %s failed: %s", room_name, c["ip"], e)
            failed.add(c["key"])
        await asyncio.sleep(SCENE_GOVEE_STAGGER_S)

    seg_by_dev: dict = {}
    for c in cells:
        if c["kind"] == "segment":
            seg_by_dev.setdefault(c["device"], []).append(c)

    # Seeding paints each cloud_v2 device a single whole-device color, which is
    # the only place the show's brightness reaches a segmented device (segment
    # calls are color-only — the same trick _build_palette_scene uses). It is
    # deliberately NOT tied to `full` any more: now that a cheap room repaints
    # fully every step, seeding with it would flash the strip solid every step.
    # Brightness doesn't drift on its own, and any edit restarts the show, so the
    # first paint of a run (and a change to the cell list) is enough.
    if seed:
        for dev, group in seg_by_dev.items():
            if group[0]["protocol"] == "razer":
                continue                 # brightness rides in the bulk packet
            mid = desired[group[len(group) // 2]["key"]]
            try:
                await control_govee(GoveeCommandRequest(
                    ip=group[0]["ip"], mac=group[0]["mac"], on=True,
                    r=int(mid[0]), g=int(mid[1]), b=int(mid[2]), brightness=bri))
            except Exception as e:
                log.warning("Lightshow %r: seed %s failed: %s", room_name, group[0]["ip"], e)
        if seg_by_dev:
            await asyncio.sleep(SCENE_HOLD_S)

    first = True
    for dev, group in seg_by_dev.items():
        if group[0]["protocol"] == "razer":
            # The razer wire protocol carries the WHOLE strip in one packet, so
            # there is nothing to diff — and re-sending it every frame is also
            # what keeps razer mode from timing out at 60s.
            colors = [(0, 0, 0)] * group[0]["count"]
            for c in group:
                r, g, b, level = desired[c["key"]]
                colors[c["idx"]] = _lightshow_dim((r, g, b), level)
            try:
                await control_govee_segments_bulk(GoveeSegmentsBulkRequest(
                    ip=group[0]["ip"], sku=group[0]["sku"],
                    colors=[list(c) for c in colors], brightness=bri))
            except Exception as e:
                log.warning("Lightshow %r: razer %s failed: %s", room_name, group[0]["ip"], e)
                failed.update(c["key"] for c in group)
            continue
        by_color: dict = {}
        for c in group:
            if not moved(c["key"]):
                continue
            r, g, b, level = desired[c["key"]]
            by_color.setdefault(_lightshow_dim((r, g, b), level), []).append(c["idx"])
        for color, idxs in by_color.items():
            if not first:
                await asyncio.sleep(SCENE_SEG_STAGGER_S)
            first = False
            try:
                res = await control_govee_segments_multi(GoveeSegmentsMultiRequest(
                    ip=group[0]["ip"], sku=group[0]["sku"], device_mac=group[0]["mac"],
                    segments=idxs, r=color[0], g=color[1], b=color[2]))
                if not (res or {}).get("success"):
                    failed.update(f"{dev}#{i}" for i in idxs)
            except Exception as e:
                log.warning("Lightshow %r: segments %s failed: %s", room_name, group[0]["ip"], e)
                failed.update(f"{dev}#{i}" for i in idxs)

    if failed:
        log.warning("Lightshow %r: %d cell(s) did not take, retrying next step",
                    room_name, len(failed))
    return failed


async def _lightshow_external_off(room_name: str, cells: list[dict],
                                  prev_map, skip: Optional[set] = None) -> bool:
    """Has something outside LightEmUp turned this room off?

    Google Home, the Hue app and the Govee app all drive these lights and the hub
    never hears about it (the same reality `/api/rooms/status` exists for). Say
    "turn off the living room lights" to a speaker and the room goes dark — then
    the show's next frame paints it, and the lights come back on a few seconds
    later. That reads as the house fighting you, and it is the single most
    annoying thing a background loop can do.

    So each frame asks the bridge, ONCE, before painting anything: are the lights
    this show most recently lit now off? One GET covers every light in the house
    regardless of count, which at a 20s+ cadence is nothing.

    Precision matters more than coverage here, because a false positive stops a
    show the user wanted:
    - Only cells the show LIT are considered. Alternate deliberately rests half
      the room at level 0, and those must not count as evidence of anything.
    - Unreachable lights are skipped — a bulb on a flipped wall switch reports
      `on: false` forever and is not a statement about the room.
    - ANY lit light still on ⇒ not an external off. A bridge that can't be read,
      or a room with no Hue lights at all, returns False: "can't tell" must never
      become "stop".

    **Known gap:** a Govee-only room can't be checked this way. LAN devStatus is a
    blocking sequential read that holds port 4002, which is not something to do on
    every frame of every show. The same gap exists in `_room_status`, and for the
    same reason.

    **`skip`** excludes cells this frame just wrote, and it is what makes the
    POST-PAINT call work at all (v3.42.1). An off landing mid-paint turns the room
    dark, and then our remaining writes light some of it back up — so the lights we
    wrote *after* the off report "on" and the all-must-be-off rule can never fire.
    The cells we did NOT touch this frame are clean witnesses: the show lit them on
    an earlier frame and nothing inside LightEmUp has touched them since, so if
    they are dark now, something outside did that. Excluding our own fresh writes
    is the difference between catching the override and being blinded by it.

    A full repaint leaves no witnesses, so that frame simply isn't judged."""
    if not prev_map:
        return False                     # nothing painted yet — nothing to judge
    lit = [c for c in cells if c["kind"] == "hue"
           and (prev_map.get(c["key"]) or (0, 0, 0, 0.0))[3] > 0
           and not (skip and c["key"] in skip)]
    if not lit:
        return False
    ip, username = config.get("hue_bridge_ip"), config.get("hue_username")
    if not (ip and username):
        return False
    try:
        lights = await get_hue_lights(ip, username)
    except Exception as e:
        log.debug("Lightshow %r: bridge read failed, assuming nothing changed (%s)",
                  room_name, e)
        return False
    if not lights:
        return False                     # a bridge returning nothing proves nothing
    actual = {l["id"]: (l.get("state") or {}) for l in lights}
    judged = 0
    for c in lit:
        st = actual.get(str(c["light_id"]))
        if not st or st.get("reachable") is False:
            continue
        if st.get("on"):
            return False
        judged += 1
    return judged > 0


async def _lightshow_wait(stop: "asyncio.Event", nudge: "asyncio.Event",
                          timeout: float) -> str:
    """Sleep, but wake early for a stop or a "next step". Returns why it woke:
    "stop" | "nudge" | "timeout".

    Factored out because the loop now waits TWICE per frame (a short window right
    after painting, then the rest of the interval) and both must stay
    interruptible. A plain `asyncio.sleep` for the first slice made the panel's
    Next-step button do nothing for four seconds — caught by the test suite."""
    waiters = [asyncio.ensure_future(stop.wait()), asyncio.ensure_future(nudge.wait())]
    try:
        await asyncio.wait(waiters, timeout=timeout,
                           return_when=asyncio.FIRST_COMPLETED)
    finally:
        for w in waiters:
            w.cancel()
    if stop.is_set():
        return "stop"
    if nudge.is_set():
        return "nudge"
    return "timeout"


async def _lightshow_restore_off(room_name: str, cells: list[dict], painted):
    """Put back the off we just overrode.

    Detection means the user asked for this room off and our frame turned some of
    it back on. Stopping the show is necessary but not sufficient — the lights we
    lit are still lit. Restoring is bounded to exactly the cells THIS show
    painted, which is the narrowest action that honors what was actually asked
    for, and it is a no-op on anything already off."""
    done_devices = set()
    for c in cells:
        if not (painted.get(c["key"]) or (0, 0, 0, 0.0))[3] > 0:
            continue
        try:
            if c["kind"] == "hue":
                await control_hue_light(HueLightStateRequest(
                    light_id=c["light_id"], on=False))
            elif c["device"] not in done_devices:
                # A segmented device has no per-segment off; the whole device is
                # the unit, so one command covers all of its cells.
                done_devices.add(c["device"])
                await control_govee(GoveeCommandRequest(
                    ip=c["ip"], mac=c["mac"], on=False))
        except Exception as e:
            log.warning("Lightshow %r: could not restore off for %s: %s",
                        room_name, c["key"], e)


def _xy_of(st: dict):
    xy = (st or {}).get("xy")
    if isinstance(xy, (list, tuple)) and len(xy) == 2:
        return (float(xy[0]), float(xy[1]))
    return None


def _xy_near(a, b) -> bool:
    return max(abs(a[0] - b[0]), abs(a[1] - b[1])) <= HUE_XY_TOLERANCE


def _lightshow_judge_light(sent: dict, hist: list, seen: dict, cur: dict) -> tuple:
    """("ok" | "missed" | "outside", why) for one Hue light in a running show.

    **A bulb that isn't showing the show's last send is usually the show's own
    fault** (v3.57.1). A step fires one command per bulb in quick succession, and a
    Zigbee command can be lost after the bridge has answered 200; the bulb then
    keeps the show's PREVIOUS step. v3.56.1 read that as "changed outside
    LightEmUp" and stopped a Walk in the Living Room after 26 minutes — with the
    bulbs left in a mix of exactly the show's two colors, in the wrong places,
    which nothing outside would ever produce.

    So a mismatch is only "outside" when the bulb shows something this show has
    NOT recently sent it:
      - a white (color-temperature mode) — a light show only ever sends colors;
      - a level none of its recent sends had;
      - on/off the recent sends never asked for;
      - a color that is neither the last send, nor any recent one.
    Anything the show itself sent recently is a MISSED step: re-send, don't stop.

    `hist` is this light's recent sends, newest last. `seen` maps a sent xy to the
    xy the bridge reported for it on THIS bulb — the bridge clamps each color into
    the bulb's gamut, so a pure green can read back ~0.2 away from what was asked.
    A settled reading is recorded only when it isn't better explained by another
    of the show's colors, so a missed step can never become a baseline."""
    want_on = bool(sent.get("on", True))
    cur_on = bool(cur.get("on"))
    if cur_on != want_on:
        if any(bool(h.get("on", True)) == cur_on for h in hist):
            return "missed", "on/off"
        return "outside", "turned off" if want_on else "turned on"
    if not want_on:
        return "ok", None
    # A white first: "Incandescent" changes the level too, and "set to a white" is
    # the reason a person recognizes. Never a missed step — the show sends no whites.
    if "xy" in sent and cur.get("color_mode") == "ct":
        return "outside", "set to a white"
    cur_bri = cur.get("brightness")
    if "bri" in sent and cur_bri is not None:
        if abs(int(cur_bri) - int(sent["bri"])) > HUE_VERIFY_BRI_TOLERANCE:
            if any(h.get("bri") is not None
                   and abs(int(cur_bri) - int(h["bri"])) <= HUE_VERIFY_BRI_TOLERANCE
                   for h in hist):
                return "missed", "brightness"
            return "outside", "brightness changed"
    key, cxy = _xy_of(sent), _xy_of(cur)
    if key and cxy and cur.get("color_mode") == "xy":
        base = seen.get(key)
        if (base and _xy_near(cxy, base)) or _xy_near(cxy, key):
            if not base:
                seen[key] = cxy
            return "ok", None
        # Not this send's color. One of the show's OTHER recent colors on this bulb?
        for h in hist:
            hk = _xy_of(h)
            if hk and hk != key and (_xy_near(cxy, hk)
                                     or (seen.get(hk) and _xy_near(cxy, seen[hk]))):
                return "missed", "color"
        if not base:
            # First reading of this color on this bulb, far from what was sent and
            # from every other show color: the bridge's gamut clamp. Learn it.
            seen[key] = cxy
            return "ok", None
        return "outside", "color changed"
    return "ok", None


async def _lightshow_outside_change(room_name: str, cells: list[dict], rt: dict,
                                    skip: Optional[set] = None) -> list:
    """Hue lights in this show that something OUTSIDE LightEmUp has changed (v3.56.1).

    Reported: the Living Room was running a red/yellow light show when Google Home
    set it to Incandescent. The show only ever checked for an OFF, so it carried
    on, and every 15 minutes its full resync repainted every bulb red or yellow
    again. The rule now is the one asked for: **any light proven changed from
    outside stops the show.** One bridge GET covers the whole house.

    "Proven" is the operative word (v3.57.1): a bulb that merely MISSED one of the
    show's own steps is re-sent, not blamed — see `_lightshow_judge_light`. Missed
    steps are dropped from `rt["frame_map"]` so the next frame writes them even
    under a diffing mode like Swap, and they are counted in Delivery health
    (`record_repair`), because a lost Zigbee command is exactly what that card is for.

    A light is judged only against the show's OWN sends to it (`rt["hue_sent"]`:
    the state dict and the light's `hue_write_seq` just after; `rt["hue_hist"]`:
    recent sends). If LightEmUp has written that light since — the room's
    brightness slider, a verify repair — the count has moved, so it is skipped
    rather than blamed: something inside the app is never evidence of something
    outside it.

    `skip` leaves out the lights this frame just wrote: four seconds after a send
    a bulb may not have caught up. Unreachable lights and an unreadable bridge
    prove nothing and return nothing.

    Govee lights can't be read back (see _lightshow_external_off), so a change that
    touches ONLY Govee lights is still invisible here."""
    sent_by = rt.get("hue_sent") or {}
    judged = [c for c in cells if c["kind"] == "hue"
              and str(c["light_id"]) in sent_by
              and not (skip and c["key"] in skip)]
    if not judged:
        return []
    lights = await _hue_states_by_id()
    if not lights:
        return []
    seen_all = rt.setdefault("hue_seen", {})
    hist_all = rt.setdefault("hue_hist", {})
    frame_map = rt.get("frame_map") or {}
    changed, missed = [], []
    for c in judged:
        lid = str(c["light_id"])
        sent, seq = sent_by[lid]
        if hue_write_seq(lid) != seq:
            sent_by.pop(lid, None)        # LightEmUp wrote it since; not ours to judge
            seen_all.pop(lid, None)
            hist_all.pop(lid, None)
            continue
        cur = lights.get(lid)
        if not cur or cur.get("reachable") is False:
            continue
        verdict, why = _lightshow_judge_light(
            sent, hist_all.get(lid) or [sent], seen_all.setdefault(lid, {}), cur)
        name = cur.get("name") or c["label"]
        if verdict == "outside":
            changed.append({"light_id": lid, "name": name, "why": why, "state": cur,
                            "sent": {k: sent.get(k) for k in ("on", "bri", "xy")}})
        elif verdict == "missed":
            missed.append(name)
            frame_map.pop(c["key"], None)     # the next frame re-sends it
            record_repair(c["key"], name, why if why != "on/off" else "on")
    if missed:
        log.info("Lightshow %r: %d light(s) missed a step (%s) — re-sending on the "
                 "next one", room_name, len(missed), ", ".join(missed[:5]))
    return changed


async def _lightshow_adopt_outside(room_name: str, cells: list[dict], wrote: set,
                                   changed: list):
    """Put the outside command back on the lights this frame just painted over.

    A command that lands while a frame is painting is overwritten on every light
    the frame reaches afterwards. The lights the frame did NOT touch show what was
    asked for, so when they all agree — "Incandescent" on the whole room — copy
    that onto the Hue lights we just wrote. If they disagree we can't know what was
    meant for the others, and they are left alone rather than guessed at."""
    ip, username = config.get("hue_bridge_ip"), config.get("hue_username")
    if not (ip and username) or not wrote:
        return
    def look(st):
        if not st.get("on"):
            return ("off",)
        if st.get("color_mode") == "ct" and st.get("color_temp") is not None:
            return ("ct", int(st["color_temp"]), int(st.get("brightness") or 254))
        xy = st.get("xy") or []
        if len(xy) == 2:
            return ("xy", round(xy[0], 2), round(xy[1], 2), int(st.get("brightness") or 254))
        return None
    looks = {look(ch["state"]) for ch in changed}
    if len(looks) != 1 or None in looks:
        log.info("Lightshow %r: the outside change differs light to light — "
                 "leaving the lights this frame painted as they are", room_name)
        return
    kind = next(iter(looks))
    changed_ids = {ch["light_id"] for ch in changed}
    body = ({"on": False} if kind[0] == "off"
            else {"on": True, "ct": kind[1], "bri": kind[2]} if kind[0] == "ct"
            else {"on": True, "xy": list(changed[0]["state"]["xy"]), "bri": kind[3]})
    for c in cells:
        if c["kind"] != "hue" or c["key"] not in wrote or str(c["light_id"]) in changed_ids:
            continue
        state = hue_supported_state(c["light_id"], dict(body))
        if not state:
            continue
        try:
            if await set_hue_light_state(ip, username, c["light_id"], state):
                record_hue_state(c["light_id"], state)
        except Exception as e:
            log.warning("Lightshow %r: could not put the outside setting back on %s: %s",
                        room_name, c["light_id"], e)


def _lightshow_note_outside_stop(room_name: str, reason: str):
    """Say WHY a show stopped itself, and give the room's status back its eyes.

    The reason is stored on the show and served in its status, so the panel can
    say "stopped: changed outside LightEmUp" instead of the show simply not
    running. The scene record's `animated` exemption (v3.56.0) is dropped: it
    told /api/rooms/status to ignore these lights because the show was moving
    them, and now something else is — the room should read "Changed since"."""
    show = config.setdefault("lightshows", {}).setdefault(room_name, {})
    show["stopped_reason"] = reason
    show["stopped_at"] = _now_iso()
    entry = (config.get("room_last_applied", {}) or {}).get(room_name)
    if entry:
        entry.pop("animated", None)
    schedule_save()


async def _lightshow_stop_for_outside(room_name: str, cells: list[dict], changed: list,
                                      wrote: Optional[set] = None):
    names = ", ".join(sorted({ch["name"] for ch in changed})[:4])
    whys = ", ".join(sorted({ch["why"] for ch in changed}))
    log.info("Lightshow %r: %s changed outside LightEmUp (%s) — stopping the show "
             "and leaving the lights as they were set", room_name, names, whys)
    # The evidence, per light (v3.57.1): what the show last sent and what the
    # bridge reports now. The first false stop could only be diagnosed by
    # reconstructing this from scratch; the next one shouldn't need to be.
    for ch in changed:
        st = ch["state"]
        log.info("Lightshow %r:   %s — %s; sent %s; now on=%s bri=%s mode=%s xy=%s ct=%s",
                 room_name, ch["name"], ch["why"], ch.get("sent"), st.get("on"),
                 st.get("brightness"), st.get("color_mode"), st.get("xy"),
                 st.get("color_temp"))
    if wrote:
        await _lightshow_adopt_outside(room_name, cells, wrote, changed)
    _lightshow_note_outside_stop(room_name, f"{names} changed outside LightEmUp ({whys})")
    _lightshow_disable(room_name, forget_segments=True)
    publish_event("lightshow", room=room_name, running=False)


def _lightshow_disable(room_name: str, forget_segments: bool = False) -> bool:
    """Flip the persisted `enabled` flag off. Separate from stopping the task so
    the loop can retire itself (nothing left to animate) and have that survive a
    restart instead of coming straight back.

    `forget_segments` is for the show retiring ITSELF (something else changed or
    switched off the room): the saved segment colors are dropped, as any end
    other than a stop by hand drops them (v3.62.0)."""
    if forget_segments:
        _lightshow_forget_segments(room_name)
    show = (config.get("lightshows", {}) or {}).get(room_name)
    if not show or not show.get("enabled"):
        return False
    show["enabled"] = False
    schedule_save()
    return True


async def _lightshow_loop(room_name: str):
    stop = _lightshow_stops[room_name]
    nudge = _lightshow_nudges[room_name]
    rt = _lightshow_runtime.setdefault(room_name, {})
    # Suppress the per-call device events for this task's context: a frame drives
    # up to a dozen devices, and each one publishing would have every open
    # browser reload the world several times a minute, forever. One `lightshow`
    # event per frame instead (exempt from suppression by type), which the
    # frontend answers with a lights-only refresh.
    _suppress_publish.set(True)
    step, frames = 0, 0
    try:
        while not stop.is_set():
            show = _lightshow_cfg(room_name)
            cells = _lightshow_cells(room_name, show)
            colors, pool_label = _lightshow_pool(room_name, show, rt)
            if not cells or not colors:
                log.warning("Lightshow %r: %d cells, %d colors — nothing to animate, stopping",
                            room_name, len(cells), len(colors))
                _lightshow_disable(room_name, forget_segments=True)
                publish_event("lightshow", room=room_name, running=False)
                return
            # Before painting anything: did someone turn this room off without
            # going through LightEmUp? Repainting over that is what makes a voice
            # command look like it didn't work.
            if await _lightshow_external_off(room_name, cells, rt.get("frame_map")):
                log.info("Lightshow %r: room was turned off outside LightEmUp "
                         "(voice assistant / vendor app) — stopping the show",
                         room_name)
                _lightshow_note_outside_stop(room_name, "The room was turned off outside LightEmUp")
                _lightshow_disable(room_name, forget_segments=True)
                publish_event("lightshow", room=room_name, running=False)
                return
            # ANY light changed from outside — a white, a level, a color, one
            # light switched off — stops the show too (v3.56.1). Before this only
            # a whole-room OFF did, so "set the living room to Incandescent"
            # was painted back over, a light at a time.
            outside = await _lightshow_outside_change(room_name, cells, rt)
            if outside:
                await _lightshow_stop_for_outside(room_name, cells, outside)
                return

            keys = [c["key"] for c in cells]
            interval = _lightshow_interval(show, cells, len(colors))
            full = _lightshow_should_full(rt, keys)
            # The whole-device brightness seed is a solid flash, so it belongs to
            # the first paint of a run only — not to every resync.
            seed = rt.get("frame_map") is None or rt.get("cells") != keys
            geometry = _lightshow_geometry(room_name)
            units = _lightshow_units(cells)
            unit_frame = lightshow.plan_frame(
                _lightshow_pattern(show, geometry),
                [cells[ix[0]].get("pos") or (0.0, 0.0) for ix in units],
                colors, step, opts=show, prev=rt.get("frame_list"),
                geometry=geometry)
            # `frame_list` stays the UNIT frame: Swap mutates the previous
            # arrangement, and its arrangement is the one over units.
            frame = _lightshow_expand(cells, units, unit_frame, colors, step)
            desired = {c["key"]: tuple(frame[i]) for i, c in enumerate(cells)}
            write, changed = _lightshow_write_set(
                desired, rt.get("frame_map") or {}, rt.get("changed") or set(), full)
            failed = await _lightshow_paint(room_name, show, cells, frame, write, seed,
                                            hue_sent=rt.setdefault("hue_sent", {}),
                                            hue_hist=rt.setdefault("hue_hist", {}))

            rt.update({
                "frame_list": unit_frame,
                # A cell we could not send is NOT recorded as painted, so the next
                # frame's diff retries it rather than trusting an intent.
                "frame_map": {k: v for k, v in desired.items() if k not in failed},
                # What genuinely moved this step, so the next frame can
                # re-assert it once and catch a command that never landed.
                "changed": changed - failed,
                "cells": keys,
                "step": step,
                "palette": pool_label,
                "interval_s": interval,
                "writes": len(write),
                "next_at": time.time() + interval,
            })
            if full:
                rt["last_full"] = time.time()
            publish_event("lightshow", room=room_name, running=True, step=step,
                          palette=pool_label, interval_s=interval,
                          next_at=int(rt["next_at"] * 1000))

            step += 1
            frames += 1

            # The wait is in TWO parts. The first is a short window right after
            # painting, and it exists because the top-of-loop check can only see
            # an off that arrived while the show was ASLEEP. An off landing in the
            # half-second the show is *painting* gets overwritten, and our own
            # writes then mask it for the rest of the interval — which is how a
            # voice command produced "the globe came back on a few seconds later"
            # and "the hex flashed on, then off again".
            #
            # Looking again a few seconds later is a STRONGER signal than the
            # sleeping-case check: we set these lights on moments ago and nothing
            # inside LightEmUp has touched them since, so a bridge that now reports
            # them off can only mean something outside did it.
            watch = min(LIGHTSHOW_POST_PAINT_CHECK_S, interval) if write else 0.0
            woke = await _lightshow_wait(stop, nudge, watch) if watch else "timeout"
            if watch and woke == "timeout":
                # `write` is excluded: those cells were just set ON, so they can
                # only tell us what we already know. The untouched ones are the
                # witnesses. See _lightshow_external_off.
                if await _lightshow_external_off(room_name, cells,
                                                 rt.get("frame_map"), skip=write):
                    log.info("Lightshow %r: the room was turned off while this frame "
                             "was painting — putting it back off and stopping",
                             room_name)
                    # We overrode a command the user actually gave. Stopping is
                    # necessary but not sufficient; the lights we lit are still lit.
                    await _lightshow_restore_off(room_name, cells, rt.get("frame_map"))
                    _lightshow_note_outside_stop(room_name, "The room was turned off outside LightEmUp")
                    _lightshow_disable(room_name, forget_segments=True)
                    publish_event("lightshow", room=room_name, running=False)
                    return
                # The same for any other outside change landing mid-paint; the
                # lights this frame painted over it get the outside setting back.
                outside = await _lightshow_outside_change(room_name, cells, rt, skip=write)
                if outside:
                    await _lightshow_stop_for_outside(room_name, cells, outside, wrote=write)
                    return
                woke = await _lightshow_wait(stop, nudge, max(0.0, interval - watch))
            elif not watch:
                woke = await _lightshow_wait(stop, nudge, interval)
            nudge.clear()
    except asyncio.CancelledError:
        raise
    except Exception:
        log.exception("Lightshow %r crashed — stopping", room_name)
        _lightshow_disable(room_name, forget_segments=True)
        publish_event("lightshow", room=room_name, running=False)
    finally:
        if _lightshow_tasks.get(room_name) is asyncio.current_task():
            _lightshow_tasks.pop(room_name, None)
            _lightshow_stops.pop(room_name, None)
            _lightshow_nudges.pop(room_name, None)
            _lightshow_runtime.pop(room_name, None)


def lightshow_running(room_name: str) -> bool:
    task = _lightshow_tasks.get(room_name)
    return bool(task and not task.done())


# ─── A segmented light's own colors, across a light show (v3.62.0) ──────────
# Segmented Govee lights take part in a show as ONE color each by default. The
# whole-light command that paints them wipes the stored segment colors
# (control_govee → segment_state.clear), so a hexa used to stay a single color
# after the show stopped, its scene's segment pattern gone. So the colors are
# saved when the show starts — into the show's own config, so a restart of the
# show (any panel edit) or of the Pi keeps them — and put back when the show is
# stopped BY HAND. Any other end (a new look, room off, a storm, another app)
# drops them: then the new state is what the room should show.

def _lightshow_segmented_devices(room_name: str, exclude: set = frozenset()) -> list:
    """The room's Govee lights that scenes paint per segment (as the show sees
    them in _lightshow_cells), minus `exclude`."""
    room = config.get("rooms", {}).get(room_name) or {}
    out = []
    for slug in room.get("govee_devices", []):
        key = f"govee:{slug}"
        if key in exclude:
            continue
        mac, info = _gv_info_for_slug(slug)
        ip = (info or {}).get("ip") or gv_ip_for_slug(slug)
        sku = (info or {}).get("sku")
        count = gv_segment_count(slug, sku)
        protocol = (GOVEE_SEGMENT_INFO.get(sku) or {}).get("protocol")
        if ip and gv_scene_address(slug, sku) == "segments" and count > 1 and protocol:
            out.append({"slug": slug, "key": key, "ip": ip, "mac": mac or slug, "sku": sku,
                        "count": count, "protocol": protocol,
                        "label": _device_label(key, (info or {}).get("name") or slug)})
    return out


def _lightshow_save_segments(room_name: str):
    """Save each segmented light's segment colors before the show paints over
    them. A light already saved is left alone: on a RESTART the show has been
    painting it one color, and the stored colors are gone by now."""
    stored = (config.get("lightshows", {}) or {}).get(room_name)
    if stored is None:
        return
    show = _lightshow_cfg(room_name)
    if (show.get("segmented") or LIGHTSHOW_DEFAULTS["segmented"]) != "whole":
        return
    exclude = set(show.get("exclude") or []) | _room_excluded(room_name)
    saved = stored.setdefault("segment_restore", {})
    changed = False
    for d in _lightshow_segmented_devices(room_name, exclude):
        if d["slug"] in saved:
            continue
        st = segment_state.get(d["ip"])
        if not st or not st.get("colors"):
            continue
        saved[d["slug"]] = {"colors": {str(i): list(c) for i, c in st["colors"].items()},
                            "brightness": int(st.get("brightness") or 100),
                            **({"kelvins": {str(i): k for i, k in st["kelvins"].items()}}
                               if st.get("kelvins") else {})}
        changed = True
    if changed:
        schedule_save()


def _lightshow_forget_segments(room_name: str):
    stored = (config.get("lightshows", {}) or {}).get(room_name)
    if stored and stored.pop("segment_restore", None) is not None:
        schedule_save()


async def _lightshow_restore_segments(room_name: str):
    """Put the saved segment colors back after a stop by hand. A scoped scene
    apply touching only those lights: the usual pacing for Govee's cloud limit,
    progress on the light cards, and nothing written to "Now showing"."""
    stored = (config.get("lightshows", {}) or {}).get(room_name)
    saved = stored.pop("segment_restore", None) if stored else None
    if not saved:
        return
    schedule_save()
    devices = {d["slug"]: d for d in _lightshow_segmented_devices(room_name)}
    cloud, razer, seeds, names = [], [], [], []
    for slug, s in saved.items():
        d = devices.get(slug)
        if not d:
            continue                       # gone from the room, or now painted whole
        colors = {int(k): tuple(int(x) for x in v[:3]) for k, v in (s.get("colors") or {}).items()}
        if not colors:
            continue
        bri = max(1, min(100, int(s.get("brightness") or 100)))
        names.append(d["label"])
        if d["protocol"] == "razer":
            razer.append(SceneRazer(ip=d["ip"], mac=d["mac"], sku=d["sku"], brightness=bri,
                                    colors=[list(colors.get(i, (0, 0, 0))) for i in range(d["count"])],
                                    label=d["label"]))
            continue
        kelvins = {int(i): int(k) for i, k in (s.get("kelvins") or {}).items()}
        by_color: dict = {}
        for i in sorted(colors):
            by_color.setdefault((*colors[i], kelvins.get(i)), []).append(i)
        cloud.append(SceneCloudDevice(
            ip=d["ip"], sku=d["sku"], device_mac=d["mac"], label=d["label"],
            unit="panel" if d["sku"] == "H6061" else "segment",
            groups=[SceneCloudGroup(segments=idx, r=c[0], g=c[1], b=c[2], color_temp_kelvin=c[3])
                    for c, idx in by_color.items()]))
        mid = colors[sorted(colors)[len(colors) // 2]]
        seeds.append(SceneBaseSeed(ip=d["ip"], mac=d["mac"], r=mid[0], g=mid[1], b=mid[2],
                                   brightness=bri))
    if not (cloud or razer):
        return
    log.info("Lightshow %r: putting back the segment colors of %s", room_name, ", ".join(names))
    await scene_room_apply(SceneApplyRequest(
        room=room_name, scope=f"{room_name}|light show ended",
        base_seeds=seeds, cloud=cloud, razer=razer, label="Segment colors put back"))


async def _stop_lightshow_locked(room_name: str, reason=None, persist: bool = True,
                                 segments: str = "drop"):
    """The body of stop_lightshow. Split out so start_lightshow can reuse it
    while already holding the room's lock.

    `segments` decides the segment colors saved when the show started (v3.62.0):
    "restore" puts them back (a stop by hand), "keep" leaves them saved (a restart),
    "drop" forgets them (anything that gives the room a new look or ends the show
    for another reason — the new state wins)."""
    task = _lightshow_tasks.get(room_name)
    ev = _lightshow_stops.get(room_name)
    if ev:
        ev.set()
    was_running = bool(task and not task.done())
    if was_running and task is not asyncio.current_task():
        task.cancel()
        try:
            await task
        except BaseException:
            pass
        # Cancelling stops the loop, but NOT the duplicate datagram
        # `govee_lan_send` already scheduled as an independent task. Without this
        # pause a straggling "on + color" from the frame we just killed lands
        # after the caller's "off" and switches that light back on — which is
        # exactly what made turning a room off take two presses.
        await asyncio.sleep(LIGHTSHOW_SETTLE_S)
    disabled = _lightshow_disable(room_name) if persist else False
    if was_running or disabled:
        publish_event("lightshow", room=room_name, running=False)
        log.info("Lightshow %r stopped%s", room_name, f" ({reason})" if reason else "")
    if segments == "restore":
        await _lightshow_restore_segments(room_name)
    elif segments == "drop":
        _lightshow_forget_segments(room_name)


async def stop_lightshow(room_name: str, reason=None, persist: bool = True,
                         segments: str = "drop"):
    """Stop a room's show. Called by every hand-driven whole-room path — turning
    the room off, applying a scene, a white/color preset, starting lightning —
    because a show that repaints 30 seconds after you set the room would look
    like the app ignoring you. A DEVICE-scoped scene (one light card) does NOT
    stop it: that isn't a claim about the room."""
    async with _lightshow_locks.setdefault(room_name, asyncio.Lock()):
        await _stop_lightshow_locked(room_name, reason, persist, segments)


async def start_lightshow(room_name: str):
    """(Re)start a room's show from step 0. Restarting on every edit is
    deliberate — at a 30-second cadence, a change you can't see for half a minute
    reads as a change that didn't take."""
    # A show and a storm can't share a room. Starting lightning already stopped
    # the show; now the reverse holds too (v3.50.0).
    await stop_room_storm(room_name, "a lightshow started", restore=False)
    async with _lightshow_locks.setdefault(room_name, asyncio.Lock()):
        await _start_lightshow_locked(room_name)


async def _start_lightshow_locked(room_name: str):
    await _stop_lightshow_locked(room_name, persist=False, segments="keep")
    _lightshow_save_segments(room_name)      # before the first frame paints over them
    stored = (config.get("lightshows", {}) or {}).get(room_name) or {}
    if stored.pop("stopped_reason", None) is not None:
        stored.pop("stopped_at", None)       # a new run; the old reason no longer applies
        schedule_save()
    _lightshow_stops[room_name] = asyncio.Event()
    _lightshow_nudges[room_name] = asyncio.Event()
    _lightshow_runtime[room_name] = {}
    _lightshow_tasks[room_name] = asyncio.create_task(
        _lightshow_loop(room_name), name=f"lightshow-{room_name}")
    show = _lightshow_cfg(room_name)
    geometry = _lightshow_geometry(room_name)
    cells = _lightshow_cells(room_name, show)
    colors, label = _lightshow_pool(room_name, show, {})
    key = _lightshow_pattern(show, geometry)
    pattern = next((p["name"] for p in lightshow.PATTERNS if p["key"] == key), key)
    # Recorded ONCE, at the start — not per frame. "Now showing" is a claim about
    # the room, and "Lightshow · Walk · Tropical" stays true for the whole run,
    # where stamping every frame would be an SD-card write every 30 seconds for a
    # strip that says the same thing. No `expect`: the room genuinely is moving,
    # so /api/rooms/status should answer "unknown" rather than cry divergence.
    partial = _lightshow_is_partial(room_name, cells)
    prior = (config.get("room_last_applied", {}) or {}).get(room_name)
    # Animating what's on keeps the look's fingerprint (v3.56.0): the room is still
    # showing that look, only moving, so the Scenes panel can offer "Start
    # animation" again later without re-applying anything.
    carried = None
    if prior and show.get("source") == "current":
        carried = prior.get("look_fp") or _look_fingerprint(prior.get("payload"))
    if not partial:
        record_room_applied(room_name, "lightshow", f"Light Show · {pattern} · {label}",
                            swatches=[list(c) for c in colors], look_fp=carried)
    elif prior is not None:
        # The scene record stays, but the lights this show moves no longer match
        # it — and that is us, not a Google Home routine. Mark them, so
        # /api/rooms/status doesn't call our own animation "changed since". Cleared
        # the moment anything records a new look (record_room_applied rebuilds the
        # entry from scratch).
        prior["animated"] = sorted(set(prior.get("animated") or [])
                                   | {c["device"] for c in cells})
        schedule_save()
    log.info("Lightshow %r started: %s over %d cells (%s layout)%s, %s", room_name,
             pattern, len(cells), geometry,
             " [partial — room record left alone]" if partial else "", label)


def nudge_lightshow(room_name: str) -> bool:
    """Advance to the next step now instead of waiting out the interval — the
    editor's "Next step" button. At half a minute a step, previewing a pattern
    any other way means sitting and watching."""
    ev = _lightshow_nudges.get(room_name)
    if not ev or not lightshow_running(room_name):
        return False
    ev.set()
    return True


async def _resume_lightshows():
    """Restart the shows that were running before this process started.

    Behind `_recovery_done` for the same reason the scheduler is: on an outage
    boot the bridge and the Govee devices aren't back on the LAN yet, and a show
    that paints into the void just burns its first frame. Anything that drives
    lights at startup belongs behind this event."""
    if _recovery_done is not None:
        try:
            await _recovery_done.wait()
        except asyncio.CancelledError:
            return
    for room_name, show in list((config.get("lightshows", {}) or {}).items()):
        if not (show or {}).get("enabled"):
            continue
        if room_name not in config.get("rooms", {}):
            log.warning("Lightshow resume: room %r no longer exists, skipped", room_name)
            continue
        await start_lightshow(room_name)


def _zone_rooms(zone_name: str, sched_name: str) -> list[str]:
    """Member rooms of a zone that still exist, with the missing ones logged."""
    z = (config.get("zones", {}) or {}).get(zone_name)
    if not z:
        log.warning("Scheduler: %r — zone %r not found, skipped", sched_name, zone_name)
        return []
    rooms = []
    for member in z.get("rooms", []):
        if member in config.get("rooms", {}):
            rooms.append(member)
        else:
            log.warning("Scheduler: %r — zone member %r missing, skipped", sched_name, member)
    return rooms


# schedule id → the palette it last chose, so the next fire can avoid an
# immediate repeat. Deliberately in memory only: persisting it would mean a
# config write (an SD-card write) every time a schedule fires, to protect
# against a repeat that only matters across a restart.
_last_palette_pick: dict[str, str] = {}


async def _apply_light_power(key: str, on: bool, why: str = "") -> bool:
    """Switch ONE light on or off by its device key (v3.73.0): a schedule aimed at
    a single light, e.g. the Christmas Tree without the rest of Living Room. The
    same per-light paths as its card's toggle, so the verifies come with them."""
    kind, _, ident = (key or "").partition(":")
    if kind == "kasa":
        return await _kasa_switch(ident, on, why)
    if kind == "aidot":
        ok = await _aidot_send(ident, on=on, why=why)
        publish_event("aidot")
        return ok
    if kind == "hue":
        res = await control_hue_light(HueLightStateRequest(light_id=ident, on=on))
        return bool(res.get("success"))
    if kind == "govee":
        ip = gv_ip_for_slug(ident)
        if not ip:
            log.warning("Scheduler: %s has no known address — not switched", key)
            return False
        await control_govee(GoveeCommandRequest(ip=ip, mac=ident, on=on))
        schedule_govee_verify({ip: (on, None)})
        return True
    log.warning("Scheduler: unknown light %r", key)
    return False


def _light_label(key: str) -> str:
    kind, _, ident = (key or "").partition(":")
    if kind == "kasa":
        return _kasa_name(ident)
    if kind == "aidot":
        return _aidot_name(ident)
    return _device_label(key, key)


async def _fire_schedule(sched: dict):
    """Execute a due schedule's action, reusing the normal control paths.

    A scene action always targets one room (a scene is a device-specific
    snapshot). white / color / power / palette can target a single room OR a
    zone — a zone fans the same action out over every member room."""
    action = sched.get("action") or {}
    atype = action.get("type")
    room = action.get("room")
    zone = action.get("zone")
    name = sched.get("name") or sched.get("id")
    log.info("Scheduler: firing %r (action=%s room=%s zone=%s)", name, atype, room, zone)
    if action.get("light"):
        # One light, power only (v3.73.0). No "Now showing": that's a room record.
        try:
            await _apply_light_power(action["light"], action.get("on") is not False,
                                     f"schedule {name}")
        except Exception:
            log.exception("Scheduler: %r failed", name)
        return
    try:
        if atype == "scene":
            payload = _freshen_scene_payload(action.get("payload") or {})
            if payload is None:
                log.warning("Scheduler: %r — scene has no resolvable devices, skipped", name)
                return
            req = SceneApplyRequest(**payload)
            # Attribute the room's "Now showing" to this schedule rather than to
            # someone in the app. The snapshot may predate labels, hence the fallback.
            req.source = "schedule"
            req.source_detail = name
            if not req.label:
                req.label = "Scheduled scene"
            await _start_scene_apply(req)
        elif atype == "colors":
            # "My Colors": the colors are IN the schedule, so there's nothing to
            # choose between. Wrapped as a one-off palette so it goes through the
            # exact same builder — which is what makes alternating red/green come
            # out ABABAB down a hexa strip (see _ColorDealer) rather than needing
            # its own arrangement logic.
            colors = [tuple(int(v) for v in c)
                      for c in (action.get("colors") or [])
                      if isinstance(c, (list, tuple)) and len(c) == 3]
            if not colors:
                log.warning("Scheduler: %r — colors action has no colors, skipped", name)
                return
            chosen = {"name": action.get("label") or "My Colors",
                      "category": "custom", "featured": False, "colors": colors}
            targets = _zone_rooms(zone, name) if zone else [room]
            for target in targets:
                await _apply_room_palette(
                    target, chosen, brightness=int(action.get("brightness", 100)),
                    source="schedule", source_detail=name)
        elif atype == "palette":
            # Choose ONCE, then fan out: a zone on "random Summer palette" should
            # look like one decision across the house, not six unrelated ones.
            candidates = palettes.resolve_candidates(action)
            sid = sched.get("id") or name
            chosen = palettes.pick(candidates, avoid=_last_palette_pick.get(sid))
            if not chosen:
                log.warning("Scheduler: %r — palette action matched no palettes, skipped", name)
                return
            _last_palette_pick[sid] = chosen["name"]
            log.info("Scheduler: %r picked palette %r (%d candidate%s)",
                     name, chosen["name"], len(candidates), "" if len(candidates) == 1 else "s")
            targets = _zone_rooms(zone, name) if zone else [room]
            for target in targets:
                await _apply_room_palette(
                    target, chosen, brightness=int(action.get("brightness", 100)),
                    source="schedule", source_detail=name)
        elif atype in ("white", "color", "power"):
            if zone:
                for member in _zone_rooms(zone, name):
                    await _apply_action_to_room(member, action, "schedule", name)
            else:
                await _apply_action_to_room(room, action, "schedule", name)
        else:
            log.warning("Scheduler: %r — unknown action type %r", name, atype)
    except Exception:
        log.exception("Scheduler: %r failed to fire", name)


# ─── Paired on/off schedules (v3.27.0) ───────────────────────────────────────
# One entry that turns lights ON and later turns them OFF: "sunset−10 until
# sunrise+10", or "10am for 90 minutes". Previously that took two schedules,
# which can silently drift apart — retarget one, forget the other, and the lights
# stay on all day with nothing to flag it.
#
# The end is ARMED BY THE START rather than scheduled independently. When the
# start fires, the end is resolved to an absolute datetime and stored in
# `end_due`; each tick fires anything now due. That choice does a lot of work:
#
#   - Overnight spans need no special handling. An independently-scheduled end
#     would have to answer "does Monday mean it STARTS Monday, or must be off
#     during Monday?" for every sunset→sunrise pair. Armed, the question can't
#     arise: days-of-week apply to the start, and the end is simply "later".
#   - It survives a restart, because `end_due` is persisted. A Pi that reboots at
#     2am still turns the porch off at sunrise — which is the durability case
#     that actually matters.
#   - A start that never fired arms nothing, so no stray "off" arrives for a span
#     that never began.
#
# A due end DOES fire late (unlike a missed start, which is skipped — waking to a
# 7am scene at 9am is worse than nothing). Turning lights off late is both
# harmless and what you wanted. **If the end action ever becomes configurable
# beyond "off", revisit that**: catching up on a color change hours later is the
# behavior the no-catch-up rule exists to prevent.

def _resolve_end_due(sched: dict, started: "datetime", location: dict,
                     sun_resolver=None) -> Optional[str]:
    """Absolute wall-clock moment this schedule's span should end, as
    'YYYY-MM-DD HH:MM'. None when the schedule has no end.

    PURE apart from the sun lookup, which is injectable for the same reason
    _schedule_due's is: astral is imported lazily so the module loads on a dev
    box without it, and a test there would otherwise silently get None."""
    from datetime import timedelta
    end = sched.get("end") or {}
    etype = end.get("type")

    if etype == "after":
        mins = int(end.get("after_minutes") or 0)
        if mins <= 0:
            return None
        return (started + timedelta(minutes=mins)).strftime("%Y-%m-%d %H:%M")

    if etype == "weekly":
        # _parse_hhmm always returns a tuple, signalling bad input with -1.
        hm = _parse_hhmm(end.get("time"))
        if hm[0] < 0:
            return None
        cand = started.replace(hour=hm[0], minute=hm[1], second=0, microsecond=0)
        if cand <= started:
            cand += timedelta(days=1)      # a clock time already past means tomorrow
        return cand.strftime("%Y-%m-%d %H:%M")

    if etype == "sun":
        lat, lng = (location or {}).get("lat"), (location or {}).get("lng")
        if lat is None or lng is None:
            log.warning("Schedule end: sun end needs a location, ignoring")
            return None
        # Today's occurrence may already have passed (a sunset start ending at
        # sunrise), so walk forward until it's in the future.
        resolver = sun_resolver or (lambda ev, dt, off: _sun_hhmm(ev, dt, lat, lng, off))
        for day_offset in (0, 1, 2):
            d = (started + timedelta(days=day_offset)).date()
            hm = resolver(end.get("event", "sunrise"), d,
                          int(end.get("offset_min", 0) or 0))
            # Don't trust the tuple blindly: an out-of-range minute would raise
            # out of the scheduler tick. _sun_hhmm normalizes via timedelta, so
            # this only bites on a bad resolver — skip rather than throw.
            if not hm or not (0 <= hm[0] <= 23 and 0 <= hm[1] <= 59):
                continue
            cand = started.replace(year=d.year, month=d.month, day=d.day,
                                   hour=hm[0], minute=hm[1], second=0, microsecond=0)
            if cand > started:
                return cand.strftime("%Y-%m-%d %H:%M")
    return None


def _start_hhmm_on(sched: dict, d, location: dict = None, sun_resolver=None):
    """(hour, minute) this schedule's START lands on the date `d`, or None if it
    has no occurrence that day. PURE (the sun lookup is injectable).

    This is `_schedule_due` asked the other way round — "when today?" rather than
    "is it now?" — and the two MUST agree on day filtering: weekly requires an
    explicit day list, while an empty `days` on a sun trigger means every day."""
    trig = sched.get("trigger") or {}
    ttype = trig.get("type")

    if ttype == "weekly":
        if d.weekday() not in (trig.get("days") or []):
            return None
        hm = _parse_hhmm(trig.get("time"))
        return hm if hm[0] >= 0 else None

    if ttype == "oneoff":
        if trig.get("date") != d.strftime("%Y-%m-%d"):
            return None
        hm = _parse_hhmm(trig.get("time"))
        return hm if hm[0] >= 0 else None

    if ttype == "sun":
        days = trig.get("days")
        if days and d.weekday() not in days:
            return None
        lat, lng = (location or {}).get("lat"), (location or {}).get("lng")
        if lat is None or lng is None:
            return None
        resolver = sun_resolver or (lambda ev, dt, off: _sun_hhmm(ev, dt, lat, lng, off))
        hm = resolver(trig.get("event", "sunrise"), d, int(trig.get("offset_min", 0) or 0))
        # Same defensive range check as _resolve_end_due: a bad resolver must not
        # throw out of the scheduler tick.
        if not hm or not (0 <= hm[0] <= 23 and 0 <= hm[1] <= 59):
            return None
        return hm

    return None


def _active_span(sched: dict, now, location: dict = None, sun_resolver=None):
    """Should this schedule's span be RUNNING at `now`? Returns
    `(started_datetime, end_due_str)` for the most recent start occurrence whose
    end is still in the future, else None. PURE.

    Only schedules with an `end` can have a span — a schedule that just fires at a
    moment has no "should be running" state to be wrong about."""
    from datetime import timedelta
    if not sched.get("enabled") or not (sched.get("end") or {}).get("type"):
        return None
    for back in range(0, SPAN_CATCHUP_LOOKBACK_DAYS + 1):
        d = (now - timedelta(days=back)).date()
        hm = _start_hhmm_on(sched, d, location, sun_resolver)
        if not hm:
            continue
        started = now.replace(year=d.year, month=d.month, day=d.day,
                              hour=hm[0], minute=hm[1], second=0, microsecond=0)
        if started > now:
            continue                      # today's occurrence hasn't arrived yet
        # The MOST RECENT start is the only one that can still be running, so this
        # answers for it and stops — an older one is necessarily already over.
        end_due = _resolve_end_due(sched, started, location, sun_resolver)
        if not end_due:
            return None
        # 'YYYY-MM-DD HH:MM' sorts chronologically, and the loop fires an end when
        # now >= end_due — so the span is live while now is strictly before it.
        return (started, end_due) if now.strftime("%Y-%m-%d %H:%M") < end_due else None
    return None


async def _fire_schedule_end(sched: dict):
    """The OFF half of a paired schedule — same target as the start."""
    action = sched.get("action") or {}
    name = sched.get("name") or sched.get("id")
    zone, room = action.get("zone"), action.get("room")
    log.info("Scheduler: ending %r (room=%s zone=%s)", name, room, zone)
    if action.get("light"):
        try:
            await _apply_light_power(action["light"], False, f"schedule {name} (end)")
        except Exception:
            log.exception("Scheduler: %r failed to end", name)
        return
    try:
        targets = _zone_rooms(zone, name) if zone else ([room] if room else [])
        for target in targets:
            await _apply_room_power(target, False, "schedule", f"{name} (end)")
    except Exception:
        log.exception("Scheduler: %r failed to end", name)


async def _scheduler_loop():
    """Wake ~once a minute (aligned to the top of the minute) and fire due
    schedules. Wakes instantly on shutdown via the stop event."""
    global _scheduler_stop
    _scheduler_stop = asyncio.Event()
    from datetime import datetime
    log.info("Scheduler started")
    try:
        # Drive nothing until power recovery has finished. On a normal restart or
        # deploy `_recovery_done` is already set, so this costs nothing; on an
        # OUTAGE boot it holds the first tick until the bridge and the Govee
        # devices are actually back on the LAN.
        #
        # Without it the first tick ran IMMEDIATELY — ~45s before
        # RECOVERY_SETTLE_S, the delay that exists precisely because the network
        # isn't up yet. An overdue end therefore fired into the void, cleared its
        # `end_due`, and then recovery replayed the pre-outage look with no idea
        # the span had ended. Worked example: a room set green 09:00–10:00, power
        # out 09:30, back 10:15. The 10:00 off fired at 10:16 against a Hue bridge
        # that was still rebooting; `set_hue_light_state` failed, so
        # `record_hue_state` (success-gated) never recorded it, so recovery
        # restored GREEN a minute later — and with `end_due` already consumed,
        # nothing would ever turn it off again.
        #
        # Ordering it after recovery fixes both halves: the late off reaches live
        # devices, and it lands AFTER the resume, so it corrects the restored look
        # instead of being clobbered by it. The room shows the old look for a few
        # seconds first — correct beats flicker-free.
        #
        # A start that falls due inside the settle window is simply skipped, per
        # the no-catch-up rule; firing it at a dead bridge would only look like it
        # ran. Spans are covered by _catch_up_spans, which waits on the same event.
        if _recovery_done is not None and not _recovery_done.is_set():
            log.info("Scheduler: holding the first tick until power recovery finishes")
            try:
                await asyncio.wait_for(_recovery_done.wait(), timeout=RECOVERY_WAIT_MAX_S)
            except asyncio.TimeoutError:
                log.warning("Scheduler: power recovery still running after %ds — "
                            "ticking anyway", RECOVERY_WAIT_MAX_S)
        while not _scheduler_stop.is_set():
            now = datetime.now()   # Pi runs in the user's local timezone
            location = config.get("location", {}) or {}
            fired = False
            for sched in list(config.get("schedules", []) or []):
                try:
                    # Checked BEFORE (and independently of) the start, and without
                    # consulting `enabled` — because disabling or retiming clears
                    # end_due at save time, so an armed end reaching here means the
                    # span really is still running. Fires late if the Pi was down
                    # through the moment: an off is idempotent and still wanted.
                    due = sched.get("end_due")
                    if due and now.strftime("%Y-%m-%d %H:%M") >= due:
                        await _fire_schedule_end(sched)
                        sched["end_due"] = None
                        sched["end_last_fired"] = now.strftime("%Y-%m-%d %H:%M")
                        fired = True

                    if _schedule_due(sched, now, location):
                        await _fire_schedule(sched)
                        sched["last_fired"] = now.strftime("%Y-%m-%d %H:%M")
                        # Arm the OFF half, if this schedule has one.
                        end_due = _resolve_end_due(sched, now, location)
                        if end_due:
                            sched["end_due"] = end_due
                            log.info("Scheduler: %r will turn off at %s",
                                     sched.get("name") or sched.get("id"), end_due)
                        if (sched.get("trigger") or {}).get("type") == "oneoff":
                            sched["enabled"] = False   # one-off: fire once, then off
                        fired = True
                except Exception:
                    log.exception("Scheduler: error on schedule %s", sched.get("id"))
            if fired:
                schedule_save()
                publish_event("config")
            # One bridge read a minute keeps the dropout record (v3.68.0). Never
            # allowed to disturb the schedules above.
            try:
                if _track_hue_dropouts(await _hue_states_by_id(quiet=True)):
                    schedule_save()
            except Exception:
                log.exception("Dropout check failed (continuing)")
            # Sleep to just past the top of the next minute; wake early on stop.
            delay = 60 - datetime.now().second + 0.5
            try:
                await asyncio.wait_for(_scheduler_stop.wait(), timeout=delay)
            except asyncio.TimeoutError:
                pass
    except asyncio.CancelledError:
        pass
    finally:
        log.info("Scheduler stopped")


async def _catch_up_spans():
    """Re-enter, once at startup, any paired schedule whose span should be
    RUNNING right now — and re-arm its end.

    A missed START is normally skipped on purpose ("no catch-up": waking to a 7am
    scene at 9am is worse than nothing). **But a span is not a moment.** "On at
    sunset, off at sunrise" describes an interval that is either currently true or
    not, and the Pi being down through its first minute doesn't make it untrue.

    This is the exact hole that lost a whole night: an outage spanning sunset meant
    the start never fired, so `end_due` was never armed, so the sunrise OFF had
    nothing to fire either — the lights were left to whatever a human did in the
    meantime, all day. Both halves are fixed here, because arming the end IS the
    fix for the missing off.

    Two guards keep it from re-firing things that are fine:
      - **`end_due` already set ⇒ skip.** A span that fired normally and merely
        outlived a deploy restart is already armed and needs nothing. That single
        check is what makes this safe to run on *every* process start rather than
        only after an outage.
      - **`last_fired` already at this occurrence ⇒ arm the end, don't re-fire.**
        The start did happen; only the end went missing (a save clears it). The
        lights are already in the span, so re-applying would just re-roll a
        random palette for no reason.

    It runs AFTER power recovery (which is why it waits on `_recovery_done`) so an
    outage boot lands in this order: recovery restores/forces-off, then the
    schedule that explicitly covers this hour gets the last word. A generic
    "stay off overnight" policy must not beat "the porch is on until sunrise"."""
    from datetime import datetime
    if _recovery_done is not None:
        try:
            await asyncio.wait_for(_recovery_done.wait(), timeout=RECOVERY_WAIT_MAX_S)
        except asyncio.TimeoutError:
            log.warning("Span catch-up: power recovery still running after %ds — "
                        "proceeding anyway", RECOVERY_WAIT_MAX_S)
    now = datetime.now()   # Pi runs in the user's local timezone
    location = config.get("location", {}) or {}
    changed = False
    for sched in list(config.get("schedules", []) or []):
        name = sched.get("name") or sched.get("id")
        try:
            if sched.get("end_due"):
                continue                      # already armed — it survived the restart
            span = _active_span(sched, now, location)
            if not span:
                continue
            started, end_due = span
            stamp = started.strftime("%Y-%m-%d %H:%M")
            if sched.get("last_fired") == stamp:
                log.info("Span catch-up: %r already started at %s but lost its end — "
                         "re-arming the off for %s", name, stamp, end_due)
            else:
                log.info("Span catch-up: %r should have started at %s and runs until "
                         "%s — starting it now", name, stamp, end_due)
                await _fire_schedule(sched)
                sched["last_fired"] = stamp   # the OCCURRENCE, not now: it's the truth
                # A one-off disables itself once it fires (v3.51.5). The normal loop
                # did; this re-entry didn't, so a one-off recovered after an outage
                # read as enabled for ever afterwards.
                if (sched.get("trigger") or {}).get("type") == "oneoff":
                    sched["enabled"] = False
            sched["end_due"] = end_due
            changed = True
        except Exception:
            log.exception("Span catch-up: error on schedule %s", sched.get("id"))
    if changed:
        schedule_save()
        publish_event("config")


# ─── App ─────────────────────────────────────────────────────────────────────

def reload_segment_state():
    """Rehydrate the in-memory segment store from config.

    config's segment_state is mac-slug keyed; the in-memory store is IP-keyed
    (that's the live address). Resolve slug→current IP on load (persist maps back).
    Shared by startup and config import so the two can't drift apart."""
    raw = config.get("segment_state", {}) or {}
    resolved = {}
    for k, v in raw.items():
        if k.startswith("govee:"):
            ip = gv_ip_for_slug(k[len("govee:"):])
            if ip:
                resolved[f"govee:{ip}"] = v
        else:
            resolved[k] = v
    segment_state.load(resolved)


@asynccontextmanager
async def lifespan(app: FastAPI):
    print("🔆 LightEmUp starting up...")
    reload_segment_state()

    # Was our last stop clean (planned reboot) or abrupt (power outage)? Consume
    # the marker now so a later outage — which won't run the shutdown hook — is
    # seen as unclean. Written again in the shutdown hook below.
    _clean_shutdown = SHUTDOWN_MARKER.exists()
    try:
        SHUTDOWN_MARKER.unlink()
    except FileNotFoundError:
        pass
    except Exception:
        log.exception("Could not clear clean-shutdown marker")

    # Power-recovery: on a genuine fresh boot, gracefully resume or force-off the
    # lights. Skip on a normal deploy/service restart (machine up for a while) so
    # we never disturb lights that are intentionally on.
    global _recovery_done
    _recovery_done = asyncio.Event()
    _uptime = _system_uptime_s()
    if _uptime is not None and _uptime <= FRESH_BOOT_MAX_UPTIME_S:
        log.info("Fresh boot detected (uptime %.0fs, clean_shutdown=%s) — scheduling power recovery",
                 _uptime, _clean_shutdown)
        asyncio.create_task(_recover_then_release(_clean_shutdown))
    else:
        log.info("Not a fresh boot (uptime=%s) — skipping power recovery",
                 f"{_uptime:.0f}s" if _uptime is not None else "unknown")
        _recovery_done.set()

    # Time-based scheduler: fires room scenes / white / color at wall-clock times.
    global _scheduler_task, _catchup_task
    _scheduler_task = asyncio.create_task(_scheduler_loop())
    # One-shot: re-enter any on/off span that should be running right now (an
    # outage across its start would otherwise lose BOTH halves — see _catch_up_spans).
    _catchup_task = asyncio.create_task(_catch_up_spans())
    # Room lightshows that were running before this process started. Behind
    # _recovery_done like everything else that drives lights at startup.
    global _lightshow_resume_task
    _lightshow_resume_task = asyncio.create_task(_resume_lightshows())
    # Keeps Govee's last-known state current between page loads (v3.65.0).
    global _govee_status_task
    _govee_status_task = asyncio.create_task(_govee_status_loop())

    yield

    if _govee_status_task is not None:
        _govee_status_task.cancel()

    # Stop the scheduler loop promptly (it also honors CancelledError).
    if _scheduler_stop is not None:
        _scheduler_stop.set()
    if _scheduler_task is not None:
        _scheduler_task.cancel()
    if _catchup_task is not None:
        _catchup_task.cancel()   # may still be waiting on power recovery
    if _lightshow_resume_task is not None:
        _lightshow_resume_task.cancel()
    for _room in list(_lightshow_tasks):
        # `enabled` stays set in the config: these are being stopped by a
        # shutdown, not by the user, so they must come back on the next start.
        _lightshow_stops[_room].set()
        _lightshow_tasks[_room].cancel()

    # Mark this as a clean stop FIRST (before the flush, which could be slow), so
    # even if shutdown is force-killed after SIGTERM the marker is already down —
    # the next boot then knows this was a planned stop, not an outage.
    try:
        SHUTDOWN_MARKER.write_text(_now_iso())
    except Exception:
        log.exception("Could not write clean-shutdown marker")
    flush_save_now()
    print("🔆 LightEmUp shutting down...")


app = FastAPI(title="LightEmUp", version="0.1.0", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.middleware("http")
async def capture_client_id(request: Request, call_next):
    """Stash the caller's X-Client-Id so publish_event can stamp the source
    of a change, letting the originating session ignore its own echo."""
    token = _current_client_id.set(request.headers.get("X-Client-Id", ""))
    try:
        return await call_next(request)
    finally:
        _current_client_id.reset(token)


# ─── Pydantic Models ────────────────────────────────────────────────────────

class HuePairRequest(BaseModel):
    ip: str

class HueLightStateRequest(BaseModel):
    light_id: str
    on: Optional[bool] = None
    brightness: Optional[int] = None  # 1-254
    # "The caller is showing this device as OFF." A brightness-only command then
    # STORES the level for the next power-on instead of sending it, because
    # dragging a level must never be what switches a light on (v3.45.0). The
    # caller reports the state and the backend owns the policy; the client's view
    # is the fresher one, which is why this is reported rather than inferred.
    defer: Optional[bool] = None
    hue: Optional[int] = None  # 0-65535
    saturation: Optional[int] = None  # 0-254
    color_temp: Optional[int] = None  # 153-500 (mirek)
    r: Optional[int] = None  # 0-255, requires g and b
    g: Optional[int] = None
    b: Optional[int] = None

class GoveeCommandRequest(BaseModel):
    ip: str
    mac: Optional[str] = None  # stable identity; state is persisted under it (IP is
                               # just the UDP address). Falls back to IP reverse-lookup.
    on: Optional[bool] = None
    brightness: Optional[int] = None  # 0-100
    r: Optional[int] = None
    g: Optional[int] = None
    b: Optional[int] = None
    color_temp_kelvin: Optional[int] = None
    raw_ct: Optional[bool] = None  # skip per-device CT calibration (used by the
                                   # calibration panel so it previews native output)
    defer: Optional[bool] = None   # see HueLightStateRequest.defer

class FlashRequest(BaseModel):
    """Identify a single device by flashing it. Exactly one of light_id (Hue),
    ip (Govee) or aidot (an AiDot slug, quick only) is set."""
    light_id: Optional[str] = None
    ip: Optional[str] = None
    mac: Optional[str] = None  # Govee identity for state read (falls back to IP)
    aidot: Optional[str] = None
    quick: bool = False        # one short blink: a tap on the room map (v3.80.0)

class RoomConfig(BaseModel):
    name: str
    hue_light_ids: list[str] = []
    govee_devices: list[str] = []  # list of Govee mac slugs (see gv_slug)
    kasa_devices: list[str] = []   # Kasa switch mac slugs (v3.72.0); absent = keep
    aidot_devices: list[str] = []  # AiDot light mac slugs (v3.76.0); absent = keep

class RoomStateRequest(BaseModel):
    room_name: str
    on: Optional[bool] = None
    defer: Optional[bool] = None   # see HueLightStateRequest.defer
    brightness: Optional[int] = None
    r: Optional[int] = None
    g: Optional[int] = None
    b: Optional[int] = None
    # Device keys this one command skips entirely (v3.73.1): "Living Room off
    # except the Christmas Tree" in ONE step. Ask used to turn the room off and
    # then switch the tree back on, so the tree went dark for a second.
    leave: list[str] = []

class LightningStartRequest(BaseModel):
    room_name: str

class LightningStopRequest(BaseModel):
    room_name: str

class LightningSettingsRequest(BaseModel):
    room_name: str
    color_temp_kelvin: Optional[int] = None
    use_color_temp: Optional[bool] = None
    color_r: Optional[int] = None
    color_g: Optional[int] = None
    color_b: Optional[int] = None
    background_brightness: Optional[int] = None
    background_color_temp_k: Optional[int] = None
    min_gap_ms: Optional[int] = None
    max_gap_ms: Optional[int] = None
    flash_duration_min_ms: Optional[int] = None
    flash_duration_max_ms: Optional[int] = None
    burst_count_min: Optional[int] = None
    burst_count_max: Optional[int] = None
    inter_burst_gap_ms: Optional[int] = None
    govee_flash: Optional[bool] = None
    storm_start_delay_s: Optional[int] = None
    thunder_enabled: Optional[bool] = None
    thunder_immediate: Optional[bool] = None
    thunder_funny: Optional[bool] = None
    background_rain: Optional[bool] = None

class GoveeSegmentModeRequest(BaseModel):
    room_name: str
    ip: str
    mac: Optional[str] = None  # identity for the config key (falls back to IP)
    enabled: bool

class RoomLayoutRequest(BaseModel):
    room_name: str
    grid_size: int = 20
    mode: str = "2d"  # "2d" or "linear"
    boundary: dict = {}
    devices: dict = {}  # {"hue:1": {"x": 4, "y": 2}, ...}
    segments: dict = {}
    furniture: list = []  # [{id, type, label, x, y, w, h, rotation}, ...]
    landmarks: list = []  # [{x, label}, ...]


# ─── Discovery Endpoints ────────────────────────────────────────────────────

@app.get("/api/discover/hue")
async def discover_hue():
    """Discover Hue Bridges on the network."""
    bridges = await discover_hue_bridge()
    if bridges and not config.get("hue_bridge_ip"):
        config["hue_bridge_ip"] = bridges[0]["ip"]
        save_config(config)
    return {"bridges": bridges}


@app.post("/api/hue/pair")
async def pair_hue(req: HuePairRequest):
    """
    Pair with a Hue Bridge. Press the bridge button first, then call this.
    """
    try:
        username = await pair_hue_bridge(req.ip)
        if username:
            config["hue_bridge_ip"] = req.ip
            config["hue_username"] = username
            save_config(config)
            return {"success": True, "username": username}
        raise HTTPException(400, "Pairing failed - did you press the bridge button?")
    except Exception as e:
        raise HTTPException(400, str(e))


def _govee_cached_devices():
    """Build the Govee device list from persisted ``known_devices`` + last-known
    ``device_state`` with **no LAN scan** — instant. Used for the fast initial
    paint; the client follows up with the live ``/discover/govee`` in the
    background to refresh reachability + live state. Devices are optimistically
    marked responding (assume-presence, v2.16.0); the live scan corrects any that
    are actually offline. Mirrors the render-ready shape of the live endpoint."""
    known = _known_govee()
    device_state = config.get("device_state", {})
    devices = []
    for mac, entry in known.items():
        sku = entry.get("sku")
        answering = not _govee_known_silent(mac)
        dev = {
            "ip": entry.get("ip"),
            "device": mac,
            "mac": mac,
            "sku": sku,
            "type": "govee",
            "name": entry.get("name") or sku or "Govee Device",
            "capabilities": {"has_color": True, "has_brightness": True, "has_segments": False},
            "responding": answering,
            "last_seen": entry.get("last_seen"),
            "state": {"on": None, "brightness": None, "reachable": answering},
        }
        if not answering and _govee_silent_reason(mac):
            dev["silent_reason"] = _govee_silent_reason(mac)    # v3.75.0
        stored = device_state.get(gv_key(mac))
        if stored:
            st = dev["state"]
            if stored.get("r") is not None and stored.get("g") is not None and stored.get("b") is not None:
                st["color"] = {"r": stored["r"], "g": stored["g"], "b": stored["b"]}
            elif stored.get("color_temp_kelvin") is not None:
                st["color_temp"] = stored["color_temp_kelvin"]
            if stored.get("on") is not None:
                st["on"] = stored["on"]
            if stored.get("brightness") is not None:
                st["brightness"] = stored["brightness"]
        devices.append(dev)
    return devices


@app.get("/api/discover/govee/cached")
async def discover_govee_cached():
    """Instant Govee device list from cache (no LAN scan) for the fast initial
    paint. The client renders these immediately, then calls the live
    ``/discover/govee`` in the background to refresh reachability + state."""
    return {"devices": _govee_cached_devices(), "missing": []}


def _remember_observed_govee(dev: dict, state: dict):
    """Write what a live read SAW (power + level) into device_state (v3.65.0).

    device_state is what the page paints first (`/discover/govee/cached`), so
    anything the live scan learns that it doesn't keep is shown wrong again on the
    next open — a light Google Home turned off stayed "on" there forever. Power
    and level only: LAN devStatus doesn't report color reliably, so the color we
    last SET stays the record. Writes only on a real difference, so an unchanged
    house doesn't save the config or look "changed" to Ask's undo. Also what power
    recovery replays: what was last true, rather than an older command.
    Returns whether anything changed."""
    if "on" not in state:
        return False
    key = gv_key_for_ip(dev.get("ip"), dev.get("mac"))
    entry = config.setdefault("device_state", {}).setdefault(key, {})
    seen = {"on": bool(state["on"])}
    if state.get("brightness"):
        seen["brightness"] = int(state["brightness"])
    if all(entry.get(k) == v for k, v in seen.items()):
        return False
    entry.update(seen)
    entry["observed_at"] = _now_iso()
    schedule_save()
    return True


# ─── Govee status check (v3.65.0) ───────────────────────────────────────────
# Alexa and Google Home switch whole rooms a few times a day, and nothing tells
# LightEmUp. Hue is read live on every page load (one bridge GET), but a Govee
# light only answers a per-device LAN read, so the page paints Govee from
# device_state and corrects it with a ~7s scan after it opens — visibly. This
# loop keeps device_state current in the background so the FIRST paint is right.
#
# Each check is one devStatus read per known light, sequential (they share port
# 4002, under the same lock the scan and the verify use), with no discovery
# broadcast. A light that doesn't answer is left as it was. Skipped while a
# lightning storm runs (latency-sensitive). Open browsers get a "govee" event
# only when something actually changed.
GOVEE_STATUS_CHOICES = (0, 1, 2, 5, 10, 15, 30, 60)
_govee_status_last: dict = {}       # last check's summary, for the Settings row
_govee_status_task = None


def _govee_status_minutes() -> int:
    v = config.get("govee_status_refresh_min", 5)
    return v if v in GOVEE_STATUS_CHOICES else 5


# When each light stopped answering the status check (v3.68.11), so a light
# that comes back can say how long it was gone. A light that went silent and
# came back ON lost power (a Govee bulb powers up at its last setting); one that
# answered throughout and changed was switched by Google Home / Alexa / the
# Govee app. Lives in memory only: a restart forgets an outage in progress.
_govee_silent_since: dict = {}

# When the live scan last heard each light (v3.70.3). The cached list is what the
# page paints first AND what every SSE-triggered reload paints, so it used to call
# every light answering: a light that had been silent since morning showed no
# badge, and a badge the live scan put up vanished at the next change anywhere.
# Now a light is "not responding" there when the status check found it silent and
# no live scan has heard it since — the status check reads each light directly,
# which the lossy broadcast scan can't overrule, but a reply to either is proof.
_govee_scan_heard: dict = {}


def _govee_known_silent(mac) -> bool:
    since = _govee_silent_since.get(mac)
    return since is not None and _govee_scan_heard.get(mac, 0) < since


# When the previous check started (v3.68.12): a command LightEmUp sent after it
# is one no check has seen yet. None until the first check after a restart.
_govee_status_prev_at = None


def _onoff(on) -> str:
    return "unknown" if on is None else ("on" if on else "off")


def _govee_look(st: dict) -> str:
    """'on 84%' / 'off' — a light's power, plus its level while on."""
    if st.get("on") and st.get("brightness"):
        return f"on {int(st['brightness'])}%"
    return _onoff(st.get("on"))


def _govee_missed_command(name: str, sent: dict, seen: dict, since) -> Optional[str]:
    """The log line for a light that isn't showing LightEmUp's own last command,
    or None when the change can't be pinned on that (v3.68.12).

    The status check used to call every difference "changed outside LightEmUp",
    including the 3:30 schedule's 84% that the Hex Lights and Rope Light didn't
    take as they powered on (the miss v3.68.8 fixed). It's a miss only when the
    command came AFTER the previous check: that check saw the light as it was,
    so LightEmUp's command is the last thing anyone set. A command the previous
    check already saw, followed by a difference now, is still an outside change."""
    at = sent.get("updated_at")
    if since is None or not at:
        return None
    from datetime import datetime
    try:
        t = datetime.fromisoformat(at).timestamp()
    except ValueError:
        return None
    if t <= since:
        return None
    if sent.get("on") is not None and bool(sent["on"]) != bool(seen.get("on")):
        what, now = _onoff(sent["on"]), _onoff(seen.get("on"))
    elif (sent.get("brightness") and seen.get("brightness")
          and int(sent["brightness"]) != int(seen["brightness"])):
        what, now = f"{int(sent['brightness'])}%", f"at {int(seen['brightness'])}%"
    else:
        return None
    return (f"{name}: LightEmUp's {what} at {time.strftime('%H:%M', time.localtime(t))} "
            f"didn't land. It's {now}, and nothing else has set it since")


# ─── Why a Govee light is silent (v3.75.0) ───────────────────────────────────
# "Not responding" covered three different problems with three different fixes,
# and on 2026-12-03 it took an hour to tell them apart. A Govee bulb re-paired
# with the Wi-Fi (a power cut at the wrong moment does it) comes back at a NEW
# address with LAN Control switched OFF. The Govee app still shows it online,
# through Govee's cloud, while it refuses every local command, so from here it
# looked exactly like a bulb with no power. Now the status check looks for a
# silent light by its network hardware address and says which case it is:
#   lan_off      on the network, local-control port closed (the bulb sends
#                ICMP port-unreachable). Only the Govee app can fix it.
#   quiet        on the network, port not refused, just not answering. If it
#                moved, the MAC-verified new address is adopted.
#   off_network  not on the network at all (no power, or out of Wi-Fi reach).
#                Claimed only for a light whose hardware address was LEARNED:
#                a guess that finds nothing proves nothing.
# The hardware address is learned from the Pi's ARP table whenever a light
# answers, and kept as known_devices.govee[mac]["hw"]. Govee's device id ends
# with it for the bulbs and the ceiling light but NOT for the spotlights, hexa or
# rope, so the id is only a fallback guess for a light never heard from.
_govee_diag: dict = {}        # mac -> {"state", "ip", "text"} while it's silent
_govee_sweep_at = 0.0         # last subnet sweep (they're rate limited)
GOVEE_SWEEP_EVERY_S = 600


def _arp_table() -> dict:
    """{ip: hw} for every complete entry in the Pi's neighbor table. Linux
    only; anywhere else (a dev machine) it's empty and diagnosis is skipped."""
    try:
        with open("/proc/net/arp") as f:
            rows = f.read().splitlines()[1:]
    except OSError:
        return {}
    out = {}
    for row in rows:
        p = row.split()
        # Flags 0x0 = incomplete/failed: nothing answered at that address.
        if len(p) >= 4 and p[2] != "0x0" and p[3] != "00:00:00:00:00:00":
            out[p[0]] = p[3].lower()
    return out


def _govee_hw_candidates(mac: str, info: dict) -> list:
    """The hardware addresses this light could be on the network as: the learned
    one, then the device id's last six bytes (right for some models only)."""
    out = []
    if info.get("hw"):
        out.append(info["hw"].lower())
    parts = (mac or "").lower().replace("-", ":").split(":")
    if len(parts) == 8:
        guess = ":".join(parts[2:])
        if guess not in out:
            out.append(guess)
    return out


def _udp_nudge(ips: list):
    """One tiny datagram to the discard port of each address. Its only job is to
    make the kernel resolve (or re-validate) the address, so the ARP table says
    who is there now: a stale entry for a bulb that has gone turns 'failed'."""
    import socket
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.setblocking(False)
        for ip in ips:
            try:
                s.sendto(b"", (ip, 9))
            except OSError:
                pass
    finally:
        s.close()


def _lan_port_refuses(ip: str) -> bool:
    """Does this address refuse Govee local control? A closed UDP port answers
    with ICMP port-unreachable, which a CONNECTED socket reports as
    ConnectionRefusedError. The payload is `{}`, not a command, so a light with
    LAN Control on ignores it and sends nothing back to port 4002 to be mistaken
    for another light's reply. Two tries: ICMP replies are rate limited."""
    import socket
    from discovery import GOVEE_COMMAND_PORT
    for _ in range(2):
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.settimeout(0.8)
        try:
            s.connect((ip, GOVEE_COMMAND_PORT))
            s.send(b"{}")
            s.recv(64)
        except ConnectionRefusedError:
            return True
        except OSError:
            pass
        finally:
            s.close()
    return False


def _govee_diag_text(d: dict) -> str:
    st, ip = d.get("state"), d.get("ip")
    if st == "lan_off":
        return (f"On the Wi-Fi at {ip} but refusing local control. Turn LAN Control "
                "back on in the Govee app (the light's settings).")
    if st == "quiet":
        return f"On the network at {ip} but not answering LightEmUp."
    if st == "off_network":
        return "Not on the network: no power, or it can't reach the Wi-Fi."
    return ""


def _govee_silent_reason(mac: str) -> Optional[dict]:
    d = _govee_diag.get(mac)
    return {"state": d["state"], "ip": d.get("ip"), "text": d["text"]} if d else None


def _govee_learn_hw(answered: list) -> bool:
    """Record the hardware address each answering light is using. Returns
    whether anything changed (the caller saves)."""
    arp = _arp_table()
    if not arp:
        return False
    known, changed = _known_govee(), False
    for mac, ip in answered:
        hw = arp.get(ip)
        entry = known.get(mac)
        if hw and entry is not None and entry.get("hw") != hw:
            entry["hw"] = hw
            changed = True
    return changed


async def _govee_diagnose(silent: list) -> dict:
    """{mac: diag} for these silent lights. [(mac, info, name)] in."""
    global _govee_sweep_at
    if not silent or not os.path.exists("/proc/net/arp"):
        return {}
    cands = {mac: _govee_hw_candidates(mac, info) for mac, info, _ in silent}

    def locate(arp):
        by_hw = {hw: ip for ip, hw in arp.items()}
        return {mac: next((by_hw[h] for h in hs if h in by_hw), None)
                for mac, hs in cands.items()}

    # Re-validate what the table claims and the addresses we last used, so an
    # entry left over from before the light went is not taken as "it's there".
    where = locate(_arp_table())
    nudge = {ip for ip in where.values() if ip}
    nudge |= {info.get("ip") for _, info, _ in silent if info.get("ip")}
    if nudge:
        await asyncio.to_thread(_udp_nudge, sorted(nudge))
        await asyncio.sleep(1.5)
        where = locate(_arp_table())
    # Still missing: sweep the subnet once (rate limited) to find a new address.
    if any(ip is None for ip in where.values()) and \
            time.time() - _govee_sweep_at > GOVEE_SWEEP_EVERY_S:
        prefixes = {info["ip"].rsplit(".", 1)[0] for _, info, _ in silent
                    if (info.get("ip") or "").count(".") == 3}
        if prefixes:
            _govee_sweep_at = time.time()
            await asyncio.to_thread(_udp_nudge, [f"{p}.{i}" for p in sorted(prefixes)
                                                 for i in range(1, 255)])
            await asyncio.sleep(2.5)
            where = locate(_arp_table())

    out = {}
    for mac, info, name in silent:
        ip = where.get(mac)
        if ip:
            refuses = await asyncio.to_thread(_lan_port_refuses, ip)
            d = {"state": "lan_off" if refuses else "quiet", "ip": ip}
            if ip != info.get("ip"):
                # Found by its hardware address, so the new address is certain: use
                # it. A refusing light gets it too, so the first check after LAN
                # Control is back on reads it, with no wait for a broadcast scan.
                log.info("Govee status check: %s is at %s now (was %s), found by its "
                         "hardware address", name, ip, info.get("ip"))
                info["ip"] = ip
                schedule_save()
        elif info.get("hw"):
            d = {"state": "off_network", "ip": None}
        else:
            continue            # never learned, and the guess found nothing: no claim
        d["text"] = _govee_diag_text(d)
        out[mac] = d
    return out


async def _govee_status_check() -> dict:
    global _govee_status_prev_at
    if scene_manager.get_active_rooms():
        return {"at": _now_iso(), "skipped": "a lightning storm is running"}
    since, _govee_status_prev_at = _govee_status_prev_at, time.time()
    read, changed, missed, silent = 0, [], [], []
    answered, silent_devs = [], []
    answering_changed = False      # a light went silent or came back: repaint badges
    for mac, info in list(_known_govee().items()):
        ip = info.get("ip")
        if not ip or gv_key(mac) in _flashing:    # mid-blink: not its real state
            continue
        name = (config.get("nicknames", {}) or {}).get(gv_key(mac)) or info.get("name") or mac
        try:
            state = await govee_lan_get_state(ip)
        except Exception:
            state = None
        if not state:
            silent.append(name)
            silent_devs.append((mac, info, name))
            if mac not in _govee_silent_since:     # log the start of an outage once
                _govee_silent_since[mac] = time.time()
                answering_changed = True
                log.info("Govee status check: %s stopped answering", name)
            continue
        read += 1
        answered.append((mac, ip))
        if _govee_diag.pop(mac, None):
            answering_changed = True
        gone_since = _govee_silent_since.pop(mac, None)
        # A copy: _remember_observed_govee overwrites the entry with what it saw.
        prev = dict(config.get("device_state", {}).get(gv_key_for_ip(ip, mac)) or {})
        if _remember_observed_govee({"ip": ip, "mac": mac}, state):
            # A light that was gone lost power; that's not a command missing.
            miss = None if gone_since is not None else \
                _govee_missed_command(name, prev, state, since)
            if miss:
                missed.append(name)
                log.info("Govee status check: %s", miss)
            else:
                changed.append(f"{name}: {_govee_look(prev)} → {_govee_look(state)}")
        if gone_since is not None:
            answering_changed = True
            log.info("Govee status check: %s answering again after %d min "
                     "(silent since %s), now %s", name,
                     round((time.time() - gone_since) / 60),
                     time.strftime("%H:%M", time.localtime(gone_since)),
                     _onoff(state.get("on")))
    if changed:
        log.info("Govee status check: %d changed outside LightEmUp (%s)",
                 len(changed), ", ".join(changed))
    # Learn each answering light's hardware address, then say WHY the silent
    # ones are silent (v3.75.0). Logged only when a light's diagnosis changes.
    if _govee_learn_hw(answered):
        schedule_save()
    try:
        diags = await _govee_diagnose(silent_devs)
    except Exception:
        log.exception("Govee status check: diagnosing silent lights failed")
        diags = {}
    for mac, _info, name in silent_devs:
        d, prev = diags.get(mac), _govee_diag.get(mac)
        if d is None:
            if _govee_diag.pop(mac, None):
                answering_changed = True
            continue
        if not prev or (prev["state"], prev.get("ip")) != (d["state"], d.get("ip")):
            answering_changed = True
            (log.warning if d["state"] == "lan_off" else log.info)(
                "Govee status check: %s: %s", name, d["text"])
        _govee_diag[mac] = d
    if changed or missed or answering_changed:
        publish_event("govee")
    return {"at": _now_iso(), "read": read, "changed": changed, "missed": missed,
            "silent": silent,
            "why": {n: _govee_diag[m]["text"] for m, _i, n in silent_devs if m in _govee_diag}}


async def _govee_status_loop():
    await _recovery_done.wait()        # never read lights a recovery is still setting
    last = 0.0
    while True:
        await asyncio.sleep(15)        # short tick, so a changed interval applies soon
        mins = _govee_status_minutes()
        if not mins or time.monotonic() - last < mins * 60:
            continue
        last = time.monotonic()
        try:
            _govee_status_last.clear()
            _govee_status_last.update(await _govee_status_check())
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("Govee status check failed")
        try:
            await _kasa_status_check()        # Kasa rides the same interval (v3.73.0)
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("Kasa status check failed")
        try:
            await _aidot_status_check()       # and AiDot (v3.76.0)
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("AiDot status check failed")


class GoveeStatusRefreshRequest(BaseModel):
    minutes: int


@app.get("/api/govee/status-refresh")
async def get_govee_status_refresh():
    return {"minutes": _govee_status_minutes(), "choices": list(GOVEE_STATUS_CHOICES),
            "last": _govee_status_last or None}


@app.post("/api/govee/status-refresh")
async def set_govee_status_refresh(req: GoveeStatusRefreshRequest):
    if req.minutes not in GOVEE_STATUS_CHOICES:
        raise HTTPException(400, f"minutes must be one of {list(GOVEE_STATUS_CHOICES)}")
    config["govee_status_refresh_min"] = req.minutes
    save_config(config)
    return {"success": True, "minutes": req.minutes}


@app.get("/api/discover/govee")
async def discover_govee():
    """Discover Govee devices via LAN and fetch their current state.

    Also tracks every device we've ever seen in config.known_devices.govee
    (keyed by MAC) and reports any known devices that are currently absent
    so the UI can flag them. Removing a device from the known list is via
    DELETE /api/govee/known/{mac}.
    """
    from datetime import date
    devices = await discover_govee_lan()

    # Fetch state for each device sequentially (they all share port 4002)
    for dev in devices:
        try:
            state = await govee_lan_get_state(dev["ip"])
            if state:
                _remember_observed_govee(dev, state)
                dev["state"] = {
                    "on": state.get("on", False),
                    "brightness": state.get("brightness", 0),
                    "color": state.get("color", {}),
                    "color_temp": state.get("color_temp", 0),
                    "reachable": True,
                }
            else:
                dev["state"] = {"on": False, "brightness": 0, "reachable": True}
        except Exception:
            dev["state"] = {"on": False, "brightness": 0, "reachable": False}

    # Overlay the last color/temp/on/brightness we set via LightEmUp so the
    # returned devices are render-ready (Govee LAN devStatus doesn't report color
    # reliably). The frontend no longer merges this itself — it just paints what
    # the backend returns.
    device_state = config.get("device_state", {})
    for dev in devices:
        stored = device_state.get(gv_key_for_ip(dev.get("ip"), dev.get("mac")))
        if not stored:
            continue
        st = dev.setdefault("state", {})
        if stored.get("r") is not None and stored.get("g") is not None and stored.get("b") is not None:
            st["color"] = {"r": stored["r"], "g": stored["g"], "b": stored["b"]}
            st["color_temp"] = None
        elif stored.get("color_temp_kelvin") is not None:
            st["color_temp"] = stored["color_temp_kelvin"]
            st["color"] = None
        if st.get("on") is None and stored.get("on") is not None:
            st["on"] = stored["on"]
        if st.get("brightness") is None and stored.get("brightness") is not None:
            st["brightness"] = stored["brightness"]

    # Upsert seen devices into the known set and compute the missing list.
    if "known_devices" not in config:
        config["known_devices"] = {"govee": {}}
    if "govee" not in config["known_devices"]:
        config["known_devices"]["govee"] = {}
    known = config["known_devices"]["govee"]
    today = date.today().isoformat()
    seen_macs = set()
    config_changed = False
    for dev in devices:
        mac = dev.get("mac") or dev.get("ip")
        if not mac:
            continue
        seen_macs.add(mac)
        prior = known.get(mac, {})
        new_entry = {
            "mac": mac,
            "ip": dev.get("ip"),
            "sku": dev.get("sku"),
            "name": dev.get("name"),
            "last_seen": today,
        }
        if prior.get("hw"):
            new_entry["hw"] = prior["hw"]    # the learned hardware address (v3.75.0)
        if prior != new_entry:
            known[mac] = new_entry
            config_changed = True

    # Assume-presence: a Govee LAN scan is lossy, so a device that didn't reply
    # to THIS scan isn't necessarily gone. Every device that did reply is marked
    # responding; every known device that didn't is appended as a non-responding
    # entry, rendered from its last-known state (device_state). Control is
    # fire-and-forget UDP to the stored IP, so these stay fully controllable —
    # the UI just badges them "not responding now". `missing` is still returned
    # for the Settings forget/re-scan affordance.
    heard_at = time.time()
    for dev in devices:
        dev["responding"] = True
        if dev.get("mac"):
            _govee_scan_heard[dev["mac"]] = heard_at
            _govee_diag.pop(dev["mac"], None)        # it answered: no longer silent
    if _govee_learn_hw([(d["mac"], d["ip"]) for d in devices if d.get("mac") and d.get("ip")]):
        config_changed = True

    missing = []
    for mac, entry in known.items():
        if mac in seen_macs:
            continue
        ip = entry.get("ip")
        sku = entry.get("sku")
        absent = {
            "ip": ip,
            "device": mac,
            "mac": mac,
            "sku": sku,
            "type": "govee",
            "name": entry.get("name") or sku or "Govee Device",
            "capabilities": {"has_color": True, "has_brightness": True, "has_segments": False},
            "responding": False,
            "last_seen": entry.get("last_seen"),
            "state": {"on": None, "brightness": None, "reachable": False},
        }
        why = _govee_silent_reason(mac)
        if why:
            absent["silent_reason"] = why
        stored = device_state.get(gv_key(mac))
        if stored:
            st = absent["state"]
            if stored.get("r") is not None and stored.get("g") is not None and stored.get("b") is not None:
                st["color"] = {"r": stored["r"], "g": stored["g"], "b": stored["b"]}
            elif stored.get("color_temp_kelvin") is not None:
                st["color_temp"] = stored["color_temp_kelvin"]
            if stored.get("on") is not None:
                st["on"] = stored["on"]
            if stored.get("brightness") is not None:
                st["brightness"] = stored["brightness"]
        devices.append(absent)
        missing.append({**entry, "silent_reason": why} if why else entry)

    if config_changed:
        save_config(config)

    return {"devices": devices, "missing": missing}


@app.delete("/api/govee/known/{mac:path}")
async def remove_known_govee(mac: str):
    """Forget a known Govee device so it no longer surfaces as missing."""
    known = config.get("known_devices", {}).get("govee", {})
    if mac in known:
        del known[mac]
        save_config(config)
        return {"success": True, "removed": mac}
    return {"success": False, "reason": "not found"}


@app.get("/api/discover/govee/cloud")
async def discover_govee_cloud():
    """Discover Govee devices via Cloud API (fallback)."""
    api_key = config.get("govee_api_key")
    if not api_key:
        raise HTTPException(400, "No Govee API key configured")
    devices = await govee_cloud_get_devices(api_key)
    return {"devices": devices}


@app.get("/api/discover/all")
async def discover_all():
    """Run full discovery for all device types."""
    hue_bridges = await discover_hue_bridge()
    govee_devices = await discover_govee_lan()

    hue_lights = []
    hue_groups = []
    ip = config.get("hue_bridge_ip") or (hue_bridges[0]["ip"] if hue_bridges else None)
    username = config.get("hue_username")

    if ip and username:
        hue_lights = await get_hue_lights(ip, username)
        hue_groups = await get_hue_groups(ip, username)

    return {
        "hue": {
            "bridges": hue_bridges,
            "lights": hue_lights,
            "groups": hue_groups,
            "paired": bool(username),
        },
        "govee": {
            "devices": govee_devices,
        },
    }


# ─── Hue Control Endpoints ──────────────────────────────────────────────────

def _hue_xy_to_rgb(xy, bri):
    """Hue CIE xy + brightness → display RGB (wide-gamut D65). Mirror of the old
    frontend hueXYToRGB so the backend serves render-ready colors."""
    if not xy or len(xy) < 2:
        return None
    x, y = xy[0], xy[1]
    if not y:
        return None
    z = 1.0 - x - y
    Y = (bri or 254) / 254
    X = (Y / y) * x
    Z = (Y / y) * z
    r = X * 1.656492 - Y * 0.354851 - Z * 0.255038
    g = -X * 0.707196 + Y * 1.655397 + Z * 0.036152
    b = X * 0.051713 - Y * 0.121364 + Z * 1.011530

    def gamma(v):
        return 12.92 * v if v <= 0.0031308 else 1.055 * (v ** (1.0 / 2.4)) - 0.055

    return {
        "r": max(0, min(255, round(gamma(r) * 255))),
        "g": max(0, min(255, round(gamma(g) * 255))),
        "b": max(0, min(255, round(gamma(b) * 255))),
    }


@app.get("/api/hue/lights")
async def hue_lights():
    ip = config.get("hue_bridge_ip")
    username = config.get("hue_username")
    if not ip or not username:
        raise HTTPException(400, "Hue Bridge not paired")
    lights = await get_hue_lights(ip, username)
    # Attach a render-ready RGB derived from the reported xy so the frontend
    # paints the current color from backend data instead of converting itself.
    for light in lights:
        st = light.get("state") or {}
        if st.get("color") is None and st.get("xy"):
            rgb = _hue_xy_to_rgb(st.get("xy"), st.get("brightness"))
            if rgb:
                st["color"] = rgb
                light["state"] = st
    return {"lights": lights}


@app.get("/api/hue/groups")
async def hue_groups():
    ip = config.get("hue_bridge_ip")
    username = config.get("hue_username")
    if not ip or not username:
        raise HTTPException(400, "Hue Bridge not paired")
    groups = await get_hue_groups(ip, username)
    return {"groups": groups}


def _rgb_to_hue_xy(r: int, g: int, b: int) -> tuple:
    """RGB (0-255) → (Hue xy [x, y], luminance Y 0..1), wide gamut D65.

    The ONE conversion every Hue color path uses (v3.57.2). The room Controls
    color used to send hue/sat from a separate "simplified" conversion, and no
    check in this app can judge hue/sat — so when two front door bulbs missed a
    room-wide red, every verify passed them and nothing was re-sent. In xy, the
    same 25s check that already runs reads pink-vs-red and repairs it."""
    def gamma(v):
        v = v / 255.0
        return pow(v, 2.2) if v > 0.04045 else v / 12.92
    rr, gg, bb = gamma(r), gamma(g), gamma(b)
    X = rr * 0.664511 + gg * 0.154324 + bb * 0.162028
    Y = rr * 0.283881 + gg * 0.668433 + bb * 0.047685
    Z = rr * 0.000088 + gg * 0.072310 + bb * 0.986039
    total = X + Y + Z
    if total > 0:
        return [round(X / total, 4), round(Y / total, 4)], Y
    return [0.3127, 0.3290], Y   # D65 white


# The route decorator sits on control_hue_light ITSELF. v3.57.2 inserted the
# helper above between the two, so FastAPI routed POST /api/hue/light to the
# helper — every Hue light card failed with 422 for three days (v3.58.2).
@app.post("/api/hue/light")
async def control_hue_light(req: HueLightStateRequest):
    ip = config.get("hue_bridge_ip")
    username = config.get("hue_username")
    if not ip or not username:
        raise HTTPException(400, "Hue Bridge not paired")

    key = f"hue:{req.light_id}"
    # Level-only, on a light the caller says is off: remember it, send nothing —
    # unless the BRIDGE says it is on (v3.50.0). The caller's view is only as
    # fresh as its last refresh, and nothing refreshed it when Google or the Hue
    # app switched a light on; deferring then saved the level for a power-on that
    # never came, and the slider appeared to do nothing at all.
    was_on = False
    if req.defer and req.brightness is not None and req.on is None:
        if not (await _hue_live_on([req.light_id])).get(str(req.light_id)):
            set_pending_brightness(key, round(req.brightness * 100 / 254))
            return {"success": True, "deferred": True, "state": {}}
        was_on = True
        log.info("Hue light %s: shown as off, but the bridge says it's on — "
                 "setting the level now", req.light_id)

    state = {}
    if req.on is not None:
        state["on"] = req.on
    if req.brightness is not None:
        state["bri"] = max(1, min(254, req.brightness))
        set_pending_brightness(key, None)     # a real level supersedes any pending one
    elif req.on is True:
        # Turning on with no level of its own: this is where a level chosen while
        # the light was off finally lands.
        want = pending_brightness(key)
        if want is not None:
            state["bri"] = max(1, min(254, round(want * 254 / 100)))
            set_pending_brightness(key, None, applied=True)
    if req.hue is not None:
        state["hue"] = req.hue
    if req.saturation is not None:
        state["sat"] = req.saturation
    if req.color_temp is not None:
        state["ct"] = req.color_temp

    # RGB → Hue xy color space (wide gamut D65)
    if req.r is not None and req.g is not None and req.b is not None:
        state["xy"], Y = _rgb_to_hue_xy(req.r, req.g, req.b)
        # Only derive brightness from the color's luminance if this command carries
        # no level of its own. `req.brightness is None` asked a different question
        # (v3.51.1): a level chosen while the light was OFF is consumed into
        # state["bri"] a few lines above, and this then overwrote it with the
        # luminance — so picking a color on an off light silently threw away the
        # level saved for its next power-on. The v3.45.0 feature, not working for
        # that one gesture.
        if "bri" not in state:
            state["bri"] = max(1, min(254, int(Y * 254)))

    # Only what this light can take (v3.50.0): a dimmable bulb has no color and no
    # color temperature, and asking for one only earned a refusal. Trimmed HERE and
    # not just on the wire, so the record and the verify's expectation are what
    # was actually sent.
    state = hue_supported_state(req.light_id, state)
    if not state:
        return {"success": True, "state": {}, "unsupported": True}
    success = await set_hue_light_state(ip, username, req.light_id, state)
    # A refusal the table didn't predict has now taught it; trim again so the
    # record doesn't claim a parameter the light never took.
    state = hue_supported_state(req.light_id, state)
    if success:
        record_hue_state(req.light_id, state)  # last-known, for power recovery
        # Verify discrete actions only. Presence of `on` is an exact proxy for
        # "settled click" in this UI: the card's toggle sends {on}, a color/CT
        # pick sends {on:true, …}, while the brightness and color-wheel DRAGS
        # send {brightness} / {r,g,b} with no `on`. Drags commit every 180ms
        # (useThrottledControl), so verifying those would mean a GET per tick.
        # Bulk callers opt out — they register one batch for the whole run.
        if "on" in state and not _in_bulk_hue.get():
            schedule_hue_verify({req.light_id: state})
    publish_event("hue", key=f"hue:{req.light_id}")
    # `state` is echoed back so bulk callers can collect exactly what was sent and
    # hand it to schedule_hue_verify (which re-sends this dict verbatim on a miss).
    out = {"success": success, "state": state}
    if was_on:
        out["was_on"] = True     # the caller's "off" was stale; it should re-read
    return out


# ─── Hue verify-and-repair ──────────────────────────────────────────────────
# The bridge returns HTTP 200 as soon as it QUEUES a command, so a Zigbee
# delivery failure downstream is completely invisible at the HTTP layer — the
# classic symptom is one lamp in a room staying on after "all off" while every
# PUT logged 200. Retrying on a non-200 therefore fixes nothing; you have to read
# the state back: ONE GET of all lights (a single request regardless of light
# count), then re-send only to the lights that didn't take.
HUE_VERIFY_SETTLE_S = 0.6      # let the mesh apply before reading back
HUE_VERIFY_BRI_TOLERANCE = 3   # bridge rounds brightness; don't chase 1-2 off
# A SECOND look, minutes later. See schedule_hue_late_verify for why 0.6s can't
# see a silent Zigbee drop.
HUE_LATE_VERIFY_S = 150
# A manual apply gets a SHORTER second look: you are standing there watching, so
# a light that missed should be fixed in seconds, and a short window barely
# overlaps "actually, I wanted that lamp off".
HUE_APPLY_VERIFY_S = 25
# The FIRST color-aware look, timed from the end of the HUE WRITES rather than
# from the end of the whole apply (v3.47.0).
#
# This is the number that actually mattered. The three transports are
# independent and have been applied concurrently since v3.44.0, but the
# color-aware verify was still scheduled after `gather(early, deferred)` — so it
# waited on the rate-limited Govee segment calls, which a Zigbee bulb owes
# nothing. Living Room, 2026-09-04: Hue writes finished at 21:10:17, the cloud
# segment calls ran to 21:10:43, and the color check landed at 21:11:08. Fifty-one
# seconds, of which fifty were spent waiting on strips. Long enough that the
# household explanation for a missed light had become "wait, it'll fix itself".
#
# 8s is comfortably past the ~0.6s window where the bridge still answers from its
# own optimistic model (which is why the fast pass must never judge color), and
# well inside the span over which a bridge read has been observed to reflect the
# truth — the 2026-09-04 miss was already visible at 27s. It is also short enough
# that it cannot plausibly fight a deliberate change: nobody applies a scene and
# then switches one lamp off within eight seconds meaning it to stick.
#
# The later passes remain as BACKSTOPS, not as the primary mechanism.
HUE_COLOR_VERIFY_S = 8
# The first delayed look after a room's ON/OFF (v3.60.4), for the same reasons as
# the color check above; the 25s and (for an off) 150s passes stay as backstops.
HUE_POWER_VERIFY_S = 8
# How far the reported color may sit from what we asked before the late pass calls
# it a MISS rather than gamut clamping. Observed clamps on this bridge run to
# ~0.08 (Front Door: asked [0.6128,0.3524], settled [0.6768,0.3094]); the miss
# that prompted this was 0.43. 0.15 separates them with room to spare, and the
# same ceiling stops _reconcile_expectations absorbing a miss as if it were a clamp.
HUE_XY_REPAIR_TOL = 0.15

# Verification is COALESCED: callers register expectations here rather than each
# spawning its own read-back, and a single drain task services them. Without this,
# a room press that fans out client-side through /api/hue/light (app.js does
# exactly that for room + "Unassigned" controls) would cost one GET per light.
# Now any number of commands landing within a settle window share ONE GET.
_hue_verify_pending: dict = {}
_hue_verify_since: dict = {}   # light id -> its write count when the expectation was made
_hue_verify_task: Optional[asyncio.Task] = None


# ─── One bridge read, shared (v3.50.0) ───────────────────────────────────────
# Every room's power command now arms its own delayed checks, so "All lights off"
# over ten rooms wakes ten checks within a second of each other, and each used
# to GET every light. A caller arriving while a read is in flight now waits for
# that read, and one that can use a slightly older answer (`max_age`) takes the
# last. The checks stay per ROOM on purpose: the whole-set rule in
# _hue_verify_repair judges each room on its own, which one merged batch for the
# house would lose.
_hue_read_cache: dict = {"at": 0.0, "lights": None}
_hue_read_inflight: Optional[asyncio.Future] = None


async def _hue_read_all(max_age: float = 0.0) -> list:
    global _hue_read_inflight
    cached = _hue_read_cache["lights"]
    if max_age > 0 and cached is not None and time.monotonic() - _hue_read_cache["at"] <= max_age:
        return cached
    if _hue_read_inflight is not None and not _hue_read_inflight.done():
        return await asyncio.shield(_hue_read_inflight)
    fut = asyncio.get_running_loop().create_future()
    _hue_read_inflight = fut
    try:
        lights = await get_hue_lights(config.get("hue_bridge_ip"), config.get("hue_username"))
    except BaseException as e:
        fut.set_exception(e if isinstance(e, Exception) else RuntimeError("bridge read cancelled"))
        fut.exception()          # retrieved: a failed read nobody shared must not warn
        raise
    finally:
        if _hue_read_inflight is fut:
            _hue_read_inflight = None
    _hue_read_cache.update(at=time.monotonic(), lights=lights)
    fut.set_result(lights)
    return lights


async def _hue_live_on(light_ids) -> dict:
    """{light_id: True} for each of these lights the bridge reports ON and
    reachable. Whatever it can't say — no bridge, a failed read — is absent, so
    the caller treats it as "not known to be on"."""
    if not config.get("hue_bridge_ip") or not config.get("hue_username"):
        return {}
    try:
        lights = await _hue_read_all(max_age=2.0)   # a drag commits every 180ms
    except Exception as e:
        log.debug("Live-on check: bridge read failed (%s)", e)
        return {}
    want = {str(x) for x in light_ids}
    return {str(l.get("id")): True for l in lights or []
            if str(l.get("id")) in want
            and (l.get("state") or {}).get("on")
            and (l.get("state") or {}).get("reachable", True)}


async def _defer_room_level(room_name: str, room: dict, pct: int) -> dict:
    """A level dragged on a room the caller shows as OFF (v3.45.0): remember it
    for each member's next power-on and send nothing — except to Hue lights the
    bridge says are actually ON, which get it now (v3.50.0). Govee is still
    deferred on the caller's word: its state is a blocking LAN read, not
    something to do on every tick of a drag."""
    # A room shown as off can still be animating (the caller's view is stale, or
    # the show lit it). Retune rather than let the next step undo this (v3.53.2).
    _retune_lightshow_brightness(room_name, pct)
    hue_ids = [str(x) for x in room.get("hue_light_ids", [])]
    live = await _hue_live_on(hue_ids) if hue_ids else {}
    ip, username = config.get("hue_bridge_ip"), config.get("hue_username")
    dimmed = []
    for lid in hue_ids:
        if not live.get(lid):
            set_pending_brightness(f"hue:{lid}", pct)
            continue
        state = {"bri": max(1, min(254, round(pct * 254 / 100)))}
        set_pending_brightness(f"hue:{lid}", None)
        if await set_hue_light_state(ip, username, lid, state):
            record_hue_state(lid, state)
        dimmed.append(lid)
    for slug in room.get("govee_devices", []):
        set_pending_brightness(f"govee:{slug}", pct)
    for slug in room.get("aidot_devices") or []:        # v3.76.0
        set_pending_brightness(f"aidot:{slug}", pct)
    if dimmed:
        log.info("Room %r: shown as off, but %d Hue light(s) are on — set the level on "
                 "those now", room_name, len(dimmed))
        publish_event("room", room=room_name)
    return {"success": True, "deferred": True, "room": room_name, "live": dimmed}


def _arm_power_backstops(label: str, expectations: dict, since: dict, on: bool):
    """The delayed checks for a power command (v3.50.0); only schedules had them.
    25s for on and off — long enough for the bridge to stop echoing us, short
    enough not to fight a change of mind. An OFF also gets the 150s look: the
    bridge can take minutes to admit a dropped frame (2026-09-02: clean reads at
    +0.6s and +11s, a dark bulb all evening), and a missed off is the one that
    burns all night. Both leave any light LightEmUp has written since (`since`),
    and a room of three or more turned wholly back on by voice is left alone by
    the whole-set rule."""
    if not expectations:
        return
    reason = f"{label} turned {'on' if on else 'off'}"
    # v3.60.4: a first look at 8s too. With only the 25s check, a missed off was
    # still visibly on long enough to be pressed again — which turned the room ON
    # (2026-10-08) and handed every check a "newer command" to stand aside for.
    schedule_hue_late_verify(expectations, reason, delay=HUE_POWER_VERIFY_S, since=since)
    schedule_hue_late_verify(expectations, reason, delay=HUE_APPLY_VERIFY_S, since=since)
    if not on:
        schedule_hue_late_verify(expectations, reason, delay=HUE_LATE_VERIFY_S, since=since)


def schedule_hue_verify(expectations: dict, since: Optional[dict] = None):
    """Queue {light_id: state_as_sent} for read-back. Cheap and synchronous —
    merges into the pending map and ensures the drain task is running. A later
    expectation for the same light wins (it's the more recent intent).

    `since` is each light's write count at the moment the expectation was made
    (see `hue_write_seq`). Omit it and it is taken now, which is right for a
    caller that has just written; a caller registering an OLDER expectation must
    pass the count from back then, or a newer command gets reversed."""
    global _hue_verify_task
    if not expectations:
        return
    if not config.get("hue_bridge_ip") or not config.get("hue_username"):
        return
    for k, v in expectations.items():
        _hue_verify_pending[str(k)] = v
        _hue_verify_since[str(k)] = (since or {}).get(str(k), hue_write_seq(k))
    if _hue_verify_task is None or _hue_verify_task.done():
        _hue_verify_task = asyncio.create_task(_hue_verify_drain())


def schedule_hue_late_verify(expectations: dict, reason: str = "",
                             delay: Optional[float] = None, since: Optional[dict] = None):
    """A SECOND verify pass, ~2.5 minutes after the first. For applies nobody is
    watching — i.e. schedules.

    **Why the 0.6s pass cannot catch a silent Zigbee drop.** `GET /lights` is
    answered from the BRIDGE's own state model, and the bridge updates that model
    the moment it accepts a command for a `reachable` light — it does not read the
    bulb back. So the fast verify sincerely reports `on: true` whether or not the
    frame ever reached the bulb. It catches the bridge disagreeing with us (the
    "bri won't change while off" case that produced v3.10.0); it is structurally
    blind to the mesh losing a command.

    Worked example, 2026-09-02: the sunset palette fired at 19:32:02 and PUT
    `{on, bri:254, xy}` to light 28. Verify passes at 19:32:03 and 19:32:14 both
    found nothing to repair. Nothing else wrote to that light all evening, and it
    was dark — with the bridge still holding `bri: 254, reachable: true`. Given
    time the bridge does converge on the truth, so a later look would have seen
    `on: false` and re-sent.

    **A newer command always wins (v3.48.3).** A late repair re-asserts a look
    after the fact. It used to do that unconditionally, so a second scene, a color
    picked on a card, or a lightshow frame inside the window got reversed. The
    expectation now carries each light's write count from when it was made
    (`since`, taken here if the caller doesn't supply an older one), and
    `_hue_verify_repair` leaves any light that has been written since. A change
    made OUTSIDE LightEmUp can't be counted; see the whole-set rule there."""
    if not expectations:
        return
    if not config.get("hue_bridge_ip") or not config.get("hue_username"):
        return
    # Taken NOW, synchronously — not when the task wakes, by which time the newer
    # command it exists to respect may already have been counted.
    snap = {str(k): (since or {}).get(str(k), hue_write_seq(k)) for k in expectations}

    async def _later():
        try:
            # Resolved HERE, not as a default argument: a default binds the
            # constant at def time, so anything that overrides HUE_LATE_VERIFY_S
            # later — a test, a future setting — would be silently ignored.
            await asyncio.sleep(HUE_LATE_VERIFY_S if delay is None else delay)
            log.info("Hue late verify: re-checking %d light(s) from %s",
                     len(expectations), reason or "a scheduled apply")
            await _hue_verify_repair({str(k): v for k, v in expectations.items()},
                                     compare_color=True, since=snap)
        except asyncio.CancelledError:
            pass
        except Exception:
            log.exception("Hue late verify failed")

    asyncio.create_task(_later(), name="hue-late-verify")


async def _hue_verify_drain(settle_s: float = HUE_VERIFY_SETTLE_S):
    """Wait out the settle, then verify everything queued in one pass. Loops so
    commands that arrive *during* a pass get their own pass rather than being
    dropped — but still only one GET per settle window."""
    try:
        while _hue_verify_pending:
            await asyncio.sleep(settle_s)
            batch = dict(_hue_verify_pending)
            since = {k: _hue_verify_since.pop(k) for k in batch if k in _hue_verify_since}
            _hue_verify_pending.clear()
            await _hue_verify_repair(batch, since=since)
    except asyncio.CancelledError:
        pass
    except Exception:
        log.exception("Hue verify drain failed")


# How long after an apply a stored expectation may still be reconciled against
# what the bridge actually settled on. Deliberately short — see below.
EXPECT_RECONCILE_WINDOW_S = 45


def _reconcile_expectations(actual: dict) -> bool:
    """Replace "the color we asked for" with "the color the bridge settled on"
    in any JUST-WRITTEN room record. Returns True if anything changed.

    The bridge gamut-clamps. Ask an outdoor bulb for a saturated cyan and it
    reports back the nearest color it can physically make, and for a hard clamp
    that lands well outside HUE_XY_TOLERANCE — one of Dan's Front Door lights was
    asked for xy [0.184, 0.284] and settled at [0.157, 0.379], a dy of 0.095.
    Comparing later against what we ASKED for then declares the room changed
    forever, minutes after LightEmUp itself set it. That's the precise false
    alarm this whole feature exists in order not to raise, and loosening the
    tolerance enough to swallow it (~0.12) would let a genuinely different color
    hide inside it. Comparing against what the bridge SETTLED ON fixes it exactly
    and costs nothing: these lights were just read for the verify.

    STRICTLY bounded to records written moments ago. Reconciling an old record
    would quietly rewrite the evidence that something else changed the room —
    erasing divergence rather than reporting it, which is far worse than the bug
    it fixes. Same reason a light whose brightness didn't take is skipped: a
    repair is in flight, and baking in the wrong state would hide the miss."""
    from datetime import datetime
    now = datetime.now().astimezone()
    changed = False
    for entry in (config.get("room_last_applied", {}) or {}).values():
        expect = entry.get("expect_hue")
        if not expect:
            continue
        try:
            when = datetime.fromisoformat(entry.get("at") or "")
        except (ValueError, TypeError):
            continue
        if abs((now - when).total_seconds()) > EXPECT_RECONCILE_WINDOW_S:
            continue
        for light_id, sent in expect.items():
            cur = actual.get(str(light_id))
            if not cur or not cur.get("reachable", True) or not cur.get("on"):
                continue
            if sent.get("on") is False:
                continue
            want_bri = sent.get("bri")
            if want_bri is not None and \
                    abs(int(cur.get("brightness") or 0) - int(want_bri)) > HUE_VERIFY_BRI_TOLERANCE:
                continue
            mode = cur.get("color_mode")
            cxy = cur.get("xy")
            if "xy" in sent and mode == "xy" and isinstance(cxy, (list, tuple)) and len(cxy) == 2:
                settled = [round(float(cxy[0]), 4), round(float(cxy[1]), 4)]
                # Reconciliation exists for CLAMPING, which is small. A large gap
                # is not a clamp, it is a command that never landed — and baking it
                # in would erase the only evidence of the miss, leaving both the
                # repair and "Changed since" blind. The brightness guard above
                # catches most of these; this catches the rest.
                try:
                    if math.dist([float(v) for v in sent["xy"]], settled) > HUE_XY_REPAIR_TOL:
                        continue
                except (TypeError, ValueError):
                    continue
                if settled != list(sent["xy"]):
                    log.info("Expectation reconciled: light %s asked xy %s, bridge settled %s",
                             light_id, sent["xy"], settled)
                    sent["xy"] = settled
                    changed = True
            elif "ct" in sent and mode == "ct" and cur.get("color_temp") is not None:
                if int(cur["color_temp"]) != int(sent["ct"]):
                    sent["ct"] = int(cur["color_temp"])
                    changed = True
    return changed


# A missed ON/OFF is re-sent HUE_POWER_REPAIR_SENDS times in all, this far apart
# (v3.60.4). One re-send was not enough: on 2026-10-08 lights 16 and 22 missed the
# room off AND both single re-sends, and stayed lit until sent by hand. Reading the
# bridge back between attempts can't help — it records our command as done the
# moment it accepts it and only learns the truth minutes later — and an on/off is
# harmless to repeat, so repeat it. The later checks still judge the outcome.
HUE_POWER_REPAIR_SENDS = 3
HUE_POWER_REPAIR_GAP_S = 2.0


async def _hue_repeat_power(ip: str, username: str, states: dict, since: Optional[dict]):
    """The 2nd and later re-sends of a missed on/off. Stops for any light that has
    had a newer command since, exactly like the first re-send."""
    try:
        for attempt in range(2, HUE_POWER_REPAIR_SENDS + 1):
            await asyncio.sleep(HUE_POWER_REPAIR_GAP_S)
            for lid, state in states.items():
                if since and lid in since and hue_write_seq(lid) != since[lid]:
                    continue
                try:
                    with hue_repair_scope():
                        await set_hue_light_state(ip, username, lid, state)
                except Exception as e:
                    log.warning("Hue verify: re-send %d failed for %s: %s", attempt, lid, e)
        log.info("Hue verify: re-sent on/off to %s %d times in all",
                 ", ".join(sorted(states)), HUE_POWER_REPAIR_SENDS)
    except asyncio.CancelledError:
        pass


# Which commands a check has already re-sent, so a later check of the SAME
# command can see that the room was changed back again (v3.71.0). Keyed by
# (light id, its write count when the command was made): every check of one
# command carries the same count, and a re-send doesn't advance it
# (hue_repair_scope). Memory only; entries go after HUE_RESENT_KEEP_S.
_hue_resent: dict = {}
HUE_RESENT_KEEP_S = 600


def _hue_note_resent(lid: str, since: Optional[dict]):
    if not since or lid not in since:
        return
    now = time.monotonic()
    for k in [k for k, t in _hue_resent.items() if now - t > HUE_RESENT_KEEP_S]:
        del _hue_resent[k]
    _hue_resent[(lid, since[lid])] = now


def _hue_leave_alone(live: dict, repaired: list, unreachable: list, judged: int,
                     since: Optional[dict]):
    """The two rules that keep a check from fighting a person (v3.71.0). Returns
    (repaired, unreachable, judged) with what may still be re-sent, plus why
    anything was dropped, or None for "leave the whole set".

    The bridge never says who changed a light, so an Alexa "off" and a dropped
    "on" read the same. Bedroom, 2026-11-14: the sunset schedule turned both
    lights on, a nap turned them off by voice at once, and the 8s and 150s
    checks each switched them back on. The whole-set rule below needs three
    lights, because two can genuinely both miss (Front Door, 2026-09-02).

    1. A room set to "Leave it when someone else changes it"
       (`room_leave_changes`): when every light of that room this check can
       judge disagrees, none of them is re-sent, including one the bridge has
       lost for a minute. A partial miss is still repaired.
    2. Don't fight twice, in every room: when every light judged disagrees AND
       a check has already re-sent this command to all of them, it was changed
       back after the re-send, so it's a person. Partial misses are untouched,
       so a stubborn bulb or two in a big room is still re-sent each pass."""
    wrong = {lid for lid, _ in repaired}
    unreach = set(unreachable)
    leave_rooms = {r for r, on in (config.get("room_leave_changes", {}) or {}).items() if on}
    dropped = set()
    for room_name in leave_rooms:
        members = {str(x) for x in (config.get("rooms", {}).get(room_name) or {})
                   .get("hue_light_ids", [])} & set(live)
        judged_here = members - unreach
        if judged_here and judged_here <= wrong:
            log.info("Hue verify: every light in %s changed since it was set — leaving "
                     "it, as that room is set to (%s)", room_name,
                     ", ".join(sorted(judged_here)))
            dropped |= members
    if dropped:
        judged -= len((wrong - unreach) & dropped)
        repaired = [(lid, why) for lid, why in repaired if lid not in dropped]
        unreachable = [lid for lid in unreachable if lid not in dropped]
    if repaired and len(repaired) == judged and since and all(
            lid in since and (lid, since[lid]) in _hue_resent for lid, _ in repaired):
        log.info("Hue verify: %s changed back again after a re-send — treating it as "
                 "a deliberate change and not reversing it again",
                 ", ".join(sorted(lid for lid, _ in repaired)))
        return None
    return repaired, unreachable, judged


async def _hue_verify_repair(expectations: dict, compare_color: bool = False,
                             since: Optional[dict] = None):
    """expectations: {light_id: state_dict_as_sent}. Re-sends to any light whose
    reported state disagrees with what we asked for. Assumes the caller has
    already waited for the mesh to settle.

    Only `on` and `bri` are compared. Color (xy/ct) is deliberately NOT checked:
    the bridge gamut-clamps and rounds it, so an exact comparison would report
    permanent false mismatches and re-send forever."""
    if not expectations:
        return
    ip = config.get("hue_bridge_ip")
    username = config.get("hue_username")
    if not ip or not username:
        return
    try:
        lights = await _hue_read_all()
        actual = {l["id"]: l.get("state", {}) for l in lights}

        # Free ride on the read we just did: pin any just-written expectation to
        # the color the bridge actually settled on, so gamut clamping can't read
        # as divergence five minutes later.
        if _reconcile_expectations(actual):
            save_config(config)

        # A NEWER COMMAND WINS (v3.48.3). A light LightEmUp has written since this
        # expectation was made is showing something newer on purpose; re-sending
        # the old state would reverse it. See hue_write_seq in discovery.py.
        live = {}
        for light_id, sent in expectations.items():
            lid = str(light_id)
            if since and lid in since and hue_write_seq(lid) != since[lid]:
                log.info("Hue verify: light %s has had a newer command since — leaving it", lid)
                continue
            live[lid] = sent

        repaired = []
        unreachable = []
        judged = 0
        for light_id, sent in live.items():
            cur = actual.get(str(light_id))
            if not cur:
                continue   # the bridge doesn't list it at all: nothing to send to
            if not cur.get("reachable", True):
                # RE-SEND, don't skip (v3.66.0). This used to `continue` on the
                # theory that an unreachable bulb is on a flipped wall switch and
                # can't take a re-send. In this house every socket is always
                # powered, so unreachable means a weak Zigbee link — and the flag
                # LAGS: on 2026-10-23 the Hue app's commands landed on Driveway
                # while the bridge reported it unreachable 13 reads in 20. Its
                # reported state is the bridge's model, not the bulb's, so it
                # can't be judged: send the whole expected state once, and keep it
                # out of `judged` so it can't trip the all-changed rule below.
                unreachable.append(light_id)
                continue
            judged += 1
            want_on = sent.get("on")
            if want_on is not None and bool(cur.get("on")) != bool(want_on):
                repaired.append((light_id, "on"))
                continue
            # Brightness only matters while the light is on.
            want_bri = sent.get("bri")
            if want_bri is not None and cur.get("on") and want_on is not False:
                if abs(int(cur.get("brightness") or 0) - int(want_bri)) > HUE_VERIFY_BRI_TOLERANCE:
                    repaired.append((light_id, "brightness"))
                    continue
            # COLOR, but only for a LATE pass and only at a distance no clamp
            # reaches (HUE_XY_REPAIR_TOL). The fast 0.6s pass must never do this:
            # the bridge answers from its own optimistic model that early, so the
            # comparison would be against our own echo and prove nothing — and a
            # tight color check there is exactly the re-send-forever trap that kept
            # color out of this function in the first place.
            #
            # A dropped command leaves the light on the PREVIOUS scene's color,
            # which is nowhere near what we asked. Front Door Light, 2026-09-03:
            # asked [0.1597, 0.2084], still showing [0.5172, 0.4457] from the
            # previous apply — 0.43 away, while every light that took the command
            # reported its color back to four decimal places exactly.
            #
            # This check used to require `color_mode == "xy"`, which silently
            # excused the single most important failure: a light that dropped
            # back to WHITE. 2026-09-04, Living Room — a palette went to nine
            # lights, and the five AE 280 C bulbs (16/17/18/19/22) all landed on
            # colormode `ct` at 370 mired (2700K) while the four Philips and
            # AE 282 C bulbs took their colors to four decimal places. All five
            # reported the identical xy [0.4576, 0.41]; a lost command leaves each
            # bulb on its own previous color, so identical values across five
            # bulbs is a fallback, not radio loss. The verify read all nine, hit
            # the mode guard, and passed over exactly the five that were wrong.
            #
            # `_hue_state_matches` — which drives the "diverged" badge — has always
            # called this case out correctly ("our color scene replaced by a
            # white — the common case"). The two now agree: the function that
            # DETECTS the problem and the one that can FIX it must not reach
            # opposite conclusions from the same two states.
            if compare_color and cur.get("on") and want_on is not False:
                want_xy, cur_xy = sent.get("xy"), cur.get("xy")
                mode = cur.get("color_mode")
                if isinstance(want_xy, (list, tuple)) and len(want_xy) == 2:
                    if mode == "ct":
                        # We asked for a color and it is showing a white. No
                        # tolerance applies — the bulb is not in color mode at all.
                        repaired.append((light_id, "white"))
                    elif (mode == "xy" and isinstance(cur_xy, (list, tuple))
                            and len(cur_xy) == 2):
                        try:
                            if math.dist([float(v) for v in want_xy],
                                         [float(v) for v in cur_xy]) > HUE_XY_REPAIR_TOL:
                                repaired.append((light_id, "color"))
                        except (TypeError, ValueError):
                            pass
                    # Any other mode (hs, or no xy reported) stays unjudged: there
                    # is nothing to compare against, and guessing would re-send
                    # forever. Only `compare_color` callers reach here, and only
                    # the LATE pass sets it — so a stubborn light costs one extra
                    # re-send per apply, never a loop.

        # EVERY light changed ⇒ somebody changed the room (v3.48.3). A voice command
        # or the Hue app talks to the bridge directly, so it can't be counted like
        # our own writes. But a dropped command is a partial event — one bulb of
        # two, five of nine — and every one of these checks has been partial on
        # this bridge; "turn off the living room" changes them all. So when every
        # light we could judge disagrees, treat it as a deliberate change and leave
        # it: the room's "Changed since" / "Set here" is the way back, not a silent
        # reversal. Same rule the lightshow uses for a voice off, and the same
        # stance as /api/rooms/status (another controller's change is legitimate).
        # Needs THREE or more lights, and the threshold comes from this bridge's own
        # history, not taste. On 2026-09-02 both front-door bulbs (a two-light
        # set, both third-party AE 282 C) missed the same sunset command — one
        # stayed dark, the other sat at brightness 2. For two lights, "all wrong"
        # is a real failure mode here, and it is the one these checks were built
        # to repair. No larger set has ever missed in full; the worst was 5 of 9.
        kept = _hue_leave_alone(live, repaired, unreachable, judged, since)
        if kept is None:
            return
        repaired, unreachable, judged = kept

        if judged >= 3 and len(repaired) == judged:
            log.info("Hue verify: all %d light(s) changed since they were set — treating it as "
                     "a deliberate change (voice or another app) and not reversing it", judged)
            return

        # Once per pass, never a loop: the passes themselves (0.6s, 8s, 25s, and
        # 150s for an off) are the retries. Counted in Delivery health as
        # "unreachable", so a marginal bulb shows up there instead of nowhere.
        repaired += [(lid, "unreachable") for lid in unreachable]

        for light_id, why in repaired:
            # The newer-command filter above ran right after the bridge read, but
            # each re-send is an awaited HTTP call, so a command to a light later
            # in this loop could land in between and still be reversed (v3.51.2).
            if since and str(light_id) in since and hue_write_seq(light_id) != since[str(light_id)]:
                log.info("Hue verify: light %s had a newer command during the check — "
                         "leaving it", light_id)
                continue
            log.info("Hue verify: light %s didn't take (%s) — re-sending", light_id, why)
            _hue_note_resent(str(light_id), since)
            record_repair(f"hue:{light_id}",
                          _device_label(f"hue:{light_id}", f"Light {light_id}"), why)
            try:
                with hue_repair_scope():     # restating the old intention, not a new one
                    await set_hue_light_state(ip, username, str(light_id), live[light_id])
            except Exception as e:
                log.warning("Hue verify: re-send failed for %s: %s", light_id, e)
        power = {str(lid): live[lid] for lid, why in repaired if why == "on"}
        if power:
            asyncio.create_task(_hue_repeat_power(ip, username, power, since),
                                name="hue-power-repeat")
        if repaired:
            publish_event("config")
    except Exception:
        log.exception("Hue verify-and-repair failed")


# ─── Govee verify-and-repair — POWER ONLY (v3.31.0) ─────────────────────────
# Govee LAN control is UNACKNOWLEDGED UDP. `govee_lan_send` returns the moment
# the datagram leaves the box, so its "success" only ever meant *sent*. The
# v3.10.0 double-send covers ordinary packet loss, but a device that isn't on the
# LAN at all — asleep, or on the far side of a weak outdoor link — receives
# neither copy, and nothing noticed.
#
# 2026-08-13 is why this exists: the sunrise "Exterior On (end)" turned 7 of 9
# outdoor devices off, and the two patio bulbs stayed lit all day. The room's
# "Now showing" strip read *Turned off* the whole time, because the record is
# written whether or not the command lands. Both bulbs took an identical off
# command instantly that evening, so they were simply unreachable at 06:10.
#
# So read it back, exactly as Hue does — but ONLY on/off. devStatus reports
# `onOff` reliably; color it does not, and a Govee-app animation isn't a static
# state at all (see `rooms_status`). Verifying color would manufacture the false
# confidence this is meant to remove. Power is the one claim we can prove.
#
# LEVEL too, since v3.68.8, when the same command set one: devStatus reports the
# level exactly (the status check is what caught the Stairway at 68% after a
# 100% Express press, while this check said "already correct"). See
# GOVEE_ON_WINDOW_S in discovery.py for why a level sent with an "on" gets lost.
GOVEE_VERIFY_SETTLE_S = 1.5    # let both copies of the double-send land first
GOVEE_LEVEL_VERIFY_S = 3.0     # a level is read this long after it was sent (past
                               # discovery's re-send, which goes at 1s)
GOVEE_LEVEL_FRESH_S = 5.0      # a level older than this wasn't part of this command

# Verification is COALESCED like Hue's: a zone off spanning several rooms
# registers into one pending map and costs a single pass.
_govee_verify_pending: dict = {}
_govee_verify_since: dict = {}   # ip -> its power-write count when the expectation was made
_govee_verify_level: dict = {}   # ip -> (level, level count, sent at) the command set
_govee_verify_task: Optional[asyncio.Task] = None


def schedule_govee_verify(expectations: dict, since: Optional[dict] = None):
    """Queue {ip: (want_on, room_name)} for read-back. Synchronous and cheap —
    merges into the pending map and ensures the drain task is running, so no
    caller ever waits out the settle.

    `since` is each device's power-write count when the expectation was made
    (`govee_write_seq`), taken here when the caller doesn't supply one — right
    for a caller that has just written. See _govee_verify_repair."""
    global _govee_verify_task
    if not expectations:
        return
    _govee_verify_pending.update(expectations)
    now = time.monotonic()
    for ip, (want_on, _room) in expectations.items():
        _govee_verify_since[str(ip)] = (since or {}).get(str(ip), govee_write_seq(ip))
        # The level this command set, if it set one. Taken from what was SENT, so
        # no caller has to pass it; one sent minutes ago isn't this command's, and
        # checking it would undo a level set since by Google Home or the Govee app.
        lv = govee_level_sent(ip)
        if want_on and lv and lv[0] is not None and now - lv[2] <= GOVEE_LEVEL_FRESH_S:
            _govee_verify_level[str(ip)] = lv
        else:
            _govee_verify_level.pop(str(ip), None)
    if _govee_verify_task is None or _govee_verify_task.done():
        _govee_verify_task = asyncio.create_task(_govee_verify_drain())


async def _govee_verify_drain(settle_s: float = GOVEE_VERIFY_SETTLE_S):
    """Wait out the settle, then verify everything queued in one pass. Loops so
    commands arriving mid-pass get their own pass rather than being dropped."""
    try:
        while _govee_verify_pending:
            await asyncio.sleep(settle_s)
            batch = dict(_govee_verify_pending)
            since = {str(k): _govee_verify_since.get(str(k)) for k in batch}
            levels = {str(k): _govee_verify_level[str(k)] for k in batch
                      if str(k) in _govee_verify_level}
            _govee_verify_pending.clear()
            _govee_verify_since.clear()
            _govee_verify_level.clear()
            if levels:
                # Read levels only once discovery's own re-send has landed.
                newest = max(lv[2] for lv in levels.values())
                await asyncio.sleep(max(0.0, newest + GOVEE_LEVEL_VERIFY_S - time.monotonic()))
            await _govee_verify_repair(batch, since=since, levels=levels)
    except asyncio.CancelledError:
        pass
    except Exception:
        log.exception("Govee verify drain failed")


def _govee_label(ip: str) -> str:
    """Best human name for a Govee device addressed by IP — the nickname if the
    user set one, else the product name, else the bare address. This ends up in
    the UI, so an IP is the last resort, not the default."""
    nick = (config.get("nicknames") or {}).get(gv_key_for_ip(ip))
    if nick:
        return nick
    mac = gv_mac_for_ip(ip)
    if mac:
        known = ((config.get("known_devices", {}) or {}).get("govee") or {}).get(mac) or {}
        if known.get("name"):
            return known["name"]
    return ip


async def _govee_level_check(ip: str, label: str, room_name: str, state: dict,
                             level: tuple, failed: dict):
    """The level half of the verify (v3.68.8). `state` is a fresh read of a light
    that is on as asked; `level` is (level, level count, sent at) from the command.
    Re-sends ONCE if it's wrong, then re-reads."""
    want, seq, _at = level
    if govee_level_seq(ip) != seq:
        return "superseded"      # a newer level since; that one is the intent now
    got = state.get("brightness")
    if got is None or abs(int(got) - int(want)) <= 1:
        return "correct"
    log.info("Govee verify: %s (%s) is at %s%%, not %s%% — re-sending the level",
             label, ip, got, want)
    try:
        with govee_repair_scope():
            await govee_lan_brightness(ip, int(want))
        await asyncio.sleep(GOVEE_VERIFY_SETTLE_S)
        again = await govee_lan_get_state(ip)
    except Exception:
        again = None
    if again is not None and abs(int(again.get("brightness") or 0) - int(want)) <= 1:
        log.info("Govee verify: %s level repaired", label)
        record_repair(gv_key_for_ip(ip), label, "brightness")
        return "repaired"
    log.warning("Govee verify: %s is still not at %s%% after a re-send", label, want)
    failed.setdefault(room_name, []).append(label)
    return "stuck"


async def _govee_verify_repair(expectations: dict, since: Optional[dict] = None,
                               levels: Optional[dict] = None):
    """expectations: {ip: (want_on, room_name)}. Reads each device back and
    re-sends once to any that didn't take. Queries are SEQUENTIAL — every Govee
    device answers on port 4002 and only one socket may hold it (discovery.py
    serialises this), so this is O(devices) round-trips and belongs in a
    background task, never in a request.

    Three outcomes, and the difference between the last two matters:
      • took it       — nothing to do, the overwhelmingly common case.
      • wrong state   — the command was lost. Re-send once, then re-read to
                        confirm; report it only if the second attempt fails too.
      • no reply      — the device is off the LAN. A re-send cannot land either,
                        so don't pretend it did. This is the patio case, and it's
                        the one the old code silently recorded as success.
    """
    if not expectations:
        return
    failed = {}    # room name -> [device label, ...]
    tally = {"correct": 0, "repaired": 0, "unreachable": 0, "stuck": 0, "superseded": 0}
    for ip, (want_on, room_name) in expectations.items():
        # A NEWER COMMAND WINS (v3.51.1) — the Hue rule from v3.48.3, which this
        # check never got. It captures "this device should be off", waits out the
        # settle and re-sends, so a device turned back on inside that window was
        # turned off again. `since` is counted at the one LAN call every command
        # goes through, and only for power (see govee_write_seq).
        base = (since or {}).get(str(ip))
        if base is not None and govee_write_seq(ip) != base:
            log.info("Govee verify: %s has had a newer power command since — leaving it",
                     _govee_label(ip))
            tally["superseded"] += 1
            continue
        want_word = "on" if want_on else "off"
        try:
            state = await govee_lan_get_state(ip)
        except Exception:
            state = None
        label = _govee_label(ip)

        if state is None:
            log.warning("Govee verify: %s (%s) didn't answer — can't confirm it "
                        "turned %s", label, ip, want_word)
            tally["unreachable"] += 1
            record_repair(gv_key_for_ip(ip), label, "unreachable")
            failed.setdefault(room_name, []).append(label)
            continue
        level = (levels or {}).get(str(ip))
        if bool(state.get("on")) == bool(want_on):
            if level:
                outcome = await _govee_level_check(ip, label, room_name, state, level,
                                                   failed)
                tally["correct" if outcome == "superseded" else outcome] += 1
            else:
                tally["correct"] += 1
            continue
        # ...and again right before re-sending (v3.51.2). The check above runs
        # before the LAN read, and a command landing DURING that read was still
        # reversed — the read could even see it (the light reads "on", so it was
        # switched back off).
        if base is not None and govee_write_seq(ip) != base:
            log.info("Govee verify: %s had a newer power command during the check — "
                     "leaving it", label)
            tally["superseded"] += 1
            continue

        log.info("Govee verify: %s (%s) didn't take — re-sending %s",
                 label, ip, want_word)
        try:
            # The re-send restates the old intention rather than expressing a new
            # one, so it must not disarm this check or the next.
            with govee_repair_scope():
                await govee_lan_turn(ip, bool(want_on))
            await asyncio.sleep(GOVEE_VERIFY_SETTLE_S)
            again = await govee_lan_get_state(ip)
        except Exception:
            again = None
        if again is not None and bool(again.get("on")) == bool(want_on):
            log.info("Govee verify: %s repaired", label)
            tally["repaired"] += 1
            record_repair(gv_key_for_ip(ip), label, "power")
            if level:
                # It has just come on at its OWN level (the re-sent on carried
                # none), so the command's level needs restating too.
                await _govee_level_check(ip, label, room_name, again, level,
                                         failed)
            continue
        log.warning("Govee verify: %s is still not %s after a re-send", label, want_word)
        tally["stuck"] += 1
        failed.setdefault(room_name, []).append(label)

    # ALWAYS log the outcome, including the all-clear (v3.32.0). The happy path
    # used to be silent, which is the worst possible record for the fire that
    # matters most: a 6am scheduled off that nobody is awake to watch. When the
    # porch was found lit hours later, "no warnings in the journal" could not
    # distinguish "read all 7 back, all off" from "the verify never ran" — so it
    # proved nothing and the investigation stalled. One line ends that ambiguity.
    log.info("Govee verify: %d device(s) — %d already correct, %d repaired, "
             "%d unreachable, %d still wrong, %d superseded", len(expectations),
             tally["correct"], tally["repaired"], tally["unreachable"], tally["stuck"],
             tally["superseded"])

    if failed:
        _mark_room_not_applied(failed)
        publish_event("config")


def _mark_room_not_applied(failed: dict):
    """Record on the room's "Now showing" entry which Govee devices provably did
    NOT take the command.

    This is what makes the strip honest for a Govee-only room. `rooms_status`
    can't afford to poll devices on demand — devStatus is a blocking sequential
    read, so judging every room would cost tens of seconds per page load — but
    the verify has *already* learned the truth, so it stores the evidence and the
    status endpoint reads it for free.

    Deliberately stored ON the entry, so it dies the moment a new look is
    recorded for that room. A stale "didn't take" outliving the problem would be
    its own lie, and this feature exists to stop the app claiming things it can't
    stand behind."""
    store = config.get("room_last_applied", {}) or {}
    touched = False
    for room_name, names in failed.items():
        entry = store.get(room_name)
        if entry is None:
            continue          # room record replaced or removed meanwhile
        entry["govee_failed"] = names
        touched = True
    if touched:
        schedule_save()


# ─── Govee Control Endpoints ────────────────────────────────────────────────

@app.post("/api/govee/control")
async def control_govee(req: GoveeCommandRequest):
    _key = gv_key_for_ip(req.ip, req.mac)
    # Level-only, on a device the caller says is off: remember it, send nothing.
    # This one matters more than Hue's — a Govee LAN brightness command wakes most
    # devices, so there is no "brightness while off" to be had at the wire level.
    if req.defer and req.brightness is not None and req.on is None:
        set_pending_brightness(_key, max(0, min(100, int(req.brightness))))
        return {"deferred": True, "results": {}}
    if req.brightness is not None:
        set_pending_brightness(_key, None)    # a real level supersedes any pending one
    elif req.on is True:
        want = pending_brightness(_key)
        if want is not None:
            req = req.model_copy(update={"brightness": want})
            set_pending_brightness(_key, None, applied=True)

    # Whole-device command on this IP overrides any razer segment state we
    # were keeping refreshed — cancel before sending so a stale refresh
    # doesn't fight the user's new command 45s from now. Also clear the
    # last-known segment colors so the UI stops showing the stale strip.
    razer_keeper.cancel(req.ip)
    if req.r is not None or req.color_temp_kelvin is not None or req.on is False:
        segment_state.clear(req.ip)
        persist_segments()
    results = {}

    if req.on is not None:
        results["turn"] = await govee_lan_turn(req.ip, req.on)

    if req.r is not None and req.g is not None and req.b is not None:
        results["color"] = await govee_lan_color(req.ip, req.r, req.g, req.b)

    # Track what we actually sent so device_state reflects reality: an RGB-space
    # calibrated CT request goes out as an RGB color, not a CT command.
    applied_rgb = None
    if req.color_temp_kelvin is not None:
        rgb = None if req.raw_ct else ct_rgb_color(req.ip, req.color_temp_kelvin)
        if rgb is not None:
            applied_rgb = rgb
            results["color"] = await govee_lan_color(req.ip, *rgb)
        else:
            out_k = req.color_temp_kelvin if req.raw_ct else correct_kelvin(req.ip, req.color_temp_kelvin)
            results["color_temp"] = await govee_lan_color_temp(req.ip, out_k)

    # Send brightness after color — some Govee devices reset brightness on color change
    if req.brightness is not None:
        results["brightness"] = await govee_lan_brightness(req.ip, req.brightness)

    record_govee_state(
        req.ip, mac=req.mac, on=req.on, brightness=req.brightness,
        r=applied_rgb[0] if applied_rgb else req.r,
        g=applied_rgb[1] if applied_rgb else req.g,
        b=applied_rgb[2] if applied_rgb else req.b,
        color_temp_kelvin=None if applied_rgb else req.color_temp_kelvin,
    )
    return {"results": results}


# ─── Flash on tap (v3.80.0) ─────────────────────────────────────────────────
# One short blink of the light whose dot was just touched in the room map. It
# writes no record: the light ends where it started, so "Now showing" and
# device_state must not hear about it.
_FLASH_BLINK_S = 0.45
_FLASH_DIP_S = 0.8          # Govee fades between levels, so a dip needs longer
_flashing: set = set()     # device keys mid-blink


async def _blink_govee(ip: str, mac: Optional[str] = None) -> bool:
    """Off and back on (or, for a light that is off, on and back off). The light
    says which; if it doesn't answer it isn't touched, because a blink ending on
    a guess would leave it switched. The return is read back and re-sent: these
    are UDP commands, and a lost one would leave the light dark.

    A SEGMENTED light that is on dips its level instead of switching off. After
    an off/on the Globe and Rope reported a different color than before
    (2026-12-27), and nothing can read their segments back to rule out damage;
    a level change is known to leave segment colors alone."""
    live = await govee_lan_get_state(ip)
    if live is None:
        live = await govee_lan_get_state(ip)
    if live is None:
        return False
    was, level = bool(live.get("on")), int(live.get("brightness") or 0)
    slug = gv_slug_for_ip(ip, mac)
    sku = next((i.get("sku") for m, i in _known_govee().items() if gv_slug(m) == slug), None)
    dip = was and level > 0 and gv_segment_count(slug, sku) > 1

    async def put_back():
        await (govee_lan_brightness(ip, level) if dip else govee_lan_turn(ip, was))

    try:
        if dip:      # a dim light has no room to dip, so it rises
            await govee_lan_brightness(ip, 1 if level >= 25 else 60)
            await asyncio.sleep(_FLASH_DIP_S)
        else:
            await govee_lan_turn(ip, not was)
            await asyncio.sleep(_FLASH_BLINK_S)
    finally:
        await put_back()
    for _ in range(3):
        await asyncio.sleep(0.4)
        after = await govee_lan_get_state(ip)
        if after is not None and (abs((after.get("brightness") or 0) - level) <= 1 if dip
                                  else bool(after.get("on")) == was):
            return True
        await put_back()
    log.warning("Flash on tap: %s did not confirm it is back to %s", ip,
                f"{level}%" if dip else _onoff(was))
    return True


async def _blink_aidot(slug: str) -> bool:
    live = await _aidot_read(slug)
    if live is None or live.get("on") is None:
        return False
    was = bool(live["on"])
    try:
        ok = await _aidot_send(slug, on=not was, why="flash on tap")
        await asyncio.sleep(_FLASH_BLINK_S)
    finally:
        back = await _aidot_send(slug, on=was, why="flash on tap, back")
    if not back:
        await _aidot_send(slug, on=was, why="flash on tap, back again")
    return ok


async def _flash_quick(req: FlashRequest) -> dict:
    if req.light_id:
        key = f"hue:{req.light_id}"
    elif req.ip:
        key = gv_key_for_ip(req.ip, req.mac)
    elif req.aidot:
        key = f"aidot:{req.aidot}"
    else:
        raise HTTPException(400, "Provide light_id (Hue), ip (Govee) or aidot")
    # A second tap mid-blink would read the blink as the light's own state and
    # restore it to that. (A phone also sends a touch AND a mouse press per tap.)
    if key in _flashing:
        return {"success": True, "skipped": "already flashing"}
    if scene_manager.get_active_rooms():
        return {"success": False, "reason": "a lightning storm is running"}
    _flashing.add(key)
    try:
        if req.light_id:
            ip, username = config.get("hue_bridge_ip"), config.get("hue_username")
            if not ip or not username:
                raise HTTPException(400, "Hue Bridge not paired")
            # One breath, then the bridge puts the light back itself.
            ok = await set_hue_light_state(ip, username, req.light_id, {"alert": "select"})
        elif req.ip:
            ok = await _blink_govee(req.ip, req.mac)
        else:
            ok = await _blink_aidot(req.aidot)
    finally:
        _flashing.discard(key)
    return {"success": ok} if ok else {"success": False, "reason": "it isn't answering"}


@app.post("/api/identify")
async def identify_device(req: FlashRequest):
    """Flash a device so the user can physically locate it.

    Hue: use the bridge's native ``alert: lselect`` (a ~15s breathe) — it's
    temporary and the bridge restores the prior state automatically, so we
    don't touch our recorded state.

    Govee: there's no native identify, so blink the device on/off a few times
    (on/off is digital, unlike the slow color/brightness animation) and then
    restore its last-known state from ``device_state``. Runs inline; the call
    returns once the blink sequence finishes (~4s).

    ``quick`` is the room map's one short blink instead; see _flash_quick."""
    if req.quick:
        return await _flash_quick(req)
    if req.light_id:
        ip = config.get("hue_bridge_ip")
        username = config.get("hue_username")
        if not ip or not username:
            raise HTTPException(400, "Hue Bridge not paired")
        ok = await set_hue_light_state(ip, username, req.light_id, {"alert": "lselect"})
        return {"success": ok}

    if req.ip:
        prior = config.get("device_state", {}).get(gv_key_for_ip(req.ip, req.mac), {})
        # Read the device's own power state first (v3.51.4). A device LightEmUp has
        # never set has no `device_state`, and the restore below defaulted to ON —
        # so identifying an unused, switched-off device during setup left it lit.
        # devStatus reports on/off reliably (color it doesn't), so power comes from
        # the device; level and color still come from our record when there is one.
        try:
            live = await govee_lan_get_state(req.ip)
        except Exception:
            live = None
        if live is not None and "on" in live:
            prior = {**prior, "on": bool(live.get("on"))}
        for _ in range(3):
            await govee_lan_turn(req.ip, True)
            await govee_lan_brightness(req.ip, 100)
            await asyncio.sleep(0.5)
            await govee_lan_turn(req.ip, False)
            await asyncio.sleep(0.5)
        # Restore: the power it had before (read above), else our record, else on.
        restore_on = prior.get("on", True)
        await govee_lan_turn(req.ip, bool(restore_on))
        if restore_on:
            if prior.get("brightness") is not None:
                await govee_lan_brightness(req.ip, prior["brightness"])
            if prior.get("r") is not None and prior.get("g") is not None and prior.get("b") is not None:
                await govee_lan_color(req.ip, prior["r"], prior["g"], prior["b"])
        return {"success": True}

    raise HTTPException(400, "Provide light_id (Hue) or ip (Govee)")


# ─── Room Endpoints ─────────────────────────────────────────────────────────

@app.get("/api/rooms")
async def get_rooms():
    return {"rooms": config.get("rooms", {})}


@app.post("/api/rooms")
async def update_room(room: RoomConfig):
    if "rooms" not in config:
        config["rooms"] = {}
    # A caller that doesn't send kasa_devices (an older page, Assign Rooms before
    # v3.72.0) must not unassign the room's Kasa switches by omission.
    kasa_ids = (room.kasa_devices if "kasa_devices" in room.model_fields_set
                else (config["rooms"].get(room.name) or {}).get("kasa_devices") or [])
    aidot_ids = (room.aidot_devices if "aidot_devices" in room.model_fields_set
                 else (config["rooms"].get(room.name) or {}).get("aidot_devices") or [])
    entry = {"hue_light_ids": room.hue_light_ids, "govee_devices": room.govee_devices}
    if kasa_ids:
        entry["kasa_devices"] = list(dict.fromkeys(kasa_ids))
    if aidot_ids:
        entry["aidot_devices"] = list(dict.fromkeys(aidot_ids))
    config["rooms"][room.name] = entry
    save_config(config)
    return {"success": True}


# ─── Kasa switches (v3.72.0) ────────────────────────────────────────────────
# A Kasa switch is a LIGHT in this app that only has On/Off: the HS103 behind the
# Christmas Tree. Identity is the mac slug (known_devices.kasa), the IP is DHCP and
# is re-found by a broadcast when a command gets no answer. A room's switches follow
# its POWER: anything that turns the room on (on, a white, a color, a scene) turns
# them on, an off turns them off, and a level leaves them alone. They take no part
# in looks, maps, light shows or storms. Every command is acknowledged (err_code),
# so there is no read-back check: a failure is known at once and logged.
_kasa_state: dict = {}     # slug → last known on/off (memory only)


def _kasa_known() -> dict:
    return config.setdefault("known_devices", {}).setdefault("kasa", {})


def _kasa_name(slug: str) -> str:
    return ((config.get("nicknames") or {}).get(f"kasa:{slug}")
            or (_kasa_known().get(slug) or {}).get("alias") or slug)


def _kasa_remember(info: dict) -> bool:
    """Record a switch that answered. True when anything stored changed."""
    s = kasa.slug(info.get("mac"))
    if not s:
        return False
    known = _kasa_known()
    old = known.get(s) or {}
    new = {**old, "mac": info["mac"], "ip": info["ip"], "alias": info.get("alias") or old.get("alias", ""),
           "model": info.get("model") or old.get("model", "")}
    _kasa_state[s] = bool(info.get("on"))
    changed = any(new[k] != old.get(k) for k in ("mac", "ip", "alias", "model"))
    # last_seen drives "gone N days" (v3.73.0). Refreshed at most daily, so a
    # page load does not rewrite config.json for the sake of a timestamp.
    stale_clock = not old.get("last_seen") or (_days_since(old.get("last_seen")) or 0) >= 1
    new["last_seen"] = _now_iso() if (changed or stale_clock) else old["last_seen"]
    known[s] = new
    return changed or stale_clock


async def _kasa_rescan() -> list:
    found = await kasa.discover()
    if [d for d in found if _kasa_remember(d)]:
        schedule_save()
    return found


async def _kasa_switch(slug: str, on: bool, why: str = "") -> bool:
    """Switch one Kasa switch; one rescan + retry if it didn't answer (DHCP)."""
    ip = (_kasa_known().get(slug) or {}).get("ip")
    ok = bool(ip) and await kasa.set_power(ip, on)
    if not ok:
        await _kasa_rescan()
        ip2 = (_kasa_known().get(slug) or {}).get("ip")
        ok = bool(ip2) and await kasa.set_power(ip2, on)
    if ok:
        _kasa_state[slug] = on
        log.info("Kasa: %s switched %s%s", _kasa_name(slug), "on" if on else "off",
                 f" ({why})" if why else "")
    else:
        log.warning("Kasa: %s did not answer — not switched %s%s", _kasa_name(slug),
                    "on" if on else "off", f" ({why})" if why else "")
        record_repair(f"kasa:{slug}", _kasa_name(slug), "unreachable")   # Delivery health
    return ok


_kasa_silent_since: dict = {}    # slug → when the status check first found it silent


async def _kasa_status_check() -> dict:
    """Read every known switch (v3.73.0), alongside the Govee status check: a
    switch changed by Alexa, Google or the Kasa app shows on open pages, and a
    switch that stops answering is logged once, then again when it's back."""
    known = _kasa_known()
    slugs = list(known)
    states = await asyncio.gather(*[kasa.get_state(known[s]["ip"]) for s in slugs])
    changed, save, notes = [], False, []
    for s, st in zip(slugs, states):
        name = _kasa_name(s)
        if st is None:
            if s not in _kasa_silent_since:
                _kasa_silent_since[s] = time.time()
                log.info("Kasa status check: %s stopped answering", name)
                changed.append(name)
            continue
        before = _kasa_state.get(s)
        save = _kasa_remember(st) or save
        if s in _kasa_silent_since:
            mins = round((time.time() - _kasa_silent_since.pop(s)) / 60)
            log.info("Kasa status check: %s answering again after %d min, now %s",
                     name, mins, "on" if st["on"] else "off")
            changed.append(name)
        elif before is not None and before != st["on"]:
            notes.append(f"{name}: {'on' if before else 'off'} → {'on' if st['on'] else 'off'}")
            changed.append(name)
    if notes:
        log.info("Kasa status check: %d changed outside LightEmUp (%s)", len(notes), ", ".join(notes))
    if save:
        schedule_save()
    if changed:
        publish_event("kasa")
    return {"read": sum(1 for x in states if x), "changed": changed}


async def _kasa_room_power(room_name: str, on: bool, why: str = "",
                           leave: frozenset = frozenset()) -> None:
    """A room's Kasa switches follow its power. Never raises: a switch that won't
    answer must not stop the rest of a room, zone or schedule. `leave` holds
    device keys this command skips (a room off "except the Christmas Tree")."""
    room = (config.get("rooms") or {}).get(room_name) or {}
    for slug in room.get("kasa_devices") or []:
        if f"kasa:{slug}" in leave:
            continue
        try:
            await _kasa_switch(slug, on, why or f"{room_name} {'on' if on else 'off'}")
        except Exception as e:
            log.warning("Kasa: %s failed: %s", slug, e)


def _kasa_room_power_soon(room_name: str, on: bool, why: str = "") -> None:
    """Fire-and-forget form for paths that mustn't wait on a TCP round trip."""
    if ((config.get("rooms") or {}).get(room_name) or {}).get("kasa_devices"):
        asyncio.create_task(_kasa_room_power(room_name, on, why))


@app.get("/api/kasa/devices")
async def kasa_devices(scan: bool = False):
    """Every Kasa switch LightEmUp knows, each read live (one TCP round trip; a
    silent one costs TCP_TIMEOUT_S). `scan=true` broadcasts first, to find new
    switches and moved IPs."""
    if scan:
        await _kasa_rescan()
    known = _kasa_known()
    slugs = list(known)
    states = await asyncio.gather(*[kasa.get_state(known[s]["ip"]) for s in slugs])
    changed = False
    out = []
    for s, st in zip(slugs, states):
        if st:
            changed = _kasa_remember(st) or changed
        k = known[s]
        on = st["on"] if st else _kasa_state.get(s, False)
        out.append({"type": "kasa", "slug": s, "mac": k.get("mac"), "ip": k.get("ip"),
                    "name": k.get("alias") or "Kasa switch", "model": k.get("model", ""),
                    "responding": bool(st),
                    "state": {"on": bool(on), "reachable": bool(st)}})
    if changed:
        schedule_save()
    return {"devices": out}


@app.delete("/api/kasa/{slug}")
async def kasa_forget(slug: str):
    """Forget a switch (v3.73.0): out of known devices, every room, its nickname
    and Favorites. A re-scan brings it back if it's still on the network."""
    if slug not in _kasa_known():
        raise HTTPException(404, "Unknown Kasa switch")
    key = f"kasa:{slug}"
    _kasa_known().pop(slug, None)
    for room in (config.get("rooms") or {}).values():
        if slug in (room.get("kasa_devices") or []):
            room["kasa_devices"] = [x for x in room["kasa_devices"] if x != slug]
            if not room["kasa_devices"]:
                room.pop("kasa_devices")
    (config.get("nicknames") or {}).pop(key, None)
    if key in (config.get("favorite_lights") or []):
        config["favorite_lights"] = [k for k in config["favorite_lights"] if k != key]
    _kasa_state.pop(slug, None)
    _kasa_silent_since.pop(slug, None)
    log.info("Kasa: forgot %s", slug)
    save_config(config)
    publish_event("config")
    return {"success": True}


class KasaControlRequest(BaseModel):
    slug: str
    on: bool


@app.post("/api/kasa/control")
async def kasa_control(req: KasaControlRequest):
    if req.slug not in _kasa_known():
        raise HTTPException(404, "Unknown Kasa switch")
    ok = await _kasa_switch(req.slug, req.on, "its own button")
    publish_event("kasa")
    return {"success": ok, "on": _kasa_state.get(req.slug)}


# ─── AiDot lights (v3.76.0) ─────────────────────────────────────────────────
# An AiDot (Linkind) Wi-Fi light: power, level, a color and a white, driven over
# its own local protocol (aidot.py: TCP 10000, AES under the light's key). The keys
# come from the AiDot account, ONCE: Settings → AiDot Lights signs in, keeps each
# light's key and password in `aidot_account` (a credential) and forgets the
# account password. Identity is the mac slug (known_devices.aidot); the IP is DHCP
# and is re-found by AiDot's discovery broadcast when a command gets no answer.
# In a room it follows the room's power, level, whites and single colors; a scene
# or palette only turns it on (scene plans, light shows and storms know Hue and
# Govee only). Every command is a logged-in TCP session, so a failure is known at
# once: no read-back check.
_aidot_state: dict = {}         # slug → last known {on, brightness, color, color_temp}
_aidot_silent_since: dict = {}  # slug → when the status check first found it silent


def _aidot_known() -> dict:
    return config.setdefault("known_devices", {}).setdefault("aidot", {})


def _aidot_account() -> dict:
    return config.get("aidot_account") or {}


def _aidot_name(slug: str) -> str:
    return ((config.get("nicknames") or {}).get(f"aidot:{slug}")
            or (_aidot_known().get(slug) or {}).get("name") or "AiDot light")


def _aidot_light(slug: str) -> Optional[dict]:
    """What the protocol needs for one light (its id, key and password), or None
    when the Pi has no key for it (never signed in, or signed out)."""
    keys = (_aidot_account().get("lights") or {}).get(slug)
    info = _aidot_known().get(slug)
    if not keys or not info:
        return None
    return {**keys, "id": keys.get("id") or info.get("id")}


# ─── Calibrated brightness (v3.76.1) ─────────────────────────────────────────
# The Smart Light Stick Pro is far brighter than the Living Room's Hue lights:
# anything over about 35% of its own range outshone the room. So each AiDot light
# may have a cap, `aidot_max_level[slug]`: the light's OWN level at 100% here.
# Every level the app deals in (sliders, room levels, schedules, Ask, pending
# levels, _aidot_state) stays in the app's 1–100; only the wire is scaled, in
# _aidot_send going out and _aidot_read coming back. Linear: 50% here is half of
# the cap. The light's floor is its Dimming 1, so the bottom few percent here can
# land on the same level.
AIDOT_CAP_MIN = 5


def _aidot_cap(slug: str) -> int:
    v = (config.get("aidot_max_level") or {}).get(slug)
    try:
        return max(AIDOT_CAP_MIN, min(100, int(v))) if v is not None else 100
    except (TypeError, ValueError):
        return 100


# ─── Calibrated colors (v3.78.0) ─────────────────────────────────────────────
# One cap wasn't enough: next to the Hue lights the Stick Light's greens and blues
# were far brighter than its reds and whites at the same level (Hue color bulbs
# are weak in green and blue; this light isn't). `aidot_max_level` is now the cap
# for WHITES, and `aidot_color_cal[slug] = {max_level, green, blue}` adds a cap for
# colors (absent = the whites cap) and how far green and blue are toned down from
# it, in percent (absent = 100, not toned). The light shows one color at a time,
# so this goes into its LEVEL (Dimming), unlike the Govee color calibration,
# which tones each color because a Hex look mixes colors. Between the anchors the
# share is interpolated by hue (cyan between green and blue, violet with blue,
# magenta back to full), and weighted by saturation, so a pastel is only partly
# toned. The light's floor is Dimming 1, so a dim green can't go lower than that.
AIDOT_TONE_MIN = 10
_AIDOT_TONE_HUES = (0, 60, 120, 240, 280, 360)    # red, yellow, green, blue, violet, red


def _aidot_color_cfg(slug: str) -> tuple:
    """(colors cap, green %, blue %) for a light."""
    c = (config.get("aidot_color_cal") or {}).get(slug) or {}
    def num(v, lo, default):
        try:
            return max(lo, min(100, int(v))) if v is not None else default
        except (TypeError, ValueError):
            return default
    return (num(c.get("max_level"), AIDOT_CAP_MIN, _aidot_cap(slug)),
            num(c.get("green"), AIDOT_TONE_MIN, 100), num(c.get("blue"), AIDOT_TONE_MIN, 100))


def _aidot_hue_share(rgb, green: int, blue: int) -> float:
    """How much of the colors cap this color gets (0–1]."""
    r, g, b = (max(0, min(255, int(c))) for c in rgb)
    mx, mn = max(r, g, b), min(r, g, b)
    if mx == 0 or mx == mn:
        return 1.0
    d, sat = mx - mn, (mx - mn) / mx
    if mx == r:
        hue = (60 * (g - b) / d) % 360
    elif mx == g:
        hue = 60 * (b - r) / d + 120
    else:
        hue = 60 * (r - g) / d + 240
    shares = (1.0, 1.0, green / 100, blue / 100, blue / 100, 1.0)
    share = 1.0
    for i in range(len(_AIDOT_TONE_HUES) - 1):
        h0, h1 = _AIDOT_TONE_HUES[i], _AIDOT_TONE_HUES[i + 1]
        if h0 <= hue <= h1:
            share = shares[i] + (shares[i + 1] - shares[i]) * (hue - h0) / (h1 - h0)
            break
    return 1 - sat * (1 - share)


def _aidot_factor(slug: str, color=None) -> float:
    """The light's own level per app level (0–1]: the whites cap for a white (or
    nothing known), the colors cap times the color's share for a color."""
    if color is None:
        return _aidot_cap(slug) / 100
    cap, green, blue = _aidot_color_cfg(slug)
    return cap / 100 * _aidot_hue_share(color, green, blue)


def _aidot_rgb(color) -> Optional[tuple]:
    """A color as an (r, g, b) tuple, from a tuple or the state's {r, g, b} dict."""
    if color is None:
        return None
    if isinstance(color, dict):
        return (color.get("r", 0), color.get("g", 0), color.get("b", 0))
    return tuple(color[:3])


def _aidot_level_out(slug: str, level: int, color=None) -> int:
    """App level (1–100) → the light's Dimming, for a white (color None) or a color."""
    return max(1, min(100, round(int(level) * 100 * _aidot_factor(slug, _aidot_rgb(color)) / 100)))


def _aidot_level_in(slug: str, dimming, color=None) -> Optional[int]:
    """The light's Dimming → app level. Above the cap (the AiDot app set it) reads 100."""
    if dimming is None:
        return None
    return max(0, min(100, round(int(dimming) / _aidot_factor(slug, _aidot_rgb(color)))))


def _aidot_seen(slug: str, ip: Optional[str] = None) -> bool:
    """Note that a light answered (and where). True when config changed."""
    info = _aidot_known().get(slug)
    if info is None:
        return False
    changed = bool(ip) and info.get("ip") != ip
    if changed:
        log.info("AiDot: %s is at %s now (was %s)", _aidot_name(slug), ip, info.get("ip"))
        info["ip"] = ip
    # last_seen feeds "gone N days"; refreshed at most daily, like Kasa's.
    if changed or not info.get("last_seen") or (_days_since(info.get("last_seen")) or 0) >= 1:
        info["last_seen"] = _now_iso()
        changed = True
    return changed


async def _aidot_rescan() -> int:
    """Broadcast for AiDot lights and adopt any known one's new address.
    Returns how many known lights answered."""
    uid = str(_aidot_account().get("user_id") or "0")
    try:
        found = await aidot.discover(uid)
    except OSError as e:
        log.warning("AiDot: discovery failed: %s", e)
        return 0
    by_id = {info.get("id"): slug for slug, info in _aidot_known().items()}
    save, seen = False, 0
    for dev_id, d in found.items():
        slug = by_id.get(dev_id) or aidot.slug(d.get("mac"))
        if slug in _aidot_known():
            seen += 1
            save = _aidot_seen(slug, d["ip"]) or save
    if save:
        schedule_save()
    return seen


def _aidot_cmd_text(attr: dict) -> str:
    bits = []
    if "OnOff" in attr:
        bits.append("on" if attr["OnOff"] else "off")
    if "Dimming" in attr:
        bits.append(f"{attr['Dimming']}%")
    if "RGBW" in attr:
        r, g, b, _w = aidot.unpack_rgbw(attr["RGBW"])
        bits.append("#%02X%02X%02X" % (r, g, b))
    if "CCT" in attr:
        bits.append(f"{attr['CCT']}K")
    return " ".join(bits) or "nothing"


async def _aidot_send(slug: str, *, on: Optional[bool] = None, brightness: Optional[int] = None,
                      color: Optional[tuple] = None, kelvin: Optional[int] = None,
                      why: str = "") -> bool:
    """Send one command to one light; one rescan + retry if it didn't answer (DHCP).
    A color and a white are exclusive (color wins). Never raises."""
    light = _aidot_light(slug)
    info = _aidot_known().get(slug) or {}
    name = _aidot_name(slug)
    if not light:
        log.warning("AiDot: %s has no key — sign in again in Settings%s", name,
                    f" ({why})" if why else "")
        return False
    if kelvin is not None:
        kelvin = max(int(info.get("cct_min") or 2700), min(int(info.get("cct_max") or 6500), int(kelvin)))
    rgb = None if color is None else {"r": color[0], "g": color[1], "b": color[2]}
    # The level on the wire depends on what the light will be showing (v3.78.0):
    # the whites cap, or the colors cap toned by hue. So a new color or white
    # carries the light's current level too, re-scaled for it: red → green at
    # 50% here must come down, with no level in the command.
    st0 = _aidot_state.get(slug) or {}
    if color is not None:
        showing = tuple(color)
    elif kelvin is not None:
        showing = None
    else:
        showing = _aidot_rgb(st0.get("color")) if st0.get("color") and not st0.get("color_temp") else None
    if brightness is None and (color is not None or kelvin is not None) and st0.get("brightness"):
        brightness = int(st0["brightness"])
    attr = aidot.attrs_for(on=on, color=rgb, color_temp=None if rgb else kelvin,
                           brightness=None if brightness is None
                           else _aidot_level_out(slug, brightness, showing))
    if not attr:
        return True
    uid = str(_aidot_account().get("user_id") or "")
    try:
        ip = info.get("ip")
        ok = False
        if ip:
            ok, _ = await aidot.send(light, uid, ip, attr)
        if not ok:
            await _aidot_rescan()
            ip2 = (_aidot_known().get(slug) or {}).get("ip")
            if ip2:
                ok, _ = await aidot.send(light, uid, ip2, attr)
    except Exception as e:      # a light must never break a room
        log.warning("AiDot: %s failed: %s", name, e)
        ok = False
    text = _aidot_cmd_text(attr)
    if brightness is not None and _aidot_factor(slug, showing) < 1:
        text += (f" (= {int(brightness)}% here, calibrated to "
                 f"{round(_aidot_factor(slug, showing) * 100)}% for this "
                 f"{'color' if showing else 'white'})")
    if ok:
        st = _aidot_state.setdefault(slug, {})
        st.update(aidot.state_from_attr(attr))
        if brightness is not None:
            st["brightness"] = max(1, min(100, int(brightness)))   # app units, not the wire's
        if "RGBW" in attr:
            st.pop("color_temp", None)
        elif "CCT" in attr:
            st.pop("color", None)
        if _aidot_seen(slug):
            schedule_save()
        log.info("AiDot: %s set %s%s", name, text, f" ({why})" if why else "")
    else:
        log.warning("AiDot: %s did not answer — not set %s%s", name, text,
                    f" ({why})" if why else "")
        record_repair(f"aidot:{slug}", name, "unreachable")   # Delivery health
    return ok


async def _aidot_room(room_name: str, *, on: Optional[bool] = None,
                      brightness: Optional[int] = None, color: Optional[tuple] = None,
                      kelvin: Optional[int] = None, why: str = "",
                      skip: frozenset = frozenset()) -> list:
    """A room's AiDot lights follow a room command. `skip` holds device keys this
    command leaves alone (excluded for a look, or "except …"). A level alone on a
    light that's off is kept for its next power-on, as Hue and Govee do, rather
    than switching it on. Never raises."""
    room = (config.get("rooms") or {}).get(room_name) or {}
    if on is None and (color is not None or kelvin is not None):
        on = True                     # a color or a white turns the room on
    out = []
    for slug in room.get("aidot_devices") or []:
        key = f"aidot:{slug}"
        if key in skip:
            continue
        bri = brightness
        if bri is not None and on is None and color is None and kelvin is None \
                and (_aidot_state.get(slug) or {}).get("on") is False:
            set_pending_brightness(key, bri)
            continue
        if bri is not None:
            set_pending_brightness(key, None)
        elif on is True:
            bri = pending_brightness(key)
            if bri is not None:
                set_pending_brightness(key, None, applied=True)
        ok = await _aidot_send(slug, on=on, brightness=bri, color=color, kelvin=kelvin,
                               why=why or room_name)
        out.append({"slug": slug, "success": ok})
    if out:
        publish_event("aidot")
    return out


def _aidot_room_soon(room_name: str, **kw) -> None:
    """Fire-and-forget form for paths that mustn't wait on a TCP round trip (a
    silent light costs a few seconds and a rescan)."""
    if ((config.get("rooms") or {}).get(room_name) or {}).get("aidot_devices"):
        asyncio.create_task(_aidot_room(room_name, **kw))


async def _aidot_read(slug: str) -> Optional[dict]:
    light = _aidot_light(slug)
    ip = (_aidot_known().get(slug) or {}).get("ip")
    if not light or not ip:
        return None
    st = await aidot.get_state(light, str(_aidot_account().get("user_id") or ""), ip)
    if st and st.get("brightness") is not None:
        showing = st.get("color") if st.get("color") and not st.get("color_temp") else None
        st["brightness"] = _aidot_level_in(slug, st["brightness"], showing)
    return st


async def _aidot_status_check() -> dict:
    """Read every AiDot light the Pi has a key for, alongside the Govee status
    check: a change made by the AiDot app, Alexa or Google shows on open pages,
    and a light that stops answering is logged once, then again when it's back."""
    slugs = [s for s in _aidot_known() if _aidot_light(s) and f"aidot:{s}" not in _flashing]
    if not slugs:
        return {"read": 0, "changed": []}
    states = []
    for s in slugs:                       # one at a time: a light holds few sessions
        states.append(await _aidot_read(s))
    if any(st is None for st in states):
        await _aidot_rescan()             # a moved light answers at its new address
        for i, s in enumerate(slugs):
            if states[i] is None:
                states[i] = await _aidot_read(s)
    changed, notes, save = [], [], False
    for s, st in zip(slugs, states):
        name = _aidot_name(s)
        if st is None:
            if s not in _aidot_silent_since:
                _aidot_silent_since[s] = time.time()
                log.info("AiDot status check: %s stopped answering", name)
                changed.append(name)
            continue
        save = _aidot_seen(s) or save
        before = dict(_aidot_state.get(s) or {})
        _aidot_state[s] = {**before, **st}
        if s in _aidot_silent_since:
            mins = round((time.time() - _aidot_silent_since.pop(s)) / 60)
            log.info("AiDot status check: %s answering again after %d min, now %s",
                     name, mins, "on" if st.get("on") else "off")
            changed.append(name)
        elif before.get("on") is not None and before.get("on") != st.get("on"):
            notes.append(f"{name}: {'on' if before['on'] else 'off'} → {'on' if st.get('on') else 'off'}")
            changed.append(name)
        elif before.get("brightness") is not None and st.get("brightness") is not None \
                and abs(before["brightness"] - st["brightness"]) > max(2, 1 / _aidot_factor(s, _aidot_rgb(st.get("color")) if st.get("color") and not st.get("color_temp") else None)) \
                and st.get("on"):    # a cap makes the read-back coarser than 1%
            notes.append(f"{name}: {before['brightness']}% → {st['brightness']}%")
            changed.append(name)
    if notes:
        log.info("AiDot status check: %d changed outside LightEmUp (%s)", len(notes), ", ".join(notes))
    if save:
        schedule_save()
    if changed:
        publish_event("aidot")
    return {"read": sum(1 for x in states if x), "changed": changed}


def _aidot_device_row(slug: str, st: Optional[dict]) -> dict:
    k = _aidot_known().get(slug) or {}
    last = _aidot_state.get(slug) or {}
    state = {**last, **(st or {})}
    return {"type": "aidot", "slug": slug, "mac": k.get("mac"), "ip": k.get("ip"),
            "name": k.get("name") or "AiDot light", "model": k.get("model", ""),
            "rgbw": bool(k.get("rgbw")), "cct": bool(k.get("cct")),
            "cct_min": k.get("cct_min") or 2700, "cct_max": k.get("cct_max") or 6500,
            "has_key": bool(_aidot_light(slug)),
            "max_level": _aidot_cap(slug),
            "color_cal": dict(zip(("max_level", "green", "blue"), _aidot_color_cfg(slug))),
            "responding": bool(st),
            "state": {"on": bool(state.get("on")),
                      "brightness": state.get("brightness"),
                      "color": state.get("color"),
                      "color_temp": state.get("color_temp"),
                      "reachable": bool(st)}}


@app.get("/api/aidot/devices")
async def aidot_devices(scan: bool = False):
    """Every AiDot light the Pi knows, each read live (one logged-in TCP round
    trip each, in turn). `scan=true` broadcasts first, to find moved lights."""
    if scan:
        await _aidot_rescan()
    out = []
    for s in list(_aidot_known()):
        st = await _aidot_read(s)
        if st:
            _aidot_state[s] = {**(_aidot_state.get(s) or {}), **st}
            _aidot_silent_since.pop(s, None)
            if _aidot_seen(s):
                schedule_save()
        out.append(_aidot_device_row(s, st))
    return {"signed_in": bool(_aidot_account().get("lights")), "devices": out}


class AidotSignInRequest(BaseModel):
    email: str
    password: str
    country: str = "United States"
    region: str = "us"


@app.post("/api/aidot/signin")
async def aidot_signin(req: AidotSignInRequest):
    """Sign in to the AiDot account ONCE to fetch each light's key and password.
    The account password goes to AiDot in this request and is never stored or
    logged. Lights already known keep their rooms and names."""
    acct = dict(_aidot_account())
    seed = acct.get("seed") or aidot.new_terminal_seed()
    try:
        res = await aidot.cloud_fetch(req.email.strip(), req.password, seed=seed,
                                      country=req.country, region=req.region)
    except aidot.AidotError as e:
        log.warning("AiDot: sign-in refused: %s", e)
        raise HTTPException(400, str(e))
    except httpx.HTTPError as e:
        log.warning("AiDot: sign-in couldn't reach AiDot: %s", type(e).__name__)
        raise HTTPException(502, "Couldn't reach AiDot's servers. Try again in a minute.")
    known = _aidot_known()
    keys = {}
    for L in res["lights"]:
        slug = aidot.slug(L["mac"])
        if not slug:
            continue
        keys[slug] = {"id": L["id"], "aes_key": L["aes_key"], "password": L["password"],
                      "simple_version": L.get("simple_version")}
        old = known.get(slug) or {}
        known[slug] = {**old, "id": L["id"], "mac": L["mac"], "name": L["name"] or old.get("name", ""),
                       "model": L["model"], "rgbw": L["rgbw"], "cct": L["cct"],
                       "cct_min": L["cct_min"], "cct_max": L["cct_max"],
                       "ip": old.get("ip") or L.get("ip")}
    config["aidot_account"] = {"user_id": res["user_id"], "seed": seed, "lights": keys}
    save_config(config)
    await _aidot_rescan()
    log.info("AiDot: signed in, keys for %d light(s): %s", len(keys),
             ", ".join(_aidot_name(s) for s in keys) or "none")
    publish_event("aidot")
    return {"success": True, "lights": len(keys)}


@app.post("/api/aidot/signout")
async def aidot_signout():
    """Drop every AiDot key. The lights stay listed (and in their rooms) but
    can't be driven until the next sign-in."""
    config["aidot_account"] = None
    save_config(config)
    log.info("AiDot: signed out, keys removed")
    publish_event("aidot")
    return {"success": True}


@app.delete("/api/aidot/{slug}")
async def aidot_forget(slug: str):
    """Forget a light: out of known devices, the keys, every room, its nickname
    and Favorites. Signing in again brings it back if it's still on the account."""
    if slug not in _aidot_known():
        raise HTTPException(404, "Unknown AiDot light")
    key = f"aidot:{slug}"
    _aidot_known().pop(slug, None)
    ((config.get("aidot_account") or {}).get("lights") or {}).pop(slug, None)
    for room in (config.get("rooms") or {}).values():
        if slug in (room.get("aidot_devices") or []):
            room["aidot_devices"] = [x for x in room["aidot_devices"] if x != slug]
            if not room["aidot_devices"]:
                room.pop("aidot_devices")
    (config.get("nicknames") or {}).pop(key, None)
    (config.get("aidot_max_level") or {}).pop(slug, None)
    (config.get("aidot_color_cal") or {}).pop(slug, None)
    if key in (config.get("favorite_lights") or []):
        config["favorite_lights"] = [k for k in config["favorite_lights"] if k != key]
    _aidot_state.pop(slug, None)
    _aidot_silent_since.pop(slug, None)
    log.info("AiDot: forgot %s", slug)
    save_config(config)
    publish_event("config")
    return {"success": True}


class AidotControlRequest(BaseModel):
    slug: str
    on: Optional[bool] = None
    brightness: Optional[int] = None          # percent
    r: Optional[int] = None
    g: Optional[int] = None
    b: Optional[int] = None
    color_temp_kelvin: Optional[int] = None


@app.post("/api/aidot/control")
async def aidot_control(req: AidotControlRequest):
    if req.slug not in _aidot_known():
        raise HTTPException(404, "Unknown AiDot light")
    color = (req.r, req.g, req.b) if None not in (req.r, req.g, req.b) else None
    ok = await _aidot_send(req.slug, on=req.on, brightness=req.brightness, color=color,
                           kelvin=req.color_temp_kelvin, why="its own card")
    if ok and req.brightness is not None:
        set_pending_brightness(f"aidot:{req.slug}", None)
    publish_event("aidot")
    return {"success": ok, "state": _aidot_device_row(req.slug, None)["state"]}


class AidotMaxLevelRequest(BaseModel):
    slug: str
    max_level: int          # the light's own level at 100% here; 100 = uncalibrated


@app.post("/api/aidot/max-level")
async def aidot_max_level(req: AidotMaxLevelRequest):
    """Set a light's calibrated brightness. If it's on, its current level goes out
    again at once under the new cap, so the change is seen while choosing it."""
    if req.slug not in _aidot_known():
        raise HTTPException(404, "Unknown AiDot light")
    cap = max(AIDOT_CAP_MIN, min(100, int(req.max_level)))
    caps = config.setdefault("aidot_max_level", {})
    if cap >= 100:
        caps.pop(req.slug, None)
    else:
        caps[req.slug] = cap
    save_config(config)
    log.info("AiDot: %s calibrated brightness %s", _aidot_name(req.slug),
             "off (100%)" if cap >= 100 else f"{cap}% at 100% here")
    st = _aidot_state.get(req.slug) or {}
    resent = False
    if st.get("on") and st.get("brightness"):
        resent = await _aidot_send(req.slug, brightness=int(st["brightness"]),
                                   why="calibrated brightness changed")
    publish_event("aidot")
    return {"success": True, "max_level": _aidot_cap(req.slug), "resent": resent}


class AidotColorCalRequest(BaseModel):
    slug: str
    max_level: Optional[int] = None    # the light's own level at 100% here, for colors
    green: Optional[int] = None        # percent of the colors cap a pure green gets
    blue: Optional[int] = None         # the same for blue (and violet)


@app.post("/api/aidot/color-calibration")
async def aidot_color_calibration(req: AidotColorCalRequest):
    """Set a light's calibrated colors (v3.78.0). Fields left out keep their value.
    If the light is on, its current level goes out again under the new values, so
    the change is seen while choosing them."""
    if req.slug not in _aidot_known():
        raise HTTPException(404, "Unknown AiDot light")
    store = config.setdefault("aidot_color_cal", {})
    cur = dict(store.get(req.slug) or {})
    if req.max_level is not None:
        cur["max_level"] = max(AIDOT_CAP_MIN, min(100, int(req.max_level)))
    if req.green is not None:
        cur["green"] = max(AIDOT_TONE_MIN, min(100, int(req.green)))
    if req.blue is not None:
        cur["blue"] = max(AIDOT_TONE_MIN, min(100, int(req.blue)))
    if cur:
        store[req.slug] = cur
    else:
        store.pop(req.slug, None)
    save_config(config)
    cap, green, blue = _aidot_color_cfg(req.slug)
    log.info("AiDot: %s calibrated colors: %d%% at 100%% here, green %d%%, blue %d%%",
             _aidot_name(req.slug), cap, green, blue)
    st = _aidot_state.get(req.slug) or {}
    resent = False
    if st.get("on") and st.get("brightness"):
        resent = await _aidot_send(req.slug, brightness=int(st["brightness"]),
                                   why="calibrated colors changed")
    publish_event("aidot")
    return {"success": True, "color_cal": {"max_level": cap, "green": green, "blue": blue},
            "resent": resent}


@app.delete("/api/rooms/{room_name}")
async def delete_room(room_name: str):
    """Delete a room. Its devices simply become unassigned (nicknames / state /
    calibration are keyed by device, not room, so they survive). Also drop the
    room-scoped sidecar config so a later room of the same name doesn't inherit
    stale layout / saved scene / lightning settings."""
    # Anything still driving the room goes first (v3.50.0): a storm or a show
    # keyed by a name that no longer exists can't be stopped from the UI.
    await stop_room_storm(room_name, "room deleted")
    await stop_lightshow(room_name, "room deleted", persist=False)
    removed = room_name in config.get("rooms", {})
    if removed:
        del config["rooms"][room_name]
    for key in ("room_layouts", "room_color_state", "lightning_scenes", "room_presets",
                "room_last_applied", "lightshows", "room_excluded", "room_leave_changes"):
        d = config.get(key)
        if isinstance(d, dict) and room_name in d:
            del d[room_name]
            removed = True
    # Drop the room from any zone it belonged to (membership is by name).
    for zone in (config.get("zones", {}) or {}).values():
        members = zone.get("rooms", [])
        if room_name in members:
            zone["rooms"] = [r for r in members if r != room_name]
            removed = True
    if _express_drop("room", room_name):
        removed = True
    if removed:
        save_config(config)
        publish_event("config")
    return {"success": removed}


# ─── Whole-room power as ONE Hue group command (v3.61.1) ────────────────────
# The Hue app switches a room with a single group command — one Zigbee groupcast
# that reaches every bulb at once. LightEmUp sent one command per bulb, and a
# bulb that missed its own got no second chance. That is the most likely reason
# the Living Room's on/off was reliable until LightEmUp became the main way it's
# switched (see backend/CLAUDE.md "Early repeats…"). The bridge already has
# groups matching LightEmUp's rooms exactly (81 Living room, 82 Bedroom, 4 Outdoor).
HUE_GROUPS_TTL_S = 300
_hue_groups_cache: dict = {"at": 0.0, "groups": []}


async def _hue_group_for(light_ids: list, ip: str, username: str) -> Optional[str]:
    """The bridge group whose lights are EXACTLY these, or None. A group with an
    extra or a missing light would switch the wrong set, so only an exact match
    counts. Bridge groups change rarely; read at most every HUE_GROUPS_TTL_S."""
    want = sorted(str(x) for x in light_ids)
    now = time.monotonic()
    if now - _hue_groups_cache["at"] > HUE_GROUPS_TTL_S or not _hue_groups_cache["groups"]:
        try:
            _hue_groups_cache.update(groups=await get_hue_groups(ip, username) or [], at=now)
        except Exception as e:
            log.debug("Hue groups: read failed (%s)", e)
            return None
    matches = [g for g in _hue_groups_cache["groups"]
               if sorted(str(x) for x in g.get("light_ids") or []) == want]
    matches.sort(key=lambda g: g.get("type") != "Room")     # a Room before a zone
    return str(matches[0]["id"]) if matches else None


async def _hue_room_group_power(room_name: str, room: dict, on: bool, ip: str,
                                username: str, results: dict, hue_sent: dict) -> bool:
    """Send a room's on/off as one group command. Returns False — and sends
    nothing — when the per-bulb path must be used instead: one Hue light (nothing
    to gain), no exactly-matching group, or turning ON with a level waiting for a
    light's next power-on (each bulb needs its own level then). If the group
    command itself fails, also False, and the caller falls back to per-bulb.

    Each member is counted as written (so the checks and early repeats know the
    newest intention), recorded for power recovery, and handed to the same
    verifies as before. Uncertified (Innr) members still get their early repeats,
    one bulb at a time, on top of the groupcast, and since v3.68.4 every other
    member gets one on/off of its own (discovery.HUE_GROUP_FOLLOW_S)."""
    lights = [str(x) for x in room.get("hue_light_ids", [])]
    if len(lights) < 2:
        return False
    if on and any(pending_brightness(f"hue:{lid}") is not None for lid in lights):
        return False
    gid = await _hue_group_for(lights, ip, username)
    if not gid:
        return False
    for lid in lights:
        note_hue_write(lid)
    try:
        ok = await set_hue_group_action(ip, username, gid, {"on": on})
    except Exception as e:
        log.warning("Room %r: Hue group %s failed (%s) — sending per bulb", room_name, gid, e)
        return False
    if not ok:
        log.warning("Room %r: Hue group %s refused — sending per bulb", room_name, gid)
        return False
    log.info("Room %r: turned %s with ONE Hue group command (group %s, %d lights)",
             room_name, "on" if on else "off", gid, len(lights))
    for lid in lights:
        state = {"on": on}
        record_hue_state(lid, state)
        hue_sent[lid] = state
        results["hue"].append({"light_id": lid, "success": True, "group": gid})
        schedule_hue_echo(ip, username, lid, state, group=True)
    return True


# A room LEVEL is latest-wins (v3.68.9). The header slider commits every 180ms,
# but since v3.60.4 every Hue send is spaced 0.15s, so one level over a nine-bulb
# room takes ~1.4s of bridge time. Each commit used to run to the end, so a
# two-second drag queued ~100 sends and the lights kept stepping through old
# levels for 10-15s after the finger lifted (Living Room, 2026-11-07 21:23). Now
# a level-only command stops at its next light once a newer level for the same
# room has arrived; the newer one covers every light anyway.
_room_level_gen: dict = {}


@app.post("/api/rooms/control")
async def control_room(req: RoomStateRequest):
    """Control all lights in a room at once."""
    rooms = config.get("rooms", {})
    room = rooms.get(req.room_name)
    if not room:
        raise HTTPException(404, f"Room '{req.room_name}' not found")
    # A level dragged on a room the caller says is off is remembered for every
    # member, not sent. Deliberately BEFORE stop_lightshow: nothing is being
    # driven, so there is no show to retire.
    if req.defer and req.brightness is not None and req.on is None:
        return await _defer_room_level(req.room_name, room, int(req.brightness))
    # A bare LEVEL on a room that is animating retunes the show instead of ending
    # it (v3.53.2) — dimming an animation is not a request to stop animating.
    # Anything else (an on/off, a color) is still a look of its own and retires it.
    level_only = (req.brightness is not None and req.on is None and req.r is None)
    # Any room command takes a turn, so a level still in flight also yields to an
    # off or a color pressed mid-drag; only a level checks for being superseded.
    gen = _room_level_gen[req.room_name] = _room_level_gen.get(req.room_name, 0) + 1
    superseded = lambda: level_only and _room_level_gen.get(req.room_name) != gen
    if not (level_only and _retune_lightshow_brightness(req.room_name, int(req.brightness))):
        await stop_lightshow(req.room_name, "room controlled directly")
    # ...and so is a lightning storm (v3.50.0), which nothing but its own Stop
    # button used to end. What it replaced is put back only when this command
    # doesn't set a look of its own — a level, a resume. For an off or a color,
    # restoring first would just flash the old look on the way to the new one.
    await stop_room_storm(req.room_name, "room controlled directly",
                          restore=not (req.on is False or req.r is not None))

    ip = config.get("hue_bridge_ip")
    username = config.get("hue_username")
    results = {"hue": [], "govee": []}
    # A command that carries a LOOK (a color, a level) leaves the room's excluded
    # lights alone; plain power (on / resume / off) reaches every light (v3.59.0).
    carries_look = req.r is not None or req.brightness is not None
    skip = _room_excluded(req.room_name) if carries_look else set()
    leave = frozenset(req.leave or [])
    skip = set(skip) | leave

    # Control Hue lights in the room
    hue_sent = {}
    # Plain power to the whole room goes out as ONE bridge group command when the
    # bridge has a group of exactly these lights (v3.61.1); see _hue_room_group_power.
    # Not when a light is left out: the group would switch it too.
    leaves_hue = any(f"hue:{lid}" in leave for lid in room.get("hue_light_ids", []))
    by_group = (bool(ip and username) and req.on is not None and not carries_look
                and not leaves_hue and await _hue_room_group_power(req.room_name, room, bool(req.on),
                                                ip, username, results, hue_sent))
    if ip and username and not by_group:
        for light_id in room.get("hue_light_ids", []):
            if superseded():
                break
            if f"hue:{light_id}" in skip:
                results["hue"].append({"light_id": light_id, "success": True,
                                       "skipped": "left" if f"hue:{light_id}" in leave
                                                  else "excluded"})
                continue
            state = {}
            if req.on is not None:
                state["on"] = req.on
            if req.brightness is not None:
                state["bri"] = max(1, min(254, int(req.brightness * 254 / 100)))
                set_pending_brightness(f"hue:{light_id}", None)
            elif req.on is True:
                # control_room drives the bridge DIRECTLY rather than through
                # control_hue_light, so the pending level has to be consumed here
                # too — otherwise "set the level, then turn the room on" silently
                # loses the level. Caught by test_defer.
                _want = pending_brightness(f"hue:{light_id}")
                if _want is not None:
                    state["bri"] = max(1, min(254, round(_want * 254 / 100)))
                    set_pending_brightness(f"hue:{light_id}", None, applied=True)
            if req.r is not None and req.g is not None and req.b is not None:
                # xy, not hue/sat (v3.57.2): the same conversion control_hue_light
                # uses, and the only color form the verifies can judge. A hue/sat
                # command that a bulb missed passed every check. No level is
                # derived from the color — the room keeps the brightness it has,
                # as it always did here.
                state["xy"] = _rgb_to_hue_xy(req.r, req.g, req.b)[0]
            # Only what this light can take; see control_hue_light (v3.50.0).
            state = hue_supported_state(light_id, state)
            if not state:
                results["hue"].append({"light_id": light_id, "success": True,
                                       "skipped": "not supported by this light"})
                continue
            try:
                success = await set_hue_light_state(ip, username, light_id, state)
            except Exception as e:
                # One light's network error must not abandon the rest of the room —
                # including the Govee loop below, which hasn't run yet (v3.51.1).
                # "All lights" isolates per room and per Govee device; this loop
                # never isolated per light.
                log.warning("Room %r: Hue light %s failed: %s", req.room_name, light_id, e)
                results["hue"].append({"light_id": light_id, "success": False,
                                       "error": str(e)})
                continue
            state = hue_supported_state(light_id, state)
            if success:
                record_hue_state(str(light_id), state)  # last-known, for power recovery
                hue_sent[str(light_id)] = state
            results["hue"].append({"light_id": light_id, "success": success})
    # Each light's write count as of THESE writes, for the checks below.
    hue_since = {lid: hue_write_seq(lid) for lid in hue_sent}

    # Control Govee devices in the room (membership is by mac slug; resolve the
    # current IP to actually address the device over LAN).
    govee_sent = {}
    for slug in room.get("govee_devices", []):
        if superseded():
            break
        if f"govee:{slug}" in skip:
            results["govee"].append({"slug": slug, "success": True,
                                     "skipped": "left" if f"govee:{slug}" in leave
                                                else "excluded"})
            continue
        device_ip = gv_ip_for_slug(slug)
        if not device_ip:
            results["govee"].append({"slug": slug, "success": False, "reason": "unresolved (offline?)"})
            continue
        razer_keeper.cancel(device_ip)
        if req.r is not None or req.on is False:
            segment_state.clear(device_ip)
            persist_segments()
        if req.on is not None:
            await govee_lan_turn(device_ip, req.on)
            govee_sent[device_ip] = (bool(req.on), req.room_name)
        _bri = req.brightness
        if _bri is not None:
            set_pending_brightness(f"govee:{slug}", None)
        elif req.on is True:
            _bri = pending_brightness(f"govee:{slug}")
            if _bri is not None:
                set_pending_brightness(f"govee:{slug}", None, applied=True)
        if _bri is not None:
            await govee_lan_brightness(device_ip, _bri)
        if req.r is not None and req.g is not None and req.b is not None:
            await govee_lan_color(device_ip, req.r, req.g, req.b)
        # Records INTENT, not outcome — deliberately. This is what power recovery
        # replays after an outage, and replaying a command that failed to land is
        # not a recovery. What actually happened is settled by the verify below,
        # and reported on the room record.
        record_govee_state(
            device_ip, on=req.on, brightness=req.brightness,
            r=req.r, g=req.g, b=req.b,
        )
        # "success" here means the datagram was ISSUED — Govee LAN control is
        # unacknowledged, so nothing at this point can mean more than that.
        results["govee"].append({"ip": device_ip, "slug": slug, "success": True})

    # Kasa switches follow the room's POWER (v3.72.0): on, off, or a color (which
    # turns the room on). A level alone leaves them as they are.
    kasa_on = False if req.on is False else (True if (req.on or req.r is not None) else None)
    if kasa_on is not None and room.get("kasa_devices") and not superseded():
        await _kasa_room_power(req.room_name, kasa_on, leave=leave)
        results["kasa"] = [{"slug": s, "on": _kasa_state.get(s)} for s in room["kasa_devices"]]

    # AiDot lights take the whole command: power, level and color (v3.76.0).
    if room.get("aidot_devices") and not superseded() and (
            req.on is not None or req.brightness is not None or req.r is not None):
        rgb = (req.r, req.g, req.b) if None not in (req.r, req.g, req.b) else None
        results["aidot"] = await _aidot_room(req.room_name, on=req.on, brightness=req.brightness,
                                             color=rgb, skip=frozenset(skip))

    # Read the Hue lights back and repair any that silently didn't take. The
    # drain runs as a background task so the caller isn't held for the settle.
    schedule_hue_verify(hue_sent, since=hue_since)
    # A power command gets the DELAYED checks too now (v3.50.0); only scheduled
    # ones had them. The 0.6s read is answered from the bridge's own model and
    # can't see a silently dropped Zigbee frame, so a bedtime "off" that lost one
    # bulb left it burning all night. See _arm_power_backstops.
    if req.on is not None:
        _arm_power_backstops(req.room_name, hue_sent, hue_since, bool(req.on))
    # A room COLOR gets the color checks a scheduled color already had
    # (`_apply_room_color`), v3.57.2: the 0.6s pass above answers from the
    # bridge's own model and can't see a dropped frame. HUE_COLOR_VERIFY_S is the
    # quick real read; the 25s pass comes from the power backstop when "on" rode
    # along, and is armed here when it didn't.
    if req.r is not None and req.g is not None and req.b is not None and hue_sent:
        label = f"{req.room_name} set to a color"
        schedule_hue_late_verify(hue_sent, label, delay=HUE_COLOR_VERIFY_S, since=hue_since)
        if req.on is None:
            schedule_hue_late_verify(hue_sent, label, delay=HUE_APPLY_VERIFY_S, since=hue_since)
    # Same for Govee, power only — see _govee_verify_repair. Registered here
    # rather than per-device so a room (or a zone) costs one pass.
    schedule_govee_verify(govee_sent)

    # Note what the room is now showing. A brightness-ONLY call is deliberately not
    # recorded: that's the room slider, which fires repeatedly while dragging and
    # would otherwise churn the record (and overwrite the scene name) on every tick.
    if req.on is False:
        label = "Turned off"
        if leave:
            label += " except " + ", ".join(sorted(_light_label(k) for k in leave))
        record_room_applied(req.room_name, "power", label, expect=hue_sent, on=False)
        # Exclusions are "for tonight": the room going off ends them (v3.59.0).
        _clear_room_excluded(req.room_name, "room turned off")
    elif req.r is not None and req.g is not None and req.b is not None:
        record_room_applied(req.room_name, "color", "Solid color",
                            swatches=[[req.r, req.g, req.b]], expect=hue_sent)
    elif req.on is True and req.brightness is None:
        # "Resume" sends only {on:true}; each light returns to whatever it
        # remembers, so there's nothing to compare later — record no expectation
        # rather than a misleading one.
        record_room_applied(req.room_name, "power", "Resumed last lighting", on=True)

    publish_event("room", room=req.room_name)
    return {"results": results}


# ─── Excluded lights endpoints (v3.59.0) ───────────────────────────────────

class RoomExcludeRequest(BaseModel):
    room_name: str
    key: str                 # "hue:<id>" or "govee:<slug>"
    excluded: bool


@app.post("/api/rooms/exclude")
async def room_exclude(req: RoomExcludeRequest):
    """Exclude one light from (or return it to) its room's whole-room looks.
    See "Excluded lights" above _apply_room_white for exactly what that covers."""
    room = config.get("rooms", {}).get(req.room_name)
    if room is None:
        raise HTTPException(404, f"Room '{req.room_name}' not found")
    members = ({f"hue:{lid}" for lid in room.get("hue_light_ids", [])}
               | {f"govee:{s}" for s in room.get("govee_devices", [])}
               | {f"aidot:{s}" for s in room.get("aidot_devices") or []})   # v3.76.0
    if req.key not in members:
        raise HTTPException(400, f"'{req.key}' is not in '{req.room_name}'")
    store = config.setdefault("room_excluded", {})
    keys = [k for k in (store.get(req.room_name) or []) if k in members and k != req.key]
    if req.excluded:
        keys.append(req.key)
    if keys:
        store[req.room_name] = keys
    else:
        store.pop(req.room_name, None)
    schedule_save()
    publish_event("config")
    return {"success": True, "room": req.room_name, "excluded": keys}


class RoomExcludeClearRequest(BaseModel):
    room_name: str


@app.post("/api/rooms/exclude/clear")
async def room_exclude_clear(req: RoomExcludeClearRequest):
    """The room header's Release: every light follows the room again."""
    _clear_room_excluded(req.room_name, "released")
    return {"success": True, "room": req.room_name, "excluded": []}


# ─── Lightning Scene Endpoints ─────────────────────────────────────────────

class RoomWhiteRequest(BaseModel):
    room_name: str
    kelvin: int = 2700
    brightness: int = 100


@app.post("/api/rooms/white")
async def room_white(req: RoomWhiteRequest):
    """Set a whole room to a white temperature — the Soft White / Cool White
    shortcuts in the room header.

    This existed only as `_apply_room_white` for the SCHEDULER; the buttons fanned
    the same thing out from the browser as one PUT per light, all issued in the
    same tick. That bypassed every reliability mechanism the backend has: the
    sequential pacing, the `_in_bulk_hue` guard, the Hue read-back-and-repair, the
    Govee power verify, the ct_rgb white calibration, and the "Now showing"
    record — which the frontend then had to POST separately to make up for.
    Nine simultaneous PUTs is also the largest burst the app can aim at a bridge
    with a ~10 command/second ceiling.

    One endpoint, one code path, and a scheduled 2700K now does exactly what
    pressing Soft White does."""
    if req.room_name not in config.get("rooms", {}):
        raise HTTPException(404, f"Room '{req.room_name}' not found")
    await _apply_room_white(req.room_name, int(req.kelvin), int(req.brightness))
    return {"success": True, "room": req.room_name, "kelvin": int(req.kelvin)}


class AllControlRequest(BaseModel):
    on: bool
    leave: list[str] = []      # device keys to skip, as RoomStateRequest.leave


@app.post("/api/all/control")
async def control_all(req: AllControlRequest):
    """Every light in the house — the Live bar's "All lights off".

    The browser used to fan this out over every device it knew about, in one tick.
    For "off" that is the single biggest burst the app can produce, and it had no
    verify behind it at all — which is precisely the shape of the failure that
    keeps getting reported (2026-08-13 patio bulbs, 2026-09-02 front door).

    Rooms go through `control_room`, so each one gets the pacing, the record and
    both verifies for free, and the verify coalescing means the whole house still
    costs ONE bridge read. Devices in no room are driven afterwards and folded into
    the same verify batches — "all lights" has to mean all of them, and the
    unassigned ones are exactly the lights nobody is watching."""
    ip, username = config.get("hue_bridge_ip"), config.get("hue_username")
    rooms = config.get("rooms", {}) or {}
    touched = {"rooms": [], "loose_hue": [], "loose_govee": []}

    for room_name in list(rooms):
        try:
            await control_room(RoomStateRequest(room_name=room_name, on=req.on,
                                                leave=req.leave))
            touched["rooms"].append(room_name)
        except Exception as e:
            # One room failing must never abandon the rest — this is a panic
            # button, and a panic button that gives up halfway is worse than none.
            log.warning("All-control: room %r failed: %s", room_name, e)

    in_a_room_hue = {str(lid) for r in rooms.values() for lid in r.get("hue_light_ids", [])}
    in_a_room_gv = {slug for r in rooms.values() for slug in r.get("govee_devices", [])}

    hue_sent = {}
    if ip and username:
        _in_bulk_hue.set(True)
        try:
            for light in (await get_hue_lights(ip, username)) or []:
                lid = str(light.get("id"))
                if lid in in_a_room_hue:
                    continue
                try:
                    res = await control_hue_light(HueLightStateRequest(light_id=lid, on=req.on))
                except Exception as e:
                    # Per LIGHT, like the room and Govee loops beside it (v3.51.1).
                    # This is the panic button: one unassigned bulb failing must not
                    # abandon the others.
                    log.warning("All-control: unassigned Hue %s failed: %s", lid, e)
                    continue
                if res.get("success") and res.get("state"):
                    hue_sent[lid] = res["state"]
                    touched["loose_hue"].append(lid)
        except Exception:
            log.exception("All-control: unassigned Hue pass failed")
        finally:
            _in_bulk_hue.set(False)
    schedule_hue_verify(hue_sent)
    # The lights in no room are the ones nobody is watching, so they get the same
    # delayed checks a room's power command does (v3.50.0).
    _arm_power_backstops("the unassigned lights", hue_sent,
                         {lid: hue_write_seq(lid) for lid in hue_sent}, bool(req.on))

    govee_sent = {}
    for mac in list(_known_govee()):
        slug = gv_slug(mac)
        if slug in in_a_room_gv:
            continue
        device_ip = gv_ip_for_slug(slug)
        if not device_ip:
            continue
        try:
            await control_govee(GoveeCommandRequest(ip=device_ip, mac=slug, on=req.on))
            govee_sent[device_ip] = (bool(req.on), "Unassigned")
            touched["loose_govee"].append(slug)
        except Exception as e:
            log.warning("All-control: govee %s failed: %s", slug, e)
    schedule_govee_verify(govee_sent)

    log.info("All lights %s: %d room(s), %d loose Hue, %d loose Govee",
             "on" if req.on else "off", len(touched["rooms"]),
             len(touched["loose_hue"]), len(touched["loose_govee"]))
    publish_event("config")
    return {"success": True, **touched}


# ─── Lightning storm lifecycle (v3.50.0) ─────────────────────────────────────
# Almost nothing stopped a storm. Only its own Stop button and a config import
# called stop_lightning; turning the room off, "All lights off", a zone, a scene,
# Soft White, starting a lightshow, renaming the room and deleting it all left it
# flashing — and a voice or app "off" was flashed back on for as long as it ran.
# It is now retired by every path that retires a lightshow, and it notices an
# outside "off" the way a lightshow does.
LIGHTNING_WATCH_S = 3.0
_storm_watches: dict = {}


async def stop_room_storm(room_name: str, reason: str = "", restore: bool = True) -> bool:
    """Stop the room's storm if one is running. Called beside every
    `stop_lightshow` on a whole-room path. `restore`: see SceneManager."""
    stopped = await scene_manager.stop_lightning(room_name, restore=restore)
    if stopped:
        log.info("Lightning %r stopped (%s)", room_name, reason or "no reason given")
        # The storm's Govee datagrams have fire-and-forget duplicates that
        # cancelling its tasks doesn't cancel; let them land before the caller's
        # own command, or a straggling flash undoes it. See LIGHTSHOW_SETTLE_S.
        await asyncio.sleep(LIGHTSHOW_SETTLE_S)
        # Unsourced on purpose: the session that caused this (a room off, a scene)
        # still shows the storm running, and clients ignore their own echoes.
        publish_event("config", source=None)
    return stopped


async def _storm_external_off(hue_ids: list, st: dict) -> bool:
    """Has something outside LightEmUp turned this storm's room off?

    A storm sends `on: true` with every dim and every flash, so a light that
    reads OFF during one was switched off by something else. The difficulty is
    the storm's own writes: it re-lights lights on its own clock, so by the time
    we look after a voice "off", part of the room may be lit again. So only
    WITNESSES count, as in the lightshow's post-paint check: lights the storm has
    not written since the previous look, and which were on at that look. Every
    witness now off ⇒ the room was turned off. Any witness still on ⇒ it wasn't
    (one lamp switched off in the Hue app doesn't end the storm).

    `st` carries `seen_on` and `seq` between calls; the first call only fills
    them. A bridge that can't be read, or no witnesses, is "can't tell" — never
    "stop". Known gap: a flash landing in the same few seconds as the off hides
    that light, and a single-light room then waits for the next look."""
    seen_before = set(st.setdefault("seen_on", set()))
    prev = st.setdefault("seq", {})
    before = {lid: hue_write_seq(lid) for lid in hue_ids}
    try:
        lights = await _hue_read_all()
    except Exception as e:
        log.debug("Lightning watch: bridge read failed, assuming nothing changed (%s)", e)
        return False
    after = {lid: hue_write_seq(lid) for lid in hue_ids}
    st["seq"] = dict(after)
    if not lights:
        return False
    by_id = {str(l.get("id")): (l.get("state") or {}) for l in lights}
    witnesses = off = 0
    for lid in hue_ids:
        cur = by_id.get(lid)
        if not cur or not cur.get("reachable", True):
            continue                  # a flipped wall switch says nothing about the room
        if cur.get("on"):
            st["seen_on"].add(lid)
        quiet = prev.get(lid) == before[lid] == after[lid]
        if not quiet or lid not in seen_before:
            continue
        witnesses += 1
        if not cur.get("on"):
            off += 1
    return witnesses > 0 and off == witnesses


async def _watch_storm(room_name: str, scene: dict):
    """Look every LIGHTNING_WATCH_S for as long as THIS storm runs. On an outside
    "off": stop without restoring, then put the off back — the storm re-lit part
    of the room in the meantime, and the person asked for the room off. The
    lightshow does the same (`_lightshow_restore_off`)."""
    hue_ids = [str(x) for x in
               (config.get("rooms", {}).get(room_name) or {}).get("hue_light_ids", [])]
    st: dict = {}
    try:
        while scene_manager.active_scenes.get(room_name) is scene:
            try:
                await asyncio.wait_for(scene["stop_event"].wait(), timeout=LIGHTNING_WATCH_S)
                return                    # the storm was stopped
            except asyncio.TimeoutError:
                pass
            if not await _storm_external_off(hue_ids, st):
                continue
            if scene_manager.active_scenes.get(room_name) is not scene:
                return
            log.info("Lightning %r: the room was turned off outside LightEmUp — "
                     "stopping the storm and leaving it off", room_name)
            await stop_room_storm(room_name, "turned off outside LightEmUp", restore=False)
            try:
                await control_room(RoomStateRequest(room_name=room_name, on=False))
            except Exception:
                log.exception("Lightning %r: couldn't put the off back", room_name)
            return
    finally:
        if _storm_watches.get(room_name) is asyncio.current_task():
            _storm_watches.pop(room_name, None)


@app.post("/api/scenes/lightning/start")
async def start_lightning(req: LightningStartRequest):
    """Start lightning scene for a room."""
    rooms = config.get("rooms", {})
    room = rooms.get(req.room_name)
    if not room:
        raise HTTPException(404, f"Room '{req.room_name}' not found")

    if scene_manager.is_active(req.room_name):
        raise HTTPException(409, f"Lightning already active for '{req.room_name}'")

    await stop_lightshow(req.room_name, "lightning started")

    # Load saved settings or use defaults.
    saved = config.get("lightning_scenes", {}).get(req.room_name, {})
    settings = LightningSettings(**saved) if saved else LightningSettings()

    # Build room_config with segment info. Membership + fixtures are stored by mac
    # slug; the scene engine addresses devices by IP, so resolve slug→IP here and
    # hand the engine an IP-based view (keeps scenes.py identity-agnostic).
    room_config = dict(room)
    govee_segments = {}
    resolved_ips = []
    segment_mode = config.get("govee_segment_mode", {})
    segment_counts = config.get("govee_segment_counts", {})
    for slug in room.get("govee_devices", []):
        ip = gv_ip_for_slug(slug)
        if not ip:
            continue
        resolved_ips.append(ip)
        if segment_mode.get(slug):
            count = segment_counts.get(slug, 0)
            if count > 0:
                govee_segments[ip] = count
    room_config["govee_devices"] = resolved_ips
    room_config["govee_segments"] = govee_segments
    resolved_fixtures = {}
    for fid, fix in config.get("fixtures", {}).items():
        members = []
        for m in fix.get("members", []):
            if isinstance(m, str) and m.startswith("govee:"):
                ip = gv_ip_for_slug(m[len("govee:"):])
                if ip:
                    members.append(f"govee:{ip}")
            else:
                members.append(m)
        resolved_fixtures[fid] = {**fix, "members": members}
    room_config["fixtures"] = resolved_fixtures

    hue_ip = config.get("hue_bridge_ip")
    hue_username = config.get("hue_username")

    success = await scene_manager.start_lightning(
        req.room_name, room_config, hue_ip, hue_username, settings
    )
    if success:
        record_room_applied(req.room_name, "lightning", "Lightning storm")
        scene = scene_manager.active_scenes.get(req.room_name)
        if scene is not None and hue_ip and hue_username and room.get("hue_light_ids"):
            _storm_watches[req.room_name] = asyncio.create_task(
                _watch_storm(req.room_name, scene), name=f"storm-watch-{req.room_name}")
    return {"success": success}


@app.post("/api/scenes/lightning/stop")
async def stop_lightning(req: LightningStopRequest):
    """Stop lightning scene for a room, restore prior state."""
    await stop_room_storm(req.room_name, "stopped in the panel")
    return {"success": True}


@app.get("/api/scenes/lightning/status")
async def lightning_status():
    """Get list of rooms with active lightning scenes."""
    return {"active": scene_manager.get_active_rooms()}


@app.get("/api/scenes/lightning/settings/{room_name}")
async def get_lightning_settings(room_name: str):
    """Get saved lightning settings for a room."""
    saved = config.get("lightning_scenes", {}).get(room_name, {})
    settings = LightningSettings(**saved) if saved else LightningSettings()
    return settings.model_dump()


@app.post("/api/scenes/lightning/settings")
async def save_lightning_settings(req: LightningSettingsRequest):
    """Save lightning settings for a room."""
    if "lightning_scenes" not in config:
        config["lightning_scenes"] = {}

    # Merge with existing settings (only overwrite provided fields).
    import scenes
    existing = config["lightning_scenes"].get(req.room_name, {})
    updates = req.model_dump(exclude={"room_name"}, exclude_none=True)
    # The panel posts EVERY setting on each save, so what changed is worked out
    # here, against the running storm's own settings when there is one (v3.51.3).
    # `applied_live` used to be True for any save while a storm ran — including
    # timing it can't pick up until the next start.
    scene = scene_manager.active_scenes.get(req.room_name)
    current = (scene["settings"].model_dump()
               if scene and scene.get("settings") is not None else existing)
    changed = {k for k, v in updates.items() if current.get(k) != v}
    existing.update(updates)
    config["lightning_scenes"][req.room_name] = existing
    save_config(config)
    # If a storm is running in this room, live-apply the changed settings so the
    # user's tweaks take effect without stopping the storm (see update_settings for
    # what applies live vs. on next start).
    running = scene_manager.update_settings(req.room_name, updates)
    live = scenes.LIVE_FIELDS | scenes.PARTLY_LIVE_FIELDS
    later = scenes.NEXT_START_FIELDS | scenes.PARTLY_LIVE_FIELDS
    return {"success": True, "settings": existing,
            "applied_live": bool(running and changed & live),
            "next_start": sorted(changed & later) if running else []}


@app.get("/api/scenes/lightning/events/{room_name}")
async def lightning_events(room_name: str):
    """SSE stream of flash events for thunder sound sync."""
    async def event_stream():
        queue = scene_manager.subscribe_flashes(room_name)
        try:
            while True:
                data = await queue.get()
                yield f"data: {json.dumps(data)}\n\n"
        except asyncio.CancelledError:
            pass
        finally:
            scene_manager.unsubscribe_flashes(room_name, queue)

    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@app.get("/api/events")
async def state_events():
    """SSE stream of state-change signals so every open session stays in sync.
    Quiet bus, so we emit a heartbeat comment every 20s to keep idle phone
    connections alive through proxies; EventSource auto-reconnects on drop."""
    async def event_stream():
        queue: asyncio.Queue = asyncio.Queue(maxsize=128)
        _event_subscribers.append(queue)
        try:
            while True:
                try:
                    evt = await asyncio.wait_for(queue.get(), timeout=20)
                    yield f"data: {json.dumps(evt)}\n\n"
                except asyncio.TimeoutError:
                    yield ": ping\n\n"
        except asyncio.CancelledError:
            pass
        finally:
            if queue in _event_subscribers:
                _event_subscribers.remove(queue)

    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


# ─── Phantom Hue lights (v3.23.0) ────────────────────────────────────────────
# A light re-paired to the bridge comes back with a NEW id, and the old one stays
# in every room / layout / nickname forever. It can never be reached, and the
# divergence check has to report it as "unknown" for the rest of time — which is
# how Exterior Front ended up listing four lights when only two exist.
#
# The bridge's light list is AUTHORITATIVE for Hue, which is what makes this
# detectable at all — and it's the opposite of the Govee rule, where discovery is
# lossy and absence proves nothing (see "assume presence"). Note "absent from the
# list" is not the same as `reachable: false`: a Hue light on a flipped wall
# switch is still LISTED, just unreachable, and must never be pruned.
#
# Detection is automatic; deletion is not. See the endpoints below for why.

def _hue_phantoms(live_ids: set) -> dict:
    """room name → [light_id, …] that the room claims but the bridge doesn't have."""
    out = {}
    for room_name, room in (config.get("rooms", {}) or {}).items():
        missing = [str(i) for i in room.get("hue_light_ids", []) if str(i) not in live_ids]
        if missing:
            out[room_name] = missing
    return out


def _purge_hue_light(light_id: str) -> list[str]:
    """Remove every trace of one Hue light. Returns what was touched, for the
    caller's report — a prune that doesn't say what it removed is a prune you
    can't check afterwards."""
    lid, key = str(light_id), f"hue:{light_id}"
    touched = []

    for room_name, room in (config.get("rooms", {}) or {}).items():
        ids = room.get("hue_light_ids", [])
        kept = [i for i in ids if str(i) != lid]
        if len(kept) != len(ids):
            room["hue_light_ids"] = kept
            touched.append(f"room:{room_name}")

    for store in ("nicknames", "device_modes", "ct_correction", "ct_rgb",
                  "pending_brightness"):
        if (config.get(store) or {}).pop(key, None) is not None:
            touched.append(store)
    if (config.get("hue_missing_since") or {}).pop(lid, None) is not None:
        touched.append("hue_missing_since")

    # A pinned favorite outlives the light itself otherwise, leaving a dead row
    # at the very top of the app — the most visible place a stale entry can sit.
    favs = config.get("favorite_lights") or []
    kept_favs = [k for k in favs if k != key]
    if len(kept_favs) != len(favs):
        config["favorite_lights"] = kept_favs
        touched.append("favorite_lights")

    for layout_name, layout in (config.get("room_layouts", {}) or {}).items():
        for sub in ("devices", "segments"):
            if (layout.get(sub) or {}).pop(key, None) is not None:
                touched.append(f"layout:{layout_name}.{sub}")

    for fx_id, fx in (config.get("fixtures", {}) or {}).items():
        members = fx.get("members") or []
        kept = [m for m in members if m != key]
        if len(kept) != len(members):
            fx["members"] = kept
            touched.append(f"fixture:{fx_id}")

    for room_name, entry in (config.get("room_last_applied", {}) or {}).items():
        if (entry.get("expect_hue") or {}).pop(lid, None) is not None:
            touched.append(f"expect:{room_name}")
        # Also drop it from the stored re-apply payload, or "Set here" would keep
        # trying to drive a light that no longer exists.
        payload = entry.get("payload") or {}
        hue_list = payload.get("hue")
        if isinstance(hue_list, list):
            kept = [h for h in hue_list if str(h.get("light_id")) != lid]
            if len(kept) != len(hue_list):
                payload["hue"] = kept
                touched.append(f"payload:{room_name}")

    return touched


# A device missing this long has almost certainly been unplugged, re-paired or
# thrown away — as opposed to being briefly off the network, which is routine and
# already shown as "not responding". Five days is long enough to survive a
# holiday-weekend router swap without nagging.
STALE_MISSING_DAYS = 5


def _track_hue_missing(live_ids: set) -> bool:
    """Maintain `hue_missing_since` — the date each room-claimed Hue id was FIRST
    seen to be absent from the bridge. Returns True if anything changed.

    Only ever called with an authoritative bridge read (see the guards in
    get_hue_phantoms), so a bridge that's down records nothing rather than
    starting a five-day clock on every light in the house. If the app simply
    isn't opened for a week the clock starts late — under-reporting, which is the
    safe direction for something whose only action is "suggest deleting"."""
    from datetime import date
    store = config.setdefault("hue_missing_since", {})
    today = date.today().isoformat()
    claimed = {str(i) for room in (config.get("rooms", {}) or {}).values()
               for i in room.get("hue_light_ids", [])}
    changed = False
    for lid in claimed:
        if lid in live_ids:
            if store.pop(lid, None) is not None:
                changed = True          # it came back — reset the clock entirely
        elif lid not in store:
            store[lid] = today
            changed = True
    for lid in list(store):             # no longer claimed by any room
        if lid not in claimed:
            store.pop(lid, None)
            changed = True
    return changed


def _days_since(iso: Optional[str]) -> Optional[int]:
    from datetime import date, datetime
    if not iso:
        return None
    try:
        d = datetime.fromisoformat(iso).date() if len(iso) > 10 else date.fromisoformat(iso)
    except (ValueError, TypeError):
        return None
    return max(0, (date.today() - d).days)


# ─── Usage log (v3.49.0) ─────────────────────────────────────────────────────
# Which screens and actions each device uses, so the interface can be reorganized
# around real use. Storage and summarizing live in usage_log.py; see its module
# docstring for what is and is NOT recorded.
#
# Two rules these endpoints keep on purpose:
#   - they never touch `config`, and never call publish_event. A batch of taps is
#     not a settings change: it must not rewrite config.json, land in a backup, or
#     make every open browser refetch everything.
#   - file I/O runs in a thread, so a slow SD card can't stall the event loop that
#     is also driving lights.
class UsageBatch(BaseModel):
    device_id: str
    width: Optional[float] = None
    sent_at: Optional[float] = None
    events: list = []


class UsageDeviceName(BaseModel):
    device_id: str
    name: Optional[str] = None


# The device id also lives in a cookie the Pi sets (v3.51.2); see
# usage_log.canonical_id. Safari wipes localStorage for a site not visited in a
# week, and a server-set cookie survives that. Deliberately NOT HttpOnly: the page
# reads it back when its own storage has been wiped.
USAGE_COOKIE = "leu_device"
USAGE_COOKIE_MAX_AGE_S = 400 * 86400      # the longest lifetime browsers honor


@app.post("/api/usage/events")
async def usage_events(req: UsageBatch, request: Request, response: Response):
    device_id = usage_log.canonical_id(req.device_id, request.cookies.get(USAGE_COOKIE))
    try:
        kept = await asyncio.to_thread(
            usage_log.record, device_id, req.width, req.events,
            request.headers.get("user-agent", ""), req.sent_at)
    except ValueError:
        raise HTTPException(400, "Bad device id")
    response.set_cookie(USAGE_COOKIE, device_id, max_age=USAGE_COOKIE_MAX_AGE_S,
                        samesite="lax", path="/")
    return {"recorded": kept, "device_id": device_id}


@app.post("/api/usage/device")
async def usage_device(req: UsageDeviceName):
    """Name (or un-name, with an empty name) one browser — "Marie's iPhone"."""
    try:
        await asyncio.to_thread(usage_log.set_name, req.device_id, req.name)
    except ValueError:
        raise HTTPException(400, "Bad device id")
    return {"success": True}


@app.get("/api/usage/summary")
async def usage_summary(days: int = 42):
    return await asyncio.to_thread(usage_log.summary, max(1, min(90, int(days))))


@app.get("/api/health/delivery")
async def delivery_health():
    """How often commands have had to be re-sent lately, and on which lights.

    Exists because the failure this app fights hardest is invisible by nature: the
    Hue bridge returns 200 for a command the mesh then loses, so nothing disagrees
    and the only evidence was a log line. Radio trouble shows up here as a RATE
    rather than as one anecdote — which is what makes 2.4 GHz interference
    diagnosable at all.

    The Zigbee channel rides along deliberately: the usual cause of a rising count
    is a WiFi access point wandering onto it, and correlating the two is the whole
    point. A bridge that can't be read just omits it."""
    from collections import Counter
    from datetime import datetime, timedelta
    import httpx
    events = list(config.get("repair_log") or [])
    now = datetime.now().astimezone()

    def age_h(e):
        try:
            return (now - datetime.fromisoformat(e["at"])).total_seconds() / 3600
        except (ValueError, TypeError, KeyError):
            return None

    aged = [(e, age_h(e)) for e in events]
    aged = [(e, a) for e, a in aged if a is not None and a >= 0]

    by_device, by_day, kinds = {}, Counter(), Counter()
    for e, a in aged:
        kinds[e.get("kind") or "?"] += 1
        if a <= 24 * 7:
            d = by_device.setdefault(e["key"], {"key": e["key"], "label": e.get("label"),
                                                "count": 0, "last_at": e["at"]})
            d["count"] += 1
            if e["at"] > d["last_at"]:
                d["last_at"] = e["at"]
        try:
            # `.astimezone()` FIRST. Events are written in UTC (`_now_iso`) but the
            # axis below is built from LOCAL dates, so bucketing by the event's own
            # date put every repair after 20:00 EDT — when UTC has already rolled
            # over — onto a key one day ahead of anything the axis renders. Those
            # repairs vanished from the chart entirely while still counting toward
            # the 24h/7d totals, which is the worst kind of wrong: the number and
            # the picture disagreed, in the evening, which is when the lights are
            # actually used.
            by_day[datetime.fromisoformat(e["at"]).astimezone().date().isoformat()] += 1
        except (ValueError, TypeError, KeyError):
            pass

    # A dense 14-day series, zeros included — a gap in a sparse list reads as
    # "no data" when it actually means "nothing went wrong that day".
    days = [{"date": (now.date() - timedelta(days=i)).isoformat(),
             "count": by_day.get((now.date() - timedelta(days=i)).isoformat(), 0)}
            for i in range(REPAIR_LOG_DAYS - 1, -1, -1)]

    zigbee = None
    ip, username = config.get("hue_bridge_ip"), config.get("hue_username")
    if ip and username:
        try:
            async with httpx.AsyncClient(timeout=3.0, verify=False) as client:
                r = await client.get(f"http://{ip}/api/{username}/config")
                if r.status_code == 200:
                    zigbee = r.json().get("zigbeechannel")
        except Exception:
            pass      # a diagnostic that fails is not an error worth surfacing

    # Dropouts (v3.68.0), newest first. Minutes are worked out here so the card
    # needn't know that a still-open one runs to "now".
    dropouts = []
    for e in reversed(config.get("hue_dropouts") or []):
        try:
            start = datetime.fromisoformat(e["start"])
            end = datetime.fromisoformat(e["end"]) if e.get("end") else now
        except (ValueError, TypeError, KeyError):
            continue
        if (now - end).days >= REPAIR_LOG_DAYS:
            break
        dropouts.append({**e, "open": not e.get("end"),
                         "minutes": max(0, round((end - start).total_seconds() / 60))})
        if len(dropouts) >= 20:
            break

    return {
        "dropouts": dropouts,
        "last_24h": sum(1 for _, a in aged if a <= 24),
        "last_7d": sum(1 for _, a in aged if a <= 24 * 7),
        "kept": len(aged),
        "window_days": REPAIR_LOG_DAYS,
        "by_kind": dict(kinds),
        "by_device": sorted(by_device.values(), key=lambda d: -d["count"])[:12],
        "by_day": days,
        "recent": list(reversed(events[-12:])),
        "zigbee_channel": zigbee,
    }


@app.get("/api/devices/stale")
async def get_stale_devices():
    """Devices missing long enough to be worth removing, Hue and Govee together.

    Pure config reads — the clocks are maintained elsewhere (`hue_missing_since`
    on an authoritative bridge read, `known_devices.govee[*].last_seen` on each
    scan). That matters: it means a bridge or network that's down right now can
    never manufacture a stale device, because nothing here consults the network."""
    out = []
    room_of = {}
    for room_name, room in (config.get("rooms", {}) or {}).items():
        for lid in room.get("hue_light_ids", []):
            room_of[f"hue:{lid}"] = room_name
        for slug in room.get("govee_devices", []):
            room_of[f"govee:{slug}"] = room_name

    nicknames = config.get("nicknames", {}) or {}
    for lid, since in (config.get("hue_missing_since", {}) or {}).items():
        days = _days_since(since)
        if days is not None and days >= STALE_MISSING_DAYS:
            out.append({"kind": "hue", "key": f"hue:{lid}", "light_id": lid,
                        "name": nicknames.get(f"hue:{lid}") or f"Light {lid}",
                        "room": room_of.get(f"hue:{lid}"), "since": since, "days": days})

    for mac, info in _known_govee().items():
        slug = gv_slug(mac)
        days = _days_since(info.get("last_seen"))
        if days is not None and days >= STALE_MISSING_DAYS:
            out.append({"kind": "govee", "key": f"govee:{slug}", "mac": mac, "slug": slug,
                        "name": nicknames.get(f"govee:{slug}") or info.get("name") or info.get("sku") or slug,
                        "room": room_of.get(f"govee:{slug}"),
                        "since": info.get("last_seen"), "days": days})

    # Kasa (v3.73.0): last_seen is stamped by any answer, at most hourly.
    for slug, info in (((config.get("known_devices") or {}).get("kasa")) or {}).items():
        days = _days_since(info.get("last_seen"))
        if days is not None and days >= STALE_MISSING_DAYS:
            room = next((r for r, rm in (config.get("rooms") or {}).items()
                         if slug in (rm.get("kasa_devices") or [])), None)
            out.append({"kind": "kasa", "key": f"kasa:{slug}", "slug": slug,
                        "name": _kasa_name(slug), "room": room,
                        "since": info.get("last_seen"), "days": days})

    # AiDot (v3.76.0): last_seen is stamped by any answer, at most daily.
    for slug, info in _aidot_known().items():
        days = _days_since(info.get("last_seen"))
        if days is not None and days >= STALE_MISSING_DAYS:
            room = next((r for r, rm in (config.get("rooms") or {}).items()
                         if slug in (rm.get("aidot_devices") or [])), None)
            out.append({"kind": "aidot", "key": f"aidot:{slug}", "slug": slug,
                        "name": _aidot_name(slug), "room": room,
                        "since": info.get("last_seen"), "days": days})

    out.sort(key=lambda d: -d["days"])
    return {"threshold_days": STALE_MISSING_DAYS, "count": len(out), "devices": out}


@app.get("/api/hue/phantoms")
async def get_hue_phantoms():
    """Rooms listing Hue lights the bridge doesn't have. Read-only.

    Returns `ok: false` and prunes NOTHING when the bridge can't be read or
    reports an empty list — a bridge that's briefly down, or has just been
    factory reset, would otherwise look like "every light is a phantom", and
    acting on that would wipe every room in the house."""
    ip, username = config.get("hue_bridge_ip"), config.get("hue_username")
    if not ip or not username:
        return {"ok": False, "reason": "no bridge paired", "phantoms": {}}
    try:
        lights = await get_hue_lights(ip, username)
    except Exception as e:
        return {"ok": False, "reason": f"bridge unreachable ({e})", "phantoms": {}}
    if not lights:
        return {"ok": False, "reason": "bridge reported no lights at all", "phantoms": {}}

    live = {str(l["id"]) for l in lights}
    # This GET has one side effect on purpose: it's the only place with an
    # authoritative bridge read AND the guards above, so it's where the
    # missing-since clock is kept honest. Writes only when something changed.
    if _track_hue_missing(live):
        save_config(config)

    phantoms = _hue_phantoms(live)
    since = config.get("hue_missing_since", {}) or {}
    return {
        "ok": True,
        "live_count": len(live),
        "threshold_days": STALE_MISSING_DAYS,
        "phantoms": {room: [{"light_id": i,
                             "nickname": (config.get("nicknames", {}) or {}).get(f"hue:{i}"),
                             "since": since.get(i),
                             "days": _days_since(since.get(i))}
                            for i in ids]
                     for room, ids in phantoms.items()},
    }


class HuePhantomRemoveRequest(BaseModel):
    light_ids: list[str] = []      # empty = every phantom currently detected
    dry_run: bool = False


@app.post("/api/hue/phantoms/remove")
async def remove_hue_phantoms(req: HuePhantomRemoveRequest):
    """Drop phantom Hue lights from every room, layout, nickname and record.

    Re-verifies against the bridge on every call rather than trusting the ids the
    caller sends: this deletes user data, and the client's list may be seconds
    stale — long enough for a light to have come back."""
    ip, username = config.get("hue_bridge_ip"), config.get("hue_username")
    if not ip or not username:
        raise HTTPException(400, "No Hue bridge paired")
    try:
        lights = await get_hue_lights(ip, username)
    except Exception as e:
        raise HTTPException(503, f"Bridge unreachable, refusing to prune: {e}")
    if not lights:
        raise HTTPException(503, "Bridge reported no lights at all — refusing to prune")

    live = {str(l["id"]) for l in lights}
    detected = {i for ids in _hue_phantoms(live).values() for i in ids}
    targets = sorted(detected & {str(i) for i in req.light_ids}) if req.light_ids else sorted(detected)
    refused = sorted({str(i) for i in req.light_ids} - detected) if req.light_ids else []

    if req.dry_run or not targets:
        return {"success": True, "dry_run": req.dry_run, "removed": [],
                "would_remove": targets, "refused": refused}

    try:
        if CONFIG_PATH.exists():
            import shutil
            shutil.copy2(CONFIG_PATH, CONFIG_PATH.parent / (CONFIG_PATH.name + ".pre-phantom-purge.bak"))
    except Exception:
        log.exception("Could not write pre-purge backup")

    report = {lid: _purge_hue_light(lid) for lid in targets}
    save_config(config)
    publish_event("config")
    log.warning("Pruned %d phantom Hue light(s): %s", len(targets), ", ".join(targets))
    return {"success": True, "removed": targets, "refused": refused, "details": report}


class SceneAddressRequest(BaseModel):
    """{ "2d3acc…": "segments", "1b62ee…": "whole" } — keyed by Govee slug.
    Bulk-shaped on purpose: the Scenes panel offers a "set all" alongside the
    per-device buttons, and both should be one request."""
    modes: dict[str, str]


@app.post("/api/govee/scene-address")
async def set_scene_address(req: SceneAddressRequest):
    """Set whether room scenes paint each Govee device per segment or as one
    color. Read by the browser AND the scheduler — see gv_scene_address."""
    store = config.setdefault("govee_scene_address", {})
    bad = [k for k, v in req.modes.items() if v not in ("segments", "whole")]
    if bad:
        raise HTTPException(400, f"mode must be 'segments' or 'whole' (bad: {bad})")
    store.update(req.modes)
    save_config(config)
    publish_event("config")     # other sessions' Scenes panels resync
    return {"success": True, "govee_scene_address": store}


class ColorCalibrationRequest(BaseModel):
    slug: str        # govee slug, e.g. "2d3acc323233095a"
    enabled: bool


@app.get("/api/govee/color-calibration")
async def get_color_calibration():
    """Which Govee lights are color-calibrated (v3.69.0): some colors are brighter
    than others on them, so those are sent toned down to match the Hue lights."""
    return {"lights": sorted(k for k, v in (config.get("govee_color_calibrated") or {}).items() if v)}


@app.post("/api/govee/color-calibration")
async def set_color_calibration(req: ColorCalibrationRequest):
    """Turn color calibration on or off for one Govee light. Takes effect on the next
    color it's sent; what it's showing now isn't re-sent."""
    s = gv_slug(req.slug)
    store = config.setdefault("govee_color_calibrated", {})
    if req.enabled:
        store[s] = True
    else:
        store.pop(s, None)
    save_config(config)
    log.info("Color calibration %s for %s", "on" if req.enabled else "off",
             (config.get("nicknames", {}) or {}).get(gv_key(s)) or s)
    return await get_color_calibration()


@app.post("/api/govee/segment-mode")
async def set_govee_segment_mode(req: GoveeSegmentModeRequest):
    """Toggle per-segment mode for a Govee device in a room.

    NOTE: this is the LIGHTNING scene's per-device switch, not the color tool's.
    Room scenes and the scheduler use `govee_scene_address` (v3.18.0)."""
    slug = gv_slug_for_ip(req.ip, req.mac)
    if "govee_segment_mode" not in config:
        config["govee_segment_mode"] = {}
    config["govee_segment_mode"][slug] = req.enabled

    # If enabling, try to look up segment count from SKU table if not already stored.
    if req.enabled and slug not in config.get("govee_segment_counts", {}):
        # Try to find the SKU for this IP from discovered devices.
        # The caller should supply the count separately, but we can try the SKU table.
        pass  # Count must be set via /api/govee/segment-count

    save_config(config)
    publish_event("config")
    return {"success": True, "segment_mode": req.enabled}


class GoveeSegmentCountRequest(BaseModel):
    ip: str
    mac: Optional[str] = None  # identity for the config key (falls back to IP)
    count: int

@app.post("/api/govee/segment-count")
async def set_govee_segment_count(req: GoveeSegmentCountRequest):
    """Manually set a Govee device's real segment (panel) count. Govee's own API
    doesn't report this reliably — a Glide Hexa returns the product line's max
    regardless of how many hexagons are physically attached — so this is the
    trustworthy source. Every count consumer prefers it over the SKU-table default."""
    if "govee_segment_counts" not in config:
        config["govee_segment_counts"] = {}
    config["govee_segment_counts"][gv_slug_for_ip(req.ip, req.mac)] = max(1, min(60, req.count))
    save_config(config)
    publish_event("config")
    return {"success": True}


@app.get("/api/govee/segment-info")
async def get_segment_info():
    """Get segment info for all known SKUs and configured devices."""
    return {
        "sku_table": GOVEE_SEGMENT_INFO,
        "configured_counts": config.get("govee_segment_counts", {}),
        "segment_mode": config.get("govee_segment_mode", {}),
    }


class GoveeSegmentControlRequest(BaseModel):
    ip: str
    sku: str
    device_mac: str
    segment_idx: int
    r: Optional[int] = None
    g: Optional[int] = None
    b: Optional[int] = None
    brightness: Optional[int] = None
    color_temp_kelvin: Optional[int] = None  # white scenes: if the device has an
                                             # ct_rgb calibration, this is converted
                                             # to a calibrated RGB for the segment.


@app.post("/api/govee/segment-control")
async def control_govee_segment(req: GoveeSegmentControlRequest):
    """Control a single segment on a Govee device. Routes by protocol:
    cloud_v2 → V2 Platform API per-segment. razer → patch the segment in
    server-side state and re-send the full bulk packet (the razer protocol
    only accepts all segments at once)."""
    seg_info = GOVEE_SEGMENT_INFO.get(req.sku)
    if not seg_info:
        raise HTTPException(400, f"Unknown SKU {req.sku}")
    proto = seg_info.get("protocol")

    # White scenes send a per-segment CT. If this device has an RGB-space white
    # calibration, render that segment as the calibrated warm RGB instead.
    if req.color_temp_kelvin is not None:
        rgb = ct_rgb_color(req.ip, req.color_temp_kelvin)
        if rgb is not None:
            req.r, req.g, req.b = rgb

    if proto == "razer":
        if req.r is None or req.g is None or req.b is None:
            raise HTTPException(400, "razer segment-control needs r,g,b")
        count = seg_info.get("count") or 0
        if count <= 0:
            raise HTTPException(400, f"razer SKU {req.sku} has no known segment count")
        if not (0 <= req.segment_idx < count):
            raise HTTPException(400, f"segment_idx out of range (0..{count-1})")
        existing = segment_state.get(req.ip)
        current_colors = list(existing["colors"].values()) if existing else []
        # Build full list at full brightness from current state, then patch.
        ordered = []
        for i in range(count):
            c = (existing["colors"].get(i) if existing else None) or (0, 0, 0)
            ordered.append(c)
        ordered[req.segment_idx] = (
            max(0, min(255, req.r)), max(0, min(255, req.g)), max(0, min(255, req.b))
        )
        brightness = existing["brightness"] if existing else 100
        scaled = _scale_colors(ordered, brightness)
        await govee_razer_enable(req.ip)
        await govee_razer_set_segments(req.ip, scaled)
        await razer_keeper.apply(req.ip, req.sku, scaled)
        segment_state.set_bulk(req.ip, ordered, brightness)
        persist_segments()
        return {"results": {"color": True}, "protocol": "razer"}

    if proto != "cloud_v2":
        raise HTTPException(400, f"SKU {req.sku} does not support per-segment control")

    api_key = config.get("govee_api_key")
    if not api_key:
        raise HTTPException(400, "No Govee API key configured")

    results = {}
    if req.r is not None and req.g is not None and req.b is not None:
        results["color"] = await govee_v2_segment_color(
            api_key, req.sku, req.device_mac, req.segment_idx, req.r, req.g, req.b
        )
        segment_state.set_one(req.ip, req.segment_idx, req.r, req.g, req.b)
        persist_segments()
    if req.brightness is not None:
        # Rate limit: wait before second call
        if results:
            await asyncio.sleep(1.0)
        results["brightness"] = await govee_v2_segment_brightness(
            api_key, req.sku, req.device_mac, req.segment_idx, req.brightness
        )
    return {"results": results, "protocol": "cloud_v2"}


class GoveeSegmentsMultiRequest(BaseModel):
    ip: str
    sku: str
    device_mac: str
    segments: list  # segment indices that share this one color
    r: Optional[int] = None
    g: Optional[int] = None
    b: Optional[int] = None
    color_temp_kelvin: Optional[int] = None  # white scenes: resolved via ct_rgb


@app.post("/api/govee/segments-multi")
async def control_govee_segments_multi(req: GoveeSegmentsMultiRequest):
    """Set a whole group of cloud_v2 segments to one color in a single V2 call.
    Scene applies share colors across many segments; one call per color (instead
    of one per segment, plus a separate brightness call) keeps us under the rate
    limit so segments stop getting dropped. Brightness is handled whole-device."""
    seg_info = GOVEE_SEGMENT_INFO.get(req.sku)
    if not seg_info:
        raise HTTPException(400, f"Unknown SKU {req.sku}")
    if seg_info.get("protocol") != "cloud_v2":
        raise HTTPException(400, f"SKU {req.sku} is not a cloud_v2 segment device")
    api_key = config.get("govee_api_key")
    if not api_key:
        raise HTTPException(400, "No Govee API key configured")

    # Resolve the color: white scenes send a Kelvin → calibrated RGB (ct_rgb),
    # falling back to the RGB approximation the client also sent.
    rgb = None
    if req.color_temp_kelvin is not None:
        rgb = ct_rgb_color(req.ip, req.color_temp_kelvin)
    if rgb is None and req.r is not None and req.g is not None and req.b is not None:
        rgb = (req.r, req.g, req.b)
    if rgb is None and req.color_temp_kelvin is not None:
        rgb = kelvin_to_rgb(req.color_temp_kelvin)
    if rgb is None:
        raise HTTPException(400, "segments-multi needs r,g,b or color_temp_kelvin")

    count = seg_info.get("count") or 0
    segs = [int(s) for s in req.segments if isinstance(s, int) and 0 <= s < count]
    if not segs:
        raise HTTPException(400, "no valid segment indices")

    ok = await govee_v2_segments_color(api_key, req.sku, req.device_mac, segs, *rgb)
    for idx in segs:
        segment_state.set_one(req.ip, idx, rgb[0], rgb[1], rgb[2], kelvin=req.color_temp_kelvin)
    persist_segments()
    return {"success": ok, "segments": len(segs), "protocol": "cloud_v2"}


# ─── Razer-protocol bulk segment apply (LAN) ────────────────────────────────
# H6061 ("Glide Hexa") and other razer-protocol Govee devices can't take
# per-segment commands — the wire protocol carries the full N-segment color
# array in a single packet. This endpoint takes one bulk request, enables
# razer mode (required after any V1 whole-device command), and sends the
# packed colors. Cloud V2 devices keep using /api/govee/segment-control.

class GoveeSegmentsBulkRequest(BaseModel):
    ip: str
    sku: str
    colors: list[list[int]]  # [[r,g,b], ...] at full brightness (100%), one per segment
    brightness: Optional[int] = 100  # device-level multiplier 0..100


def _scale_colors(colors: list[tuple[int, int, int]], brightness: int,
                  gamma: float = 2.2) -> list[tuple[int, int, int]]:
    # Razer carries no brightness channel, so we fold brightness into RGB.
    # A linear multiply crushes low percentages to near-black (the hexa would
    # vanish at ~7%), unlike Hue/Govee firmware dimming which is perceptual.
    # Lift via gamma so the slider tracks perceived brightness: a 7% setting
    # maps to ~29% luminance at gamma 2.2.
    pct = max(0, min(100, brightness)) / 100.0
    f = pct ** (1.0 / gamma)
    return [(round(c[0] * f), round(c[1] * f), round(c[2] * f)) for c in colors]


@app.post("/api/govee/segments-bulk")
async def control_govee_segments_bulk(req: GoveeSegmentsBulkRequest):
    seg_info = GOVEE_SEGMENT_INFO.get(req.sku)
    if not seg_info or seg_info.get("protocol") != "razer":
        raise HTTPException(400, f"SKU {req.sku} is not a razer-protocol segmented device")
    expected = seg_info.get("count")
    if expected and len(req.colors) != expected:
        raise HTTPException(400, f"Expected {expected} segments, got {len(req.colors)}")
    colors_tuples = [(max(0, min(255, c[0])), max(0, min(255, c[1])), max(0, min(255, c[2])))
                     for c in req.colors]
    brightness = max(0, min(100, req.brightness if req.brightness is not None else 100))
    scaled = _scale_colors(colors_tuples, brightness)
    await govee_razer_enable(req.ip)
    await govee_razer_set_segments(req.ip, scaled)
    # Keep the SCALED state alive — razer mode auto-disables after ~60s of
    # no LED data, so we re-send the same packet every 45s until the user
    # issues a whole-device command or starts a scene.
    await razer_keeper.apply(req.ip, req.sku, scaled)
    # Store unscaled colors + brightness separately so a later brightness
    # change can re-scale without losing the per-segment palette.
    segment_state.set_bulk(req.ip, colors_tuples, brightness)
    persist_segments()
    return {"success": True}


# ─── Backend-driven room scene apply ────────────────────────────────────────
# The frontend posts a fully-resolved scene once; the backend owns all the
# timing (fast whole-device base color, a short hold, then staggered Govee
# whole-device LAN commands and cloud_v2 segment-group calls under the V2 rate
# limit) in a background task. So the user can close the browser right after
# pressing Apply — the lights keep filling in server-side. Progress and
# cancellation flow over the SSE bus (type "scene_apply"); the per-call device
# events are suppressed during the run so other sessions don't refetch on every
# step — one "config" refresh is emitted at the end.

SCENE_SEG_STAGGER_S = 1.8     # between cloud_v2 segment-group calls (V2 rate limit)
SCENE_GOVEE_STAGGER_S = 0.15  # between Govee whole-device LAN commands
SCENE_HOLD_S = 2.0            # let the base color settle before segments fill in


class SceneHueTarget(BaseModel):
    light_id: str
    on: bool = True
    r: Optional[int] = None
    g: Optional[int] = None
    b: Optional[int] = None
    color_temp: Optional[int] = None   # mireds
    brightness: Optional[int] = None   # 1..254
    label: Optional[str] = None


class SceneGoveeWhole(BaseModel):
    ip: str
    mac: Optional[str] = None          # stable identity; lets a scheduled snapshot
                                       # re-resolve the DHCP IP at fire time.
    on: bool = True
    r: Optional[int] = None
    g: Optional[int] = None
    b: Optional[int] = None
    color_temp_kelvin: Optional[int] = None
    brightness: Optional[int] = None   # 0..100
    label: Optional[str] = None


class SceneAidot(BaseModel):
    """One AiDot light in a scene (v3.77.0): a color or a white, at a level in
    the app's 1–100 (the Pi scales it by the light's calibrated brightness)."""
    slug: str
    on: bool = True
    r: Optional[int] = None
    g: Optional[int] = None
    b: Optional[int] = None
    color_temp_kelvin: Optional[int] = None
    brightness: Optional[int] = None
    label: Optional[str] = None


class SceneBaseSeed(BaseModel):
    ip: str
    mac: Optional[str] = None          # stable identity (see SceneGoveeWhole.mac)
    r: Optional[int] = None
    g: Optional[int] = None
    b: Optional[int] = None
    color_temp_kelvin: Optional[int] = None
    brightness: Optional[int] = None


class SceneRazer(BaseModel):
    ip: str
    mac: Optional[str] = None          # stable identity (see SceneGoveeWhole.mac)
    sku: str
    colors: list[list[int]]            # full-brightness RGB per segment
    brightness: Optional[int] = 100
    label: Optional[str] = None


class SceneCloudGroup(BaseModel):
    segments: list[int]
    r: Optional[int] = None
    g: Optional[int] = None
    b: Optional[int] = None
    color_temp_kelvin: Optional[int] = None


class SceneCloudDevice(BaseModel):
    ip: str
    sku: str
    device_mac: str
    unit: str = "segment"              # "segment" or "panel", for the label
    label: Optional[str] = None
    groups: list[SceneCloudGroup] = []


class SceneApplyRequest(BaseModel):
    room: str
    brightness: int = 100
    base_seeds: list[SceneBaseSeed] = []
    hue: list[SceneHueTarget] = []
    govee_whole: list[SceneGoveeWhole] = []
    razer: list[SceneRazer] = []
    cloud: list[SceneCloudDevice] = []
    # AiDot lights (v3.77.0). None = a plan made before AiDot lights were in
    # scenes (a saved scene schedule): the Pi then picks their color from the
    # plan itself (_aidot_scene_look). A list, even empty, is the plan's word.
    aidot: Optional[list[SceneAidot]] = None
    # Human name for the look ("Palette · Sunset", "Chicago Bears"). Only the
    # browser knows it — the scene math lives there — so it rides along with the
    # resolved plan and is stored verbatim for the room header's "Now showing".
    label: Optional[str] = None
    # Set when the scheduler replays a stored snapshot, so the header can say the
    # room was changed by a schedule rather than by someone in the app.
    source: Optional[str] = None
    source_detail: Optional[str] = None
    # Narrows this apply to a slice of the room — currently one device, from the
    # light card's scene panel (v3.34.0). It is the TASK KEY and the SSE channel,
    # so a hexa scene doesn't cancel the room's scene (one task per room would
    # make them fight) and no room UI reports itself as applying. Absent = a
    # whole-room apply, which is every pre-v3.34.0 caller and the scheduler.
    scope: Optional[str] = None
    # The Scenes panel's "Apply & animate" (v3.52.0): a pattern key, or "auto" to
    # take the room's existing pattern (or its layout's default). The show starts
    # only once the apply COMPLETES, on source="current" — so it animates the very
    # scene that just landed, and a canceled apply animates nothing.
    animate: Optional[str] = None
    # "Start animation" (v3.56.0): the room is already showing this look, so
    # apply NOTHING and only start the show. The backend re-checks rather than
    # trusting the button — if the room changed in the meantime this is refused
    # (409) and the panel falls back to offering "Apply & animate".
    animate_only: bool = False


class SceneCancelRequest(BaseModel):
    room: str
    scope: Optional[str] = None


# room name → running apply task. One scene per room; a new apply cancels the
# previous so two rapid Applies don't fight over the same lights.
_scene_tasks: "dict[str, asyncio.Task]" = {}


def _scene_emit(scope: str, room: str, **fields):
    # scene_apply events bypass the per-run publish suppression (by type).
    # `scope` is the CHANNEL (a room name, or a device key for a one-light
    # apply); `room` rides along for context. Clients must filter on scope, or a
    # scene painted on one hexa would put its whole room into "Applying…".
    publish_event("scene_apply", scope=scope, room=room, **fields)


async def _aidot_scene_send(room: str, entries: list) -> None:
    """Send a scene plan's AiDot entries (v3.77.0), one light at a time (each is
    a short TCP round trip). Never raises."""
    sent = False
    for t in entries:
        if t.slug not in _aidot_known():
            continue
        color = (t.r, t.g, t.b) if t.r is not None else None
        try:
            await _aidot_send(t.slug, on=t.on, brightness=t.brightness, color=color,
                              kelvin=None if color else t.color_temp_kelvin,
                              why=f"{room} scene")
            sent = True
        except Exception:
            log.exception("AiDot: scene send to %s failed", t.slug)
    if sent:
        publish_event("aidot")


def _aidot_scene_look(req: SceneApplyRequest) -> dict:
    """What a room's AiDot lights show for a scene or palette (v3.76.4). They have
    no place in the plan the browser resolves, so the Pi picks from the plan: the
    look's color used on the FEWEST lights (ties at random), which adds the most to
    the room. A plan of whites gives its most common white. Brightness is the
    look's level. Nothing usable (an empty plan) → {} (just turn on, as before)."""
    counts: dict = {}

    def add(c):
        try:
            t = tuple(max(0, min(255, int(v))) for v in c)
        except (TypeError, ValueError):
            return
        if len(t) == 3:
            counts[t] = counts.get(t, 0) + 1

    for h in req.hue:
        if h.on and h.r is not None:
            add((h.r, h.g, h.b))
    for g in req.govee_whole:
        if g.on and g.r is not None:
            add((g.r, g.g, g.b))
    for rz in req.razer:
        for c in rz.colors or []:
            add(c)
    for cd in req.cloud:
        for grp in cd.groups:
            if grp.r is not None:
                add((grp.r, grp.g, grp.b))
    # The level the plan's lights are given (the median), else the request's own.
    levels = sorted([round(int(h.brightness) * 100 / 254) for h in req.hue
                     if h.on and h.brightness is not None]
                    + [int(g.brightness) for g in req.govee_whole
                       if g.on and g.brightness is not None]
                    + [int(s.brightness) for s in req.base_seeds
                       if getattr(s, "brightness", None) is not None])
    bri = levels[len(levels) // 2] if levels else int(req.brightness or 100)
    bri = max(1, min(100, bri))
    if counts:
        fewest = min(counts.values())
        return {"color": random.choice([c for c, n in counts.items() if n == fewest]),
                "brightness": bri}
    whites: dict = {}
    for h in req.hue:
        if h.on and h.color_temp:
            k = int(round(1_000_000 / max(153, min(500, int(h.color_temp))) / 50) * 50)
            whites[k] = whites.get(k, 0) + 1
    for g in req.govee_whole:
        if g.on and g.color_temp_kelvin:
            k = int(round(int(g.color_temp_kelvin) / 50) * 50)
            whites[k] = whites.get(k, 0) + 1
    if whites:
        return {"kelvin": max(whites, key=whites.get), "brightness": bri}
    return {}


# Segmented lights whose segments keep a real white while a neighbor gets a color
# (v3.81.0). Each checked by eye, 2026-12-31; add a SKU only after looking.
GOVEE_NATIVE_WHITE_SKUS = {"H7065", "H7066", "H6061", "H70C1", "H61D3"}


def _native_white_plan(req: SceneApplyRequest) -> dict:
    """{ip: kelvin} for each segmented light whose white segments can be REAL white.

    Govee's segment command takes only RGB, so a 2700K segment was an RGB mix, and
    on the spotlights that looks nothing like the light's own 2700K. Its own white
    is only a whole-light command: so set the whole light to the white first, then
    color just the segments that have a color. With two different whites on one
    light, the one on more segments is real and the other stays an RGB mix. A light
    with a white calibration (`ct_rgb`) is matched in RGB on purpose, left alone."""
    seeds = {s.ip for s in req.base_seeds}
    out = {}
    for d in req.cloud:
        if d.sku not in GOVEE_NATIVE_WHITE_SKUS or d.ip not in seeds:
            continue
        n: dict = {}
        for g in d.groups:
            if g.color_temp_kelvin and ct_rgb_color(d.ip, g.color_temp_kelvin) is None:
                n[g.color_temp_kelvin] = n.get(g.color_temp_kelvin, 0) + len(g.segments)
        if n:
            out[d.ip] = max(n, key=n.get)
    return out


async def _confirm_native_white(ip: str, kelvin: int, brightness: Optional[int]) -> bool:
    """The white came by UDP, and no segment command will cover for a lost one."""
    want = correct_kelvin(ip, kelvin)
    for attempt in range(3):
        st = await govee_lan_get_state(ip)
        if st and st.get("on") and abs(int(st.get("color_temp") or 0) - want) <= 50:
            return True
        if attempt < 2:
            await control_govee(GoveeCommandRequest(ip=ip, on=True, color_temp_kelvin=kelvin,
                                                    brightness=brightness))
            await asyncio.sleep(0.6)
    return False


async def _run_scene_apply(req: SceneApplyRequest, resume_current: bool = False):
    room = req.room
    scope = req.scope or req.room
    # The room's excluded lights keep what they're showing (v3.59.0) — filtered
    # HERE, the one place every apply passes through, so "Set here", "Try one
    # now" and zones follow the same rule as the Scenes panel. A schedule sets
    # every light; a one-light (scoped) apply is aimed at that light on purpose.
    if not req.scope and _honors_exclusions(req.source):
        dropped = _filter_plan_excluded(req, _room_excluded(room))
        if dropped:
            log.info("Scene apply %r: %d excluded light(s) left as they are", room, dropped)
    # A whole-room look turns the room on, so its Kasa switches come on too
    # (v3.72.0). A scoped (one-light) apply is not about the room.
    if not req.scope and not getattr(req, "animate_only", False):
        _kasa_room_power_soon(room, True, f"{room} scene")
    # AiDot lights are in the plan since v3.77.0, each with its own color; they
    # go out over their own local connection, beside the Hue and Govee work.
    # A plan from before that (a saved scene schedule, aidot is None) has no
    # word on them, so the Pi gives each one a color from the look itself —
    # the one on the fewest lights — as v3.76.4 did. Excluded lights are left.
    if not getattr(req, "animate_only", False):
        if req.aidot is not None:
            if req.aidot:
                asyncio.create_task(_aidot_scene_send(room, list(req.aidot)))
        elif not req.scope:
            _aidot_room_soon(room, on=True, why=f"{room} scene",
                             **_aidot_scene_look(req),
                             skip=frozenset(_room_excluded(room) if _honors_exclusions(req.source) else ()))
    # Suppress the noisy per-call device events for this task's context; we emit
    # one "config" refresh at the end instead.
    _suppress_publish.set(True)

    has_cloud = any(d.groups for d in req.cloud)
    cloud_group_count = sum(len(d.groups) for d in req.cloud)
    native = _native_white_plan(req)
    # The base seeds are counted in the SAME total now: they no longer run as a
    # separate phase in front of everything else, so a separate counter would make
    # the progress bar jump between two totals.
    apply_total = (len(req.hue) + len(req.govee_whole) + len(req.razer)
                   + cloud_group_count + len(req.base_seeds))
    # Do any whole-device targets collide with a base seed? They shouldn't — a
    # device is either painted per segment (seed + cloud groups) or as one color
    # (govee_whole) — but if a payload ever says both, the two must not race, so
    # that device's whole-command stays behind the seeds where it always was.
    _seed_ips = {s.ip for s in req.base_seeds}
    whole_collides = any(t.ip in _seed_ips for t in req.govee_whole)

    # Wall-clock estimate so the browser can show a countdown.
    cloud_time = (max(0, cloud_group_count - 1) * SCENE_SEG_STAGGER_S + 0.1) if cloud_group_count else 0
    govee_time = (max(0, len(req.govee_whole) - 1) * SCENE_GOVEE_STAGGER_S + 0.2) if req.govee_whole else 0
    base_time = 0.6 if req.base_seeds else 0.0
    hold = SCENE_HOLD_S if has_cloud else 0.0
    # Hue and whole-device Govee start IMMEDIATELY (v3.44.0), so the finish is the
    # longest of the independent paths, not the sum of the phases. Only the segment
    # work sits behind the seeds and the settle hold.
    end_at_ms = int((time.time() + max(base_time + hold + cloud_time,
                                       govee_time if not whole_collides
                                       else base_time + hold + govee_time,
                                       0.05 if req.hue else 0.0)) * 1000)

    done = 0
    prog_lock = asyncio.Lock()

    async def tick(phase: str, total: int, label=None, device=None):
        """`device` names WHICH device this step touched, as a `govee:<slug>` key
        (v3.35.1). A room scene is scoped to the room, so without it the per-light
        surfaces — the light card's header, the Favorites row — can't tell that
        one of THEIR devices is mid-change. That matters most for exactly the
        devices it's slowest for: a segmented globe or rope in a room apply spends
        1.8s per color and looked completely idle the whole time."""
        nonlocal done
        async with prog_lock:
            done += 1
            # end_at rides on every tick, not just the phase-open event: a
            # listener that only matches via `device` never sees that opener, so
            # without this a room apply gives the light's own row a bar with no
            # countdown.
            _scene_emit(scope, room, phase=phase, total=total, done=done,
                        label=label, device=device, active=True, end_at=end_at_ms)

    # The independent fast paths run as their own TASKS (see below), so they are
    # NOT cancelled along with this coroutine — named out here so the finally can
    # stop them (v3.51.1).
    early: list = []
    # The slow paths are created as COROUTINES and only awaited by the gather, so
    # a cancellation before it leaves them un-awaited — harmless, but Python says
    # so at runtime, and a warning nobody can act on is noise in the journal.
    deferred: list = []
    try:
        done = 0
        hue_expect = {}   # filled by do_hue; recorded for later divergence checks
        # Each light's write count right after do_hue's writes. The end-of-apply
        # passes run 10-30s later, after the segment calls; if something newer was
        # sent in that time, the count taken THEN would already include it and the
        # backstop would reverse it. So they all use this one.
        hue_since = {}
        _scene_emit(scope, room, phase="applying", total=apply_total, done=0,
                    active=True, end_at=end_at_ms)

        async def do_seeds():
            """Whole-device base color for the cloud_v2 strips, then the settle hold.

            This used to run as a blocking PHASE in front of everything, which meant
            a room with any segmented device sat visibly dead for ~2.6s before its
            Hue lights moved — even though a Hue bulb owes a Govee strip nothing.
            The seed exists so a strip reads as the scene immediately instead of
            flashing white while the rate-limited segment calls trickle in, and the
            hold exists to let that base color settle. **Only the segment work
            depends on either.**"""
            if not req.base_seeds:
                return

            async def seed(s: SceneBaseSeed):
                try:
                    white = native.get(s.ip)
                    await control_govee(GoveeCommandRequest(
                        ip=s.ip, on=True, color_temp_kelvin=white, brightness=s.brightness)
                        if white else GoveeCommandRequest(
                        ip=s.ip, r=s.r, g=s.g, b=s.b,
                        color_temp_kelvin=s.color_temp_kelvin, brightness=s.brightness))
                except Exception as e:
                    log.warning("scene base seed failed %s: %s", s.ip, e)
                await tick("applying", apply_total, "Setting base color…",
                           device=gv_key_for_ip(s.ip, s.mac))

            await asyncio.gather(*(seed(s) for s in req.base_seeds))
            if has_cloud:
                await asyncio.sleep(hold)
            level = {s.ip: s.brightness for s in req.base_seeds}
            for ip, k in list(native.items()):
                try:
                    ok = await _confirm_native_white(ip, k, level.get(ip))
                except Exception:
                    ok = False
                if not ok:
                    native.pop(ip)     # its whites go out as RGB, as they used to
                    log.warning("Scene: %s didn't confirm its own %sK white; "
                                "sending its white segments as RGB", ip, k)

        async def do_hue():
            sent = {}
            # This loop is staggered by tick(); without the bulk guard each light
            # would register its own read-back as it went, costing a GET every
            # settle window for the length of the apply. One batch at the end.
            _in_bulk_hue.set(True)
            try:
                for t in req.hue:
                    try:
                        res = await control_hue_light(HueLightStateRequest(
                            light_id=t.light_id, on=t.on, r=t.r, g=t.g, b=t.b,
                            color_temp=t.color_temp, brightness=t.brightness))
                        if res.get("success") and res.get("state"):
                            sent[str(t.light_id)] = res["state"]
                    except Exception as e:
                        log.warning("scene hue failed %s: %s", t.light_id, e)
                    await tick("applying", apply_total, t.label)
            finally:
                _in_bulk_hue.set(False)
            hue_since.update({lid: hue_write_seq(lid) for lid in sent})
            schedule_hue_verify(sent, since=hue_since)
            # The color-aware look rides HERE, with the Hue writes it belongs to —
            # NOT at the end of the apply, where it used to wait out every
            # rate-limited segment call before checking bulbs that had finished
            # in under a second. See HUE_COLOR_VERIFY_S.
            schedule_hue_late_verify(
                sent, (req.source_detail or ("a schedule" if req.source == "schedule"
                                             else "an apply")) + " (first color check)",
                delay=HUE_COLOR_VERIFY_S, since=hue_since)
            hue_expect.update(sent)   # kept so a refresh can detect external changes

        async def do_govee_whole():
            for i, t in enumerate(req.govee_whole):
                if i:
                    await asyncio.sleep(SCENE_GOVEE_STAGGER_S)
                try:
                    await control_govee(GoveeCommandRequest(
                        ip=t.ip, on=t.on, r=t.r, g=t.g, b=t.b,
                        color_temp_kelvin=t.color_temp_kelvin, brightness=t.brightness))
                except Exception as e:
                    log.warning("scene govee whole failed %s: %s", t.ip, e)
                await tick("applying", apply_total, t.label,
                           device=gv_key_for_ip(t.ip, t.mac))

        async def do_razer():
            for t in req.razer:
                try:
                    await control_govee_segments_bulk(GoveeSegmentsBulkRequest(
                        ip=t.ip, sku=t.sku, colors=t.colors, brightness=t.brightness))
                except Exception as e:
                    log.warning("scene razer failed %s: %s", t.ip, e)
                await tick("applying", apply_total, t.label,
                           device=gv_key_for_ip(t.ip, t.mac))

        async def do_cloud():
            # Flatten groups across devices: the V2 rate limit is per-account, so
            # space every group call SCENE_SEG_STAGGER_S apart globally.
            first = True
            for d in req.cloud:
                for g in d.groups:
                    n = len(g.segments)
                    unit = d.unit or "segment"
                    label = f"{d.label or d.ip} · {n} {unit}{'' if n == 1 else 's'}"
                    if g.color_temp_kelvin and native.get(d.ip) == g.color_temp_kelvin:
                        # Already the light's own white, from the base (v3.81.0):
                        # any segment command would turn it into an RGB mix.
                        shown = kelvin_to_rgb(g.color_temp_kelvin)
                        for i in g.segments:
                            segment_state.set_one(d.ip, int(i), *shown, kelvin=g.color_temp_kelvin)
                        persist_segments()
                        await tick("applying", apply_total, label,
                                   device=gv_key_for_ip(d.ip, d.device_mac))
                        continue
                    if not first:
                        await asyncio.sleep(SCENE_SEG_STAGGER_S)
                    first = False
                    try:
                        await control_govee_segments_multi(GoveeSegmentsMultiRequest(
                            ip=d.ip, sku=d.sku, device_mac=d.device_mac,
                            segments=g.segments, r=g.r, g=g.g, b=g.b,
                            color_temp_kelvin=g.color_temp_kelvin))
                    except Exception as e:
                        log.warning("scene cloud failed %s: %s", d.ip, e)
                    await tick("applying", apply_total, label,
                              device=gv_key_for_ip(d.ip, d.device_mac))

        # THE ORDERING THAT MATTERS. The three transports are independent — a Hue
        # command is Zigbee, a whole-device Govee command is a LAN datagram, and a
        # segment change is a rate-limited cloud call — and phase 2 already ran all
        # of them concurrently. What did NOT was the seed phase in front of them:
        # everything waited on Govee work that only the segments needed.
        #
        # So the fast, independent paths start NOW, and only razer + cloud wait for
        # the seeds and the hold. For the Living Room that is ~2.6s off the time to
        # first light, and the same 2.6s off the Hue read-back — `schedule_hue_verify`
        # fires from inside do_hue, so verification moves earlier by exactly as much.
        early.append(asyncio.ensure_future(do_hue()))
        if not whole_collides:
            early.append(asyncio.ensure_future(do_govee_whole()))
        deferred.extend([do_razer(), do_cloud()])
        if whole_collides:
            deferred.append(do_govee_whole())

        await do_seeds()
        await asyncio.gather(*early, *deferred)

        # A device-scoped apply records NOTHING (v3.34.0). "Now showing" is a
        # whole-room claim, and one hexa going rainbow doesn't make the room
        # rainbow — stamping the room with this look would overwrite an accurate
        # record with a wrong one, and "Set here" would then replay a plan that
        # only ever touched one light. This matches every other single-device
        # path (picking a color on a light card doesn't touch the room record
        # either); the cost is that the room's strip is now slightly stale,
        # which it already was in that case.
        if req.scope:
            _scene_emit(scope, room, phase="done", total=apply_total,
                        done=apply_total, label="", active=False)
            return
        # Record only on COMPLETION — a canceled apply left the room half-set, so
        # claiming it's "now showing" that look would be a lie.
        record_room_applied(
            room, "scene", req.label or "Scene",
            swatches=_scene_swatches(req),
            source=req.source or "app", source_detail=req.source_detail,
            # `hue_expect` is filled by do_hue with the state actually sent, so a
            # later refresh can tell this scene apart from whatever a Google Home
            # routine replaced it with. `payload` lets "Set here" put it back.
            expect=hue_expect,
            payload=req.model_dump(exclude_none=True),
        )
        # A scene's Hue verify fired inside do_hue, long before this record
        # existed — so it had nothing to reconcile against. Run one more pass now
        # that the expectation is stored, which pins each color to whatever the
        # bridge settled on (and re-checks the lights while it's there).
        schedule_hue_verify(hue_expect, since=hue_since)
        # The fast verify above is blind to a silent mesh drop, so take a second
        # look — for EVERY whole-room apply, not just scheduled ones. A palette
        # applied by hand can lose a light just as easily; that is what happened on
        # 2026-09-03, and the user was standing right there watching it not happen.
        # A manual apply gets the short window; a schedule gets the long one.
        schedule_hue_late_verify(
            hue_expect, req.source_detail or ("a schedule" if req.source == "schedule"
                                              else "an apply"),
            delay=HUE_LATE_VERIFY_S if req.source == "schedule" else HUE_APPLY_VERIFY_S,
            since=hue_since)
        _scene_emit(scope, room, phase="done", total=apply_total, done=apply_total, label="", active=False)
        if req.animate or resume_current:
            # After the verifies, not before: the show's first frame rearranges
            # these same lights, and a verify racing it would "repair" the scene
            # back over the animation.
            await _animate_current(
                room, req.animate, reset_order=not resume_current,
                brightness=None if resume_current else req.brightness)
    except asyncio.CancelledError:
        _scene_emit(scope, room, phase="canceled", active=False, label="")
        raise
    finally:
        # A CANCELLED apply must not leave its own writes running (v3.51.1).
        # Cancellation lands wherever this coroutine is awaiting — most often
        # inside do_seeds, before the gather that would reach them — and do_hue /
        # do_govee_whole are separate tasks, so they carried on writing the very
        # devices the replacing apply was starting on, for about two seconds.
        # v3.48.3's write count already stopped the orphan's delayed Hue checks
        # from reverting the newer scene; this is the writes themselves.
        for t in early:
            if not t.done():
                t.cancel()
        if early:
            await asyncio.gather(*early, return_exceptions=True)
        for c in deferred:
            if asyncio.iscoroutine(c):
                c.close()      # a no-op once the gather has consumed it
        # Re-enable events and emit one refresh so all sessions resync once.
        _suppress_publish.set(False)
        publish_event("config")
        _scene_tasks.pop(scope, None)


@app.post("/api/scenes/room-apply")
async def scene_room_apply(req: SceneApplyRequest):
    """Apply a fully-resolved room scene server-side. Returns immediately; the
    lights fill in via a background task, so the browser can be closed right
    after pressing Apply.

    `scope` narrows it to one device (the light card's scene panel). It keys the
    task, so painting a hexa no longer cancels its ROOM's in-flight scene — one
    task per room would make the two fight over devices that don't overlap."""
    scope = req.scope or req.room
    if req.animate_only:
        if req.scope:
            raise HTTPException(400, "A one-light scene can't start a room's light show")
        state = await _scene_look_state(req)
        if not state["showing"]:
            raise HTTPException(409, {"message": "The room isn't showing this look, so the light show can't start without applying it", **state})
        chosen = await _animate_current(req.room, req.animate or "auto",
                                        brightness=req.brightness)
        return {"started": True, "room": req.room, "scope": scope,
                "animate_only": True, "pattern": chosen}
    # A WHOLE-room apply retires the room's lightshow and storm; a device-scoped
    # one does not, because painting one hexa isn't a statement about the room.
    resume = False
    if not req.scope:
        resume = await _stop_lightshow_for_apply(req.room, "a scene was applied")
        await stop_room_storm(req.room, "a scene was applied", restore=False)
    existing = _scene_tasks.get(scope)
    if existing and not existing.done():
        existing.cancel()
        try:
            await existing
        except BaseException:
            pass
        await asyncio.sleep(LIGHTSHOW_SETTLE_S)   # see _start_scene_apply
    task = asyncio.create_task(_run_scene_apply(req, resume_current=resume))
    _scene_tasks[scope] = task
    return {"started": True, "room": req.room, "scope": scope}


@app.post("/api/scenes/room-apply/cancel")
async def scene_room_apply_cancel(req: SceneCancelRequest):
    scope = req.scope or req.room
    task = _scene_tasks.get(scope)
    if task and not task.done():
        task.cancel()
        return {"canceled": True, "room": req.room, "scope": scope}
    return {"canceled": False, "room": req.room, "scope": scope}


class GoveeSegmentsBrightnessRequest(BaseModel):
    ip: str
    sku: str
    brightness: int
    device_mac: Optional[str] = None  # required for cloud_v2 devices


@app.post("/api/govee/segments-brightness")
async def control_govee_segments_brightness(req: GoveeSegmentsBrightnessRequest):
    """Change the device-level brightness of a segmented Govee device
    without losing the per-segment colors. Razer devices get a re-sent
    bulk packet with scaled colors. Cloud_v2 devices receive per-segment
    brightness commands."""
    entry = segment_state.get(req.ip)
    seg_info = GOVEE_SEGMENT_INFO.get(req.sku)
    if not seg_info:
        raise HTTPException(400, f"Unknown SKU {req.sku}")
    brightness = max(0, min(100, req.brightness))
    proto = seg_info.get("protocol")
    # Razer rebuilds its whole packet from the stored colors, so it genuinely
    # can't run without them. cloud_v2 just sends one whole-device LAN brightness
    # and doesn't care — refusing there only means the panel's dimmer is dead
    # until a scene has been applied at least once, for no gain.
    if not entry and proto == "razer":
        raise HTTPException(400, "No segment state for this device")
    count = seg_info.get("count") or (
        max(entry["colors"].keys()) + 1 if entry and entry["colors"] else 0)

    if proto == "razer":
        ordered = []
        for i in range(count):
            c = entry["colors"].get(i) or (0, 0, 0)
            ordered.append(c)
        scaled = _scale_colors(ordered, brightness)
        await govee_razer_enable(req.ip)
        await govee_razer_set_segments(req.ip, scaled)
        await razer_keeper.apply(req.ip, req.sku, scaled)
    elif proto == "cloud_v2":
        # Dimming the whole device via per-segment v2 brightness means one
        # rate-limited cloud call per segment (~1.5s each) — a 15-segment
        # slider drag takes ~22s and gets throttled, so the light appears not
        # to respond. A single whole-device LAN brightness command dims the
        # entire device instantly over UDP; the persistent segmentedColorRgb
        # segment colors are device state and survive the brightness change.
        await govee_lan_brightness(req.ip, brightness)
    else:
        raise HTTPException(400, f"SKU {req.sku} does not support segmented control")

    segment_state.set_brightness(req.ip, brightness)
    persist_segments()
    return {"success": True, "brightness": brightness}


@app.get("/api/govee/segment-state")
async def get_segment_state():
    """Return the last-known per-segment colors + brightness for every Govee
    device the server has set segments on, in the render-ready shape the UI uses:
    { ip: { colors: { idx: {r,g,b} }, brightness } } (devices with no colors are
    omitted). The frontend no longer reshapes this itself."""
    out = {}
    for ip, entry in segment_state.snapshot().items():
        colors = {}
        for k, v in (entry.get("colors") or {}).items():
            if isinstance(v, (list, tuple)) and len(v) == 3:
                colors[int(k)] = {"r": v[0], "g": v[1], "b": v[2]}
        if colors:
            out[ip] = {"colors": colors, "brightness": entry.get("brightness", 100)}
    return {"state": out}


# ─── Room color-tool state (display-only) ──────────────────────────────────────
# The room color tool's selection (mode, palette, brightness, etc.) lives only
# in the browser. Persisting the last-applied selection per room lets a second
# device pre-select the same palette/mode on open — display-only, never replays
# any light command.

class RoomColorStateRequest(BaseModel):
    room_name: str
    mode: Optional[str] = None
    color_space: Optional[str] = None
    palette_colors: Optional[list] = None
    palette_source: Optional[list] = None   # the untrimmed palette (v3.51.6)
    base_color: Optional[dict] = None
    brightness: Optional[int] = None
    direction: Optional[str] = None
    address_segments: Optional[str] = None
    shuffle_seed: Optional[int] = None
    target_vendor: Optional[str] = None
    selected_team: Optional[str] = None
    selected_ncaa: Optional[str] = None
    selected_flag: Optional[str] = None
    # Colors left out of a Teams/NCAA/Flags scene (v3.48.0):
    # {kind: {name, idx: [indices into the preset's colors]}}. Keyed by the name
    # it was made against, so it can't leak onto a different team or flag.
    preset_excluded: Optional[dict] = None
    # Per-mode settings so every scene mode (not just palette) rehydrates.
    custom_colors: Optional[list] = None
    custom_shade_mode: Optional[str] = None
    beacon_source_key: Optional[str] = None
    max_kelvin: Optional[int] = None
    ct_preset: Optional[int] = None


@app.post("/api/room-color-state")
async def set_room_color_state(req: RoomColorStateRequest):
    store = config.setdefault("room_color_state", {})
    entry = {k: v for k, v in req.model_dump().items()
             if k != "room_name" and v is not None}
    entry["updated_at"] = _now_iso()
    store[req.room_name] = entry
    schedule_save()
    publish_event("room-color", room=req.room_name)
    return {"success": True}


# ─── "Now showing": what each room was last set to ──────────────────────────
# room_color_state stores the Scenes panel's *recipe* so its controls rehydrate.
# It is only written when someone presses Apply in that panel — so it says nothing
# about a schedule that fired overnight, a white shortcut, or the room being turned
# off, and a second session reading it can be badly out of date. This records the
# resolved RESULT instead, from EVERY whole-room path, so the room header can
# answer "what is this room set to, when, and who did it" without opening anything.
ROOM_SWATCH_LIMIT = 10   # enough to read a palette at a glance; a strip, not a list


def _dedupe_swatches(colors: list) -> list:
    """Distinct RGB triples in first-seen order, capped. Order is preserved because
    a palette reads as a sequence — sorting it would destroy the look's identity."""
    out, seen = [], set()
    for c in colors:
        if not c or len(c) != 3:
            continue
        try:
            t = (max(0, min(255, int(c[0]))), max(0, min(255, int(c[1]))), max(0, min(255, int(c[2]))))
        except (TypeError, ValueError):
            continue
        if t in seen:
            continue
        seen.add(t)
        out.append(list(t))
        if len(out) >= ROOM_SWATCH_LIMIT:
            break
    return out


def _scene_swatches(req: "SceneApplyRequest") -> list:
    """Pull the representative colors out of an already-resolved apply payload.

    The scene math lives in the browser, but the payload it sends is fully
    resolved — so the swatches are derivable here and don't need to be sent
    separately (or recomputed, which the backend can't do)."""
    colors = []
    for h in req.hue:
        if h.r is not None:
            colors.append([h.r, h.g, h.b])
    for g in req.govee_whole:
        if g.r is not None:
            colors.append([g.r, g.g, g.b])
    for rz in req.razer:
        colors.extend(rz.colors or [])
    for cd in req.cloud:
        for grp in cd.groups:
            if grp.r is not None:
                colors.append([grp.r, grp.g, grp.b])
    for a in getattr(req, "aidot", None) or []:          # v3.77.0
        if a.r is not None:
            colors.append([a.r, a.g, a.b])
    return _dedupe_swatches(colors)


# Fields of a scene plan that say nothing about what the lights SHOW: names,
# who asked, what to do afterwards, and the DHCP address (identity is the mac).
_LOOK_IGNORED_KEYS = {"label", "source", "source_detail", "animate", "animate_only",
                      "scope", "room", "ip"}


def _look_canonical(v):
    if isinstance(v, dict):
        return {k: _look_canonical(x) for k, x in v.items()
                if k not in _LOOK_IGNORED_KEYS and x is not None}
    if isinstance(v, list):
        items = [_look_canonical(x) for x in v]
        # Lists of TARGETS are sets; a list of numbers (a razer color, segment
        # indices) is data whose order is the look.
        if items and all(isinstance(x, dict) for x in items):
            items.sort(key=lambda x: json.dumps(x, sort_keys=True))
        return items
    return v


def _look_fingerprint(payload: Optional[dict]) -> Optional[str]:
    """One string that is equal for two scene plans exactly when they put the same
    colors and brightness on the same lights (v3.56.0).

    It is how the backend answers "is this room already showing the look in the
    Scenes panel's preview?" — the question that decides whether an animation can
    simply START, or has to apply the look first. The preview is deterministic
    (seeded), so the same settings produce the same plan and the same print."""
    if not payload:
        return None
    import hashlib
    blob = json.dumps(_look_canonical(payload), sort_keys=True, separators=(",", ":"))
    return hashlib.sha1(blob.encode()).hexdigest()


def record_room_applied(room: str, kind: str, label: str,
                        swatches: Optional[list] = None,
                        kelvin: Optional[int] = None,
                        source: str = "app",
                        source_detail: Optional[str] = None,
                        expect: Optional[dict] = None,
                        payload: Optional[dict] = None,
                        on: Optional[bool] = None,
                        look_fp: Optional[str] = None):
    """Record what `room` was just set to. Best-effort display metadata — it must
    never break a light command, so callers don't need to guard it.

    `expect` is the per-light state AS SENT ({light_id: state_dict}) — the same
    dict `_hue_verify_repair` builds. Keeping it is what lets a later refresh
    prove the room has since been changed by something that isn't LightEmUp
    (the Hue app, the Govee app, a Google Home routine). See `_room_status`.

    `payload` is the resolved scene plan, kept so the look can be replayed by
    `POST /api/rooms/reapply` when it HAS drifted — same snapshot mechanism a
    scheduled scene uses."""
    try:
        entry = {
            "kind": kind,               # scene | white | color | power | lightning
            "label": label,
            "at": _now_iso(),
            "source": source,           # "app" | "schedule" | "zone"
        }
        if swatches:
            entry["swatches"] = swatches[:ROOM_SWATCH_LIMIT]
        if kelvin is not None:
            entry["kelvin"] = int(kelvin)
        if source_detail:
            entry["source_detail"] = source_detail
        if expect:
            entry["expect_hue"] = {str(k): v for k, v in expect.items()}
        if payload:
            entry["payload"] = payload
            entry["look_fp"] = _look_fingerprint(payload)
        if look_fp:
            # A show animating this look carries the look's print forward, so
            # "is the room showing it?" still answers yes while it moves.
            entry["look_fp"] = look_fp
        if on is not None:
            entry["on"] = bool(on)    # a power record's state, for "Set here" (v3.51.5)
        # A LOOK applied while some lights were excluded doesn't describe the
        # whole room (v3.59.0); the header says "· 3 excluded". Schedules set
        # everything, and power was never filtered, so neither is marked.
        if kind in ("scene", "white", "color") and _honors_exclusions(source):
            room_keys = _room_light_keys(room)
            n = len(_room_excluded(room) & room_keys)
            if n:
                entry["excluded"] = n
        config.setdefault("room_last_applied", {})[room] = entry
        schedule_save()
        # Publish UNSOURCED (source=None overrides the ContextVar via **fields) so
        # the session that caused this refreshes too — clients ignore their own
        # echoes, and the actor is exactly who most wants to see the new strip.
        # Also lift _suppress_publish for this one event: a scene apply sets it for
        # the whole run, which would otherwise swallow the very record that says
        # the scene finished.
        token = _suppress_publish.set(False)
        try:
            publish_event("room-applied", room=room, source=None)
        finally:
            _suppress_publish.reset(token)
    except Exception:
        log.exception("Could not record last-applied look for %r", room)


# ─── Has something else changed this room since we set it? ──────────────────
# LightEmUp is not the only thing driving these lights — the Hue app, the Govee
# app and Google Home routines all touch them (and must: Govee's own engine is
# the only way to run fast animations, which the rate-limited cloud API can't).
# So "what we last set" is NOT the same as "what the room is showing", and the
# strip used to claim the latter while only knowing the former.
#
# THE RULE: this check can PROVE divergence but can never PROVE agreement, so it
# only ever downgrades a claim — it never certifies one. Three verdicts, and
# "unknown" is never dressed up as either of the others.
#
# Comparing color was previously rejected outright (see `_hue_verify_repair`),
# but that was for REPAIR, where a false positive re-sends forever. Here a false
# positive only mislabels a strip, so a TOLERANT comparison is worth it — and it
# has to be, because mode alone (xy vs ct) can't tell your palette from someone
# else's color scene.
HUE_XY_TOLERANCE = 0.06    # gamut clamping shifts xy slightly; a different scene shifts it a lot
HUE_CT_TOLERANCE = 25      # mireds


def _hue_state_matches(sent: dict, cur: dict) -> Optional[bool]:
    """True = still what we set, False = definitely changed, None = can't tell."""
    if not cur or not cur.get("reachable", True):
        return None                       # unreachable: no information either way
    want_on = sent.get("on")
    if want_on is not None and bool(cur.get("on")) != bool(want_on):
        return False
    if want_on is False:
        return True                       # asked off and it's off — nothing else matters
    want_bri = sent.get("bri")
    if want_bri is not None and cur.get("brightness") is not None:
        if abs(int(cur["brightness"]) - int(want_bri)) > HUE_VERIFY_BRI_TOLERANCE:
            return False                  # e.g. a routine forced 100%
    mode = cur.get("color_mode")
    if "xy" in sent:
        if mode == "ct":
            return False                  # our color scene replaced by a white — the common case
        cxy = cur.get("xy")
        if mode == "xy" and isinstance(cxy, (list, tuple)) and len(cxy) == 2:
            dx, dy = abs(cxy[0] - sent["xy"][0]), abs(cxy[1] - sent["xy"][1])
            if max(dx, dy) > HUE_XY_TOLERANCE:
                return False              # still color, but a DIFFERENT color
            return True
        return None                       # hs mode or no xy reported — can't judge
    if "ct" in sent:
        if mode == "xy":
            return False
        cct = cur.get("color_temp")
        if cct is not None:
            return abs(int(cct) - int(sent["ct"])) <= HUE_CT_TOLERANCE
        return None
    return True if want_bri is not None else None


async def _room_status(room_name: str, lights_by_id: dict) -> dict:
    """Verdict for one room: match | diverged | unknown (+ how many lights agreed)."""
    entry = (config.get("room_last_applied", {}) or {}).get(room_name)
    if not entry:
        return {"state": "none"}
    expect = entry.get("expect_hue") or {}
    # Govee devices the power verify PROVED didn't take the command (v3.31.0).
    # No network cost here: the verify already read them back and left its
    # findings on the record. This is the only claim we make about Govee, and we
    # can stand behind it — unlike color, on/off is reported reliably.
    gov_failed = entry.get("govee_failed") or []
    if not expect and not gov_failed:
        # Nothing recorded to compare against (a pre-v3.16.0 record, or a look we
        # can't verify such as a Govee-only room). Stay quiet rather than guess.
        return {"state": "unknown", "checked": 0}

    matched = changed = unknown = 0
    changed_names = []
    # Lights a lightshow has moved since this look was set (v3.56.0). They differ
    # from the record because WE changed them, so they are not evidence of
    # anything else touching the room.
    animated = set(entry.get("animated") or [])
    # A light moved to another room since (v3.67.2) says nothing about THIS room:
    # judging it here reported "Driveway changed" for a Living Room look.
    members = {str(i) for i in ((config.get("rooms", {}) or {}).get(room_name) or {})
               .get("hue_light_ids", [])}
    for light_id, sent in expect.items():
        if f"hue:{light_id}" in animated or str(light_id) not in members:
            continue
        verdict = _hue_state_matches(sent, lights_by_id.get(str(light_id)))
        if verdict is True:
            matched += 1
        elif verdict is False:
            changed += 1
            nm = (lights_by_id.get(str(light_id)) or {}).get("name")
            if nm and len(changed_names) < 4:
                changed_names.append(nm)
        else:
            unknown += 1

    hue_changed = changed
    changed += len(gov_failed)
    for nm in gov_failed:
        if len(changed_names) < 4:
            changed_names.append(nm)

    if changed:
        out = {"state": "diverged", "changed": changed, "matched": matched,
               "unknown": unknown, "changed_names": changed_names,
               "can_reapply": bool(entry.get("payload") or entry.get("kind") in
                                   ("white", "color", "power"))}
        if gov_failed and not hue_changed:
            # Nothing *changed* this room — the command never landed on it. A
            # different problem with a different remedy (send it again, don't go
            # hunting for the app that overrode you), so it says so.
            out["reason"] = "not_applied"
        return out
    if matched:
        return {"state": "match", "matched": matched, "unknown": unknown}
    return {"state": "unknown", "checked": len(expect)}


@app.get("/api/rooms/status")
async def rooms_status():
    """Per-room: does the room still look like what LightEmUp last set?

    One bridge read serves every room, and this endpoint touches NO Govee device
    — devStatus is a blocking sequential read, so polling every device here would
    cost tens of seconds per page load.

    Govee color is still never judged: LAN devStatus reports it unreliably, and
    a running Govee-app animation isn't a static state at all, so verifying it
    would manufacture exactly the false confidence this endpoint exists to avoid.
    Govee POWER is different — `onOff` is reported reliably — but it's judged from
    what the power verify already proved (`govee_failed` on the room record), not
    by asking again now. See `_govee_verify_repair`."""
    lights_by_id = await _hue_states_by_id()
    out = {}
    for room_name in config.get("rooms", {}):
        out[room_name] = await _room_status(room_name, lights_by_id)
    return {"rooms": out}


async def _hue_states_by_id(quiet: bool = False) -> dict:
    """{light id: state + name} from ONE bridge read; empty if it can't be read.
    `quiet` is for the once-a-minute dropout check, which would otherwise log a
    traceback every minute the bridge is down."""
    ip = config.get("hue_bridge_ip")
    username = config.get("hue_username")
    lights_by_id = {}
    if ip and username:
        try:
            for l in await get_hue_lights(ip, username):
                lights_by_id[str(l["id"])] = {**(l.get("state") or {}), "name": l.get("name")}
        except Exception:
            if not quiet:
                log.warning("Room status: could not read the bridge", exc_info=True)
    return lights_by_id


async def _scene_look_state(req: SceneApplyRequest) -> dict:
    """Is `req.room` showing exactly the look `req` describes, right now? (v3.56.0)

    This decides what the Scenes panel's animation button does. If the room is
    showing it, an animation can simply START on it; if not, the look has to be
    applied first — and on a room with segmented lights that apply is a 30-second,
    visibly rate-limited repaint, which is exactly what nobody wants to sit through
    just to make a look they already have move.

    "Showing" means all three:
      - the room's record is this look — a scene, or a show animating one
        (`look_fp` carried forward) — and not a white, a power change or a storm;
      - it is the SAME look: same colors and brightness on the same lights, which
        the fingerprint compares, so a Shuffle since then is a different look;
      - nothing has provably changed it since (`_room_status` not diverged).
    The last can only ever be "not proven otherwise": Govee color can't be read
    back, so a Govee-only room reads as showing on LightEmUp's own record. That is
    the same limit "Now showing" has always had, and `verified` says which case
    this is."""
    entry = (config.get("room_last_applied", {}) or {}).get(req.room) or {}
    base = {"showing": False, "current_label": entry.get("label"),
            "current_kind": entry.get("kind")}
    have = entry.get("look_fp") or _look_fingerprint(entry.get("payload"))
    if entry.get("kind") not in ("scene", "lightshow") or not have:
        return {**base, "reason": "other_look" if entry else "nothing_recorded"}
    # Compare the plan as it would actually be APPLIED: an apply drops the room's
    # excluded lights (v3.59.0), so the stored payload is the filtered one and the
    # panel's full plan must be filtered the same way before fingerprinting.
    probe = req.model_copy(deep=True)
    _filter_plan_excluded(probe, _room_excluded(req.room))
    if have != _look_fingerprint(probe.model_dump(exclude_none=True)):
        return {**base, "reason": "different"}
    status = await _room_status(req.room, await _hue_states_by_id())
    if status.get("state") == "diverged":
        return {**base, "reason": status.get("reason") or "changed_since",
                "changed_names": status.get("changed_names") or []}
    return {**base, "showing": True, "reason": "showing",
            "verified": status.get("state") == "match"}


@app.post("/api/scenes/room-apply/check")
async def scene_room_apply_check(req: SceneApplyRequest):
    """Would applying this plan change anything? The Scenes panel asks whenever
    its preview changes, and offers "Start animation" (no apply) only when the
    answer is no. See `_scene_look_state`."""
    if req.room not in config.get("rooms", {}):
        raise HTTPException(404, f"Room '{req.room}' not found")
    return await _scene_look_state(req)


class RoomReapplyRequest(BaseModel):
    room_name: str


@app.post("/api/rooms/reapply")
async def reapply_room(req: RoomReapplyRequest):
    """Put back the look LightEmUp last set — the "Set here" button that appears
    once the room has provably drifted (usually a Google Home routine forcing a
    plain color temperature)."""
    entry = (config.get("room_last_applied", {}) or {}).get(req.room_name)
    if not entry:
        raise HTTPException(404, f"Nothing recorded for '{req.room_name}'")
    kind = entry.get("kind")

    if kind == "scene":
        payload = _freshen_scene_payload(entry.get("payload") or {})
        if payload is None:
            raise HTTPException(409, "That scene's devices can't be resolved any more")
        sreq = SceneApplyRequest(**payload)
        sreq.label = entry.get("label")
        # Through _start_scene_apply like every other whole-room scene, so it
        # retires a running show or storm first (v3.50.0; this copy of the
        # cancel-and-start dance skipped both).
        await _start_scene_apply(sreq)
        return {"success": True, "kind": kind, "async": True}

    if kind == "white":
        await _apply_room_white(req.room_name, int(entry.get("kelvin") or 2700), 100)
    elif kind == "color":
        sw = (entry.get("swatches") or [[255, 255, 255]])[0]
        await _apply_room_color(req.room_name, sw[0], sw[1], sw[2], 100)
    elif kind == "power":
        # The stored state, not the label (v3.51.5): parsing "off" out of the words
        # breaks the day a label is reworded. Records from before `on` existed fall
        # back to the label.
        on = entry.get("on")
        if on is None:
            on = "off" not in (entry.get("label") or "").lower()
        await _apply_room_power(req.room_name, bool(on))
    else:
        raise HTTPException(400, f"Can't replay a '{kind}' look")
    return {"success": True, "kind": kind}


class RoomAppliedRequest(BaseModel):
    """For a look the frontend still fans out CLIENT-side. Today that is only the
    "Unassigned" pseudo-room's white shortcuts, which isn't a backend room; real
    rooms go through /api/rooms/white, which records itself (v3.43.0)."""
    room_name: str
    kind: str
    label: str
    swatches: Optional[list] = None
    kelvin: Optional[int] = None


@app.post("/api/rooms/last-applied")
async def set_room_last_applied(req: RoomAppliedRequest):
    record_room_applied(req.room_name, req.kind, req.label,
                        swatches=_dedupe_swatches(req.swatches or []),
                        kelvin=req.kelvin)
    return {"success": True}


class CTCalibrationRequest(BaseModel):
    device_key: str  # "govee:<ip>"
    points: list  # [{ in: requestedK, out: correctedK }, ...]; [] clears calibration


@app.post("/api/calibration/ct")
async def set_ct_calibration(req: CTCalibrationRequest):
    store = config.setdefault("ct_correction", {})
    pts = [p for p in (req.points or []) if p.get("in") and p.get("out")]
    if pts:
        store[req.device_key] = sorted(pts, key=lambda p: p["in"])
    else:
        store.pop(req.device_key, None)
    schedule_save()
    publish_event("config")
    return {"success": True, "ct_correction": store}


@app.post("/api/calibration/ct-rgb")
async def set_ct_rgb_calibration(req: CTCalibrationRequest):
    """RGB-space white calibration: same {in,out} shape as /calibration/ct, but
    out is an effective warm Kelvin we send as kelvin_to_rgb() RGB. Setting an
    ct_rgb entry takes precedence over ct_correction for that device."""
    store = config.setdefault("ct_rgb", {})
    pts = [p for p in (req.points or []) if p.get("in") and p.get("out")]
    if pts:
        store[req.device_key] = sorted(pts, key=lambda p: p["in"])
    else:
        store.pop(req.device_key, None)
    schedule_save()
    publish_event("config")
    return {"success": True, "ct_rgb": store}


# ─── Config Endpoint ────────────────────────────────────────────────────────

# Default favorite colors, served when the user hasn't saved their own. These
# used to live in the browser's localStorage (per-device, didn't sync); they now
# live in config so every session/device sees the same set.
DEFAULT_FAVORITES = [
    {"r": 255, "g": 180, "b": 100, "label": "Warm"},
    {"r": 180, "g": 210, "b": 255, "label": "Cool"},
    {"r": 255, "g": 245, "b": 228, "label": "Daylight"},
    {"r": 255, "g": 40, "b": 40, "label": "Red"},
    {"r": 40, "g": 80, "b": 255, "label": "Blue"},
    {"r": 40, "g": 220, "b": 80, "label": "Green"},
    {"r": 160, "g": 50, "b": 255, "label": "Purple"},
    {"r": 255, "g": 120, "b": 20, "label": "Orange"},
]


class FavoritesRequest(BaseModel):
    favorites: list


@app.post("/api/favorites")
async def set_favorites(req: FavoritesRequest):
    config["favorites"] = req.favorites
    save_config(config)
    publish_event("config")
    return {"success": True}


class FavoriteLightsRequest(BaseModel):
    """Whole-list replace, like /api/favorites. The list is ORDERED — it's the
    render order of the Favorites strip — so the client sends the order it
    wants rather than a star/unstar delta the server would have to re-sort."""
    favorite_lights: list[str]


@app.get("/api/favorite-lights")
async def get_favorite_lights():
    return {"favorite_lights": config.get("favorite_lights", [])}


@app.post("/api/favorite-lights")
async def set_favorite_lights(req: FavoriteLightsRequest):
    # De-dupe while preserving order: a double-tap on the star shouldn't be able
    # to pin the same light twice, and React keys would collide if it did.
    seen, ordered = set(), []
    for key in req.favorite_lights:
        if key and key not in seen:
            seen.add(key)
            ordered.append(key)
    config["favorite_lights"] = ordered
    save_config(config)
    publish_event("config")
    return {"success": True, "favorite_lights": ordered}


@app.get("/api/config")
async def get_config():
    return {
        "hue_bridge_ip": config.get("hue_bridge_ip"),
        "hue_paired": bool(config.get("hue_username")),
        "govee_api_key_set": bool(config.get("govee_api_key")),
        "anthropic_api_key_set": bool(config.get("anthropic_api_key")),   # Ask, v3.60.0
        "aidot_signed_in": bool(_aidot_account().get("lights")),           # v3.76.0
        "rooms": config.get("rooms", {}),
        "nicknames": config.get("nicknames", {}),
        "room_layouts": config.get("room_layouts", {}),
        "fixtures": config.get("fixtures", {}),
        "device_state": config.get("device_state", {}),
        "room_color_state": config.get("room_color_state", {}),
        "room_last_applied": config.get("room_last_applied", {}),
        "ct_correction": config.get("ct_correction", {}),
        "ct_rgb": config.get("ct_rgb", {}),
        "device_modes": config.get("device_modes", {}),
        "govee_scene_address": config.get("govee_scene_address", {}),
        "govee_color_calibrated": config.get("govee_color_calibrated", {}),
        "segment_fill_modes": config.get("segment_fill_modes", {}),
        "ui_prefs": config.get("ui_prefs", {}),
        "power_recovery": config.get("power_recovery", {}),
        "schedules": config.get("schedules", []),
        "location": config.get("location", {}),
        "zones": config.get("zones", {}),
        "favorites": config.get("favorites") or DEFAULT_FAVORITES,
        "favorite_lights": config.get("favorite_lights", []),
        "lightshows": config.get("lightshows", {}),
        "room_excluded": config.get("room_excluded", {}),   # v3.59.0
        "room_leave_changes": config.get("room_leave_changes", {}),   # v3.71.0
    }


# ─── Backup / restore (export + import every setting) ───────────────────────
# Everything the user has built — rooms, layouts, nicknames, calibration,
# schedules, zones, fixtures — lives in ONE file on the Pi's microSD card, and
# those cards wear out and die. A backup that sits on the same card is worthless
# for the failure it's meant to survive, so export hands the BROWSER a download:
# the file leaves the machine. (The rolling config.json*.bak files protect
# against a bad write, not against losing the card.)
EXPORT_FORMAT = 1        # envelope version — not the config's schema_version
SUPPORTED_SCHEMA = 2     # highest config schema_version this build understands

# Credentials, not preferences. hue_username is a bridge token: without it a
# restore can't talk to the bridge until someone physically presses its button.
_CREDENTIAL_KEYS = ("hue_username", "govee_api_key", "anthropic_api_key", "aidot_account")


def _deep_copy(obj):
    """JSON round-trip copy — config is plain JSON data, and this guarantees the
    export can't alias (or accidentally mutate) the live dict."""
    return json.loads(json.dumps(obj))


def _export_envelope(include_credentials: bool = True) -> dict:
    """Wrap the live config in a self-describing envelope.

    The envelope — rather than a raw config.json — is what lets import recognize a
    genuine LightEmUp backup, refuse one written by a NEWER build whose schema we'd
    silently mangle, and state up front whether credentials are inside."""
    import socket
    from datetime import datetime
    cfg = _deep_copy(config)
    had_creds = any(cfg.get(k) for k in _CREDENTIAL_KEYS)
    if not include_credentials:
        for k in _CREDENTIAL_KEYS:
            cfg[k] = None
    return {
        "lightemup_export": EXPORT_FORMAT,
        "app_version": APP_VERSION,
        "schema_version": cfg.get("schema_version", 1),
        "exported_at": datetime.now().isoformat(timespec="seconds"),
        "hostname": socket.gethostname(),
        "includes_credentials": bool(include_credentials and had_creds),
        "config": cfg,
    }


# ─── Restore preview: EVERY setting, without a list to keep in step ──────────
# The export itself can't have gaps — _export_envelope deep-copies the whole live
# config, so a new key ships automatically. The PREVIEW was the gap: it was a
# hand-written list of 14 fields, and every feature since v3.11.0 widened the
# hole. Restoring an older backup silently discarded white calibration, your
# location (which sun schedules need), favorites, per-device segment counts and
# scene addressing — and the diff said nothing, so "replace all settings" was a
# bigger promise than it looked.
#
# So the rows are DERIVED from the config keys themselves, not listed. Anything
# in DEFAULT_CONFIG or in either file appears, whether or not anyone remembered
# it. The tables below only make the output nicer:
#   _SETTING_LABELS   — a human name (unlabelled keys get one generated)
#   _SETTING_RENDER   — a custom cell (unrendered keys get a sensible default)
#   _SETTING_INTERNAL — derived/runtime state a person wouldn't miss, hidden
#   _SETTING_ORDER    — the few that should lead; the rest sort alphabetically
# Adding a setting therefore degrades to "it shows up with a plain label", never
# to "it's invisible".

_SETTING_INTERNAL = {
    "lightshow_segments_reset",  # a one-shot migration marker, not a choice
    "lightshow_segmented_whole", # a one-shot migration marker, not a choice
    "repair_log",         # diagnostic history, not a setting; noise in a restore
    "hue_dropouts",       # diagnostic history, likewise
    "pending_brightness", # a level waiting for the next power-on; consumed in
                          # minutes and meaningless in a year-old backup
    "device_state",       # last state we sent each device — rebuilt by use
    "segment_state",      # mirror of the in-memory segment store
    "hue_missing_since",  # a clock, reset the moment a light returns
    "room_last_applied",  # "Now showing" display record
    "schema_version",     # migration marker, not a setting
    "room_excluded",      # lights left out for tonight; cleared by the next room off
    "ask_usage",          # Ask's request count and cost tally
}

_SETTING_LABELS = {
    "rooms": "Rooms",
    "nicknames": "Custom names",
    "room_layouts": "Room layouts",
    "schedules": "Schedules",
    "zones": "Zones",
    "fixtures": "Fixtures",
    "favorites": "Favorite colors",
    "favorite_lights": "Favorite lights",
    "express_buttons": "Express buttons",
    "govee_status_refresh_min": "Govee status check",
    "location": "Location (for sunrise/sunset)",
    "power_recovery": "Power-outage recovery",
    "room_leave_changes": "Rooms left alone when someone else changes them",
    "lightning_scenes": "Saved lightning scenes",
    "room_color_state": "Saved room scenes",
    "room_presets": "Room presets",
    "lightshows": "Room lightshows",
    "ct_rgb": "White calibration (RGB)",
    "ct_correction": "White calibration (legacy)",
    "govee_scene_address": "Segments-or-whole per device",
    "govee_color_calibrated": "Color-calibrated lights",
    "govee_segment_counts": "Segment counts set by hand",
    "govee_segment_mode": "Lightning per-segment",
    "segment_fill_modes": "Segment fill modes",
    "device_modes": "Device control modes",
    "ui_prefs": "Interface preferences",
    "known_devices": "Known Govee, Kasa and AiDot devices",
    "aidot_account": "AiDot light keys",
    "aidot_max_level": "AiDot calibrated brightness (whites)",
    "aidot_color_cal": "AiDot calibrated colors",
    "hue_bridge_ip": "Hue Bridge",
    "hue_username": "Hue Bridge pairing",
    "govee_api_key": "Govee API key",
    "anthropic_api_key": "Anthropic API key (Ask)",
}

_SETTING_ORDER = ["rooms", "nicknames", "room_layouts", "schedules", "zones",
                  "fixtures", "location", "favorites", "favorite_lights"]


def _render_setting(key: str, value):
    """One cell of the restore preview. Falls back to a count for containers and
    set/not set for scalars, so an unregistered key still renders something true."""
    if key in _CREDENTIAL_KEYS:
        return "set" if value else "not set"        # never echo a credential
    if key == "hue_bridge_ip":
        return value or "none"
    if key == "location":
        if isinstance(value, dict) and value.get("lat") is not None:
            return f"{value['lat']:.3f}, {value['lng']:.3f}"
        return "not set"
    if key == "room_leave_changes":
        names = sorted(r for r, on in (value or {}).items() if on)
        return ", ".join(names) if names else "none"
    if key == "power_recovery":
        mode = (value or {}).get("mode") or "resume_unless_night"
        return {"resume_unless_night": "Resume unless overnight",
                "resume_always": "Always resume",
                "off": "Do nothing"}.get(mode, mode)
    if key == "known_devices":
        return sum(len((value or {}).get(k) or {}) for k in ("govee", "kasa", "aidot"))
    if key == "govee_status_refresh_min":
        return f"every {value} min" if value else "off"
    if isinstance(value, (dict, list)):
        return len(value)
    if isinstance(value, bool):
        return "on" if value else "off"
    if value is None or value == "":
        return "not set"
    return value


def _config_diff_rows(cur: dict, inc: dict, keep_credentials: bool = True) -> list:
    """Every setting, current vs incoming, for the pre-import preview.

    The key set is the UNION of DEFAULT_CONFIG and both configs, so a setting is
    listed whether it's one this build knows, one only the backup has (imported
    from a newer build), or one only the live config has (about to be lost).

    `keep_credentials` mirrors the import's own flag: a credential-free backup does
    NOT unpair the bridge, so showing "set → not set" for it would be a false alarm
    about the one thing that needs a physical button press to undo."""
    keys = (set(DEFAULT_CONFIG) | set(cur or {}) | set(inc or {})) - _SETTING_INTERNAL
    def sort_key(k):
        return (_SETTING_ORDER.index(k) if k in _SETTING_ORDER else len(_SETTING_ORDER),
                _SETTING_LABELS.get(k, k).lower())
    rows = []
    for key in sorted(keys, key=sort_key):
        current = _render_setting(key, (cur or {}).get(key))
        incoming = _render_setting(key, (inc or {}).get(key))
        changed = str(current) != str(incoming)
        # Match what the import will actually do with credentials: carried over, so
        # the effective state does NOT change and the row must not be flagged.
        if (key in _CREDENTIAL_KEYS and keep_credentials
                and not (inc or {}).get(key) and (cur or {}).get(key)):
            incoming, changed = "kept", False
        rows.append({
            "key": key,
            "label": _SETTING_LABELS.get(key) or key.replace("_", " ").capitalize(),
            "current": current,
            "incoming": incoming,
            "changed": changed,
            # Not in this build's registry — flagged so the UI can say the backup
            # carries a setting this version doesn't know about.
            "unknown": key not in DEFAULT_CONFIG,
        })
    return rows


def _config_summary(cfg: dict) -> dict:
    """Counts for the pre-import preview, so replacing everything is never a leap
    of faith. Room/zone NAMES are listed (not just counted) because that's what
    makes a wrong-backup mistake obvious at a glance."""
    rooms = cfg.get("rooms", {}) or {}
    known = (cfg.get("known_devices") or {}).get("govee") or {}
    return {
        "rooms": sorted(rooms.keys()),
        "hue_lights": sum(len(r.get("hue_light_ids") or []) for r in rooms.values()),
        "govee_devices": sum(len(r.get("govee_devices") or []) for r in rooms.values()),
        "nicknames": len(cfg.get("nicknames") or {}),
        "room_layouts": len(cfg.get("room_layouts") or {}),
        "schedules": len(cfg.get("schedules") or []),
        "zones": sorted((cfg.get("zones") or {}).keys()),
        "fixtures": len(cfg.get("fixtures") or {}),
        "known_govee": len(known),
        "lightning_scenes": len(cfg.get("lightning_scenes") or {}),
        "room_presets": len(cfg.get("room_presets") or {}),
        "hue_paired": bool(cfg.get("hue_username")),
        "govee_api_key_set": bool(cfg.get("govee_api_key")),
        "hue_bridge_ip": cfg.get("hue_bridge_ip"),
    }


def _unwrap_import(payload: dict) -> tuple[dict, dict]:
    """Accept either a full export envelope or a bare config.json — people do pull
    the latter straight off the card — and validate it before anything is touched.
    Raises HTTPException with a plain-language reason rather than half-importing."""
    if not isinstance(payload, dict):
        raise HTTPException(400, "That file isn't a JSON object.")

    if "lightemup_export" in payload or "config" in payload:
        cfg = payload.get("config")
        if not isinstance(cfg, dict):
            raise HTTPException(400, "That export file has no 'config' object in it.")
        meta = {k: payload.get(k) for k in (
            "lightemup_export", "app_version", "schema_version",
            "exported_at", "hostname", "includes_credentials")}
    else:
        # Bare config.json fallback. Require a recognizable key so an unrelated
        # JSON file can't be imported as settings.
        if not any(k in payload for k in ("rooms", "nicknames", "hue_bridge_ip")):
            raise HTTPException(400, "This doesn't look like a LightEmUp backup or config file.")
        cfg = payload
        meta = {"lightemup_export": None, "app_version": None,
                "schema_version": payload.get("schema_version"),
                "exported_at": None, "hostname": None,
                "includes_credentials": bool(payload.get("hue_username"))}

    schema = cfg.get("schema_version", meta.get("schema_version")) or 1
    if isinstance(schema, int) and schema > SUPPORTED_SCHEMA:
        raise HTTPException(400,
            f"That backup uses config schema v{schema}, but this build only understands "
            f"v{SUPPORTED_SCHEMA}. Update LightEmUp first, then import.")
    return cfg, meta


@app.get("/api/config/export")
async def export_config(include_credentials: bool = True):
    """Download every setting as one JSON file. Served as an attachment so it
    lands on the user's machine, not on the Pi's card."""
    from datetime import datetime
    env = _export_envelope(include_credentials)
    stamp = datetime.now().strftime("%Y-%m-%d")
    fname = f"lightemup-config-{env['hostname']}-{stamp}.json"
    # indent=2: a backup you can read, diff and hand-edit is worth the bytes.
    return Response(
        content=json.dumps(env, indent=2),
        media_type="application/json",
        headers={"Content-Disposition": f'attachment; filename="{fname}"'},
    )


class ConfigImportRequest(BaseModel):
    payload: dict            # export envelope, or a bare config.json
    dry_run: bool = False    # preview only — touches nothing
    keep_credentials: bool = True   # see below


@app.post("/api/config/import")
async def import_config(req: ConfigImportRequest):
    """Replace ALL settings with a backup. Destructive by design."""
    new_cfg, meta = _unwrap_import(req.payload)

    # Preview first: the UI shows current-vs-incoming before anything happens.
    # `server_version` rides along so the browser can compare it with the backup's
    # `meta.app_version` and warn about a cross-version restore. The comparison is
    # deliberately NOT made here: a version difference is a caution, not an error,
    # and the only hard refusal is the schema check in _unwrap_import. Raising on a
    # mismatch would block the most valuable restore there is — an old backup onto
    # a rebuilt Pi running the current build.
    if req.dry_run:
        return {"dry_run": True, "meta": meta,
                "server_version": APP_VERSION,
                "rows": _config_diff_rows(config, new_cfg, req.keep_credentials),
                "current": _config_summary(config),
                "incoming": _config_summary(new_cfg)}

    # Merge over defaults so a backup predating a key still yields a complete
    # config; unknown/newer keys in the backup survive verbatim.
    merged = _deep_copy(DEFAULT_CONFIG)
    merged.update(_deep_copy(new_cfg))

    # A credential-free backup would otherwise UNPAIR the bridge, and re-pairing
    # needs a physical button press on the hardware. Carry the live credentials
    # over when the incoming file has none.
    if req.keep_credentials:
        for k in _CREDENTIAL_KEYS:
            if not merged.get(k) and config.get(k):
                merged[k] = config[k]

    # Dedicated pre-import snapshot. _config_backups() globs config.json*.bak, so
    # this automatically joins the pool load_config() restores from. If we can't
    # protect the current settings, don't proceed.
    if CONFIG_PATH.exists():
        import shutil
        from datetime import datetime
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        try:
            shutil.copy2(CONFIG_PATH, CONFIG_PATH.with_name(
                f"{CONFIG_PATH.name}.pre-import-{stamp}.bak"))
        except Exception:
            log.exception("Could not write pre-import backup")
            raise HTTPException(500, "Couldn't write a pre-import backup, so the import "
                                     "was aborted and your current settings are untouched.")

    # Quiesce anything still driving lights from the OLD config — a running storm
    # or staggered scene apply would keep addressing devices this import may have
    # renamed or removed.
    for task in list(_scene_tasks.values()):
        task.cancel()
    _scene_tasks.clear()
    for room_name in list(config.get("rooms", {})):
        try:
            if scene_manager.is_active(room_name):
                await scene_manager.stop_lightning(room_name)
        except Exception:
            log.exception("Import: could not stop lightning in %r", room_name)
    razer_keeper.cancel_all()
    # ...and running lightshows (v3.51.4). A show paints from the OLD config's rooms
    # and palettes, so left running it kept driving devices the import may have
    # moved or removed. Stopped without persisting: the imported config says which
    # shows should run, and those are started again below.
    for room_name in list(_lightshow_tasks):
        try:
            await stop_lightshow(room_name, "config imported", persist=False)
        except Exception:
            log.exception("Import: could not stop the lightshow in %r", room_name)

    # Swap IN PLACE. Rebinding the global would leave anything holding a reference
    # to the old dict silently reading stale settings.
    config.clear()
    config.update(merged)

    # An older backup may still be IP-keyed (pre-v3.0.0) or carry the room-level
    # scene-addressing setting (pre-v3.18.0); migrate it like a boot would.
    migrate_govee_to_mac(config)
    migrate_scene_address(config)
    migrate_lightshow_segments(config)
    migrate_lightshow_whole(config)
    save_config(config)          # write through now, not via the coalescing scheduler
    reload_segment_state()       # in-memory store must match the config we just loaded
    publish_event("config")      # every open browser resyncs
    asyncio.create_task(_resume_lightshows())   # the imported config's own shows

    summary = _config_summary(config)
    log.warning("Config imported (from %s, app %s, exported %s): %d rooms, %d schedules, "
                "%d nicknames", meta.get("hostname") or "unknown",
                meta.get("app_version") or "unknown", meta.get("exported_at") or "unknown",
                len(summary["rooms"]), summary["schedules"], summary["nicknames"])
    # No restart needed: bridge creds/IP are read per-call, the scheduler re-reads
    # config["schedules"] every tick, and the segment store was just rebuilt.
    return {"success": True, "meta": meta, "summary": summary, "restart_required": False}


# ─── Fixture Endpoints ──────────────────────────────────────────────────────
# A fixture groups multiple electronically-separate lights that share one
# physical housing (e.g. a triple-bulb sconce). The color-mode adjacency
# graph treats fixture-mates as mutually adjacent so they never share a
# color in palette/gradient/tonal scenes. Each device key may belong to at
# most one fixture; assigning a member to a new fixture removes it from any
# prior one.

class FixtureUpsertRequest(BaseModel):
    fixture_id: str
    name: str
    members: list[str]  # device keys, e.g. "hue:3" or "govee:192.168.1.5"


@app.get("/api/fixtures")
async def get_fixtures():
    return {"fixtures": config.get("fixtures", {})}


@app.post("/api/fixtures")
async def upsert_fixture(req: FixtureUpsertRequest):
    if "fixtures" not in config:
        config["fixtures"] = {}
    fixtures = config["fixtures"]
    incoming = set(req.members)
    # Strip incoming members out of any other fixture (one-fixture-per-device).
    for fid in list(fixtures.keys()):
        if fid == req.fixture_id:
            continue
        kept = [m for m in fixtures[fid].get("members", []) if m not in incoming]
        if not kept:
            del fixtures[fid]
        elif len(kept) != len(fixtures[fid].get("members", [])):
            fixtures[fid]["members"] = kept
    fixtures[req.fixture_id] = {"name": req.name, "members": req.members}
    save_config(config)
    publish_event("config")
    return {"success": True, "fixtures": fixtures}


@app.delete("/api/fixtures/{fixture_id}")
async def delete_fixture(fixture_id: str):
    fixtures = config.get("fixtures", {})
    if fixture_id in fixtures:
        del fixtures[fixture_id]
        save_config(config)
        publish_event("config")
    return {"success": True}


# ─── Nickname Endpoints ─────────────────────────────────────────────────────

class NicknameRequest(BaseModel):
    device_key: str  # e.g. "govee:192.168.0.141" or "hue:3"
    nickname: str

@app.post("/api/nicknames")
async def set_nickname(req: NicknameRequest):
    if "nicknames" not in config:
        config["nicknames"] = {}
    config["nicknames"][req.device_key] = req.nickname
    save_config(config)
    publish_event("config")
    return {"success": True}

@app.get("/api/nicknames")
async def get_nicknames():
    return {"nicknames": config.get("nicknames", {})}


# ─── Device Mode Endpoints ─────────────────────────────────────────────────
# Per-device LightCard preference: "whole" (single color) or "segments"
# (per-panel control). Persisted in config.json so the toggle remembers
# what the user picked.

class DeviceModeRequest(BaseModel):
    device_key: str
    mode: str  # "whole" | "segments"


class DeviceModesBulkRequest(BaseModel):
    modes: dict  # { device_key: mode, ... }


@app.post("/api/device-modes")
async def set_device_mode(req: DeviceModeRequest):
    if req.mode not in ("whole", "segments"):
        raise HTTPException(400, "mode must be 'whole' or 'segments'")
    if "device_modes" not in config:
        config["device_modes"] = {}
    config["device_modes"][req.device_key] = req.mode
    save_config(config)
    publish_event("config")
    return {"success": True}


@app.post("/api/device-modes/bulk")
async def set_device_modes_bulk(req: DeviceModesBulkRequest):
    if "device_modes" not in config:
        config["device_modes"] = {}
    for k, v in req.modes.items():
        if v in ("whole", "segments"):
            config["device_modes"][k] = v
    save_config(config)
    publish_event("config")
    return {"success": True, "device_modes": config["device_modes"]}


class SegmentFillModeRequest(BaseModel):
    device_key: str
    mode: str  # "follow" | "solid" | "shades"


@app.post("/api/segment-fill-modes")
async def set_segment_fill_mode(req: SegmentFillModeRequest):
    if req.mode not in ("follow", "solid", "shades"):
        raise HTTPException(400, "mode must be follow, solid, or shades")
    if "segment_fill_modes" not in config:
        config["segment_fill_modes"] = {}
    config["segment_fill_modes"][req.device_key] = req.mode
    save_config(config)
    publish_event("config")
    return {"success": True}


# ─── UI Preferences ─────────────────────────────────────────────────────────

class UiPrefsRequest(BaseModel):
    color_picker_style: Optional[str] = None  # "huebar" | "wheel"
    min_saturation_enabled: Optional[bool] = None
    min_saturation_pct: Optional[int] = None


@app.post("/api/ui-prefs")
async def set_ui_prefs(req: UiPrefsRequest):
    if "ui_prefs" not in config:
        config["ui_prefs"] = {}
    if req.color_picker_style in ("huebar", "wheel"):
        config["ui_prefs"]["color_picker_style"] = req.color_picker_style
    if req.min_saturation_enabled is not None:
        config["ui_prefs"]["min_saturation_enabled"] = bool(req.min_saturation_enabled)
    if req.min_saturation_pct is not None:
        config["ui_prefs"]["min_saturation_pct"] = max(0, min(100, req.min_saturation_pct))
    save_config(config)
    publish_event("config")
    return {"success": True, "ui_prefs": config["ui_prefs"]}


# ─── "Leave it when someone else changes it" (v3.71.0) ──────────────────────

class RoomLeaveChangesRequest(BaseModel):
    room_name: str
    enabled: bool


@app.post("/api/rooms/leave-changes")
async def set_room_leave_changes(req: RoomLeaveChangesRequest):
    """Per room: may the Hue re-checks reverse a change that reached every light
    of the room? See _hue_leave_alone for exactly what On changes."""
    if req.room_name not in config.get("rooms", {}):
        raise HTTPException(404, f"Room '{req.room_name}' not found")
    store = config.setdefault("room_leave_changes", {})
    if req.enabled:
        store[req.room_name] = True
    else:
        store.pop(req.room_name, None)
    log.info("Leave it when someone else changes it: %s for %s",
             "on" if req.enabled else "off", req.room_name)
    save_config(config)
    publish_event("config")
    return {"success": True, "room_leave_changes": store}


# ─── Power-recovery settings ────────────────────────────────────────────────

class PowerRecoveryRequest(BaseModel):
    mode: Optional[str] = None          # "resume_unless_night" | "resume_always" | "off"
    night_start: Optional[str] = None   # 24h "HH:MM"
    night_end: Optional[str] = None     # 24h "HH:MM"


@app.post("/api/power-recovery")
async def set_power_recovery(req: PowerRecoveryRequest):
    """Persist how a fresh boot after a power outage treats the lights. Applied
    on the next boot only — changing it here never drives lights now."""
    pr = config.setdefault("power_recovery", {})
    if req.mode in ("resume_unless_night", "resume_always", "off"):
        pr["mode"] = req.mode
    for field in ("night_start", "night_end"):
        val = getattr(req, field)
        if val is not None:
            h, m = _parse_hhmm(val)
            if h >= 0:
                pr[field] = f"{h:02d}:{m:02d}"
    save_config(config)
    publish_event("config")
    return {"success": True, "power_recovery": pr}


# ─── Schedules + location ───────────────────────────────────────────────────

class ScheduleRequest(BaseModel):
    """Upsert one schedule. `id` absent ⇒ create (a uuid is minted)."""
    id: Optional[str] = None
    name: Optional[str] = None
    enabled: Optional[bool] = None
    trigger: Optional[dict] = None   # see DEFAULT_CONFIG["schedules"] for the shape
    action: Optional[dict] = None
    # Optional OFF half: {"type":"after","after_minutes":90} |
    # {"type":"weekly","time":"23:30"} | {"type":"sun","event":"sunrise","offset_min":10}
    # Send null to remove it. See "Paired on/off schedules".
    end: Optional[dict] = None


class LocationRequest(BaseModel):
    lat: Optional[float] = None
    lng: Optional[float] = None


def _validate_schedule_action(action: dict):
    """Reject impossible action shapes before they're stored. A scene targets one
    room and carries a resolved payload; white/color/power/palette target a room
    OR a zone — but a scene can never target a zone (it's a device-specific
    snapshot). A palette CAN, because it's resolved per-room at fire time."""
    if not isinstance(action, dict):
        raise HTTPException(400, "action must be an object")
    atype = action.get("type")
    if atype not in ("scene", "white", "color", "power", "palette", "colors"):
        raise HTTPException(400, f"unknown action type {atype!r}")
    if action.get("light"):
        # One light (v3.73.0): power only — a look is a room's (scenes, palettes,
        # whites and colors are dealt and recorded per room).
        if atype != "power":
            raise HTTPException(400, "a single light can only be turned on or off")
        if str(action["light"]).partition(":")[0] not in ("hue", "govee", "kasa", "aidot"):
            raise HTTPException(400, "unknown light")
    elif action.get("zone"):
        if atype == "scene":
            raise HTTPException(400, "a scene can't target a zone — scenes are room-only")
    elif not action.get("room"):
        raise HTTPException(400, "action needs a room, a zone or a light")
    if atype == "scene" and not action.get("payload"):
        raise HTTPException(400, "a scene action needs a captured payload")
    if atype == "palette":
        # Catch an empty selection HERE rather than at 3am, where the only
        # symptom is a schedule that silently does nothing.
        if not palettes.resolve_candidates(action):
            if action.get("source") == "category":
                raise HTTPException(400, f"no palettes in category {action.get('category')!r}")
            raise HTTPException(400, "pick at least one palette")
    if atype == "colors":
        good = [c for c in (action.get("colors") or [])
                if isinstance(c, (list, tuple)) and len(c) == 3
                and all(isinstance(v, int) and 0 <= v <= 255 for v in c)]
        if not good:
            raise HTTPException(400, "pick at least one color")


class PaletteApplyRequest(BaseModel):
    """Fire a palette action once, right now — the scheduler's "Try it" button.
    Same shape as the schedule action, so what you preview is literally what
    will run at sunset."""
    room: Optional[str] = None
    zone: Optional[str] = None
    source: str = "list"               # "list" | "category" (legacy)
    category: Optional[str] = None
    palettes: list[str] = []
    # A "My Colors" try: inline colors instead of library palettes. Wrapped as a
    # one-off palette so the same builder runs.
    colors: list[list[int]] = []
    brightness: int = 100
    # No per-schedule segments flag: whether a device is painted per segment is a
    # property of the DEVICE (govee_scene_address, set in the Scenes panel), not
    # of the schedule. A second switch here could only disagree with the room.


@app.get("/api/palettes")
async def get_palettes():
    """The shared palette library. The browser has the same data statically (see
    palette-library.js) and doesn't need this — it exists so the library the
    SCHEDULER will actually draw from can be inspected without ssh'ing to the Pi,
    which is the only way to catch the two copies drifting apart."""
    return {
        "categories": palettes.CATEGORIES,
        "count": len(palettes.PALETTES),
        "palettes": [{"name": p["name"], "category": p["category"],
                      # The extra categories it is offered under (v3.58.3) —
                      # in_category reads them, so this view must show them.
                      "also": p["also"],
                      "featured": p["featured"],
                      "colors": [list(c) for c in p["colors"]]}
                     for p in palettes.PALETTES],
    }


@app.post("/api/palettes/apply")
async def apply_palette_now(req: PaletteApplyRequest):
    """Pick from the same candidate set and apply it immediately, so a palette
    schedule can be seen before it's trusted to run unattended."""
    action = req.model_dump()
    inline = [tuple(int(v) for v in c) for c in (req.colors or [])
              if isinstance(c, (list, tuple)) and len(c) == 3]
    if inline:
        chosen = {"name": "My Colors", "category": "custom", "featured": False,
                  "colors": inline}
        candidates = [chosen]
    else:
        candidates = palettes.resolve_candidates(action)
        if not candidates:
            raise HTTPException(400, "no palettes matched that selection")
        chosen = palettes.pick(candidates)
    targets = _zone_rooms(req.zone, "Try palette") if req.zone else ([req.room] if req.room else [])
    if not targets:
        raise HTTPException(400, "pick a room or a zone")
    applied = []
    for target in targets:
        if await _apply_room_palette(target, chosen, brightness=req.brightness,
                                     source="app"):
            applied.append(target)
    if not applied:
        raise HTTPException(400, "nothing addressable in that room")
    return {"success": True, "palette": chosen["name"], "category": chosen["category"],
            "colors": [list(c) for c in chosen["colors"]], "rooms": applied,
            "candidates": len(candidates)}


def _validate_schedule_end(end):
    """Reject an unusable OFF half at save time rather than at 3am."""
    if end is None:
        return
    if not isinstance(end, dict):
        raise HTTPException(400, "end must be an object or null")
    etype = end.get("type")
    if etype not in ("after", "weekly", "sun"):
        raise HTTPException(400, f"unknown end type {etype!r}")
    if etype == "after":
        try:
            mins = int(end.get("after_minutes"))
        except (TypeError, ValueError):
            raise HTTPException(400, "after_minutes must be a number")
        if mins <= 0:
            raise HTTPException(400, "after_minutes must be greater than 0")
    elif etype == "weekly":
        if _parse_hhmm(end.get("time"))[0] < 0:
            raise HTTPException(400, "end needs a time as HH:MM")
    elif etype == "sun":
        if end.get("event") not in ("sunrise", "sunset"):
            raise HTTPException(400, "end event must be sunrise or sunset")
        loc = config.get("location") or {}
        if loc.get("lat") is None or loc.get("lng") is None:
            raise HTTPException(400, "a sunrise/sunset end needs your location set first")


@app.get("/api/schedules")
async def get_schedules():
    return {"schedules": config.get("schedules", []),
            "location": config.get("location", {})}


def _schedule_target(action) -> tuple:
    """(room, zone, light) an action drives — what a schedule's armed off will act on."""
    action = action or {}
    return (action.get("room"), action.get("zone"), action.get("light"))


def _rearm_end_due(sched: dict) -> Optional[str]:
    """The armed off for a RUNNING span whose end was just changed, measured from
    the span's real start (`last_fired`). None if that can't be worked out, which
    simply leaves nothing armed — the old behavior, never something worse."""
    from datetime import datetime
    try:
        started = datetime.strptime(sched["last_fired"], "%Y-%m-%d %H:%M")
    except (KeyError, TypeError, ValueError):
        return None
    try:
        due = _resolve_end_due(sched, started, config.get("location", {}) or {})
    except Exception:
        log.exception("Schedule %r: could not re-arm its end", sched.get("name"))
        return None
    if due:
        log.info("Scheduler: %r's end changed while running — will now turn off at %s",
                 sched.get("name"), due)
    return due


@app.post("/api/schedules")
async def upsert_schedule(req: ScheduleRequest):
    """Create or update a schedule. A create needs trigger + action; an update
    patches only the fields present, so the UI can flip `enabled` on its own."""
    import uuid
    schedules = config.setdefault("schedules", [])
    existing = next((s for s in schedules if s.get("id") == req.id), None) if req.id else None

    # `end` needs three states — absent (leave alone), an object (set), and an
    # explicit null (remove) — which a plain Optional can't express. pydantic v2
    # records which fields the caller actually sent.
    end_sent = "end" in req.model_fields_set

    if existing is None:
        if not req.trigger or not req.action:
            raise HTTPException(400, "A new schedule needs both a trigger and an action")
        _validate_schedule_action(req.action)
        _validate_schedule_end(req.end)
        sched = {
            "id": req.id or str(uuid.uuid4()),
            "name": req.name or "Schedule",
            "enabled": True if req.enabled is None else bool(req.enabled),
            "trigger": req.trigger,
            "action": req.action,
            "end": req.end,
            "last_fired": None,
            "end_due": None,
        }
        schedules.append(sched)
    else:
        sched = existing
        if req.name is not None:
            sched["name"] = req.name
        if req.enabled is not None:
            sched["enabled"] = bool(req.enabled)
            # Disabling means "this schedule does nothing". Leaving a pending OFF
            # armed would contradict that — a disabled schedule turning lights off
            # an hour later is exactly the sort of thing you can't explain.
            if not sched["enabled"]:
                sched["end_due"] = None
        # The editor sends the WHOLE schedule back on every save, so "present" is
        # not "changed" (v3.58.1). Clearing the armed end whenever a field merely
        # ARRIVED meant that changing only the palettes of a running sunset→sunrise
        # schedule silently cancelled its sunrise off — 2026-10-02, Exterior On:
        # fired 18:42, armed 07:00, palettes edited 20:26, lights on all morning.
        # Each reset now happens only when the thing it depends on really changed.
        if req.trigger is not None:
            if req.trigger != sched.get("trigger"):
                sched["last_fired"] = None   # retimed — don't let the old dedupe block it
                sched["end_due"] = None      # …and the armed end belonged to the old timing
            sched["trigger"] = req.trigger
        if req.action is not None:
            _validate_schedule_action(req.action)
            if _schedule_target(req.action) != _schedule_target(sched.get("action")):
                # The armed off would land on a room or zone this schedule no
                # longer drives. New palettes, a new color or a new level keep it.
                sched["end_due"] = None
            sched["action"] = req.action
        if end_sent:
            _validate_schedule_end(req.end)
            if req.end != sched.get("end"):
                sched["end"] = req.end
                # A span already running gets its off RE-ARMED for the new end,
                # measured from when it actually started — not dropped, which would
                # leave the lights on until somebody noticed.
                if sched.get("end_due") and req.end and sched.get("last_fired"):
                    sched["end_due"] = _rearm_end_due(sched)
                else:
                    sched["end_due"] = None

    save_config(config)
    publish_event("config")
    return {"success": True, "schedule": sched}


@app.delete("/api/schedules/{schedule_id}")
async def delete_schedule(schedule_id: str):
    schedules = config.get("schedules", [])
    remaining = [s for s in schedules if s.get("id") != schedule_id]
    if len(remaining) == len(schedules):
        raise HTTPException(404, f"No schedule '{schedule_id}'")
    config["schedules"] = remaining
    save_config(config)
    publish_event("config")
    return {"success": True}


@app.get("/api/location")
async def get_location():
    return config.get("location", {})


@app.post("/api/location")
async def set_location(req: LocationRequest):
    """Lat/long for sun-relative triggers. Without it, sun schedules are inert."""
    if req.lat is None or req.lng is None:
        raise HTTPException(400, "Both lat and lng are required")
    if not (-90 <= req.lat <= 90) or not (-180 <= req.lng <= 180):
        raise HTTPException(400, "lat/lng out of range")
    config["location"] = {"lat": round(req.lat, 5), "lng": round(req.lng, 5)}
    save_config(config)
    publish_event("config")
    return {"success": True, "location": config["location"]}


# ─── Zones ──────────────────────────────────────────────────────────────────
# A zone is a named group of rooms (one level deep; a room may be in several).
# It's a scheduling target only for now — a zone schedule fans a white/color/power
# action out over every member room (see _fire_schedule). Scenes stay room-only.

class ZoneRequest(BaseModel):
    name: str
    rooms: list[str] = []


@app.get("/api/zones")
async def get_zones():
    return {"zones": config.get("zones", {})}


@app.post("/api/zones")
async def upsert_zone(req: ZoneRequest):
    """Create or replace a zone (keyed by name). Unknown room names are dropped
    so a zone never references a room that isn't there."""
    name = req.name.strip()
    if not name:
        raise HTTPException(400, "Zone name is required")
    known = config.get("rooms", {})
    members = [r for r in req.rooms if r in known]
    zones = config.setdefault("zones", {})
    zones[name] = {"rooms": members}
    save_config(config)
    publish_event("config")
    return {"success": True, "zone": {"name": name, **zones[name]}}


class ZoneRenameRequest(BaseModel):
    old_name: str
    new_name: str


@app.post("/api/zones/rename")
async def rename_zone(req: ZoneRenameRequest):
    """Rename a zone, carrying every reference with it.

    `POST /api/zones` upserts by name, so renaming through it would leave the old
    zone behind and silently orphan any schedule pointing at it — the same trap
    `rename_room` exists to avoid. A zone name is referenced in three places:
    the `zones` key itself, `schedules[].action.zone` (held by value), and
    `room_last_applied[*].source_detail` (which credits the zone that set a room —
    cosmetic, but it would otherwise name a zone that no longer exists).
    **Add any new zone-name-keyed structure here.**"""
    zones = config.get("zones", {}) or {}
    old = req.old_name.strip()
    new = req.new_name.strip()
    if old not in zones:
        raise HTTPException(404, f"No zone '{old}'")
    if not new:
        raise HTTPException(400, "New zone name is required")
    if new == old:
        return {"success": True, "zone": {"name": old, **zones[old]}}
    if new in zones:
        raise HTTPException(409, f"A zone named '{new}' already exists")

    # Rebuild in place rather than pop+assign: the zone bar renders in insertion
    # order, so a plain re-add would jump the renamed zone to the end of the row.
    config["zones"] = {(new if k == old else k): v for k, v in zones.items()}

    for sched in config.get("schedules", []) or []:
        action = sched.get("action") or {}
        if action.get("zone") == old:
            action["zone"] = new

    for entry in (config.get("room_last_applied", {}) or {}).values():
        if entry.get("source") == "zone" and entry.get("source_detail") == old:
            entry["source_detail"] = new
    _express_rename("zone", old, new)

    save_config(config)
    publish_event("config")
    log.info("Renamed zone %r → %r", old, new)
    return {"success": True, "zone": {"name": new, **config["zones"][new]}}


class ZoneControlRequest(BaseModel):
    """Drive every room in a zone at once — the "all upstairs off" button.

    Mirrors the schedule action shapes rather than inventing a parallel one, so
    pressing a zone button and a zone schedule firing take the exact same path."""
    zone_name: str
    type: str = "power"                 # power | white | color
    on: Optional[bool] = None           # power
    kelvin: Optional[int] = None        # white
    r: Optional[int] = None             # color
    g: Optional[int] = None
    b: Optional[int] = None
    brightness: int = 100


@app.post("/api/zones/control")
async def control_zone(req: ZoneControlRequest):
    """Fan a live action out over every room in a zone.

    Zones started life as a scheduling target only, but the useful everyday case
    is a panic button — "all downstairs off" on the way to bed. This reuses
    `_apply_action_to_room`, so a zone button and a zone schedule are the same
    code path, and each room's "Now showing" is credited to the zone rather than
    looking like someone set every room by hand."""
    zone = (config.get("zones", {}) or {}).get(req.zone_name)
    if not zone:
        raise HTTPException(404, f"No zone '{req.zone_name}'")
    if req.type not in ("power", "white", "color"):
        raise HTTPException(400, f"Unsupported zone action '{req.type}'")

    action = {"type": req.type, "brightness": req.brightness}
    if req.type == "power":
        action["on"] = True if req.on is None else bool(req.on)
    elif req.type == "white":
        action["kelvin"] = int(req.kelvin or 2700)
    else:
        action["rgb"] = {"r": req.r or 0, "g": req.g or 0, "b": req.b or 0}

    rooms = config.get("rooms", {})
    applied, skipped = [], []
    for member in zone.get("rooms", []):
        if member not in rooms:
            skipped.append(member)      # room deleted/renamed out from under the zone
            continue
        try:
            await _apply_action_to_room(member, action, "zone", req.zone_name)
            applied.append(member)
        except Exception:
            log.exception("Zone %r: room %r failed", req.zone_name, member)
            skipped.append(member)
    log.info("Zone %r %s → %d room(s)", req.zone_name, req.type, len(applied))
    publish_event("room", room=None)
    return {"success": True, "applied": applied, "skipped": skipped}


@app.delete("/api/zones/{zone_name}")
async def delete_zone(zone_name: str):
    zones = config.get("zones", {})
    if zone_name not in zones:
        raise HTTPException(404, f"No zone '{zone_name}'")
    del zones[zone_name]
    _express_drop("zone", zone_name)
    save_config(config)
    publish_event("config")
    return {"success": True}


# ─── Safe room rename ───────────────────────────────────────────────────────

# ─── Lightshow endpoints (v3.39.0) ──────────────────────────────────────────

class LightshowRequest(BaseModel):
    """A PATCH, not a replacement: every field is optional and only the ones
    present are written. The panel auto-saves each control as you touch it (no
    Save button anywhere else in this app), so a full-object POST would race
    itself and clobber the field you changed a moment ago."""
    room: str
    enabled: Optional[bool] = None
    pattern: Optional[str] = None
    interval_s: Optional[int] = None
    brightness: Optional[int] = None
    segments: Optional[bool] = None
    segmented: Optional[str] = None
    source: Optional[str] = None
    palettes: Optional[list] = None
    colors: Optional[list] = None
    color_order: Optional[list] = None
    exclude: Optional[list] = None
    direction: Optional[str] = None
    axis: Optional[str] = None
    groups: Optional[int] = None
    rest: Optional[str] = None
    rest_pct: Optional[int] = None
    swaps: Optional[int] = None
    tail: Optional[int] = None
    band: Optional[int] = None


def _lightshow_status(room_name: str) -> dict:
    """One room's show plus everything the editor needs to explain itself: how
    many cells it will animate, what a step costs, and therefore why the
    interval it is actually using may be longer than the one you asked for."""
    show = _lightshow_cfg(room_name)
    rt = _lightshow_runtime.get(room_name) or {}
    geometry = _lightshow_geometry(room_name)
    held: list = []
    cells = _lightshow_cells(room_name, show, held)
    colors, label = _lightshow_pool(room_name, show, dict(rt))
    cost = _lightshow_step_cost(cells, len(colors) or 1)
    return {
        **show,
        "room": room_name,
        "running": lightshow_running(room_name),
        # The ROOM's excluded lights (v3.59.0), which the show leaves out too.
        "room_excluded": sorted(_room_excluded(room_name)),
        # Segmented lights sitting this show out, keeping the scene (v3.56.0).
        # Named so both panels can say WHICH lights hold still rather than
        # leaving a light that never moves to read as broken.
        "held": held,
        # The room's SHAPE, and therefore which patterns it's offered. A line has
        # ends and a direction; a floor plan has a middle and two axes; a room
        # with no layout has neither, so it only gets the position-blind ones.
        "geometry": geometry,
        "patterns": [p["key"] for p in lightshow.patterns_for(geometry)],
        # What will really run — see _lightshow_pattern for why these can differ.
        "effective_pattern": _lightshow_pattern(show, geometry),
        "cells": len(cells),
        "segment_cells": sum(1 for c in cells if c["kind"] == "segment"),
        # `pool` is what the show actually paints from, in role order; the
        # panel labels pool[0] as the background. `palette_colors` is the same
        # palette unordered, so the editor can offer the untouched set.
        "pool": [list(c) for c in colors],
        "palette_colors": [list(c) for c in _lightshow_palette(room_name, show, dict(rt))[0]],
        "has_roles": lightshow.has_roles(_lightshow_pattern(show, geometry)),
        "palette": rt.get("palette") or label,
        "step": rt.get("step"),
        "step_seconds": round(cost, 1),
        # How hard this show leans on the hardware, stated rather than discovered.
        # A light is written at most once per step, so this is the upper bound per
        # light per day — the number that matters for a Zigbee bulb, and the one
        # whose absence let a show do 924 writes to an outdoor bulb unnoticed.
        "writes_per_light_per_day": round(
            86400 / max(1, _lightshow_interval(show, cells, len(colors) or 1))),
        "hue_cells": sum(1 for c in cells if c["kind"] == "hue"),
        "min_interval_s": _lightshow_floor(cells, len(colors) or 1),
        "effective_interval_s": _lightshow_interval(show, cells, len(colors) or 1),
        "next_at": int(rt["next_at"] * 1000) if rt.get("next_at") else None,
    }


@app.get("/api/lightshow")
async def get_lightshows():
    """Every room's show, plus the pattern catalog. The catalog is served rather
    than duplicated in JS so the labels and blurbs can't drift from the math."""
    names = set(config.get("rooms", {}).keys()) | set((config.get("lightshows", {}) or {}).keys())
    return {
        "patterns": lightshow.PATTERNS,
        "shows": {name: _lightshow_status(name) for name in sorted(names)},
    }


_LIGHTSHOW_PREVIEWS: Optional[dict] = None


@app.get("/api/lightshow/previews")
async def get_lightshow_previews():
    """Each pattern's little animated preview: `{key: {"2"|"3"|"4": frames}}`,
    where a frame is `[color_index, level]` per cell (v3.56.0).

    Its own endpoint, fetched once per page load, because GET /api/lightshow is
    re-read on every frame of every running show and this never changes. Built
    from `lightshow.plan_frame` itself, so it cannot drift from the real thing.
    Keyed by palette size so the browser can draw it in the look's own colors."""
    global _LIGHTSHOW_PREVIEWS
    if _LIGHTSHOW_PREVIEWS is None:
        _LIGHTSHOW_PREVIEWS = {
            p["key"]: {str(k): lightshow.preview_frames(p["key"], k)
                       for k in lightshow.PREVIEW_PALETTE_SIZES}
            for p in lightshow.PATTERNS
        }
    return {"cells": lightshow.PREVIEW_CELLS, "previews": _LIGHTSHOW_PREVIEWS}


@app.post("/api/lightshow")
async def upsert_lightshow(req: LightshowRequest):
    if req.room not in config.get("rooms", {}):
        raise HTTPException(404, f"Room '{req.room}' not found")
    if req.pattern is not None:
        if req.pattern not in lightshow.PATTERN_KEYS:
            raise HTTPException(400, f"Unknown pattern '{req.pattern}'")
        geo = _lightshow_geometry(req.room)
        if not lightshow.pattern_ok(req.pattern, geo):
            raise HTTPException(
                400, f"Pattern '{req.pattern}' needs a different room layout "
                     f"(this room is '{geo}')")
    if req.source is not None and req.source not in ("current", "palettes", "favorites", "custom"):
        raise HTTPException(400, f"Unknown color source '{req.source}'")
    if req.axis is not None and req.axis not in ("x", "y", "diag"):
        raise HTTPException(400, f"Unknown axis '{req.axis}'")
    if req.segmented is not None and req.segmented not in ("hold", "segments", "whole"):
        raise HTTPException(400, f"Unknown segmented mode '{req.segmented}'")

    shows = config.setdefault("lightshows", {})
    show = shows.setdefault(req.room, {})
    patch = req.model_dump(exclude_none=True)
    patch.pop("room", None)
    if "interval_s" in patch:
        patch["interval_s"] = max(LIGHTSHOW_MIN_INTERVAL_S,
                                  min(LIGHTSHOW_MAX_INTERVAL_S, int(patch["interval_s"])))
    if "brightness" in patch:
        patch["brightness"] = max(1, min(100, int(patch["brightness"])))
    if "colors" in patch:
        patch["colors"] = [[int(v) for v in c[:3]] for c in patch["colors"]
                           if isinstance(c, (list, tuple)) and len(c) >= 3]
    if "color_order" in patch:
        patch["color_order"] = [int(i) for i in patch["color_order"]
                                if isinstance(i, int) and i >= 0]
    # A role order is indices into a SPECIFIC palette, so changing which palette
    # the show draws from invalidates it. Clearing here rather than trying to
    # remap keeps the rule simple and the failure mode obvious.
    if ("color_order" not in patch
            and any(k in patch for k in ("palettes", "source", "colors"))):
        show["color_order"] = []
    was_running = lightshow_running(req.room)
    show.update(patch)
    schedule_save()

    # A running show is restarted on ANY edit, not just on enable: at a
    # 30-second cadence a change you can't see for half a minute reads as a
    # change that didn't take.
    if show.get("enabled"):
        await start_lightshow(req.room)
    elif was_running:
        await stop_lightshow(req.room, "turned off in the panel", persist=False,
                             segments="restore")
    publish_event("lightshow", room=req.room, running=lightshow_running(req.room))
    return {"success": True, "show": _lightshow_status(req.room)}


@app.post("/api/lightshow/step")
async def step_lightshow(req: SceneCancelRequest):
    """Advance a running show one step immediately (the panel's "Next step").
    `SceneCancelRequest` is reused only for its shape — {room} — since the body
    is the same one field."""
    return {"stepped": nudge_lightshow(req.room), "room": req.room}


@app.delete("/api/lightshow/{room_name}")
async def delete_lightshow(room_name: str):
    await stop_lightshow(room_name, "deleted", persist=False)
    removed = (config.get("lightshows", {}) or {}).pop(room_name, None) is not None
    if removed:
        schedule_save()
        publish_event("lightshow", room=room_name, running=False)
    return {"success": removed}


class RoomRenameRequest(BaseModel):
    old_name: str
    new_name: str


@app.post("/api/rooms/rename")
async def rename_room(req: RoomRenameRequest):
    """Rename a room, migrating EVERY room-name-keyed structure and reference so
    nothing is orphaned. (POST /api/rooms upserts by name, so a UI 'rename' there
    would create a new empty room and strand the old one's layout/scenes/etc.)"""
    old, new = req.old_name, req.new_name.strip()
    rooms = config.get("rooms", {})
    if old not in rooms:
        raise HTTPException(404, f"Room '{old}' not found")
    if not new:
        raise HTTPException(400, "New room name is required")
    if new == old:
        return {"success": True}
    if new in rooms:
        raise HTTPException(409, f"A room named '{new}' already exists")

    # A running storm is stopped, not re-keyed (v3.50.0): its tasks, its thunder
    # subscribers and its flash patterns are all bound to the old name, and a
    # storm under a name the UI no longer shows could never be stopped.
    await stop_room_storm(old, "room renamed")

    # Move the key in every room-name-keyed sidecar dict.
    for key in ("rooms", "room_layouts", "room_color_state", "lightning_scenes",
                "room_presets", "room_last_applied", "lightshows", "room_excluded",
                "room_leave_changes"):
        d = config.get(key)
        if isinstance(d, dict) and old in d:
            d[new] = d.pop(old)

    # Repoint references held by value elsewhere.
    for sched in config.get("schedules", []) or []:
        action = sched.get("action") or {}
        if action.get("room") == old:
            action["room"] = new
    for zone in (config.get("zones", {}) or {}).values():
        zone["rooms"] = [new if r == old else r for r in zone.get("rooms", [])]
    _express_rename("room", old, new)

    save_config(config)
    publish_event("config")
    # The config key moved, but a RUNNING lightshow task is keyed by the old
    # name — it would keep painting a room that no longer exists and could never
    # be stopped from the UI. Re-key it by restarting under the new name.
    if lightshow_running(old):
        await stop_lightshow(old, "room renamed", persist=False)
        if (config.get("lightshows", {}) or {}).get(new, {}).get("enabled"):
            await start_lightshow(new)
    return {"success": True, "old_name": old, "new_name": new}


# ─── Room Layout Endpoints ──────────────────────────────────────────────────

@app.get("/api/room-layouts/{room_name}")
async def get_room_layout(room_name: str):
    layouts = config.get("room_layouts", {})
    layout = layouts.get(room_name)
    if not layout:
        raise HTTPException(404, f"No layout for '{room_name}'")
    return layout


@app.post("/api/room-layouts")
async def save_room_layout(req: RoomLayoutRequest):
    if "room_layouts" not in config:
        config["room_layouts"] = {}
    config["room_layouts"][req.room_name] = {
        "grid_size": req.grid_size,
        "mode": req.mode,
        "boundary": req.boundary,
        "devices": req.devices,
        "segments": req.segments,
        "furniture": req.furniture,
        "landmarks": req.landmarks,
    }
    save_config(config)
    # Other open browsers (v3.51.4). None of the settings saves below told them,
    # so a second session kept a stale layout — and could save it back over this.
    publish_event("config")
    return {"success": True}


@app.delete("/api/room-layouts/{room_name}")
async def delete_room_layout(room_name: str):
    layouts = config.get("room_layouts", {})
    if room_name in layouts:
        del layouts[room_name]
        save_config(config)
        publish_event("config")
    return {"success": True}


# ─── Room Scene Preset Endpoints ───────────────────────────────────────────

class RoomPresetsRequest(BaseModel):
    room_name: str
    presets: list  # list of {name, snapshot, created}


@app.get("/api/room-presets/{room_name}")
async def get_room_presets(room_name: str):
    presets = config.get("room_presets", {}).get(room_name, [])
    return {"presets": presets}


@app.post("/api/room-presets")
async def save_room_presets(req: RoomPresetsRequest):
    if "room_presets" not in config:
        config["room_presets"] = {}
    config["room_presets"][req.room_name] = req.presets
    save_config(config)
    publish_event("config")
    return {"success": True}


# ─── Server Control Endpoints ────────────────────────────────────────────────

_server_ref = None  # Set by __main__ to allow clean shutdown


@app.post("/api/server/shutdown")
async def server_shutdown():
    """Shut down the LightEmUp server."""
    async def _do_shutdown():
        await asyncio.sleep(0.5)
        if _server_ref:
            _server_ref.should_exit = True
        else:
            os._exit(0)
    asyncio.create_task(_do_shutdown())
    return {"success": True, "message": "Server shutting down..."}


@app.post("/api/server/restart")
async def server_restart():
    """Restart the server. Under systemd we just exit cleanly and let the
    unit respawn us (requires Restart=always). Standalone we spawn a
    detached child before exiting — flags are platform-specific because
    subprocess.DETACHED_PROCESS only exists on Windows."""
    async def _do_restart():
        await asyncio.sleep(0.5)
        if not os.environ.get("INVOCATION_ID"):
            if sys.platform == "win32":
                subprocess.Popen(
                    [sys.executable, os.path.abspath(__file__)],
                    cwd=os.path.dirname(os.path.abspath(__file__)),
                    creationflags=subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP,
                )
            else:
                subprocess.Popen(
                    [sys.executable, os.path.abspath(__file__)],
                    cwd=os.path.dirname(os.path.abspath(__file__)),
                    start_new_session=True,
                )
            await asyncio.sleep(0.3)
        if _server_ref:
            _server_ref.should_exit = True
        else:
            os._exit(0)
    asyncio.create_task(_do_restart())
    return {"success": True, "message": "Server restarting..."}


@app.get("/api/version")
async def get_version():
    """Return the running build's version + short git hash + commit date."""
    return {
        "version": APP_VERSION,
        "git_hash": GIT_HASH,
        "git_date": GIT_DATE,
        "display": version_string(),
    }


@app.get("/api/logs")
async def get_logs(lines: int = 500, level: Optional[str] = None):
    """Return the most recent log lines from the rotating file set.

    Reads all log files in chronological order (rotated backups + current),
    optionally filters by level (substring match on the level field), and
    returns the tail of *lines* entries — newest last.
    """
    if not LOG_DIR.exists():
        return {"lines": [], "available": 0}

    # Collect log files: current + rotated backups (named server.log.YYYY-...)
    files = sorted(LOG_DIR.glob("server.log*"), key=lambda p: p.stat().st_mtime)
    if not files:
        return {"lines": [], "available": 0}

    # Read everything (logs cap at ~48h of hourly files — small).
    all_lines: list[str] = []
    for f in files:
        try:
            with open(f, encoding="utf-8", errors="replace") as fh:
                all_lines.extend(fh.read().splitlines())
        except Exception as exc:
            log.warning("Failed to read log file %s: %s", f, exc)

    if level:
        wanted = level.upper()
        all_lines = [ln for ln in all_lines if f" {wanted}" in ln[:40]]

    tail = all_lines[-max(1, lines):]
    return {"lines": tail, "available": len(all_lines), "retention_hours": 48}


# ─── Ask: natural-language control (v3.60.0) ────────────────────────────────
# The model and the conversation live in ask.py; the ACTIONS live here, because
# each one is a thin wrapper over a path the buttons already use — so Ask can't
# do anything the app couldn't, and it gets the verifies, records, exclusions and
# light-show rules for free. Every action validates its names against config and
# raises ask.AskError with a usable message rather than guessing, so the model
# can ask the user instead. `source="ask"` honors room exclusions (only
# schedules don't) and shows as an in-app change in "Now showing".

# Four warm whites for a light show started in a room that's off: the RGB a Hue
# bulb renders AT 2200 / 2500 / 2700 / 3000K (same method as the palette pass,
# v3.58.0), so the show trades subtly different warm whites, never orange.
ASK_WARM_WHITES = [(255, 186, 83), (255, 198, 104), (255, 205, 117), (255, 214, 136)]
ASK_SOURCE = "ask"


def _ask_room(name: str) -> str:
    rooms = config.get("rooms", {}) or {}
    want = (name or "").strip().lower()
    for r in rooms:
        if r.lower() == want:
            return r
    raise ask.AskError(f"No room named {name!r}. Rooms: {', '.join(rooms)}.")


def _ask_targets(targets: list) -> list:
    """Room names for a list of room / zone names or "house"."""
    rooms = config.get("rooms", {}) or {}
    zones = config.get("zones", {}) or {}
    out = []
    for t in targets or []:
        want = str(t).strip().lower()
        if want == ask.HOUSE:
            out.extend(rooms)
            continue
        zone = next((z for z in zones if z.lower() == want), None)
        if zone:
            out.extend(r for r in (zones[zone].get("rooms") or []) if r in rooms)
            continue
        out.append(_ask_room(t))
    seen, unique = set(), []
    for r in out:
        if r not in seen:
            seen.add(r)
            unique.append(r)
    if not unique:
        raise ask.AskError("That doesn't match any room or zone.")
    return unique


async def _ask_lights() -> list:
    """Every light that's in a room: {key, name, room, kind, segmented, …}."""
    states = await _hue_states_by_id()
    out = []
    for room_name, room in (config.get("rooms", {}) or {}).items():
        for lid in room.get("hue_light_ids", []):
            key = f"hue:{lid}"
            name = _device_label(key, (states.get(str(lid)) or {}).get("name") or f"Light {lid}")
            out.append({"key": key, "name": name, "room": room_name, "kind": "hue",
                        "light_id": str(lid), "on": bool((states.get(str(lid)) or {}).get("on")),
                        "segmented": False})
        for slug in room.get("govee_devices", []):
            key = f"govee:{slug}"
            mac, info = _gv_info_for_slug(slug)
            sku = (info or {}).get("sku")
            out.append({"key": key, "name": _device_label(key, (info or {}).get("name") or slug),
                        "room": room_name, "kind": "govee", "slug": slug, "mac": mac or slug,
                        "ip": (info or {}).get("ip") or gv_ip_for_slug(slug),
                        "segmented": (gv_scene_address(slug, sku) == "segments"
                                      and gv_segment_count(slug, sku) > 1)})
        for slug in room.get("kasa_devices") or []:          # v3.73.0: On/Off only
            out.append({"key": f"kasa:{slug}", "name": _kasa_name(slug), "room": room_name,
                        "kind": "kasa", "slug": slug, "on": bool(_kasa_state.get(slug)),
                        "segmented": False})
        for slug in room.get("aidot_devices") or []:         # v3.76.0
            out.append({"key": f"aidot:{slug}", "name": _aidot_name(slug), "room": room_name,
                        "kind": "aidot", "slug": slug,
                        "on": bool((_aidot_state.get(slug) or {}).get("on")),
                        "segmented": False})
    return out


# Light kinds a palette or a scoped paint can't place a color on: Kasa never has
# a color. AiDot lights joined scene plans in v3.77.0, so they take palettes, but
# light shows still know only Hue and Govee.
_ASK_NO_PALETTE = ("kasa",)
_ASK_NO_SHOW = ("kasa", "aidot")


def _ask_pick_light(lights: list, name: str, room: Optional[str] = None) -> dict:
    want = (name or "").strip().lower()
    pool = [l for l in lights if room is None or l["room"] == room]
    hits = [l for l in pool if l["name"].lower() == want]
    if len(hits) == 1:
        return hits[0]
    if len(hits) > 1:
        raise ask.AskError(f"More than one light is called {name!r} "
                           f"(in {', '.join(sorted({l['room'] for l in hits}))}) — which one?")
    names = ", ".join(l["name"] for l in pool)
    raise ask.AskError(f"No light named {name!r}{' in ' + room if room else ''}. Lights: {names}.")


def _ask_room_is_on(room_name: str, lights: list) -> bool:
    mine = [l for l in lights if l["room"] == room_name]
    hue = [l for l in mine if l["kind"] == "hue"]
    if hue:
        return any(l["on"] for l in hue)     # the bridge is authoritative
    entry = (config.get("room_last_applied", {}) or {}).get(room_name) or {}
    if not entry:
        return False
    if entry.get("kind") == "power":
        # Records from before `on` existed say it only in the label, the same
        # fallback "Set here" uses.
        on = entry.get("on")
        return ("off" not in (entry.get("label") or "").lower()) if on is None else bool(on)
    return True


async def _ask_set_power(targets: list, on: bool, except_rooms: Optional[list] = None,
                         except_lights: Optional[list] = None) -> str:
    rooms = _ask_targets(targets)
    skip = {_ask_room(r) for r in (except_rooms or [])}
    # Lights this command leaves exactly as they are, in the same step (v3.73.1).
    leave, leave_names = [], []
    if except_lights:
        lights = [l for l in await _ask_lights() if l["room"] in rooms]
        for name in except_lights:
            l = _ask_pick_light(lights, name)
            leave.append(l["key"])
            leave_names.append(l["name"])
    kept = f", left {', '.join(leave_names)} as it is" if leave_names else ""
    whole_house = any(str(t).strip().lower() == ask.HOUSE for t in targets) and not skip
    if whole_house:
        await control_all(AllControlRequest(on=bool(on), leave=leave))
        return f"Every light {'on' if on else 'off'}{kept}"
    done = [r for r in rooms if r not in skip]
    for r in done:
        await control_room(RoomStateRequest(room_name=r, on=bool(on), leave=leave))
    left = f" (left {', '.join(sorted(skip))} alone)" if skip else ""
    return f"{', '.join(done)} {'on' if on else 'off'}{left}{kept}"


async def _ask_level(room_name: str, keys: Optional[set] = None) -> Optional[int]:
    """The level a room (or just `keys` in it) is showing now, in percent, or None
    when it's off or nothing reports one. A new look asked for with no level keeps
    this one (v3.68.6): "living room 60%", then "a Halloween scene" used to jump
    back to 100%. Hue lights are read from the bridge; a Govee light only says what
    it was last sent. Excluded lights don't count — the look won't touch them."""
    room = (config.get("rooms", {}) or {}).get(room_name) or {}
    skip = _room_excluded(room_name)
    want = lambda k: (keys is None or k in keys) and k not in skip
    hue_states = await _hue_states_by_id()
    hue = [hue_states.get(str(lid)) or {} for lid in room.get("hue_light_ids", [])
           if want(f"hue:{lid}")]
    levels = [round(int(s.get("brightness") or 0) * 100 / 254) for s in hue
              if s.get("on") and s.get("reachable", True)]
    if not levels and not any(s.get("on") for s in hue):
        dev = config.get("device_state", {}) or {}
        for slug in room.get("govee_devices", []):
            d = dev.get(f"govee:{slug}") or {}
            if want(f"govee:{slug}") and d.get("on") is not False and d.get("brightness") is not None:
                levels.append(int(d["brightness"]))
    if not levels:
        return None
    return max(1, min(100, round(sum(levels) / len(levels))))


async def _ask_level_for(room_name: str, brightness: Optional[int],
                         keys: Optional[set] = None) -> tuple:
    """(level, kept): the level asked for, else the one showing, else 100."""
    if brightness is not None:
        return max(1, min(100, int(brightness))), False
    now = await _ask_level(room_name, keys)
    return (now, True) if now is not None else (100, False)


def _ask_levels_note(levels: dict) -> str:
    """" at 40%", or per room when they differ, so the result says the level used
    and the model can't report a level it didn't set."""
    vals = set(levels.values())
    if len(vals) == 1:
        return f" at {vals.pop()}%"
    return " (" + ", ".join(f"{r} at {b}%" for r, b in levels.items()) + ")"


def _ask_light_is_on(l: dict) -> bool:
    """Is this light on right now, as far as the Pi knows? Hue: the bridge's on flag.
    Govee: device_state, which the background status check keeps current with
    what the light itself reports. Kasa: its last read."""
    if l["kind"] == "govee":
        return ((config.get("device_state", {}) or {}).get(l["key"]) or {}).get("on") is True
    return bool(l.get("on"))


async def _ask_lit(rooms: list) -> tuple:
    """(keys, names) of the lights in these rooms that are on now. For "turn on
    the ones that are off, leave the rest" (v3.74.1): those are left out of the
    command, so a look already on stays exactly as it is."""
    lit = [l for l in await _ask_lights() if l["room"] in rooms and _ask_light_is_on(l)]
    return frozenset(l["key"] for l in lit), [l["name"] for l in lit]


def _ask_lit_note(names: list) -> str:
    return f" (left {', '.join(names)} as they were: already on)" if names else ""


async def _ask_set_white(targets: list, kelvin: int, brightness: Optional[int] = None,
                         only_off: bool = False) -> str:
    rooms = _ask_targets(targets)
    k, levels = max(2000, min(6500, int(kelvin))), {}
    leave, lit_names = await _ask_lit(rooms) if only_off else (frozenset(), [])
    for r in rooms:
        levels[r], _ = await _ask_level_for(r, brightness)
        await _apply_room_white(r, k, levels[r], source=ASK_SOURCE, source_detail="Ask",
                                leave=leave)
    return (f"{', '.join(rooms)} to {k}K{_ask_levels_note(levels)}" + _ask_lit_note(lit_names)
            + _ask_excluded_note(rooms))


async def _ask_set_color(targets: list, red: int, green: int, blue: int,
                         brightness: Optional[int] = None, only_off: bool = False) -> str:
    rooms = _ask_targets(targets)
    rgb = tuple(max(0, min(255, int(v))) for v in (red, green, blue))
    leave, lit_names = await _ask_lit(rooms) if only_off else (frozenset(), [])
    for r in rooms:
        if brightness is None:
            # No level asked for: keep the room's own, as the Controls color does.
            await control_room(RoomStateRequest(room_name=r, on=True, r=rgb[0], g=rgb[1], b=rgb[2],
                                                leave=list(leave)))
        else:
            await _apply_room_color(r, *rgb, max(1, min(100, int(brightness))),
                                    source=ASK_SOURCE, source_detail="Ask", leave=leave)
    return (f"{', '.join(rooms)} to {rgb_to_hex_str(rgb)}" + _ask_lit_note(lit_names)
            + _ask_excluded_note(rooms))


async def _ask_set_brightness(targets: list, brightness: int) -> str:
    rooms = _ask_targets(targets)
    b = max(1, min(100, int(brightness)))
    for r in rooms:
        await control_room(RoomStateRequest(room_name=r, brightness=b))
    return f"{', '.join(rooms)} to {b}%" + _ask_excluded_note(rooms)


def _ask_room_palette_name(room_name: str) -> Optional[str]:
    """The library palette a room is showing, if its record says one — so "a
    different fall scene" doesn't draw the one already on."""
    label = ((config.get("room_last_applied", {}) or {}).get(room_name) or {}).get("label") or ""
    name = label.rsplit("·", 1)[-1].strip() if "·" in label else label.strip()
    return name if name and palettes.by_name(name) else None


def _ask_swatch_hex(entry: dict) -> str:
    """A room record's colors as hex, so the model can match or avoid them."""
    if entry.get("kelvin") and not entry.get("swatches"):
        return f"white {int(entry['kelvin'])}K"
    return ", ".join(rgb_to_hex_str(c) for c in (entry.get("swatches") or [])[:8])


async def _ask_apply_palette(targets: list, palette: Optional[str] = None,
                             category: Optional[str] = None, preset: Optional[str] = None,
                             brightness: Optional[int] = None, lights: Optional[list] = None,
                             colors: Optional[list] = None, only_off: bool = False) -> str:
    rooms = _ask_targets(targets)
    picked = []
    if only_off and not lights:
        # Only the lights that are off (v3.74.1): exactly "these lights", so the
        # same scoped path below; the ones already on are never in the plan.
        off = [l for l in await _ask_lights()
               if l["room"] in rooms and l["kind"] not in _ASK_NO_PALETTE and not _ask_light_is_on(l)]
        if not off:
            return f"Every light in {', '.join(rooms)} is already on; nothing changed."
        lights = [l["name"] for l in off]
    if lights:
        # Named lights only: each must be in one of the target rooms. The rest of
        # the room is left exactly as it is (a scoped apply, like the light card's
        # scene panel), so nothing is re-dealt and the room's record stays put.
        # A Kasa switch has no color to paint (v3.73.0).
        catalog = [l for l in await _ask_lights() if l["room"] in rooms and l["kind"] not in _ASK_NO_PALETTE]
        picked = [_ask_pick_light(catalog, n) for n in lights]
    if sum(1 for v in (palette, category, preset, colors) if v) != 1:
        raise ask.AskError("Give exactly one of palette, category, preset or colors.")
    if colors:
        # The model chooses the colors; WHERE each goes is the engine's job — the
        # same dealer a "My Colors" schedule uses, which keeps neighbors apart,
        # follows a line's physical order and runs colors along a segmented light.
        parsed, kelvins = [], {}
        for c in colors:
            h = str(c).strip().lstrip("#")
            white = re.fullmatch(r"(\d{4})[Kk]", h)
            if white:                      # "2700K": a real white (v3.81.0)
                k = max(2000, min(6500, int(white[1])))
                parsed.append(tuple(kelvin_to_rgb(k)))
                kelvins[parsed[-1]] = k
                continue
            if len(h) != 6 or any(ch not in "0123456789abcdefABCDEF" for ch in h):
                raise ask.AskError(f"{c!r} isn't a #RRGGBB color or a white like 2700K.")
            parsed.append((int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)))
        chosen = {"name": "My Colors", "category": "custom", "featured": False,
                  "colors": parsed, "kelvins": kelvins}
    elif palette:
        chosen = palettes.by_name(palette) or next(
            (p for p in palettes.PALETTES if p["name"].lower() == palette.strip().lower()), None)
        if not chosen:
            raise ask.AskError(f"No palette named {palette!r}.")
    elif category:
        cat = next((c for c in palettes.CATEGORIES if c.lower() == category.strip().lower()), None)
        pool = palettes.in_category(cat) if cat else []
        if not pool:
            raise ask.AskError(f"No palette category {category!r}. "
                               f"Categories: {', '.join(palettes.CATEGORIES)}.")
        # "A different <season> scene": never the palette the room already shows.
        chosen = palettes.pick(pool, avoid=_ask_room_palette_name(rooms[0]))
    else:
        found = presets.find(preset)
        if not found:
            raise ask.AskError(f"No team, college or country called {preset!r}.")
        chosen = {"name": found[1]["name"], "colors": found[1]["colors"]}
    levels = {}
    if picked:
        done = []
        for r in rooms:
            keys = {l["key"] for l in picked if l["room"] == r}
            if not keys:
                continue
            # Those lights' own level if they report one, else the room's.
            b, kept = await _ask_level_for(r, brightness, keys)
            if brightness is None and not kept:
                b, _ = await _ask_level_for(r, None)
            levels[r] = b
            req = _build_palette_scene(r, chosen, b)
            if req is None:
                raise ask.AskError(f"{r} has no lights a palette can use.")
            room_keys = _room_light_keys(r)
            _filter_plan_excluded(req, room_keys - keys)
            req.scope = next(iter(keys)) if len(keys) == 1 else f"{r}|ask|{'+'.join(sorted(keys))}"
            req.label, req.source, req.source_detail = f"Palette · {chosen['name']}", ASK_SOURCE, "Ask"
            await scene_room_apply(req)
            done.extend(l["name"] for l in picked if l["room"] == r)
        return (f"{', '.join(done)} to {chosen['name']}{_ask_levels_note(levels)} "
                "(rest of the room unchanged)")
    # One palette for every room, like a zone schedule: a coherent look, not a
    # different random pick per room. Each room keeps its own level unless one was asked.
    for r in rooms:
        levels[r], _ = await _ask_level_for(r, brightness)
        await _apply_room_palette(r, chosen, levels[r], source=ASK_SOURCE, source_detail="Ask")
    return (f"{', '.join(rooms)} to {chosen['name']}{_ask_levels_note(levels)}"
            + _ask_excluded_note(rooms))


# ─── Paint: colors on named lights, no AI (v3.74.0) ───────────────────────

class PaintRequest(BaseModel):
    """`tools/paint.py`'s endpoint: Ask's "these lights, these colors" path with
    no model in between, so trying a palette someone describes costs nothing and
    saves nothing. Give `lights` (names, as Ask matches them) and/or `room`;
    `room` alone paints the whole room. Exactly one of `colors` / `palette`."""
    lights: list[str] = []
    room: Optional[str] = None
    colors: list[str] = []            # "#RRGGBB"
    palette: Optional[str] = None     # a library palette by exact name
    brightness: Optional[int] = None  # omitted = keep the level they're at


@app.post("/api/paint")
async def paint(req: PaintRequest):
    """Deal colors onto lights with the scheduler's dealer: neighbors differ,
    a line follows its physical order, a segmented light runs them along its
    segments, fixtures stay apart and the Govee color calibration applies.
    Named lights are a scoped apply (the room's "Now showing" is left alone,
    like Ask's); a whole room is recorded like any palette."""
    if bool(req.colors) == bool(req.palette):
        raise HTTPException(400, "give exactly one of colors or palette")
    if not req.lights and not req.room:
        raise HTTPException(400, "give lights, a room, or both")
    if req.colors:
        parsed = []
        for c in req.colors:
            h = str(c).strip().lstrip("#")
            if len(h) != 6 or any(ch not in "0123456789abcdefABCDEF" for ch in h):
                raise HTTPException(400, f"{c!r} isn't a #RRGGBB color")
            parsed.append((int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)))
        chosen = {"name": "My Colors", "category": "custom", "featured": False, "colors": parsed}
    else:
        chosen = palettes.by_name(req.palette) or next(
            (p for p in palettes.PALETTES if p["name"].lower() == req.palette.strip().lower()), None)
        if not chosen:
            raise HTTPException(400, f"no palette named {req.palette!r}")
    try:
        room = _ask_room(req.room) if req.room else None
        catalog = [l for l in await _ask_lights()
                   if l["kind"] not in _ASK_NO_PALETTE and (room is None or l["room"] == room)]
        picked = [_ask_pick_light(catalog, n) for n in req.lights]
    except ask.AskError as e:
        raise HTTPException(400, str(e))
    level = lambda r, keys=None: _ask_level_for(r, req.brightness, keys)

    if not picked:
        b, _ = await level(room)
        if not await _apply_room_palette(room, chosen, b, source="app", source_detail="paint"):
            raise HTTPException(400, f"{room} has no lights a palette can use")
        plan = _build_palette_scene(room, chosen, b)   # for the duration estimate only
        calls = sum(len(d.groups) for d in (plan.cloud if plan else []))
        return {"painted": [room], "levels": {room: b}, "colors": chosen["colors"],
                "cloud_calls": calls}

    levels, calls = {}, 0
    for r in dict.fromkeys(l["room"] for l in picked):
        keys = {l["key"] for l in picked if l["room"] == r}
        b, kept = await level(r, keys)
        if req.brightness is None and not kept:
            b, _ = await level(r)
        levels[r] = b
        plan = _build_palette_scene(r, chosen, b)
        if plan is None:
            raise HTTPException(400, f"{r} has no lights a palette can use")
        room_keys = _room_light_keys(r)
        _filter_plan_excluded(plan, room_keys - keys)
        plan.scope = next(iter(keys)) if len(keys) == 1 else f"{r}|paint|{'+'.join(sorted(keys))}"
        plan.label, plan.source, plan.source_detail = f"Palette · {chosen['name']}", "app", "paint"
        calls += sum(len(d.groups) for d in plan.cloud)
        await scene_room_apply(plan)
    return {"painted": [l["name"] for l in picked], "levels": levels,
            "colors": chosen["colors"], "cloud_calls": calls}


async def _ask_start_light_show(room: str, mode: Optional[str] = None) -> str:
    room_name = _ask_room(room)
    # A look applied a moment ago in the same request is still filling in, and its
    # record is written only when it lands. Started now, the show would take the
    # PREVIOUS look's colors and fight the new one for the lights (v3.80.1).
    await _ask_wait_for_apply(room_name)
    key = (mode or "walk").strip().lower()
    if key not in lightshow.PATTERN_KEYS:
        raise ask.AskError(f"No light show mode {mode!r}.")
    name = next(p["name"] for p in lightshow.PATTERNS if p["key"] == key)
    if lightshow_running(room_name):
        if _lightshow_cfg(room_name).get("pattern") == key:
            return f"{room_name}: the {name} light show is already running"
        await upsert_lightshow(LightshowRequest(room=room_name, pattern=key))
        return f"{room_name}: light show switched to {name}"
    lights = await _ask_lights()
    # Segmented lights hold still by default and excluded lights are left out, so
    # a room of nothing else has nothing to move. Say so rather than start a show
    # that stops itself.
    mine = [l for l in lights if l["room"] == room_name and l["kind"] not in _ASK_NO_SHOW]
    held = _lightshow_cfg(room_name).get("segmented", "hold") == "hold"
    movable = [l for l in mine if l["key"] not in _room_excluded(room_name)
               and not (held and l["segmented"])]
    if mine and not movable:
        raise ask.AskError(
            f"Every light in {room_name} is segmented or excluded, and segmented lights "
            "hold still in light shows, so there's nothing to move. That can be changed "
            "in the room's Light Show panel.")
    colors, _ = _room_current_colors(room_name)
    if _ask_room_is_on(room_name, lights) and colors:
        await _animate_current(room_name, key)
        return f"{room_name}: {name} light show started on what it's showing"
    # Off (or nothing animatable on): warm whites at 100%, then the show — started
    # by the apply itself once it completes, the same as "Apply & Start Light Show".
    req = _build_palette_scene(room_name, {"name": "Warm whites", "colors": ASK_WARM_WHITES}, 100)
    if req is None:
        raise ask.AskError(f"{room_name} has no lights a light show can use.")
    req.label, req.source, req.source_detail, req.animate = "Warm whites", ASK_SOURCE, "Ask", key
    await _start_scene_apply(req)
    return f"{room_name}: warm whites at 100%, then the {name} light show"


async def _ask_stop_light_show(room: Optional[str] = None) -> str:
    if room:
        room_name = _ask_room(room)
        if not lightshow_running(room_name):
            return f"No light show is running in {room_name}"
        await stop_lightshow(room_name, "stopped via Ask", segments="restore")
        return f"{room_name}: light show stopped"
    running = [r for r in (config.get("rooms", {}) or {}) if lightshow_running(r)]
    if not running:
        return "No light show is running"
    if len(running) > 1:
        raise ask.AskError(f"Light shows are running in {', '.join(running)} — which one?")
    await stop_lightshow(running[0], "stopped via Ask", segments="restore")
    return f"{running[0]}: light show stopped"


async def _ask_exclude_lights(room: str, lights: list, excluded: bool) -> str:
    room_name = _ask_room(room)
    # A Kasa switch follows the room's power only, so there's no look to exclude
    # it from: say so instead of failing (v3.74.1). A failed exclusion used to
    # leave the model running the look without it.
    catalog = await _ask_lights()
    every = [_ask_pick_light(catalog, n, room_name) for n in lights]
    switches = [l["name"] for l in every if l["kind"] == "kasa"]
    picked = [l for l in every if l["kind"] != "kasa"]
    note = (f" ({', '.join(switches)}: a switch, only turned on or off, never given a look)"
            if switches else "")
    if not picked:
        return f"{room_name}: nothing to exclude{note}"
    for l in picked:
        await room_exclude(RoomExcludeRequest(room_name=room_name, key=l["key"],
                                              excluded=bool(excluded)))
    names = ", ".join(l["name"] for l in picked)
    return f"{room_name}: {names} {'excluded' if excluded else 'included again'}{note}"


async def _ask_release_exclusions(room: str) -> str:
    room_name = _ask_room(room)
    await room_exclude_clear(RoomExcludeClearRequest(room_name=room_name))
    return f"{room_name}: every light follows the room again"


async def _ask_control_light(light: str, on: Optional[bool] = None, red: Optional[int] = None,
                             green: Optional[int] = None, blue: Optional[int] = None,
                             kelvin: Optional[int] = None, brightness: Optional[int] = None) -> str:
    l = _ask_pick_light(await _ask_lights(), light)
    rgb = None
    if red is not None or green is not None or blue is not None:
        rgb = tuple(max(0, min(255, int(v or 0))) for v in (red, green, blue))
    if rgb is None and kelvin is None and brightness is None and on is None:
        raise ask.AskError("Say what to do with the light: on, off, a color, a white or a level.")
    turn_on = on if on is not None else (True if (rgb or kelvin) else None)
    if l["kind"] == "kasa":
        # A switch has no color, white or level, only power.
        if turn_on is None:
            raise ask.AskError(f"{l['name']} is a switch: it only turns on and off.")
        if not await _kasa_switch(l["slug"], bool(turn_on), "Ask"):
            raise ask.AskError(f"{l['name']} didn't answer on the network.")
        publish_event("kasa")
        extra = " (it's a switch, so on/off only)" if (rgb or kelvin or brightness is not None) else ""
        return f"{l['name']} {'on' if turn_on else 'off'}{extra}"
    if l["kind"] == "aidot":
        if not await _aidot_send(l["slug"], on=turn_on,
                                 brightness=None if brightness is None else max(1, min(100, int(brightness))),
                                 color=rgb, kelvin=None if kelvin is None else int(kelvin), why="Ask"):
            raise ask.AskError(f"{l['name']} didn't answer on the network.")
        publish_event("aidot")
    elif l["kind"] == "hue":
        await control_hue_light(HueLightStateRequest(
            light_id=l["light_id"], on=turn_on,
            brightness=None if brightness is None else max(1, min(254, round(int(brightness) * 254 / 100))),
            r=rgb[0] if rgb else None, g=rgb[1] if rgb else None, b=rgb[2] if rgb else None,
            color_temp=None if kelvin is None else max(153, min(500, round(1_000_000 / int(kelvin))))))
    else:
        if not l.get("ip"):
            raise ask.AskError(f"{l['name']} hasn't been seen on the network.")
        await control_govee(GoveeCommandRequest(
            ip=l["ip"], mac=l["mac"], on=turn_on,
            brightness=None if brightness is None else max(1, min(100, int(brightness))),
            r=rgb[0] if rgb else None, g=rgb[1] if rgb else None, b=rgb[2] if rgb else None,
            color_temp_kelvin=None if kelvin is None else int(kelvin)))
    what = ("off" if turn_on is False else
            rgb_to_hex_str(rgb) if rgb else f"{int(kelvin)}K" if kelvin else
            f"{int(brightness)}%" if brightness is not None else "on")
    return f"{l['name']} {what}"


def rgb_to_hex_str(rgb) -> str:
    return "#%02X%02X%02X" % tuple(int(v) for v in rgb)


# ── One color of a look (v3.79.0) ────────────────────────────────────────────
# "The green at 20%, the red as it is." Ask could only set a segmented light's
# one level, so it did the Hue lights and said the Hex, Globe and Rope lights
# couldn't be adjusted by color. They can: a segment's level rides in its COLOR
# (color x share^(1/gamma), the curve _scale_colors uses), re-sent to just those
# segments, one cloud call per color. Nothing extra is stored: a segment's level
# is read back from its color's peak, the way a Hue light's level ignores how
# dark the color it was given is.
_SEG_DIM_GAMMA = 2.2


def _seg_level(rgb, device_level: int) -> int:
    """What a segment showing `rgb` on a light at `device_level` amounts to, 0-100."""
    return round((max(rgb) / 255) ** _SEG_DIM_GAMMA * device_level)


def _seg_color(rgb, level: float, device_level: int) -> tuple:
    """`rgb`'s hue at `level` percent, as the color to send a light at `device_level`."""
    peak = max(rgb) or 1
    f = min(1.0, max(0.0, level / max(1, device_level))) ** (1 / _SEG_DIM_GAMMA)
    return tuple(round(c * 255 / peak * f) for c in rgb)


def _ask_hue_rgb(room_name: str, light_id: str, st: dict) -> Optional[tuple]:
    """The color a Hue light is showing, as the RGB it was GIVEN where that's known.
    The bridge reports a pure red as an xy that converts back to orange, so the
    light's own entry in the room's look, then the look's nearest color, come
    before converting. None when it's showing a white."""
    xy = st.get("xy")
    if st.get("color_mode") == "ct" or not xy:
        return None
    rec = (config.get("room_last_applied", {}) or {}).get(room_name) or {}
    dist = lambda a, b: ((a[0] - b[0]) ** 2 + (a[1] - b[1]) ** 2) ** 0.5
    want = ((rec.get("expect_hue") or {}).get(str(light_id)) or {}).get("xy")
    mine = next((h for h in (rec.get("payload") or {}).get("hue") or []
                 if str(h.get("light_id")) == str(light_id) and h.get("r") is not None), None)
    if mine and want and dist(xy, want) < 0.03:
        return (mine["r"], mine["g"], mine["b"])
    near = min(((dist(xy, _rgb_to_hue_xy(*c)[0]), tuple(c)) for c in rec.get("swatches") or []
                if max(c) > 0), default=None)
    if near and near[0] < 0.05:
        return near[1]
    c = _hue_xy_to_rgb(xy, 254)
    return (c["r"], c["g"], c["b"]) if c else None


async def _ask_wait_for_apply(room_name: str):
    """A look still filling in would paint over a change made now, and its segment
    colors aren't all known yet, so let it finish (up to a minute)."""
    mine = {room_name} | _room_light_keys(room_name)
    for _ in range(60):
        if not any(t and not t.done() and (s in mine or s.startswith(f"{room_name}|"))
                   for s, t in list(_scene_tasks.items())):
            return
        await asyncio.sleep(1)
    raise ask.AskError(f"{room_name} is still filling in its last look; try again in a moment.")


async def _ask_change_one_color(targets: list, color: str, brightness: Optional[int] = None,
                                new_color: Optional[str] = None,
                                lights: Optional[list] = None) -> str:
    """Every light, and every segment, showing `color` in these rooms gets a new
    level and/or color; everything else keeps what it shows."""
    rooms = _ask_targets(targets)
    if color not in ask.COLOR_FAMILIES:
        raise ask.AskError(f"color must be one of {', '.join(ask.COLOR_FAMILIES)}.")
    if brightness is None and not new_color:
        raise ask.AskError("Give brightness, new_color, or both.")
    b = None if brightness is None else max(1, min(100, int(brightness)))
    to = None
    if new_color:
        h = str(new_color).strip().lstrip("#")
        if not re.fullmatch(r"[0-9A-Fa-f]{6}", h) or not int(h, 16):
            raise ask.AskError(f"{new_color!r} isn't a #RRGGBB color a light can show.")
        to = tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))
    if lights:
        catalog = [l for l in await _ask_lights() if l["room"] in rooms]
        only = {_ask_pick_light(catalog, n)["key"] for n in lights}
    for r in rooms:
        if lightshow_running(r) or scene_manager.is_active(r):
            what = "light show" if lightshow_running(r) else "lightning storm"
            raise ask.AskError(f"A {what} is running in {r} and moves the colors itself. "
                               "Ask whether to stop it first.")
        await _ask_wait_for_apply(r)

    states = await _hue_states_by_id()
    dev = config.get("device_state", {}) or {}
    done, failed, seen = [], [], set()
    for r in rooms:
        skip = _room_excluded(r)
        segmented = {d["key"]: d for d in _lightshow_segmented_devices(r)}
        rec = (config.get("room_last_applied", {}) or {}).get(r) or {}
        payload = rec.get("payload") if rec.get("kind") == "scene" else None
        payload = payload or {}
        cloud, razer = [], []
        for l in [x for x in await _ask_lights() if x["room"] == r]:
            key = l["key"]
            if l["kind"] == "kasa" or key in skip or (lights and key not in only) \
                    or not _ask_light_is_on(l):
                continue
            seg = segmented.get(key)
            colors = ((segment_state.get(seg["ip"]) or {}).get("colors") or {}) if seg else {}
            if colors:
                level = int(_cal_level(key) or 100)
                fams = {i: ask.color_family(c) for i, c in colors.items()}
                seen.update(f for f in fams.values() if f)
                hit = [i for i in sorted(colors) if fams[i] == color]
                if not hit:
                    continue
                # Brighter than the light's own level: the light goes up, and the
                # segments that aren't changing come down by as much in color.
                top = max(level, b or 0)
                new = {}
                for i, c in colors.items():
                    lv = (max(c) / 255) ** _SEG_DIM_GAMMA * level
                    if i in hit:
                        new[i] = _seg_color(to or c, b if b is not None else lv, top)
                    else:
                        new[i] = tuple(c) if top == level else _seg_color(c, lv, top)
                if top != level:
                    await govee_lan_brightness(seg["ip"], top)
                    segment_state.set_brightness(seg["ip"], top)
                groups = lambda idx: [
                    SceneCloudGroup(segments=[i for i in idx if new[i] == c], r=c[0], g=c[1], b=c[2])
                    for c in dict.fromkeys(new[i] for i in idx)]
                changed = [i for i in sorted(new) if tuple(colors[i]) != new[i]]
                if seg["protocol"] == "razer":
                    razer.append(SceneRazer(
                        ip=seg["ip"], mac=seg["mac"], sku=seg["sku"], brightness=top, label=seg["label"],
                        colors=[list(new.get(i, (0, 0, 0))) for i in range(seg["count"])]))
                    for p in payload.get("razer") or []:
                        if p.get("ip") == seg["ip"]:
                            p.update(colors=razer[-1].colors, brightness=top)
                elif changed:
                    cloud.append(SceneCloudDevice(
                        ip=seg["ip"], sku=seg["sku"], device_mac=seg["mac"], label=seg["label"],
                        unit="panel" if seg["sku"] == "H6061" else "segment", groups=groups(changed)))
                for p in payload.get("cloud") or []:
                    if gv_slug(p.get("device_mac")) == seg["slug"]:
                        was = {i: g.get("color_temp_kelvin") for g in p.get("groups") or []
                               for i in g.get("segments") or []}
                        p["groups"] = [g.model_dump(exclude_none=True) for g in groups(sorted(new))]
                        for g in p["groups"]:     # a white it didn't touch stays a white
                            ks = {was.get(i) if i not in changed else None for i in g["segments"]}
                            if len(ks) == 1 and None not in ks:
                                g["color_temp_kelvin"] = ks.pop()
                for p in payload.get("base_seeds") or []:
                    if gv_slug(p.get("mac")) == seg["slug"]:
                        p["brightness"] = top
                done.append(f"{l['name']} ({len(hit)} of {len(colors)} segments)")
                continue

            # One color for the whole light.
            if l["kind"] == "hue":
                st = states.get(l["light_id"]) or {}
                if not st.get("reachable", True):
                    continue
                rgb, now = _ask_hue_rgb(r, l["light_id"], st), round(int(st.get("brightness") or 254) * 100 / 254)
                fam = ask.color_family(rgb) if rgb else "white"
            elif l["kind"] == "aidot":
                st = _aidot_state.get(l["slug"]) or {}
                c = st.get("color")
                rgb, now = (c["r"], c["g"], c["b"]) if c else None, int(st.get("brightness") or 100)
                fam = ask.color_family(rgb) if rgb else "white"
            else:
                d = dev.get(key) or {}
                rgb = (d["r"], d["g"], d["b"]) if d.get("r") is not None else None
                now = int(d.get("brightness") or 100)
                fam = ask.color_family(rgb) if rgb else ("white" if d.get("color_temp_kelvin") else None)
            if fam:
                seen.add(fam)
            if fam != color:
                continue
            lv = b if b is not None else now
            c = dict(zip(("red", "green", "blue"), to)) if to else {}
            # The level always goes along: a color sent alone takes its level from
            # the color, and a blue would drop to 7%.
            try:
                if l["kind"] == "hue":
                    res = await control_hue_light(HueLightStateRequest(
                        light_id=l["light_id"], on=True, brightness=max(1, round(lv * 254 / 100)),
                        r=to[0] if to else None, g=to[1] if to else None, b=to[2] if to else None))
                    if not res.get("success"):
                        raise ask.AskError("the bridge refused it")
                    exp = (rec.get("expect_hue") or {}).get(l["light_id"])
                    if payload and exp is not None:
                        exp.update(res.get("state") or {})
                else:
                    await _ask_control_light(l["name"], brightness=lv, **c)
            except Exception as e:
                log.warning("One color: %s failed: %s", l["name"], e)
                failed.append(l["name"])
                continue
            field, ident, scale = {"hue": ("hue", "light_id", 254), "aidot": ("aidot", "slug", 100),
                                   "govee": ("govee_whole", "ip", 100)}[l["kind"]]
            mine = l["light_id"] if l["kind"] == "hue" else l["slug"] if l["kind"] == "aidot" else l.get("ip")
            for p in payload.get(field) or []:
                if str(p.get(ident)) == str(mine):
                    p["brightness"] = max(1, round(lv * scale / 100))
                    if to:
                        p.update(r=to[0], g=to[1], b=to[2])
                        p.pop("color_temp", None)
                        p.pop("color_temp_kelvin", None)
            done.append(l["name"])

        if cloud or razer:
            await scene_room_apply(SceneApplyRequest(
                room=r, scope=f"{r}|ask|one color", cloud=cloud, razer=razer, aidot=[],
                label=f"The {color} ones changed", source=ASK_SOURCE, source_detail="Ask"))
        if payload:
            # This IS the room's look now, so "Now showing" doesn't call it someone
            # else's change and "Set here" puts back this version. Undo has the
            # record from before (the snapshot is a deep copy).
            rec["swatches"] = _scene_swatches(SceneApplyRequest(**payload))[:ROOM_SWATCH_LIMIT]
            rec["look_fp"] = _look_fingerprint(payload)
            schedule_save()
            publish_event("config")
    if not done:
        if failed:
            raise ask.AskError(f"{', '.join(failed)} didn't take the change.")
        raise ask.AskError(f"Nothing in {', '.join(rooms)} is showing {color}. Colors showing: "
                           f"{', '.join(sorted(seen)) or 'none known'}.")
    what = " ".join(x for x in (rgb_to_hex_str(to) if to else "", f"at {b}%" if b is not None else "") if x)
    return (f"The {color} ones in {', '.join(rooms)} now {what}: {', '.join(done)}; everything else unchanged"
            + (f". FAILED: {', '.join(failed)}" if failed else "")
            + (" (segments take a few seconds to follow)" if any("segments)" in d for d in done) else "")
            + _ask_excluded_note(rooms))


def _ask_segments_line(key: str, ip) -> str:
    """A segmented light's last-sent colors for Ask's state: "red at 100% on 4 segments"."""
    colors = ((segment_state.get(ip) or {}).get("colors") or {}) if ip else {}
    level, n = int(_cal_level(key) or 100), {}
    for c in colors.values():
        k = (ask.color_family(c) or "dark", _seg_level(c, level))
        n[k] = n.get(k, 0) + 1
    return ", ".join(f"{f} at {lv}% on {k} segments" for (f, lv), k in n.items())


def _ask_excluded_note(rooms: list) -> str:
    """Appended to a room-wide look's result, so the reply can say which lights it
    skipped. An exclusion outlives the request that made it ("leave the hexa
    alone"), and an hour later a look that ignores the hexa reads as broken."""
    names = {}
    for l in _ask_light_names():
        names[l[0]] = l[1]
    bits = []
    for r in rooms:
        keys = sorted(_room_excluded(r))
        if keys:
            bits.append(f"{', '.join(names.get(k, k) for k in keys)} in {r}")
    return f" (left alone because excluded: {'; '.join(bits)})" if bits else ""


def _ask_light_names() -> list:
    """(key, name) for every light in a room, from config alone — no bridge read."""
    out = []
    for room in (config.get("rooms", {}) or {}).values():
        for lid in room.get("hue_light_ids", []):
            out.append((f"hue:{lid}", _device_label(f"hue:{lid}", f"Light {lid}")))
        for slug in room.get("govee_devices", []):
            _, info = _gv_info_for_slug(slug)
            out.append((f"govee:{slug}", _device_label(f"govee:{slug}", (info or {}).get("name") or slug)))
        for slug in room.get("kasa_devices") or []:
            out.append((f"kasa:{slug}", _kasa_name(slug)))
        for slug in room.get("aidot_devices") or []:
            out.append((f"aidot:{slug}", _aidot_name(slug)))
    return out


import copy

# ── Undo: what each room looked like before Ask last changed it ──────────────
# In memory only: an undo is for "that wasn't what I meant", minutes later, not
# for tomorrow. One snapshot per room, taken at the FIRST change a request makes
# to it, so a request that changes a room twice still undoes to before both.
ASK_UNDO_MAX_AGE_S = 2 * 3600
_ask_request = ContextVar("ask_request", default="direct")
_ask_undo: dict = {}          # room → snapshot
_ask_undo_last: dict = {}     # {"req", "rooms", "at"} — the last request that changed something


async def _ask_snapshot(rooms: list):
    req_id = _ask_request.get()
    todo = [r for r in rooms if (_ask_undo.get(r) or {}).get("req") != req_id]
    if not todo:
        return
    states = await _hue_states_by_id()
    for r in todo:
        room = (config.get("rooms", {}) or {}).get(r) or {}
        hue = {}
        for lid in room.get("hue_light_ids", []):
            s = states.get(str(lid))
            if not s or not s.get("reachable", True):
                continue
            st = {"on": bool(s.get("on"))}
            if s.get("brightness"):
                st["bri"] = int(s["brightness"])
            if s.get("color_mode") == "ct" and s.get("color_temp"):
                st["ct"] = int(s["color_temp"])
            elif s.get("xy"):
                st["xy"] = list(s["xy"])
            hue[str(lid)] = st
        dev = config.get("device_state", {}) or {}
        _ask_undo[r] = {
            "req": req_id, "at": time.time(),
            "record": copy.deepcopy((config.get("room_last_applied", {}) or {}).get(r)),
            "excluded": sorted(_room_excluded(r)),
            "show": _lightshow_cfg(r).get("pattern") if lightshow_running(r) else None,
            "storm": scene_manager.is_active(r),
            "hue": hue,
            "govee": {f"govee:{s}": copy.deepcopy(dev.get(f"govee:{s}"))
                      for s in room.get("govee_devices", [])},
        }
    if _ask_undo_last.get("req") != req_id:
        _ask_undo_last.clear()
        _ask_undo_last.update(req=req_id, rooms=[], at=time.time())
    for r in todo:
        if r not in _ask_undo_last["rooms"]:
            _ask_undo_last["rooms"].append(r)


def _ask_rooms_touched(name: str, args: dict) -> list:
    """Which rooms an action is about to change, for the undo snapshot. Best
    effort: a name that doesn't resolve fails in the action itself anyway."""
    try:
        if name in ("set_power", "set_white", "set_color", "set_brightness", "apply_palette",
                    "change_one_color"):
            return _ask_targets(args.get("targets") or [])
        if name in ("start_light_show", "exclude_lights", "release_exclusions", "start_storm"):
            return [_ask_room(args["room"])]
        if name == "stop_light_show":
            return [_ask_room(args["room"])] if args.get("room") else \
                [r for r in (config.get("rooms", {}) or {}) if lightshow_running(r)]
        if name == "stop_storm":
            return [_ask_room(args["room"])] if args.get("room") else scene_manager.get_active_rooms()
        if name == "control_light":
            want = (args.get("light") or "").strip().lower()
            key = next((k for k, n in _ask_light_names() if n.lower() == want), None)
            for r, room in (config.get("rooms", {}) or {}).items():
                if key and (key[4:] in [str(x) for x in room.get("hue_light_ids", [])]
                            or key[6:] in room.get("govee_devices", [])):
                    return [r]
    except Exception:
        pass
    return []


def _ask_with_snapshot(name, fn):
    async def run(**kw):
        rooms = _ask_rooms_touched(name, kw)
        if rooms:
            await _ask_snapshot(rooms)
        return await fn(**kw)
    return run


async def _ask_undo_rooms(room: Optional[str] = None) -> str:
    if room:
        rooms = [_ask_room(room)]
    else:
        rooms = list(_ask_undo_last.get("rooms") or [])
    now = time.time()
    rooms = [r for r in rooms if r in _ask_undo and now - _ask_undo[r]["at"] < ASK_UNDO_MAX_AGE_S]
    if not rooms:
        raise ask.AskError("There's nothing Ask changed recently to put back.")
    ip, username = config.get("hue_bridge_ip"), config.get("hue_username")
    done, partial = [], []
    for r in rooms:
        snap = _ask_undo.pop(r)
        if lightshow_running(r) and not snap["show"]:
            await stop_lightshow(r, "put back via Ask")
        if scene_manager.is_active(r) and not snap["storm"]:
            await stop_room_storm(r, "put back via Ask", restore=False)
        # Exclusions first: the replay below honors them.
        excl = config.setdefault("room_excluded", {})
        if snap["excluded"]:
            excl[r] = list(snap["excluded"])
        else:
            excl.pop(r, None)
        dev_now = config.get("device_state", {}) or {}
        govee_changed = [k for k, v in snap["govee"].items()
                         if v and dev_now.get(k) != v]
        rec = snap["record"] or {}
        kind = rec.get("kind")
        if kind == "scene" and rec.get("payload"):
            # The scene's own payload puts back every light it covers, segments
            # included, so the Hue snapshot isn't needed on top of it.
            payload = _freshen_scene_payload(rec["payload"])
            if payload is not None:
                sreq = SceneApplyRequest(**payload)
                sreq.label = rec.get("label")
                if snap["show"]:
                    sreq.animate = snap["show"]   # restarts once the scene is back
                await _start_scene_apply(sreq)
            done.append(r)
            continue
        if kind in ("white", "color", "power"):
            config.setdefault("room_last_applied", {})[r] = rec
            try:
                await reapply_room(RoomReapplyRequest(room_name=r))
            except HTTPException:
                pass
        # Hue lights back to exactly what the bridge reported before.
        if ip and username:
            for lid, st in snap["hue"].items():
                send = dict(st) if st.get("on") else {"on": False}
                try:
                    if await set_hue_light_state(ip, username, lid, send):
                        record_hue_state(lid, send)
                except Exception:
                    log.warning("Ask undo: Hue %s failed", lid, exc_info=True)
        for key in govee_changed:
            v = snap["govee"][key]
            slug = key.split(":", 1)[1]
            gip = gv_ip_for_slug(slug)
            if not gip:
                continue
            mac, _ = _gv_info_for_slug(slug)
            await control_govee(GoveeCommandRequest(
                ip=gip, mac=mac, on=v.get("on"), brightness=v.get("brightness"),
                r=v.get("r"), g=v.get("g"), b=v.get("b"),
                color_temp_kelvin=None if v.get("r") is not None else v.get("color_temp_kelvin")))
        if snap["show"]:
            await upsert_lightshow(LightshowRequest(room=r, pattern=snap["show"], enabled=True))
        if rec:
            config.setdefault("room_last_applied", {})[r] = rec
        segmented = [l for l in await _ask_lights() if l["room"] == r and l["segmented"]]
        if segmented and kind != "scene":
            partial.append(f"{r} ({', '.join(l['name'] for l in segmented)} can't be put back exactly)")
        done.append(r)
    schedule_save()
    publish_event("config", source=None)
    note = f"; {'; '.join(partial)}" if partial else ""
    return f"Put back {', '.join(done)} as it was before{note}"


# ── Later: "turn off in 20 minutes", "at sunset" ─────────────────────────────
ASK_SCHEDULE_PREFIX = "Ask: "


def _ask_when(in_minutes, at, sun_event, offset_min):
    """→ (datetime, phrase). The scheduler fires in the minute matching HH:MM."""
    from datetime import datetime as _dt, timedelta
    now = _dt.now()
    if sum(1 for v in (in_minutes, at, sun_event) if v not in (None, "")) != 1:
        raise ask.AskError("Give exactly one of in_minutes, at or sun_event.")
    if in_minutes is not None:
        m = int(in_minutes)
        if not 1 <= m <= 24 * 60:
            raise ask.AskError("in_minutes must be between 1 and 1440.")
        when = (now + timedelta(minutes=m)).replace(second=0, microsecond=0)
        if when <= now:
            when += timedelta(minutes=1)
        return when, f"in {m} minutes"
    if at:
        try:
            hh, mm = (int(x) for x in str(at).split(":"))
            when = now.replace(hour=hh, minute=mm, second=0, microsecond=0)
        except Exception:
            raise ask.AskError(f"{at!r} isn't a 24-hour HH:MM time.")
        if when <= now:
            when += timedelta(days=1)
        return when, f"at {when:%H:%M}"
    loc = config.get("location", {}) or {}
    if loc.get("lat") is None:
        raise ask.AskError("Sunrise and sunset need the house's location — set it in Settings → Location.")
    for d in (now.date(), (now + timedelta(days=1)).date()):
        hm = _sun_hhmm(sun_event, d, loc["lat"], loc["lng"], int(offset_min or 0))
        if not hm:
            raise ask.AskError("Couldn't work out the sun times.")
        when = _dt(d.year, d.month, d.day, hm[0], hm[1])
        if when > now:
            off = int(offset_min or 0)
            rel = "" if not off else f" {abs(off)} min {'before' if off < 0 else 'after'}"
            return when, f"{rel.strip()} {sun_event}".strip() + f" ({when:%H:%M})"
    raise ask.AskError("Couldn't work out the sun times.")


async def _ask_schedule_once(target: str, action: str, in_minutes: Optional[int] = None,
                             at: Optional[str] = None, sun_event: Optional[str] = None,
                             offset_min: Optional[int] = 0, kelvin: Optional[int] = None,
                             red: Optional[int] = None, green: Optional[int] = None,
                             blue: Optional[int] = None, brightness: Optional[int] = None,
                             palette: Optional[str] = None, category: Optional[str] = None,
                             colors: Optional[list] = None) -> str:
    want = (target or "").strip().lower()
    zone = next((z for z in (config.get("zones", {}) or {}) if z.lower() == want), None)
    where = {"zone": zone} if zone else {"room": _ask_room(target)}
    b = max(1, min(100, int(brightness if brightness is not None else 100)))
    if action in ("on", "off"):
        act, what = {"type": "power", "on": action == "on"}, f"turn {action}"
    elif action == "white":
        k = max(2000, min(6500, int(kelvin or 2700)))
        act, what = {"type": "white", "kelvin": k, "brightness": b}, f"{k}K at {b}%"
    elif action == "color":
        rgb = {"r": int(red or 0), "g": int(green or 0), "b": int(blue or 0)}
        act, what = {"type": "color", "rgb": rgb, "brightness": b}, rgb_to_hex_str(rgb.values())
    elif action == "palette":
        if palette:
            if not palettes.by_name(palette):
                raise ask.AskError(f"No palette named {palette!r}.")
            act, what = {"type": "palette", "source": "list", "palettes": [palette], "brightness": b}, palette
        elif category:
            cat = next((c for c in palettes.CATEGORIES + ["Featured"] if c.lower() == category.lower()), None)
            if not cat:
                raise ask.AskError(f"No palette category {category!r}.")
            act, what = {"type": "palette", "source": "category", "category": cat, "brightness": b}, f"a {cat} palette"
        else:
            raise ask.AskError("A palette needs palette or category.")
    elif action == "colors":
        parsed = [[int(str(c).lstrip("#")[i:i + 2], 16) for i in (0, 2, 4)] for c in (colors or [])]
        if not parsed:
            raise ask.AskError("colors needs at least one #RRGGBB.")
        act, what = {"type": "colors", "colors": parsed, "brightness": b}, "My Colors"
    else:
        raise ask.AskError(f"Unknown action {action!r} (on, off, white, color, palette, colors).")
    when, phrase = _ask_when(in_minutes, at, sun_event, offset_min)
    name = f"{ASK_SCHEDULE_PREFIX}{zone or where['room']} {what} {phrase}"
    try:
        res = await upsert_schedule(ScheduleRequest(
            name=name, enabled=True,
            trigger={"type": "oneoff", "date": f"{when:%Y-%m-%d}", "time": f"{when:%H:%M}"},
            action={**act, **where}))
    except HTTPException as e:
        raise ask.AskError(f"Couldn't schedule that: {e.detail}")
    day = "" if when.date() == __import__("datetime").date.today() else " tomorrow"
    return f"Scheduled ({res['schedule']['id']}): {zone or where['room']} {what} at {when:%H:%M}{day}. It's in the Schedules tab."


def _ask_pending_schedules() -> list:
    from datetime import datetime as _dt
    now = _dt.now().strftime("%Y-%m-%d %H:%M")
    return [s for s in config.get("schedules", []) or []
            if (s.get("name") or "").startswith(ASK_SCHEDULE_PREFIX) and s.get("enabled")
            and (s.get("trigger") or {}).get("type") == "oneoff"
            and f"{s['trigger'].get('date')} {s['trigger'].get('time')}" >= now]


async def _ask_cancel_scheduled(id: Optional[str] = None) -> str:
    pending = _ask_pending_schedules()
    if id:
        pending = [s for s in pending if s.get("id") == id]
    if not pending:
        raise ask.AskError("There's no pending timer from Ask to cancel.")
    if not id and len(pending) > 1:
        raise ask.AskError("Several are pending: " + "; ".join(
            f"{s['id']}: {s['name'][len(ASK_SCHEDULE_PREFIX):]}" for s in pending) + " — which one?")
    s = pending[-1]
    await delete_schedule(s["id"])
    return f"Cancelled: {s['name'][len(ASK_SCHEDULE_PREFIX):]}"


# ── Lightning storms ─────────────────────────────────────────────────────────
async def _ask_start_storm(room: str) -> str:
    room_name = _ask_room(room)
    try:
        await start_lightning(LightningStartRequest(room_name=room_name))
    except HTTPException as e:
        raise ask.AskError(str(e.detail))
    return f"{room_name}: lightning storm started (the Stop button is at the bottom of the app)"


async def _ask_stop_storm(room: Optional[str] = None) -> str:
    active = scene_manager.get_active_rooms()
    if room:
        rooms = [_ask_room(room)]
        if rooms[0] not in active:
            return f"No storm is running in {rooms[0]}"
    elif not active:
        return "No storm is running"
    elif len(active) > 1:
        raise ask.AskError(f"Storms are running in {', '.join(active)} — which one, or all?")
    else:
        rooms = list(active)
    for r in rooms:
        await stop_room_storm(r, "stopped via Ask")
    return f"{', '.join(rooms)}: storm stopped"


async def _ask_context() -> dict:
    """What the model knows about the house. `layout` changes rarely and sits in
    the cached system prompt; `state` is read fresh for every request."""
    lights = await _ask_lights()
    rooms = config.get("rooms", {}) or {}
    zones = config.get("zones", {}) or {}
    lines = ["THE HOUSE", "Rooms and their lights:"]
    for r in rooms:
        mine = [l for l in lights if l["room"] == r]
        desc = ", ".join(f"{l['name']} ({l['kind']}{', segmented' if l['segmented'] else ''})"
                         for l in mine) or "no lights"
        lines.append(f"- {r}: {desc}")
    if zones:
        lines.append("Zones (groups of rooms):")
        for z, v in zones.items():
            lines.append(f"- {z}: {', '.join(v.get('rooms') or [])}")
    lines.append("Palettes by category (exact names):")
    for cat in palettes.CATEGORIES:
        lines.append(f"- {cat}: {', '.join(p['name'] for p in palettes.in_category(cat))}")
    for kind, label in (("teams", "Teams"), ("ncaa", "Colleges"), ("flags", "Countries")):
        names = [e["name"] for e in presets.PRESETS.get(kind, [])]
        if names:
            lines.append(f"{label} (exact names): {', '.join(names)}")
    lines.append("Light show modes:")
    for p in lightshow.PATTERNS:
        lines.append(f"- {p['key']} ({p['name']}): {p['blurb']}")
    layout = "\n".join(lines)

    from datetime import datetime as _dt
    state = [f"Now: {_dt.now():%A %H:%M}"]
    excluded = config.get("room_excluded", {}) or {}
    last = config.get("room_last_applied", {}) or {}
    names = {l["key"]: l["name"] for l in lights}
    hue_states = await _hue_states_by_id()
    dev = config.get("device_state", {}) or {}
    storms = set(scene_manager.get_active_rooms())

    def light_line(l):
        if l["kind"] == "kasa":
            st = _kasa_state.get(l["slug"])
            return f"{l['name']}: switch (on/off only), {'unknown' if st is None else 'on' if st else 'off'}"
        if l["kind"] == "aidot":
            # The light's own report (status check) or what was last sent to it.
            s = _aidot_state.get(l["slug"]) or {}
            if s.get("on") is None:
                return f"{l['name']}: not known (no room palettes or light shows; control it by name)"
            if not s["on"]:
                return f"{l['name']}: off"
            c = s.get("color")
            look = (rgb_to_hex_str((c["r"], c["g"], c["b"])) if c
                    else f"white {s['color_temp']}K" if s.get("color_temp") else "on")
            lvl = f" at {s['brightness']}%" if s.get("brightness") is not None else ""
            return f"{l['name']}: {look}{lvl} (no room palettes or light shows; control it by name)"
        if l["kind"] == "hue":
            s = hue_states.get(l["light_id"]) or {}
            if not s:
                return f"{l['name']}: unknown"
            if not s.get("reachable", True):
                return f"{l['name']}: unreachable"
            if not s.get("on"):
                return f"{l['name']}: off"
            pct = round(int(s.get("brightness") or 0) * 100 / 254)
            if s.get("color_mode") == "ct" and s.get("color_temp"):
                look = f"white {round(1_000_000 / int(s['color_temp']) / 100) * 100}K"
            elif s.get("xy"):
                c = _ask_hue_rgb(l["room"], l["light_id"], s) or (0, 0, 0)
                look = f"{ask.color_family(c) or ''} {rgb_to_hex_str(c)}".strip()
            else:
                look = "on"
            return f"{l['name']}: {look} at {pct}%"
        d = dev.get(l["key"]) or {}
        if l["segmented"]:
            # Its colors aren't reported, but its power and level are (the status
            # check reads them every few minutes). Saying "not reported" for all of
            # it left the model unable to tell an on light from an off one.
            if d.get("on") is False:
                return f"{l['name']}: off (segmented)"
            if d.get("on") is True:
                lvl = f" at {d['brightness']}%" if d.get("brightness") is not None else ""
                segs = _ask_segments_line(l["key"], l.get("ip"))
                return (f"{l['name']}: on{lvl} (segmented; "
                        + (f"last sent {segs})" if segs else "its colors per segment aren't known)"))
            return f"{l['name']}: segmented, power not known"
        if not d:
            return f"{l['name']}: not known"
        if d.get("on") is False:
            return f"{l['name']}: last sent off"
        look = (rgb_to_hex_str((d["r"], d["g"], d["b"])) if d.get("r") is not None
                else f"white {d['color_temp_kelvin']}K" if d.get("color_temp_kelvin") else "on")
        lvl = f" at {d['brightness']}%" if d.get("brightness") is not None else ""
        return f"{l['name']}: last sent {look}{lvl}"

    for r in rooms:
        mine = [l for l in lights if l["room"] == r]
        hue = [l for l in mine if l["kind"] == "hue"]
        on = _ask_room_is_on(r, lights)
        bits = [f"- {r}: {'on' if on else 'off'}"]
        lit = [hue_states.get(l["light_id"]) for l in hue if (hue_states.get(l["light_id"]) or {}).get("on")]
        if hue:
            bits.append(f"{sum(l['on'] for l in hue)} of {len(hue)} Hue lights on")
        if lit:
            bits.append(f"level about {round(sum(int(s.get('brightness') or 0) for s in lit) * 100 / 254 / len(lit))}%")
        if r in storms:
            bits.append("lightning storm running")
        entry = last.get(r) or {}
        if entry.get("label"):
            colors = _ask_swatch_hex(entry)
            bits.append(f"last set to \"{entry['label']}\"" + (f" ({colors})" if colors else ""))
        if excluded.get(r):
            bits.append("excluded: " + ", ".join(names.get(k, k) for k in excluded[r]))
        if lightshow_running(r):
            pat = _lightshow_cfg(r).get("pattern") or "walk"
            bits.append(f"{pat} light show running")
        snap = _ask_undo.get(r)
        if snap and time.time() - snap["at"] < ASK_UNDO_MAX_AGE_S:
            # Says "an earlier request" outright: "the last Ask change touched Exterior
            # Front" beside a new "change the exterior front…" read to Haiku as proof
            # the NEW request was done, so it described the room instead (v3.67.1).
            bits.append("put_back can undo an earlier Ask request here "
                        f"(made {round((time.time() - snap['at']) / 60)} min ago)")
        state.append("; ".join(bits))
        if mine:
            state.append("    " + " | ".join(light_line(l) for l in mine))
    pending = _ask_pending_schedules()
    if pending:
        state.append("Timers set by Ask (pending): " + "; ".join(
            f"[{s['id']}] {s['name'][len(ASK_SCHEDULE_PREFIX):]}" for s in pending))
    if _ask_undo_last.get("rooms"):
        state.append("Ask's previous request (already done; not the current one) changed: "
                     + ", ".join(_ask_undo_last["rooms"]))
    return {"layout": layout, "state": "\n".join(state),
            "modes": [p["key"] for p in lightshow.PATTERNS]}


def _ask_usage_get() -> dict:
    return dict(config.get("ask_usage") or {})


def _ask_usage_put(u: dict):
    config["ask_usage"] = u
    schedule_save()


# Anything that changes lights is snapshotted first, so "put it back" can undo it.
ASK_NO_SNAPSHOT = {"put_back", "schedule_once", "cancel_scheduled"}

def _ask_show_running(room) -> bool:
    try:
        return lightshow_running(_ask_room(room))
    except ask.AskError:
        return False


ASK_ENGINE = ask.AskEngine(
    actions={k: (f if k in ASK_NO_SNAPSHOT else _ask_with_snapshot(k, f)) for k, f in {
        "set_power": _ask_set_power, "set_white": _ask_set_white,
        "set_color": _ask_set_color, "set_brightness": _ask_set_brightness,
        "apply_palette": _ask_apply_palette, "change_one_color": _ask_change_one_color,
        "start_light_show": _ask_start_light_show,
        "stop_light_show": _ask_stop_light_show, "exclude_lights": _ask_exclude_lights,
        "release_exclusions": _ask_release_exclusions, "control_light": _ask_control_light,
        "start_storm": _ask_start_storm, "stop_storm": _ask_stop_storm,
        "put_back": _ask_undo_rooms, "schedule_once": _ask_schedule_once,
        "cancel_scheduled": _ask_cancel_scheduled,
    }.items()},
    context=_ask_context,
    get_key=lambda: config.get("anthropic_api_key"),
    usage_get=_ask_usage_get, usage_put=_ask_usage_put,
    show_running=_ask_show_running,
)


class AskRequest(BaseModel):
    text: str


@app.post("/api/ask")
async def ask_endpoint(req: AskRequest, request: Request):
    """One turn of Ask. The browser's X-Client-Id keys a few minutes of memory,
    so a follow-up ("the left one", "yes") continues the same conversation."""
    client_id = request.headers.get("X-Client-Id", "") or "anon"
    _ask_request.set(f"{client_id}:{time.time()}")   # one undo snapshot per room per request
    result = await ASK_ENGINE.ask(client_id, req.text[:500])
    publish_event("config")
    return result


def _ask_status() -> dict:
    u = ASK_ENGINE.usage()
    return {"enabled": bool(config.get("anthropic_api_key")), "model": ask.MODEL,
            "today": u.get("count", 0), "daily_cap": ask.DAILY_CAP,
            "month_count": u.get("month_count", 0),
            "month_cost": round(float(u.get("month_cost", 0.0)), 4)}


@app.get("/api/ask/status")
async def ask_status():
    return _ask_status()


class AskKeyRequest(BaseModel):
    key: Optional[str] = None


@app.post("/api/ask/key")
async def ask_set_key(req: AskKeyRequest):
    """Store (or, with an empty key, remove) the Anthropic API key. Never echoed
    back; a backup export strips it like the other credentials."""
    key = (req.key or "").strip()
    if key and not key.startswith("sk-ant-"):
        raise HTTPException(400, "That doesn't look like an Anthropic API key (sk-ant-…).")
    config["anthropic_api_key"] = key or None
    save_config(config)
    publish_event("config")
    return _ask_status()


# ─── Static Files (frontend) ─────────────────────────────────────────────────

STATIC_DIR = Path(__file__).parent / "static"

# ─── LightEmUp Express (v3.63.0) ────────────────────────────────────────────
# A page of big buttons for a phone's home screen: "All lights off", "Living Room
# · Incandescent 100%"… Reported: saying "Hey Google" beat opening LightEmUp to
# turn a room off, because the app's first paint downloads React + Babel and
# compiles ~20 files in the browser. /express is plain HTML with a few lines of
# JS, and each button runs through the paths the app's own controls use.

EXPRESS_MAX_BUTTONS = 24


def _express_clean(raw: list) -> list:
    """Validate a whole button list from the Settings card. Anything malformed
    is a 400 rather than silently dropped: a button that vanished on save would
    be found missing at bedtime."""
    import uuid
    if not isinstance(raw, list) or len(raw) > EXPRESS_MAX_BUTTONS:
        raise HTTPException(400, f"Express takes a list of at most {EXPRESS_MAX_BUTTONS} buttons")
    out, seen = [], set()
    for b in raw:
        if not isinstance(b, dict):
            raise HTTPException(400, "Each Express button must be an object")
        target = b.get("target")
        name = (b.get("name") or "").strip() if target != "all" else None
        if target not in ("all", "room", "zone"):
            raise HTTPException(400, f"Unknown Express target {target!r}")
        if target != "all" and not name:
            raise HTTPException(400, f"An Express button for a {target} needs its name")
        a = b.get("action") or {}
        if a.get("type") == "power":
            action = {"type": "power", "on": bool(a.get("on"))}
        elif a.get("type") == "white" and target != "all":
            # "All lights" has no white path: /api/all/control is power only.
            k, bri = a.get("kelvin"), a.get("brightness")
            action = {"type": "white",
                      "kelvin": max(2000, min(6500, int(2700 if k is None else k))),
                      "brightness": max(1, min(100, int(100 if bri is None else bri)))}
        else:
            raise HTTPException(400, f"Unsupported Express action {a.get('type')!r} for {target}")
        bid = str(b.get("id") or "") or uuid.uuid4().hex[:8]
        while bid in seen:
            bid = uuid.uuid4().hex[:8]
        seen.add(bid)
        label = (b.get("label") or "").strip()[:60] or "Button"
        out.append({"id": bid, "label": label, "target": target, "name": name, "action": action})
    return out


def _express_rename(target: str, old: str, new: str):
    for b in config.get("express_buttons", []) or []:
        if b.get("target") == target and b.get("name") == old:
            b["name"] = new


def _express_drop(target: str, name: str) -> bool:
    """A deleted room or zone takes its buttons with it, like zone membership."""
    buttons = config.get("express_buttons", []) or []
    kept = [b for b in buttons if not (b.get("target") == target and b.get("name") == name)]
    if len(kept) == len(buttons):
        return False
    config["express_buttons"] = kept
    return True


class ExpressSaveRequest(BaseModel):
    buttons: list


class ExpressPressRequest(BaseModel):
    id: str


@app.get("/api/express")
async def get_express():
    return {"buttons": config.get("express_buttons", []) or []}


@app.post("/api/express")
async def save_express(req: ExpressSaveRequest):
    config["express_buttons"] = _express_clean(req.buttons)
    save_config(config)
    publish_event("config")
    return {"success": True, "buttons": config["express_buttons"]}


@app.post("/api/express/press")
async def press_express(req: ExpressPressRequest):
    """Run one button. Same code paths as the app's own controls: the room
    toggle (`control_room`), Soft White (`_apply_room_white`), the zone bar
    (`control_zone`) and "All lights off" (`control_all`)."""
    b = next((x for x in config.get("express_buttons", []) or [] if x.get("id") == req.id), None)
    if not b:
        raise HTTPException(404, "That button no longer exists. Reload the page.")
    target, name, action = b["target"], b.get("name"), b["action"]
    if target == "all":
        await control_all(AllControlRequest(on=bool(action.get("on"))))
    elif target == "zone":
        await control_zone(ZoneControlRequest(
            zone_name=name, type=action["type"], on=action.get("on"),
            kelvin=action.get("kelvin"), brightness=action.get("brightness", 100)))
    else:
        if name not in (config.get("rooms", {}) or {}):
            raise HTTPException(404, f"Room '{name}' not found")
        if action["type"] == "power":
            await control_room(RoomStateRequest(room_name=name, on=bool(action.get("on"))))
        else:
            await _apply_room_white(name, int(action["kelvin"]), int(action["brightness"]))
    log.info("Express: %s", b["label"])
    return {"success": True}


@app.get("/express")
async def serve_express():
    """The Express page. Plain HTML, never cached, so a deploy is seen at once.
    Opening it changes nothing; only pressing a button does."""
    return FileResponse(STATIC_DIR / "express.html",
                        headers={"Cache-Control": "no-cache, must-revalidate"})


@app.get("/express-icon.png")
async def serve_express_icon():
    return FileResponse(STATIC_DIR / "express-icon.png",
                        headers={"Cache-Control": "public, max-age=86400"})


# ── Precompiled frontend (v3.64.0) ──────────────────────────────────────────
# The app is JSX, which browsers can't run. It used to ship as-is with Babel
# standalone compiling all ~1 MB of it IN THE BROWSER on every page load: ~4s on
# a desktop and far longer on a phone, before anything drew. Nothing cached the
# result. Now the server compiles it once, at startup, with esbuild (a single
# binary, ~100x faster than Babel), and the page loads plain scripts.
#
# Compiling at STARTUP rather than as a deploy step means the compiled code can
# never be out of date with the files on disk: every deploy restarts the server.
# If esbuild is missing or any file fails to compile, the page falls back to the
# old in-browser Babel path, so this can make the page slow, never broken.
# `/?babel=1` forces that path on purpose, for comparing the two.
#
# tools/preview/serve.mjs does the same rewrite with the same esbuild options —
# keep the two in step.
import re
_BABEL_TAG = re.compile(r'<script type="text/babel" src="js/([^"?]+\.js)"></script>')
_ESBUILD_ARGS = ["--loader:.js=jsx", "--target=es2020", "--charset=utf8", "--log-level=error"]
_compiled_js: dict = {}      # file name -> compiled bytes; empty = use Babel
_compiled_tag = ""           # content hash of all compiled files, for ?v=


def _find_esbuild():
    import shutil
    root = Path(__file__).parent.parent
    for p in (os.environ.get("ESBUILD"), root / ".tools" / "esbuild",
              root / ".tools" / "esbuild.exe"):
        if p and Path(p).is_file():
            return str(p)
    return shutil.which("esbuild")


def _compile_frontend():
    global _compiled_js, _compiled_tag
    import hashlib, tempfile
    try:
        names = _BABEL_TAG.findall((STATIC_DIR / "index.html").read_text(encoding="utf-8"))
        exe = _find_esbuild()
        if not exe:
            log.warning("Frontend: esbuild not found, the browser will compile with Babel "
                        "(slow). Run deploy/install-esbuild.sh.")
            return
        t0 = time.monotonic()
        with tempfile.TemporaryDirectory() as out:
            r = subprocess.run([exe, *[str(STATIC_DIR / "js" / n) for n in names],
                                *_ESBUILD_ARGS, f"--outdir={out}"],
                               capture_output=True, text=True, timeout=120)
            if r.returncode != 0:
                log.warning("Frontend: esbuild failed, falling back to Babel:\n%s",
                            (r.stderr or r.stdout)[-2000:])
                return
            files = {n: (Path(out) / n).read_bytes() for n in names}
        h = hashlib.sha256()
        for n in names:
            h.update(n.encode() + b"\0" + files[n])
        _compiled_js, _compiled_tag = files, h.hexdigest()[:12]
        log.info("Frontend: compiled %d files (%d KB) in %.1fs", len(files),
                 sum(map(len, files.values())) // 1024, time.monotonic() - t0)
    except Exception as e:
        log.warning("Frontend: compile failed, falling back to Babel: %s", e)


_compile_frontend()


@app.get("/jsc/{name}")
async def serve_compiled_js(name: str):
    body = _compiled_js.get(name)
    if body is None:
        raise HTTPException(404, "Not compiled")
    # The URL carries a hash of the content, so it can be cached for good.
    return Response(body, media_type="text/javascript; charset=utf-8",
                    headers={"Cache-Control": "public, max-age=31536000, immutable"})


@app.get("/")
async def serve_frontend(request: Request):
    index = STATIC_DIR / "index.html"
    if not index.exists():
        return {"message": "Frontend not found. Place index.html in /static/"}
    html = index.read_text(encoding="utf-8")
    if _compiled_js and request.query_params.get("babel") != "1":
        # Drop the compiler and load the precompiled scripts. `defer` keeps their
        # order and runs them after the page is parsed, which is when Babel ran
        # them too (#root exists by then).
        html = re.sub(r'\s*<script src="[^"]*babel-standalone[^"]*"></script>', "", html)
        html = _BABEL_TAG.sub(
            lambda m: f'<script defer src="jsc/{m.group(1)}?v={_compiled_tag}"></script>', html)
    else:
        # Cache-bust the in-browser JS. The js/*.js files have no content hash and
        # browsers cache them aggressively, so after a deploy the UI would keep
        # running stale scripts until a manual hard-refresh (and the footer version
        # comes from the API, so it looks updated while the JS isn't). Tag each local
        # script src with the build hash so a new build loads fresh automatically.
        ver = GIT_HASH or APP_VERSION
        html = re.sub(r'(src=")(js/[^"?]+\.js)(")', rf'\1\2?v={ver}\3', html)
    # Never cache the shell itself, so the updated ?v= tags are always seen.
    return HTMLResponse(html, headers={"Cache-Control": "no-cache, must-revalidate"})

app.mount("/sounds", StaticFiles(directory=str(STATIC_DIR / "sounds")), name="sounds")
app.mount("/js", StaticFiles(directory=str(STATIC_DIR / "js")), name="js")


def _check_routes():
    """Refuse to start if an /api route is bound to a private helper (v3.58.2).

    A decorator binds to whatever `def` comes next. v3.57.2 inserted a helper
    between `@app.post("/api/hue/light")` and `control_hue_light`, so the route
    went to the helper, and every Hue light card failed with 422 for three days
    while scenes, schedules and room controls (which call the function directly)
    kept working, which hid it. Failing at startup instead makes the deploy's
    own version check catch it in seconds."""
    bad = [f"{getattr(r, 'path', '?')} -> {r.endpoint.__name__}"
           for r in app.routes
           if getattr(r, "path", "").startswith("/api/")
           and getattr(getattr(r, "endpoint", None), "__name__", "").startswith("_")]
    if bad:
        raise RuntimeError("Route bound to a private helper (a misplaced @app "
                           "decorator?): " + "; ".join(bad))


_check_routes()


if __name__ == "__main__":
    import uvicorn
    # timeout_graceful_shutdown: the SSE streams (/api/events, lightning events)
    # are long-lived requests that never finish on their own. Without a bound,
    # uvicorn waits forever for them on shutdown, so `systemctl restart` hangs
    # until systemd force-kills. Cap it so a restart force-closes them in a few s.
    uvi_config = uvicorn.Config(app, host="0.0.0.0", port=8420, timeout_graceful_shutdown=5)
    server = uvicorn.Server(uvi_config)
    _server_ref = server
    server.run()
