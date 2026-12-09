"""MeRGBW Bluetooth light integration."""

from __future__ import annotations

import logging

from homeassistant.components import bluetooth
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_ADDRESS, EVENT_HOMEASSISTANT_STOP, Platform
from homeassistant.core import Event, HomeAssistant, callback
from homeassistant.exceptions import ConfigEntryNotReady

from .const import CONF_IDLE_TIMEOUT, CONF_PROFILE, DEFAULT_IDLE_TIMEOUT
from .device import MeRGBWDevice
from .protocol import PROFILE_RGB

_LOGGER = logging.getLogger(__name__)

PLATFORMS: list[Platform] = [Platform.LIGHT]

type MeRGBWConfigEntry = ConfigEntry[MeRGBWDevice]


def get_profile(entry: ConfigEntry) -> str:
    """Options override the profile chosen during setup."""
    return entry.options.get(CONF_PROFILE, entry.data.get(CONF_PROFILE, PROFILE_RGB))


def get_idle_timeout(entry: ConfigEntry) -> int:
    return int(entry.options.get(CONF_IDLE_TIMEOUT, DEFAULT_IDLE_TIMEOUT))


async def async_setup_entry(hass: HomeAssistant, entry: MeRGBWConfigEntry) -> bool:
    address: str = entry.data[CONF_ADDRESS].upper()
    ble_device = bluetooth.async_ble_device_from_address(hass, address, connectable=True)
    if ble_device is None:
        raise ConfigEntryNotReady(f"MeRGBW device {address} not found (no connectable proxy in range?)")

    @callback
    def _last_seen() -> float | None:
        info = bluetooth.async_last_service_info(hass, address, connectable=True)
        return info.time if info is not None else None

    device = MeRGBWDevice(ble_device, get_profile(entry), get_idle_timeout(entry), _last_seen)

    @callback
    def _async_update_ble(
        service_info: bluetooth.BluetoothServiceInfoBleak,
        change: bluetooth.BluetoothChange,
    ) -> None:
        device.on_advertisement(service_info.device)

    entry.async_on_unload(
        bluetooth.async_register_callback(
            hass,
            _async_update_ble,
            bluetooth.BluetoothCallbackMatcher(address=address, connectable=True),
            bluetooth.BluetoothScanningMode.PASSIVE,
        )
    )

    @callback
    def _async_unavailable(service_info: bluetooth.BluetoothServiceInfoBleak) -> None:
        # No advertisements for a while. Expected while we hold the
        # connection; otherwise the device is off, in standby or out of range.
        device.set_present(False)

    entry.async_on_unload(
        bluetooth.async_track_unavailable(hass, _async_unavailable, address, connectable=True)
    )

    async def _async_stop(event: Event) -> None:
        # Close the link cleanly so the device does not stay half-connected
        # on the proxy (it would stop advertising until power-cycled).
        await device.stop()

    entry.async_on_unload(hass.bus.async_listen_once(EVENT_HOMEASSISTANT_STOP, _async_stop))
    entry.async_on_unload(entry.add_update_listener(_async_reload))

    # No BLE connection here: connecting can take a long time and must not
    # block Home Assistant startup. The light entity polls in the background.
    entry.runtime_data = device
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def _async_reload(hass: HomeAssistant, entry: MeRGBWConfigEntry) -> None:
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass: HomeAssistant, entry: MeRGBWConfigEntry) -> bool:
    if unload_ok := await hass.config_entries.async_unload_platforms(entry, PLATFORMS):
        await entry.runtime_data.stop()
    return unload_ok
