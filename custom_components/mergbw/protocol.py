"""Pure protocol helpers for MeRGBW BLE lights (no Home Assistant imports).

All MeRGBW devices advertise service UUID 0x3519 and expose a GATT service
0xFFF0 with a write characteristic 0xFFF3 and a notify characteristic 0xFFF4.

Frame layout (host -> device):

    55 <cmd> FF <len> <payload...> <chk>

    len = total frame length incl. header and checksum
    chk = (~sum(all previous bytes)) & 0xFF

Replies (notify) start with 0x56 and echo <cmd>. Their last byte does not
follow the same checksum and is ignored.

The color and brightness payloads differ between device families
("profiles"):

    rgb  – e.g. LT-06 "Sunset lights" (verified by HCI capture)
           color      03: R G B
           brightness 05: 1 byte, percent 1..100
    hsv  – e.g. TG201A "LED Lights" strips (per homey-mergbw project)
           color      03: hue(2 bytes BE, 0..360) sat(2 bytes BE, 0..1000)
           brightness 05: 2 bytes BE, (i + 5) * 10 with i = 0..95
"""

from __future__ import annotations

import colorsys
import re
from dataclasses import dataclass
from datetime import datetime

HEADER_TX = 0x55
HEADER_RX = 0x56

CMD_STATUS = 0x00
CMD_POWER = 0x01
CMD_COLOR = 0x03
CMD_BRIGHTNESS = 0x05
CMD_TIME_SYNC = 0x0C

PROFILE_RGB = "rgb"
PROFILE_HSV = "hsv"
PROFILES = (PROFILE_RGB, PROFILE_HSV)

# Model tag (from manufacturer data) -> profile. Unknown models ask the user.
KNOWN_MODELS: dict[str, str] = {
    "LT-06": PROFILE_RGB,
    "TG201A": PROFILE_HSV,
}


# --------------------------------------------------------------------- frames


def checksum(data: bytes) -> int:
    return (~sum(data)) & 0xFF


def build_frame(cmd: int, payload: bytes = b"") -> bytes:
    frame = bytes([HEADER_TX, cmd, 0xFF, 5 + len(payload)]) + payload
    return frame + bytes([checksum(frame)])


def status_query() -> bytes:
    return build_frame(CMD_STATUS)


def power(on: bool) -> bytes:
    return build_frame(CMD_POWER, bytes([1 if on else 0]))


def color(profile: str, red: int, green: int, blue: int) -> bytes:
    red, green, blue = (_clamp(v, 0, 255) for v in (red, green, blue))
    if profile == PROFILE_HSV:
        hue, sat, _ = colorsys.rgb_to_hsv(red / 255, green / 255, blue / 255)
        return build_frame(
            CMD_COLOR, _u16(round(hue * 360)) + _u16(round(sat * 1000))
        )
    return build_frame(CMD_COLOR, bytes([red, green, blue]))


def brightness(profile: str, percent: int) -> bytes:
    """Brightness in percent (1-100)."""
    percent = _clamp(percent, 1, 100)
    if profile == PROFILE_HSV:
        return build_frame(CMD_BRIGHTNESS, _u16((round(percent * 95 / 100) + 5) * 10))
    return build_frame(CMD_BRIGHTNESS, bytes([percent]))


def time_sync(now: datetime) -> bytes:
    """Clock sync as sent by the app on connect (weekday: Mon=1 .. Sun=7)."""
    return build_frame(
        CMD_TIME_SYNC,
        _u16(now.year)
        + bytes([now.month, now.day, now.hour, now.minute, now.second, now.isoweekday()]),
    )


# -------------------------------------------------------------------- replies


@dataclass
class Status:
    is_on: bool
    brightness: int | None  # percent, only known for some profiles


def parse_reply(data: bytes) -> tuple[int, bytes] | None:
    """Split a notification into (cmd, payload) or return None."""
    if len(data) < 5 or data[0] != HEADER_RX:
        return None
    return data[1], bytes(data[4:-1])


def parse_status(profile: str, payload: bytes) -> Status | None:
    if len(payload) < 1:
        return None
    bri = None
    if profile == PROFILE_RGB and len(payload) >= 2 and 0 < payload[1] <= 100:
        bri = payload[1]
    return Status(is_on=payload[0] == 1, brightness=bri)


# ---------------------------------------------------------------- advertising

_MODEL_RE = re.compile(rb"[A-Z0-9][A-Z0-9\-]{3,15}")


def model_from_manufacturer_data(manufacturer_data: dict[int, bytes]) -> str | None:
    """Extract the ASCII model tag (e.g. 'LT-06') from manufacturer data."""
    for value in manufacturer_data.values():
        if match := _MODEL_RE.search(bytes(value)):
            return match.group().decode()
    return None


def profile_for_model(model: str | None) -> str | None:
    return KNOWN_MODELS.get(model or "")


# -------------------------------------------------------------------- helpers


def _u16(value: int) -> bytes:
    return bytes([(value >> 8) & 0xFF, value & 0xFF])


def _clamp(value: int, low: int, high: int) -> int:
    return max(low, min(high, int(value)))
