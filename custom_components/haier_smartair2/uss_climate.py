"""Home Assistant climate entity for compact12 SmartAir2 modules."""

from homeassistant.components.climate import (
    SWING_OFF,
    SWING_ON,
    ClimateEntity,
    ClimateEntityFeature,
    HVACMode,
)
from homeassistant.const import ATTR_TEMPERATURE, UnitOfTemperature
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN, MAX_TEMP, MIN_TEMP, TEMP_STEP
from .uss_control import FAN_CODES, MODE_CODES
from .uss_coordinator import USSCoordinator, uss_device_info

_HVAC_MODES = {HVACMode(mode): code for mode, code in MODE_CODES.items()}
_HVAC_BY_CODE = {code: mode for mode, code in _HVAC_MODES.items()}
_FAN_BY_CODE = {code: mode for mode, code in FAN_CODES.items()}


class HaierUSSClimate(CoordinatorEntity[USSCoordinator], ClimateEntity):
    """Offer climate controls for the validated SmartAir2 layout."""

    _attr_has_entity_name = True
    # "LAN": tells it apart from the cloud climate entity of the same unit (shared device)
    _attr_translation_key = "uss_climate"
    _attr_native_temperature_unit = UnitOfTemperature.CELSIUS
    _attr_target_temperature_step = TEMP_STEP
    _attr_min_temp = MIN_TEMP
    _attr_max_temp = MAX_TEMP
    _attr_hvac_modes = [HVACMode.OFF, *_HVAC_MODES]
    _attr_fan_modes = ["auto", "low", "medium", "high"]
    _attr_swing_modes = [SWING_OFF, SWING_ON]
    _attr_supported_features = (
        ClimateEntityFeature.TARGET_TEMPERATURE
        | ClimateEntityFeature.TURN_ON
        | ClimateEntityFeature.TURN_OFF
        | ClimateEntityFeature.FAN_MODE
        | ClimateEntityFeature.SWING_MODE
    )

    def __init__(self, coordinator: USSCoordinator) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"{DOMAIN}_uss_{coordinator.device_id}"
        self._attr_device_info = uss_device_info(coordinator)

    @property
    def available(self) -> bool:
        return super().available and self.coordinator.data.supports_control

    @property
    def native_current_temperature(self) -> float | None:
        return self.coordinator.data.current_temp

    @property
    def native_target_temperature(self) -> float | None:
        return self.coordinator.data.target_temp

    @property
    def hvac_mode(self) -> HVACMode | None:
        state = self.coordinator.data
        if state.power is False:
            return HVACMode.OFF
        if state.power is True:
            return _HVAC_BY_CODE.get(state.mode_code)
        return None

    @property
    def fan_mode(self) -> str | None:
        return _FAN_BY_CODE.get(self.coordinator.data.fan_code)

    @property
    def swing_mode(self) -> str | None:
        swing = self.coordinator.data.swing_vertical
        if swing is not None:
            return SWING_ON if swing else SWING_OFF
        return None

    async def async_turn_on(self) -> None:
        await self.coordinator.async_apply(onOffStatus=1)

    async def async_turn_off(self) -> None:
        await self.coordinator.async_apply(onOffStatus=0)

    async def async_set_hvac_mode(self, hvac_mode: HVACMode) -> None:
        if hvac_mode == HVACMode.OFF:
            await self.async_turn_off()
        else:
            await self.coordinator.async_apply(onOffStatus=1, operationMode=_HVAC_MODES[hvac_mode])

    async def async_set_temperature(self, **kwargs) -> None:
        changes = {}
        if (temp := kwargs.get(ATTR_TEMPERATURE)) is not None:
            if not MIN_TEMP <= temp <= MAX_TEMP:
                raise HomeAssistantError(
                    translation_domain=DOMAIN,
                    translation_key="uss_temperature_range",
                    translation_placeholders={"min": str(int(MIN_TEMP)), "max": str(int(MAX_TEMP))},
                )
            changes["targetTemperature"] = round(temp) - MIN_TEMP
        if (mode := kwargs.get("hvac_mode")) is not None:
            changes["onOffStatus"] = int(mode != HVACMode.OFF)
            if mode != HVACMode.OFF:
                changes["operationMode"] = _HVAC_MODES[mode]
        if changes:
            await self.coordinator.async_apply(**changes)

    async def async_set_fan_mode(self, fan_mode: str) -> None:
        await self.coordinator.async_apply(windSpeed=FAN_CODES[fan_mode])

    async def async_set_swing_mode(self, swing_mode: str) -> None:
        await self.coordinator.async_apply(windDirectionVertical=int(swing_mode == SWING_ON))
