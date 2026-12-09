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
from homeassistant.helpers.event import async_track_time_interval

from . import MeRGBWConfigEntry
from .const import CONF_MODEL, DOMAIN, STATUS_POLL_CONNECTED_SECONDS, STATUS_POLL_MINUTES
from .device import MeRGBWDevice

_LOGGER = logging.getLogger(__name__)

PARALLEL_UPDATES = 0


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
    # We poll ourselves: HA's built-in polling would also refresh after every
    # command, doubling BLE traffic while e.g. dragging the color wheel.
    _attr_should_poll = False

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
        # Status changes reported by the device (poll replies or pushes).
        self.async_on_remove(self._device.add_listener(self.async_write_ha_state))
        # With an open connection a status query is cheap, so poll often to
        # catch changes made with the button/remote. Otherwise poll rarely,
        # because every poll has to open a connection.
        interval = (
            timedelta(seconds=STATUS_POLL_CONNECTED_SECONDS)
            if self._device.keeps_connection
            else timedelta(minutes=STATUS_POLL_MINUTES)
        )
        self.async_on_remove(async_track_time_interval(self.hass, self._async_poll, interval))
        # Connect + first status fetch in the background, never during setup.
        # With a kept connection the reconnect loop fetches the status itself.
        self._device.start_keepalive()
        if not self._device.keeps_connection:
            self.hass.async_create_background_task(self._async_poll(), f"mergbw poll {self._device.address}")

    async def _async_poll(self, _now=None) -> None:
        try:
            await self._device.poll()
        except BLEAK_RETRY_EXCEPTIONS as err:
            _LOGGER.debug("Polling %s failed: %s", self._device.name, err)
        self.async_write_ha_state()

    @property
    def available(self) -> bool:
        # A connected device stops advertising, so "present" alone would mark
        # it unavailable while we hold the connection.
        return self._device.is_connected or (
            self._device.present
            and bluetooth.async_address_present(self.hass, self._device.address, connectable=True)
        )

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
            raise self._unreachable(err) from err
        finally:
            self.async_write_ha_state()

    async def async_turn_off(self, **kwargs: Any) -> None:
        try:
            await self._device.turn_off()
        except BLEAK_RETRY_EXCEPTIONS as err:
            raise self._unreachable(err) from err
        finally:
            self.async_write_ha_state()

    def _unreachable(self, err: Exception) -> HomeAssistantError:
        return HomeAssistantError(
            translation_domain=DOMAIN,
            translation_key="unreachable",
            translation_placeholders={"name": self._device.name, "error": str(err)},
        )
