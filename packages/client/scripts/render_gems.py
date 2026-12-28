"""Renders the gems, tokens and wood in src/components/Gem/art.

Each gem is a convex solid bounded by its facets. Light is traced through it,
refracting on the way in and out and reflecting inside, which is what gives a cut
stone its pattern of bright and dark facets. Everything is original geometry: no
artwork of the published game is used.

    pip install numpy pillow
    python scripts/render_gems.py
"""

from __future__ import annotations

from collections.abc import Callable
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np
from PIL import Image, ImageFilter

ART = Path(__file__).parent.parent / "src/components/Gem/art"

# Shown at up to 46 CSS pixels, on phones with up to 3.5 device pixels to each.
SIZE = 160
SUPERSAMPLING = 4
BOUNCES = 9
# How much of a token the stone on it spans.
STONE_SCALE = 0.80

Array = np.ndarray


def normalize(v: Array) -> Array:
    return v / np.linalg.norm(v, axis=-1, keepdims=True)


def smoothstep(low: float, high: float, x: Array) -> Array:
    t = np.clip((x - low) / (high - low), 0, 1)
    return t * t * (3 - 2 * t)


# --- Light -------------------------------------------------------------------

# Direction, tightness and brightness of each lamp over the table; z is up.
LAMPS = [
    ((-0.55, 0.65, 0.75), 40, 7.0),
    ((0.75, 0.25, 0.65), 60, 3.5),
    ((-0.15, -0.85, 0.55), 30, 1.3),
    ((-0.95, -0.1, 0.35), 30, 1.5),
    ((0.35, 0.9, 0.3), 34, 1.6),
]


def surroundings(direction: Array) -> Array:
    """Brightness seen in each direction: a dark room with windows all round.

    The strong contrast is what makes a cut stone sparkle, and the darkness
    straight above, where the viewer is, keeps its flat top from looking milky.
    """
    up = direction[..., 2]
    around = np.arctan2(direction[..., 1], direction[..., 0])
    windows = smoothstep(0.15, 0.35, up) * smoothstep(0.93, 0.80, up)
    panes = smoothstep(-0.1, 0.35, np.cos(5 * around + 0.9))
    side = 0.55 + 0.45 * np.cos(around - np.radians(125))
    light = 0.06 + 0.10 * smoothstep(-0.4, 0.6, up) + 1.25 * windows * panes * side
    for lamp, tightness, brightness in LAMPS:
        facing = np.clip(direction @ normalize(np.array(lamp)), 0, 1)
        light = light + brightness * facing**tightness
    return light


# --- Cut stones --------------------------------------------------------------

Outline = Callable[[Array], Array]


class Stone:
    """The solid where normal . x <= distance holds for every facet."""

    def __init__(self) -> None:
        self.normals: list[Array] = []
        self.distances: list[float] = []

    def facet(self, azimuth: float, tilt: float, reach: float, height: float) -> None:
        """Adds a facet tilted from the horizontal, `reach` from the axis at `height`.

        A negative tilt faces down.
        """
        a, t = np.radians(azimuth), np.radians(abs(tilt))
        normal = np.array([np.sin(t) * np.cos(a), np.sin(t) * np.sin(a), np.cos(t)])
        if tilt < 0:
            normal[2] *= -1
        self.normals.append(normal)
        self.distances.append(float(np.sin(t) * reach + normal[2] * height))

    def arrays(self) -> tuple[Array, Array]:
        return np.array(self.normals), np.array(self.distances)


def support(corners: Array) -> Outline:
    """How far the outline through `corners` reaches in each direction."""

    def reach(azimuth: Array) -> Array:
        a = np.radians(azimuth)
        return np.max(corners @ np.stack([np.cos(a), np.sin(a)]), axis=0)

    return reach


def brilliant(outline: Outline, folds: int, turn: float = 0.0, table: float = 0.36) -> Stone:
    """The classic many-facetted cut, fitted to an outline."""
    stone = Stone()
    step = 360 / folds
    stone.facet(0, 0, 0, table)
    for i in range(folds):
        main = turn + i * step
        half = main + step / 2
        stone.facet(main, 38, outline(main), 0.03)
        stone.facet(half, 24, outline(half) * 0.80, 0.215)
        stone.facet(main, -42, outline(main), -0.03)
        for side in (-0.25, 0.25):
            upper = main + side * step
            stone.facet(upper, 46, outline(upper), 0.03)
            stone.facet(upper, -45.5, outline(upper), -0.03)
            stone.facet(upper, 90, outline(upper), 0)
    return stone


def step_cut(corners: Array, azimuths: list[float], table: float = 0.30) -> Stone:
    """Long facets in terraces parallel to the edge."""
    stone = Stone()
    reach = support(corners)
    stone.facet(0, 0, 0, table)
    for azimuth in azimuths:
        edge = reach(azimuth)
        stone.facet(azimuth, 90, edge, 0)
        stone.facet(azimuth, 58, edge, 0.03)
        stone.facet(azimuth, 44, edge * 0.93, 0.14)
        stone.facet(azimuth, 30, edge * 0.82, 0.24)
        stone.facet(azimuth, -56, edge, -0.03)
        stone.facet(azimuth, -46, edge * 0.86, -0.26)
        stone.facet(azimuth, -36, edge * 0.60, -0.54)
    return stone


def ellipse(width: float, height: float) -> Outline:
    return lambda a: np.hypot(width * np.cos(np.radians(a)), height * np.sin(np.radians(a)))


def cushion(size: float, roundness: float) -> Outline:
    """A square with generously rounded corners."""
    inner = size - roundness
    return lambda a: (
        roundness + inner * (np.abs(np.cos(np.radians(a))) + np.abs(np.sin(np.radians(a))))
    )


def cut_corner_box(width: float, height: float, corner: float) -> Array:
    w, h, c = width, height, corner
    return np.array(
        [
            (w, h - c),
            (w - c, h),
            (c - w, h),
            (-w, h - c),
            (-w, c - h),
            (c - w, -h),
            (w - c, -h),
            (w, c - h),
        ]
    )


def lozenge(size: float) -> Array:
    """A square on its corner, with the tips taken off."""
    a = np.radians(45)
    turn = np.array([[np.cos(a), np.sin(a)], [-np.sin(a), np.cos(a)]])
    return cut_corner_box(size, size, size * 0.24) @ turn


# Per gem: its shape, and how much red, green and blue light it swallows.
STONES: dict[str, tuple[Stone, tuple[float, float, float]]] = {
    "white": (brilliant(ellipse(0.95, 0.95), 8, 22.5), (0.05, 0.035, 0.015)),
    "blue": (brilliant(ellipse(0.78, 0.98), 8), (2.3, 1.05, 0.05)),
    "green": (
        step_cut(cut_corner_box(0.72, 0.94, 0.27), [0, 52, 90, 128, 180, 232, 270, 308]),
        (2.4, 0.12, 1.15),
    ),
    "red": (brilliant(cushion(0.80, 0.42), 8), (0.04, 2.6, 1.9)),
    "black": (step_cut(lozenge(0.76), [0, 45, 90, 135, 180, 225, 270, 315]), (1.5, 1.6, 1.25)),
}

# How brightly each stone is lit, to even them out.
EXPOSURE = {"white": 2.1, "blue": 1.7, "green": 1.35, "red": 2.0, "black": 1.25}
# How much of the glare off the surface to keep: all of it would wash the colour out.
GLARE = {"white": 1.0, "blue": 0.45, "green": 0.6, "red": 0.35, "black": 1.0}

REFRACTION = 1.95
# Red bends less than blue, for a little fire.
SPREAD = (-0.02, 0.0, 0.03)


# Light let through by each fifth of the stone that stands for any colour.
WILD_TINTS = [
    (1.0, 1.0, 0.95),
    (0.10, 0.32, 1.0),
    (0.08, 0.80, 0.22),
    (1.0, 0.07, 0.07),
    (0.22, 0.18, 0.32),
]


def stain(stone: Array) -> Array:
    """Turns the clear stone into one of all five colours."""
    x, y = grid()
    turn = (np.arctan2(x, y) / (2 * np.pi)) % 1 * len(WILD_TINTS)
    out = stone.copy()
    out[..., :3] *= 1.15 * np.array(WILD_TINTS)[turn.astype(int) % len(WILD_TINTS)]
    return out


def fresnel(cos_in: Array, ratio: float) -> tuple[Array, Array]:
    """Share of light reflected, and the cosine of the refracted ray."""
    sin2 = ratio**2 * (1 - cos_in**2)
    cos_out = np.sqrt(np.clip(1 - sin2, 0, 1))
    parallel = (cos_in - ratio * cos_out) / (cos_in + ratio * cos_out + 1e-9)
    across = (ratio * cos_in - cos_out) / (ratio * cos_in + cos_out + 1e-9)
    return np.where(sin2 >= 1, 1.0, (parallel**2 + across**2) / 2), cos_out


def grid() -> tuple[Array, Array]:
    n = SIZE * SUPERSAMPLING
    line = (np.arange(n) + 0.5) / n * 2 - 1
    x, y = np.meshgrid(line, -line)
    return x, y


def render_stone(name: str) -> Array:
    """Linear-light RGBA of a stone seen from straight above."""
    stone, absorption = STONES[name]
    normals, distances = stone.arrays()
    x, y = grid()
    origin = np.stack([x.ravel(), y.ravel(), np.full(x.size, 3.0)], axis=1)

    # The first facet from above is where every downward half-space is entered.
    facing = normals[:, 2] > 1e-6
    entry_height = (distances[facing] - origin[:, :2] @ normals[facing, :2].T) / normals[facing, 2]
    first = np.argmin(entry_height, axis=1)
    start = origin.copy()
    start[:, 2] = entry_height[np.arange(len(first)), first]
    inside = np.all(start @ normals.T <= distances + 1e-6, axis=1)

    image = np.zeros((x.size, 4))
    image[inside, 3] = 1
    start = start[inside]
    normal = normals[facing][first[inside]]
    down = np.array([0.0, 0.0, -1.0])
    cos_in = -(normal @ down)
    mirrored = down + 2 * cos_in[:, None] * normal

    for channel in range(3):
        index = REFRACTION + SPREAD[channel]
        share, cos_out = fresnel(cos_in, 1 / index)
        light = GLARE[name] * share * surroundings(mirrored)
        ray = down / index + (cos_in / index - cos_out)[:, None] * normal
        position, strength = start, 1 - share
        for _ in range(BOUNCES):
            along = ray @ normals.T
            with np.errstate(divide="ignore", invalid="ignore"):
                travel = np.where(along > 1e-7, (distances - position @ normals.T) / along, np.inf)
            hit = np.argmin(travel, axis=1)
            length = np.clip(travel[np.arange(len(hit)), hit], 0, 4)
            position = position + length[:, None] * ray
            strength = strength * np.exp(-absorption[channel] * length)
            wall = normals[hit]
            cos_wall = np.sum(ray * wall, axis=1)
            share, cos_out = fresnel(cos_wall, index)
            leaving = index * ray + (cos_out - index * cos_wall)[:, None] * wall
            light = light + strength * (1 - share) * surroundings(leaving)
            strength = strength * share
            ray = ray - 2 * cos_wall[:, None] * wall
        image[inside, channel] = EXPOSURE[name] * light
    return image.reshape(*x.shape, 4)


# --- Metal, enamel and pearl ---------------------------------------------------

GOLD = np.array([1.0, 0.56, 0.13])
# What the stone of each colour lies on.
ENAMEL = {
    "white": (0.34, 0.33, 0.30),
    "blue": (0.012, 0.045, 0.20),
    "green": (0.008, 0.10, 0.045),
    "red": (0.20, 0.010, 0.014),
    "black": (0.022, 0.020, 0.030),
    "pearl": (0.30, 0.10, 0.17),
}


def relief_normals(height: Array) -> Array:
    pixel = 2 / height.shape[0]
    down, across = np.gradient(height, pixel)
    return normalize(np.stack([-across, down, np.ones_like(height)], axis=-1))


def reflect_up(normals: Array) -> Array:
    """Where a view from straight above bounces to."""
    mirrored = 2 * normals[..., 2:3] * normals
    mirrored[..., 2] -= 1
    return mirrored


def metal(height: Array, tint: Array = GOLD) -> Array:
    normals = relief_normals(height)
    lit = np.clip(normals @ normalize(np.array(LAMPS[0][0])), 0, 1)
    return tint * (0.05 + 0.55 * lit**2 + 0.45 * surroundings(reflect_up(normals)))[..., None]


def bump(r: Array, middle: float, half_width: float, rise: float) -> Array:
    """A rounded ring standing out of the surface."""
    return rise * np.sqrt(np.clip(1 - ((r - middle) / half_width) ** 2, 0, 1))


def star(x: Array, y: Array, points: int, outer: float, inner: float) -> Array:
    """Distance into a star, zero at its outline and one at its centre."""
    sector = np.pi / points
    a = np.abs((np.arctan2(x, y) + sector) % (2 * sector) - sector)
    r = np.hypot(x, y)
    # The edge from the tip (outer, 0) to the notch (inner, sector).
    tip = np.array([outer, 0.0])
    notch = np.array([inner * np.cos(sector), inner * np.sin(sector)])
    edge = notch - tip
    outward = np.array([edge[1], -edge[0]])
    reach = outward @ tip
    return np.clip(1 - (r * np.cos(a) * outward[0] + r * np.sin(a) * outward[1]) / reach, 0, 1)


def disc_alpha(r: Array, radius: float) -> Array:
    return (r <= radius).astype(float)


def render_chip(name: str) -> Array:
    """The token without its stone: an enamelled disc in a gold rim."""
    x, y = grid()
    r = np.hypot(x, y)
    enamel = np.array(ENAMEL[name])
    dome = 0.10 * (1 - (r / 0.84) ** 2)
    gloss = surroundings(reflect_up(relief_normals(dome)))
    lit = 0.55 + 0.75 * smoothstep(-1, 1, (y - x) / 1.6)
    # Fine rays, engraved under the enamel.
    rays = 1 + 0.16 * np.cos(np.arctan2(y, x) * 40) * smoothstep(0.35, 0.8, r)
    # The rim casts a shadow on the side the light comes from.
    shade = 1 - 0.55 * smoothstep(0.72, 0.87, np.hypot(x + 0.05, y - 0.05))
    face = enamel * (lit * rays * shade)[..., None] + 0.035 * gloss[..., None]
    rim = metal(bump(r, 0.92, 0.068, 0.07))
    image = np.where((r > 0.853)[..., None], rim, face)
    return np.concatenate([image, disc_alpha(r, 0.985)[..., None]], axis=-1)


def render_coin() -> Array:
    x, y = grid()
    r = np.hypot(x, y)
    height = bump(r, 0.90, 0.085, 0.075) + bump(r, 0.735, 0.022, 0.02)
    # Beads between the two rings, a faceted star in the middle.
    a = np.arctan2(y, x)
    beads = np.hypot(
        r - 0.785 - 0.005, (((a * 36 / (2 * np.pi)) % 1) - 0.5) * 2 * np.pi * 0.785 / 36
    )
    height += 0.02 * np.sqrt(np.clip(1 - (beads / 0.045) ** 2, 0, 1)) * (r < 0.84)
    body = star(x, y, 5, 0.62, 0.27)
    height += 0.24 * body
    field = 1 - 0.38 * ((body <= 0) & (r < 0.71))
    return np.concatenate(
        [metal(height) * field[..., None], disc_alpha(r, 0.985)[..., None]], axis=-1
    )


def render_pearl() -> Array:
    x, y = grid()
    r = np.hypot(x, y) / 0.93
    z = np.sqrt(np.clip(1 - r**2, 0, 1))
    normals = np.stack([x / 0.93, y / 0.93, z], axis=-1)
    key = np.clip(normals @ normalize(np.array(LAMPS[0][0])), 0, 1)
    fill = np.clip(normals @ normalize(np.array([0.7, -0.7, 0.35])), 0, 1)
    pink, cream, violet = (
        np.array(c) for c in ((0.95, 0.36, 0.55), (1.0, 0.70, 0.74), (0.60, 0.42, 0.95))
    )
    # Layers of nacre shift in colour towards the edge.
    body = (
        pink * 0.26
        + cream * (0.72 * key[..., None] ** 1.2)
        + violet * (0.20 * fill[..., None] ** 2)
    )
    edge = (1 - z)[..., None] ** 2.2
    body = body * (1 - 0.5 * edge) + violet * 0.18 * edge
    gloss = surroundings(reflect_up(normals)) * (0.05 + 0.4 * (1 - z) ** 4)
    return np.concatenate([body + gloss[..., None], disc_alpha(r, 1.0)[..., None]], axis=-1)


# --- Wood ----------------------------------------------------------------------

WOOD_SIZE = (440, 520)
PLANKS = 5


def smooth_noise(rng: np.random.Generator, shape: tuple[int, int], cells: tuple[int, int]) -> Array:
    coarse = Image.fromarray(rng.random(cells).astype(np.float32))
    return np.asarray(coarse.resize((shape[1], shape[0]), Image.Resampling.BICUBIC))


def render_wood() -> Image.Image:
    """Dark planks lying side by side, for the board."""
    width, height = WOOD_SIZE
    rng = np.random.default_rng(7)
    rows = []
    plank_height = height // PLANKS
    for _ in range(PLANKS):
        shape = (plank_height, width)
        y = np.arange(plank_height)[:, None] / plank_height
        # Rings of the tree, cut lengthwise: stripes bent by slow noise.
        bend = smooth_noise(rng, shape, (4, 5))
        rings = 0.5 + 0.5 * np.sin(2 * np.pi * (5 * y + 3.2 * bend + rng.random()))
        fibre = smooth_noise(rng, shape, (plank_height // 2, 14))
        tone = 0.72 + 0.22 * rings**2 + 0.30 * (fibre - 0.5) + 0.16 * (rng.random() - 0.5)
        # Rounded edges, with a dark gap between planks.
        edge = np.minimum(y, 1 - y) * plank_height
        tone = tone * (0.25 + 0.75 * smoothstep(0, 5, edge)) + 0.10 * (
            (y * plank_height > 3) & (y * plank_height < 5)
        )
        rows.append(tone)
    tone = np.concatenate(rows)[..., None]
    colour = np.array([104, 58, 42]) * tone
    return Image.fromarray(np.clip(colour, 0, 255).astype(np.uint8), "RGB")


# --- Pictures ------------------------------------------------------------------


def shrink(image: Array, factor: int) -> Array:
    """Averages blocks of pixels, weighted by how opaque they are."""
    n = image.shape[0] // factor
    solid = image.copy()
    solid[..., :3] = np.clip(solid[..., :3], 0, 4) * solid[..., 3:]
    small = solid.reshape(n, factor, n, factor, 4).mean(axis=(1, 3))
    small[..., :3] /= np.maximum(small[..., 3:], 1e-6)
    return small


def lay_on(chip: Array, stone: Array) -> Array:
    """Puts a stone on a chip, with the shadow it casts."""
    n = SIZE * SUPERSAMPLING
    inner = round(n * STONE_SCALE)
    small = Image.fromarray((np.clip(stone[..., 3], 0, 1) * 255).astype(np.uint8)).resize(
        (inner, inner)
    )
    alpha = np.zeros((n, n))
    at = (n - inner) // 2
    alpha[at : at + inner, at : at + inner] = np.asarray(small) / 255
    colour = np.zeros((n, n, 3))
    for channel in range(3):
        layer = Image.fromarray(stone[..., channel].astype(np.float32)).resize((inner, inner))
        colour[at : at + inner, at : at + inner, channel] = np.asarray(layer)

    drop = round(n * 0.018)
    cast = np.roll(alpha, (drop, drop), axis=(0, 1))
    soft = Image.fromarray((cast * 255).astype(np.uint8)).filter(
        ImageFilter.GaussianBlur(n * 0.018)
    )
    shadow = 0.75 * np.asarray(soft)[..., None] / 255
    out = chip.copy()
    under = chip[..., :3] * (1 - shadow)
    out[..., :3] = under * (1 - alpha[..., None]) + colour * alpha[..., None]
    return out


def to_picture(image: Array) -> Image.Image:
    small = shrink(image, SUPERSAMPLING)
    # Like film: highlights roll off instead of clipping, and shadows stay deep.
    exposed = 1 - np.exp(-1.7 * small[..., :3])
    encoded = np.clip(exposed, 0, 1) ** (1 / 2.2)
    encoded = encoded + 0.35 * (encoded * encoded * (3 - 2 * encoded) - encoded)
    rgba = np.concatenate([encoded, np.clip(small[..., 3:], 0, 1)], axis=-1)
    return Image.fromarray((rgba * 255 + 0.5).astype(np.uint8), "RGBA")


def main() -> None:
    ART.mkdir(parents=True, exist_ok=True)
    with ProcessPoolExecutor(max_workers=3) as pool:
        stones = dict(zip(STONES, pool.map(render_stone, STONES), strict=True))
    # Cards only ever give the cut stones.
    pictures = {f"gem-{name}": stone for name, stone in stones.items()}
    pictures["gem-wild"] = stain(stones["white"])
    stones["pearl"] = render_pearl()
    pictures |= {
        f"token-{name}": lay_on(render_chip(name), stone) for name, stone in stones.items()
    }
    pictures["token-gold"] = render_coin()
    render_wood().save(ART / "wood.webp", quality=72, method=6)
    for name, image in pictures.items():
        path = ART / f"{name}.webp"
        to_picture(image).save(path, quality=88, method=6)
        print(f"{path.name}: {path.stat().st_size / 1024:.1f} kB")


if __name__ == "__main__":
    main()
