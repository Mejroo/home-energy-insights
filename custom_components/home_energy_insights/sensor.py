"""Senzory modulu Topení plynem: doba chodu kotle, spotřeba plynu a náklady dnes a tento měsíc."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity, SensorStateClass
from homeassistant.const import UnitOfEnergy, UnitOfTime
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.util import dt as dt_util

from . import HomeEnergyConfigEntry
from .const import CONF_PRICE, DOMAIN
from .tracker import PERIODS, GasHeatingTracker


async def async_setup_entry(
    hass: HomeAssistant, entry: HomeEnergyConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback
) -> None:
    tracker = entry.runtime_data
    entities: list[SensorEntity] = [RunHoursSensor(entry, tracker), GasEnergySensor(entry, tracker)]
    if (price := entry.options.get(CONF_PRICE)) is not None:
        entities += [CostSensor(entry, tracker, price, period) for period in PERIODS]
    else:
        # Bez ceny se náklady nepočítají; entity z dřívějška se odeberou, aby nezůstaly nedostupné.
        registry = er.async_get(hass)
        for period in PERIODS:
            if entity_id := registry.async_get_entity_id("sensor", DOMAIN, f"{entry.entry_id}_cost_{period}"):
                registry.async_remove(entity_id)
    async_add_entities(entities)


class HeatingEntity(SensorEntity):
    _attr_has_entity_name = True
    _attr_should_poll = False

    def __init__(self, entry: HomeEnergyConfigEntry, tracker: GasHeatingTracker, key: str) -> None:
        self._tracker = tracker
        self._attr_translation_key = key
        self._attr_unique_id = f"{entry.entry_id}_{key}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, entry.entry_id)},
            name=entry.title,
            entry_type=DeviceEntryType.SERVICE,
            translation_key="gas_heating",
        )

    async def async_added_to_hass(self) -> None:
        self.async_on_remove(self._tracker.add_listener(self.async_write_ha_state))


class RunHoursSensor(HeatingEntity):
    """Doba chodu kotle, kterou integrace sama napočítala ze vstupní entity."""

    _attr_icon = "mdi:timer-outline"
    _attr_device_class = SensorDeviceClass.DURATION
    _attr_state_class = SensorStateClass.TOTAL_INCREASING
    _attr_native_unit_of_measurement = UnitOfTime.HOURS
    _attr_suggested_display_precision = 2

    def __init__(self, entry: HomeEnergyConfigEntry, tracker: GasHeatingTracker) -> None:
        super().__init__(entry, tracker, "run_hours")

    @property
    def native_value(self) -> float:
        return round(self._tracker.run_hours, 4)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return {"source_entity": self._tracker.source}


class GasEnergySensor(HeatingEntity):
    """Plyn na topení v kWh – hodí se do Energetického panelu HA jako spotřeba plynu.

    Dokud není známá spotřeba kotle (m³/h z kalibrace nebo ručně), je nedostupný.
    """

    _attr_icon = "mdi:fire"
    _attr_device_class = SensorDeviceClass.ENERGY
    _attr_state_class = SensorStateClass.TOTAL_INCREASING
    _attr_native_unit_of_measurement = UnitOfEnergy.KILO_WATT_HOUR
    _attr_suggested_display_precision = 2

    def __init__(self, entry: HomeEnergyConfigEntry, tracker: GasHeatingTracker) -> None:
        super().__init__(entry, tracker, "gas_energy")

    @property
    def available(self) -> bool:
        return self._tracker.rate is not None

    @property
    def native_value(self) -> float:
        return round(self._tracker.gas_kwh, 3)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        tracker = self._tracker
        return {
            "m3": round(tracker.gas_kwh / tracker.kwh_per_m3, 3),
            "m3_per_hour": tracker.rate,
            "kwh_per_m3": tracker.kwh_per_m3,
        }


class CostSensor(HeatingEntity):
    """Náklady na topení za dnešek nebo za tento měsíc podle ceny za kWh z nastavení."""

    _attr_icon = "mdi:cash"
    _attr_device_class = SensorDeviceClass.MONETARY
    _attr_state_class = SensorStateClass.TOTAL
    _attr_suggested_display_precision = 2

    def __init__(self, entry: HomeEnergyConfigEntry, tracker: GasHeatingTracker, price: float, period: str) -> None:
        super().__init__(entry, tracker, f"cost_{period}")
        self._price = price
        self._period = period

    async def async_added_to_hass(self) -> None:
        self._attr_native_unit_of_measurement = self.hass.config.currency
        await super().async_added_to_hass()

    @property
    def available(self) -> bool:
        return self._tracker.rate is not None and self._tracker.period_kwh(self._period) is not None

    @property
    def native_value(self) -> float | None:
        kwh = self._tracker.period_kwh(self._period)
        return None if kwh is None else round(kwh * self._price, 2)

    @property
    def last_reset(self) -> datetime:
        start = dt_util.start_of_local_day()
        return start if self._period == "today" else start.replace(day=1)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        kwh = self._tracker.period_kwh(self._period)
        return {"kwh": None if kwh is None else round(kwh, 3), "price_per_kwh": self._price}
