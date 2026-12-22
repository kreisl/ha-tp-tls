"""Read-only entities for the PVT heat pump 5."""

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import (
    EntityCategory,
    UnitOfEnergy,
    UnitOfFrequency,
    UnitOfPower,
    UnitOfTemperature,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from . import TSCoordinator
from .const import CONF_HOSTNAME, DOMAIN
from .protocol import COP_PERIODS

SENSORS = (
    SensorEntityDescription(
        key="compressor_starts", translation_key="compressor_starts",
        icon="mdi:counter", state_class=SensorStateClass.TOTAL_INCREASING,
    ),
    SensorEntityDescription(
        key="daily_cycles", translation_key="daily_cycles",
        icon="mdi:counter", state_class=SensorStateClass.TOTAL_INCREASING,
    ),
    *(
        SensorEntityDescription(
            key=key, translation_key=key, entity_category=EntityCategory.DIAGNOSTIC,
            native_unit_of_measurement=unit,
        )
        for key, unit in (
            ("missed_readings", None),
            ("estimated_duration", "s"),
            ("data_coverage", "%"),
        )
    ),
    *(
        SensorEntityDescription(
            key=key, translation_key=key,
            device_class=SensorDeviceClass.ENERGY,
            native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
            state_class=SensorStateClass.TOTAL_INCREASING,
            suggested_display_precision=3,
        )
        for key in (
            "electric_energy",
            "electric_energy_dhw",
            "electric_energy_heating",
            "electric_energy_combined",
            "thermal_energy_dhw",
            "thermal_energy_heating",
            "thermal_energy_combined",
        )
    ),
    SensorEntityDescription(key="heat_pump_state", translation_key="heat_pump_state", icon="mdi:heat-pump"),
    SensorEntityDescription(
        key="dhw_tank_temperature", translation_key="dhw_tank_temperature",
        device_class=SensorDeviceClass.TEMPERATURE,
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
        state_class=SensorStateClass.MEASUREMENT,
    ),
    SensorEntityDescription(
        key="heating_supply_temperature", translation_key="heating_supply_temperature",
        device_class=SensorDeviceClass.TEMPERATURE,
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
        state_class=SensorStateClass.MEASUREMENT,
    ),
    SensorEntityDescription(
        key="outdoor_temperature", translation_key="outdoor_temperature",
        device_class=SensorDeviceClass.TEMPERATURE,
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
        state_class=SensorStateClass.MEASUREMENT,
    ),
    SensorEntityDescription(
        key="compressor_frequency", translation_key="compressor_frequency",
        device_class=SensorDeviceClass.FREQUENCY,
        native_unit_of_measurement=UnitOfFrequency.HERTZ,
        state_class=SensorStateClass.MEASUREMENT,
    ),
    SensorEntityDescription(
        key="electric_power", translation_key="electric_power",
        device_class=SensorDeviceClass.POWER,
        native_unit_of_measurement=UnitOfPower.WATT,
        state_class=SensorStateClass.MEASUREMENT,
    ),
    SensorEntityDescription(
        key="thermal_power", translation_key="thermal_power",
        device_class=SensorDeviceClass.POWER,
        native_unit_of_measurement=UnitOfPower.WATT,
        state_class=SensorStateClass.MEASUREMENT,
    ),
    *(
        SensorEntityDescription(
            key=f"{period}_cop{suffix}", translation_key=f"{period}_cop{suffix}",
            state_class=SensorStateClass.MEASUREMENT,
            icon="mdi:chart-line",
        )
        for period in ("estimated", "instantaneous", *COP_PERIODS)
        for suffix in ("_dhw", "_heating", "")
    ),
)


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback) -> None:
    """Expose the values supplied by the coordinator."""
    coordinator: TSCoordinator = hass.data[DOMAIN][entry.entry_id]
    async_add_entities(TSSensor(coordinator, entry, description) for description in SENSORS)


class TSSensor(CoordinatorEntity[TSCoordinator], SensorEntity):
    """One measured or calculated heat pump value."""

    _attr_has_entity_name = True

    def __init__(self, coordinator: TSCoordinator, entry: ConfigEntry, description: SensorEntityDescription) -> None:
        super().__init__(coordinator)
        self.entity_description = description
        hostname = entry.data[CONF_HOSTNAME]
        self._attr_unique_id = f"{hostname}_{description.key}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, hostname)},
            name="PVT heat pump 5",
            manufacturer="Triple Solar",
            model="PVT heat pump 5",
        )

    @property
    def available(self) -> bool:
        """A missing optional register is unavailable while other values work."""
        return super().available and self.coordinator.data.get(self.entity_description.key) is not None

    @property
    # Home Assistant caches the base property; coordinator readings must stay dynamic.
    def native_value(self) -> int | float | str | None:
        return self.coordinator.data.get(self.entity_description.key)
