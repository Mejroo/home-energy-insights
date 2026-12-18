# Energie domu pro Home Assistant

[![Marketplace](https://img.shields.io/badge/Marketplace-vlastní%20repozitář-41BDF5.svg)](https://my.home-assistant.io/redirect/marketplace_repository/?owner=Mejroo&repository=home-energy-insights&category=integration)
[![Vydání](https://img.shields.io/github/v/release/Mejroo/home-energy-insights)](https://github.com/Mejroo/home-energy-insights/releases)
[![Kontrola](https://github.com/Mejroo/home-energy-insights/actions/workflows/validate.yml/badge.svg)](https://github.com/Mejroo/home-energy-insights/actions/workflows/validate.yml)
[![Licence](https://img.shields.io/github/license/Mejroo/home-energy-insights)](LICENSE)

> ⚠️ **BETA** – integrace je v aktivním vývoji. Výpočty jsou odhad z doby chodu spotřebiče, ne
> měření. Používáte ji na vlastní riziko.

## Popis

Integrace ukazuje, kolik energie a peněz domácnost spotřebuje, a to i bez chytrého měřiče.
Nezávisí na konkrétním zařízení: vstupem jsou libovolné entity, které už v Home Assistantu máte
(termostat, relé kotle, počítadlo hodin provozu).

Je rozdělená na **moduly** – v Home Assistantu přidáte zdroj, který chcete sledovat:

- **Měřič s odhadem** – plynoměr, elektroměr nebo vodoměr, ze kterého zapisujete ruční odečty,
- **Topení plynem** – spotřeba plynu z doby chodu kotle.

Integrace nic neovládá a nikam se nepřipojuje; jen počítá z hodnot v Home Assistantu.

## Funkce

### Měřič s odhadem

Pro měřiče, které čtete ručně. Stav měřiče mezi odečty roste podle trendu, takže grafy,
`utility_meter` i Energetický panel ukazují průběžnou spotřebu místo nuly a jednoho velkého skoku
v den odečtu.

| Entita | Popis |
|---|---|
| Stav (odhad) | stav měřiče teď; roste plynule a nikdy neklesá ani neskáče – hodí se pro `utility_meter` |
| Náklady dnes, Náklady tento měsíc | jen když je zadaná cena za jednotku |

Integrace navíc zapisuje vlastní **statistiku pro Energetický panel** (`home_energy_insights:meter_…`,
název podle měřiče).

Jak to počítá:

- **Trend** je průměrná spotřeba mezi posledními odečty (aspoň za 7 dní, pokud jsou k dispozici).
  Z odečtů vzdálených méně než den se trend nepočítá; do té doby stav stojí na posledním odečtu.
- S **hnací entitou** (např. `binary_sensor` kotle u plynu) roste odhad jen ve chvíli, kdy je zapnutá,
  a trend se počítá na hodinu jejího chodu. Bez ní roste rovnoměrně v čase.
- Po **novém odečtu**:
  - entita *Stav (odhad)* rozdíl dožene pozvolna, zhruba do jednoho dne, bez skoku,
  - statistika pro Energetický panel se od minulého odečtu **zpětně přepíše**, aby přesně
    seděla s oběma odečty. Rozdíl se rozdělí podle průběhu odhadu, u plynu s kotlem tedy do hodin,
    kdy kotel topil.
- Hodnota **menší** než poslední odečet se bere jako oprava překlepu v posledním odečtu.
- Při **prvním spuštění** se z historie Home Assistantu načtou dřívější odečty (až rok zpět)
  a statistika se mezi nimi dopočítá rovnoměrně. U nejstaršího nalezeného stavu není jasné,
  kdy vznikl (historie mohla začít až restartem HA), proto se od něj trend ani statistika
  nepočítá. Starší odečty lze doplnit z dlouhodobých statistik jiného senzoru, který stav
  měřiče ukazoval (např. dřívější šablonová kopie) – pole *Historie odečtů ze statistik*.

Do Energetického panelu přidejte statistiku měřiče (ne entitu *Stav (odhad)*). Entita nemá
dlouhodobé statistiky záměrně: rozdíl po odečtu dohání postupně, takže by se v panelu
započítal dvakrát.

### Topení plynem

Spotřeba plynu se odhaduje z doby chodu kotle: *hodiny chodu × spotřeba kotle (m³/h) ×
výhřevnost (kWh/m³)*. Spotřebu kotle zjistíte kalibrací podle plynoměru (viz níže), nebo ji
zadáte ručně.

| Entita | Popis |
|---|---|
| Doba chodu kotle | hodiny, kdy kotel topil; integrace si je počítá sama ze vstupní entity |
| Spotřeba plynu | kWh (v atributu i m³); jde přidat do **Energetického panelu** jako spotřeba plynu |
| Náklady dnes | kolik stálo topení od půlnoci (jen když je zadaná cena) |
| Náklady tento měsíc | kolik stálo topení od začátku měsíce (jen když je zadaná cena) |

Jako vstup (**Kotel**) poslouží:

- **binární senzor, spínač nebo pomocník** – zapnuto = kotel topí,
- **termostat** (`climate`) – topí, když hlásí, že právě topí (`hvac_action: heating`),
- **senzor doby provozu** v hodinách, minutách, sekundách nebo dnech – přičítá se jen přírůstek;
  když se počítadlo vynuluje, počítá se dál od nové hodnoty. Přírůstek větší, než kolik od
  posledního čtení uplynulo času, je chyba počítadla a nezapočítá se (zapíše se varování do logu).

Pokud máte na výběr, je přesnější **binární senzor sepnutí kotle** – počítadla provozu se často
aktualizují jen po celých minutách nebo hodinách.

Doba, kdy Home Assistant neběžel, se nezapočítá. Součty přežijí restart.

## Instalace

### Marketplace (Home Assistant 2026.11 a novější, doporučeno)

Od verze 2026.11 má Home Assistant vestavěný **Marketplace** (**Nastavení → Marketplace**),
který nahradil HACS a převzal i jeho repozitáře.

[![Otevřít v Marketplace](https://my.home-assistant.io/badges/marketplace_repository.svg)](https://my.home-assistant.io/redirect/marketplace_repository/?owner=Mejroo&repository=home-energy-insights&category=integration)

1. Klikněte na tlačítko výše. Marketplace nabídne přidání repozitáře jako vlastního
   (vyžaduje propojení s GitHubem).

   Nebo ručně: **Nastavení → Marketplace → ⋮ → Add from a GitHub link** a vložte
   `https://github.com/Mejroo/home-energy-insights`.
2. Nainstalujte **Energie domu**. Integrace se nastavuje v uživatelském rozhraní, takže se
   načte bez restartu a hned nabídne nastavení.

### HACS (Home Assistant do verze 2026.10)

[![Otevřít v HACS](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=Mejroo&repository=home-energy-insights&category=integration)

Nebo ručně:

1. Otevřete **HACS** v Home Assistantu.
2. Vpravo nahoře **⋮ → Vlastní repozitáře**.
3. Přidejte `https://github.com/Mejroo/home-energy-insights` s typem **Integrace**.
4. Vyhledejte **Energie domu** a klikněte na **Stáhnout**.
5. Restartujte Home Assistant.

### Ručně

1. Stáhněte `home_energy_insights.zip` z posledního [vydání](https://github.com/Mejroo/home-energy-insights/releases).
2. Rozbalte ho do `config/custom_components/home_energy_insights/`.
3. Restartujte Home Assistant.

## Nastavení

[![Přidat integraci](https://my.home-assistant.io/badges/config_flow_start.svg)](https://my.home-assistant.io/redirect/config_flow_start/?domain=home_energy_insights)

### Měřič s odhadem

1. Vytvořte pomocníka **Číslo** (`input_number`, režim vstupního pole), do kterého budete zapisovat
   stav měřiče. Stačí i jakýkoli jiný senzor nebo entita `number` se stavem měřiče.
2. **Nastavení → Zařízení a služby → Přidat integraci → Energie domu → Měřič s odhadem**.
3. Zadejte název, druh (plyn m³, elektřina kWh, voda m³), entitu s odečtem a nepovinně
   senzor s historií odečtů ve statistikách, hnací entitu a cenu za jednotku.
4. V **Nastavení → Panely → Energie** přidejte statistiku se stejným názvem jako měřič.

Pro každý měřič přidejte integraci znovu. Hnací entitu a cenu jde změnit v **Konfigurovat**.

### Topení plynem

1. **Nastavení → Zařízení a služby → Přidat integraci**.
2. Vyhledejte **Energie domu** a vyberte **Topení plynem**.
3. Vyberte entitu kotle a doplňte:
   - **Výhřevnost plynu** – najdete ji na vyúčtování (spalné teplo), obvykle kolem 10,55 kWh/m³.
   - **Spotřeba kotle** (m³/h) – nepovinná, když ji zjistíte kalibrací.
   - **Cena plynu za kWh** – celková cena včetně distribuce a DPH v měně Home Assistantu.
     Bez ceny se náklady nepočítají.

Hodnoty jde kdykoli změnit v **Konfigurovat → Nastavení**. Změna ceny nebo spotřeby kotle se
projeví jen u nové spotřeby; dosavadní součty zůstanou.

#### Kalibrace podle plynoměru

1. **Konfigurovat → Kalibrace podle plynoměru** a zapište stav plynoměru (m³). Uloží se výchozí bod.
2. Až kotel poběží aspoň 5 hodin, zapište další stav plynoměru. Integrace spočítá, kolik m³ kotel
   spotřebuje za hodinu chodu, a od té chvíle s tím počítá.
3. Každý odečet je zároveň výchozím bodem další kalibrace, takže ji můžete průběžně zpřesňovat.

Čím delší doba mezi odečty, tím přesnější výsledek. Plyn by mezitím neměl používat nic jiného
(sporák, ohřev vody), nebo jen málo.

### Energetický panel

**Nastavení → Panely → Energie → Spotřeba plynu → Přidat zdroj plynu** a vyberte entitu
**Spotřeba plynu**. Cenu tam můžete zadat znovu, nebo nechat náklady počítat jen v této integraci.

## Omezení

- Odhad počítá s tím, že kotel při chodu spaluje stále stejně plynu. Modulační kotle spalují
  podle potřeby různě, kalibrace proto dává průměr.
- Ohřev teplé vody kotlem se započítá, jen když ho vstupní entita hlásí jako chod kotle.
- Náklady jsou bez stálých plateb (měsíční paušál).

## Plánované funkce

- efektivita topení podle venkovní teploty (denostupně, spotřeba na denostupeň),
- útlum topení podle přítomnosti,
- detekce otevřeného okna,
- rozpad spotřeby elektřiny podle měřených spotřebičů.

Nápad nebo chyba? Založte [issue](https://github.com/Mejroo/home-energy-insights/issues),
postup pro přispěvatele je v [CONTRIBUTING.md](CONTRIBUTING.md).

## Vydání

Přehled změn je v [CHANGELOG.md](CHANGELOG.md), balíčky ke stažení ve
[vydáních](https://github.com/Mejroo/home-energy-insights/releases).

## Upozornění

Jde o komunitní integraci. Výpočty jsou orientační a nenahrazují vyúčtování dodavatele.

Licence [MIT](LICENSE).
