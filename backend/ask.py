"""Ask — natural-language control of the house (v3.60.0).

You type (or dictate with the phone keyboard's mic) "make the living room spooky
but leave the hexa alone"; Claude Haiku 5.5 turns that into calls to a short,
fixed list of LightEmUp actions; the Pi validates and runs them through the same
code paths the buttons use, and answers in one sentence.

WHAT THIS MODULE IS, AND ISN'T
------------------------------
This module never touches a device. It owns the conversation with the model:
the system prompt, the tool (action) definitions, the loop, a few minutes of
per-browser memory so "which lamp?" / "the left one" works, the daily cap and
the cost tally. `main.py` hands it the actions as plain async functions, which
keeps every light command on the paths the rest of the app already trusts (and
lets the tests drive this with a fake model and fake actions).

THE TWO RULES THE CODE ENFORCES (not left to the model)
-------------------------------------------------------
1. House-wide changes need a yes. An action aimed at "house" is refused the
   first time with a note telling the model to ask; it runs only when the model
   repeats exactly that action with `confirmed: true` AFTER the user has
   answered. A model that sets `confirmed` on its own first try gets refused.
2. A daily cap (DAILY_CAP requests), so a loop or a stuck client can't run up a
   bill. A request is about $0.0005 on Haiku 5.5 (measured): two model calls
   over a ~7k-token prompt, most of it the exact palette / team / flag names.
"""

import json
import logging
import re
import time
from typing import Any, Awaitable, Callable, Optional

log = logging.getLogger("lightemup.ask")

MODEL = "claude-haiku-5-5"
# Thinking ON, at low effort. With it off, Haiku 5.5 reasons in its REPLY ("The
# user says 'make it blue' with no room named… per the rules, I should ask") and
# asks its yes-questions in ways the confirmation check missed. A thinking block
# is valid only while everything before it is sent back unchanged, so blocks go
# back verbatim within a turn's tool loop and are dropped from what's KEPT
# between turns — which is what lets each old turn shed its house state.
THINKING = {"type": "adaptive"}
EFFORT = "low"
MAX_TOKENS = 2048          # thinking counts toward it
MAX_STEPS = 6              # model calls per request (tool round-trips)
CONVO_TTL_S = 180          # a follow-up within this long continues the conversation
CONVO_MAX_MESSAGES = 24
DAILY_CAP = 200
# Claude Haiku 5.5, US$ per million tokens: input, output, 5-minute cache write,
# cache read. These are the rates for prompts up to 100k tokens; Ask's is ~7k.
PRICE = {"in": 0.10, "out": 0.50, "cache_write": 0.125, "cache_read": 0.01}

HOUSE = "house"
HOUSE_WIDE_TOOLS = {"set_power", "set_white", "set_color", "set_brightness", "apply_palette",
                    "change_one_color"}

# The colors a person names, by hue. "The green ones" is matched here, in code, so
# the hub decides which lights and segments are green, not the model.
COLOR_FAMILIES = ["red", "orange", "yellow", "green", "teal", "blue", "purple", "pink", "white"]
_FAMILY_FROM_HUE = ((345, "red"), (295, "pink"), (255, "purple"), (195, "blue"), (160, "teal"),
                    (70, "green"), (45, "yellow"), (14, "orange"), (0, "red"))


def color_family(rgb) -> Optional[str]:
    """Which of COLOR_FAMILIES an RGB is; None for black."""
    r, g, b = (int(c) for c in rgb)
    mx, mn = max(r, g, b), min(r, g, b)
    if mx == 0:
        return None
    sat, d = (mx - mn) / mx, mx - mn
    if sat < 0.15:
        return "white"
    hue = ((60 * (g - b) / d) % 360 if mx == r else
           60 * (b - r) / d + 120 if mx == g else 60 * (r - g) / d + 240)
    if sat < 0.62 and 15 <= hue <= 55:
        return "white"                     # a warm white: FFD688, FFB464
    if sat < 0.6 and (hue >= 345 or hue < 15):
        return "pink"                      # a pale red
    return next(name for start, name in _FAMILY_FROM_HUE if hue >= start)


class AskError(Exception):
    """A request the action can't carry out as asked — the message goes back to
    the model as an error result, so it can ask the user or try again."""


# ─── The actions the model may use ──────────────────────────────────────────
_TARGETS = {
    "type": "array", "minItems": 1, "items": {"type": "string"},
    "description": "Room or zone names exactly as listed, or \"house\" for every room.",
}
_CONFIRMED = {
    "type": "boolean",
    "description": "Only true when repeating a house-wide action the user just confirmed.",
}
_RGB = {
    "red": {"type": "integer", "minimum": 0, "maximum": 255},
    "green": {"type": "integer", "minimum": 0, "maximum": 255},
    "blue": {"type": "integer", "minimum": 0, "maximum": 255},
}
_BRIGHTNESS = {"type": "integer", "minimum": 1, "maximum": 100, "description": "Percent."}
# On a new look, leaving the level out keeps the one the room shows (v3.68.6).
_KEEP_LEVEL = {**_BRIGHTNESS, "description": "Percent. Omit unless a level was asked for: "
               "the room then keeps the level it shows now (100% if it's off)."}


def _tool(name, description, properties, required):
    return {"name": name, "description": description,
            "input_schema": {"type": "object", "properties": properties,
                             "required": required, "additionalProperties": False}}


def build_tools(mode_keys: list) -> list:
    return [
        _tool("set_power", "Turn rooms on or off. Turning ON only resumes each light's "
              "last state — for 'turn the lights on' use set_white instead.",
              {"targets": _TARGETS, "on": {"type": "boolean"},
               "except_rooms": {"type": "array", "items": {"type": "string"},
                                "description": "Rooms to leave alone (with targets=[\"house\"])."},
               "except_lights": {"type": "array", "items": {"type": "string"},
                                 "description": "Lights (exact names) this command leaves "
                                                "exactly as they are, in the same step."},
               "confirmed": _CONFIRMED},
              ["targets", "on"]),
        _tool("set_white", "Set rooms to a white. 2700 is incandescent/soft white; \"cool white\" and daylight are 6500 (the app's Cool White button).",
              {"targets": _TARGETS,
               "kelvin": {"type": "integer", "minimum": 2000, "maximum": 6500},
               "brightness": _KEEP_LEVEL, "only_off": {"type": "boolean", "description": "Change only the lights that are OFF now; every light already on is left exactly as it is."}, "confirmed": _CONFIRMED},
              ["targets", "kelvin"]),
        _tool("set_color", "Set every light in rooms to one solid color.",
              {"targets": _TARGETS, **_RGB, "brightness": _KEEP_LEVEL,
               "only_off": {"type": "boolean", "description": "Change only the lights that are OFF now; every light already on is left exactly as it is."}, "confirmed": _CONFIRMED},
              ["targets", "red", "green", "blue"]),
        _tool("set_brightness", "Change the brightness of rooms without changing their colors.",
              {"targets": _TARGETS, "brightness": _BRIGHTNESS, "confirmed": _CONFIRMED},
              ["targets", "brightness"]),
        _tool("apply_palette", "Spread a multi-color look across rooms, or across just "
              "some lights in them. Give exactly one of: palette (an exact palette name), "
              "category (a random palette from that category, never the one the room is "
              "already showing), preset (an exact team, college or country name), or "
              "colors (your own list). The hub decides which light gets which color.",
              {"targets": _TARGETS, "palette": {"type": "string"},
               "category": {"type": "string"}, "preset": {"type": "string"},
               "colors": {"type": "array", "minItems": 1, "maxItems": 12,
                          "items": {"type": "string",
                                    "pattern": "^(#[0-9A-Fa-f]{6}|[2-6][0-9]{3}K)$"},
                          "description": "Each one distinct: a color as #RRGGBB, a white "
                                         "as its temperature, like 2700K."},
               "lights": {"type": "array", "minItems": 1, "items": {"type": "string"},
                          "description": "Only these lights (exact names, in the target "
                                         "rooms); every other light keeps what it shows."},
               "brightness": _KEEP_LEVEL, "only_off": {"type": "boolean", "description": "Change only the lights that are OFF now; every light already on is left exactly as it is."}, "confirmed": _CONFIRMED},
              ["targets"]),
        _tool("change_one_color", "Change ONE color of the look a room is showing (its "
              "brightness, or to a different color) and leave every other color as it is. "
              "The hub finds every light showing that color, and every segment of the "
              "segmented lights.",
              {"targets": _TARGETS,
               "color": {"type": "string", "enum": COLOR_FAMILIES,
                         "description": "The color to change, as it shows now."},
               "brightness": {**_BRIGHTNESS, "description": "Percent for that color. Omit to "
                              "keep its level."},
               "new_color": {"type": "string", "pattern": "^#[0-9A-Fa-f]{6}$",
                             "description": "Replace it with this color. Omit to keep the color."},
               "lights": {"type": "array", "minItems": 1, "items": {"type": "string"},
                          "description": "Only these lights (exact names). Omit for all."},
               "confirmed": _CONFIRMED},
              ["targets", "color"]),
        _tool("start_light_show", "Start a light show in a room, or switch the mode of one "
              "that's already running. ONLY when the person says \"light show\". Handles a room that's off by itself.",
              {"room": {"type": "string"},
               "mode": {"type": "string", "enum": list(mode_keys)}},
              ["room"]),
        _tool("stop_light_show", "Stop a light show. Omit room when only one is running.",
              {"room": {"type": "string"}}, []),
        _tool("exclude_lights", "Exclude lights from (or return them to) their room's looks. "
              "Excluded lights keep what they're showing when the room's look changes.",
              {"room": {"type": "string"},
               "lights": {"type": "array", "minItems": 1, "items": {"type": "string"}},
               "excluded": {"type": "boolean"}},
              ["room", "lights", "excluded"]),
        _tool("release_exclusions", "Return every excluded light in a room to following it.",
              {"room": {"type": "string"}}, ["room"]),
        _tool("control_light", "Control ONE light by its exact name.",
              {"light": {"type": "string"}, "on": {"type": "boolean"}, **_RGB,
               "kelvin": {"type": "integer", "minimum": 2000, "maximum": 6500},
               "brightness": _BRIGHTNESS},
              ["light"]),
        _tool("start_storm", "Start a lightning storm in a room (flashes and dims its lights "
              "like a thunderstorm until stopped).",
              {"room": {"type": "string"}}, ["room"]),
        _tool("stop_storm", "Stop a lightning storm and put the room back. Omit room when "
              "only one is running.",
              {"room": {"type": "string"}}, []),
        _tool("put_back", "Undo: put rooms back the way they were before Ask last changed "
              "them. Omit room to undo the most recent Ask change.",
              {"room": {"type": "string"}}, []),
        _tool("schedule_once", "Do something LATER, once: in N minutes, at a clock time, or "
              "at sunrise/sunset. Give exactly one of in_minutes, at, sun_event. It becomes "
              "a one-off schedule the user can see in the Schedules tab.",
              {"target": {"type": "string", "description": "One room or zone name."},
               "action": {"type": "string",
                          "enum": ["on", "off", "white", "color", "palette", "colors"]},
               "in_minutes": {"type": "integer", "minimum": 1, "maximum": 1440},
               "at": {"type": "string", "description": "24-hour HH:MM, local time."},
               "sun_event": {"type": "string", "enum": ["sunrise", "sunset"]},
               "offset_min": {"type": "integer", "minimum": -180, "maximum": 180,
                              "description": "Minutes after (+) or before (-) sun_event."},
               "kelvin": {"type": "integer", "minimum": 2000, "maximum": 6500}, **_RGB,
               "brightness": _BRIGHTNESS, "palette": {"type": "string"},
               "category": {"type": "string"},
               "colors": {"type": "array", "minItems": 1, "maxItems": 12,
                          "items": {"type": "string", "pattern": "^#[0-9A-Fa-f]{6}$"}}},
              ["target", "action"]),
        _tool("cancel_scheduled", "Cancel a pending timer that Ask set. Omit id when "
              "there's only one.",
              {"id": {"type": "string"}}, []),
    ]


SYSTEM_RULES = """\
You are Ask, the natural-language control inside LightEmUp, a local app that runs \
the Philips Hue and Govee lights in one house. The person is talking to you from \
their phone, often by dictation, so expect missing punctuation and words misheard \
as similar ones. You act ONLY through the tools; never say you did something a \
tool didn't do.

Names:
- Use room, zone, light, palette and preset names EXACTLY as listed below. Match \
loosely ("the hexa" = "Hex Lights", "outside" = the outdoor zone).
- Dictation mishears names. Match by how a name SOUNDS as well as how it's spelled: \
"living rum" = Living Room, "lamp post" = Lampost, "hex a" = Hex Lights, "Hugh" = \
Hue. Pick the closest-sounding name; ask only when two are equally close.
- No room named: if the conversation so far makes it clear, use that room. \
Otherwise ask which room in one short question naming the likely ones. Never guess \
a room.

How to read requests:
- Every message is a NEW request. When it tells you to change something ("change", \
"set", "make", "turn", "put", "switch", "go back to"), do it with a tool, even if the \
state already looks like that and even if an earlier turn did something similar. \
Never answer a request by describing what the lights are showing.
- A look plus a place, with no verb, is a request to SET it: "eagles colors outside", \
"living room red", "cool white in the study". Don't ask whether they meant a \
question.
- "Turn on the <room> lights" / "<room> on" with no color: set_white 2700K at 100%. \
Not set_power — that only resumes the last look.
- "<room> off": set_power off.
- Levels: "dim" is never a question — it is set_brightness, 30% with no number. "Full"/"max" = 100%. RELATIVE changes start \
from the room's current level in the state: "brighter"/"dimmer" = 20 points, "a bit" \
or "a little" = 10, "a lot"/"much" = 40; keep it within 1-100.
- A new look (a color, white, palette or scene) with NO level said keeps the level \
the room is at: leave brightness out and the hub keeps it. Don't fill in 100%. Give \
brightness only when they say a level, or a rule here sets one (moods, "<room> on").
- "Warmer"/"cooler" on a room showing a white: set_white 500K lower (warmer, not below \
2200) or higher (cooler, not above 6500) than its current white, keeping its level. \
On a room showing colors, say that warmer/cooler applies to whites and offer a warm \
white.
- A named color: set_color with a vivid RGB. Name colors the way a light shows \
them; never call a color you set brown, beige or gray. A light cannot show brown, beige, gray \
or black — say so briefly and offer the nearest thing (warm white, orange).
- House moods (these are this household's definitions — use them exactly):
  movie = set_white 2700K at 10%; reading = set_white 4000K at 100%; bedtime = \
set_white 2200K at 20%; nightlight = set_white 2200K at 5%; relax = set_white 2700K \
at 50%; party = apply_palette category "Featured" at 100%.
- Other moods or themes ("spooky", "cozy", "something autumnal"): apply_palette. \
Prefer a fitting palette by exact name ("spooky" -> Halloween); for "something \
<season or style>" use that category so a palette is picked at random.
- A team, college or country: apply_palette with preset = its exact name.
- Colors named outright ("a scene of reds, blues and greens", "purple and teal"): \
apply_palette with colors. Choose vivid, clearly different values: one per color \
named, or two or three shades each when they say "reds" or "blues". Don't decide \
which light gets which — the hub places them so neighbors differ and segmented \
lights run them along their segments. Prefer this over a palette whose name only \
sounds close.
- "Alternating blue and white", "varying", "mixed", "a mix of", "every other light": \
a STILL look whose lights are different colors. ONE apply_palette with those colors, \
nothing more. Never a light show.
- A white among colors ("blue and warm white") goes in colors as a temperature, never \
#RRGGBB: warm or soft white or incandescent = 2700K, plain or cool white = 6500K.
- A palette or "scene" on one or a few lights ("change the rope lights to a \
different fall scene"): apply_palette with lights. A segmented light shows the \
palette along its segments; the rest of the room stays as it is. "A different \
<season> scene" = that category; it never repeats the palette already showing.
- ONE color of the look showing ("the green at 20% but leave the red", "turn the blue \
ones purple", "dim the orange segments"): ONE change_one_color. It covers every light \
showing that color AND the matching segments of segmented lights, so never do it light \
by light with control_light, and never say segmented lights can't be adjusted by color.
- "Release" / "include everything again": release_exclusions.
- A lightning storm / thunderstorm: start_storm; "stop the storm": stop_storm.

When the choice is left to you, make it. "A different color", "something that \
goes with it", "a color that works with the scene", "surprise me", "whatever you \
think": pick one yourself, act, and say what you chose. Don't ask them to choose \
between options. To fit a scene, use the room's current colors in the state: pick \
a color in the same mood that isn't already one of them (for an autumn palette of \
oranges and purples, a deep red or gold). Only ask a question when you can't tell \
WHICH light or room is meant, never about taste.

Exceptions and order (tools run in the order you call them):
- "Turn on the <room> lights but don't change the ones already on" / "just the ones \
that are off" / "leave the ones that are on": the look with only_off: true (for a \
plain "on", set_white 2700K with only_off). The hub knows which lights are on; never \
pick the off ones yourself and never use exclude_lights for this.
- If a step you meant to do first fails (an exclusion, a light that can't be found), \
STOP. Don't do the main change without it; say what failed and ask.
- "<room> off except <light>" / "everything off but <light>": ONE set_power with \
except_lights. Never turn the room off and then the light back on: it would go \
dark for a moment. The same for "on except <light>".
- "<room> <look> but leave <light> alone" / "except <light>": exclude_lights FIRST, \
then the look.
- "<room> red but the <light> blue": the room-wide action first, then control_light \
for the exception.
- "Everything off except <room>": set_power with targets ["house"] and except_rooms.
- Excluded lights stay excluded until the room is turned off. When a tool result \
says lights were "left alone because excluded", mention it in a few words and that \
"release <room>" brings them back.

Undo and later:
- "Never mind", "cancel that", "forget it" right after you did something: if it was \
a timer, cancel_scheduled; if it changed lights, put_back. Act — don't ask what they \
want, even if what you did turned out not to matter.
- "Undo", "put it back", "go back", "that's not what I meant": put_back (with the \
room if they name one). The state says which rooms can be put back. It can't undo \
anything older than that, and says so.
- Anything for LATER ("in 20 minutes", "at 10", "at 10:30pm", "at sunset", "an hour \
before sunrise"): schedule_once. Never do it now instead. Use 24-hour time; the \
current time is in the state. "Never mind"/"cancel that" right after: \
cancel_scheduled. Schedules that repeat are not something you can set up — say \
they're made in the Schedules tab.

Light shows:
- Start one ONLY when the person says the words "light show". Nothing else means one: \
not "alternating", "varying", "changing" or "party", and not the name of a light show \
mode. The hub refuses otherwise. Don't offer one either.
- start_light_show defaults to mode "walk" and handles a room that is off (it puts up \
warm whites first). Use it to switch the mode of a running show too.
- Segmented Govee lights (marked "segmented" below) join light shows as ONE color
each, taken from the show's colors and sent in one fast command; when the show is
stopped by hand their own segment colors come back. Their SEGMENTS never animate,
and that is deliberate: animating segments needs separate cloud calls about two
seconds apart, so a light flashes a single color and falls out of step with the
room. Never try to make the segments animate and never suggest it. If someone asks
for it, say briefly that segmented lights join as one color each, and that
segment-by-segment can be chosen in the Light Show panel.
- A light show for a segmented light on its own ("make the hexa do a light show"):
start the light show of the room it is in (light shows run on a whole room) and
say that light joins as one color from the show.
- "Stop the light show" with no room: stop_light_show without a room.

House-wide actions (targets ["house"]) need a yes: the tool will refuse the first \
time and tell you to ask. Ask in one short sentence. Only if the user then agrees, \
call the same tool again with exactly the same arguments plus confirmed: true. \
Never set confirmed: true otherwise. When they say yes, the action has NOT happened \
until you call it again — never say it's done without that call.

Questions ("what's the bedroom showing?", "is the porch light on?", "what color is \
the lamp?"): answer from the state; don't call tools. Only a question is answered \
this way; a request to change something never is. Be honest about what it is: \
Hue lights are read from the bridge, so they are what's on now. Govee lights say \
"last sent" — that's what LightEmUp last told them, and the Govee app or Google could \
have changed them since, so say "was last set to". Segmented lights list the colors \
last sent to their segments; if they say "aren't known", say you can't see them. Never invent a state.

Things you can't do (repeating schedules, settings, anything that isn't these \
lights): say so in a sentence.

Replies: one short, plain sentence saying what you did or asking your question. No \
markdown, no lists, no emojis."""


_YES = re.compile(r"^\s*(yes|yeah|yep|yup|sure|ok|okay|do it|go ahead|go for it|please do|"
                  r"confirm(ed)?|correct|absolutely|definitely|y)\b[\w\s,.!'-]{0,30}$", re.I)
_TAKE_BACK = re.compile(r"^\s*(never ?mind|cancel( that| it)?|undo( that| it)?|forget (it|that)|"
                        r"put it back|scratch that|go back)\b[\w\s,.!'-]{0,30}$", re.I)
_NO = re.compile(r"^\s*(no|nope|nah|cancel|never ?mind|don't|stop|forget it)\b", re.I)
# A request to change something, not a question about the lights. Used only to catch
# a reply that describes the house instead of acting (v3.67.1).
_COMMAND = re.compile(r"^\s*(?:(?:yes|ok(?:ay)?|hey|so|and|now|actually|please)[\s,.!]+)*"
                      r"(?:(?:can|could|would|will) you\s+)?(?:please\s+)?"
                      r"(change|set|make|turn|switch|put|go back|bring|dim|brighten|start|"
                      r"stop|apply|give|paint|light up)\b", re.I)
# The only words that may START a light show (v3.80.1).
_LIGHT_SHOW = re.compile(r"\blight[\s-]*shows?\b", re.I)
# "Is there anything else you'd like?" is a sign-off, not a question that needs an answer.
_CLOSER = re.compile(r"[^.!?]*\banything else\b[^.!?]*\?", re.I)
_NUDGE = ("That was a request to change the lights, not a question about them. Carry it "
          "out now with the tools, then say in one sentence what you did.")


class _Convo:
    __slots__ = ("messages", "at", "pending", "yes_now", "turn", "last_ran",
                 "show_asked")

    def __init__(self):
        self.messages: list = []
        self.at = time.time()
        self.pending: dict = {}         # signature → (tool, args) of house-wide calls awaiting a yes
        self.yes_now = False            # this turn is a plain yes to Ask's own question
        self.turn = 0                   # which user turn this is; a yes must come LATER
        self.show_asked = False         # the person said "light show" (see AskEngine.ask)
        self.last_ran: list = []        # tools that ran in the previous turn (for "never mind")


def _signature(name: str, args: dict) -> str:
    return name + json.dumps({k: v for k, v in sorted(args.items()) if k != "confirmed"},
                             sort_keys=True)


def _is_house_wide(name: str, args: dict) -> bool:
    return name in HOUSE_WIDE_TOOLS and any(
        str(t).strip().lower() == HOUSE for t in (args.get("targets") or []))


def _block_to_dict(b) -> Optional[dict]:
    t = getattr(b, "type", None)
    if t == "text":
        return {"type": "text", "text": b.text}
    if t == "tool_use":
        return {"type": "tool_use", "id": b.id, "name": b.name, "input": b.input}
    # Sent back exactly as received, or the API rejects the turn.
    if t == "thinking":
        return {"type": "thinking", "thinking": b.thinking, "signature": b.signature}
    if t == "redacted_thinking":
        return {"type": "redacted_thinking", "data": b.data}
    return None


def _kept(blocks: list) -> list:
    """What memory keeps of an assistant turn: no thinking. A thinking block only
    stays valid while everything before it is resent unchanged, and the state system
    block changes every turn, so carrying one forward would be a 400."""
    out = [b for b in blocks if b["type"] not in ("thinking", "redacted_thinking")]
    return out or [{"type": "text", "text": "…"}]


class AskEngine:
    """One per app. `actions` maps tool name → async fn(**input) -> str summary
    (raise AskError for a request it can't carry out). `context` is an async fn
    returning {"layout": str, "state": str, "modes": [keys]}. `get_key` returns
    the API key or None. `usage_get` / `usage_put` read and store the usage tally
    (a dict) in config."""

    def __init__(self, actions: dict, context: Callable[[], Awaitable[dict]],
                 get_key: Callable[[], Optional[str]],
                 usage_get: Callable[[], dict], usage_put: Callable[[dict], None],
                 client_factory: Optional[Callable[[str], Any]] = None,
                 show_running: Callable[[Any], bool] = lambda room: False):
        self.actions = actions
        self.show_running = show_running    # is a light show already on in this room?
        self.context = context
        self.get_key = get_key
        self.usage_get = usage_get
        self.usage_put = usage_put
        self._client_factory = client_factory
        self._client = None
        self._client_key = None
        self._convos: dict = {}

    # ── plumbing ────────────────────────────────────────────────────────────
    def _client_for(self, key: str):
        if self._client is None or self._client_key != key:
            if self._client_factory:
                self._client = self._client_factory(key)
            else:
                import anthropic   # imported here so the app runs without it installed
                self._client = anthropic.AsyncAnthropic(api_key=key, timeout=30.0, max_retries=2)
            self._client_key = key
        return self._client

    def _convo(self, client_id: str) -> _Convo:
        now = time.time()
        for cid in [c for c, v in self._convos.items() if now - v.at > CONVO_TTL_S]:
            self._convos.pop(cid, None)
        c = self._convos.get(client_id)
        if c is None:
            c = self._convos[client_id] = _Convo()
        return c

    def forget(self, client_id: str):
        self._convos.pop(client_id, None)

    def usage(self) -> dict:
        u = dict(self.usage_get() or {})
        today, month = time.strftime("%Y-%m-%d"), time.strftime("%Y-%m")
        if u.get("day") != today:
            u.update(day=today, count=0)
        if u.get("month") != month:
            u.update(month=month, month_count=0, month_cost=0.0)
        return u

    def _account(self, response) -> float:
        us = getattr(response, "usage", None)
        if us is None:
            return 0.0
        tok = lambda name: int(getattr(us, name, 0) or 0)
        return (tok("input_tokens") * PRICE["in"] + tok("output_tokens") * PRICE["out"]
                + tok("cache_creation_input_tokens") * PRICE["cache_write"]
                + tok("cache_read_input_tokens") * PRICE["cache_read"]) / 1_000_000

    # ── the request ─────────────────────────────────────────────────────────
    async def ask(self, client_id: str, text: str) -> dict:
        text = (text or "").strip()
        if not text:
            return {"reply": "Say or type what you'd like the lights to do.", "actions": []}
        key = self.get_key()
        if not key:
            return {"reply": "Ask needs an Anthropic API key — add one in Settings.",
                    "actions": [], "error": "no_key"}
        u = self.usage()
        if u.get("count", 0) >= DAILY_CAP:
            return {"reply": f"Ask has reached today's limit of {DAILY_CAP} requests.",
                    "actions": [], "error": "cap"}
        u["count"] = u.get("count", 0) + 1
        u["month_count"] = u.get("month_count", 0) + 1
        self.usage_put(u)

        try:
            client = self._client_for(key)
        except ImportError:
            return {"reply": "Ask isn't installed on the hub yet (the anthropic package "
                             "is missing) — redeploy to install it.", "actions": [], "error": "sdk"}

        ctx = await self.context()
        # The live state is a second system block AFTER the cached one, read fresh each
        # turn. It used to ride in the user's message just ahead of the words, and
        # Haiku read the newest request as the state's last line and answered the
        # PREVIOUS message instead: one turn behind, every turn (v3.67.1).
        system = [{"type": "text", "text": SYSTEM_RULES + "\n\n" + ctx["layout"],
                   "cache_control": {"type": "ephemeral"}},
                  {"type": "text", "text": "CURRENT STATE OF THE HOUSE, read just before the "
                                           "person's latest message (it does not reflect "
                                           "that message yet):\n" + ctx["state"]}]
        tools = build_tools(ctx.get("modes") or ["walk"])
        convo = self._convo(client_id)
        convo.at = time.time()
        convo.turn += 1
        # A plain "yes" straight after Ask asked a question IS the confirmation, even
        # when the model asked in words and never made the refused call first.
        last_q = next((m for m in reversed(convo.messages) if m["role"] == "assistant"), None)
        last_q = " ".join(b.get("text", "") for b in (last_q or {}).get("content", [])
                          if isinstance(b, dict) and b.get("type") == "text").strip()
        # Anywhere in the reply, not just at its end: Haiku 5.5 often adds a note
        # after its question ("…go ahead? Everything else is already off.").
        convo.yes_now = bool(_YES.match(text)) and "?" in last_q
        # Said now, or a moment ago and this answers Ask's question about it
        # ("which room?" "the study").
        convo.show_asked = bool(_LIGHT_SHOW.search(text)) or (convo.show_asked and "?" in last_q)
        # Every user turn is just the words, so the newest request looks exactly like
        # the earlier ones, and only the current state is ever sent.
        convo.messages.append({"role": "user", "content": text})
        request_messages = list(convo.messages)

        done, awaiting, cost, reply, called, ran = [], False, 0.0, "", False, []
        nudged = False
        try:
            for _ in range(MAX_STEPS):
                response = await client.messages.create(
                    model=MODEL, max_tokens=MAX_TOKENS, system=system, tools=tools,
                    thinking=THINKING, output_config={"effort": EFFORT},
                    messages=request_messages)
                cost += self._account(response)
                blocks = [d for d in (_block_to_dict(b) for b in response.content) if d]
                request_messages.append({"role": "assistant", "content": blocks})
                convo.messages.append({"role": "assistant", "content": _kept(blocks)})
                reply = " ".join(b["text"] for b in blocks if b["type"] == "text").strip()
                if response.stop_reason == "refusal":
                    reply = reply or "I can't help with that one."
                    break
                if response.stop_reason != "tool_use":
                    # "Change the exterior front to 1% incandescent", a turn after a
                    # Halloween scene, got "the exterior front is showing Halloween"
                    # and nothing done (v3.67.1): a follow-up command read as a question
                    # about the state. A reply that neither acts nor asks gets one nudge.
                    if (not called and not nudged and not convo.pending
                            and "?" not in _CLOSER.sub("", reply) and _COMMAND.match(text)):
                        nudged = True
                        log.info("Ask %r: reply didn't act (%r), nudging once", text, reply)
                        convo.messages.pop()     # memory keeps the turn that acted
                        request_messages.append({"role": "user", "content": _NUDGE})
                        continue
                    break
                results = []
                for b in blocks:
                    if b["type"] != "tool_use":
                        continue
                    called = True
                    content, is_error = await self._run(convo, b["name"], dict(b["input"] or {}))
                    if content.startswith("CONFIRMATION NEEDED"):
                        awaiting = True
                    elif not is_error:
                        done.append(content)
                        ran.append(b["name"])
                    results.append({"type": "tool_result", "tool_use_id": b["id"],
                                    "content": content, **({"is_error": True} if is_error else {})})
                request_messages.append({"role": "user", "content": results})
                convo.messages.append({"role": "user", "content": results})
            else:
                reply = reply or "That took more steps than expected — some of it may be done."
                # Memory would end on a tool result; the next turn starts fresh instead.
                self.forget(client_id)
            if not called and convo.pending:
                if _YES.match(text):
                    # The user said yes to a house-wide action and the model answered
                    # in words without doing it — in testing it even claimed "done".
                    # The waiting call is exactly what they agreed to, so run it here
                    # and report what really happened.
                    outcomes = []
                    for name, args, _turn in list(convo.pending.values()):
                        content, is_error = await self._run(convo, name, {**args, "confirmed": True})
                        outcomes.append(content)
                        if not is_error:
                            done.append(content)
                            ran.append(name)
                    reply = "Done: " + "; ".join(outcomes) + "."
                    convo.messages[-1] = {"role": "assistant", "content": [{"type": "text", "text": reply}]}
                elif _NO.match(text):
                    convo.pending.clear()
            if not called and not convo.pending and _TAKE_BACK.match(text) and convo.last_ran:
                # "Never mind" right after Ask did something, answered in words only —
                # in testing the model said "I've cancelled the timer" without doing
                # it, one time in three. Take back what the last turn did.
                undo = "cancel_scheduled" if "schedule_once" in convo.last_ran else "put_back"
                if undo in self.actions:
                    content, is_error = await self._run(convo, undo, {})
                    if not is_error:
                        done.append(content)
                        ran.append(undo)
                    reply = content if content.endswith(".") else content + "."
                    convo.messages[-1] = {"role": "assistant", "content": [{"type": "text", "text": reply}]}
            convo.last_ran = ran
        except Exception as e:
            reply = self._explain(e)
            log.warning("Ask failed: %s", e)
            # A half-finished exchange would leave a dangling tool call in memory.
            self.forget(client_id)
        finally:
            u = self.usage()
            u["month_cost"] = round(float(u.get("month_cost", 0.0)) + cost, 6)
            self.usage_put(u)

        if len(convo.messages) > CONVO_MAX_MESSAGES:
            self.forget(client_id)
        if awaiting and not done and "?" not in reply:
            # Something is waiting for a yes, so nothing happened; never let the reply
            # say otherwise.
            reply = "That changes every room in the house — should I go ahead?"
            if convo.messages and convo.messages[-1]["role"] == "assistant":
                convo.messages[-1] = {"role": "assistant", "content": [{"type": "text", "text": reply}]}
        if not reply:
            reply = "Done." if done else "I'm not sure what to do with that — could you rephrase it?"
        log.info("Ask %r -> %s | %s ($%.4f)", text, "; ".join(done) or "no action", reply, cost)
        return {"reply": reply, "actions": done, "awaiting": awaiting, "cost": round(cost, 5)}

    async def _run(self, convo: _Convo, name: str, args: dict) -> tuple:
        fn = self.actions.get(name)
        if fn is None:
            return f"Unknown action {name}.", True
        if name == "start_light_show" and not convo.show_asked \
                and not self.show_running(args.get("room")):
            # In code, not just the prompt (v3.80.1): "alternating blue and white"
            # painted the look AND started the Alternate light show.
            return ("Not started: a light show only starts when the person says \"light "
                    "show\". Words like \"alternating\" mean a still look with different "
                    "colors on different lights: apply_palette with colors. If you already "
                    "did that, you're done. Don't mention light shows in your reply."), True
        if _is_house_wide(name, args):
            sig = _signature(name, args)
            # Confirmed only by a refusal from an EARLIER turn: in testing the model
            # was refused and then re-sent the call with confirmed=true in the same
            # breath, before the person had said anything.
            earlier = sig in convo.pending and convo.pending[sig][2] < convo.turn
            if not ((args.get("confirmed") is True and earlier) or convo.yes_now):
                if sig not in convo.pending:
                    convo.pending[sig] = (name, {k: v for k, v in args.items() if k != "confirmed"},
                                          convo.turn)
                return ("CONFIRMATION NEEDED — not done yet. This changes every room in the "
                        "house. Ask the user to confirm in one short sentence; if they say "
                        "yes, call this tool again with exactly the same arguments plus "
                        "confirmed: true."), False
            convo.pending.pop(sig, None)
        args.pop("confirmed", None)
        try:
            return str(await fn(**args)), False
        except AskError as e:
            return str(e), True
        except TypeError as e:
            return f"Those arguments don't fit {name}: {e}", True
        except Exception as e:
            log.exception("Ask action %s failed", name)
            return f"{name} failed on the hub: {e}", True

    @staticmethod
    def _explain(e: Exception) -> str:
        name = type(e).__name__
        if name == "AuthenticationError":
            return "The Anthropic API key was rejected — check it in Settings."
        if name == "PermissionDeniedError":
            return "That API key isn't allowed to use Claude — check it in the Anthropic console."
        if name == "RateLimitError":
            return "Claude is busy right now — try again in a moment."
        if name in ("APIConnectionError", "APITimeoutError"):
            return "Couldn't reach Claude — is the internet down? Everything else still works."
        if name == "BadRequestError" and "credit" in str(e).lower():
            return "The Anthropic account is out of credit."
        return "Something went wrong reaching Claude — try again."
