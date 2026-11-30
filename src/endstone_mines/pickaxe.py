from endstone import Player
from endstone.inventory import ItemStack

from .floors import Floor
from .i18n import lang_of, text


def floor_name(floor, lang: str = "uk") -> str:
    """Zone name: Ukrainian from config.toml, other languages from the lang files (ely.mines.floor.<id>)."""
    if lang == "uk":
        return floor.name
    key = f"ely.mines.floor.{floor.id}"
    value = text(lang, key)
    return floor.name if value == key else value


def drop_name(floor, lang: str = "uk") -> str:
    if lang == "uk":
        return floor.drop_name
    key = f"ely.mines.floor.{floor.id}.drop"
    value = text(lang, key)
    return floor.drop_name if value == key else value

MARK = "§0mines"
_HAND_SLOTS = ("item_in_off_hand", "helmet", "chestplate", "leggings", "boots")


def _lore(item: ItemStack) -> list[str]:
    try:
        meta = item.item_meta
        if not meta.has_lore:
            return []
        return [str(line) for line in (meta.lore or [])]
    except Exception:
        return []


def is_pickaxe(item: ItemStack | None) -> bool:
    if item is None:
        return False
    return MARK in _lore(item)


ROMAN = {1: "I", 2: "II", 3: "III", 4: "IV", 5: "V"}
ENCHANT_IDS = {"efficiency": "minecraft:efficiency", "fortune": "minecraft:fortune"}
ENCHANT_NAMES = {"efficiency": "Ефективність", "fortune": "Удача"}
ENCHANT_NAMES_EN = {"efficiency": "Efficiency", "fortune": "Fortune"}


def enchant_name(key: str, lang: str = "uk") -> str:
    return (ENCHANT_NAMES if lang == "uk" else ENCHANT_NAMES_EN).get(key, key)


def make_pickaxe(floor: Floor, enchants: dict[str, int] | None = None, lang: str = "uk") -> ItemStack:
    item = ItemStack(floor.pickaxe, 1)
    meta = item.item_meta
    meta.display_name = text(lang, "ely.mines.pickaxe.name")
    lore = [text(lang, "ely.mines.pickaxe.level", floor_name(floor, lang))]
    for key, level in (enchants or {}).items():
        if level <= 0:
            continue
        lore.append(f"§7{enchant_name(key, lang)}: §f{ROMAN.get(level, level)}")
        try:
            meta.add_enchant(ENCHANT_IDS[key], level, True)
        except Exception:
            pass  # the lore line still shows it; fortune itself is applied by the plugin
    lore.append(MARK)
    meta.lore = lore
    meta.is_unbreakable = True
    item.set_item_meta(meta)
    return item


def _item_id(item: ItemStack) -> str:
    kind = item.type
    raw = getattr(kind, "id", None)
    text = str(raw or kind)
    if ":" not in text:
        text = "minecraft:" + text
    return text


def has_room(player: Player, item_id: str) -> bool:
    inventory = player.inventory
    try:
        empty = inventory.first_empty
        if empty is not None and int(empty) >= 0:
            return True
    except Exception:
        pass
    for index in range(inventory.size):
        item = inventory.get_item(index)
        if item is None:
            return True
        try:
            if _item_id(item) == item_id and item.amount < item.max_stack_size:
                return True
        except Exception:
            continue
    return False


def count_pickaxes(player: Player) -> int:
    inventory = player.inventory
    found = 0
    for index in range(inventory.size):
        if is_pickaxe(inventory.get_item(index)):
            found += 1
    for name in _HAND_SLOTS:
        if is_pickaxe(getattr(inventory, name, None)):
            found += 1
    return found


def strip_pickaxes(player: Player) -> int:
    inventory = player.inventory
    removed = 0
    for index in range(inventory.size):
        if is_pickaxe(inventory.get_item(index)):
            inventory.clear(index)
            removed += 1
    for name in _HAND_SLOTS:
        if is_pickaxe(getattr(inventory, name, None)):
            setattr(inventory, name, None)
            removed += 1
    return removed


def _stored(leftover) -> bool:
    return not leftover


def give_pickaxe(player: Player, floor: Floor, enchants: dict[str, int] | None = None) -> bool:
    if count_pickaxes(player):
        return False
    lang = lang_of(player)
    item = make_pickaxe(floor, enchants, lang)
    if _stored(player.inventory.add_item(item)):
        return True
    if player.inventory.item_in_off_hand is None:
        player.inventory.item_in_off_hand = make_pickaxe(floor, enchants, lang)
        return True
    return False


def sync_pickaxes(player: Player, floor: Floor, enchants: dict[str, int] | None = None) -> None:
    """Залишає одну кирку поточного рівня (з купленими зачаруваннями) і прибирає копії."""
    if not count_pickaxes(player):
        return
    strip_pickaxes(player)
    give_pickaxe(player, floor, enchants)
