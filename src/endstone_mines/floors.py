from collections.abc import Mapping
from dataclasses import dataclass

CURRENCIES = ("iron", "gold", "diamond")

# Квота і ціна на поверсі — умова, щоб відкрити поверх нижче.
_DEFAULTS = (
    {
        "id": "coal",
        "name": "Вугілля",
        "ore": "minecraft:coal_ore",
        "drop": "minecraft:coal",
        "drop_name": "вугілля",
        "density": 35,
        "respawn_seconds": 300,
        "pvp": False,
        "quota": 128,
        "cost_currency": "iron",
        "cost_amount": 64,
        "pickaxe": "minecraft:wooden_pickaxe",
    },
    {
        "id": "copper",
        "name": "Мідь",
        "ore": "minecraft:copper_ore",
        "drop": "minecraft:raw_copper",
        "drop_name": "міді",
        "density": 28,
        "respawn_seconds": 300,
        "pvp": False,
        "quota": 96,
        "cost_currency": "iron",
        "cost_amount": 128,
        "pickaxe": "minecraft:stone_pickaxe",
    },
    {
        "id": "iron",
        "name": "Залізо",
        "ore": "minecraft:iron_ore",
        "drop": "minecraft:raw_iron",
        "drop_name": "залізної руди",
        "density": 18,
        "respawn_seconds": 300,
        "pvp": True,
        "quota": 64,
        "cost_currency": "gold",
        "cost_amount": 32,
        "pickaxe": "minecraft:iron_pickaxe",
    },
    {
        "id": "gold",
        "name": "Золото",
        "ore": "minecraft:gold_ore",
        "drop": "minecraft:raw_gold",
        "drop_name": "золотої руди",
        "density": 10,
        "respawn_seconds": 300,
        "pvp": True,
        "quota": 48,
        "cost_currency": "gold",
        "cost_amount": 64,
        "pickaxe": "minecraft:golden_pickaxe",
    },
    {
        "id": "redstone",
        "name": "Редстоун",
        "ore": "minecraft:redstone_ore",
        "drop": "minecraft:redstone",
        "drop_name": "редстоуну",
        "density": 10,
        "respawn_seconds": 300,
        "pvp": True,
        "quota": 64,
        "cost_currency": "diamond",
        "cost_amount": 16,
        "pickaxe": "minecraft:diamond_pickaxe",
    },
    {
        "id": "emerald",
        "name": "Смарагд",
        "ore": "minecraft:emerald_ore",
        "drop": "minecraft:emerald",
        "drop_name": "смарагдів",
        "density": 5,
        "respawn_seconds": 300,
        "pvp": True,
        "quota": 24,
        "cost_currency": "diamond",
        "cost_amount": 32,
        "pickaxe": "minecraft:diamond_pickaxe",
    },
    {
        "id": "diamond",
        "name": "Діаманти",
        "ore": "minecraft:diamond_ore",
        "drop": "minecraft:diamond",
        "drop_name": "діамантів",
        "density": 3,
        "respawn_seconds": 300,
        "pvp": True,
        "quota": 0,
        "cost_currency": "diamond",
        "cost_amount": 0,
        "pickaxe": "minecraft:netherite_pickaxe",
    },
)


def _int(value, default: int, minimum: int, maximum: int | None = None) -> int:
    try:
        number = int(value)
    except (TypeError, ValueError):
        number = default
    number = max(minimum, number)
    if maximum is not None:
        number = min(maximum, number)
    return number


def _text(value, default: str) -> str:
    text = str(value or "").strip()
    return text or default


def _block(value, default: str) -> str:
    text = _text(value, default)
    if ":" not in text:
        text = "minecraft:" + text
    return text


@dataclass(frozen=True)
class Floor:
    id: str
    name: str
    ore: str
    drop: str
    drop_name: str
    density: int
    respawn_seconds: int
    pvp: bool
    quota: int
    cost_currency: str
    cost_amount: int
    pickaxe: str
    ores: int = 0  # how many ore blocks the zone keeps in the tunnel (0 = density * 4, like the old 20x20 floor)

    @property
    def target(self) -> int:
        return self.ores if self.ores > 0 else max(1, round(self.density * 4))

    @classmethod
    def from_dict(cls, raw: dict, fallback: dict) -> "Floor":
        currency = _text(raw.get("cost_currency"), fallback["cost_currency"]).lower()
        if currency not in CURRENCIES:
            currency = fallback["cost_currency"]
        return cls(
            id=_text(raw.get("id"), fallback["id"]),
            name=_text(raw.get("name"), fallback["name"]),
            ore=_block(raw.get("ore"), fallback["ore"]),
            drop=_block(raw.get("drop"), fallback["drop"]),
            drop_name=_text(raw.get("drop_name"), fallback["drop_name"]),
            density=_int(raw.get("density"), fallback["density"], 0, 100),
            respawn_seconds=_int(raw.get("respawn_seconds"), fallback["respawn_seconds"], 1),
            pvp=bool(raw.get("pvp", fallback["pvp"])),
            quota=_int(raw.get("quota"), fallback["quota"], 0),
            cost_currency=currency,
            cost_amount=_int(raw.get("cost_amount"), fallback["cost_amount"], 0),
            pickaxe=_block(raw.get("pickaxe"), fallback["pickaxe"]),
            ores=_int(raw.get("ores"), 0, 0, 5000),
        )


def load_floors(config: dict) -> list[Floor]:
    raw = list(config.get("floors") or [])
    floors: list[Floor] = []
    for index, fallback in enumerate(_DEFAULTS):
        row = raw[index] if index < len(raw) and isinstance(raw[index], Mapping) else {}
        floors.append(Floor.from_dict(row, fallback))
    return floors
