"""Konstanty integrace Energie domu."""

from __future__ import annotations

DOMAIN = "home_energy_insights"

# Typy zdrojů (moduly). Další (elektřina, voda) přibudou jako nové hodnoty.
CONF_MODULE = "module"
MODULE_GAS_HEATING = "gas_heating"
MODULES = [MODULE_GAS_HEATING]

# Topení plynem
CONF_SOURCE = "source_entity"
CONF_KWH_PER_M3 = "kwh_per_m3"
CONF_RATE = "m3_per_hour"
CONF_PRICE = "price_per_kwh"
CONF_CAL_METER = "cal_meter"
CONF_CAL_HOURS = "cal_hours"
CONF_CAL_TIME = "cal_time"

DEFAULT_KWH_PER_M3 = 10.55
# Nejkratší doba chodu kotle mezi dvěma odečty plynoměru, aby výsledek dával smysl.
CAL_MIN_HOURS = 5.0
# Rezerva pro přírůstek počítadla doby provozu nad uplynulý čas (počítadla se čtou s prodlevou);
# větší přírůstek je skok (chyba počítadla) a nezapočítá se.
COUNTER_MARGIN_HOURS = 0.25
# Jak často se během chodu kotle přičítá čas (s).
TICK_SECONDS = 60
# Uložení stavu na disk nejpozději po (s); při vypnutí HA se uloží hned.
SAVE_DELAY = 60
STORAGE_VERSION = 1
