"""Aircraft models and liveries as plain numpy geometry (no bpy), so the app can list and test them without Blender.

Measurements are in metres: x to the right, s from the nose to the tail, z up from the centre of the fuselage.
The proportions follow the real aircraft, details are simplified. Liveries show the colours only, no logos.
"""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field

import numpy as np

NOSE_RINGS, BODY_RINGS, SEGMENTS = 50, 300, 128  # fine enough to carry the livery as vertex colours
WINDOW, GLASS = "#39424f", "#10151d"
METAL, LIP, FAN = "#6d7278", "#c9ccd0", "#15171a"
Mask = Callable[[np.ndarray, np.ndarray, np.ndarray], np.ndarray]  # (x, s, z) in metres -> where to paint


@dataclass(frozen=True)
class Livery:
    name: str
    fuselage: str
    fin: str
    engine: str
    wing: str = "#bfc4ca"
    stabilizer: str = "#bfc4ca"
    winglet: str = ""  # default: as the fin
    layers: tuple[tuple[str, str, Mask], ...] = ()  # (part, colour, mask), later ones cover earlier ones


@dataclass(frozen=True)
class Surface:
    """Wing-like body through cross sections (x, s of the leading edge, z, chord, cant in degrees)."""
    part: str
    sections: tuple[tuple[float, float, float, float, float], ...]
    thickness: float = 0.11
    mirrored: bool = True


@dataclass(frozen=True)
class Engine:
    x: float
    s: float  # air intake
    z: float
    diameter: float
    length: float


@dataclass(frozen=True)
class Plane:
    name: str
    length: float  # of the fuselage
    radius: float
    nose: float    # length of the rounded nose
    tail: float    # where the tail cone starts
    cockpit: tuple[float, float, float, float]            # windscreen: s from, to, z from, to
    windows: tuple[tuple[float, float, float], ...]       # rows: s from, to, z
    window_size: tuple[float, float]                      # distance, height
    surfaces: tuple[Surface, ...]
    engines: tuple[Engine, ...]
    upper_deck: bool = False
    liveries: dict[str, Livery] = field(default_factory=dict)


# --- Geometry ----------------------------------------------------------------------------------

def smooth(x: np.ndarray) -> np.ndarray:
    x = np.clip(x, 0, 1)
    return x * x * (3 - 2 * x)


def srgb(color: str) -> np.ndarray:
    """Linear RGB of '#rrggbb'."""
    c = np.array([int(color[i:i + 2], 16) for i in (1, 3, 5)]) / 255
    return np.where(c <= 0.04045, c / 12.92, ((c + 0.055) / 1.055) ** 2.4)


class Builder:
    """Collects grids of vertices, all in (x, s, z)."""

    def __init__(self) -> None:
        self.vertices: list[np.ndarray] = []
        self.colors: list[np.ndarray] = []
        self.faces: list[np.ndarray] = []
        self.count = 0

    def grid(self, points: np.ndarray, colors: np.ndarray) -> None:
        """points: (rows, columns, 3); the columns form closed loops."""
        rows, cols = points.shape[:2]
        i, j = np.meshgrid(np.arange(rows - 1), np.arange(cols), indexing="ij")
        k = (j + 1) % cols
        quads = np.stack([i * cols + j, i * cols + k, (i + 1) * cols + k, (i + 1) * cols + j], axis=-1)
        self.faces.append(quads.reshape(-1, 4) + self.count)
        self.vertices.append(points.reshape(-1, 3))
        self.colors.append(np.broadcast_to(colors, points.shape).reshape(-1, 3))
        self.count += rows * cols


def paint(livery: Livery, part: str, points: np.ndarray) -> np.ndarray:
    base = getattr(livery, part) or livery.fin
    colors = np.broadcast_to(srgb(base), points.shape).copy()
    for target, color, mask in livery.layers:
        if target == part:
            colors[mask(*np.moveaxis(points, -1, 0))] = srgb(color)
    return colors


def add_fuselage(out: Builder, plane: Plane, livery: Livery, detail: float) -> None:
    nose_rings, body_rings, segments = (round(detail * n) for n in (NOSE_RINGS, BODY_RINGS, SEGMENTS))
    step = (plane.length - plane.nose) / body_rings
    s = np.concatenate([plane.nose * (1 - np.cos(np.linspace(0, np.pi / 2, nose_rings, endpoint=False))),
                        plane.nose + step * np.arange(body_rings + 1)])[:, None]
    angle = np.linspace(0, 2 * np.pi, segments, endpoint=False)[None]
    ahead = 1 - np.clip(s / plane.nose, 0, 1)
    taper = 1 - 0.93 * np.clip((s - plane.tail) / (plane.length - plane.tail), 0, 1) ** 1.6
    radius = plane.radius * np.sqrt(1 - ahead ** 2) ** 1.1 * taper * np.ones_like(angle)
    centre = plane.radius * (0.6 * (1 - taper) - 0.25 * ahead ** 2)
    if plane.upper_deck:  # second, smaller circle on top of the first
        height = smooth((s - 0.8) / 8.5) * (1 - smooth((s - 28) / 13))
        lift, upper = 0.57 * plane.radius * height, 0.85 * plane.radius * height
        other = lift * np.cos(angle) + np.sqrt(upper ** 2 - (lift * np.sin(angle)) ** 2)
        blend = np.clip(1 - np.abs(radius - other) / (0.2 * plane.radius), 0, 1) * height
        radius = np.maximum(radius, other) + 0.05 * plane.radius * blend ** 2
    points = np.stack([radius * np.sin(angle), s * np.ones_like(angle), centre + radius * np.cos(angle)], axis=-1)
    colors = paint(livery, "fuselage", points)
    z = points[..., 2]
    pitch, height = plane.window_size
    period = max(2, round(pitch / step))
    for start, end, level in plane.windows:
        index = np.round((s - start) / step).astype(int)
        count = int((end - start) / step) // period * period
        shown = (index >= 0) & (index < count) & (index % period < period / 2)
        colors[shown & (np.abs(z - level) < height / 2)] = srgb(WINDOW)
    start, end, low, high = plane.cockpit
    colors[(s > start) & (s < end) & (z > low) & (z < high)] = srgb(GLASS)
    out.grid(points, colors)


def add_surface(out: Builder, surface: Surface, livery: Livery, detail: float, color: str | None = None) -> None:
    sections = np.array(surface.sections, float)
    steps = 1 + round(40 * detail) * (len(sections) - 1)
    at = np.linspace(0, len(sections) - 1, steps)
    x, s, z, chord, cant = (np.interp(at, np.arange(len(sections)), column)[:, None] for column in sections.T)
    c = (1 - np.cos(np.linspace(0, np.pi, round(60 * detail)))) / 2
    half = 5 * surface.thickness * (0.2969 * np.sqrt(c) - 0.126 * c - 0.3516 * c ** 2 + 0.2843 * c ** 3 - 0.1036 * c ** 4)
    along = np.concatenate([c[::-1], c[1:-1]])[None]
    across = np.concatenate([half[::-1], -half[1:-1]])[None] * chord
    cant = np.radians(cant)
    points = np.stack([x - across * np.sin(cant), s + along * chord, z + across * np.cos(cant)], axis=-1)
    tip = points[-1:].mean(axis=1, keepdims=True) * np.ones_like(points[-1:])
    points = np.concatenate([points, tip])
    colors = srgb(color) if color else paint(livery, surface.part, points)
    out.grid(points, colors)
    if surface.mirrored:
        out.grid(points * [-1, 1, 1], colors)


def add_engine(out: Builder, engine: Engine, livery: Livery) -> None:
    d, n = engine.diameter, engine.length
    profile = [(0.18 * n, 0, FAN), (0.18 * n, 0.40 * d, FAN), (0.02 * n, 0.43 * d, FAN), (0, 0.45 * d, LIP),
               (0.02 * n, 0.475 * d, LIP), (0.05 * n, 0.485 * d, LIP), (0.06 * n, 0.487 * d, ""), (0.3 * n, 0.5 * d, ""),
               (0.6 * n, 0.48 * d, ""), (0.85 * n, 0.40 * d, ""), (0.86 * n, 0.33 * d, METAL), (n, 0.24 * d, METAL),
               (n, 0.16 * d, FAN), (1.12 * n, 0, METAL)]
    angle = np.linspace(0, 2 * np.pi, 40, endpoint=False)
    rings = np.array([[(r * np.sin(a), ds, r * np.cos(a)) for a in angle] for ds, r, _ in profile])
    for side in (1, -1):
        points = rings + [side * engine.x, engine.s, engine.z]
        colors = paint(livery, "engine", points)
        for row, (_, _, color) in enumerate(profile):
            if color:
                colors[row] = srgb(color)
        out.grid(points, colors)


def lights(plane: Plane, body: np.ndarray) -> np.ndarray:
    """Places of the lights: left and right wing tip, tail, top and bottom of the fuselage."""
    x, s, z, chord, _ = next(surface for surface in plane.surfaces if surface.part == "wing").sections[-1]
    middle = body[np.abs(body[:, 1] - 0.45 * plane.length) < plane.length / 40, 2]
    return np.array([(-x, s + chord / 4, z), (x, s + chord / 4, z), (0, plane.length, body[-1, 2]),
                     (0, 0.45 * plane.length, middle.max()), (0, 0.45 * plane.length, middle.min())])


def build(model: str, livery: str) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Vertices, quads and linear vertex colours. Nose +Y, up +Z, the longer of length and span is 2 units."""
    return build_with_lights(model, livery)[:3]


def build_with_lights(model: str, livery: str, detail: float = 1) -> tuple[np.ndarray, ...]:
    """As build(), and the places of the lights and of the exhausts on the right. detail < 1 gives a coarser mesh."""
    plane = PLANES[model]
    colors = plane.liveries[livery]
    out = Builder()
    add_fuselage(out, plane, colors, detail)
    for surface in plane.surfaces:
        add_surface(out, surface, colors, detail, METAL if surface.part == "pylon" else None)
    for engine in plane.engines:
        add_engine(out, engine, colors)
    points = np.concatenate(out.vertices)
    low, high = points.min(axis=0), points.max(axis=0)
    middle = [0, (low[1] + high[1]) / 2, 0]
    scale = np.array([1, -1, 1]) * 2 / max((high - low)[:2])
    return ((points - middle) * scale, np.concatenate(out.faces), np.concatenate(out.colors),
            (lights(plane, out.vertices[0]) - middle) * scale,
            (np.array([(engine.x, engine.s + engine.length, engine.z) for engine in plane.engines]) - middle) * scale)


def choose(model: str = "", livery: str = "") -> tuple[str, str]:
    """Fill in defaults; raise ValueError with a message for the user if there is no such combination."""
    model = model or next(iter(PLANES))
    if model not in PLANES:
        raise ValueError(f"Unbekanntes Flugzeug. Möglich sind: {', '.join(PLANES)}.")
    liveries = PLANES[model].liveries
    livery = livery or next(iter(liveries))
    if livery not in liveries:
        raise ValueError(f"Unbekannte Lackierung für {PLANES[model].name}. Möglich sind: {', '.join(liveries)}.")
    return model, livery


def catalog() -> list[dict]:
    return [{"id": model, "name": plane.name,
             "liveries": [{"id": key, "name": livery.name} for key, livery in plane.liveries.items()]}
            for model, plane in PLANES.items()]


# --- Models ------------------------------------------------------------------------------------

def pylon(x: float, s: float, low: float, high: float, chord: float) -> Surface:
    return Surface("pylon", ((x, s, low, chord, 90), (x, s + 0.25 * chord, high, chord, 90)), 0.08)


WHITE, NAVY = "#f4f5f7", "#071d4f"
LH_YELLOW, SKY, RED = "#ffad00", "#7fbfe3", "#c4122f"


def ring(s0: float, z0: float, outer: float, inner: float = 0) -> Mask:
    return lambda x, s, z: (np.hypot(s - s0, z - z0) < outer) & (np.hypot(s - s0, z - z0) >= inner)


PLANES: dict[str, Plane] = {  # the first entries are the defaults
    "a320": Plane(
        "Airbus A320", length=37.5, radius=2.0, nose=4.6, tail=25.0,
        cockpit=(0.5, 2.5, 0.5, 1.05), windows=((5.5, 30.5, 0.45),), window_size=(0.9, 0.5),
        surfaces=(
            Surface("wing", ((0, 11.4, -1.1, 8.2, 0), (2, 12.5, -1.0, 7.0, 0), (6.4, 14.9, -0.6, 4.3, 0),
                             (16.9, 20.3, 0.5, 1.7, 0))),
            Surface("winglet", ((16.9, 20.3, 0.5, 1.7, 0), (17.5, 20.9, 0.9, 1.4, 55), (17.9, 22.2, 2.8, 0.6, 80)), 0.09),
            Surface("stabilizer", ((0, 31.0, 0.8, 4.6, 0), (6.2, 34.7, 1.3, 1.5, 0)), 0.09),
            Surface("fin", ((0, 27.6, 1.5, 7.6, 90), (0, 29.0, 2.4, 6.0, 90), (0, 33.4, 7.9, 2.2, 90)), 0.1, False),
            pylon(5.75, 12.4, -1.7, -0.8, 4.2)),
        engines=(Engine(5.75, 10.6, -2.0, 2.5, 4.8),),
        liveries={
            "lufthansa": Livery("Lufthansa", WHITE, NAVY, WHITE, winglet=WHITE, layers=(
                ("fuselage", NAVY, lambda x, s, z: s > 29.6 - 0.9 * z),
                ("fin", WHITE, ring(33.0, 5.0, 1.3, 1.0)))),
            "easyjet": Livery("easyJet", WHITE, "#ff6600", "#ff6600", layers=(
                ("fuselage", "#ff6600", lambda x, s, z: s > 25.5 - 2.2 * z),)),
            "condor": Livery("Condor (Streifen)", WHITE, WHITE, WHITE, winglet="#ffb400", layers=(
                ("fuselage", "#ffb400", lambda x, s, z: s % 3.0 < 1.5),
                ("fin", "#ffb400", lambda x, s, z: s % 3.0 < 1.5))),
        }),
    "a340-600": Plane(
        "Airbus A340-600", length=75.0, radius=2.85, nose=6.6, tail=56.0,
        cockpit=(0.8, 3.6, 0.75, 1.45), windows=((8.0, 65.0, 0.6),), window_size=(1.2, 0.6),
        surfaces=(
            Surface("wing", ((0, 25.5, -1.6, 15.0, 0), (2.8, 27.4, -1.5, 13.0, 0), (9.6, 32.0, -0.8, 8.6, 0),
                             (31.0, 46.0, 1.5, 2.8, 0))),
            Surface("winglet", ((31.0, 46.0, 1.5, 2.8, 0), (31.9, 47.2, 2.1, 2.3, 55), (32.5, 49.4, 4.9, 1.0, 80)), 0.09),
            Surface("stabilizer", ((0, 63.5, 1.0, 7.6, 0), (9.9, 70.6, 1.9, 2.4, 0)), 0.09),
            Surface("fin", ((0, 58.0, 2.2, 13.0, 90), (0, 60.5, 3.2, 10.2, 90), (0, 68.6, 11.6, 3.8, 90)), 0.1, False),
            pylon(9.5, 29.4, -2.6, -1.1, 6.5), pylon(19.3, 35.4, -1.5, 0.1, 5.0)),
        engines=(Engine(9.5, 26.6, -3.1, 3.2, 6.4), Engine(19.3, 33.0, -2.0, 3.2, 6.4)),
        liveries={
            "lufthansa": Livery("Lufthansa", WHITE, NAVY, WHITE, winglet=WHITE, layers=(
                ("fuselage", NAVY, lambda x, s, z: s > 62.0 - 1.0 * z),
                ("fin", WHITE, ring(68.2, 7.3, 2.1, 1.65)))),
            "virgin-atlantic": Livery("Virgin Atlantic", "#eceef1", RED, RED, layers=(
                ("fuselage", RED, lambda x, s, z: s > 64.5 - 1.5 * z),)),
            "iberia": Livery("Iberia", WHITE, "#d7192d", WHITE, winglet="#d7192d", layers=(
                ("fuselage", "#d7192d", lambda x, s, z: s > 57.0 - 2.5 * z),
                ("fuselage", "#ffb81c", lambda x, s, z: s > 66.0 - 2.5 * z),
                ("fin", "#ffb81c", lambda x, s, z: s > 68.0 + 0.45 * (z - 3)))),
        }),
    "b747-8": Plane(
        "Boeing 747-8", length=75.0, radius=3.25, nose=9.0, tail=55.0,
        cockpit=(3.0, 7.0, 2.9, 3.65), windows=((8.5, 65.0, 0.75), (9.5, 33.0, 3.55)), window_size=(1.2, 0.65),
        upper_deck=True,
        surfaces=(
            Surface("wing", ((0, 19.0, -1.9, 21.0, 0), (3.2, 21.8, -1.8, 18.0, 0), (12.5, 29.9, -1.0, 10.4, 0),
                             (30.5, 45.6, 1.1, 4.4, 0), (34.2, 50.4, 1.7, 1.0, 0))),
            Surface("stabilizer", ((0, 62.0, 1.6, 10.5, 0), (11.1, 71.3, 2.6, 2.9, 0)), 0.09),
            Surface("fin", ((0, 55.0, 2.6, 17.0, 90), (0, 58.5, 3.8, 13.0, 90), (0, 69.3, 13.4, 4.4, 90)), 0.1, False),
            pylon(11.7, 27.0, -3.2, -1.3, 8.0), pylon(20.8, 34.6, -2.2, -0.3, 6.5)),
        engines=(Engine(11.7, 23.4, -3.7, 3.4, 6.6), Engine(20.8, 31.3, -2.7, 3.4, 6.6)),
        liveries={
            "lufthansa": Livery("Lufthansa", WHITE, NAVY, WHITE, layers=(
                ("fuselage", NAVY, lambda x, s, z: s > 60.5 - 1.0 * z),
                ("fin", WHITE, ring(68.3, 8.3, 2.5, 2.0)))),
            "lufthansa-retro": Livery("Lufthansa Retro", WHITE, NAVY, "#a9aeb4", layers=(
                ("fuselage", "#a9aeb4", lambda x, s, z: z < 0),
                ("fuselage", NAVY, lambda x, s, z: (z > -0.1) & (z < 1.6) & (s > 3)),
                ("fin", LH_YELLOW, ring(68.0, 8.0, 2.4)))),
            "korean-air": Livery("Korean Air", SKY, SKY, "#d9dde1", layers=(
                ("fuselage", "#c4c9ce", lambda x, s, z: z < -0.3),
                ("fuselage", WHITE, lambda x, s, z: z < -0.9))),
        }),
    "global-7500": Plane(
        "Bombardier Global 7500", length=32.3, radius=1.35, nose=4.6, tail=21.5,
        cockpit=(0.8, 3.0, 0.35, 0.8), windows=((6.0, 20.5, 0.35),), window_size=(1.1, 0.5),
        surfaces=(
            Surface("wing", ((0, 11.6, -0.95, 8.0, 0), (1.4, 12.6, -0.9, 6.9, 0), (4.6, 14.9, -0.65, 4.4, 0),
                             (14.9, 21.9, 0.35, 1.6, 0))),
            Surface("winglet", ((14.9, 21.9, 0.35, 1.6, 0), (15.5, 22.4, 0.7, 1.4, 55), (15.85, 23.7, 2.2, 0.7, 80)), 0.09),
            Surface("fin", ((0, 23.4, 0.9, 8.2, 90), (0, 25.6, 1.7, 6.0, 90), (0, 29.6, 5.8, 3.5, 90)), 0.1, False),
            Surface("stabilizer", ((0, 29.4, 5.9, 3.7, 0), (5.2, 32.7, 5.6, 1.4, 0)), 0.09),
            Surface("pylon", ((0.8, 22.6, 0.6, 3.4, 0), (2.0, 22.9, 0.8, 3.0, 0)), 0.1)),
        engines=(Engine(2.5, 20.9, 0.8, 1.9, 5.4),),
        liveries={
            "white-blue": Livery("Weiß mit blauen Linien", WHITE, "#12448f", WHITE, layers=(
                ("fuselage", "#12448f", lambda x, s, z: np.abs(z + 0.45 - 0.0022 * (s - 4) ** 2) < 0.24),
                ("fuselage", "#5fa8dc", lambda x, s, z: np.abs(z + 0.95 - 0.0022 * (s - 4) ** 2) < 0.12))),
            "midnight-gold": Livery("Nachtblau und Gold", "#0c1730", "#0c1730", "#0c1730", wing="#8e959e",
                                    stabilizer="#0c1730", winglet="#d5a642", layers=(
                ("fuselage", "#d5a642", lambda x, s, z: np.abs(z + 0.35) < 0.16),
                ("fin", "#d5a642", lambda x, s, z: np.abs(s - 30.2 - 0.6 * (z - 3)) < 0.5))),
            "silver-red": Livery("Silber und Rot", "#aab0b7", "#b3122a", "#b3122a", stabilizer="#b3122a", layers=(
                ("fuselage", "#b3122a", lambda x, s, z: z < -0.25 - 0.02 * (s - 16)),
                ("fuselage", WHITE, lambda x, s, z: np.abs(z + 0.2 + 0.02 * (s - 16)) < 0.09))),
        }),
    "citation": Plane(
        "Cessna Citation", length=14.9, radius=0.82, nose=3.4, tail=8.8,
        cockpit=(1.0, 2.7, 0.22, 0.56), windows=((4.2, 8.9, 0.25),), window_size=(0.8, 0.36),
        surfaces=(
            Surface("wing", ((0, 6.2, -0.62, 3.0, 0), (0.8, 6.3, -0.6, 2.6, 0), (8.0, 7.3, -0.05, 1.1, 0)), 0.13),
            Surface("fin", ((0, 9.9, 0.6, 4.3, 90), (0, 11.2, 1.0, 3.0, 90), (0, 13.2, 3.2, 1.8, 90)), 0.11, False),
            Surface("stabilizer", ((0, 13.1, 3.26, 1.95, 0), (3.1, 14.1, 3.2, 0.9, 0)), 0.1),
            Surface("pylon", ((0.4, 9.8, 0.45, 1.5, 0), (1.1, 9.8, 0.55, 1.4, 0)), 0.12)),
        engines=(Engine(1.42, 8.9, 0.55, 1.05, 2.7),),
        liveries={
            "white-red": Livery("Weiß mit roten Linien", WHITE, "#c8202f", WHITE, layers=(
                ("fuselage", "#c8202f", lambda x, s, z: np.abs(z + 0.28 - 0.006 * (s - 2) ** 2) < 0.15),
                ("fuselage", "#3a3f47", lambda x, s, z: np.abs(z + 0.55 - 0.006 * (s - 2) ** 2) < 0.06),
                ("wing", "#c8202f", lambda x, s, z: np.abs(x) > 6.9))),
            "green-cream": Livery("Creme und Dunkelgrün", "#f1ead8", "#0f5a43", "#0f5a43", wing="#f1ead8",
                                  stabilizer="#f1ead8", layers=(
                ("fuselage", "#0f5a43", lambda x, s, z: z < -0.1),
                ("fuselage", "#c9a04a", lambda x, s, z: np.abs(z + 0.1) < 0.06))),
            "black-yellow": Livery("Schwarz und Gelb", "#1b1e23", "#ffc800", "#1b1e23", wing="#2c3138",
                                   stabilizer="#1b1e23", layers=(
                ("fuselage", "#ffc800", lambda x, s, z: (s > 9.2 - 1.2 * z) & (s < 10.2 - 1.2 * z)),
                ("fuselage", "#ffc800", lambda x, s, z: np.abs(z + 0.25) < 0.09),
                ("wing", "#ffc800", lambda x, s, z: np.abs(x) > 6.9))),
        }),
}
