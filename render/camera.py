"""Camera path as plain numpy maths (no bpy), so it can be tested without Blender."""
from __future__ import annotations

from dataclasses import dataclass
from itertools import product

import numpy as np

FOV = np.radians(40)  # along the longer image side
MAX_DIST = 20.0
# Airport pins have a fixed size on screen, in units of the shorter image side: a pole with a flag at the top and a
# plate with city and code below it, both on the same side. The lower part of the pole is left to the plane.
PIN_FREE = 0.036  # relative to the longer side, as the plane
PLATE_HEIGHT, FLAG_HEIGHT, PIN_SPACE = 0.06, 0.062, 0.008
PIN_HEIGHT = PLATE_HEIGHT + PIN_SPACE + FLAG_HEIGHT
CITY_SIZE = 0.034
PIN_EDGE = 0.97  # part of the image the pins may fill
ROUTE_EDGE = 0.8


@dataclass
class View:
    position: np.ndarray
    right: np.ndarray
    up: np.ndarray
    forward: np.ndarray
    dist: float  # distance to the surface point in the image centre


def unit(v: np.ndarray) -> np.ndarray:
    return v / np.linalg.norm(v)


def smoothstep(x: float) -> float:
    x = min(max(x, 0.0), 1.0)
    return x * x * (3 - 2 * x)


def look_at_surface(target: np.ndarray, dist: float, tilt: float, up_hint: np.ndarray) -> View:
    """Look at a surface point from `dist`, tilted back by `tilt` radians from straight above."""
    up = unit(up_hint - up_hint.dot(target) * target)
    position = target + dist * (np.cos(tilt) * target - np.sin(tilt) * up)
    forward = unit(target - position)
    right = unit(np.cross(forward, target if tilt > 0.5 else up))
    return View(position, right, np.cross(right, forward), forward, dist)


def half_extent(aspect: float) -> tuple[float, float]:
    """Half width and height of the image at distance 1."""
    half = np.tan(FOV / 2)
    return half * min(1, aspect), half * min(1, 1 / aspect)


def project(view: View, points: np.ndarray, aspect: float) -> np.ndarray:
    """Screen position in -1..1 for both axes (image edges); nan if behind the camera."""
    v = points - view.position
    depth = v @ view.forward
    depth = np.where(depth > 1e-6, depth, np.nan)
    half_x, half_y = half_extent(aspect)
    return np.stack([v @ view.right / depth / half_x, v @ view.up / depth / half_y], axis=-1)


def visible(view: View, points: np.ndarray) -> np.ndarray:
    """False for points hidden behind the globe."""
    v = points - view.position
    length = np.linalg.norm(v, axis=-1)
    d = v / length[:, None]
    t = -(d @ view.position)
    closest = np.linalg.norm(view.position + t[:, None] * d, axis=-1)
    return (t >= length) | (closest > 0.999)


def fit_distance(points: np.ndarray, target: np.ndarray, tilt: float, up: np.ndarray,
                 aspect: float, margin: float, pins: tuple[float, ...] = ()) -> float:
    """Smallest distance at which all points, and pins of the given widths at both ends, are in the frame."""
    for dist in np.geomspace(0.2, MAX_DIST, 120):
        view = look_at_surface(target, dist, tilt, up)
        screen = project(view, points, aspect)
        if (np.all(np.abs(screen) < margin) and np.all(visible(view, points))
                and all(np.min([overflow(pin_box(foot, width, side, 0, aspect)) for side in (1, -1)]) == 0
                        for foot, width in zip(screen[[0, -1]], pins))):
            return float(dist)
    # Longer than half the globe: cannot be shown completely, so show the whole globe instead.
    return float(1 / np.sin(np.arctan(margin * min(half_extent(aspect)))) - 1)


def pin_unit(aspect: float) -> np.ndarray:
    """One unit of the pin measures, as in `project`."""
    return 2 * np.array([min(1, 1 / aspect), min(1, aspect)])


def pin_width(city: str) -> float:
    return float(np.clip(0.04 + 0.48 * CITY_SIZE * len(city), 0.13, 0.45))


def pin_free(aspect: float) -> float:
    return PIN_FREE * max(aspect, 1 / aspect)


def pin_box(foot: np.ndarray, width: float, side: int, raised: float, aspect: float) -> np.ndarray:
    """Lower left and upper right corner of flag and plate, as in `project`."""
    low = pin_free(aspect) + raised
    box = np.array([[min(0, side * width), low], [max(0, side * width), low + PIN_HEIGHT]])
    return foot + box * pin_unit(aspect)


def overflow(box: np.ndarray) -> float:
    """How far a box reaches beyond the image."""
    return float(np.maximum(np.abs(box) - PIN_EDGE, 0).sum())


def place_pins(view: View, points: np.ndarray, aspect: float, widths: tuple[float, ...],
               flight: tuple[list[View], np.ndarray] | None = None) -> list[tuple[int, float]]:
    """Side (1 right, -1 left) and additional height per pin, so that they cover neither each other nor the route.

    flight: views and plane positions of all frames, to keep the pins out of the way of the plane as well.
    """
    screen = project(view, points, aspect)
    feet = screen[[0, -1]]
    route = screen[visible(view, points)]
    # Where the plane is relative to both feet, in some of the frames
    passing = np.zeros((0, 2, 2))
    if flight:
        frames = np.unique(np.linspace(0, len(flight[0]) - 1, 60).astype(int))
        passing = np.array([project(flight[0][i], flight[1][i][None], aspect)
                            - project(flight[0][i], points[[0, -1]], aspect) for i in frames])
    options = [(side, raised) for raised in (0, PIN_HEIGHT + PIN_SPACE) for side in (1, -1)]

    def inside(box: np.ndarray, at: np.ndarray) -> float:
        return float(np.mean(np.all((at > box[0]) & (at < box[1]), axis=-1)))

    def cost(choice) -> float:
        boxes = [pin_box(foot, width, *option, aspect) for foot, width, option in zip(feet, widths, choice)]
        total = sum(100 * overflow(box) + 10 * inside(box, route) + 1.5 * raised + 0.05 * (side < 0)
                    for box, (side, raised) in zip(boxes, choice))
        if len(passing):
            total += 5 * sum(inside(box - foot, passing[:, end])
                             for box, foot, end in zip(boxes, feet, (0, 1)))
        if len(boxes) == 2:
            shared = np.minimum(boxes[0][1], boxes[1][1]) - np.maximum(boxes[0][0], boxes[1][0])
            total += 20 * (np.min(shared) > 0) + 5 * sum(inside(box, foot) for box, foot in zip(boxes, feet[::-1]))
        return total

    return list(min(product(options, repeat=len(widths)), key=cost))


def job_views(job: dict) -> list[View]:
    return camera_path(np.array(job["points"]), np.array(job["progress"]), job["width"] / job["height"],
                       tuple(pin_width(airport["city"]) for airport in job["airports"]))


def camera_path(points: np.ndarray, progress: np.ndarray, aspect: float, pins: tuple[float, ...] = ()) -> list[View]:
    """One view per frame: starts close above the departure, ends with the whole route in the frame.

    pins: widths of the pins at departure and destination, which have to fit in as well.
    """
    units = points / np.linalg.norm(points, axis=1, keepdims=True)
    mean = units.mean(axis=0)
    centre = unit(mean) if np.linalg.norm(mean) > 1e-3 else units[len(units) // 2]

    # North is up, except near the poles, where that would spin the camera.
    up = np.array([0.0, 0.0, 1.0])
    if np.abs(units[:, 2]).max() > np.sin(np.radians(78)):
        normal = np.cross(units[0], centre)
        if np.linalg.norm(normal) > 1e-3:
            up = unit(normal) * (1 if normal[2] >= 0 else -1)

    tilt_start, tilt_end = np.radians(30), np.radians(8)
    final = fit_distance(points, centre, tilt_end, up, aspect, ROUTE_EDGE, pins)
    start = float(np.clip(0.5 * final, 0.45, 1.0))
    start = min(start, final)

    views = []
    index = progress * (len(points) - 1)
    for frame, i in enumerate(index):
        u = frame / max(len(progress) - 1, 1)
        plane = np.array([np.interp(i, np.arange(len(points)), points[:, k]) for k in range(3)])
        w = smoothstep((u - 0.2) / 0.8)
        target = unit((1 - w) * unit(plane) + w * centre)
        tilt = tilt_start + (tilt_end - tilt_start) * smoothstep(u)
        dist = start * (final / start) ** smoothstep(u)
        dist = max(dist, fit_distance(plane[None], target, tilt, up, aspect, 0.75))
        views.append(look_at_surface(target, dist, tilt, up))
    return views
