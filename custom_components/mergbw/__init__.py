"""MeRGBW Bluetooth light integration."""

from __future__ import annotations

import logging

from bleak_retry_connector import BLEAK_RETRY_EXCEPTIONS

from homeassistant.components import bluetooth
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_ADDRESS, Platform
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import ConfigEntryNotReady

from .const import CONF_PROFILE
from .device import MeRGBWDevice
from .protocol import PROFILE_RGB

_LOGGER = logging.getLogger(__name__)

PLATFORMS: list[Platform] = [Platform.LIGHT]

type MeRGBWConfigEntry = ConfigEntry[MeRGBWDevice]


def get_profile(entry: ConfigEntry) -> str:
    """Options override the profile chosen during setup."""
    return entry.options.get(CONF_PROFILE, entry.data.get(CONF_PROFILE, PROFILE_RGB))


async def async_setup_entry(hass: HomeAssistant, entry: MeRGBWConfigEntry) -> bool:
    address: str = entry.data[CONF_ADDRESS]
    ble_device = bluetooth.async_ble_device_from_address(hass, address.upper(), connectable=True)
    if ble_device is None:
        raise ConfigEntryNotReady(f"MeRGBW device {address} not found (no connectable proxy in range?)")

    device = MeRGBWDevice(ble_device, get_profile(entry))

    @callback
    def _async_update_ble(
        service_info: bluetooth.BluetoothServiceInfoBleak,
        change: bluetooth.BluetoothChange,
    ) -> None:
        device.set_ble_device(service_info.device)

    entry.async_on_unload(
        bluetooth.async_register_callback(
            hass,
            _async_update_ble,
            bluetooth.BluetoothCallbackMatcher(address=address, connectable=True),
            bluetooth.BluetoothScanningMode.PASSIVE,
        )
    )
    entry.async_on_unload(entry.add_update_listener(_async_reload))

    try:
        await device.update()
    except BLEAK_RETRY_EXCEPTIONS as err:
        # Reachable via advertisements but busy (e.g. app connected);
        # set up anyway, state is fetched on the next poll.
        _LOGGER.warning("Initial status of %s failed: %s", address, err)

    entry.runtime_data = device
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def _async_reload(hass: HomeAssistant, entry: MeRGBWConfigEntry) -> None:
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass: HomeAssistant, entry: MeRGBWConfigEntry) -> bool:
    if unload_ok := await hass.config_entries.async_unload_platforms(entry, PLATFORMS):
        await entry.runtime_data.stop()
    return unload_ok
