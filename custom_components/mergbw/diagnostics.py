"""Diagnostics for MeRGBW devices (Device page -> Download diagnostics)."""

from __future__ import annotations

import time
from typing import Any

from homeassistant.components import bluetooth
from homeassistant.const import CONF_ADDRESS
from homeassistant.core import HomeAssistant

from . import MeRGBWConfigEntry


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: MeRGBWConfigEntry
) -> dict[str, Any]:
    address: str = entry.data[CONF_ADDRESS].upper()
    info = bluetooth.async_last_service_info(hass, address, connectable=True)
    advertisement = None
    if info is not None:
        advertisement = {
            "source": info.source,
            "rssi": info.rssi,
            "seconds_ago": round(time.monotonic() - info.time, 1),
            "connectable": info.connectable,
            "service_uuids": info.service_uuids,
            "manufacturer_data": {str(k): v.hex(" ") for k, v in info.manufacturer_data.items()},
        }
    return {
        "entry": {"data": dict(entry.data), "options": dict(entry.options)},
        "device": entry.runtime_data.diagnostics(),
        "present_in_ha": bluetooth.async_address_present(hass, address, connectable=True),
        "last_advertisement": advertisement,
        "scanner_count": bluetooth.async_scanner_count(hass, connectable=True),
    }
