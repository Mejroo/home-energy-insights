"""Přidání zdroje energie (zatím Topení plynem) a volby: cena, výhřevnost a kalibrace podle plynoměru."""

from __future__ import annotations

from typing import Any

import voluptuous as vol

from homeassistant.config_entries import ConfigEntry, ConfigFlow, ConfigFlowResult, OptionsFlow
from homeassistant.const import CONF_NAME
from homeassistant.core import callback
from homeassistant.helpers import selector
from homeassistant.util import dt as dt_util

from .const import (
    CAL_MIN_HOURS,
    CONF_CAL_HOURS,
    CONF_CAL_METER,
    CONF_CAL_TIME,
    CONF_DRIVER,
    CONF_HISTORY,
    CONF_KIND,
    CONF_KWH_PER_M3,
    CONF_MODULE,
    CONF_PRICE,
    CONF_RATE,
    CONF_READING,
    CONF_SOURCE,
    CONF_UNIT_PRICE,
    DEFAULT_KWH_PER_M3,
    DOMAIN,
    METER_KINDS,
    MODULE_GAS_HEATING,
    MODULE_METER,
    MODULES,
)
from .tracker import UNIT_TO_HOURS

CONF_METER = "meter_reading"
SOURCE_DOMAINS = ["binary_sensor", "switch", "input_boolean", "climate", "sensor"]
READING_DOMAINS = ["input_number", "number", "sensor"]
DRIVER_DOMAINS = ["binary_sensor", "switch", "input_boolean", "climate"]


def _meter_fields(values: dict[str, Any]) -> dict[Any, Any]:
    """Hnací entita a cena za jednotku – společné pro přidání měřiče i volby."""
    return {
        vol.Optional(CONF_DRIVER, description={"suggested_value": values.get(CONF_DRIVER)}): selector.EntitySelector(
            selector.EntitySelectorConfig(domain=DRIVER_DOMAINS)
        ),
        vol.Optional(CONF_UNIT_PRICE, description={"suggested_value": values.get(CONF_UNIT_PRICE)}): _number(
            0, 1000, "any", "/jednotka"
        ),
    }
OPTIONAL_KEYS = (CONF_RATE, CONF_PRICE, CONF_DRIVER, CONF_UNIT_PRICE, CONF_HISTORY)


def _number(minimum: float, maximum: float, step: float | str, unit: str) -> selector.NumberSelector:
    return selector.NumberSelector(
        selector.NumberSelectorConfig(
            min=minimum, max=maximum, step=step, unit_of_measurement=unit, mode=selector.NumberSelectorMode.BOX
        )
    )


def _settings_fields(values: dict[str, Any]) -> dict[Any, Any]:
    """Výhřevnost, spotřeba kotle (m³/h) a cena – společné pro přidání i volby."""
    return {
        vol.Required(CONF_KWH_PER_M3, default=values.get(CONF_KWH_PER_M3, DEFAULT_KWH_PER_M3)): _number(
            5, 15, 0.01, "kWh/m³"
        ),
        vol.Optional(CONF_RATE, description={"suggested_value": values.get(CONF_RATE)}): _number(
            0.01, 20, "any", "m³/h"
        ),
        vol.Optional(CONF_PRICE, description={"suggested_value": values.get(CONF_PRICE)}): _number(
            0, 100, "any", "/kWh"
        ),
    }


def _clean(values: dict[str, Any]) -> dict[str, Any]:
    """Nevyplněná nepovinná pole se z voleb odeberou (např. smazaná cena)."""
    return {k: v for k, v in values.items() if not (k in OPTIONAL_KEYS and v is None)}


class HomeEnergyConfigFlow(ConfigFlow, domain=DOMAIN):
    VERSION = 1

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlow:
        return HomeEnergyOptionsFlow()

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        return self.async_show_menu(step_id="user", menu_options=MODULES)

    async def async_step_meter(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Měřič s odhadem: entita s ručním odečtem, druh a volitelně hnací entita a cena."""
        if user_input is not None:
            reading = user_input[CONF_READING]
            await self.async_set_unique_id(f"{MODULE_METER}_{reading}")
            self._abort_if_unique_id_configured()
            return self.async_create_entry(
                title=user_input[CONF_NAME],
                data=_clean(
                    {
                        CONF_MODULE: MODULE_METER,
                        CONF_KIND: user_input[CONF_KIND],
                        CONF_READING: reading,
                        CONF_HISTORY: user_input.get(CONF_HISTORY),
                    }
                ),
                options=_clean({k: user_input.get(k) for k in (CONF_DRIVER, CONF_UNIT_PRICE)}),
            )
        schema = vol.Schema(
            {
                vol.Required(CONF_NAME): str,
                vol.Required(CONF_KIND, default="gas"): selector.SelectSelector(
                    selector.SelectSelectorConfig(options=list(METER_KINDS), translation_key="kind")
                ),
                vol.Required(CONF_READING): selector.EntitySelector(
                    selector.EntitySelectorConfig(domain=READING_DOMAINS)
                ),
                vol.Optional(CONF_HISTORY): selector.EntitySelector(selector.EntitySelectorConfig(domain="sensor")),
                **_meter_fields({}),
            }
        )
        return self.async_show_form(step_id="meter", data_schema=schema)

    async def async_step_gas_heating(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            source = user_input[CONF_SOURCE]
            state = self.hass.states.get(source)
            unit = state.attributes.get("unit_of_measurement") if state else None
            if source.startswith("sensor.") and unit is not None and unit not in UNIT_TO_HOURS:
                errors[CONF_SOURCE] = "not_duration"
            else:
                await self.async_set_unique_id(f"{MODULE_GAS_HEATING}_{source}")
                self._abort_if_unique_id_configured()
                options = _clean({k: user_input.get(k) for k in (CONF_KWH_PER_M3, *OPTIONAL_KEYS)})
                return self.async_create_entry(
                    title=user_input[CONF_NAME],
                    data={CONF_MODULE: MODULE_GAS_HEATING, CONF_SOURCE: source},
                    options=options,
                )
        schema = vol.Schema(
            {
                vol.Required(CONF_NAME, default="Topení plynem"): str,
                vol.Required(CONF_SOURCE): selector.EntitySelector(
                    selector.EntitySelectorConfig(domain=SOURCE_DOMAINS)
                ),
                **_settings_fields({}),
            }
        )
        return self.async_show_form(
            step_id="gas_heating", data_schema=self.add_suggested_values_to_schema(schema, user_input), errors=errors
        )


class HomeEnergyOptionsFlow(OptionsFlow):
    """Volby Topení plynem: nastavení a kalibrace spotřeby kotle podle plynoměru."""

    _result: dict[str, Any]

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if self.config_entry.data.get(CONF_MODULE) == MODULE_METER:
            return await self.async_step_meter_settings()
        return self.async_show_menu(step_id="init", menu_options=["settings", "calibration"])

    async def async_step_meter_settings(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Měřič: hnací entita a cena; vymazané pole se odebere."""
        if user_input is not None:
            return self.async_create_entry(data=_clean(user_input))
        return self.async_show_form(
            step_id="meter_settings", data_schema=vol.Schema(_meter_fields(dict(self.config_entry.options)))
        )

    async def async_step_settings(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        options = self.config_entry.options
        if user_input is not None:
            # Vymazané nepovinné pole ve formuláři chybí – hodnota se z voleb odebere.
            data = {k: v for k, v in options.items() if k not in OPTIONAL_KEYS}
            return self.async_create_entry(data=_clean({**data, **user_input}))
        return self.async_show_form(step_id="settings", data_schema=vol.Schema(_settings_fields(dict(options))))

    async def async_step_calibration(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Odečet plynoměru: první uloží výchozí bod, další spočítá spotřebu kotle za hodinu chodu."""
        options = self.config_entry.options
        tracker = getattr(self.config_entry, "runtime_data", None)
        hours = tracker.current_run_hours() if tracker is not None else None
        errors: dict[str, str] = {}
        if user_input is not None:
            meter = float(user_input[CONF_METER])
            start_meter = options.get(CONF_CAL_METER)
            start_hours = options.get(CONF_CAL_HOURS)
            point = {CONF_CAL_METER: meter, CONF_CAL_HOURS: hours and round(hours, 4), CONF_CAL_TIME: dt_util.now().isoformat()}
            if hours is None:
                errors["base"] = "not_loaded"
            elif start_meter is None or start_hours is None or meter <= start_meter or hours < start_hours:
                # Začátek kalibrace (nebo neplatný předchozí bod, např. po výměně plynoměru).
                self._result = {**options, **point}
                return await self.async_step_started()
            elif hours - start_hours < CAL_MIN_HOURS:
                errors["base"] = "too_short"
            else:
                rate = (meter - start_meter) / (hours - start_hours)
                self._result = {**options, **point, CONF_RATE: round(rate, 4)}
                return await self.async_step_done()
        start = "–"
        if options.get(CONF_CAL_METER) is not None:
            when = options.get(CONF_CAL_TIME, "")[:16].replace("T", " ")
            start = f"{options[CONF_CAL_METER]} m³ ({when})"
        elapsed = "–"
        if hours is not None and options.get(CONF_CAL_HOURS) is not None:
            elapsed = f"{hours - options[CONF_CAL_HOURS]:.1f}"
        schema = vol.Schema({vol.Required(CONF_METER): _number(0, 9999999, "any", "m³")})
        return self.async_show_form(
            step_id="calibration",
            data_schema=schema,
            errors=errors,
            description_placeholders={"start": start, "hours": elapsed, "min_hours": f"{CAL_MIN_HOURS:g}"},
        )

    async def async_step_started(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if user_input is not None:
            return self.async_create_entry(data=self._result)
        return self.async_show_form(step_id="started", data_schema=vol.Schema({}))

    async def async_step_done(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if user_input is not None:
            return self.async_create_entry(data=self._result)
        rate = self._result[CONF_RATE]
        kwh = self._result.get(CONF_KWH_PER_M3, DEFAULT_KWH_PER_M3)
        return self.async_show_form(
            step_id="done",
            data_schema=vol.Schema({}),
            description_placeholders={"rate": f"{rate:.3f}", "kw": f"{rate * kwh:.1f}"},
        )
