"""Energie domu – spotřeba a náklady na energie v domácnosti."""

from __future__ import annotations

from homeassistant.components.recorder import get_instance
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers.storage import Store

from .const import (
    CONF_DRIVER,
    CONF_HISTORY,
    CONF_KIND,
    CONF_KWH_PER_M3,
    CONF_MODULE,
    CONF_RATE,
    CONF_READING,
    CONF_SOURCE,
    DEFAULT_KWH_PER_M3,
    DOMAIN,
    METER_KINDS,
    MODULE_METER,
    STORAGE_VERSION,
)
from .meter import MeterTracker
from .tracker import GasHeatingTracker

PLATFORMS = [Platform.SENSOR]

type HomeEnergyConfigEntry = ConfigEntry[GasHeatingTracker | MeterTracker]


async def async_setup_entry(hass: HomeAssistant, entry: HomeEnergyConfigEntry) -> bool:
    tracker: GasHeatingTracker | MeterTracker
    if entry.data.get(CONF_MODULE) == MODULE_METER:
        kind = METER_KINDS[entry.data[CONF_KIND]]
        tracker = MeterTracker(
            hass,
            entry.entry_id,
            entry.title,
            entry.data[CONF_READING],
            entry.options.get(CONF_DRIVER),
            kind["unit"],
            kind["unit_class"],
            entry.data.get(CONF_HISTORY),
        )
    else:
        tracker = GasHeatingTracker(
            hass,
            entry.entry_id,
            entry.data[CONF_SOURCE],
            entry.options.get(CONF_RATE),
            entry.options.get(CONF_KWH_PER_M3, DEFAULT_KWH_PER_M3),
        )
    await tracker.async_start()
    entry.runtime_data = tracker
    # Změna voleb (cena, kalibrace, hnací entita) integraci znovu načte; součty zůstanou.
    entry.async_on_unload(entry.add_update_listener(_async_options_updated))
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def _async_options_updated(hass: HomeAssistant, entry: HomeEnergyConfigEntry) -> None:
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass: HomeAssistant, entry: HomeEnergyConfigEntry) -> bool:
    unloaded = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unloaded:
        await entry.runtime_data.async_stop()
    return unloaded


async def async_remove_entry(hass: HomeAssistant, entry: HomeEnergyConfigEntry) -> None:
    """Při odebrání integrace se smaže uložený stav i statistika měřiče."""
    await Store(hass, STORAGE_VERSION, f"{DOMAIN}.{entry.entry_id}").async_remove()
    if entry.data.get(CONF_MODULE) == MODULE_METER:
        get_instance(hass).async_clear_statistics([f"{DOMAIN}:meter_{entry.entry_id.lower()}"])
