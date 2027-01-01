"""Camera path as plain numpy maths (no bpy), so it can be tested without Blender."""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np

FOV = np.radians(40)  # along the longer image side
MAX_DIST = 20.0
# Airport labels have a fixed size on screen: height relative to the shorter image side, distance between
# point and label relative to the longer one, because the plane sits on the point and scales with it.
LABEL_HEIGHT = 0.055
LABEL_GAP = 0.036
LABEL_ASPECT = 2.3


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
                 aspect: float, margin: float) -> float:
    """Smallest distance at which all points are in the frame and not hidden."""
    for dist in np.geomspace(0.2, MAX_DIST, 120):
        view = look_at_surface(target, dist, tilt, up)
        screen = project(view, points, aspect)
        if np.all(np.abs(screen) < margin) and np.all(visible(view, points)):
            return float(dist)
    # Longer than half the globe: cannot be shown completely, so show the whole globe instead.
    return float(1 / np.sin(np.arctan(margin * min(half_extent(aspect)))) - 1)


def label_boxes(view: View, points: np.ndarray, aspect: float) -> tuple[np.ndarray, np.ndarray]:
    """Offsets of both label centres from departure and destination, and the labels' half size, as in `project`.

    Each label goes above or below its point, away from the route.
    """
    width, height = (1, 1 / aspect) if aspect >= 1 else (aspect, 1)
    half = LABEL_HEIGHT * min(width, height) * np.array([LABEL_ASPECT / width, 1 / height])
    distance = 2 * LABEL_GAP / height + half[1]

    n = len(points) // 8 + 2
    ends = project(view, points[[0, -1]], aspect)
    nearby = np.array([project(view, part, aspect)[:, 1].mean() for part in (points[:n], points[-n:])])
    sides = np.where(nearby >= ends[:, 1], -1, 1)
    if sides[0] == sides[1] and np.all(np.abs(ends[0] - ends[1]) < 2.2 * half):  # would overlap
        sides = np.array([1, -1]) if ends[0, 1] >= ends[1, 1] else np.array([-1, 1])
    return np.stack([np.zeros(2), sides * distance], axis=-1), half


def label_margin(aspect: float) -> float:
    """Part of the image the route may fill so that labels at its ends are not cut off."""
    ratio = max(aspect, 1 / aspect)
    return min(0.8, 1 - 2 * (LABEL_GAP * ratio + LABEL_HEIGHT) - 0.03)


def camera_path(points: np.ndarray, progress: np.ndarray, aspect: float, margin: float = 0.8) -> list[View]:
    """One view per frame: starts close above the departure, ends with the whole route in the frame."""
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
    final = fit_distance(points, centre, tilt_end, up, aspect, margin)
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
