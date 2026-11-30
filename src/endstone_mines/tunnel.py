"""Spiral tunnel mine: pure geometry, no Endstone, so it can be checked and drawn on its own.

The mine is a solid stone cylinder with one tunnel winding down inside it like a spiral ramp.
Walking along the tunnel, "progress" s grows (radians along the spiral); the floor goes down
by `lap_drop` blocks per full turn. The tunnel is split into equal zones along s: zone 0 is
coal at the top, the last zone is diamonds at the bottom. Ore appears at random spots on the
tunnel's walls, floor and ceiling inside its own zone.

Floor steps are half a block (full block, then bottom slab, then a full block one lower...),
so players walk up and down without jumping.
"""

import math
from dataclasses import dataclass, field

AIR = "minecraft:air"
TAU = 2 * math.pi


@dataclass(frozen=True)
class Cell:
    x: int
    y: int
    z: int
    block: str
    soft: bool = False  # only replace air and the old mine's own blocks (ground level around the shaft)


# What a "soft" cell may overwrite: the previous cube mine and empty space, never the builders' plaza.
SOFT_REPLACE = {
    "minecraft:air", "minecraft:cave_air", "minecraft:stone", "minecraft:deepslate_bricks",
    "minecraft:ladder", "minecraft:sea_lantern", "minecraft:coal_ore", "minecraft:copper_ore",
    "minecraft:iron_ore", "minecraft:gold_ore", "minecraft:redstone_ore", "minecraft:lit_redstone_ore",
    "minecraft:emerald_ore", "minecraft:diamond_ore",
}


@dataclass
class TunnelGeom:
    dimension: str
    center_x: int          # the cylinder axis passes through the middle of this block column
    center_z: int
    top_y: int             # ground level: the floor block under the entrance
    radius: int = 11       # tunnel centre line, blocks from the axis
    half_width: float = 2.4  # tunnel width ~5
    shell: int = 3         # solid rock kept outside the tunnel
    zones: int = 7
    zone_turn: float = 0.75  # each zone is 3/4 of a full turn
    lap_drop: float = 16.0   # blocks down per full turn
    start_angle: float = -math.pi / 2  # entrance at the north side (-Z)
    clockwise: bool = True             # seen from above
    filler: str = "minecraft:stone"
    deep_filler: str = "minecraft:deepslate"
    slab: str = "minecraft:stone_brick_slab"
    deep_slab: str = "minecraft:deepslate_brick_slab"
    light: str = "minecraft:sea_lantern"
    marker: str = "minecraft:ochre_froglight"
    light_every: float = 0.55   # radians between ceiling lights (~6 blocks)
    deep_from: int = 0          # below this y the rock is deepslate

    # ---- shape ----

    @property
    def zone_len(self) -> float:
        return self.zone_turn * TAU

    @property
    def s_max(self) -> float:
        return self.zones * self.zone_len

    @property
    def k(self) -> float:
        """Blocks of descent per radian of progress."""
        return self.lap_drop / TAU

    @property
    def fill_radius(self) -> float:
        return self.radius + self.half_width + self.shell

    @property
    def cx(self) -> float:
        return self.center_x + 0.5

    @property
    def cz(self) -> float:
        return self.center_z + 0.5

    def feet(self, s: float) -> float:
        """Feet height on the tunnel floor at progress s (continuous)."""
        return self.top_y + 1 - self.k * s

    @staticmethod
    def stepped(feet: float) -> float:
        """Feet height rounded down to half blocks."""
        return math.floor(feet * 2) / 2

    @property
    def bottom_feet(self) -> float:
        return self.stepped(self.feet(self.s_max))

    @property
    def base_y(self) -> int:
        return math.floor(self.bottom_feet) - self.shell

    def angle_of(self, x: float, z: float) -> float:
        """Angle from the start, in the walking direction, 0..2pi."""
        a = math.atan2(z - self.cz, x - self.cx) - self.start_angle
        if not self.clockwise:
            a = -a
        # atan2 with +Z down the screen: going "clockwise seen from above" increases the angle
        return a % TAU

    def point(self, s: float, r: float | None = None) -> tuple[float, float]:
        r = self.radius if r is None else r
        a = self.start_angle + (s if self.clockwise else -s)
        return self.cx + r * math.cos(a), self.cz + r * math.sin(a)

    def in_band(self, x: int, z: int) -> bool:
        d = math.hypot(x + 0.5 - self.cx, z + 0.5 - self.cz)
        return abs(d - self.radius) <= self.half_width

    def in_cylinder(self, x: int, z: int) -> bool:
        return math.hypot(x + 0.5 - self.cx, z + 0.5 - self.cz) <= self.fill_radius

    def progress_at(self, x: float, feet_y: float, z: float, slack: float = 3.0) -> float | None:
        """Progress s of a spot in the tunnel, or None if it is not in the tunnel."""
        bx, bz = math.floor(x), math.floor(z)
        if not self.in_band(bx, bz):
            return None
        a = self.angle_of(bx + 0.5, bz + 0.5)
        best = None
        lap = 0
        while True:
            s = a + lap * TAU
            if s > self.s_max + 0.3:
                break
            gap = abs(self.stepped(self.feet(s)) - feet_y)
            if gap <= slack and (best is None or gap < best[0]):
                best = (gap, s)
            lap += 1
        return None if best is None else min(best[1], self.s_max)

    def zone_at(self, x: float, feet_y: float, z: float) -> int | None:
        s = self.progress_at(x, feet_y, z)
        if s is None:
            return None
        return min(self.zones - 1, int(s // self.zone_len))

    def stand(self, s: float) -> tuple[float, float, float, float]:
        """A spot on the centre line at progress s: x, feet y, z, yaw facing down the tunnel."""
        s = max(0.05, min(self.s_max - 0.05, s))
        x, z = self.point(s)
        ahead_x, ahead_z = self.point(s + 0.05)
        yaw = math.degrees(math.atan2(-(ahead_x - x), ahead_z - z))
        return x, self.stepped(self.feet(s)) + 0.05, z, yaw

    def zone_start(self, zone: int) -> tuple[float, float, float, float]:
        return self.stand(zone * self.zone_len + 0.12)

    def before_zone(self, zone: int) -> tuple[float, float, float, float]:
        """Just above the gate of `zone` (where someone without access is put back)."""
        return self.stand(zone * self.zone_len - 0.2)

    def outside(self) -> tuple[float, float, float]:
        """On the ground just outside the entrance (north of it)."""
        x, z = self.point(0.0, self.fill_radius + 0.5)
        return x, float(self.top_y + 1), z

    def rock(self, y: int) -> str:
        return self.deep_filler if y < self.deep_from else self.filler

    def slab_at(self, y: int) -> str:
        return self.deep_slab if y < self.deep_from else self.slab

    # ---- building ----

    def carve(self):
        """Per column: list of (s, floor kind, floor_y, air range) for every turn passing over it."""
        out = {}
        R = math.ceil(self.fill_radius) + 1
        for x in range(self.center_x - R, self.center_x + R + 1):
            for z in range(self.center_z - R, self.center_z + R + 1):
                if not self.in_band(x, z):
                    continue
                a = self.angle_of(x + 0.5, z + 0.5)
                passes = []
                lap = 0
                while True:
                    s = a + lap * TAU
                    if s > self.s_max:
                        break
                    q = self.stepped(self.feet(s))
                    if q == math.floor(q):
                        floor_y, kind = int(q) - 1, "full"
                        air = (int(q), int(q) + 3)
                    else:
                        floor_y, kind = math.floor(q), "slab"
                        air = (floor_y + 1, floor_y + 3)
                    passes.append((s, kind, floor_y, air))
                    lap += 1
                if passes:
                    out[(x, z)] = passes
        return out

    def blueprint(self):
        """(cells to set, ore candidates per zone, light/marker spots).

        Cells are written in order: rock everywhere in the cylinder (below ground), then the tunnel.
        Above ground level nothing is placed, only the open part of the tunnel is cleared down to it.
        """
        carve = self.carve()
        top = self.top_y
        solid: dict[tuple[int, int, int], str] = {}
        air: set[tuple[int, int, int]] = set()
        slabs: set[tuple[int, int, int]] = set()
        zone_of_air: dict[tuple[int, int, int], int] = {}
        R = math.ceil(self.fill_radius) + 1
        for x in range(self.center_x - R, self.center_x + R + 1):
            for z in range(self.center_z - R, self.center_z + R + 1):
                if not self.in_cylinder(x, z):
                    continue
                for y in range(self.base_y, top + 1):
                    solid[(x, y, z)] = self.rock(y)
        for (x, z), passes in carve.items():
            for s, kind, floor_y, (a0, a1) in passes:
                zone = min(self.zones - 1, int(s // self.zone_len))
                if kind == "slab" and floor_y <= top:
                    solid[(x, floor_y, z)] = self.slab_at(floor_y)
                    slabs.add((x, floor_y, z))
                for y in range(a0, a1 + 1):
                    if y > top:
                        continue  # open-air part of the entrance: leave the world as it is
                    air.add((x, y, z))
                    zone_of_air[(x, y, z)] = zone
                    solid.pop((x, y, z), None)
        # Lights in the ceiling on the centre line, and a ring of markers at every zone gate.
        lights: set[tuple[int, int, int]] = set()
        markers: set[tuple[int, int, int]] = set()
        s = self.light_every / 2
        while s < self.s_max:
            x, z = self.point(s)
            bx, bz = math.floor(x), math.floor(z)
            q = self.stepped(self.feet(s))
            ceil_y = (int(q) + 4) if q == math.floor(q) else (math.floor(q) + 4)
            if (bx, ceil_y, bz) in solid and ceil_y <= top:
                lights.add((bx, ceil_y, bz))
            s += self.light_every
        for zone in range(1, self.zones):
            s = zone * self.zone_len
            q = self.stepped(self.feet(s))
            ceil_y = (int(q) + 4) if q == math.floor(q) else (math.floor(q) + 4)
            for r in (self.radius - self.half_width - 0.6, self.radius, self.radius + self.half_width + 0.6):
                x, z = self.point(s, r)
                bx, bz = math.floor(x), math.floor(z)
                for y in range(math.floor(q), ceil_y + 1):
                    if (bx, y, bz) in solid and (bx, y, bz) not in slabs and y <= top:
                        markers.add((bx, y, bz))
        for spot in lights:
            solid[spot] = self.light
        for spot in markers:
            solid[spot] = self.marker
        # Ore candidates: rock blocks touching tunnel air (walls, floor, ceiling), never slabs or lights.
        candidates: dict[int, list[tuple[int, int, int]]] = {i: [] for i in range(self.zones)}
        rocks = {self.filler, self.deep_filler}
        for (x, y, z) in air:
            zone = zone_of_air[(x, y, z)]
            for dx, dy, dz in ((1, 0, 0), (-1, 0, 0), (0, 1, 0), (0, -1, 0), (0, 0, 1), (0, 0, -1)):
                spot = (x + dx, y + dy, z + dz)
                if solid.get(spot) in rocks and spot[1] <= top - 1:
                    candidates[zone].append(spot)
        for zone in candidates:
            candidates[zone] = sorted(set(candidates[zone]))
        tunnel_cols = set(carve)
        cells = [
            Cell(x, y, z, b, soft=(y == top and (x, z) not in tunnel_cols))
            for (x, y, z), b in solid.items()
        ]
        cells.extend(Cell(x, y, z, AIR) for (x, y, z) in air)
        cells.sort(key=lambda c: (c.block == AIR, c.y, c.x, c.z))
        return cells, candidates, {"lights": lights, "markers": markers, "air": air, "slabs": slabs}

    # ---- lift (17.11.2026) ----

    def lift(self) -> dict:
        """Bubble-column lift on the axis: soul sand at the bottom, water up to the plaza floor, and a short
        straight passage from every zone to it, closed by an open wooden door (doors hold water back).
        The column only pushes up, so it never leads into a closed zone."""
        cx, cz = self.center_x, self.center_z
        dirs = [(0, -1), (1, 0), (0, 1), (-1, 0)]  # s = m * pi/2 points this way (start -Z, clockwise)
        quarter = math.pi / 2
        inner = math.floor(self.radius - self.half_width) + 1   # passage reaches the tunnel's inner wall
        passages, air, doors = [], [], []
        for zone in range(self.zones):
            m = 3 * zone + 1                       # a quarter turn after the zone gate, never on a gate ring
            s = m * quarter
            dx, dz = dirs[m % 4]
            feet = math.ceil(self.stepped(self.feet(s)))
            passages.append((zone, dx, dz, feet))
            for r in range(2, inner + 1):
                for y in range(feet, feet + 3):
                    air.append((cx + dx * r, y, cz + dz * r))
            doors.append((cx + dx, feet, cz + dz, dx, dz))
        bottom = min(p[3] for p in passages)
        return {
            "soul": (cx, bottom - 1, cz),
            "water": [(cx, y, cz) for y in range(bottom, self.top_y + 1)],
            "air": air,
            "doors": doors,
            "passages": passages,
        }

    def lift_cells(self) -> set[tuple[int, int, int]]:
        data = self.lift()
        cells = set(data["air"]) | set(data["water"]) | {data["soul"]}
        for x, y, z, _dx, _dz in data["doors"]:
            cells.add((x, y, z))
            cells.add((x, y + 1, z))
        return cells

    def protects(self, x: int, y: int, z: int) -> bool:
        """Blocks players may not break or build: the whole rock cylinder, plus the open
        entrance trench a few blocks above ground."""
        if not self.in_cylinder(x, z):
            return False
        if self.base_y <= y <= self.top_y:
            return True
        return self.top_y < y <= self.top_y + 5 and self.in_band(x, z)

    def contains(self, x: float, y: float, z: float) -> bool:
        """Anyone (player or mob) inside the mine volume."""
        bx, by, bz = math.floor(x), math.floor(y), math.floor(z)
        return self.in_cylinder(bx, bz) and self.base_y <= by <= self.top_y + 3
