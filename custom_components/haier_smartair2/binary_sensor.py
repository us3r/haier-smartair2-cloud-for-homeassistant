"""Read-only power state of an encrypted (USS) SmartAir2 LAN entry."""

from __future__ import annotations

from homeassistant.components.binary_sensor import BinarySensorDeviceClass, BinarySensorEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from . import HaierConfigEntry
from .const import DOMAIN
from .uss_coordinator import USSCoordinator, uss_device_info


async def async_setup_entry(
    hass: HomeAssistant, entry: HaierConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    """Set up the USS power sensor (account entries have no binary sensors)."""
    if coordinator := entry.runtime_data.uss:
        async_add_entities([HaierUSSPower(coordinator)])


class HaierUSSPower(CoordinatorEntity[USSCoordinator], BinarySensorEntity):
    """Whether the unit is running, read over the encrypted LAN protocol."""

    _attr_has_entity_name = True
    _attr_translation_key = "uss_power"
    _attr_device_class = BinarySensorDeviceClass.RUNNING

    def __init__(self, coordinator: USSCoordinator) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"{DOMAIN}_uss_{coordinator.device_id}_power"
        self._attr_device_info = uss_device_info(coordinator)

    @property
    def is_on(self) -> bool | None:
        return getattr(self.coordinator.data, "power", None)
