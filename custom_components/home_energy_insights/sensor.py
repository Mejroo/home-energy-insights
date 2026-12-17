"""Senzory: Topení plynem (doba chodu kotle, spotřeba plynu) a Měřič s odhadem (stav); náklady dnes a tento měsíc."""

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
from .const import CONF_KIND, CONF_PRICE, CONF_UNIT_PRICE, DOMAIN, METER_KINDS
from .meter import MeterTracker
from .tracker import PERIODS, GasHeatingTracker


async def async_setup_entry(
    hass: HomeAssistant, entry: HomeEnergyConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback
) -> None:
    tracker = entry.runtime_data
    entities: list[SensorEntity]
    if isinstance(tracker, MeterTracker):
        entities = [MeterStateSensor(entry, tracker, entry.data[CONF_KIND])]
        price = entry.options.get(CONF_UNIT_PRICE)
    else:
        entities = [RunHoursSensor(entry, tracker), GasEnergySensor(entry, tracker)]
        price = entry.options.get(CONF_PRICE)
    if price is not None:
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

    def __init__(self, entry: HomeEnergyConfigEntry, tracker: Any, key: str) -> None:
        self._tracker = tracker
        self._attr_translation_key = key
        self._attr_unique_id = f"{entry.entry_id}_{key}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, entry.entry_id)},
            name=entry.title,
            entry_type=DeviceEntryType.SERVICE,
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
    """Náklady za dnešek nebo za tento měsíc podle ceny za jednotku (kWh, m³) z nastavení."""

    _attr_icon = "mdi:cash"
    _attr_device_class = SensorDeviceClass.MONETARY
    _attr_state_class = SensorStateClass.TOTAL
    _attr_suggested_display_precision = 2

    def __init__(self, entry: HomeEnergyConfigEntry, tracker: Any, price: float, period: str) -> None:
        super().__init__(entry, tracker, f"cost_{period}")
        self._price = price
        self._period = period

    async def async_added_to_hass(self) -> None:
        self._attr_native_unit_of_measurement = self.hass.config.currency
        await super().async_added_to_hass()

    @property
    def available(self) -> bool:
        return self._tracker.cost_available and self._tracker.period_usage(self._period) is not None

    @property
    def native_value(self) -> float | None:
        usage = self._tracker.period_usage(self._period)
        return None if usage is None else round(usage * self._price, 2)

    @property
    def last_reset(self) -> datetime:
        start = dt_util.start_of_local_day()
        return start if self._period == "today" else start.replace(day=1)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        usage = self._tracker.period_usage(self._period)
        return {"usage": None if usage is None else round(usage, 3), "price_per_unit": self._price}


class MeterStateSensor(HeatingEntity):
    """Stav měřiče s odhadem mezi odečty – roste plynule, po odečtu dožene rozdíl bez skoku.

    Nemá state_class: do Energetického panelu patří statistika integrace (přepisovaná zpětně
    po odečtu), ne tato entita – jinak by se rozdíl započítal dvakrát. Hodí se pro utility_meter.
    """

    _attr_icon = "mdi:counter"
    _attr_suggested_display_precision = 3

    def __init__(self, entry: HomeEnergyConfigEntry, tracker: MeterTracker, kind: str) -> None:
        super().__init__(entry, tracker, "meter_state")
        info = METER_KINDS[kind]
        self._attr_device_class = SensorDeviceClass(info["device_class"])
        self._attr_native_unit_of_measurement = info["unit"]

    @property
    def available(self) -> bool:
        return self._tracker.live is not None

    @property
    def native_value(self) -> float | None:
        return None if self._tracker.live is None else round(self._tracker.live, 4)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        tracker = self._tracker
        last = tracker.last_reading
        target = tracker.target(dt_util.utcnow())
        return {
            "last_reading": last["v"] if last else None,
            "last_reading_time": last["t"] if last else None,
            "estimate": None if target is None else round(target, 4),
            "rate_per_hour": None if tracker.rate is None else round(tracker.rate, 5),
            "statistic_id": tracker.statistic_id,
        }