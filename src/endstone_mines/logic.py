import math
import random
import re
import time
from pathlib import Path

from endstone import Player
from endstone.actor import Mob
from endstone.block import BlockFace
from endstone.event import PlayerInteractEvent
from endstone.inventory import ItemStack
from endstone.level import Location

from . import pickaxe
from .i18n import lang_of, text, tr
from .pickaxe import drop_name, floor_name
from .db import Mine
from .geom import WORLD_MIN_Y, is_air, norm_block
from .tunnel import SOFT_REPLACE, Cell, TunnelGeom

NPC_TAG = "mines_npc"
# One name tag is seen by everyone, so it carries both languages.
NPC_NAME = "§6Шахтар §8| §6Miner"
TICKING_AREA = "elyzium_mine"
DEEPSLATE_ORES = {"coal_ore", "copper_ore", "iron_ore", "gold_ore", "redstone_ore", "emerald_ore", "diamond_ore", "lapis_ore"}
COST_WORDS = {"iron": "заліза", "gold": "золота", "diamond": "діамантів"}
COST_WORDS_EN = {"iron": "iron", "gold": "gold", "diamond": "diamonds"}
# Іконки валют у тексті: гліфи з паку меню (font/glyph_E3.png). §f перед гліфом — щоб колір тексту його не фарбував.
GLYPH = {"iron": "§f\ue300", "gold": "§f\ue301", "diamond": "§f\ue302"}
_FACE = {
    BlockFace.DOWN: (0, -1, 0),
    BlockFace.UP: (0, 1, 0),
    BlockFace.NORTH: (0, 0, -1),
    BlockFace.SOUTH: (0, 0, 1),
    BlockFace.WEST: (-1, 0, 0),
    BlockFace.EAST: (1, 0, 0),
}


def pid(player: Player) -> str:
    return player.xuid or str(player.unique_id)


def _actor_type(actor) -> str:
    try:
        return str(actor.type).lower()
    except Exception:
        return ""


def _alive(actor) -> bool:
    if actor is None:
        return False
    try:
        return bool(actor.is_valid) and not bool(actor.is_dead)
    except Exception:
        return False


def _same(actor, other) -> bool:
    # Лише ідентичність Python-об'єкта. actor.id на вже знищеному акторі
    # дає SIGSEGV, і try/except його не ловить.
    return actor is not None and actor is other


def _is_villager(actor) -> bool:
    return "villager" in _actor_type(actor)


def _is_real_npc(actor) -> bool:
    kind = _actor_type(actor)
    return kind == "minecraft:npc" or kind.endswith(":npc") or kind == "npc"


def _chunk_ready(dimension, x: float, z: float) -> bool:
    return _chunk_open(dimension, x, z, unknown=False)


def _chunk_open(dimension, x: float, z: float, unknown: bool = True) -> bool:
    cx, cz = int(x) >> 4, int(z) >> 4
    try:
        chunks = dimension.loaded_chunks
    except Exception:
        return unknown
    return any(chunk.x == cx and chunk.z == cz for chunk in chunks)


def _near(actor, home: tuple[float, float, float], radius: float) -> bool:
    try:
        loc = actor.location
    except Exception:
        return False
    dx = loc.x - home[0]
    dy = loc.y - home[1]
    dz = loc.z - home[2]
    return dx * dx + dy * dy + dz * dz <= radius * radius


def _plain(text: str) -> str:
    return re.sub(r"§.", "", text)


def _block_name(block) -> str:
    raw = block.type
    if not isinstance(raw, str):
        raw = getattr(raw, "id", str(raw))
    return norm_block(str(raw))


def same_ore(actual: str, expected: str) -> bool:
    """Редстоун при ударі стає lit_redstone_ore (і lit_deepslate_redstone_ore). Для шахти це та сама руда."""
    actual_n = norm_block(actual)
    expected_n = norm_block(expected)
    if actual_n == expected_n:
        return True

    def bare(name: str) -> str:
        short = name.rsplit(":", 1)[-1]
        if short.startswith("lit_"):
            short = short[4:]
        if short.startswith("deepslate_"):
            short = short[len("deepslate_"):]
        return short, name.rsplit(":", 1)[-1].replace("lit_", "").startswith("deepslate_")

    # a struck redstone ore turns into lit_redstone_ore (also the deepslate kind)
    return bare(actual_n) == bare(expected_n) and bare(expected_n)[0].endswith("redstone_ore")


class MinesLogic:
    def __init__(self, plugin) -> None:
        self.plugin = plugin
        self._job: dict | None = None
        self._levels: dict[str, int] = {}
        self._hints: dict[tuple[str, str], float] = {}
        self._restore: set[str] = set()
        self._npc = None
        self._npc_cooldown = 0
        self._ore_cursor = 0
        self._geom_key = None
        self._geom: TunnelGeom | None = None
        self._candidates: dict[int, list[tuple[int, int, int]]] = {}
        self._warned_cube = False

    def say(self, sender, text: str) -> None:
        sender.send_message(f"{self.plugin.prefix_for(sender)}{text}")

    # ---- miners, pickaxe, upgrades ----

    def miner(self, player: Player):
        person = self.plugin.storage.miner(pid(player), player.name)
        self._levels[person.xuid] = person.level
        return person

    def level_of(self, player: Player) -> int:
        xuid = pid(player)
        cached = self._levels.get(xuid)
        if cached is None:
            cached = self.miner(player).level
        return cached

    @staticmethod
    def enchants_of(person) -> dict[str, int]:
        return {"efficiency": person.efficiency, "fortune": person.fortune}

    def pickaxe_count(self, player: Player) -> int:
        return pickaxe.count_pickaxes(player)

    def economy(self):
        try:
            plugin = self.plugin.server.plugin_manager.get_plugin("economy")
        except Exception:
            return None
        if plugin is None or not plugin.is_enabled:
            return None
        return plugin

    def price_text(self, currency: str, amount: int, lang: str = "uk") -> str:
        economy = self.economy()
        if economy is not None:
            try:
                return economy.fmt(currency, amount, lang)
            except Exception:
                pass
        word = (COST_WORDS if lang == "uk" else COST_WORDS_EN).get(currency, currency)
        return f"{GLYPH.get(currency, '')} §f{amount} {word}§r"

    def cost_text(self, floor, lang: str = "uk") -> str:
        return self.price_text(floor.cost_currency, floor.cost_amount, lang)

    def progress_lines(self, player: Player) -> list[str]:
        person = self.miner(player)
        floors = self.plugin.floors
        lang = lang_of(player)
        event_line = self.plugin.events.status_line(lang)
        if person.level <= 0:
            return [event_line, tr(player, "ely.mines.progress.no_pickaxe")]
        floor = floors[person.level - 1]
        lines = [event_line, tr(player, "ely.mines.progress.level", floor_name(floor, lang), person.level, len(floors))]
        bonus = [
            f"{pickaxe.enchant_name(key, lang)} {pickaxe.ROMAN[level]}"
            for key, level in self.enchants_of(person).items() if level > 0
        ]
        if bonus:
            lines.append(tr(player, "ely.mines.progress.enchants", ", ".join(bonus)))
        if person.level >= len(floors):
            lines.append(tr(player, "ely.mines.progress.all_open"))
            return lines
        lines.append(tr(player, "ely.mines.progress.mined", person.count(floor.id), floor.quota, drop_name(floor, lang)))
        lines.append(tr(player, "ely.mines.progress.cost", self.cost_text(floor, lang)))
        lines.append(tr(player, "ely.mines.progress.next", floor_name(floors[person.level], lang)))
        return lines

    def take_pickaxe(self, player: Player) -> str:
        person = self.miner(player)
        if pickaxe.count_pickaxes(player):
            return tr(player, "ely.mines.take.have")
        level = person.level if person.level > 0 else 1
        if person.level <= 0:
            self.plugin.storage.set_level(person.xuid, 1)
            self._levels[person.xuid] = 1
        floor = self.plugin.floors[level - 1]
        if not pickaxe.give_pickaxe(player, floor, self.enchants_of(person)):
            return tr(player, "ely.mines.take.no_room")
        if person.level <= 0:
            return tr(player, "ely.mines.take.first")
        return tr(player, "ely.mines.take.back")

    def upgrade(self, player: Player) -> str:
        person = self.miner(player)
        floors = self.plugin.floors
        if person.level <= 0 or not pickaxe.count_pickaxes(player):
            return tr(player, "ely.mines.take_first")
        if person.level >= len(floors):
            return tr(player, "ely.mines.upgrade.all_open")
        floor = floors[person.level - 1]
        missing = floor.quota - person.count(floor.id)
        if missing > 0:
            return tr(player, "ely.mines.upgrade.missing", missing, drop_name(floor, lang_of(player)))
        if floor.cost_amount > 0:
            economy = self.economy()
            if economy is None:
                return tr(player, "ely.mines.no_bank")
            if not economy.debit(player, floor.cost_currency, floor.cost_amount):
                return tr(player, "ely.mines.no_money", self.cost_text(floor, lang_of(player)))
        new_level = person.level + 1
        self.plugin.storage.set_level(person.xuid, new_level)
        self._levels[person.xuid] = new_level
        pickaxe.sync_pickaxes(player, floors[new_level - 1], self.enchants_of(person))
        return tr(player, "ely.mines.upgrade.done", floor_name(floors[new_level - 1], lang_of(player)))

    def enchant_offer(self, person, key: str):
        """(next level, currency, price) or None when it is maxed out."""
        prices = self.plugin.enchant_prices.get(key) or []
        current = self.enchants_of(person).get(key, 0)
        if current >= len(prices):
            return None
        currency, amount = prices[current]
        return current + 1, currency, amount

    def buy_enchant(self, player: Player, key: str) -> str:
        person = self.miner(player)
        if person.level <= 0 or not pickaxe.count_pickaxes(player):
            return tr(player, "ely.mines.take_first")
        offer = self.enchant_offer(person, key)
        if offer is None:
            return tr(player, "ely.mines.enchant.max", pickaxe.enchant_name(key, lang_of(player)))
        level, currency, amount = offer
        economy = self.economy()
        if economy is None:
            return tr(player, "ely.mines.no_bank")
        if not economy.debit(player, currency, amount):
            return tr(player, "ely.mines.no_money", self.price_text(currency, amount, lang_of(player)))
        self.plugin.storage.set_enchant(person.xuid, key, level)
        person = self.miner(player)
        pickaxe.sync_pickaxes(player, self.plugin.floors[max(1, person.level) - 1], self.enchants_of(person))
        return tr(player, "ely.mines.enchant.done", pickaxe.enchant_name(key, lang_of(player)), pickaxe.ROMAN[level])

    def descend(self, player: Player, zone: int) -> str:
        geom = self.geom()
        if geom is None:
            return tr(player, "ely.mines.descend.not_ready")
        level = self.level_of(player)
        if zone < 0 or zone >= min(level, geom.zones):
            return tr(player, "ely.mines.descend.closed")
        x, y, z, yaw = geom.zone_start(zone)
        try:
            player.teleport(Location(self._dimension(geom.dimension), x, y, z, 0.0, yaw))
        except Exception:
            self.plugin.logger.exception("Не вдалося спустити гравця в зону")
            return tr(player, "ely.mines.descend.failed")
        return ""

    # ---- geometry ----

    def geom(self) -> TunnelGeom | None:
        mine = self.plugin.storage.mine
        if mine is None:
            return None
        if mine.shape != "tunnel":
            if not self._warned_cube:
                self._warned_cube = True
                self.plugin.logger.warning("Шахта ще стара (поверхи). Перебудуйте її командою: mine rebuild")
            return None
        key = (mine.dimension, mine.origin_x, mine.origin_y, mine.origin_z, mine.size)
        if key != self._geom_key:
            self._geom = self._make_geom(mine.dimension, mine.origin_x, mine.origin_z, mine.origin_y, mine.size)
            _cells, self._candidates, _extra = self._geom.blueprint()
            lift = self._geom.lift_cells()
            self._candidates = {zone: [spot for spot in spots if spot not in lift]
                                for zone, spots in self._candidates.items()}
            self._geom_key = key
        return self._geom

    def _make_geom(self, dimension: str, center_x: int, center_z: int, top_y: int, radius: int) -> TunnelGeom:
        return TunnelGeom(
            dimension=dimension,
            center_x=center_x,
            center_z=center_z,
            top_y=top_y,
            radius=radius,
            zones=len(self.plugin.floors),
            filler=self.plugin.filler,
            light=self.plugin.light,
        )

    def ore_block(self, floor_index: int, y: int) -> str:
        """Ore of a zone; below the deepslate line the deepslate kind of the same ore."""
        ore = norm_block(self.plugin.floors[floor_index].ore)
        geom = self._geom
        if geom is not None and y < geom.deep_from:
            short = ore.rsplit(":", 1)[-1]
            if short in DEEPSLATE_ORES:
                return "minecraft:deepslate_" + short
        return ore

    def _dimension(self, name: str):
        return self.plugin.server.level.get_dimension(name)

    def _hits(self, dimension: str, x: int, y: int, z: int) -> bool:
        geom = self.geom()
        return geom is not None and dimension == geom.dimension and geom.protects(x, y, z)

    # ---- building ----

    def create(self, player: Player, force: bool) -> None:
        if self.plugin.storage.mine is not None:
            self.say(player, tr(player, "ely.mines.admin.exists"))
            return
        if self._job is not None:
            self.say(player, tr(player, "ely.mines.admin.busy"))
            return
        location = player.location
        geom = self._make_geom(
            location.dimension.name, math.floor(location.x), math.floor(location.z), math.floor(location.y) - 1,
            self.plugin.tunnel_radius,
        )
        if geom.base_y < WORLD_MIN_Y:
            self.say(player, tr(player, "ely.mines.admin.too_low"))
            return
        self._build(geom, player)

    def rebuild(self, sender) -> None:
        """Turns the existing mine (the old floors or a tunnel) into a fresh tunnel on the same spot."""
        mine = self.plugin.storage.mine
        if mine is None:
            self.say(sender, tr(sender, "ely.mines.admin.none_create"))
            return
        if self._job is not None:
            self.say(sender, tr(sender, "ely.mines.admin.busy"))
            return
        if mine.shape == "tunnel":
            center_x, center_z, top_y = mine.origin_x, mine.origin_z, mine.origin_y
        else:
            # old floors: origin = north-west corner of the top floor, size = floor width
            center_x = mine.origin_x + mine.size // 2 - 1
            center_z = mine.origin_z + mine.size // 2 - 1
            top_y = mine.origin_y
        geom = self._make_geom(mine.dimension, center_x, center_z, top_y, self.plugin.tunnel_radius)
        self._build(geom, sender if isinstance(sender, Player) else None, notify=sender)

    def _build(self, geom: TunnelGeom, player: Player | None, notify=None) -> None:
        cells, candidates, _extra = geom.blueprint()
        old = self.plugin.storage.mine
        npc = (None, None, None)
        nx, ny, nz = geom.outside()
        npc = (nx, ny, nz)
        mine = Mine(geom.dimension, geom.center_x, geom.top_y, geom.center_z, geom.radius,
                    npc_x=npc[0], npc_y=npc[1], npc_z=npc[2], shape="tunnel")
        if old is not None and old.has_npc:
            self._remove_npc()
        self.plugin.storage.save_mine(mine, [])
        self._geom_key = None
        self.geom()
        self._console(f"tickingarea add circle {geom.center_x} {geom.top_y} {geom.center_z} 2 {TICKING_AREA} true")
        self._start_job("build", cells, player)
        who = notify or player
        if who is not None:
            self.say(who, tr(who, "ely.mines.admin.building", len(cells), len(cells) // (self.plugin.batch * 2) + 1))

    def delete(self, sender) -> None:
        """Takes the ore out of the tunnel and forgets the mine. The rock and the tunnel stay."""
        geom = self.geom()
        if geom is None and self._job is None:
            self.plugin.storage.clear_mine()
            self.say(sender, tr(sender, "ely.mines.admin.forgotten"))
            return
        if self._job is not None:
            self.say(sender, tr(sender, "ely.mines.admin.busy_wait"))
            return
        self._remove_npc()
        cells = [Cell(ore.x, ore.y, ore.z, geom.rock(ore.y)) for ore in self.plugin.storage.ores.values()]
        self._start_job("clear", cells, sender if isinstance(sender, Player) else None)
        self.say(sender, tr(sender, "ely.mines.admin.clearing"))

    def place_npc(self, player: Player) -> None:
        if self.plugin.storage.mine is None:
            self.say(player, tr(player, "ely.mines.admin.create_first"))
            return
        location = player.location
        if location.dimension.name != self.plugin.storage.mine.dimension:
            self.say(player, tr(player, "ely.mines.admin.npc_world"))
            return
        self.plugin.storage.set_npc(location.x, location.y, location.z)
        self._refresh_npc()
        self.say(player, tr(player, "ely.mines.admin.npc_here"))

    # ---- lift ----

    LIFT_AREA = "elyzium_mine_lift"
    DOOR = "minecraft:dark_oak_door"
    DOOR_DIRECTION = {(1, 0): 0, (0, 1): 1, (-1, 0): 2, (0, -1): 3}

    def build_lift(self, sender=None) -> None:
        """Places the lift (see TunnelGeom.lift). Loads the chunks with a ticking area first."""
        geom = self.geom()
        if geom is None:
            if sender is not None:
                sender.send_message(self.plugin.prefix_for(sender) + tr(sender, "ely.mines.admin.no_mine"))
            return
        self._console(f"tickingarea add circle {geom.center_x} {geom.top_y} {geom.center_z} 1 {self.LIFT_AREA} true")
        if sender is not None:
            sender.send_message(self.plugin.prefix_for(sender) + tr(sender, "ely.mines.lift.building"))
        self.plugin.server.scheduler.run_task(self.plugin, lambda: self._place_lift(geom, sender), delay=60)

    def _place_lift(self, geom, sender) -> None:
        data = geom.lift()
        try:
            dimension = self._dimension(geom.dimension)
            server = self.plugin.server
            for (x, y, z) in data["air"]:
                if self.plugin.storage.ores.get((x, y, z)) is not None:
                    self.plugin.storage.remove_ore(x, y, z)
                dimension.get_block_at(x, y, z).set_type("minecraft:air", False)
            for (x, y, z, dx, dz) in data["doors"]:
                direction = self.DOOR_DIRECTION[(dx, dz)]
                for upper in (False, True):
                    block = dimension.get_block_at(x, y + (1 if upper else 0), z)
                    block.set_data(server.create_block_data(self.DOOR, {
                        "direction": direction, "open_bit": True, "upper_block_bit": upper, "door_hinge_bit": False}))
            sx, sy, sz = data["soul"]
            dimension.get_block_at(sx, sy, sz).set_type("minecraft:soul_sand", False)
            for (x, y, z) in data["water"]:          # bottom to top, with physics: soul sand turns it into bubbles
                dimension.get_block_at(x, y, z).set_type("minecraft:water", True)
            leaks = [p for p in data["air"] if "water" in str(dimension.get_block_at(*p).type)]
        except Exception:
            self.plugin.logger.exception("Не вдалося збудувати ліфт шахти")
            leaks = None
        self._console(f"tickingarea remove {self.LIFT_AREA}")
        if leaks is None:
            key, params = "ely.mines.lift.failed", ()
        elif leaks:
            key, params = "ely.mines.lift.leaks", (len(leaks),)
            self.plugin.logger.warning(f"Ліфт: вода в проходах {leaks[:5]}")
        else:
            key, params = "ely.mines.lift.done", (len(data["water"]), len(data["doors"]))
        self.plugin.logger.info(_plain(text("uk", key, *params)))
        if sender is not None:
            try:
                sender.send_message(self.plugin.prefix_for(sender) + tr(sender, key, *params))
            except Exception:
                pass

    def _console(self, command: str) -> None:
        try:
            self.plugin.server.dispatch_command(self.plugin.server.command_sender, command)
        except Exception:
            self.plugin.logger.exception(f"Команда не вдалася: {command}")

    def _start_job(self, kind: str, blocks: list, player: Player | None) -> None:
        self._job = {
            "kind": kind,
            "blocks": blocks,
            "index": 0,
            "errors": 0,
            "who": pid(player) if player is not None else None,
            "waits": 0,
        }

    def _notify(self, xuid: str | None, key: str, *params) -> None:
        self.plugin.logger.info(_plain(text("uk", key, *params)))
        if not xuid:
            return
        for player in self.plugin.server.online_players:
            if pid(player) == xuid:
                self.say(player, tr(player, key, *params))
                return

    def tick_fast(self) -> None:
        self._step_job()
        self._guard_players()

    def pin_npc(self) -> None:
        """Шахтаря не зсувають вибухи крипера та інша віддача: одразу повертаємо на місце."""
        npc = self._npc
        mine = self.plugin.storage.mine
        if npc is None or mine is None or not mine.has_npc:
            return
        try:
            dimension = self._dimension(mine.dimension)
            if not _chunk_ready(dimension, mine.npc_x, mine.npc_z) or not _alive(npc):
                return
            loc = npc.location
            if abs(loc.x - mine.npc_x) > 0.05 or abs(loc.z - mine.npc_z) > 0.05 or abs(loc.y - mine.npc_y) > 0.05:
                npc.teleport(Location(dimension, mine.npc_x, mine.npc_y, mine.npc_z))
        except Exception:
            pass

    def tick_slow(self) -> None:
        self._respawn()
        self._repair_present()
        if self._npc_cooldown > 0:
            self._npc_cooldown -= 1
            return
        self._refresh_npc()

    def _step_job(self) -> None:
        job = self._job
        if job is None:
            return
        geom = self.geom()
        if geom is None:
            self._job = None
            return
        try:
            dimension = self._dimension(geom.dimension)
        except Exception:
            return
        # Every chunk of the cylinder must be loaded (the ticking area does that); wait otherwise.
        reach = math.ceil(geom.fill_radius)
        probes = [(geom.center_x + dx, geom.center_z + dz) for dx in (-reach, 0, reach) for dz in (-reach, 0, reach)]
        if not all(_chunk_ready(dimension, x, z) for x, z in probes):
            job["waits"] += 1
            if job["waits"] in (20, 120):
                self._notify(job["who"], "ely.mines.admin.waiting_chunks")
            return
        end = min(job["index"] + self.plugin.batch, len(job["blocks"]))
        for cell in job["blocks"][job["index"]:end]:
            try:
                block = dimension.get_block_at(cell.x, cell.y, cell.z)
                if cell.soft and _block_name(block) not in SOFT_REPLACE:
                    continue
                if _block_name(block) != cell.block:
                    block.set_type(cell.block, False)
            except Exception:
                job["errors"] += 1
        job["index"] = end
        if job["index"] < len(job["blocks"]):
            return
        kind = job["kind"]
        errors = job["errors"]
        who = job["who"]
        self._job = None
        if kind == "clear":
            self.plugin.storage.clear_mine()
            self._console(f"tickingarea remove {TICKING_AREA}")
            self._notify(who, "ely.mines.admin.cleared")
            return
        placed = self._seed_ores(dimension)
        self._console(f"tickingarea remove {TICKING_AREA}")
        self._refresh_npc()
        if errors:
            self._notify(who, "ely.mines.admin.ready_errors", placed, errors)
        else:
            self._notify(who, "ely.mines.admin.ready", placed)

    # ---- ore ----

    def target(self, floor_index: int) -> int:
        base = self.plugin.floors[floor_index].target
        return max(1, round(base * self.plugin.events.ore_factor()))

    def _free_spots(self, floor_index: int) -> list[tuple[int, int, int]]:
        taken = self.plugin.storage.ores
        return [spot for spot in self._candidates.get(floor_index, ()) if spot not in taken]

    def _near_player(self, x: int, y: int, z: int) -> bool:
        """Ore never pops up right in someone's face (inside their body or the block they look at)."""
        for player in self.plugin.server.online_players:
            try:
                loc = player.location
            except Exception:
                continue
            if abs(loc.x - (x + 0.5)) < 1.6 and abs(loc.z - (z + 0.5)) < 1.6 and -1 <= y - math.floor(loc.y) <= 2:
                return True
        return False

    def _spawn_one(self, dimension, floor_index: int) -> bool:
        spots = self._free_spots(floor_index)
        random.shuffle(spots)
        rock = {norm_block(self.plugin.filler), norm_block(self._geom.deep_filler)}
        for x, y, z in spots[:40]:
            if self._near_player(x, y, z) or not self._ore_loaded(dimension, x, z):
                continue
            try:
                block = dimension.get_block_at(x, y, z)
                if _block_name(block) not in rock:
                    continue
                block.set_type(self.ore_block(floor_index, y), False)
            except Exception:
                continue
            self.plugin.storage.add_ore(x, y, z, floor_index)
            return True
        return False

    def _seed_ores(self, dimension) -> int:
        placed = 0
        for index in range(len(self.plugin.floors)):
            for _ in range(self.plugin.floors[index].target):
                if self._spawn_one(dimension, index):
                    placed += 1
        return placed

    def top_up_ore(self) -> None:
        """An event wants more ore: queue the missing blocks to appear over the next half minute."""
        if self.geom() is None:
            return
        now = int(time.time())
        for index in range(len(self.plugin.floors)):
            missing = self.target(index) - self.plugin.storage.ore_count(index)
            for _ in range(max(0, missing)):
                self.plugin.storage.add_pending(index, now + random.randint(2, 30))

    def _respawn(self) -> None:
        geom = self.geom()
        if geom is None or self._job is not None:
            return
        due = self.plugin.storage.due_pending(int(time.time()), self.plugin.respawn_batch)
        if not due:
            return
        try:
            dimension = self._dimension(geom.dimension)
        except Exception:
            return
        for item in due:
            if self.plugin.storage.ore_count(item.floor) > self.target(item.floor):
                self.plugin.storage.drop_pending(item.id)  # an event ended: that extra ore is not coming back
                continue
            if self._spawn_one(dimension, item.floor):
                self.plugin.storage.drop_pending(item.id)

    def _repair_present(self) -> None:
        """Руда, яка в базі вже є, але в світі зникла (чанк був не завантажений або її зняли в креативі)."""
        geom = self.geom()
        if geom is None or self._job is not None:
            return
        present = list(self.plugin.storage.ores.values())
        if not present:
            return
        try:
            dimension = self._dimension(geom.dimension)
        except Exception:
            return
        count = len(present)
        start = self._ore_cursor % count
        self._ore_cursor = start + self.plugin.respawn_batch
        for offset in range(min(self.plugin.respawn_batch, count)):
            self._place_ore(dimension, present[(start + offset) % count])

    def _place_ore(self, dimension, ore) -> bool:
        if not self._ore_loaded(dimension, ore.x, ore.z):
            return False
        want = self.ore_block(ore.floor, ore.y)
        try:
            block = dimension.get_block_at(ore.x, ore.y, ore.z)
            name = _block_name(block)
            if same_ore(name, want):
                return True
            block.set_type(want, False)
            return True
        except Exception:
            self.plugin.logger.exception("Не вдалося повернути руду")
            return False

    def _ore_loaded(self, dimension, x: int, z: int) -> bool:
        if _chunk_open(dimension, x, z, unknown=False):
            return True
        geom = self._geom
        if geom is None:
            return False
        for player in self.plugin.server.online_players:
            try:
                loc = player.location
            except Exception:
                continue
            if loc.dimension.name != geom.dimension:
                continue
            if abs(loc.x - x) <= 128 and abs(loc.z - z) <= 128:
                return True
        return False

    def _refresh_npc(self) -> None:
        mine = self.plugin.storage.mine
        if mine is None or not mine.has_npc or self._job is not None and self._job["kind"] == "clear":
            return
        loaded = None
        for player in self.plugin.server.online_players:
            try:
                if player.location.dimension.name == mine.dimension:
                    loaded = player.location.dimension
                    break
            except Exception:
                continue
        if loaded is None or not _chunk_ready(loaded, mine.npc_x, mine.npc_z):
            # Чанк уже міг знищити актора. Посилання скидаємо, методів не викликаємо.
            self._npc = None
            return
        home = (mine.npc_x, mine.npc_y, mine.npc_z)
        try:
            actors = list(loaded.actors)
        except Exception:
            self._npc = None
            return
        cached = self._npc if any(actor is self._npc for actor in actors) else None
        self._npc = cached
        keepers = []
        for actor in actors:
            if not _alive(actor):
                continue
            if _is_villager(actor) and _near(actor, home, 48):
                if actor is cached:
                    self._npc = None
                self._try_remove(actor)
                continue
            if not self._is_npc(actor):
                if _is_real_npc(actor) and _near(actor, home, 6):
                    self._try_remove(actor)  # old vanilla miner without our tag
                continue
            if self._is_keeper(actor):
                keepers.append(actor)
            else:
                self._try_remove(actor)
        if not keepers:
            self._spawn_npc(loaded, mine.npc_x, mine.npc_y, mine.npc_z)
            return
        keeper = keepers[0]
        for extra in keepers[1:]:
            self._try_remove(extra)
        self._npc = keeper
        self._dress(keeper)
        try:
            loc = keeper.location
            if abs(loc.x - mine.npc_x) > 0.8 or abs(loc.z - mine.npc_z) > 0.8 or abs(loc.y - mine.npc_y) > 1.2:
                keeper.teleport(Location(loaded, mine.npc_x, mine.npc_y, mine.npc_z))
        except Exception:
            pass

    def _spawn_npc(self, dimension, x: float, y: float, z: float) -> None:
        try:
            actor = dimension.spawn_actor(Location(dimension, x, y, z), self.plugin.npc_type)
        except Exception:
            self._npc_cooldown = 10
            self.plugin.logger.exception("Не вдалося створити шахтаря")
            return
        if not self._is_keeper(actor):
            self._try_remove(actor)
            self._npc = None
            self._npc_cooldown = 10
            self.plugin.logger.error(f"Замість {self.plugin.npc_type} з'явився інший моб, створення зупинено.")
            return
        self._npc = actor
        self._dress(actor)

    def _dress(self, actor) -> None:
        try:
            actor.name_tag = NPC_NAME
            actor.is_name_tag_visible = True
            actor.is_name_tag_always_visible = True
        except Exception:
            self.plugin.logger.exception("Не вдалося підписати шахтаря")
        try:
            if NPC_TAG not in list(actor.scoreboard_tags):
                actor.add_scoreboard_tag(NPC_TAG)
        except Exception:
            self.plugin.logger.exception("Не вдалося позначити шахтаря")

    def _remove_npc(self) -> None:
        cached = self._npc
        self._npc = None
        mine = self.plugin.storage.mine
        if mine is None:
            return
        try:
            dimension = self._dimension(mine.dimension)
            actors = list(dimension.actors)
        except Exception:
            return
        home = (mine.npc_x, mine.npc_y, mine.npc_z) if mine.has_npc else None
        for actor in actors:
            if (
                actor is cached
                or self._is_npc(actor)
                or (home is not None and _is_villager(actor) and _near(actor, home, 48))
            ):
                self._try_remove(actor)

    def _is_keeper(self, actor) -> bool:
        kind = _actor_type(actor).strip()
        return kind == self.plugin.npc_type.lower() or (not kind and self._is_npc(actor))

    def _is_npc(self, actor) -> bool:
        if _same(actor, self._npc):
            return True
        try:
            if NPC_TAG in list(actor.scoreboard_tags):
                return True
        except Exception:
            pass
        try:
            return "Шахтар" in str(actor.name_tag) or "Miner" in str(actor.name_tag)
        except Exception:
            return False

    def _try_remove(self, actor) -> None:
        try:
            actor.remove()
        except Exception:
            pass

    # ---- who may be where ----

    def _locked(self, geom: TunnelGeom, player: Player, x: float, y: float, z: float) -> int | None:
        """The zone a player may not be in at this spot, or None if the spot is fine."""
        zone = geom.zone_at(x, y, z)
        if zone is None:
            return None
        level = self.level_of(player)
        return zone if zone >= level else None

    def _guard_players(self) -> None:
        geom = self.geom()
        if geom is None or (self._job is not None and self._job["kind"] == "build"):
            return
        for player in self.plugin.server.online_players:
            try:
                location = player.location
            except Exception:
                continue
            if location.dimension.name != geom.dimension:
                continue
            if self._locked(geom, player, location.x, location.y, location.z) is not None:
                self._pull_back(player, geom)

    def _pull_back(self, player: Player, geom: TunnelGeom) -> None:
        level = self.level_of(player)
        try:
            dimension = player.location.dimension
        except Exception:
            return
        if level <= 0:
            x, y, z = geom.outside()
            yaw = 0.0
            text = "ely.mines.hint.take_first"
        else:
            x, y, z, yaw = geom.before_zone(min(level, geom.zones - 1))
            text = "ely.mines.hint.closed"
        try:
            player.teleport(Location(dimension, x, y, z, 0.0, yaw))
        except Exception:
            self.plugin.logger.exception("Не вдалося повернути гравця з закритої зони")
            return
        self._hint(player, "deep", text)

    def on_move(self, event) -> None:
        geom = self.geom()
        if geom is None or (self._job is not None and self._job["kind"] == "build"):
            return
        player = event.player
        try:
            destination = event.to_location
            if destination.dimension.name != geom.dimension:
                return
        except Exception:
            return
        if self._locked(geom, player, destination.x, destination.y, destination.z) is None:
            return
        event.cancel()
        self._pull_back(player, geom)

    # ---- mining ----

    def on_break(self, event) -> None:
        player = event.player
        block = event.block
        held = None
        try:
            held = player.inventory.item_in_main_hand
        except Exception:
            held = None
        inside = self._hits(block.dimension.name, block.x, block.y, block.z)
        if pickaxe.is_pickaxe(held) and not inside:
            event.cancel()
            self._hint(player, "outside", "ely.mines.hint.outside")
            return
        if not inside:
            return
        event.cancel()
        if self._job is not None:
            return
        self._mine_ore(player, block, held)

    def fortune_roll(self, level: int) -> int:
        """Vanilla Fortune for ore: x1 most of the time, sometimes x2..x(level+1)."""
        if level <= 0:
            return 1
        bonus = random.randint(0, level + 1) - 1
        return 1 + max(0, bonus)

    def _mine_ore(self, player: Player, block, held) -> None:
        ore = self.plugin.storage.ores.get((block.x, block.y, block.z))
        if ore is None:
            return
        geom = self._geom
        floor = self.plugin.floors[ore.floor]
        if not same_ore(_block_name(block), self.ore_block(ore.floor, ore.y)):
            return
        if self.level_of(player) <= ore.floor:
            self._hint(player, "floor", "ely.mines.hint.closed")
            return
        if not pickaxe.is_pickaxe(held):
            self._hint(player, "tool", "ely.mines.hint.tool")
            return
        if self._tampered(held, self.miner(player)):
            # Shop books + anvil must not lift the mine pickaxe above what was bought from the miner.
            person = self.miner(player)
            pickaxe.sync_pickaxes(player, self.plugin.floors[max(1, person.level) - 1], self.enchants_of(person))
            self._hint(player, "tampered", "ely.mines.hint.tampered")
            return
        try:
            block.set_type(geom.rock(ore.y), False)
        except Exception:
            self.plugin.logger.exception("Не вдалося забрати руду")
            return
        self.plugin.storage.remove_ore(ore.x, ore.y, ore.z)
        if self.plugin.storage.ore_count(ore.floor) < self.target(ore.floor):
            when = int(time.time()) + self.plugin.events.respawn_seconds(floor.respawn_seconds)
            self.plugin.storage.add_pending(ore.floor, when)
        person = self.miner(player)
        amount = self.fortune_roll(person.fortune) * self.plugin.events.drops()
        self._drop(block.dimension, ore.x, ore.y, ore.z, player, ItemStack(floor.drop, amount))
        self.plugin.storage.add_mined(pid(player), floor.id, amount)
        self._seal(block.dimension, ore.x, ore.y, ore.z, geom.rock(ore.y))

    def _tampered(self, held, person) -> bool:
        """True if the mine pickaxe carries more efficiency than the player bought (anvil + shop book)."""
        try:
            level = int(held.item_meta.get_enchant_level("minecraft:efficiency"))
        except Exception:
            return False
        return level > int(person.efficiency or 0)

    def _drop(self, dimension, x: int, y: int, z: int, player: Player, stack) -> None:
        """Ore falls out of the block into the tunnel, on the side facing the miner."""
        geom = self._geom
        air = None
        try:
            ploc = player.location
            px, py, pz = ploc.x, ploc.y + 1.0, ploc.z
        except Exception:
            px, py, pz = x + 0.5, y + 0.5, z + 0.5
        best = None
        for dx, dy, dz in ((1, 0, 0), (-1, 0, 0), (0, 1, 0), (0, -1, 0), (0, 0, 1), (0, 0, -1)):
            nx, ny, nz = x + dx, y + dy, z + dz
            try:
                if not is_air(_block_name(dimension.get_block_at(nx, ny, nz))):
                    continue
            except Exception:
                continue
            dist = (nx + 0.5 - px) ** 2 + (ny + 0.5 - py) ** 2 + (nz + 0.5 - pz) ** 2
            if best is None or dist < best[0]:
                best = (dist, nx, ny, nz)
        if best is not None:
            _d, nx, ny, nz = best
            air = Location(dimension, nx + 0.5, ny + 0.2, nz + 0.5)
        else:
            air = Location(dimension, px, py, pz)
        try:
            dimension.drop_item(air, stack)
        except Exception:
            self.plugin.logger.exception("Не вдалося викинути руду")
            try:
                leftover = player.inventory.add_item(stack)
                for rest in (leftover or {}).values():
                    dimension.drop_item(player.location, rest)
            except Exception:
                pass

    def _seal(self, dimension, x: int, y: int, z: int, rock: str) -> None:
        def apply() -> None:
            try:
                block = dimension.get_block_at(x, y, z)
                if is_air(_block_name(block)):
                    block.set_type(rock, False)
            except Exception:
                pass

        self.plugin.server.scheduler.run_task(self.plugin, apply, delay=1)

    def on_place(self, event) -> None:
        targets = [(event.block.x, event.block.y, event.block.z)]
        for extra in (getattr(event, "block_replaced", None), getattr(event, "block_placed_state", None)):
            if extra is None:
                continue
            try:
                targets.append((extra.x, extra.y, extra.z))
            except Exception:
                pass
        dimension = event.block.dimension.name
        if any(self._hits(dimension, x, y, z) for x, y, z in targets):
            event.cancel()

    def on_interact(self, event) -> None:
        if event.action != PlayerInteractEvent.Action.RIGHT_CLICK_BLOCK or not event.has_block:
            return
        block = event.block
        if self._hits(block.dimension.name, block.x, block.y, block.z):
            event.cancel()

    def on_liquid(self, event) -> None:
        source = event.block
        target = event.to_block
        if self._hits(source.dimension.name, source.x, source.y, source.z) or self._hits(
            target.dimension.name, target.x, target.y, target.z
        ):
            event.cancel()

    def on_explode(self, event) -> None:
        block = event.block
        if not self._hits(block.dimension.name, block.x, block.y, block.z) and not any(
            self._hits(block.dimension.name, item.x, item.y, item.z) for item in event.block_list
        ):
            return
        event.block_list = [
            item
            for item in event.block_list
            if not self._hits(block.dimension.name, item.x, item.y, item.z)
        ]

    def on_actor_explode(self, event) -> None:
        try:
            location = event.location
        except Exception:
            return
        if self._hits(location.dimension.name, math.floor(location.x), math.floor(location.y), math.floor(location.z)):
            event.cancel()

    def on_piston(self, event) -> None:
        block = event.block
        if self._hits(block.dimension.name, block.x, block.y, block.z):
            event.cancel()
            return
        try:
            direction = event.direction
            offset = _FACE.get(direction)
            if offset is None and hasattr(direction, "value"):
                offset = _FACE.get(BlockFace(direction.value))
        except Exception:
            return
        if offset is None:
            return
        x, y, z = block.x, block.y, block.z
        dx, dy, dz = offset
        for _ in range(12):
            x += dx
            y += dy
            z += dz
            if self._hits(block.dimension.name, x, y, z):
                event.cancel()
                return

    def on_drop(self, event) -> None:
        if not pickaxe.is_pickaxe(event.item):
            return
        event.cancel()
        self._hint(event.player, "drop", "ely.mines.hint.drop")

    def on_death(self, event) -> None:
        player = event.player
        if pickaxe.strip_pickaxes(player):
            self._restore.add(pid(player))
        try:
            location = player.location
            dimension = location.dimension
            x, y, z = location.x, location.y, location.z
        except Exception:
            return

        def sweep() -> None:
            self._sweep_drops(dimension, x, y, z)

        self.plugin.server.scheduler.run_task(self.plugin, sweep, delay=1)

    def on_respawn(self, event) -> None:
        self._return_pickaxe(event.player)

    def on_join(self, event) -> None:
        player = event.player
        person = self.miner(player)
        if person.level <= 0:
            pickaxe.strip_pickaxes(player)
            self._restore.discard(person.xuid)
            return
        floor = self.plugin.floors[person.level - 1]
        if pickaxe.count_pickaxes(player):
            pickaxe.sync_pickaxes(player, floor, self.enchants_of(person))
        elif person.xuid in self._restore:
            pickaxe.give_pickaxe(player, floor, self.enchants_of(person))
        self._restore.discard(person.xuid)

    def on_quit(self, event) -> None:
        xuid = pid(event.player)
        self._hints = {key: when for key, when in self._hints.items() if key[0] != xuid}

    def on_npc(self, event) -> None:
        if not self._is_npc(event.actor):
            return
        event.cancel()
        player = event.player
        if not player.has_permission("mines.use"):
            self.say(player, tr(player, "ely.mines.no_permission"))
            return
        from . import ui

        ui.open_miner(self.plugin, player)

    def on_damage(self, event) -> None:
        if self._is_npc(event.actor):
            event.cancel()
            return
        victim = event.actor
        if not isinstance(victim, Player):
            return
        try:
            attacker = event.damage_source.actor
        except Exception:
            return
        geom = self.geom()
        if self._hostile(attacker):
            # Mobs never hurt players inside the mine (arrows count: the shooter is the attacker).
            if geom is not None and self._mob_in_mine(victim, geom):
                event.cancel()
            return
        if not isinstance(attacker, Player) or attacker is victim or geom is None:
            return
        victim_floor = self._floor_of(victim, geom)
        attacker_floor = self._floor_of(attacker, geom)
        if victim_floor is not None and attacker_floor is not None and victim_floor.pvp and attacker_floor.pvp:
            return
        if self._inside(victim, geom) or self._inside(attacker, geom):
            event.cancel()

    # Only these are kept out of the mine. Pets (wolves, cats) follow their owner in by teleport
    # and must never be removed; villagers, animals and the miner NPC are left alone too.
    HOSTILE = frozenset({
        "minecraft:zombie", "minecraft:husk", "minecraft:drowned", "minecraft:zombie_villager",
        "minecraft:zombie_villager_v2", "minecraft:skeleton", "minecraft:stray", "minecraft:bogged",
        "minecraft:parched", "minecraft:wither_skeleton", "minecraft:creeper", "minecraft:spider",
        "minecraft:cave_spider", "minecraft:enderman", "minecraft:witch", "minecraft:slime",
        "minecraft:magma_cube", "minecraft:phantom", "minecraft:silverfish", "minecraft:endermite",
        "minecraft:pillager", "minecraft:vindicator", "minecraft:evoker", "minecraft:vex",
        "minecraft:ravager", "minecraft:blaze", "minecraft:ghast", "minecraft:hoglin", "minecraft:zoglin",
        "minecraft:piglin_brute", "minecraft:guardian", "minecraft:elder_guardian", "minecraft:breeze",
        "minecraft:creaking", "minecraft:shulker",
    })

    def _hostile(self, actor) -> bool:
        if actor is None or isinstance(actor, Player) or not isinstance(actor, Mob) or self._is_npc(actor):
            return False
        try:
            kind = actor.type
            text = str(getattr(kind, "id", None) or kind).strip().lower()
        except Exception:
            return False
        if text and ":" not in text:
            text = "minecraft:" + text
        return text in self.HOSTILE

    def _mob_in_mine(self, actor, geom: TunnelGeom) -> bool:
        try:
            location = actor.location
        except Exception:
            return False
        if location.dimension.name != geom.dimension:
            return False
        return geom.contains(location.x, location.y, location.z)

    def on_actor_spawn(self, event) -> None:
        actor = event.actor
        if not self._hostile(actor):
            return
        geom = self.geom()
        if geom is not None and self._mob_in_mine(actor, geom):
            event.cancel()

    def sweep_mobs(self) -> None:
        """Removes mobs that got into the mine anyway (walked in, spawned before the rule)."""
        geom = self.geom()
        if geom is None:
            return
        try:
            dimension = self._dimension(geom.dimension)
            actors = list(dimension.actors)
        except Exception:
            return
        for actor in actors:
            if not self._hostile(actor) or not self._mob_in_mine(actor, geom):
                continue
            try:
                actor.remove()
            except Exception:
                continue

    def _floor_of(self, player: Player, geom: TunnelGeom):
        try:
            location = player.location
        except Exception:
            return None
        if location.dimension.name != geom.dimension:
            return None
        index = geom.zone_at(location.x, location.y, location.z)
        if index is None:
            return None
        return self.plugin.floors[index]

    def _inside(self, player: Player, geom: TunnelGeom) -> bool:
        try:
            location = player.location
        except Exception:
            return False
        if location.dimension.name != geom.dimension:
            return False
        return geom.contains(location.x, location.y, location.z)

    def _return_pickaxe(self, player: Player) -> None:
        xuid = pid(player)
        if xuid not in self._restore:
            return
        self._restore.discard(xuid)
        person = self.miner(player)
        if person.level <= 0 or pickaxe.count_pickaxes(player):
            return
        pickaxe.give_pickaxe(player, self.plugin.floors[person.level - 1], self.enchants_of(person))

    def _sweep_drops(self, dimension, x: float, y: float, z: float) -> None:
        try:
            actors = list(dimension.actors)
        except Exception:
            return
        for actor in actors:
            try:
                if "item" not in str(actor.type):
                    continue
                loc = actor.location
                if abs(loc.x - x) > 8 or abs(loc.y - y) > 8 or abs(loc.z - z) > 8:
                    continue
                if pickaxe.is_pickaxe(actor.item_stack):
                    actor.remove()
            except Exception:
                continue

    def _hint(self, player: Player, key: str, text: str) -> None:
        token = (pid(player), key)
        now = time.monotonic()
        if now - self._hints.get(token, 0) < 3:
            return
        self._hints[token] = now
        self.say(player, tr(player, text) if text.startswith("ely.") else text)
