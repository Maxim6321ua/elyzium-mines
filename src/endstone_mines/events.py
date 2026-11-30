"""Mine events: every so often the mine switches to an event that speeds up ore respawn
and/or multiplies what each ore block gives. Configured in config.toml as [[events]]."""

import random
import time
from dataclasses import dataclass

from .i18n import lang_of, text

DEFAULT_EVENTS = (
    {"id": "normal", "name": "Звичайна зміна", "info": "", "respawn": 1.0, "drops": 1, "weight": 50, "minutes": [20, 30]},
    {"id": "vein", "name": "Рудна жила", "info": "руда відновлюється вдвічі швидше",
     "respawn": 2.0, "drops": 1, "weight": 20, "minutes": [10, 15]},
    {"id": "rush", "name": "Шахтарська лихоманка", "info": "руди в шахті вдвічі більше",
     "respawn": 1.0, "ore": 2.0, "drops": 1, "weight": 15, "minutes": [8, 12]},
    {"id": "jackpot", "name": "Багатий пласт", "info": "руди вдвічі більше, і вона відновлюється втричі швидше",
     "respawn": 3.0, "ore": 2.0, "drops": 1, "weight": 5, "minutes": [5, 7]},
)


@dataclass(frozen=True)
class MineEvent:
    id: str
    name: str
    info: str
    respawn: float
    drops: int
    weight: int
    min_minutes: int
    max_minutes: int
    ore: float = 1.0  # how many times more ore blocks the tunnel keeps during the event


def _event(raw: dict) -> MineEvent | None:
    try:
        minutes = list(raw.get("minutes") or [10, 15])
        low, high = int(minutes[0]), int(minutes[-1])
        return MineEvent(
            id=str(raw["id"]),
            name=str(raw.get("name") or raw["id"]),
            info=str(raw.get("info") or ""),
            respawn=max(1.0, float(raw.get("respawn", 1.0))),
            drops=max(1, min(10, int(raw.get("drops", 1)))),
            ore=max(1.0, min(5.0, float(raw.get("ore", 1.0)))),
            weight=max(0, int(raw.get("weight", 1))),
            min_minutes=max(1, min(low, high)),
            max_minutes=max(1, max(low, high)),
        )
    except (KeyError, TypeError, ValueError):
        return None


class MineEvents:
    def __init__(self, plugin, raw_events) -> None:
        self.plugin = plugin
        parsed = [e for e in (_event(dict(r)) for r in (raw_events or DEFAULT_EVENTS)) if e is not None]
        if not any(e.id == "normal" for e in parsed):
            parsed.insert(0, _event(dict(DEFAULT_EVENTS[0])))
        self.events = parsed
        self.normal = next(e for e in parsed if e.id == "normal")
        self.current = self.normal
        self.until = time.time() + random.randint(self.normal.min_minutes, self.normal.max_minutes) * 60

    # ---- effects ----

    def respawn_seconds(self, base: int) -> int:
        return max(10, int(base / self.current.respawn))

    def drops(self) -> int:
        return self.current.drops

    def ore_factor(self) -> float:
        return self.current.ore

    def name(self, event, lang: str) -> str:
        """Ukrainian from config.toml, other languages from the lang files (ely.mines.event.<id>)."""
        if lang == "uk":
            return event.name
        key = f"ely.mines.event.{event.id}"
        value = text(lang, key)
        return event.name if value == key else value

    def info(self, event, lang: str) -> str:
        if lang == "uk":
            return event.info
        key = f"ely.mines.event.{event.id}.info"
        value = text(lang, key)
        return event.info if value == key else value

    def status_line(self, lang: str = "uk") -> str:
        if self.current.id == "normal":
            return text(lang, "ely.mines.event.status_normal")
        left = max(0, int(self.until - time.time())) // 60 + 1
        return text(lang, "ely.mines.event.status", self.name(self.current, lang), self.info(self.current, lang), left)

    def _broadcast(self, key: str, event, *params) -> None:
        for player in self.plugin.server.online_players:
            lang = lang_of(player)
            try:
                player.send_message(self.plugin.prefix_for(player)
                                    + text(lang, key, self.name(event, lang), self.info(event, lang), *params))
            except Exception:
                pass

    # ---- rotation ----

    def tick(self) -> None:
        if time.time() < self.until:
            return
        previous = self.current
        if previous.id != "normal":
            chosen = self.normal  # every event is followed by a normal shift
        else:
            pool = [e for e in self.events if e.id != "normal" and e.weight > 0]
            chosen = random.choices(pool, weights=[e.weight for e in pool])[0] if pool else self.normal
        self.current = chosen
        self.until = time.time() + random.randint(chosen.min_minutes, chosen.max_minutes) * 60
        if chosen.id != "normal":
            minutes = int(self.until - time.time()) // 60
            self._broadcast("ely.mines.event.started", chosen, minutes)
            if chosen.ore > 1:
                try:
                    self.plugin.logic.top_up_ore()
                except Exception:
                    self.plugin.logger.exception("Не вдалося додати руду для події")
            if chosen.respawn > 1:
                # Ore that is already waiting also comes back faster.
                fastest = min(floor.respawn_seconds for floor in self.plugin.floors)
                try:
                    self.plugin.storage.cap_pending_tunnel(self.respawn_seconds(fastest))
                except Exception:
                    self.plugin.logger.exception("Не вдалося пришвидшити руду для події")
        elif previous.id != "normal":
            self._broadcast("ely.mines.event.ended", previous)
        self.plugin.logger.info(f"Подія шахти: {chosen.name}")
