"""Energie domu – spotřeba a náklady na energie v domácnosti (zatím topení plynem)."""

from __future__ import annotations

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers.storage import Store

from .const import CONF_KWH_PER_M3, CONF_RATE, CONF_SOURCE, DEFAULT_KWH_PER_M3, DOMAIN, STORAGE_VERSION
from .tracker import GasHeatingTracker

PLATFORMS = [Platform.SENSOR]

type HomeEnergyConfigEntry = ConfigEntry[GasHeatingTracker]


async def async_setup_entry(hass: HomeAssistant, entry: HomeEnergyConfigEntry) -> bool:
    tracker = GasHeatingTracker(
        hass,
        entry.entry_id,
        entry.data[CONF_SOURCE],
        entry.options.get(CONF_RATE),
        entry.options.get(CONF_KWH_PER_M3, DEFAULT_KWH_PER_M3),
    )
    await tracker.async_start()
    entry.runtime_data = tracker
    # Změna voleb (cena, kalibrace) integraci znovu načte; součty zůstanou.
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
    """Při odebrání integrace se smaže i uložený stav."""
    await Store(hass, STORAGE_VERSION, f"{DOMAIN}.{entry.entry_id}").async_remove()
