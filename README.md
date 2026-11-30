# Mines — Elyzium

Shared mine tunnel with ore zones, pickaxe upgrades, enchantments, events and a lift.

> 🇺🇦 Спільна шахта: поверхи руди, прокачка кирки і PvP на нижніх рівнях

Part of the **Elyzium Network** plugin set by Timoxa Craft Studio (Minecraft Bedrock, [Endstone](https://github.com/EndstoneMC/endstone)).

## Features
- 7 zones from coal to diamonds, PvP in lower zones
- Quota + price to unlock the next zone
- Efficiency and Fortune for the mine pickaxe
- Mine events (Ore Vein, Mining Rush, Rich Seam)
- Golem miner NPC

## Install
1. Download `endstone_mines-1.0.0-py3-none-any.whl` from the latest **Release** of this repo.
2. Put the `.whl` file into the `plugins/` folder of your Endstone server.
3. Restart the server. The config appears in `plugins/mines/config.toml` (the plugin data folder) on first start.

Requirements: Endstone 0.11+, Bedrock Dedicated Server 1.26.60+, Python 3.10+.

### Works with
- elyzium-economy (optional, extra features)

## Commands
- `/mine`
- `/mine create [mode: str]`
- `/mine npc`
- `/mine delete`
- `/mine rebuild`
- `/mine lift`

## Permissions
| Permission | Description | Default |
|---|---|---|
| `mines.use` | Кирка, шахтар і свій прогрес | True |
| `mines.admin` | Поставити, перебудувати шахту і шахтаря | False |

## Languages
Texts are lang keys `ely.*`: Ukrainian for players whose game is in Ukrainian, English for everyone else. Server-side texts come from the bundled `lang.json`; forms and chat texts sent as translatable keys need the **Elyzium Texts** resource pack (repo `elyzium-i18n`, or the `elyzium-leaderboards-pack` RP).
## Notes
The miner NPC model is in the **elyzium-leaderboards-pack**. Uses elyzium-economy.

## Build from source
```bash
pip install build
python -m build --wheel
```
The wheel is written to `dist/`.

---
Private repository of Timoxa Craft Studio. Version 1.0.0.
