"""Config flow for Haier SmartAir2."""

from __future__ import annotations

import ipaddress
import logging
import re
from collections.abc import Mapping
from typing import Any

import voluptuous as vol

from homeassistant.config_entries import (
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlow,
)
from homeassistant.core import callback
from homeassistant.helpers.selector import (
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)

from .cloud import CloudAuthError, HaierCloudClient
from .const import (
    CONF_CLIENT_ID,
    CONF_LOCAL_IPS,
    CONF_PASSWORD,
    CONF_REGION,
    CONF_USERNAME,
    CONF_USS_DEVICE_ID,
    CONF_USS_HOST,
    CONF_USS_KEY,
    CONF_USS_KEY_VERSION,
    CONF_USS_NAME,
    DEFAULT_REGION,
    DOMAIN,
    REGIONS,
    generate_client_id,
)

from .uss_status import async_preload, async_read_uss_status

_LOGGER = logging.getLogger(__name__)


class HaierConfigFlow(ConfigFlow, domain=DOMAIN):
    """Handle the user config flow."""

    VERSION = 1

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlow:
        return HaierOptionsFlow()

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        if user_input is None:
            return self.async_show_menu(step_id="user", menu_options=["account", "uss"])
        return await self.async_step_account(user_input)

    async def async_step_uss(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        errors = {}
        if user_input is not None:
            try:
                host = str(ipaddress.ip_address(user_input[CONF_USS_HOST].strip()))
                device_id = (
                    user_input[CONF_USS_DEVICE_ID].replace(":", "").replace("-", "").strip().upper()
                )
                key = user_input[CONF_USS_KEY].strip()
                if not (
                    re.fullmatch(r"[0-9A-F]{12}", device_id)
                    and re.fullmatch(r"[0-9a-fA-F]{32}", key)
                ):
                    raise ValueError
            except ValueError:
                errors["base"] = "invalid_uss"
            else:
                await self.async_set_unique_id(f"uss_{device_id}")
                self._abort_if_unique_id_configured()
                try:
                    await async_preload(self.hass)
                    status = await async_read_uss_status(
                        host, device_id, key, user_input.get(CONF_USS_KEY_VERSION)
                    )
                except (OSError, RuntimeError, ValueError):
                    errors["base"] = "cannot_read_uss"
                else:
                    return self.async_create_entry(
                        title=user_input[CONF_USS_NAME],
                        data={
                            **user_input, CONF_USS_HOST: host,
                            CONF_USS_DEVICE_ID: device_id, CONF_USS_KEY: key,
                            CONF_USS_KEY_VERSION: status.key_version,
                        },
                    )
        schema = vol.Schema({
            vol.Required(CONF_USS_NAME, default="Haier SmartAir2 USS"): str,
            vol.Required(CONF_USS_HOST): str,
            vol.Required(CONF_USS_DEVICE_ID): str,
            vol.Required(CONF_USS_KEY): TextSelector(TextSelectorConfig(type=TextSelectorType.PASSWORD)),
            vol.Optional(CONF_USS_KEY_VERSION): vol.All(vol.Coerce(int), vol.Range(min=1, max=2**32 - 1)),
        })
        return self.async_show_form(step_id="uss", data_schema=schema, errors=errors)

    async def async_step_reauth(
        self, entry_data: Mapping[str, Any]
    ) -> ConfigFlowResult:
        """Start reauth; only encrypted-LAN entries have a key that can go stale."""
        if CONF_USS_HOST not in entry_data:
            return self.async_abort(reason="reauth_not_supported")
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask for the new local key (and its version) and verify it with a status read."""
        entry = self._get_reauth_entry()
        errors: dict[str, str] = {}
        if user_input is not None:
            key = user_input[CONF_USS_KEY].strip()
            version = user_input.get(CONF_USS_KEY_VERSION)
            if not re.fullmatch(r"[0-9a-fA-F]{32}", key):
                errors["base"] = "invalid_uss"
            else:
                try:
                    await async_preload(self.hass)
                    status = await async_read_uss_status(
                        entry.data[CONF_USS_HOST], entry.data[CONF_USS_DEVICE_ID], key, version
                    )
                except (OSError, RuntimeError, ValueError):
                    errors["base"] = "cannot_read_uss"
                else:
                    return self.async_update_reload_and_abort(
                        entry,
                        data_updates={
                            CONF_USS_KEY: key, CONF_USS_KEY_VERSION: status.key_version,
                        },
                    )
        schema = vol.Schema({
            vol.Required(CONF_USS_KEY): TextSelector(TextSelectorConfig(type=TextSelectorType.PASSWORD)),
            vol.Optional(CONF_USS_KEY_VERSION): vol.All(vol.Coerce(int), vol.Range(min=1, max=2**32 - 1)),
        })
        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=schema,
            errors=errors,
            description_placeholders={"name": entry.title},
        )

    async def async_step_account(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            region = user_input.get(CONF_REGION, DEFAULT_REGION)
            gateway = REGIONS.get(region, REGIONS[DEFAULT_REGION])
            cloud = HaierCloudClient(
                self.hass, user_input[CONF_USERNAME], user_input[CONF_PASSWORD], gateway
            )
            try:
                await cloud.async_login()
            except CloudAuthError:
                errors["base"] = "invalid_auth"
            except Exception:  # noqa: BLE001
                _LOGGER.exception("Haier config validation failed")
                errors["base"] = "cannot_connect"
            else:
                await self.async_set_unique_id(user_input[CONF_USERNAME].lower())
                self._abort_if_unique_id_configured()
                # per-installation gateway client id (never the app's / another user's)
                data = {**user_input, CONF_CLIENT_ID: generate_client_id()}
                return self.async_create_entry(
                    title=f"Haier ({user_input[CONF_USERNAME]})", data=data
                )

        schema = vol.Schema(
            {
                vol.Required(CONF_USERNAME): str,
                vol.Required(CONF_PASSWORD): str,
                vol.Required(CONF_REGION, default=DEFAULT_REGION): SelectSelector(
                    SelectSelectorConfig(
                        options=list(REGIONS.keys()),
                        mode=SelectSelectorMode.DROPDOWN,
                        translation_key="region",
                    )
                ),
                vol.Optional(CONF_LOCAL_IPS, default=""): str,
            }
        )
        return self.async_show_form(step_id="account", data_schema=schema, errors=errors)


class HaierOptionsFlow(OptionsFlow):
    """Let the user change region / local-device mapping without re-adding."""

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        if CONF_USS_HOST in self.config_entry.data:
            return self.async_abort(reason="uss_no_options")
        if user_input is not None:
            return self.async_create_entry(title="", data=user_input)

        current = {**self.config_entry.data, **self.config_entry.options}
        schema = vol.Schema(
            {
                vol.Required(
                    CONF_REGION, default=current.get(CONF_REGION, DEFAULT_REGION)
                ): SelectSelector(
                    SelectSelectorConfig(
                        options=list(REGIONS.keys()),
                        mode=SelectSelectorMode.DROPDOWN,
                        translation_key="region",
                    )
                ),
                vol.Optional(
                    CONF_LOCAL_IPS, default=current.get(CONF_LOCAL_IPS, "")
                ): str,
            }
        )
        return self.async_show_form(step_id="init", data_schema=schema)
