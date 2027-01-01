"""Camera path as plain numpy maths (no bpy), so it can be tested without Blender."""
from __future__ import annotations

from dataclasses import dataclass
from itertools import product

import numpy as np

FOV = np.radians(40)  # along the longer image side
MAX_DIST = 20.0
# Airport pins: a pole stuck in the globe with a flag at the top and a plate with city and code below it, both on the
# same side. Measures in units of the shorter image side, as they appear in the final picture if seen from the front.
PIN_FREE = 0.036  # lower part of the pole, left to the plane; relative to the longer side, as the plane
PLATE_HEIGHT, FLAG_HEIGHT, PIN_SPACE = 0.06, 0.062, 0.008
PIN_HEIGHT = PLATE_HEIGHT + PIN_SPACE + FLAG_HEIGHT
PIN_SHRINK = 0.5  # 1: fixed size on the globe, 0: fixed size on screen
PIN_TURN = np.radians(15)  # flag and plate are turned away a bit, which shows their depth
PIN_SLANT = np.tan(np.radians(18))  # how far a pole may lean sideways in the picture
PIN_UPRIGHT = 0.7  # shortest pole in the picture, 1 is the full length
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


@dataclass
class Pin:
    foot: np.ndarray  # on the ground
    width: float  # of the plate
    side: int = 1  # flag and plate are right (1) or left (-1) of the pole
    raised: float = 0.0  # additional length of the pole


def pin_width(city: str) -> float:
    return float(np.clip(0.04 + 0.48 * CITY_SIZE * len(city), 0.13, 0.45))


def pin_free(aspect: float) -> float:
    return PIN_FREE * max(aspect, 1 / aspect)


def pin_axis(view: View, foot: np.ndarray) -> np.ndarray:
    """Direction of the pole: straight up from the ground, but slanted just enough to look upright in the picture."""
    x, y, z = foot @ view.right, foot @ view.up, foot @ view.forward
    upright = PIN_UPRIGHT * np.hypot(x, z) / np.sqrt(1 - PIN_UPRIGHT ** 2)
    return unit(foot + (max(y, abs(x) / PIN_SLANT, upright) - y) * view.up)


def pin_axes(view: View, pin: Pin) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Right, up (along the pole) and front of flag and plate, which turn around the pole with the camera."""
    axis = pin_axis(view, pin.foot)
    right = unit(np.cross(axis, view.position - pin.foot))
    right = np.cos(PIN_TURN) * right - pin.side * np.sin(PIN_TURN) * np.cross(right, axis)
    return right, axis, np.cross(right, axis)


def pin_size(view: View, final: View, foot: np.ndarray, aspect: float) -> float:
    """Length of one unit of the pin measures on the globe."""
    now, end = (np.linalg.norm(v.position - foot) for v in (view, final))
    return float(2 * min(half_extent(aspect)) * end * (now / end) ** (1 - PIN_SHRINK))


def pin_corners(view: View, final: View, pin: Pin, aspect: float) -> np.ndarray:
    """Corners of the rectangle around flag and plate."""
    low = pin_free(aspect) + pin.raised
    x, y = np.array([0, 0, 1, 1]) * pin.side * pin.width, np.array([0, 1, 0, 1]) * PIN_HEIGHT + low
    right, up, _ = pin_axes(view, pin)
    return pin.foot + pin_size(view, final, pin.foot, aspect) * (x[:, None] * right + y[:, None] * up)


def pin_box(view: View, final: View, pin: Pin, aspect: float) -> np.ndarray:
    """Lower left and upper right corner of flag and plate on screen, as in `project`."""
    screen = project(view, pin_corners(view, final, pin, aspect), aspect)
    return np.array([screen.min(axis=0), screen.max(axis=0)])


def overflow(box: np.ndarray) -> float:
    """How far a box reaches beyond the image."""
    return float(np.nan_to_num(np.maximum(np.abs(box) - PIN_EDGE, 0), nan=9).sum())


def sunk(view: View, final: View, pin: Pin, aspect: float) -> float:
    """How deep flag and plate cut into the ground, which bulges towards the camera in the middle of the globe."""
    return max(0.0, 1.004 - float(np.linalg.norm(pin_corners(view, final, pin, aspect), axis=1).min()))


def pin_choices(points: np.ndarray, widths: tuple[float, ...]) -> list[list[Pin]]:
    """For the pin at departure and the one at the destination: both sides, with poles of three lengths."""
    feet = [unit(points[end]) for end in (0, -1)[:len(widths)]]
    return [[Pin(foot, width, side, raised) for raised in np.arange(3) * (PIN_HEIGHT + PIN_SPACE) for side in (1, -1)]
            for foot, width in zip(feet, widths)]


def fit_distance(points: np.ndarray, target: np.ndarray, tilt: float, up: np.ndarray,
                 aspect: float, margin: float, pins: tuple[float, ...] = ()) -> float:
    """Smallest distance at which all points, and pins of the given widths at both ends, are in the frame."""
    for dist in np.geomspace(0.2, MAX_DIST, 120):
        view = look_at_surface(target, dist, tilt, up)
        if (np.all(np.abs(project(view, points, aspect)) < margin) and np.all(visible(view, points))
                and all(any(overflow(pin_box(view, view, pin, aspect)) + sunk(view, view, pin, aspect) == 0 for pin in choice)
                        for choice in pin_choices(points, pins))):
            return float(dist)
    # Longer than half the globe: cannot be shown completely, so show the whole globe instead.
    return float(1 / np.sin(np.arctan(margin * min(half_extent(aspect)))) - 1)


def place_pins(final: View, points: np.ndarray, aspect: float, widths: tuple[float, ...],
               flight: tuple[list[View], np.ndarray] | None = None) -> list[Pin]:
    """Choose side and height of the pins, so that they cover neither each other nor the route.

    flight: views and plane positions of all frames, to keep the pins out of the way of the plane as well.
    """
    choices = pin_choices(points, widths)
    route = project(final, points, aspect)[visible(final, points)]
    frames = np.unique(np.linspace(0, len(flight[0]) - 1, 60).astype(int)) if flight else []
    planes = [project(flight[0][i], flight[1][i][None], aspect) for i in frames]

    def inside(box: np.ndarray, at: np.ndarray) -> float:
        return float(np.mean(np.all((at > box[0]) & (at < box[1]), axis=-1)))

    def cost(pin: Pin) -> tuple[float, np.ndarray]:
        box = pin_box(final, final, pin, aspect)
        total = 10 * inside(box, route) + 1.5 * pin.raised + 0.05 * (pin.side < 0)
        total += 100 * (overflow(box) > 0) + 100 * (sunk(final, final, pin, aspect) > 0)
        if flight:
            seen = [flight[0][i] for i in frames if visible(flight[0][i], 1.0001 * pin.foot[None])[0]]
            total += 20 * np.mean([sunk(view, final, pin, aspect) > 0 for view in seen])
            total += 5 * np.mean([inside(pin_box(flight[0][i], final, pin, aspect), at) for i, at in zip(frames, planes)])
        return total, box

    rated = [[(pin, *cost(pin)) for pin in choice] for choice in choices]
    feet = project(final, points[[0, -1]], aspect)

    def total(pair) -> float:
        value = sum(single for _, single, _ in pair)
        if len(pair) == 2:
            first, second = pair[0][2], pair[1][2]
            shared = np.minimum(first[1], second[1]) - np.maximum(first[0], second[0])
            value += 20 * (np.min(shared) > 0) + 5 * (inside(first, feet[1:]) + inside(second, feet[:1]))
        return value

    return [pin for pin, _, _ in min(product(*rated), key=total)]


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
    if pins:  # seen from above, poles would be nothing but dots; far from the centre they are seen from the side anyway
        extent = np.arccos(np.clip(units @ centre, -1, 1).min())
        tilt_start, tilt_end = np.radians(45), np.clip(np.radians(45) - extent, np.radians(10), np.radians(40))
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
