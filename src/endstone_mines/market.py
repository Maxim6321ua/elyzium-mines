"""Selling everything mined straight to the miner NPC: items go, currency comes to the balance."""

from endstone import Player

from .i18n import lang_of, tr

CURRENCIES = ("iron", "gold", "diamond")

# item -> (currency, price per item). Same as selling in the shop or depositing in the bank.
DEFAULT_PRICES = {
    "minecraft:coal": ("iron", 1),
    "minecraft:raw_copper": ("iron", 1),
    "minecraft:raw_iron": ("iron", 1),
    "minecraft:redstone": ("iron", 1),
    "minecraft:raw_gold": ("gold", 1),
    "minecraft:emerald": ("gold", 1),
    "minecraft:diamond": ("diamond", 1),
}


# Enchantments the miner sells for the mine pickaxe: price of level I, II, III.
DEFAULT_ENCHANTS = {
    "efficiency": [("iron", 64), ("iron", 192), ("gold", 32), ("diamond", 24), ("diamond", 64)],
    "fortune": [("gold", 48), ("diamond", 32), ("diamond", 96)],
}


def load_enchant_prices(raw) -> dict[str, list[tuple[str, int]]]:
    prices = {key: list(value) for key, value in DEFAULT_ENCHANTS.items()}
    for key, levels in dict(raw or {}).items():
        if key not in prices:
            continue
        parsed = []
        try:
            for currency, amount in levels:
                if str(currency) in CURRENCIES and int(amount) > 0:
                    parsed.append((str(currency), int(amount)))
        except (TypeError, ValueError):
            continue
        if parsed:
            prices[key] = parsed[:3]
    return prices


def load_prices(raw) -> dict[str, tuple[str, int]]:
    prices = dict(DEFAULT_PRICES)
    for item, value in dict(raw or {}).items():
        try:
            currency, price = str(value[0]), int(value[1])
        except (TypeError, ValueError, IndexError):
            continue
        name = str(item) if ":" in str(item) else f"minecraft:{item}"
        if currency in CURRENCIES and price > 0:
            prices[name] = (currency, price)
        elif price <= 0:
            prices.pop(name, None)
    return prices


def _economy(plugin):
    try:
        eco = plugin.server.plugin_manager.get_plugin("economy")
    except Exception:
        return None
    return eco if eco is not None and eco.is_enabled else None


def _plain(stack) -> bool:
    """Named or enchanted things are not ore: keep them."""
    try:
        meta = stack.item_meta
        if meta.has_display_name or meta.has_lore or meta.has_enchants:
            return False
    except Exception:
        pass
    return True


def sell_all(plugin, player: Player) -> str:
    eco = _economy(plugin)
    if eco is None:
        return tr(player, "ely.mines.sell.no_economy")
    prices = plugin.sell_prices
    inv = player.inventory
    earned = {c: 0 for c in CURRENCIES}
    sold = 0
    for index in range(min(36, inv.size)):
        stack = inv.get_item(index)
        if stack is None:
            continue
        try:
            item_id = str(stack.type.id)
        except Exception:
            continue
        if item_id not in prices or not _plain(stack):
            continue
        currency, price = prices[item_id]
        earned[currency] += stack.amount * price
        sold += stack.amount
        inv.set_item(index, None)
    if not sold:
        return tr(player, "ely.mines.sell.nothing")
    parts = []
    for currency in CURRENCIES:
        if earned[currency] > 0 and eco.credit(player, currency, earned[currency]):
            parts.append(eco.fmt(currency, earned[currency], lang_of(player)))
    return tr(player, "ely.mines.sell.done", sold, "§7, ".join(parts))
