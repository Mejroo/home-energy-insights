"""Měřič s odhadem: plynulý odhad mezi odečty, dohánění bez skoku a zpětný přepis statistiky."""

from datetime import datetime, timedelta

from freezegun.api import FrozenDateTimeFactory
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry, async_fire_time_changed
from pytest_homeassistant_custom_component.components.recorder.common import async_wait_recording_done

from homeassistant.components.recorder import get_instance
from homeassistant.components.recorder.models import StatisticData, StatisticMeanType, StatisticMetaData
from homeassistant.components.recorder.statistics import async_import_statistics, statistics_during_period
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.util import dt as dt_util

from custom_components.home_energy_insights.const import (
    CONF_DRIVER,
    CONF_HISTORY,
    CONF_KIND,
    CONF_MODULE,
    CONF_READING,
    CONF_UNIT_PRICE,
    DOMAIN,
)

READING = "input_number.plynomer"
BOILER = "binary_sensor.kotel"
STATE = "sensor.plyn_stav_odhad"
COST_TODAY = "sensor.plyn_naklady_dnes"



async def _setup(hass: HomeAssistant, **options) -> MockConfigEntry:
    hass.config.language = "cs"
    hass.config.currency = "CZK"
    await hass.config.async_set_time_zone("Europe/Prague")
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Plyn",
        data={CONF_MODULE: "meter", CONF_KIND: "gas", CONF_READING: READING},
        options=options,
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


def _value(hass: HomeAssistant) -> float:
    return float(hass.states.get(STATE).state)


async def _advance(hass: HomeAssistant, freezer: FrozenDateTimeFactory, hours: float, values: list | None = None) -> None:
    """Posune čas po minutách; do values přidává stav živé entity (kontrola, že neklesá)."""
    for _ in range(int(hours * 60)):
        freezer.tick(timedelta(minutes=1))
        async_fire_time_changed(hass)
        await hass.async_block_till_done()
        if values is not None:
            values.append(_value(hass))


async def _read(hass: HomeAssistant, value: float) -> None:
    hass.states.async_set(READING, str(value))
    await hass.async_block_till_done()


async def _stats(hass: HomeAssistant, entry: MockConfigEntry, start: datetime, end: datetime) -> list[tuple[datetime, float]]:
    await async_wait_recording_done(hass)
    statistic_id = f"{DOMAIN}:meter_{entry.entry_id.lower()}"
    result = await get_instance(hass).async_add_executor_job(
        statistics_during_period, hass, start, end, {statistic_id}, "hour", None, {"state", "sum"}
    )
    return [(dt_util.utc_from_timestamp(row["start"]), row["state"]) for row in result.get(statistic_id, [])]


async def test_config_flow_creates_meter(hass: HomeAssistant) -> None:
    hass.states.async_set(READING, "100")
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"next_step_id": "meter"})
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"name": "Plyn", CONF_KIND: "gas", CONF_READING: READING, CONF_DRIVER: BOILER}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"] == {CONF_MODULE: "meter", CONF_KIND: "gas", CONF_READING: READING}
    assert result["options"] == {CONF_DRIVER: BOILER}


async def test_estimate_grows_and_catches_up_without_jump(hass: HomeAssistant, freezer: FrozenDateTimeFactory) -> None:
    freezer.move_to("2026-12-01 08:00:00+01:00")
    await _setup(hass, **{CONF_UNIT_PRICE: 10.0})
    await _read(hass, 100)
    assert _value(hass) == 100.0

    await _advance(hass, freezer, 10 * 24)
    assert _value(hass) == 100.0  # bez trendu (jediný odečet) stav stojí
    await _read(hass, 110)  # 1 m³ za den
    assert _value(hass) < 100.1  # žádný skok

    values: list[float] = []
    await _advance(hass, freezer, 48, values)
    assert all(b >= a for a, b in zip(values, values[1:], strict=False))  # nikdy neklesá
    assert max(b - a for a, b in zip(values, values[1:], strict=False)) < 0.05  # žádný skok
    assert _value(hass) == pytest.approx(112.0, abs=0.05)  # 110 + 2 dny trendu, rozdíl dohnán
    assert float(hass.states.get(COST_TODAY).state) > 0


async def test_lower_reading_is_typo_fix(hass: HomeAssistant, freezer: FrozenDateTimeFactory) -> None:
    await _setup(hass)
    await _read(hass, 100)
    await _advance(hass, freezer, 24)
    await _read(hass, 120)
    await _read(hass, 101)  # oprava překlepu
    attrs = hass.states.get(STATE).attributes
    assert attrs["last_reading"] == 101.0
    assert attrs["rate_per_hour"] == pytest.approx(1 / 24, rel=0.01)


async def test_statistics_rewritten_to_match_readings(hass: HomeAssistant, freezer: FrozenDateTimeFactory) -> None:
    freezer.move_to("2026-12-01 08:00:00+00:00")
    entry = await _setup(hass)
    await _read(hass, 100)
    await _advance(hass, freezer, 10 * 24)
    await _read(hass, 110)
    await _advance(hass, freezer, 2)
    stats = await _stats(hass, entry, dt_util.parse_datetime("2026-12-01 08:00:00+00:00"), dt_util.utcnow())
    by_hour = dict(stats)
    assert by_hour[dt_util.parse_datetime("2026-12-01 08:00:00+00:00")] == pytest.approx(100 + 10 / 240)
    assert by_hour[dt_util.parse_datetime("2026-12-11 07:00:00+00:00")] == pytest.approx(110.0)  # konec hodiny = odečet
    increments = [b - a for (_, a), (_, b) in zip(stats, stats[1:], strict=False)]
    assert all(inc >= 0 for inc in increments)
    assert max(increments[:239]) == pytest.approx(10 / 240, abs=1e-5)  # rovnoměrně, bez skoku


async def test_driver_shapes_statistics(hass: HomeAssistant, freezer: FrozenDateTimeFactory) -> None:
    """S hnací entitou se spotřeba rozdělí jen do hodin, kdy kotel topil."""
    freezer.move_to("2026-12-01 00:00:00+00:00")
    hass.states.async_set(BOILER, "off")
    entry = await _setup(hass, **{CONF_DRIVER: BOILER})
    await _read(hass, 100)
    # Trend: 10 h chodu = 5 m³ (0,5 m³ na hodinu chodu).
    hass.states.async_set(BOILER, "on")
    await _advance(hass, freezer, 10)
    hass.states.async_set(BOILER, "off")
    await _advance(hass, freezer, 14)
    await _read(hass, 105)
    # Další den: kotel topí jen 2 h, odečet ukáže 1,2 m³ (víc než odhad 1 m³).
    await _advance(hass, freezer, 6)
    hass.states.async_set(BOILER, "on")
    await _advance(hass, freezer, 2)
    hass.states.async_set(BOILER, "off")
    assert hass.states.get(STATE).attributes["estimate"] == pytest.approx(106.0, abs=0.01)
    await _advance(hass, freezer, 4)
    await _read(hass, 106.2)
    await _advance(hass, freezer, 1)
    start = dt_util.parse_datetime("2026-12-02 00:00:00+00:00")
    stats = await _stats(hass, entry, start - timedelta(hours=1), start + timedelta(hours=12))
    increments = {hour: b - a for (_, a), (hour, b) in zip(stats, stats[1:], strict=False)}
    assert increments[start + timedelta(hours=6)] == pytest.approx(0.6, abs=0.01)
    assert increments[start + timedelta(hours=7)] == pytest.approx(0.6, abs=0.01)
    assert increments[start + timedelta(hours=3)] == pytest.approx(0.0, abs=1e-6)
    assert dict(stats)[start + timedelta(hours=11)] == pytest.approx(106.2)


async def test_backfill_from_reading_history(hass: HomeAssistant, freezer: FrozenDateTimeFactory) -> None:
    """Nejstarší stav v historii má nejistý čas – statistika začíná až prvním jistým intervalem."""
    for moment, value in (("2026-11-01", "100"), ("2026-11-11", "120"), ("2026-11-21", "130")):
        freezer.move_to(f"{moment} 00:00:00+00:00")
        hass.states.async_set(READING, value)
        await hass.async_block_till_done()
    await async_wait_recording_done(hass)
    freezer.move_to("2026-11-22 00:00:00+00:00")
    entry = await _setup(hass)
    stats = await _stats(
        hass, entry, dt_util.parse_datetime("2026-11-01 00:00:00+00:00"), dt_util.parse_datetime("2026-11-21 00:00:00+00:00")
    )
    assert len(stats) == 240
    assert stats[0] == (dt_util.parse_datetime("2026-11-11 00:00:00+00:00"), pytest.approx(120 + 10 / 240))
    assert stats[-1][1] == pytest.approx(130.0)
    assert hass.states.get(STATE).attributes["rate_per_hour"] == pytest.approx(10 / 240, abs=1e-5)


async def test_restored_state_is_not_a_reading_time(hass: HomeAssistant, freezer: FrozenDateTimeFactory) -> None:
    """Stav obnovený po restartu HA (starý odečet) + nový odečet o pár hodin později: žádný trend ani skok."""
    freezer.move_to("2026-12-17 18:03:00+00:00")
    hass.states.async_set(READING, "5000.0")
    await hass.async_block_till_done()
    freezer.move_to("2026-12-17 22:02:00+00:00")
    hass.states.async_set(READING, "5350.0")
    await hass.async_block_till_done()
    await async_wait_recording_done(hass)
    freezer.move_to("2026-12-18 08:00:00+00:00")
    entry = await _setup(hass)
    attrs = hass.states.get(STATE).attributes
    assert attrs["rate_per_hour"] is None
    assert attrs["estimate"] == pytest.approx(5350.0)
    await _advance(hass, freezer, 3)
    assert _value(hass) == pytest.approx(5350.0)
    stats = await _stats(hass, entry, dt_util.parse_datetime("2026-12-01 00:00:00+00:00"), dt_util.utcnow())
    assert all(value == pytest.approx(5350.0) for _, value in stats)


async def test_backfill_from_statistics_of_history_entity(hass: HomeAssistant, freezer: FrozenDateTimeFactory) -> None:
    """Starší odečty, které už v historii nejsou, se dopočítají z dlouhodobé statistiky jiné entity."""
    freezer.move_to("2026-12-18 08:00:00+00:00")
    old = "sensor.stara_kopie"
    rows = []
    for day in range(25, 31):  # říjen: 1000
        rows.append(StatisticData(start=dt_util.parse_datetime(f"2026-10-{day} 00:00:00+00:00"), state=1000.0, sum=0.0))
    for day in range(1, 18):  # od 1. 11.: 1100
        rows.append(StatisticData(start=dt_util.parse_datetime(f"2026-11-{day:02d} 00:00:00+00:00"), state=1100.0, sum=100.0))
    rows.append(StatisticData(start=dt_util.parse_datetime("2026-12-11 00:00:00+00:00"), state=1150.0, sum=150.0))
    async_import_statistics(
        hass,
        StatisticMetaData(
            mean_type=StatisticMeanType.NONE, has_sum=True, name=None, source="recorder",
            statistic_id=old, unit_class="volume", unit_of_measurement="m³",
        ),
        rows,
    )
    await async_wait_recording_done(hass)
    hass.states.async_set(READING, "1150")
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Plyn",
        data={CONF_MODULE: "meter", CONF_KIND: "gas", CONF_READING: READING, CONF_HISTORY: old},
    )
    entry.add_to_hass(hass)
    await hass.config.async_set_time_zone("Europe/Prague")
    hass.config.language = "cs"
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    attrs = hass.states.get(STATE).attributes
    assert attrs["rate_per_hour"] == pytest.approx(50 / (40 * 24), abs=1e-5)  # 1. 11. → 11. 12.
    stats = await _stats(hass, entry, dt_util.parse_datetime("2026-10-01 00:00:00+00:00"), dt_util.utcnow())
    assert stats[0] == (dt_util.parse_datetime("2026-11-01 00:00:00+00:00"), pytest.approx(1100 + 50 / 960))
    assert dict(stats)[dt_util.parse_datetime("2026-12-10 23:00:00+00:00")] == pytest.approx(1150.0)