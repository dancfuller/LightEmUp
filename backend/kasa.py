"""TP-Link Kasa smart switches over the LAN (v3.72.0).

The HS103 and its relatives speak Kasa's original local protocol: JSON,
"encrypted" with a rolling XOR (autokey 171), over TCP port 9999 with a 4-byte
length prefix, or over UDP 9999 without it for discovery. No login, no cloud.
Newer Kasa firmware uses an authenticated protocol (KLAP) instead; a switch that
speaks only that simply never answers here.

Unlike Govee's LAN control, every TCP command gets a reply carrying
`err_code`, so a command that didn't land is known at once and no read-back
check is needed. This module knows nothing about rooms or config; main.py does.
"""
import asyncio
import json
import logging
import socket
import struct

log = logging.getLogger("lightemup.kasa")

PORT = 9999
TCP_TIMEOUT_S = 2.0
DISCOVER_WINDOW_S = 2.0
_SYSINFO = '{"system":{"get_sysinfo":{}}}'


def _encrypt(text: str) -> bytes:
    key, out = 171, bytearray()
    for ch in text.encode():
        key ^= ch
        out.append(key)
    return bytes(out)


def _decrypt(data: bytes) -> str:
    key, out = 171, bytearray()
    for ch in data:
        out.append(key ^ ch)
        key = ch
    return out.decode(errors="replace")


def slug(mac: str) -> str:
    """Colon-free lowercase mac: the switch's identity (its IP is DHCP)."""
    return (mac or "").replace(":", "").replace("-", "").lower()


def _info(sysinfo: dict, ip: str) -> dict:
    return {
        "ip": ip,
        "mac": sysinfo.get("mac") or sysinfo.get("mic_mac") or "",
        "alias": sysinfo.get("alias") or "",
        "model": sysinfo.get("model") or "",
        "on": bool(sysinfo.get("relay_state")),
        "rssi": sysinfo.get("rssi"),
    }


async def _request(ip: str, payload: str) -> dict:
    """One command, one reply. Raises on no answer or a garbled one."""
    reader, writer = await asyncio.wait_for(
        asyncio.open_connection(ip, PORT), TCP_TIMEOUT_S)
    try:
        body = _encrypt(payload)
        writer.write(struct.pack(">I", len(body)) + body)
        await writer.drain()
        size = struct.unpack(">I", await asyncio.wait_for(reader.readexactly(4), TCP_TIMEOUT_S))[0]
        data = await asyncio.wait_for(reader.readexactly(size), TCP_TIMEOUT_S)
        return json.loads(_decrypt(data))
    finally:
        writer.close()
        try:
            await writer.wait_closed()
        except Exception:
            pass


async def get_state(ip: str) -> dict | None:
    """The switch's identity and power, or None if it didn't answer."""
    try:
        reply = await _request(ip, _SYSINFO)
        return _info(reply["system"]["get_sysinfo"], ip)
    except Exception as e:
        log.debug("Kasa %s: no state (%s)", ip, e)
        return None


async def set_power(ip: str, on: bool) -> bool:
    """Switch the relay. True only when the switch answered err_code 0."""
    payload = json.dumps({"system": {"set_relay_state": {"state": 1 if on else 0}}})
    try:
        reply = await _request(ip, payload)
        return reply.get("system", {}).get("set_relay_state", {}).get("err_code") == 0
    except Exception as e:
        log.debug("Kasa %s: switch failed (%s)", ip, e)
        return False


def _discover_blocking(window_s: float) -> list:
    found = {}
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        sock.settimeout(0.3)
        probe = _encrypt(_SYSINFO)
        import time
        end = time.monotonic() + window_s
        sent = 0
        while time.monotonic() < end:
            if sent < 3:       # a broadcast can be lost; say it a few times
                sock.sendto(probe, ("255.255.255.255", PORT))
                sent += 1
            try:
                data, addr = sock.recvfrom(4096)
            except socket.timeout:
                continue
            try:
                info = _info(json.loads(_decrypt(data))["system"]["get_sysinfo"], addr[0])
            except Exception:
                continue
            if info["mac"]:
                found[slug(info["mac"])] = info
    finally:
        sock.close()
    return list(found.values())


async def discover(window_s: float = DISCOVER_WINDOW_S) -> list:
    """Every Kasa switch that answers a broadcast within the window."""
    return await asyncio.to_thread(_discover_blocking, window_s)
