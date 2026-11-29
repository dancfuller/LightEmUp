#!/usr/bin/env python3
"""Put colors on named lights right now, through the Pi's POST /api/paint.

No AI, no cost, nothing saved: it's for trying a palette before deciding to
keep it. The Pi deals the colors exactly as a palette schedule would
(neighbors differ, segmented lights run them along their segments, the Govee
color calibration applies).

  python tools/paint.py --lights "Globe Lights,Hex Lights,Rope Light" \\
      --colors "#FFC48C,#D20028,#FF8C00,#008228,#FF4664" --brightness 100
  python tools/paint.py --room "Exterior Front" --palette Snowberry

Lights are matched by name the way Ask matches them (exact, case-insensitive).
--room alone paints the whole room. Brightness omitted keeps their level.
Drives REAL lights: say which ones before running it.
"""
import argparse
import json
import os
import sys
import urllib.error
import urllib.request

PI = os.environ.get("LIGHTEMUP", "http://lightemup:8420")
SECONDS_PER_CLOUD_CALL = 5.5   # measured: segment calls land ~5-6s apart


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--lights", default="", help="comma-separated light names")
    ap.add_argument("--room", help="limit names to this room, or paint all of it")
    ap.add_argument("--colors", default="", help="comma-separated #RRGGBB")
    ap.add_argument("--palette", help="a library palette by exact name")
    ap.add_argument("--brightness", type=int, help="1-100; omitted keeps the level")
    a = ap.parse_args()
    body = {"lights": [s.strip() for s in a.lights.split(",") if s.strip()],
            "room": a.room, "palette": a.palette, "brightness": a.brightness,
            "colors": [s.strip() for s in a.colors.split(",") if s.strip()]}
    req = urllib.request.Request(f"{PI}/api/paint", data=json.dumps(body).encode(),
                                 method="POST", headers={"Content-Type": "application/json"})
    try:
        res = json.loads(urllib.request.urlopen(req, timeout=30).read())
    except urllib.error.HTTPError as e:
        print("refused:", json.loads(e.read() or b"{}").get("detail", e.reason))
        return 1
    secs = round(res.get("cloud_calls", 0) * SECONDS_PER_CLOUD_CALL)
    print(f"painting {', '.join(res['painted'])} at "
          + ", ".join(f"{r} {b}%" for r, b in res["levels"].items()))
    print(f"colors: {' '.join('#%02X%02X%02X' % tuple(c) for c in res['colors'])}")
    print(f"segmented lights fill in over ~{secs}s" if secs else "done")
    return 0


if __name__ == "__main__":
    sys.exit(main())
