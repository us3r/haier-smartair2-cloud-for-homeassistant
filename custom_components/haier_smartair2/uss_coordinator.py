"""Polling and write coordination for an encrypted SmartAir2 LAN entry."""

import asyncio
import logging
from datetime import timedelta

from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed, HomeAssistantError
from homeassistant.helpers.device_registry import CONNECTION_NETWORK_MAC, DeviceInfo, format_mac
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from ._vendor.haismart_hrdp import LocalKeyRotated
from .const import DOMAIN, SCAN_INTERVAL_SECONDS
from .uss_control import async_write_uss_status
from .uss_status import USSStatus, async_read_uss_status

_LOGGER = logging.getLogger(__name__)


class USSCoordinator(DataUpdateCoordinator[USSStatus]):
    """Refresh encrypted status without a cloud session."""

    def __init__(
        self, hass: HomeAssistant, host: str, device_id: str, name: str,
        key: str, version: int | None,
    ) -> None:
        super().__init__(
            hass,
            _LOGGER,
            name=f"Haier USS {name}",
            update_interval=timedelta(seconds=SCAN_INTERVAL_SECONDS),
            always_update=False,
        )
        self.host = host
        self.device_id = device_id
        self.device_name = name
        self._key = key
        self._version = version
        self._session = asyncio.Lock()

    async def _async_update_data(self) -> USSStatus:
        try:
            async with self._session:
                status = await async_read_uss_status(
                    self.host, self.device_id, self._key, self._version
                )
                if status.key_version is not None:
                    self._version = status.key_version
                return status
        except LocalKeyRotated as err:
            # the module announced a newer key version than the one stored: ask the user for it
            raise ConfigEntryAuthFailed(
                translation_domain=DOMAIN, translation_key="uss_key_rotated"
            ) from err
        except (OSError, RuntimeError, ValueError) as err:
            _LOGGER.debug("USS read from %s failed: %r", self.host, err)
            raise UpdateFailed(f"Could not read encrypted SmartAir2 status: {err}") from err

    async def async_apply(self, **changes: int) -> None:
        """Apply one command and update entities from the appliance's confirmed answer."""
        async with self._session:
            if self.data is None or not self.data.supports_control:
                raise HomeAssistantError(translation_domain=DOMAIN, translation_key="uss_no_control")
            try:
                status, confirmed = await async_write_uss_status(
                    self.host, self.device_id, self._key, self._version, changes
                )
            except LocalKeyRotated as err:
                if self.config_entry is not None:
                    self.config_entry.async_start_reauth(self.hass)
                raise HomeAssistantError(
                    translation_domain=DOMAIN, translation_key="uss_key_rotated"
                ) from err
            except (OSError, RuntimeError, ValueError) as err:
                _LOGGER.debug("USS command %s to %s failed: %r", changes, self.host, err)
                raise HomeAssistantError(
                    translation_domain=DOMAIN,
                    translation_key="uss_command_failed",
                    translation_placeholders={"error": str(err)},
                ) from err
            if status.key_version is not None:
                self._version = status.key_version
            self.async_set_updated_data(status)
            if not confirmed:
                _LOGGER.debug("USS command %s to %s not confirmed, state now %s", changes, self.host, status)
                raise HomeAssistantError(
                    translation_domain=DOMAIN, translation_key="uss_not_confirmed"
                )

def uss_device_info(coordinator: USSCoordinator) -> DeviceInfo:
    """Attach USS entities to the same device as the account/plaintext entry.

    The cloud and plaintext paths identify a unit by its 12-hex device id (the module MAC), so
    using that identifier here makes Home Assistant show one device with both config entries
    instead of a second, duplicate device.
    """
    devid = coordinator.device_id
    return DeviceInfo(
        identifiers={(DOMAIN, devid)},
        connections={(CONNECTION_NETWORK_MAC, format_mac(devid))},
        name=coordinator.device_name,
        manufacturer="Haier",
    )
