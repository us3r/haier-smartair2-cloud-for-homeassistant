"""Sensor platform: room temperature per device."""

from __future__ import annotations

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorStateClass,
)
from homeassistant.const import UnitOfTemperature
from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from . import HaierConfigEntry
from .const import DOMAIN
from .coordinator import HaierCoordinator
from .uss_coordinator import USSCoordinator, uss_device_info

USS_SENSORS = (
    ("current_temp", "uss_room_temperature"),
    ("target_temp", "uss_target_temperature"),
)


async def async_setup_entry(
    hass: HomeAssistant, entry: HaierConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    """Set up temperature sensors."""
    if coordinator := entry.runtime_data.uss:
        async_add_entities(
            HaierUSSSensor(coordinator, field, translation_key)
            for field, translation_key in USS_SENSORS
        )
        return
    async_add_entities(
        HaierRoomTemp(coord) for coord in entry.runtime_data.coordinators
    )


class HaierRoomTemp(CoordinatorEntity[HaierCoordinator], SensorEntity):
    """Room temperature reported by the AC."""

    _attr_has_entity_name = True
    _attr_translation_key = "room_temperature"
    _attr_device_class = SensorDeviceClass.TEMPERATURE
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_native_unit_of_measurement = UnitOfTemperature.CELSIUS

    def __init__(self, coordinator: HaierCoordinator) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"{DOMAIN}_{coordinator.devid}_room_temp"
        self._attr_device_info = DeviceInfo(identifiers={(DOMAIN, coordinator.devid)})

    @property
    def native_value(self) -> float | None:
        return getattr(self.coordinator.data, "current_temp", None)

    @property
    def available(self) -> bool:
        return (
            super().available
            and self.coordinator.data is not None
            and getattr(self.coordinator.data, "current_temp", None) is not None
        )


class HaierUSSSensor(CoordinatorEntity[USSCoordinator], SensorEntity):
    """Report one read-only encrypted LAN status value."""

    _attr_has_entity_name = True

    def __init__(self, coordinator: USSCoordinator, field: str, translation_key: str) -> None:
        super().__init__(coordinator)
        self._field = field
        self._attr_translation_key = translation_key
        self._attr_unique_id = f"{DOMAIN}_uss_{coordinator.device_id}_{field}"
        self._attr_device_info = uss_device_info(coordinator)
        self._attr_device_class = SensorDeviceClass.TEMPERATURE
        self._attr_native_unit_of_measurement = UnitOfTemperature.CELSIUS
        if field == "current_temp":
            self._attr_state_class = SensorStateClass.MEASUREMENT

    @property
    def native_value(self) -> float | None:
        return getattr(self.coordinator.data, self._field, None)
