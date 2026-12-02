# Přispívání

Díky, že chcete pomoct! Integrace má být použitelná pro kohokoli, proto nesmí záviset na
konkrétním zařízení – vstupem jsou vždy entity, které si uživatel vybere v nastavení.

## Pravidla

- **Žádné osobní údaje** v kódu, testech, issue ani logu: jména, adresy, poloha, IP adresy,
  názvy entit z vlastního Home Assistantu. V příkladech používejte obecné názvy
  (`binary_sensor.kotel`).
- Nový modul (elektřina, voda…) přidejte jako další volbu v `MODULES` a vlastní soubor s logikou.
- Kód a komentáře jsou česky, překlady v `translations/cs.json` i `en.json`.
- Každá změna chování má test v `tests/`.

## Testy

```
pip install -r requirements_test.txt
python -m pytest
```

Testy spouští skutečné jádro Home Assistantu
([pytest-homeassistant-custom-component](https://github.com/MatthewFlamm/pytest-homeassistant-custom-component)).

## Commity

Zprávy commitů používají [Conventional Commits](https://www.conventionalcommits.org/cs/):

```
feat: denostupně z venkovního čidla
fix: náklady se po půlnoci nevynulovaly
docs: postup kalibrace
```

| Typ | Kdy | Ve vydání |
|---|---|---|
| `feat` | nová funkce | zvýší verzi 0.x → 0.(x+1) |
| `fix` | oprava chyby | zvýší poslední číslo verze |
| `docs` | dokumentace | jen v CHANGELOGu |
| `refactor`, `ci`, `chore`, `test` | úpravy bez změny chování | ne |

Nekompatibilní změnu (např. jiné `entity_id`) označte `feat!:` nebo řádkem
`BREAKING CHANGE:` v těle zprávy.

## Vydání

Vydání jsou automatická ([release-please](https://github.com/googleapis/release-please)):
z commitů na `main` se průběžně připravuje pull request s novou verzí a CHANGELOGem.
Jeho sloučením vznikne tag `vX.Y.Z`, GitHub Release a balíček `home_energy_insights.zip`,
který si stáhne HACS. Verze v `manifest.json` se zvyšuje sama – neměňte ji ručně.

## Kontrola

Každý push projde testy, kontrolou [hassfest](https://developers.home-assistant.io/blog/2020/04/16/hassfest/)
a [HACS](https://hacs.xyz/docs/publish/action). Před pull requestem prosím vyzkoušejte změnu
ve vlastním Home Assistantu.
