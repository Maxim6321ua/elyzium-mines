"""Чиста геометрія шахти: без Endstone, щоб її можна було перевірити окремо."""

import math
import random
from dataclasses import dataclass

ROOM = 4  # шар руди і три блоки повітря над ним
WORLD_MIN_Y = -64
WORLD_MAX_Y = 319
AIR = "minecraft:air"
AIR_IDS = {"air", "minecraft:air", "minecraft:cave_air", "minecraft:void_air"}


def norm_block(type_id: str) -> str:
    text = str(type_id or "")
    if ":" not in text:
        text = "minecraft:" + text
    return text


def is_air(type_id: str) -> bool:
    return norm_block(type_id) in AIR_IDS or str(type_id) in AIR_IDS


@dataclass(frozen=True)
class BlockSpec:
    x: int
    y: int
    z: int
    block_id: str
    ladder: bool = False


@dataclass(frozen=True)
class OreSpec:
    x: int
    y: int
    z: int
    floor: int


@dataclass(frozen=True)
class MineGeom:
    """origin — північно-західний кут ігрової підлоги верхнього поверху (блок під ногами)."""

    dimension: str
    origin_x: int
    origin_y: int
    origin_z: int
    size: int
    floors: int
    wall: str = "minecraft:deepslate_bricks"
    filler: str = "minecraft:stone"
    light: str = "minecraft:sea_lantern"

    def ore_y(self, index: int) -> int:
        return self.origin_y - index * ROOM

    @property
    def ceiling_y(self) -> int:
        return self.origin_y + ROOM

    @property
    def base_y(self) -> int:
        return self.ore_y(self.floors - 1) - 1

    @property
    def outer_x0(self) -> int:
        return self.origin_x - 1

    @property
    def outer_z0(self) -> int:
        return self.origin_z - 1

    @property
    def outer_x1(self) -> int:
        return self.origin_x + self.size

    @property
    def outer_z1(self) -> int:
        return self.origin_z + self.size

    @property
    def door_xs(self) -> tuple[int, int, int]:
        center = self.size // 2 - 1
        return tuple(self.origin_x + center + offset for offset in range(3))

    @property
    def ladder_x(self) -> int:
        return self.origin_x + self.size - 1

    @property
    def ladder_z(self) -> int:
        return self.origin_z + self.size - 1

    def fits_world(self) -> bool:
        return WORLD_MIN_Y <= self.base_y and self.ceiling_y <= WORLD_MAX_Y

    def in_column(self, x: int, z: int) -> bool:
        return self.outer_x0 <= x <= self.outer_x1 and self.outer_z0 <= z <= self.outer_z1

    def on_porch(self, x: int, y: int, z: int) -> bool:
        return z == self.outer_z0 - 1 and x in self.door_xs and self.origin_y <= y <= self.origin_y + 3

    def on_perimeter(self, x: int, z: int) -> bool:
        """Зовнішнє кільце цегли. Його можна прибрати і зібрати свої стіни."""
        return self.in_column(x, z) and (
            x in (self.outer_x0, self.outer_x1) or z in (self.outer_z0, self.outer_z1)
        )

    def protects(self, x: int, y: int, z: int) -> bool:
        # Стеля, ганок і цегляне кільце відкриті. Всередині лишаються руда і підлоги.
        if self.on_porch(x, y, z) or self.on_perimeter(x, z):
            return False
        return self.in_column(x, z) and self.base_y <= y < self.ceiling_y

    def floor_index(self, x: float, feet_y: float, z: float) -> int | None:
        """Поверх під ногами. None — гравець не в стовпі шахти."""
        bx, by, bz = math.floor(x), math.floor(feet_y), math.floor(z)
        if not self.in_column(bx, bz):
            return None
        for index in range(self.floors):
            ore = self.ore_y(index)
            if ore <= by <= ore + 3:
                return index
        return None

    def too_deep(self, x: float, feet_y: float, z: float, level: int) -> bool:
        """level — скільки поверхів відкрито (0 = кирки ще немає)."""
        bx, by, bz = math.floor(x), math.floor(feet_y), math.floor(z)
        if not self.in_column(bx, bz) or self.on_perimeter(bx, bz) or not (self.base_y <= by < self.ceiling_y):
            return False
        if level <= 0:
            return True
        return by < self.ore_y(level - 1)

    def stand_outside(self) -> tuple[float, float, float]:
        x = self.door_xs[1] + 0.5
        return x, float(self.origin_y + 1), self.outer_z0 - 1 + 0.5

    def stand_on_floor(self, level: int) -> tuple[float, float, float]:
        """Блок біля драбини на найнижчому відкритому поверсі. level >= 1."""
        floor = max(0, level - 1)
        return self.ladder_x - 1 + 0.5, float(self.ore_y(floor) + 1), self.ladder_z + 0.5

    def blueprint(self, floors: list, rng: random.Random) -> tuple[list[BlockSpec], list[OreSpec]]:
        specs: list[BlockSpec] = []
        ores: list[OreSpec] = []
        ore_ys = {self.ore_y(index): index for index in range(self.floors)}
        for y in range(self.base_y, self.ceiling_y + 1):
            for x in range(self.outer_x0, self.outer_x1 + 1):
                for z in range(self.outer_z0, self.outer_z1 + 1):
                    if y == self.ceiling_y:
                        specs.append(BlockSpec(x, y, z, AIR))
                        continue
                    if self.on_perimeter(x, z):
                        specs.append(BlockSpec(x, y, z, AIR))
                        continue
                    if x == self.ladder_x and z == self.ladder_z:
                        if y in (self.base_y, self.ceiling_y):
                            specs.append(BlockSpec(x, y, z, self.wall))
                        else:
                            specs.append(BlockSpec(x, y, z, "minecraft:ladder", ladder=True))
                        continue
                    floor = ore_ys.get(y)
                    if floor is not None:
                        density = floors[floor].density
                        if rng.randrange(100) < density:
                            specs.append(BlockSpec(x, y, z, floors[floor].ore))
                            ores.append(OreSpec(x, y, z, floor))
                        else:
                            specs.append(BlockSpec(x, y, z, self.filler))
                        continue
                    if y in (self.base_y, self.ceiling_y):
                        specs.append(BlockSpec(x, y, z, self.wall))
                    else:
                        specs.append(BlockSpec(x, y, z, AIR))
        porch_z = self.outer_z0 - 1
        for x in self.door_xs:
            for y in range(self.origin_y, self.origin_y + 4):
                specs.append(BlockSpec(x, y, porch_z, AIR))
        return specs, ores
