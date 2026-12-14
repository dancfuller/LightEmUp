"""AiDot (formerly Linkind) Wi-Fi lights: the local protocol, plus the one cloud call
that hands out each light's keys.

How AiDot lights talk (read from AiDot's own MIT-licensed python-AiDot, v0.3.59):
- **Control is local**: a TCP connection to the light on port 10000. Each frame is
  an 8-byte header (magic 0x1EED, a message type, the body length) followed by JSON
  encrypted with AES-128-ECB under the light's own key. A session starts with a
  `loginReq` carrying the account's user id and the light's password; the light
  answers with an `ascNumber` that every later command repeats.
- **The keys come from the cloud, once.** Each light's AES key and password are
  issued when it's added in the AiDot app, and the only way to get them is the
  account's device list on AiDot's servers. `cloud_fetch` signs in, reads that list
  and returns the lights. The account password is used for that one request and
  never stored; nothing here talks to the cloud again.
- **Discovery** is an encrypted broadcast to UDP 6666 under a fixed key every
  AiDot app uses. A light answers with its device id, MAC and model.

Values on the wire: `OnOff` 0/1, `Dimming` 0-100, `CCT` in Kelvin, `RGBW` one
32-bit signed integer packing R, G, B, W from the top byte down.

This module knows nothing about rooms or config: main.py owns that, the same split
as kasa.py and discovery.py.
"""

from __future__ import annotations

import asyncio
import base64
import ctypes
import hashlib
import json
import socket
import struct
import time
import uuid
from datetime import datetime
from typing import Any, Optional

import httpx
from cryptography.hazmat.primitives import padding as sym_padding
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import padding as asym_padding
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

PORT = 10000
DISCOVERY_PORT = 6666
MAGIC = 0x1EED

# AiDot's app id and the public key their sign-in encrypts the password with. Both
# are published in python-AiDot (login_const.py); they identify the app, not a user.
APP_ID = "1383974540041977857"
API_URL = "https://prod-{region}-api.arnoo.com/v35"
_PUBLIC_KEY_PEM = b"""
-----BEGIN PUBLIC KEY-----
MIGfMA0GCSqGSIb3DQEBAQUAA4GNADCBiQKBgQCtQAnPCi8ksPnS1Du6z96PsKfN
p2Gp/f/bHwlrAdplbX3p7/TnGpnbJGkLq8uRxf6cw+vOthTsZjkPCF7CatRvRnTj
c9fcy7yE0oXa5TloYyXD6GkxgftBbN/movkJJGQCc7gFavuYoAdTRBOyQoXBtm0m
kXMSjXOldI/290b9BQIDAQAB
-----END PUBLIC KEY-----
"""
# The discovery broadcast's key: the same for every AiDot app and light.
_DISCOVERY_KEY = bytes(b"T54uednca587".ljust(32, b"\x00"))

# Sign-in failure codes AiDot's servers answer with.
ERR_BAD_PASSWORD = 560080


class AidotError(Exception):
    """A sign-in or a light refused, or answered something we can't read."""


# ── encryption ───────────────────────────────────────────────────────────────

def _encrypt(data: bytes, key: bytes) -> bytes:
    padder = sym_padding.PKCS7(128).padder()
    padded = padder.update(data) + padder.finalize()
    enc = Cipher(algorithms.AES(key), modes.ECB()).encryptor()
    return enc.update(padded) + enc.finalize()


def _decrypt(data: bytes, key: bytes) -> bytes:
    dec = Cipher(algorithms.AES(key), modes.ECB()).decryptor()
    padded = dec.update(data) + dec.finalize()
    unpadder = sym_padding.PKCS7(128).unpadder()
    return unpadder.update(padded) + unpadder.finalize()


def light_key(aes_key: str) -> bytes:
    """A light's AES key as the cloud gives it (a short string) → 16 bytes."""
    raw = aes_key.encode()[:16]
    return raw + b"\x00" * (16 - len(raw))


def _rsa(text: str) -> str:
    key = serialization.load_pem_public_key(_PUBLIC_KEY_PEM)
    return base64.b64encode(key.encrypt(text.encode(), asym_padding.PKCS1v15())).decode()


# ── values ───────────────────────────────────────────────────────────────────

def slug(mac: str) -> str:
    """Colon-free lowercase mac: the light's identity (its IP is DHCP)."""
    return (mac or "").replace(":", "").replace("-", "").lower()


def pack_rgbw(r: int, g: int, b: int, w: int = 0) -> int:
    v = ((r & 255) << 24) | ((g & 255) << 16) | ((b & 255) << 8) | (w & 255)
    return ctypes.c_int32(v).value


def unpack_rgbw(v: int) -> tuple[int, int, int, int]:
    u = ctypes.c_uint32(int(v)).value
    return (u >> 24) & 255, (u >> 16) & 255, (u >> 8) & 255, u & 255


def state_from_attr(attr: dict) -> dict:
    """The light's own report → LightEmUp's light state (only the keys it sent)."""
    out: dict[str, Any] = {}
    if attr.get("OnOff") is not None:
        out["on"] = bool(attr["OnOff"])
    if attr.get("Dimming") is not None:
        out["brightness"] = max(0, min(100, int(attr["Dimming"])))
    if attr.get("RGBW") is not None:
        r, g, b, w = unpack_rgbw(attr["RGBW"])
        out["color"] = {"r": r, "g": g, "b": b}
        if w:
            out["w"] = w
    if attr.get("CCT") is not None:
        out["color_temp"] = int(attr["CCT"])
    return out


# ── the cloud: once, for the keys ────────────────────────────────────────────

def terminal_id(seed: str) -> str:
    """A stable per-install id for the sign-in, like the app's own."""
    return hashlib.md5(seed.encode()).hexdigest()


def new_terminal_seed() -> str:
    return uuid.uuid4().hex


def _light_from_cloud(d: dict) -> Optional[dict]:
    """One device from the account's list → what LightEmUp keeps, or None if it
    isn't a light this can drive (no local key)."""
    keys = d.get("aesKey") or []
    if d.get("type") != "light" or not keys or not keys[0]:
        return None
    rgbw = cct = False
    cct_min = cct_max = None
    for svc in ((d.get("product") or {}).get("serviceModules") or []):
        ident = svc.get("identity")
        if ident == "control.light.rgbw":
            rgbw = cct = True
        elif ident == "control.light.cct":
            cct = True
            props = (svc.get("properties") or [{}])[0]
            try:
                cct_min, cct_max = int(props.get("minValue")), int(props.get("maxValue"))
            except (TypeError, ValueError):
                pass
    return {
        "id": d.get("id"),
        "name": d.get("name") or "",
        "mac": (d.get("mac") or "").upper(),
        "model": d.get("modelId") or "",
        "aes_key": keys[0],
        "password": d.get("password") or "",
        "simple_version": d.get("simpleVersion"),
        "ip": ((d.get("properties") or {}).get("ipAddress")) or None,
        "rgbw": rgbw,
        "cct": cct,
        "cct_min": cct_min or 2700,
        "cct_max": cct_max or 6500,
    }


async def cloud_fetch(username: str, password: str, *, seed: str,
                      country: str = "United States", region: str = "us",
                      timeout: float = 20.0) -> dict:
    """Sign in to the AiDot account and return {"user_id", "lights": [...]}.

    The only call that reaches AiDot's servers. The password is RSA-encrypted for
    the request, as the app does, and is not kept."""
    base = API_URL.format(region=region)
    head = {"Appid": APP_ID, "Terminal": "app"}
    async with httpx.AsyncClient(timeout=timeout) as client:
        r = await client.post(f"{base}/users/loginWithFreeVerification", headers=head, json={
            "countryKey": f"region:{country}",
            "username": username,
            "password": _rsa(password),
            "terminalId": terminal_id(seed),
            "webVersion": "0.5.0",
            "area": "America/New_York",
            "UTC": "UTC-5",
        })
        try:
            body = r.json()
        except ValueError:
            body = {}
        if r.status_code >= 400 or not body.get("accessToken"):
            if body.get("code") == ERR_BAD_PASSWORD:
                raise AidotError("AiDot didn't accept that email and password.")
            raise AidotError(f"AiDot sign-in failed ({r.status_code}"
                             f"{', code ' + str(body.get('code')) if body.get('code') else ''}).")
        user_id = body.get("id")
        auth = {**head, "Token": body["accessToken"]}

        async def get(path: str):
            resp = await client.get(f"{base}{path}", headers=auth)
            if resp.status_code >= 400:
                raise AidotError(f"AiDot refused {path.split('?')[0]} ({resp.status_code}).")
            return resp.json()

        devices: list[dict] = []
        for house in (await get("/houses")) or []:
            if house.get("isOwner") is False:
                continue
            devices.extend((await get(f"/devices?houseId={house['id']}")) or [])
        product_ids = sorted({d.get("productId") for d in devices if d.get("productId")})
        if product_ids:
            products = {p.get("id"): p for p in (await get(f"/products/{','.join(product_ids)}")) or []}
            for d in devices:
                d["product"] = products.get(d.get("productId")) or {}
    lights = [x for x in (_light_from_cloud(d) for d in devices) if x]
    return {"user_id": user_id, "lights": lights}


# ── the local protocol ───────────────────────────────────────────────────────

def _frame(body: bytes, msgtype: int = 1) -> bytes:
    return struct.pack(">HhI", MAGIC, msgtype, len(body)) + body


async def _read_frame(reader: asyncio.StreamReader, key: bytes, timeout: float) -> dict:
    head = await asyncio.wait_for(reader.readexactly(8), timeout)
    _magic, _type, size = struct.unpack(">HHI", head)
    body = await asyncio.wait_for(reader.readexactly(size), timeout)
    return json.loads(_decrypt(body, key).decode())


class Session:
    """One logged-in TCP connection to one light. Short-lived by design: open,
    send, read the answer, close. A light holds few connections, and the AiDot app
    or Google Home may hold one too, so LightEmUp never keeps one open."""

    def __init__(self, light: dict, user_id: str, ip: str, *, timeout: float = 3.0):
        self.light = light
        self.user_id = str(user_id)
        self.ip = ip
        self.key = light_key(light["aes_key"])
        self.timeout = timeout
        self.reader: Optional[asyncio.StreamReader] = None
        self.writer: Optional[asyncio.StreamWriter] = None
        self.asc = 1
        self.seq = 1
        self.attr: dict = {}

    async def __aenter__(self) -> "Session":
        self.reader, self.writer = await asyncio.wait_for(
            asyncio.open_connection(self.ip, PORT), self.timeout)
        sock = self.writer.get_extra_info("socket")
        if sock is not None:
            sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        await self._login()
        return self

    async def __aexit__(self, *exc) -> None:
        if self.writer is not None:
            try:
                self.writer.close()
                await asyncio.wait_for(self.writer.wait_closed(), 1.0)
            except Exception:
                pass

    async def _send(self, msg: dict, msgtype: int = 1) -> None:
        self.writer.write(_frame(_encrypt(json.dumps(msg).encode(), self.key), msgtype))
        await self.writer.drain()

    async def _login(self) -> None:
        await self._send({
            "service": "device", "method": "loginReq",
            "seq": str(int(time.time() * 1000))[-9:],
            "srcAddr": self.user_id, "deviceId": self.light["id"],
            "payload": {"userId": self.user_id, "password": self.light["password"],
                        "timestamp": datetime.now().strftime("%Y-%m-%d %H:%M:%S.%f"),
                        "ascNumber": 1},
        })
        resp = await _read_frame(self.reader, self.key, self.timeout)
        code = (resp.get("ack") or {}).get("code")
        if code != 200:
            raise AidotError(f"the light refused the login (code {code})")
        self.asc = int((resp.get("payload") or {}).get("ascNumber") or 0) + 1

    def _action(self, method: str, attr) -> dict:
        self.seq += 1
        uid = self.user_id
        payload: dict[str, Any] = {"devId": "", "parentId": "", "userId": "", "password": "",
                                   "attr": attr, "channel": "tcp", "ascNumber": self.asc}
        msg: dict[str, Any] = {"method": method, "service": "device", "clientId": "",
                               "srcAddr": "0." + uid, "seq": "leu" + str(self.seq).zfill(5),
                               "tst": int(time.time() * 1000), "deviceId": self.light["id"]}
        if self.light.get("simple_version") is not None:
            msg["clientId"] = "leu-" + uid
            payload.update(devId=self.light["id"], parentId=self.light["id"],
                           userId=uid, password=self.light["password"])
        msg["payload"] = payload
        return msg

    async def _collect(self, wait: float) -> dict:
        """Read what the light reports for up to `wait` seconds; merge its attrs."""
        end = time.monotonic() + wait
        while True:
            left = end - time.monotonic()
            if left <= 0:
                break
            try:
                resp = await _read_frame(self.reader, self.key, left)
            except (asyncio.TimeoutError, asyncio.IncompleteReadError):
                break
            p = resp.get("payload") or {}
            if p.get("ascNumber"):
                self.asc = int(p["ascNumber"])
            if isinstance(p.get("attr"), dict):
                self.attr.update(p["attr"])
                if {"OnOff", "Dimming"} <= set(self.attr):
                    # A full report: no need to wait out the clock.
                    end = min(end, time.monotonic() + 0.15)
        return dict(self.attr)

    async def read(self, wait: float = 1.5) -> dict:
        """Ask for the light's attributes and return its answer (raw)."""
        await self._send(self._action("getDevAttrReq", []))
        return await self._collect(wait)

    async def set(self, attr: dict, wait: float = 0.8) -> dict:
        """Send attributes ({"OnOff": 1, "Dimming": 40, ...}); return what the
        light reported back within `wait` (often the new values, or nothing)."""
        await self._send(self._action("setDevAttrReq", attr))
        return await self._collect(wait)


async def get_state(light: dict, user_id: str, ip: str, *, timeout: float = 3.0) -> Optional[dict]:
    """The light's power, level and color as LightEmUp state, or None if it didn't
    answer."""
    try:
        async with Session(light, user_id, ip, timeout=timeout) as s:
            attr = await s.read()
    except (OSError, asyncio.TimeoutError, asyncio.IncompleteReadError, AidotError, ValueError):
        return None
    return state_from_attr(attr) if attr else None


def attrs_for(*, on: Optional[bool] = None, brightness: Optional[int] = None,
              color: Optional[dict] = None, color_temp: Optional[int] = None) -> dict:
    """LightEmUp's command → the light's attributes. A color and a white are
    exclusive; color wins."""
    a: dict[str, Any] = {}
    if on is not None:
        a["OnOff"] = 1 if on else 0
    if brightness is not None:
        a["Dimming"] = max(1, min(100, int(round(brightness))))
    if color is not None:
        a["RGBW"] = pack_rgbw(int(color.get("r", 0)), int(color.get("g", 0)), int(color.get("b", 0)))
    elif color_temp is not None:
        a["CCT"] = int(color_temp)
    return a


async def send(light: dict, user_id: str, ip: str, attr: dict, *,
               timeout: float = 3.0) -> tuple[bool, dict]:
    """Send attributes to a light. Returns (delivered, what it reported back).
    Delivered means the light accepted the login and the write went out."""
    try:
        async with Session(light, user_id, ip, timeout=timeout) as s:
            got = await s.set(attr)
    except (OSError, asyncio.TimeoutError, asyncio.IncompleteReadError, AidotError, ValueError):
        return False, {}
    return True, got


# ── discovery ────────────────────────────────────────────────────────────────

class _Discovery(asyncio.DatagramProtocol):
    def __init__(self):
        self.found: dict[str, dict] = {}

    def datagram_received(self, data, addr):
        try:
            msg = json.loads(_decrypt(data, _DISCOVERY_KEY).decode())
        except Exception:
            return
        p = msg.get("payload") or {}
        if p.get("devId"):
            self.found[p["devId"]] = {"id": p["devId"], "ip": addr[0],
                                      "mac": (p.get("mac") or "").upper(),
                                      "model": p.get("productModel") or ""}


async def discover(user_id: str = "0", wait: float = 2.0, repeats: int = 3) -> dict[str, dict]:
    """Broadcast for AiDot lights; returns {device_id: {id, ip, mac, model}}."""
    loop = asyncio.get_running_loop()
    proto = _Discovery()
    transport, _ = await loop.create_datagram_endpoint(
        lambda: proto, local_addr=("0.0.0.0", 0), allow_broadcast=True)
    try:
        for i in range(repeats):
            now = int(time.time() * 1000)
            msg = {"protocolVer": "2.0.0", "service": "device", "method": "devDiscoveryReq",
                   "seq": str(now + 1)[-9:], "srcAddr": f"0.{user_id}", "tst": now,
                   "payload": {"extends": {}, "localCtrFlag": 1, "timestamp": str(now)}}
            transport.sendto(_encrypt(json.dumps(msg).encode(), _DISCOVERY_KEY),
                             ("255.255.255.255", DISCOVERY_PORT))
            await asyncio.sleep(wait / repeats)
    finally:
        transport.close()
    return proto.found
