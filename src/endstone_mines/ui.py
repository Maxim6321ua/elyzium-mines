from endstone import Player
from endstone.form import ActionForm

from . import pickaxe
from .i18n import T, lang_of, tr
from .pickaxe import floor_name

ENCHANT_ICONS = {"efficiency": "textures/items/gold_pickaxe", "fortune": "textures/items/emerald"}


def open_miner(plugin, player: Player, notice: str = "") -> None:
    lines = plugin.logic.progress_lines(player)
    if notice:
        lines.insert(0, notice)
    form = ActionForm(title=T("ely.mines.ui.miner.title"), content="\n".join(lines))
    miner = plugin.logic.miner(player)
    if miner.level <= 0 or plugin.logic.pickaxe_count(player) == 0:
        form.add_button(
            T("ely.mines.ui.take"),
            icon="textures/items/wood_pickaxe",
            on_click=lambda p: open_miner(plugin, p, plugin.logic.take_pickaxe(p)),
        )
    elif miner.level < len(plugin.floors):
        form.add_button(
            T("ely.mines.ui.upgrade"),
            icon="textures/items/diamond_pickaxe",
            on_click=lambda p: open_miner(plugin, p, plugin.logic.upgrade(p)),
        )
    if miner.level > 0:
        form.add_button(
            T("ely.mines.ui.enchant"),
            icon="textures/items/book_enchanted",
            on_click=lambda p: open_enchants(plugin, p),
        )
        form.add_button(
            T("ely.mines.ui.descend"),
            icon="textures/items/minecart_normal",
            on_click=lambda p: open_zones(plugin, p),
        )
    form.add_button(
        T("ely.mines.ui.sell"),
        icon="textures/items/emerald",
        on_click=lambda p: _sell(plugin, p),
    )
    form.add_button(T("ely.mines.ui.close"), icon="textures/ui/cancel")
    player.send_form(form)


def open_enchants(plugin, player: Player, notice: str = "") -> None:
    logic = plugin.logic
    person = logic.miner(player)
    lines = [notice] if notice else []
    lang = lang_of(player)
    lines.append(tr(player, "ely.mines.ui.enchants.info"))
    form = ActionForm(title=T("ely.mines.ui.enchants.title"), content="\n".join(lines))
    for key in ("efficiency", "fortune"):
        name = pickaxe.enchant_name(key, lang)
        offer = logic.enchant_offer(person, key)
        if offer is None:
            form.add_button(T("ely.mines.ui.enchant_max", name, pickaxe.ROMAN[logic.enchants_of(person)[key]]), icon=ENCHANT_ICONS[key])
            continue
        level, currency, amount = offer
        form.add_button(
            f"§2{name} {pickaxe.ROMAN[level]}\n§6{logic.price_text(currency, amount, lang)}",
            icon=ENCHANT_ICONS[key],
            on_click=lambda p, k=key: open_enchants(plugin, p, logic.buy_enchant(p, k)),
        )
    form.add_button(T("ely.mines.ui.back"), icon="textures/items/arrow", on_click=lambda p: open_miner(plugin, p))
    player.send_form(form)


def open_zones(plugin, player: Player) -> None:
    logic = plugin.logic
    level = logic.level_of(player)
    lang = lang_of(player)
    form = ActionForm(title=T("ely.mines.ui.zones.title"), content=T("ely.mines.ui.zones.content"))
    for index, floor in enumerate(plugin.floors):
        if index < level:
            form.add_button(
                T("ely.mines.ui.zone.pvp" if floor.pvp else "ely.mines.ui.zone.safe", index + 1, floor_name(floor, lang)),
                on_click=lambda p, i=index: _go(plugin, p, i),
            )
        else:
            form.add_button(T("ely.mines.ui.zone.closed", index + 1, floor_name(floor, lang)))
    form.add_button(T("ely.mines.ui.back"), icon="textures/items/arrow", on_click=lambda p: open_miner(plugin, p))
    player.send_form(form)


def _go(plugin, player: Player, zone: int) -> None:
    text = plugin.logic.descend(player, zone)
    if text:
        open_miner(plugin, player, text)


def _sell(plugin, player: Player) -> None:
    from .market import sell_all

    open_miner(plugin, player, sell_all(plugin, player))
