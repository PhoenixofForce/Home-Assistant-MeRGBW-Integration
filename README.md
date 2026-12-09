# MeRGBW – Home Assistant

Local Bluetooth control for lights made for the **MeRGBW** app
(e.g. Amazon "Sunset lights" lamps, "LED Lights" strips). No cloud, no app.
Works through ESPHome Bluetooth proxies (`bluetooth_proxy: active: true`).

Every MeRGBW device (service UUID `0x3519`) is discovered automatically;
add as many as you like.

## Installation (HACS)

HACS → ⋮ → Custom repositories → add this repo URL, category *Integration* →
install "MeRGBW" → restart Home Assistant → Settings → Devices & services.

Close the MeRGBW app before setup – devices accept only one connection.

## Command formats

All MeRGBW devices share the same frame format, but the color and brightness
payloads differ per device family. The model tag in the advertisement selects
the format automatically; for unknown models pick it during setup (changeable
via *Configure*).

| Format | Known models          | Color (cmd 03)               | Brightness (cmd 05)          |
|--------|-----------------------|------------------------------|------------------------------|
| RGB    | LT-06 (Sunset lights) | R G B                        | 1 byte, 1–100 %              |
| HSV    | TG201A (LED strips)   | hue 0–360, sat 0–1000 (u16)  | u16, `(i+5)*10`, i = 0–95    |

## Protocol

Write to `FFF3`, replies via notify on `FFF4`:

```
55 <cmd> FF <total len> <payload…> <~sum(previous bytes) & 0xFF>
```

| cmd | function   | payload                                  |
|-----|------------|------------------------------------------|
| 00  | status     | reply `56 00 ff 0f <on> <bri%> …`        |
| 01  | power      | `01` on / `00` off                       |
| 03  | color      | see table above                          |
| 05  | brightness | see table above                          |
| 0C  | clock sync | year(u16) month day h m s weekday(Mo=1)  |

The HSV format and the TG201A model tag come from
[homey-mergbw](https://github.com/smarthomesven/homey-mergbw); the RGB format
was captured from an LT-06 lamp. `python tests/test_protocol.py` checks the
encoder against the captured frames.
