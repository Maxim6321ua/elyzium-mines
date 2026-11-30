from pathlib import Path

from endstone import Player
from endstone.command import Command, CommandSender
from endstone.event import (
    ActorDamageEvent,
    ActorSpawnEvent,
    ActorExplodeEvent,
    BlockBreakEvent,
    BlockExplodeEvent,
    BlockFromToEvent,
    BlockPistonExtendEvent,
    BlockPistonRetractEvent,
    BlockPlaceEvent,
    EventPriority,
    PlayerDeathEvent,
    PlayerDropItemEvent,
    PlayerInteractActorEvent,
    PlayerInteractEvent,
    PlayerJoinEvent,
    PlayerMoveEvent,
    PlayerQuitEvent,
    PlayerRespawnEvent,
    event_handler,
)
from endstone.plugin import Plugin

from . import ui
from .i18n import lang_of, tr
from .db import Storage
from .events import MineEvents
from .floors import load_floors
from .market import load_enchant_prices, load_prices
from .logic import MinesLogic

__all__ = ["MinesPlugin"]

ADMIN = "mines.admin"


def _int(config: dict, key: str, default: int, minimum: int = 1) -> int:
    try:
        value = int(config.get(key, default))
    except (TypeError, ValueError):
        value = default
    return max(minimum, value)


def _block(config: dict, key: str, default: str) -> str:
    text = str(config.get(key) or default).strip() or default
    if ":" not in text:
        text = "minecraft:" + text
    return text


class MinesPlugin(Plugin):
    prefix = "Mines"
    api_version = "0.11"
    soft_depend = ["economy"]

    commands = {
        "mine": {
            "description": "ely.cmd.mine",
            "usages": [
                "/mine",
                # "force" не окремим рядком: інакше Bedrock вважає його обов'язковим
                # і відхиляє голий /mine create ще до плагіна.
                "/mine create [mode: str]",
                "/mine npc",
                "/mine delete",
                "/mine rebuild",
                "/mine lift",
            ],
            "permissions": ["mines.use"],
        }
    }

    permissions = {
        "mines.use": {
            "description": "Кирка, шахтар і свій прогрес",
            "default": True,
        },
        "mines.admin": {
            "description": "Поставити, перебудувати шахту і шахтаря",
            "default": False,
        },
    }

    def on_enable(self) -> None:
        self.save_default_config()
        config = self.config or {}
        database = config.get("database") or {}
        messages = config.get("messages") or {}

        self.size = _int(config, "size", 20)
        self.batch = _int(config, "batch", 400)
        self.respawn_batch = _int(config, "respawn_batch", 40)
        # Шахтар — кастомна модель «кам'яний голем» (пак Elysium Leaderboards 1.1.0+).
        self.npc_type = str(config.get("npc_type") or "elyzium:golem_miner")
        self.wall = _block(config, "wall", "minecraft:deepslate_bricks")
        self.filler = _block(config, "filler", "minecraft:stone")
        self.light = _block(config, "light", "minecraft:sea_lantern")
        self.chat_prefix = str(messages.get("prefix") or "§8[§6Шахта§8]§r ")
        self.floors = load_floors(config)
        self.sell_prices = load_prices(config.get("sell"))
        self.tunnel_radius = _int(config, "tunnel_radius", 11, 6)
        self.enchant_prices = load_enchant_prices(config.get("enchants"))

        self.storage = Storage(Path(self.data_folder) / str(database.get("file", "mines.db")))
        waiting = self.storage.cap_pending_tunnel(min(floor.respawn_seconds for floor in self.floors))
        if waiting:
            self.logger.info(f"Час відновлення руди скорочено для {waiting} блоків.")
        self.logic = MinesLogic(self)
        self.events = MineEvents(self, config.get("events"))
        self.register_events(self)
        self.get_command("mine").executor = self
        self.server.scheduler.run_task(self, self.logic.tick_fast, delay=10, period=10)
        self.server.scheduler.run_task(self, self.logic.pin_npc, delay=10, period=2)
        self.server.scheduler.run_task(self, self.logic.tick_slow, delay=20, period=20)
        self.server.scheduler.run_task(self, self.logic.sweep_mobs, delay=40, period=20)
        self.server.scheduler.run_task(self, self.events.tick, delay=60, period=20)
        mine = self.storage.mine
        state = "немає" if mine is None else ("тунель" if mine.shape == "tunnel" else "стара (поверхи) — потрібна /mine rebuild")
        self.logger.info(f"Шахта: {state}. Зон: {len(self.floors)}")

    def prefix_for(self, sender) -> str:
        return self.chat_prefix if lang_of(sender) == "uk" else "§8[§6Mine§8]§r "

    def on_disable(self) -> None:
        self.server.scheduler.cancel_tasks(self)
        storage = getattr(self, "storage", None)
        if storage is not None:
            storage.close()

    def on_command(self, sender: CommandSender, command: Command, args: list[str]) -> bool:
        action = args[0].lower() if args else ""
        if action in ("create", "npc", "delete", "rebuild", "lift"):
            # The server console may always run them (mines.admin is not given to operators by default).
            if isinstance(sender, Player) and not sender.has_permission(ADMIN):
                sender.send_message(self.prefix_for(sender) + tr(sender, "ely.mines.no_permission"))
                return True
        if action == "create":
            if not isinstance(sender, Player):
                sender.send_message(tr(sender, "ely.mines.players_only"))
                return True
            mode = args[1].lower() if len(args) > 1 else ""
            self.logic.create(sender, mode in {"force", "forse"})
            return True
        if action == "npc":
            if not isinstance(sender, Player):
                sender.send_message(tr(sender, "ely.mines.players_only"))
                return True
            self.logic.place_npc(sender)
            return True
        if action == "delete":
            self.logic.delete(sender)
            return True
        if action == "rebuild":
            self.logic.rebuild(sender)
            return True
        if action == "lift":
            self.logic.build_lift(sender)
            return True
        if action:
            sender.send_message(self.prefix_for(sender) + tr(sender, "ely.mines.commands"))
            return True
        if not isinstance(sender, Player):
            sender.send_message(tr(sender, "ely.mines.players_only"))
            return True
        for line in self.logic.progress_lines(sender):
            sender.send_message(line)
        return True

    @event_handler(priority=EventPriority.HIGH)
    def on_block_break(self, event: BlockBreakEvent) -> None:
        self.logic.on_break(event)

    @event_handler(priority=EventPriority.HIGH)
    def on_block_place(self, event: BlockPlaceEvent) -> None:
        self.logic.on_place(event)

    @event_handler(priority=EventPriority.HIGH)
    def on_interact(self, event: PlayerInteractEvent) -> None:
        self.logic.on_interact(event)

    @event_handler(priority=EventPriority.HIGH)
    def on_liquid(self, event: BlockFromToEvent) -> None:
        self.logic.on_liquid(event)

    @event_handler(priority=EventPriority.HIGH)
    def on_explode(self, event: BlockExplodeEvent) -> None:
        self.logic.on_explode(event)

    @event_handler(priority=EventPriority.HIGH)
    def on_actor_explode(self, event: ActorExplodeEvent) -> None:
        self.logic.on_actor_explode(event)

    @event_handler(priority=EventPriority.HIGH)
    def on_piston_extend(self, event: BlockPistonExtendEvent) -> None:
        self.logic.on_piston(event)

    @event_handler(priority=EventPriority.HIGH)
    def on_piston_retract(self, event: BlockPistonRetractEvent) -> None:
        self.logic.on_piston(event)

    @event_handler
    def on_move(self, event: PlayerMoveEvent) -> None:
        self.logic.on_move(event)

    @event_handler
    def on_drop(self, event: PlayerDropItemEvent) -> None:
        self.logic.on_drop(event)

    @event_handler
    def on_death(self, event: PlayerDeathEvent) -> None:
        self.logic.on_death(event)

    @event_handler
    def on_respawn(self, event: PlayerRespawnEvent) -> None:
        self.logic.on_respawn(event)

    @event_handler
    def on_join(self, event: PlayerJoinEvent) -> None:
        self.logic.on_join(event)

    @event_handler
    def on_quit(self, event: PlayerQuitEvent) -> None:
        self.logic.on_quit(event)

    @event_handler
    def on_npc(self, event: PlayerInteractActorEvent) -> None:
        self.logic.on_npc(event)

    @event_handler(priority=EventPriority.HIGH)
    def on_damage(self, event: ActorDamageEvent) -> None:
        self.logic.on_damage(event)

    @event_handler(priority=EventPriority.HIGH)
    def on_actor_spawn(self, event: ActorSpawnEvent) -> None:
        self.logic.on_actor_spawn(event)
