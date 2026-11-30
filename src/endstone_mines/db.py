import json
import sqlite3
import time
from dataclasses import dataclass, field
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS mine (
    id          INTEGER PRIMARY KEY CHECK (id = 1),
    dimension   TEXT NOT NULL,
    origin_x    INTEGER NOT NULL,
    origin_y    INTEGER NOT NULL,
    origin_z    INTEGER NOT NULL,
    size        INTEGER NOT NULL,
    npc_x       REAL,
    npc_y       REAL,
    npc_z       REAL
);
CREATE TABLE IF NOT EXISTS ores (
    x           INTEGER NOT NULL,
    y           INTEGER NOT NULL,
    z           INTEGER NOT NULL,
    floor       INTEGER NOT NULL,
    respawn_at  INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (x, y, z)
);
CREATE INDEX IF NOT EXISTS ores_respawn ON ores(respawn_at);
CREATE TABLE IF NOT EXISTS miners (
    xuid        TEXT PRIMARY KEY,
    name        TEXT NOT NULL,
    level       INTEGER NOT NULL DEFAULT 0,
    mined       TEXT NOT NULL DEFAULT '{}'
);
CREATE TABLE IF NOT EXISTS pending (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    floor       INTEGER NOT NULL,
    respawn_at  INTEGER NOT NULL
);
"""

# Columns added after the first release (ALTER TABLE ... ADD COLUMN when missing).
MIGRATIONS = (
    ("mine", "shape", "TEXT NOT NULL DEFAULT 'cube'"),
    ("miners", "efficiency", "INTEGER NOT NULL DEFAULT 0"),
    ("miners", "fortune", "INTEGER NOT NULL DEFAULT 0"),
)


@dataclass
class Mine:
    dimension: str
    origin_x: int
    origin_y: int
    origin_z: int
    size: int
    npc_x: float | None = None
    npc_y: float | None = None
    npc_z: float | None = None
    # "tunnel": origin_x/origin_z = axis column, origin_y = ground level, size = spiral radius.
    # "cube": the old stacked floors; kept only until /mine rebuild turns it into a tunnel.
    shape: str = "cube"

    @property
    def has_npc(self) -> bool:
        return self.npc_x is not None and self.npc_y is not None and self.npc_z is not None


@dataclass
class Ore:
    x: int
    y: int
    z: int
    floor: int
    respawn_at: int = 0

    @property
    def key(self) -> tuple[int, int, int]:
        return self.x, self.y, self.z

    @property
    def present(self) -> bool:
        return self.respawn_at <= 0


@dataclass
class Pending:
    id: int
    floor: int
    respawn_at: int


@dataclass
class Miner:
    xuid: str
    name: str
    level: int = 0
    mined: dict[str, int] = field(default_factory=dict)
    efficiency: int = 0
    fortune: int = 0

    def count(self, floor_id: str) -> int:
        try:
            return max(0, int(self.mined.get(floor_id, 0)))
        except (TypeError, ValueError):
            return 0


def _mined(raw: str) -> dict[str, int]:
    try:
        data = json.loads(raw or "{}")
    except (TypeError, ValueError):
        return {}
    if not isinstance(data, dict):
        return {}
    result = {}
    for key, value in data.items():
        try:
            result[str(key)] = max(0, int(value))
        except (TypeError, ValueError):
            continue
    return result


class Storage:
    def __init__(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        self._db = sqlite3.connect(path)
        self._db.row_factory = sqlite3.Row
        self._db.execute("PRAGMA journal_mode = WAL")
        self._db.executescript(SCHEMA)
        for table, column, kind in MIGRATIONS:
            names = {row[1] for row in self._db.execute(f"PRAGMA table_info({table})")}
            if column not in names:
                self._db.execute(f"ALTER TABLE {table} ADD COLUMN {column} {kind}")
        self._db.commit()
        self.mine: Mine | None = None
        self.ores: dict[tuple[int, int, int], Ore] = {}
        self.pending: dict[int, Pending] = {}
        self._load()

    def close(self) -> None:
        self._db.commit()
        self._db.close()

    def _load(self) -> None:
        self.mine = None
        self.ores.clear()
        row = self._db.execute("SELECT * FROM mine WHERE id = 1").fetchone()
        if row is not None:
            self.mine = Mine(
                dimension=row["dimension"],
                origin_x=row["origin_x"],
                origin_y=row["origin_y"],
                origin_z=row["origin_z"],
                size=row["size"],
                npc_x=row["npc_x"],
                npc_y=row["npc_y"],
                npc_z=row["npc_z"],
                shape=row["shape"] or "cube",
            )
        for ore in self._db.execute("SELECT x, y, z, floor, respawn_at FROM ores"):
            item = Ore(ore["x"], ore["y"], ore["z"], ore["floor"], ore["respawn_at"])
            self.ores[item.key] = item
        self.pending = {
            row["id"]: Pending(row["id"], row["floor"], row["respawn_at"])
            for row in self._db.execute("SELECT id, floor, respawn_at FROM pending")
        }

    def save_mine(self, mine: Mine, ores: list[Ore]) -> None:
        self._db.execute("DELETE FROM ores")
        self._db.execute("DELETE FROM pending")
        self._db.execute("DELETE FROM mine")
        self._db.execute(
            "INSERT INTO mine(id, dimension, origin_x, origin_y, origin_z, size, npc_x, npc_y, npc_z, shape) "
            "VALUES (1, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (mine.dimension, mine.origin_x, mine.origin_y, mine.origin_z, mine.size, mine.npc_x, mine.npc_y,
             mine.npc_z, mine.shape),
        )
        self._db.executemany(
            "INSERT INTO ores(x, y, z, floor, respawn_at) VALUES (?, ?, ?, ?, ?)",
            [(ore.x, ore.y, ore.z, ore.floor, ore.respawn_at) for ore in ores],
        )
        self._db.commit()
        self.mine = mine
        self.ores = {ore.key: ore for ore in ores}
        self.pending = {}

    def set_npc(self, x: float, y: float, z: float) -> None:
        if self.mine is None:
            return
        self._db.execute("UPDATE mine SET npc_x = ?, npc_y = ?, npc_z = ? WHERE id = 1", (x, y, z))
        self._db.commit()
        self.mine.npc_x = x
        self.mine.npc_y = y
        self.mine.npc_z = z

    def clear_mine(self) -> None:
        self._db.execute("DELETE FROM ores")
        self._db.execute("DELETE FROM pending")
        self._db.execute("DELETE FROM mine")
        self._db.commit()
        self.mine = None
        self.ores.clear()
        self.pending.clear()

    # ---- tunnel ore: present blocks in `ores`, ore waiting to come back in `pending` ----

    def add_ore(self, x: int, y: int, z: int, floor: int) -> None:
        self._db.execute(
            "INSERT OR REPLACE INTO ores(x, y, z, floor, respawn_at) VALUES (?, ?, ?, ?, 0)", (x, y, z, floor)
        )
        self._db.commit()
        self.ores[(x, y, z)] = Ore(x, y, z, floor, 0)

    def remove_ore(self, x: int, y: int, z: int) -> None:
        self._db.execute("DELETE FROM ores WHERE x = ? AND y = ? AND z = ?", (x, y, z))
        self._db.commit()
        self.ores.pop((x, y, z), None)

    def add_pending(self, floor: int, when: int) -> None:
        cursor = self._db.execute("INSERT INTO pending(floor, respawn_at) VALUES (?, ?)", (floor, when))
        self._db.commit()
        self.pending[cursor.lastrowid] = Pending(cursor.lastrowid, floor, when)

    def drop_pending(self, pending_id: int) -> None:
        self._db.execute("DELETE FROM pending WHERE id = ?", (pending_id,))
        self._db.commit()
        self.pending.pop(pending_id, None)

    def due_pending(self, now: int, limit: int) -> list[Pending]:
        due = [item for item in self.pending.values() if item.respawn_at <= now]
        due.sort(key=lambda item: item.respawn_at)
        return due[:limit]

    def ore_count(self, floor: int) -> int:
        """Ore of this floor in the mine now plus ore waiting to come back."""
        return sum(1 for ore in self.ores.values() if ore.floor == floor) + sum(
            1 for item in self.pending.values() if item.floor == floor
        )

    def cap_pending_tunnel(self, seconds: int) -> int:
        limit = int(time.time()) + max(1, seconds)
        late = [item for item in self.pending.values() if item.respawn_at > limit]
        for item in late:
            item.respawn_at = limit
        if late:
            self._db.execute("UPDATE pending SET respawn_at = ? WHERE respawn_at > ?", (limit, limit))
            self._db.commit()
        return len(late)

    def set_enchant(self, xuid: str, name: str, level: int) -> None:
        if name not in ("efficiency", "fortune"):
            raise ValueError(name)
        self._db.execute(f"UPDATE miners SET {name} = ? WHERE xuid = ?", (level, xuid))
        self._db.commit()

    def set_respawn(self, x: int, y: int, z: int, when: int) -> None:
        ore = self.ores.get((x, y, z))
        if ore is None:
            return
        ore.respawn_at = when
        self._db.execute("UPDATE ores SET respawn_at = ? WHERE x = ? AND y = ? AND z = ?", (when, x, y, z))
        self._db.commit()

    def mark_present(self, x: int, y: int, z: int) -> None:
        self.set_respawn(x, y, z, 0)

    def cap_pending(self, seconds: int) -> int:
        """Уже викопана руда чекає не довше за новий час відновлення."""
        limit = int(time.time()) + max(1, seconds)
        pending = [ore for ore in self.ores.values() if ore.respawn_at > limit]
        if not pending:
            return 0
        for ore in pending:
            ore.respawn_at = limit
        self._db.execute("UPDATE ores SET respawn_at = ? WHERE respawn_at > ?", (limit, limit))
        self._db.commit()
        return len(pending)

    def due_ores(self, now: int, limit: int) -> list[Ore]:
        due = [ore for ore in self.ores.values() if ore.respawn_at > 0 and ore.respawn_at <= now]
        due.sort(key=lambda ore: ore.respawn_at)
        return due[:limit]

    def miner(self, xuid: str, name: str) -> Miner:
        row = self._db.execute(
            "SELECT name, level, mined, efficiency, fortune FROM miners WHERE xuid = ?", (xuid,)
        ).fetchone()
        if row is None:
            self._db.execute(
                "INSERT INTO miners(xuid, name, level, mined) VALUES (?, ?, 0, '{}')",
                (xuid, name),
            )
            self._db.commit()
            return Miner(xuid, name, 0, {})
        if row["name"] != name:
            self._db.execute("UPDATE miners SET name = ? WHERE xuid = ?", (name, xuid))
            self._db.commit()
        return Miner(xuid, name, int(row["level"]), _mined(row["mined"]), int(row["efficiency"] or 0), int(row["fortune"] or 0))

    def set_level(self, xuid: str, level: int) -> None:
        self._db.execute("UPDATE miners SET level = ? WHERE xuid = ?", (level, xuid))
        self._db.commit()

    def add_mined(self, xuid: str, floor_id: str, amount: int = 1) -> int:
        row = self._db.execute("SELECT mined FROM miners WHERE xuid = ?", (xuid,)).fetchone()
        mined = _mined(row["mined"]) if row is not None else {}
        mined[floor_id] = mined.get(floor_id, 0) + amount
        if row is None:
            self._db.execute(
                "INSERT INTO miners(xuid, name, level, mined) VALUES (?, ?, 0, ?)",
                (xuid, xuid, json.dumps(mined)),
            )
        else:
            self._db.execute("UPDATE miners SET mined = ? WHERE xuid = ?", (json.dumps(mined), xuid))
        self._db.commit()
        return mined[floor_id]
