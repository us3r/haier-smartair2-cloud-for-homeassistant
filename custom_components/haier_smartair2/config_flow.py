"""Config flow for Haier SmartAir2."""

from __future__ import annotations

import ipaddress
import logging
import re
from collections.abc import Mapping
from typing import Any

import voluptuous as vol
from aiohttp import ClientError

from homeassistant.config_entries import (
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlow,
    SOURCE_REAUTH,
    SOURCE_RECONFIGURE,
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
    CONF_USS_WAN,
    DEFAULT_REGION,
    DOMAIN,
    REGIONS,
    generate_client_id,
)

from .uss_status import async_preload, async_read_uss_status

_LOGGER = logging.getLogger(__name__)


def _normalize_device_id(value: str) -> str:
    return value.replace(":", "").replace("-", "").strip().upper()


def _password_selector() -> TextSelector:
    return TextSelector(TextSelectorConfig(type=TextSelectorType.PASSWORD))


def _uss_device_fields() -> dict:
    return {
        vol.Required(CONF_USS_NAME, default="Haier SmartAir2 USS"): str,
        vol.Required(CONF_USS_HOST): str,
        vol.Required(CONF_USS_WAN, default="unsure"): SelectSelector(SelectSelectorConfig(
            options=["blocked", "allowed", "unsure"],
            mode=SelectSelectorMode.DROPDOWN,
            translation_key="uss_wan",
        )),
    }


def _uss_key_fields() -> dict:
    return {
        vol.Required(CONF_USS_KEY): _password_selector(),
        vol.Optional(CONF_USS_KEY_VERSION): vol.All(vol.Coerce(int), vol.Range(min=1, max=2**32 - 1)),
    }


class HaierConfigFlow(ConfigFlow, domain=DOMAIN):
    """Handle the user config flow."""

    VERSION = 1

    _uss_cloud: HaierCloudClient | None = None
    _uss_devices: dict[str, str]
    _uss_pending: dict[str, Any] | None = None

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

    async def async_step_uss(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Choose how to supply the local key."""
        return self.async_show_menu(step_id="uss", menu_options=["uss_manual", "uss_account"])

    async def async_step_uss_manual(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        errors = {}
        if user_input is not None:
            try:
                config = self._uss_device_config(user_input, _normalize_device_id(user_input[CONF_USS_DEVICE_ID]))
                key = user_input[CONF_USS_KEY].strip()
                if not re.fullmatch(r"[0-9a-fA-F]{32}", key):
                    raise ValueError
            except ValueError:
                errors["base"] = "invalid_uss"
            else:
                await self.async_set_unique_id(f"uss_{config[CONF_USS_DEVICE_ID]}")
                self._abort_if_unique_id_configured()
                try:
                    return await self._async_finish_uss(config, key, user_input.get(CONF_USS_KEY_VERSION))
                except (OSError, RuntimeError, ValueError):
                    errors["base"] = "cannot_read_uss"
        schema = vol.Schema({
            **_uss_device_fields(),
            vol.Required(CONF_USS_DEVICE_ID): str,
            **_uss_key_fields(),
        })
        return self.async_show_form(step_id="uss_manual", data_schema=schema, errors=errors)

    async def async_step_reauth(self, entry_data: Mapping[str, Any]) -> ConfigFlowResult:
        """Choose how to replace a rotated key."""
        if CONF_USS_HOST not in entry_data:
            return self.async_abort(reason="reauth_not_supported")
        return self.async_show_menu(
            step_id="reauth", menu_options=["reauth_confirm", "uss_account"]
        )

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        entry = self._get_reauth_entry()
        errors = {}
        if user_input is not None:
            key = user_input[CONF_USS_KEY].strip()
            if not re.fullmatch(r"[0-9a-fA-F]{32}", key):
                errors["base"] = "invalid_uss"
            else:
                try:
                    return await self._async_finish_uss(
                        entry.data, key, user_input.get(CONF_USS_KEY_VERSION)
                    )
                except (OSError, RuntimeError, ValueError):
                    errors["base"] = "cannot_read_uss"
        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=vol.Schema(_uss_key_fields()),
            errors=errors,
            description_placeholders={"name": entry.title},
        )

    async def async_step_uss_account(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        errors = {}
        if user_input is not None:
            cloud = HaierCloudClient(
                self.hass, user_input[CONF_USERNAME], user_input[CONF_PASSWORD],
                REGIONS["eu"],
            )
            try:
                devices = await cloud.async_get_devices()
            except CloudAuthError:
                errors["base"] = "invalid_auth"
            except (ClientError, OSError, RuntimeError, ValueError):
                errors["base"] = "cannot_connect"
            else:
                owners_devices = {
                    device_id: str(device.get("name") or device_id)
                    for device in devices
                    if re.fullmatch(
                        r"[0-9A-F]{12}",
                        device_id := _normalize_device_id(str(device.get("id") or "")),
                    )
                }
                if self._existing_uss_entry() is not None:
                    config = self._existing_uss_entry().data
                    device_id = config[CONF_USS_DEVICE_ID]
                    if device_id not in owners_devices:
                        errors["base"] = "uss_device_not_in_account"
                    else:
                        try:
                            key, version = await cloud.async_get_local_key(device_id)
                        except CloudAuthError:
                            errors["base"] = "invalid_auth"
                        except (ClientError, OSError, RuntimeError, ValueError):
                            errors["base"] = "cannot_get_uss_key"
                        else:
                            try:
                                return await self._async_finish_uss(config, key, version)
                            except (OSError, RuntimeError, ValueError):
                                errors["base"] = "cannot_read_uss"
                elif owners_devices:
                    self._uss_cloud = cloud
                    self._uss_devices = owners_devices
                    return await self.async_step_uss_device()
                else:
                    errors["base"] = "uss_no_devices"
        return self.async_show_form(
            step_id="uss_account",
            data_schema=vol.Schema({
                vol.Required(CONF_USERNAME): str,
                vol.Required(CONF_PASSWORD): _password_selector(),
            }),
            errors=errors,
        )

    async def async_step_uss_device(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        if self._uss_cloud is None:
            return await self.async_step_uss_account()
        errors = {}
        if user_input is not None:
            device_id = user_input[CONF_USS_DEVICE_ID]
            try:
                if device_id not in self._uss_devices:
                    raise ValueError
                config = self._uss_device_config(user_input, device_id)
            except ValueError:
                errors["base"] = "invalid_uss"
            else:
                await self.async_set_unique_id(f"uss_{device_id}")
                self._abort_if_unique_id_configured()
                try:
                    key, version = await self._uss_cloud.async_get_local_key(device_id)
                except CloudAuthError:
                    errors["base"] = "invalid_auth"
                except (ClientError, OSError, RuntimeError, ValueError):
                    errors["base"] = "cannot_get_uss_key"
                else:
                    try:
                        result = await self._async_finish_uss(config, key, version)
                    except (OSError, RuntimeError, ValueError):
                        errors["base"] = "cannot_read_uss"
                    else:
                        self._uss_cloud = None
                        return result
        return self.async_show_form(
            step_id="uss_device",
            data_schema=vol.Schema({
                **_uss_device_fields(),
                vol.Required(CONF_USS_DEVICE_ID): SelectSelector(SelectSelectorConfig(
                    options=[
                        {"value": device_id, "label": f"{name} ({device_id})"}
                        for device_id, name in self._uss_devices.items()
                    ],
                    mode=SelectSelectorMode.DROPDOWN,
                )),
            }),
            errors=errors,
        )

    @staticmethod
    def _uss_device_config(user_input: Mapping[str, Any], device_id: str) -> dict[str, Any]:
        if not re.fullmatch(r"[0-9A-F]{12}", device_id):
            raise ValueError
        return {
            CONF_USS_NAME: user_input[CONF_USS_NAME],
            CONF_USS_HOST: str(ipaddress.ip_address(user_input[CONF_USS_HOST].strip())),
            CONF_USS_DEVICE_ID: device_id,
            CONF_USS_WAN: user_input[CONF_USS_WAN],
        }

    async def _async_finish_uss(
        self, config: Mapping[str, Any], key: str, version: int | None
    ) -> ConfigFlowResult:
        await async_preload(self.hass)
        status = await async_read_uss_status(
            config[CONF_USS_HOST], config[CONF_USS_DEVICE_ID], key, version
        )
        key_data = {CONF_USS_KEY: key, CONF_USS_KEY_VERSION: status.key_version}
        if self.source == SOURCE_REAUTH:
            return self.async_update_reload_and_abort(self._get_reauth_entry(), data_updates=key_data)
        if self.source == SOURCE_RECONFIGURE:
            return self.async_update_reload_and_abort(
                self._get_reconfigure_entry(),
                data_updates={CONF_USS_HOST: config[CONF_USS_HOST], **key_data},
            )
        # the Internet-access answer only selects the guidance text; it is not stored
        self._uss_pending = {
            **{k: v for k, v in config.items() if k != CONF_USS_WAN}, **key_data
        }
        return await self._async_uss_guidance(config.get(CONF_USS_WAN, "unsure"))

    def _existing_uss_entry(self) -> ConfigEntry | None:
        """The entry being repaired (new key) or reconfigured, if any."""
        if self.source == SOURCE_REAUTH:
            return self._get_reauth_entry()
        if self.source == SOURCE_RECONFIGURE:
            return self._get_reconfigure_entry()
        return None

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Change the module address or key of an encrypted-LAN entry."""
        if CONF_USS_HOST not in self._get_reconfigure_entry().data:
            return self.async_abort(reason="reconfigure_not_supported")
        return self.async_show_menu(
            step_id="reconfigure", menu_options=["reconfigure_manual", "uss_account"]
        )

    async def async_step_reconfigure_manual(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """New IP address and/or key; an empty key keeps the stored one."""
        entry = self._get_reconfigure_entry()
        errors = {}
        if user_input is not None:
            key = (user_input.get(CONF_USS_KEY) or "").strip() or entry.data[CONF_USS_KEY]
            version = user_input.get(CONF_USS_KEY_VERSION)
            if version is None and key == entry.data[CONF_USS_KEY]:
                version = entry.data.get(CONF_USS_KEY_VERSION)
            try:
                host = str(ipaddress.ip_address(user_input[CONF_USS_HOST].strip()))
                if not re.fullmatch(r"[0-9a-fA-F]{32}", key):
                    raise ValueError
            except ValueError:
                errors["base"] = "invalid_uss"
            else:
                try:
                    return await self._async_finish_uss(
                        {**entry.data, CONF_USS_HOST: host}, key, version
                    )
                except (OSError, RuntimeError, ValueError):
                    errors["base"] = "cannot_read_uss"
        return self.async_show_form(
            step_id="reconfigure_manual",
            data_schema=vol.Schema({
                vol.Required(CONF_USS_HOST, default=entry.data[CONF_USS_HOST]): str,
                vol.Optional(CONF_USS_KEY): _password_selector(),
                vol.Optional(CONF_USS_KEY_VERSION): vol.All(
                    vol.Coerce(int), vol.Range(min=1, max=2**32 - 1)
                ),
            }),
            errors=errors,
            description_placeholders={"name": entry.title},
        )

    async def _async_uss_guidance(
        self, access: str, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        if self._uss_pending is None:
            return await self.async_step_uss()
        if user_input is None:
            return self.async_show_form(step_id=f"uss_wan_{access}", data_schema=vol.Schema({}))
        data = self._uss_pending
        self._uss_pending = None
        return self.async_create_entry(title=data[CONF_USS_NAME], data=data)

    async def async_step_uss_wan_blocked(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        return await self._async_uss_guidance("blocked", user_input)

    async def async_step_uss_wan_allowed(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        return await self._async_uss_guidance("allowed", user_input)

    async def async_step_uss_wan_unsure(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        return await self._async_uss_guidance("unsure", user_input)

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
