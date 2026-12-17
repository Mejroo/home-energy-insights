"""Topení plynem: doba chodu kotle z libovolné entity HA, spotřeba plynu a náklady za den a měsíc."""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime, timedelta
import logging
from typing import Any

from homeassistant.const import STATE_ON, UnitOfTime
from homeassistant.core import CALLBACK_TYPE, Event, EventStateChangedData, HomeAssistant, State, callback
from homeassistant.helpers.event import async_track_state_change_event, async_track_time_interval
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from .const import COUNTER_MARGIN_HOURS, DOMAIN, SAVE_DELAY, STORAGE_VERSION, TICK_SECONDS

_LOGGER = logging.getLogger(__name__)

# Entity, jejichž stav "on" znamená, že kotel topí.
ON_OFF_DOMAINS = ("binary_sensor", "switch", "input_boolean")
# Převod jednotek senzoru doby provozu na hodiny.
UNIT_TO_HOURS = {
    UnitOfTime.HOURS: 1.0,
    UnitOfTime.MINUTES: 1 / 60,
    UnitOfTime.SECONDS: 1 / 3600,
    UnitOfTime.DAYS: 24.0,
}
PERIODS = ("today", "month")


def is_heating(state: State | None) -> bool:
    """Zda vstupní entita hlásí, že kotel právě topí."""
    if state is None:
        return False
    if state.domain == "climate":
        return state.attributes.get("hvac_action") == "heating"
    return state.state == STATE_ON


def counter_hours(state: State | None) -> float | None:
    """Hodnota senzoru doby provozu převedená na hodiny (None, když není číselná)."""
    if state is None:
        return None
    try:
        value = float(state.state)
    except ValueError:
        return None
    unit = state.attributes.get("unit_of_measurement") or UnitOfTime.HOURS
    return value * UNIT_TO_HOURS.get(unit, 1.0)


def period_key(period: str, now: datetime) -> str:
    return now.strftime("%Y-%m-%d") if period == "today" else now.strftime("%Y-%m")


class GasHeatingTracker:
    """Počítá hodiny chodu kotle a z nich kWh plynu; stav přežije restart HA.

    Přičítá se vždy jen přírůstek doby chodu, takže nová kalibrace nezmění dosavadní součet.
    """

    def __init__(
        self,
        hass: HomeAssistant,
        entry_id: str,
        source: str,
        rate_m3h: float | None,
        kwh_per_m3: float,
    ) -> None:
        self.hass = hass
        self.source = source
        self.rate = rate_m3h
        self.kwh_per_m3 = kwh_per_m3
        self.run_hours = 0.0
        self.gas_kwh = 0.0
        # Poslední hodnota čítače (u senzoru doby provozu) – výchozí bod pro přírůstek.
        self.last_counter: float | None = None
        self.last_counter_time: datetime | None = None
        # Začátek období pro náklady: {"today": {"key": "2026-12-02", "kwh": 12.3}, ...}
        self.period_start: dict[str, dict[str, Any]] = {}
        self._store: Store[dict[str, Any]] = Store(hass, STORAGE_VERSION, f"{DOMAIN}.{entry_id}")
        self._listeners: list[Callable[[], None]] = []
        self._unsubs: list[CALLBACK_TYPE] = []
        self._on_since: datetime | None = None

    @property
    def counter_mode(self) -> bool:
        """Vstup je senzor doby provozu (ne zapnuto/vypnuto)."""
        return self.source.split(".", 1)[0] == "sensor"

    # --- výpočet ---------------------------------------------------------

    def add_hours(self, hours: float) -> None:
        if hours <= 0:
            return
        self.run_hours += hours
        if self.rate is not None:
            self.gas_kwh += hours * self.rate * self.kwh_per_m3

    def update_counter(self, value: float | None, now: datetime) -> None:
        """Nová hodnota čítače: přičte kladný přírůstek; pokles (vynulování) jen posune výchozí bod.

        Přírůstek větší, než kolik od posledního čtení uplynulo času (+ rezerva), je chyba
        počítadla (skok) a nezapočítá se – jen se posune výchozí bod.
        """
        if value is None:
            return
        if self.last_counter is not None and value > self.last_counter:
            delta = value - self.last_counter
            elapsed = (now - self.last_counter_time).total_seconds() / 3600 if self.last_counter_time else 0.0
            if delta <= elapsed + COUNTER_MARGIN_HOURS:
                self.add_hours(delta)
            else:
                _LOGGER.warning(
                    "%s: počítadlo provozu skočilo o %.2f h za %.2f h, přírůstek se nezapočítá",
                    self.source,
                    delta,
                    elapsed,
                )
        self.last_counter = value
        self.last_counter_time = now

    def roll_periods(self, now: datetime) -> None:
        """Na začátku dne nebo měsíce (a po prvním spuštění) se náklady počítají od současného součtu."""
        for period in PERIODS:
            start = self.period_start.get(period)
            key = period_key(period, now)
            if start is None or start.get("key") != key or start.get("kwh", 0) > self.gas_kwh:
                self.period_start[period] = {"key": key, "kwh": self.gas_kwh}

    def period_usage(self, period: str) -> float | None:
        """Spotřeba (kWh) od začátku dne nebo měsíce."""
        start = self.period_start.get(period)
        return None if start is None else self.gas_kwh - start["kwh"]

    @property
    def cost_available(self) -> bool:
        return self.rate is not None

    # --- životní cyklus -----------------------------------------------------

    async def async_start(self) -> None:
        if data := await self._store.async_load():
            self.run_hours = float(data.get("run_hours", 0.0))
            self.gas_kwh = float(data.get("gas_kwh", 0.0))
            self.last_counter = data.get("last_counter")
            if stamp := data.get("last_counter_time"):
                self.last_counter_time = dt_util.parse_datetime(stamp)
            self.period_start = data.get("period_start", {})
        self.roll_periods(dt_util.now())
        state = self.hass.states.get(self.source)
        if self.counter_mode:
            self.update_counter(counter_hours(state), dt_util.utcnow())
        elif is_heating(state):
            # Doba, kdy HA neběželo, se nepočítá – kotel se bere jako zapnutý od teď.
            self._on_since = dt_util.utcnow()
        self._unsubs.append(async_track_state_change_event(self.hass, [self.source], self._handle_source))
        self._unsubs.append(
            async_track_time_interval(self.hass, self._handle_tick, timedelta(seconds=TICK_SECONDS))
        )
        self._save()

    async def async_stop(self) -> None:
        for unsub in self._unsubs:
            unsub()
        self._unsubs.clear()
        self._flush_running(dt_util.utcnow())
        await self._store.async_save(self._data())

    def current_run_hours(self) -> float:
        """Doba chodu včetně právě probíhajícího topení (pro kalibraci)."""
        if not self.counter_mode:
            self._flush_running(dt_util.utcnow())
        return self.run_hours

    def add_listener(self, listener: Callable[[], None]) -> CALLBACK_TYPE:
        self._listeners.append(listener)
        return lambda: self._listeners.remove(listener)

    # --- události -----------------------------------------------------------

    @callback
    def _handle_source(self, event: Event[EventStateChangedData]) -> None:
        new = event.data["new_state"]
        now = dt_util.utcnow()
        if self.counter_mode:
            self.update_counter(counter_hours(new), now)
        else:
            self._flush_running(now)
            self._on_since = now if is_heating(new) else None
        self._changed()

    @callback
    def _handle_tick(self, _now: datetime) -> None:
        if not self.counter_mode:
            self._flush_running(dt_util.utcnow())
        self._changed()

    def _flush_running(self, now: datetime) -> None:
        """Přičte dobu chodu od posledního bodu a posune bod na teď (jen u vstupu zapnuto/vypnuto)."""
        if self._on_since is not None:
            self.add_hours((now - self._on_since).total_seconds() / 3600)
            self._on_since = now

    def _changed(self) -> None:
        self.roll_periods(dt_util.now())
        self._save()
        for listener in list(self._listeners):
            listener()

    def _data(self) -> dict[str, Any]:
        return {
            "run_hours": self.run_hours,
            "gas_kwh": self.gas_kwh,
            "last_counter": self.last_counter,
            "last_counter_time": self.last_counter_time.isoformat() if self.last_counter_time else None,
            "period_start": self.period_start,
        }

    def _save(self) -> None:
        self._store.async_delay_save(self._data, SAVE_DELAY)
