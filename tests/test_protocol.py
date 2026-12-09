"""Checks protocol.py against frames captured from the MeRGBW app.

Run: python tests/test_protocol.py
"""

import importlib.util
import sys
from datetime import datetime
from pathlib import Path

_path = Path(__file__).parent.parent / "custom_components" / "mergbw" / "protocol.py"
_spec = importlib.util.spec_from_file_location("protocol", _path)
p = importlib.util.module_from_spec(_spec)
sys.modules["protocol"] = p
_spec.loader.exec_module(p)


def h(s: str) -> bytes:
    return bytes.fromhex(s)


RGB = p.PROFILE_RGB
HSV = p.PROFILE_HSV

# Captured from the app talking to an LT-06 "Sunset lights" lamp.
CAPTURED = [
    (p.status_query(), "55 00 ff 05 a6"),
    (p.power(False), "55 01 ff 06 00 a4"),
    (p.power(True), "55 01 ff 06 01 a3"),
    (p.color(RGB, 255, 0, 0), "55 03 ff 08 ff 00 00 a1"),
    (p.color(RGB, 0, 255, 0), "55 03 ff 08 00 ff 00 a1"),
    (p.color(RGB, 0, 0, 255), "55 03 ff 08 00 00 ff a1"),
    (p.brightness(RGB, 42), "55 05 ff 06 2a 76"),
    (p.brightness(RGB, 5), "55 05 ff 06 05 9b"),
    (p.brightness(RGB, 100), "55 05 ff 06 64 3c"),
    (p.time_sync(datetime(2026, 12, 9, 15, 39, 30)), "55 0c ff 0d 07 ea 0c 09 0f 27 1e 03 35"),
    (p.time_sync(datetime(2026, 12, 9, 15, 40, 10)), "55 0c ff 0d 07 ea 0c 09 0f 28 0a 03 48"),
]
for built, expected in CAPTURED:
    assert built == h(expected), f"{built.hex(' ')} != {expected}"

# HSV profile: payload encoding per homey-mergbw (frame built with same checksum).
assert p.color(HSV, 0, 0, 255)[4:-1] == h("00 f0 03 e8")  # hue 240, sat 1000
assert p.brightness(HSV, 100)[4:-1] == h("03 e8")  # (95+5)*10 = 1000
assert p.brightness(HSV, 1)[4:-1] == h("00 3c")  # (1+5)*10 = 60

# Status replies.
cmd, payload = p.parse_reply(h("56 00 ff 0f 01 50 00 00 00 00 00 00 00 00 dd"))
assert cmd == p.CMD_STATUS
st = p.parse_status(RGB, payload)
assert st.is_on and st.brightness == 80
st = p.parse_status(RGB, p.parse_reply(h("56 00 ff 0f 00 64 00 00 00 00 00 00 00 00 ca"))[1])
assert not st.is_on and st.brightness == 100

# Model detection from advertisement (HA strips the 0xFFFF company id).
mfr = {0xFFFF: h("ff ff ff ff 00 00 05 4c 54 2d 30 36 00 00 00 00 00 00 01 00 00 00 10 00 00")}
assert p.model_from_manufacturer_data(mfr) == "LT-06"
assert p.profile_for_model("LT-06") == RGB
assert p.profile_for_model("XYZ") is None

print(f"OK – {len(CAPTURED)} captured frames match, HSV/model checks pass")
