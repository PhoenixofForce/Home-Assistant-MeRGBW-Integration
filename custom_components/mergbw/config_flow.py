"""Config flow for MeRGBW lights."""

from __future__ import annotations

from typing import Any

import voluptuous as vol

from homeassistant.components.bluetooth import (
    BluetoothServiceInfoBleak,
    async_discovered_service_info,
)
from homeassistant.config_entries import (
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlow,
)
from homeassistant.const import CONF_ADDRESS, CONF_NAME
from homeassistant.core import callback
from homeassistant.helpers.selector import (
    NumberSelector,
    NumberSelectorConfig,
    NumberSelectorMode,
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
)

from . import get_idle_timeout, get_profile
from .const import CONF_IDLE_TIMEOUT, CONF_MODEL, CONF_PROFILE, DOMAIN, SERVICE_UUID
from .protocol import (
    PROFILE_RGB,
    PROFILES,
    model_from_manufacturer_data,
    profile_for_model,
)

PROFILE_SELECTOR = SelectSelector(
    SelectSelectorConfig(
        options=list(PROFILES),
        mode=SelectSelectorMode.LIST,
        translation_key="profile",
    )
)


def _is_mergbw(info: BluetoothServiceInfoBleak) -> bool:
    return SERVICE_UUID in info.service_uuids


def _model(info: BluetoothServiceInfoBleak) -> str | None:
    return model_from_manufacturer_data(info.manufacturer_data)


def _default_name(info: BluetoothServiceInfoBleak) -> str:
    return f"{info.name or 'MeRGBW'} {info.address[-5:].replace(':', '')}"


class MeRGBWConfigFlow(ConfigFlow, domain=DOMAIN):
    VERSION = 1

    def __init__(self) -> None:
        self._info: BluetoothServiceInfoBleak | None = None
        self._discovered: dict[str, BluetoothServiceInfoBleak] = {}

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlow:
        return MeRGBWOptionsFlow()

    # ---------------------------------------------------- automatic discovery

    async def async_step_bluetooth(self, discovery_info: BluetoothServiceInfoBleak) -> ConfigFlowResult:
        await self.async_set_unique_id(discovery_info.address)
        self._abort_if_unique_id_configured()
        self._info = discovery_info
        self.context["title_placeholders"] = {"name": _default_name(discovery_info)}
        return await self.async_step_configure()

    # ------------------------------------------------------ manual selection

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if user_input is not None:
            address = user_input[CONF_ADDRESS]
            await self.async_set_unique_id(address, raise_on_progress=False)
            self._abort_if_unique_id_configured()
            self._info = self._discovered[address]
            return await self.async_step_configure()

        # MeRGBW devices first, then every other connectable BLE device
        # (fallback in case a device advertises differently).
        configured = self._async_current_ids(include_ignore=False)
        infos = [
            info
            for info in async_discovered_service_info(self.hass, connectable=True)
            if info.address not in configured
        ]
        infos.sort(key=lambda i: (not _is_mergbw(i), -(i.rssi or -127)))
        options: dict[str, str] = {}
        for info in infos:
            self._discovered[info.address] = info
            name = info.name or "?"
            if _is_mergbw(info):
                model = _model(info)
                label = f"💡 {name}{f' [{model}]' if model else ''}"
            else:
                label = name
            options[info.address] = f"{label} ({info.address}, {info.rssi} dBm)"
        if not options:
            return self.async_abort(reason="no_devices_found")

        return self.async_show_form(
            step_id="user",
            data_schema=vol.Schema({vol.Required(CONF_ADDRESS): vol.In(options)}),
        )

    # ------------------------------------------------- name + profile choice

    async def async_step_configure(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        assert self._info is not None
        info = self._info
        model = _model(info)

        if user_input is not None:
            return self.async_create_entry(
                title=user_input[CONF_NAME],
                data={
                    CONF_ADDRESS: info.address,
                    CONF_MODEL: model,
                    CONF_PROFILE: user_input[CONF_PROFILE],
                },
            )

        known_profile = profile_for_model(model)
        return self.async_show_form(
            step_id="configure",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_NAME, default=_default_name(info)): str,
                    vol.Required(CONF_PROFILE, default=known_profile or PROFILE_RGB): PROFILE_SELECTOR,
                }
            ),
            description_placeholders={
                "address": info.address,
                "model": model or "?",
                "detected": "✅" if known_profile else "❓",
            },
        )


class MeRGBWOptionsFlow(OptionsFlow):
    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if user_input is not None:
            return self.async_create_entry(data=user_input)
        return self.async_show_form(
            step_id="init",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_PROFILE, default=get_profile(self.config_entry)): PROFILE_SELECTOR,
                    vol.Required(
                        CONF_IDLE_TIMEOUT, default=get_idle_timeout(self.config_entry)
                    ): NumberSelector(
                        NumberSelectorConfig(
                            min=0,
                            max=3600,
                            step=1,
                            mode=NumberSelectorMode.BOX,
                            unit_of_measurement="s",
                        )
                    ),
                }
            ),
        )
