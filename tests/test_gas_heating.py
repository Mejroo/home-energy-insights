"""Topení plynem: přidání, počítání chodu kotle, spotřeba, náklady a kalibrace."""

from datetime import timedelta

from freezegun.api import FrozenDateTimeFactory
from pytest_homeassistant_custom_component.common import MockConfigEntry, async_fire_time_changed

from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType

from custom_components.home_energy_insights.const import (
    CONF_CAL_HOURS,
    CONF_CAL_METER,
    CONF_KWH_PER_M3,
    CONF_MODULE,
    CONF_PRICE,
    CONF_RATE,
    CONF_SOURCE,
    DOMAIN,
)

BOILER = "binary_sensor.kotel"
COUNTER = "sensor.hodiny_provozu"
ENERGY = "sensor.topeni_plynem_spotreba_plynu"
HOURS = "sensor.topeni_plynem_doba_chodu_kotle"
COST_TODAY = "sensor.topeni_plynem_naklady_dnes"
COST_MONTH = "sensor.topeni_plynem_naklady_tento_mesic"


async def _setup(hass: HomeAssistant, source: str = BOILER, **options) -> MockConfigEntry:
    hass.config.language = "cs"
    hass.config.currency = "CZK"
    await hass.config.async_set_time_zone("Europe/Prague")
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Topení plynem",
        data={CONF_MODULE: "gas_heating", CONF_SOURCE: source},
        options={CONF_KWH_PER_M3: 10.0, **options},
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


def _value(hass: HomeAssistant, entity_id: str) -> float:
    return float(hass.states.get(entity_id).state)


async def _advance(hass: HomeAssistant, freezer: FrozenDateTimeFactory, minutes: int) -> None:
    for _ in range(minutes):
        freezer.tick(timedelta(minutes=1))
        async_fire_time_changed(hass)
        await hass.async_block_till_done()


async def test_config_flow_creates_entry(hass: HomeAssistant) -> None:
    hass.states.async_set(BOILER, "off")
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
    assert result["type"] is FlowResultType.MENU
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"next_step_id": "gas_heating"})
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"name": "Topení plynem", CONF_SOURCE: BOILER, CONF_KWH_PER_M3: 10.55, CONF_PRICE: 1.8}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"] == {CONF_MODULE: "gas_heating", CONF_SOURCE: BOILER}
    assert result["options"] == {CONF_KWH_PER_M3: 10.55, CONF_PRICE: 1.8}


async def test_config_flow_rejects_non_duration_sensor(hass: HomeAssistant) -> None:
    hass.states.async_set("sensor.teplota", "21.5", {"unit_of_measurement": "°C"})
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"next_step_id": "gas_heating"})
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"name": "Topení plynem", CONF_SOURCE: "sensor.teplota", CONF_KWH_PER_M3: 10.55}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {CONF_SOURCE: "not_duration"}


async def test_binary_source_counts_run_time_and_cost(hass: HomeAssistant, freezer: FrozenDateTimeFactory) -> None:
    freezer.move_to("2026-12-02 08:00:00+01:00")
    hass.states.async_set(BOILER, "off")
    await _setup(hass, **{CONF_RATE: 0.5, CONF_PRICE: 2.0})
    assert _value(hass, ENERGY) == 0

    hass.states.async_set(BOILER, "on")
    await _advance(hass, freezer, 60)
    hass.states.async_set(BOILER, "off")
    await hass.async_block_till_done()
    await _advance(hass, freezer, 30)  # vypnutý kotel se nepočítá

    assert _value(hass, HOURS) == 1.0
    assert _value(hass, ENERGY) == 5.0  # 1 h × 0,5 m³/h × 10 kWh/m³
    assert _value(hass, COST_TODAY) == 10.0
    assert _value(hass, COST_MONTH) == 10.0


async def test_climate_source_uses_hvac_action(hass: HomeAssistant, freezer: FrozenDateTimeFactory) -> None:
    hass.states.async_set("climate.obyvak", "heat", {"hvac_action": "idle"})
    await _setup(hass, "climate.obyvak", **{CONF_RATE: 1.0})
    hass.states.async_set("climate.obyvak", "heat", {"hvac_action": "heating"})
    await _advance(hass, freezer, 30)
    hass.states.async_set("climate.obyvak", "heat", {"hvac_action": "idle"})
    await _advance(hass, freezer, 30)
    assert _value(hass, HOURS) == 0.5


async def _counter(hass: HomeAssistant, freezer: FrozenDateTimeFactory, minutes_later: int, value: str, unit: str = "min") -> None:
    freezer.tick(timedelta(minutes=minutes_later))
    hass.states.async_set(COUNTER, value, {"unit_of_measurement": unit})
    await hass.async_block_till_done()


async def test_counter_source_adds_only_increments(hass: HomeAssistant, freezer: FrozenDateTimeFactory) -> None:
    hass.states.async_set(COUNTER, "100", {"unit_of_measurement": "min"})
    await _setup(hass, COUNTER, **{CONF_RATE: 0.6})
    await _counter(hass, freezer, 30, "130")
    await _counter(hass, freezer, 1, "5")  # vynulování počítadla
    hass.states.async_set(COUNTER, "unavailable")
    await hass.async_block_till_done()
    await _counter(hass, freezer, 40, "35")
    assert _value(hass, HOURS) == 1.0
    assert _value(hass, ENERGY) == 6.0


async def test_counter_jump_is_ignored(hass: HomeAssistant, freezer: FrozenDateTimeFactory) -> None:
    """Skok počítadla (např. +156 h během minuty) se nezapočítá, další přírůstky ano."""
    hass.states.async_set(COUNTER, "99.5", {"unit_of_measurement": "h"})
    await _setup(hass, COUNTER, **{CONF_RATE: 1.0})
    await _counter(hass, freezer, 30, "100", "h")
    await _counter(hass, freezer, 1, "256", "h")  # chybné čtení počítadla
    await _counter(hass, freezer, 30, "256.5", "h")
    await _counter(hass, freezer, 2 * 60, "258.5", "h")  # dlouhý chod mezi čteními je v pořádku
    assert _value(hass, HOURS) == 3.0


async def test_energy_unavailable_without_rate_and_no_cost_without_price(hass: HomeAssistant) -> None:
    hass.states.async_set(BOILER, "off")
    await _setup(hass)
    assert hass.states.get(ENERGY).state == "unavailable"
    assert hass.states.get(COST_TODAY) is None


async def test_daily_cost_resets_at_midnight(hass: HomeAssistant, freezer: FrozenDateTimeFactory) -> None:
    freezer.move_to("2026-12-02 23:00:00+01:00")
    hass.states.async_set(BOILER, "on")
    await _setup(hass, **{CONF_RATE: 1.0, CONF_PRICE: 1.0})
    await _advance(hass, freezer, 90)  # 23:00 → 0:30, celou dobu topí
    assert _value(hass, COST_TODAY) == 5.0  # jen 0:00–0:30
    assert _value(hass, COST_MONTH) == 15.0


async def test_totals_survive_restart(hass: HomeAssistant, freezer: FrozenDateTimeFactory) -> None:
    hass.states.async_set(BOILER, "on")
    entry = await _setup(hass, **{CONF_RATE: 1.0})
    await _advance(hass, freezer, 60)
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert _value(hass, ENERGY) == 10.0
    assert _value(hass, HOURS) == 1.0


async def test_calibration_sets_rate_and_keeps_total(hass: HomeAssistant, freezer: FrozenDateTimeFactory) -> None:
    hass.states.async_set(BOILER, "on")
    entry = await _setup(hass, **{CONF_RATE: 1.0})

    result = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"next_step_id": "calibration"})
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"meter_reading": 1000.0})
    assert result["step_id"] == "started"
    result = await hass.config_entries.options.async_configure(result["flow_id"], {})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()

    await _advance(hass, freezer, 60)
    result = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"next_step_id": "calibration"})
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"meter_reading": 1001.0})
    assert result["errors"] == {"base": "too_short"}

    await _advance(hass, freezer, 5 * 60)
    total_before = _value(hass, ENERGY)
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"meter_reading": 1003.0})
    assert result["step_id"] == "done"
    result = await hass.config_entries.options.async_configure(result["flow_id"], {})
    await hass.async_block_till_done()

    assert entry.options[CONF_RATE] == 0.5  # 3 m³ za 6 h
    assert entry.options[CONF_CAL_METER] == 1003.0
    assert entry.options[CONF_CAL_HOURS] == 6.0
    assert _value(hass, ENERGY) == total_before
    assert entry.state is ConfigEntryState.LOADED


async def test_settings_clear_price(hass: HomeAssistant) -> None:
    hass.states.async_set(BOILER, "off")
    entry = await _setup(hass, **{CONF_RATE: 1.0, CONF_PRICE: 2.0})
    result = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"next_step_id": "settings"})
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {CONF_KWH_PER_M3: 10.55, CONF_RATE: 1.0}
    )
    await hass.async_block_till_done()
    assert CONF_PRICE not in entry.options
    assert hass.states.get(COST_TODAY) is None
