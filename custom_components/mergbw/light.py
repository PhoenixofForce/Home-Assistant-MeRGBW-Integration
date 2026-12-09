"""Light entity for MeRGBW devices."""

from __future__ import annotations

import logging
from datetime import timedelta
from typing import Any

from bleak_retry_connector import BLEAK_RETRY_EXCEPTIONS

from homeassistant.components import bluetooth
from homeassistant.components.light import (
    ATTR_BRIGHTNESS,
    ATTR_RGB_COLOR,
    ColorMode,
    LightEntity,
)
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.device_registry import CONNECTION_BLUETOOTH, DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import MeRGBWConfigEntry
from .const import CONF_MODEL, DOMAIN
from .device import MeRGBWDevice

_LOGGER = logging.getLogger(__name__)

# Each poll opens a BLE connection, so keep it rare.
SCAN_INTERVAL = timedelta(minutes=5)
PARALLEL_UPDATES = 1


async def async_setup_entry(
    hass: HomeAssistant,
    entry: MeRGBWConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    async_add_entities([MeRGBWLight(entry.runtime_data, entry.title, entry.data.get(CONF_MODEL))])


class MeRGBWLight(LightEntity):
    _attr_has_entity_name = True
    _attr_name = None
    _attr_supported_color_modes = {ColorMode.RGB}
    _attr_color_mode = ColorMode.RGB

    def __init__(self, device: MeRGBWDevice, title: str, model: str | None) -> None:
        self._device = device
        self._attr_unique_id = device.address
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, device.address)},
            connections={(CONNECTION_BLUETOOTH, device.address)},
            name=title,
            manufacturer="MeRGBW",
            model=model,
        )

    async def async_added_to_hass(self) -> None:
        # First status fetch in the background, never during setup.
        self.async_schedule_update_ha_state(force_refresh=True)

    @property
    def available(self) -> bool:
        return bluetooth.async_address_present(self.hass, self._device.address, connectable=True)

    @property
    def is_on(self) -> bool:
        return self._device.state.is_on

    @property
    def brightness(self) -> int:
        return round(self._device.state.brightness * 255 / 100)

    @property
    def rgb_color(self) -> tuple[int, int, int]:
        return self._device.state.rgb

    async def async_turn_on(self, **kwargs: Any) -> None:
        try:
            if not self._device.state.is_on:
                await self._device.turn_on()
            if (rgb := kwargs.get(ATTR_RGB_COLOR)) is not None:
                await self._device.set_rgb(*rgb)
            if (brightness := kwargs.get(ATTR_BRIGHTNESS)) is not None:
                await self._device.set_brightness(round(brightness * 100 / 255))
        except BLEAK_RETRY_EXCEPTIONS as err:
            raise HomeAssistantError(f"Could not reach {self._device.name}: {err}") from err
        self.async_write_ha_state()

    async def async_turn_off(self, **kwargs: Any) -> None:
        try:
            await self._device.turn_off()
        except BLEAK_RETRY_EXCEPTIONS as err:
            raise HomeAssistantError(f"Could not reach {self._device.name}: {err}") from err
        self.async_write_ha_state()

    async def async_update(self) -> None:
        try:
            await self._device.update()
        except BLEAK_RETRY_EXCEPTIONS as err:
            _LOGGER.debug("Polling %s failed: %s", self._device.name, err)
