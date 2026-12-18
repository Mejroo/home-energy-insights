"""Měřič s odhadem: stav plynoměru, elektroměru nebo vodoměru mezi ručními odečty.

Mezi odečty stav roste podle trendu – rovnoměrně v čase, nebo jen při chodu hnací entity
(např. kotle). Po novém odečtu:

- živá entita nikdy neklesne ani neskočí, rozdíl dožene pozvolna (CATCHUP_HOURS),
- vlastní hodinová statistika pro Energetický panel se od minulého odečtu přepíše tak,
  aby přesně seděla s odečty; rozdíl se rozdělí podle průběhu odhadu.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime, timedelta
import logging
from typing import Any

from homeassistant.components.recorder import get_instance, history
from homeassistant.components.recorder.models import StatisticData, StatisticMeanType, StatisticMetaData
from homeassistant.components.recorder.statistics import async_add_external_statistics, statistics_during_period
from homeassistant.core import CALLBACK_TYPE, Event, EventStateChangedData, HomeAssistant, State, callback
from homeassistant.helpers.event import async_track_state_change_event, async_track_time_interval
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from .const import DOMAIN, SAVE_DELAY, STORAGE_VERSION, TICK_SECONDS
from .tracker import PERIODS, is_heating, period_key

_LOGGER = logging.getLogger(__name__)

# Za jak dlouho živá entita dožene rozdíl po odečtu (h); dohání se exponenciálně, za tuto dobu z 95 %.
CATCHUP_HOURS = 24.0
# Trend se počítá z odečtů, mezi kterými uplynulo aspoň tolik dní (jinak z nejstaršího dostupného).
TREND_MIN_DAYS = 7
# Kratší interval mezi odečty než tolik hodin trend nedává (např. dva odečty za jeden večer).
TREND_MIN_HOURS = 24
# Jak daleko do minulosti se při prvním spuštění hledají odečty v historii HA.
BACKFILL_DAYS = 365


def reading_value(state: State | None) -> float | None:
    if state is None:
        return None
    try:
        return float(state.state)
    except ValueError:
        return None


def hour_floor(moment: datetime) -> datetime:
    return moment.replace(minute=0, second=0, microsecond=0)


class MeterTracker:
    """Stav měřiče s odhadem mezi odečty; vše potřebné přežije restart HA."""

    def __init__(
        self,
        hass: HomeAssistant,
        entry_id: str,
        name: str,
        reading_entity: str,
        driver_entity: str | None,
        unit: str,
        unit_class: str | None,
        history_entity: str | None = None,
    ) -> None:
        self.hass = hass
        self.history_entity = history_entity
        self.name = name
        self.reading_entity = reading_entity
        self.driver_entity = driver_entity
        self.unit = unit
        self.unit_class = unit_class
        self.statistic_id = f"{DOMAIN}:meter_{entry_id.lower()}"
        # Odečty: [{"t": ISO čas, "v": stav, "a": hodiny chodu hnací entity nebo None,
        #           "u": True = čas nejistý (první odečet z historie – stav mohl vzniknout dřív)}]
        self.readings: list[dict[str, Any]] = []
        self.activity = 0.0  # hodiny chodu hnací entity od začátku
        self.live: float | None = None  # stav živé entity (nikdy neklesá)
        self.target_prev: float | None = None  # odhad při posledním kroku (pro dohánění)
        self.period_start: dict[str, dict[str, Any]] = {}
        self.stat_hour: datetime | None = None  # začátek první nezapsané hodiny statistiky
        self.stat_base: float | None = None  # stav, od kterého se počítá součet statistiky
        self.stat_value: float | None = None  # stav na konci poslední zapsané hodiny
        self.stat_rows: list[tuple[str, float]] = []  # zapsané hodiny od předposledního odečtu
        self._store: Store[dict[str, Any]] = Store(hass, STORAGE_VERSION, f"{DOMAIN}.{entry_id}")
        self._listeners: list[Callable[[], None]] = []
        self._unsubs: list[CALLBACK_TYPE] = []
        self._driver_on_since: datetime | None = None
        self._last_tick: datetime | None = None

    # --- výpočet ---------------------------------------------------------

    @property
    def last_reading(self) -> dict[str, Any] | None:
        return self.readings[-1] if self.readings else None

    def _trend(self) -> tuple[float, bool] | None:
        """Trend (spotřeba za hodinu, podle chodu hnací entity?) z odečtů za aspoň TREND_MIN_DAYS dní.

        S hnací entitou se počítá za hodinu jejího chodu; dokud na to nejsou dva odečty
        s údajem o chodu (např. hned po instalaci), počítá se za hodinu času.
        """
        if len(self.readings) < 2 or self.readings[-1].get("u"):
            return None
        last = self.readings[-1]
        last_time = dt_util.parse_datetime(last["t"])
        for by_driver in (True, False):
            if by_driver and (not self.driver_entity or last.get("a") is None):
                continue
            base = None
            for reading in reversed(self.readings[:-1]):
                if by_driver and reading.get("a") is None:
                    break
                if reading.get("u"):
                    continue
                base = reading
                if last_time - dt_util.parse_datetime(reading["t"]) >= timedelta(days=TREND_MIN_DAYS):
                    break
            if base is None or last_time - dt_util.parse_datetime(base["t"]) < timedelta(hours=TREND_MIN_HOURS):
                continue
            if by_driver:
                span = float(last["a"]) - float(base["a"])
            else:
                span = (last_time - dt_util.parse_datetime(base["t"])).total_seconds() / 3600
            if span > 0:
                return max(0.0, (last["v"] - base["v"]) / span), by_driver
        return None

    @property
    def rate(self) -> float | None:
        trend = self._trend()
        return trend[0] if trend else None

    def target(self, now: datetime) -> float | None:
        """Odhad skutečného stavu měřiče teď: poslední odečet + trend od něj."""
        last = self.last_reading
        if last is None:
            return None
        trend = self._trend()
        if trend is None:
            return last["v"]
        rate, by_driver = trend
        if by_driver:
            elapsed = self.activity - float(last["a"])
        else:
            elapsed = (now - dt_util.parse_datetime(last["t"])).total_seconds() / 3600
        return last["v"] + rate * max(0.0, elapsed)
    def step(self, now: datetime) -> None:
        """Posune živou entitu: přírůstek trendu + část rozdílu proti odhadu; nikdy neklesne."""
        target = self.target(now)
        if target is None:
            return
        if self.live is None:
            self.live = target
        else:
            hours = 0.0 if self._last_tick is None else max(0.0, (now - self._last_tick).total_seconds() / 3600)
            previous = self.target_prev if self.target_prev is not None else target
            trend = max(0.0, target - previous)
            gap = previous - self.live
            self.live += max(0.0, trend + gap * min(1.0, 3 * hours / CATCHUP_HOURS))
        self.target_prev = target
        self._last_tick = now
        self._roll_periods(now)

    def _roll_periods(self, now: datetime) -> None:
        for period in PERIODS:
            start = self.period_start.get(period)
            key = period_key(period, dt_util.as_local(now))
            if start is None or start.get("key") != key or start.get("kwh", 0) > (self.live or 0):
                self.period_start[period] = {"key": key, "kwh": self.live or 0.0}

    @property
    def cost_available(self) -> bool:
        return self.live is not None

    def period_usage(self, period: str) -> float | None:
        start = self.period_start.get(period)
        return None if start is None or self.live is None else self.live - start["kwh"]

    def add_reading(self, value: float, now: datetime) -> dict[str, Any] | None:
        """Nový odečet. Menší hodnota než poslední odečet je oprava překlepu: nahradí poslední odečet.

        Skok odhadu kvůli odečtu se nepočítá jako trend – živá entita ho jen pozvolna dožene.
        Vrací předchozí odečet (pro přepočet statistiky), nebo None u prvního odečtu.
        """
        before = self.target(now)
        previous = self._store_reading(value, now)
        after = self.target(now)
        if self.target_prev is not None and before is not None and after is not None:
            self.target_prev += after - before
        return previous

    def _store_reading(self, value: float, now: datetime) -> dict[str, Any] | None:
        last = self.last_reading
        if last is not None and value == last["v"]:
            return None
        if last is not None and value < last["v"]:
            self.readings[-1] = {**last, "v": value}
            return self.readings[-2] if len(self.readings) > 1 else None
        self.readings.append(
            {"t": now.isoformat(), "v": value, "a": self.activity if self.driver_entity else None}
        )
        return last

    # --- životní cyklus -----------------------------------------------------

    async def async_start(self) -> None:
        if data := await self._store.async_load():
            self.readings = data.get("readings", [])
            self.activity = float(data.get("activity", 0.0))
            self.live = data.get("live")
            self.target_prev = data.get("target_prev")
            self.period_start = data.get("period_start", {})
            if stamp := data.get("stat_hour"):
                self.stat_hour = dt_util.parse_datetime(stamp)
            self.stat_base = data.get("stat_base")
            self.stat_value = data.get("stat_value")
            self.stat_rows = [(t, float(v)) for t, v in data.get("stat_rows", [])]
        now = dt_util.utcnow()
        if not self.readings:
            await self._async_backfill(now)
        current = reading_value(self.hass.states.get(self.reading_entity))
        if current is not None:
            # Odečet zadaný, když HA neběželo nebo integrace nebyla načtená.
            self.rewrite_since(self.add_reading(current, now))
        if self.driver_entity and is_heating(self.hass.states.get(self.driver_entity)):
            self._driver_on_since = now
        self._last_tick = now
        self.step(now)
        entities = [self.reading_entity] + ([self.driver_entity] if self.driver_entity else [])
        self._unsubs.append(async_track_state_change_event(self.hass, entities, self._handle_state))
        self._unsubs.append(async_track_time_interval(self.hass, self._handle_tick, timedelta(seconds=TICK_SECONDS)))
        self.write_statistics(now)
        self._save()

    async def async_stop(self) -> None:
        for unsub in self._unsubs:
            unsub()
        self._unsubs.clear()
        self._flush_driver(dt_util.utcnow())
        await self._store.async_save(self._data())

    def add_listener(self, listener: Callable[[], None]) -> CALLBACK_TYPE:
        self._listeners.append(listener)
        return lambda: self._listeners.remove(listener)

    # --- události -----------------------------------------------------------

    @callback
    def _handle_state(self, event: Event[EventStateChangedData]) -> None:
        now = dt_util.utcnow()
        new = event.data["new_state"]
        if event.data["entity_id"] == self.driver_entity:
            self._flush_driver(now)
            self._driver_on_since = now if is_heating(new) else None
            self._changed(now)
            return
        value = reading_value(new)
        if value is None:
            return
        self._flush_driver(now)
        self.write_statistics(now)
        self.rewrite_since(self.add_reading(value, now))
        self._changed(now)

    @callback
    def _handle_tick(self, _now: datetime) -> None:
        now = dt_util.utcnow()
        self._flush_driver(now)
        self.write_statistics(now)
        self._changed(now)

    def _flush_driver(self, now: datetime) -> None:
        if self._driver_on_since is not None:
            self.activity += max(0.0, (now - self._driver_on_since).total_seconds() / 3600)
            self._driver_on_since = now

    def _changed(self, now: datetime) -> None:
        self.step(now)
        self._save()
        for listener in list(self._listeners):
            listener()

    # --- statistika pro Energetický panel -----------------------------------
    # Zapsané hodiny od předposledního odečtu se drží v paměti (stat_rows), aby šly po odečtu
    # přepsat bez čtení z databáze (recorder zapisuje se zpožděním).

    def _metadata(self) -> StatisticMetaData:
        return StatisticMetaData(
            mean_type=StatisticMeanType.NONE,
            has_sum=True,
            name=self.name,
            source=DOMAIN,
            statistic_id=self.statistic_id,
            unit_class=self.unit_class,
            unit_of_measurement=self.unit,
        )

    def _import(self, values: list[tuple[datetime, float]]) -> None:
        """Zapíše hodiny (začátek hodiny, stav na jejím konci) a zapamatuje si je."""
        if not values:
            return
        if self.stat_base is None:
            self.stat_base = values[0][1]
        values = sorted(dict(values).items())  # víc odečtů v jedné hodině → jeden řádek
        rows = dict(self.stat_rows)
        rows.update({start.isoformat(): value for start, value in values})
        self.stat_rows = sorted(rows.items())
        self.stat_value = self.stat_rows[-1][1]
        async_add_external_statistics(
            self.hass,
            self._metadata(),
            [StatisticData(start=start, state=value, sum=value - self.stat_base) for start, value in values],
        )

    def _trim_rows(self) -> None:
        """Ponechá hodiny od předposledního odečtu (pro opravu překlepu v posledním odečtu)."""
        if len(self.readings) >= 2:
            keep = hour_floor(dt_util.parse_datetime(self.readings[-2]["t"])).isoformat()
            self.stat_rows = [row for row in self.stat_rows if row[0] >= keep]

    def write_statistics(self, now: datetime) -> None:
        """Zapíše dokončené hodiny podle odhadu (bez dohánění – to by se v panelu započítalo dvakrát)."""
        target = self.target(now)
        if target is None:
            return
        current = hour_floor(now)
        if self.stat_hour is None or self.stat_value is None:
            self.stat_hour = current
            self.stat_value = target
            return
        if self.stat_hour >= current:
            return
        hours = int((current - self.stat_hour).total_seconds() // 3600)
        # Víc hodin najednou (HA neběželo): rozdíl se rozloží rovnoměrně.
        step = max(0.0, target - self.stat_value) / hours
        start_value = self.stat_value
        self._import([(self.stat_hour + timedelta(hours=i), start_value + step * (i + 1)) for i in range(hours)])
        self.stat_hour = current
        self._trim_rows()

    def rewrite_since(self, previous: dict[str, Any] | None) -> None:
        """Po odečtu přepíše hodiny od předchozího odečtu tak, aby seděly s oběma odečty."""
        last = self.last_reading
        if previous is None or previous.get("u") or last is None or self.stat_hour is None:
            return
        start = hour_floor(dt_util.parse_datetime(previous["t"]))
        hours = int((self.stat_hour - start).total_seconds() // 3600)
        if hours <= 0:
            return
        written = {dt_util.parse_datetime(t): v for t, v in self.stat_rows}
        # Tvar rozdělení: přírůstky zapsané podle dosavadního odhadu; bez nich rovnoměrně.
        shape: list[float] = []
        prev_value = written.get(start - timedelta(hours=1))
        for i in range(hours):
            value = written.get(start + timedelta(hours=i))
            shape.append(max(0.0, value - prev_value) if value is not None and prev_value is not None else 0.0)
            if value is not None:
                prev_value = value
        total = sum(shape)
        if total <= 0:
            shape, total = [1.0] * hours, float(hours)
        delta = last["v"] - previous["v"]
        value = previous["v"]
        values = []
        for i, part in enumerate(shape):
            value += delta * part / total
            values.append((start + timedelta(hours=i), value))
        self._import(values)
        self._trim_rows()
    async def _async_backfill(self, now: datetime) -> None:
        """První spuštění: odečty z dlouhodobé statistiky (volitelná entita) a z historie HA.

        U nejstaršího nalezeného odečtu není jisté, kdy stav vznikl (historie mohla začít
        až restartem HA), proto se z něj nepočítá trend ani statistika – ta začíná
        až prvním intervalem s jistým začátkem.
        """
        start = now - timedelta(days=BACKFILL_DAYS)
        found: list[tuple[datetime, float]] = []
        if self.history_entity:
            stats = await get_instance(self.hass).async_add_executor_job(
                statistics_during_period, self.hass, start, now, {self.history_entity}, "hour", None, {"state"}
            )
            for row in stats.get(self.history_entity, []):
                if row.get("state") is not None:
                    found.append((dt_util.utc_from_timestamp(row["start"]), float(row["state"])))
        changes = await get_instance(self.hass).async_add_executor_job(
            history.state_changes_during_period, self.hass, start, now, self.reading_entity, True, False, None, True
        )
        for state in changes.get(self.reading_entity, []):
            value = reading_value(state)
            if value is not None:
                found.append((state.last_changed, value))
        readings: list[dict[str, Any]] = []
        for moment, value in sorted(found, key=lambda item: item[0]):
            if readings and value <= readings[-1]["v"]:
                continue
            readings.append({"t": moment.isoformat(), "v": value, "a": None, "u": not readings})
        self.readings = readings
        if len(readings) < 3:
            return
        values: list[tuple[datetime, float]] = []
        for earlier, later in zip(readings[1:], readings[2:], strict=False):
            begin = hour_floor(dt_util.parse_datetime(earlier["t"]))
            finish = hour_floor(dt_util.parse_datetime(later["t"]))
            hours = max(1, int((finish - begin).total_seconds() // 3600))
            for i in range(hours):
                values.append((begin + timedelta(hours=i), earlier["v"] + (later["v"] - earlier["v"]) * (i + 1) / hours))
        self.stat_base = readings[1]["v"]
        self._import(values)
        self._trim_rows()
        self.stat_hour = values[-1][0] + timedelta(hours=1)
        self.live = readings[-1]["v"]
    def _data(self) -> dict[str, Any]:
        return {
            "readings": self.readings[-50:],
            "activity": self.activity,
            "live": self.live,
            "target_prev": self.target_prev,
            "period_start": self.period_start,
            "stat_hour": self.stat_hour.isoformat() if self.stat_hour else None,
            "stat_base": self.stat_base,
            "stat_value": self.stat_value,
            "stat_rows": self.stat_rows,
        }

    def _save(self) -> None:
        self._store.async_delay_save(self._data, SAVE_DELAY)
