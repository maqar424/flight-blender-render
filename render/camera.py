"""Camera path as plain numpy maths (no bpy), so it can be tested without Blender."""
from __future__ import annotations

from dataclasses import dataclass
from itertools import product

import numpy as np

FOV = np.radians(40)  # along the longer image side
MAX_DIST = 20.0
# Airport pins: a pole stuck upright in the globe with a flag at the top and a plate with city and code below it, both on
# the same side. They never move. Measures in units of the shorter image side, about as they appear in the final picture.
PIN_FREE = 0.055  # lower part of the pole, left to the plane; relative to the longer side, as the plane
PLATE_HEIGHT, FLAG_HEIGHT, PIN_SPACE = 0.068, 0.07, 0.008
PIN_HEIGHT = PLATE_HEIGHT + PIN_SPACE + FLAG_HEIGHT
PIN_START = 0.3  # 0: size on screen as above in the final picture, 1: in the first picture, which is closer
PIN_HEADINGS = 24  # directions a plate may point to
PIN_READABLE = 0.7  # plates are at most this narrow in the final picture, 1 is the full width
TILTS = np.radians(np.arange(50, 5, -5))  # of the camera at the end of a route with pins
CITY_SIZE = 0.038
PIN_EDGE = 0.97  # part of the image the pins may fill
ROUTE_EDGE = 0.8
APPROACH_ZOOM, APPROACH_TURN = 1.7, np.radians(25)  # where the camera comes from before the departure
GLOBE_EDGE = 0.88  # part of the shorter image side the globe fills at the end
GLOBE_ANGLE = np.radians(18)  # the camera is south of the centre of the route by this angle then


@dataclass
class View:
    position: np.ndarray
    right: np.ndarray
    up: np.ndarray
    forward: np.ndarray
    dist: float  # distance to the surface point in the image centre


def unit(v: np.ndarray) -> np.ndarray:
    return v / np.linalg.norm(v)


def to_unit(lat_deg, lon_deg) -> np.ndarray:
    """lon 0 is +X, lon 90 E is +Y, north pole is +Z."""
    lat, lon = np.radians(lat_deg), np.radians(lon_deg)
    return np.stack([np.cos(lat) * np.cos(lon), np.cos(lat) * np.sin(lon), np.sin(lat)], axis=-1)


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
    foot: np.ndarray  # on the ground, also the direction of the pole
    heading: np.ndarray  # from the pole along flag and plate, parallel to the ground
    width: float  # of the plate
    size: float  # length of one unit of the pin measures on the globe


def pin_width(city: str) -> float:
    return float(np.clip(0.04 + 0.48 * CITY_SIZE * len(city), 0.14, 0.5))


def pin_free(aspect: float) -> float:
    return PIN_FREE * max(aspect, 1 / aspect)


def start_distance(final: float, pins: bool) -> float:
    return min(float(np.clip(0.5 * final, 0.45, 1.5 if pins else 1.0)), final)


def pin_choices(points: np.ndarray, widths: tuple[float, ...], dist: float, aspect: float) -> list[list[Pin]]:
    """For the pin at departure and the one at the destination: all directions. Both poles have the same length."""
    size = 2 * min(half_extent(aspect)) * dist * (start_distance(dist, True) / dist) ** PIN_START
    choices = []
    for end, width in zip((0, -1), widths):
        foot = unit(points[end])
        east = np.cross([0.0, 0.0, 1.0], foot)
        east = unit(east) if np.linalg.norm(east) > 1e-6 else np.array([1.0, 0.0, 0.0])
        north = np.cross(foot, east)
        choices.append([Pin(foot, np.cos(a) * east + np.sin(a) * north, width, size)
                        for a in np.arange(PIN_HEADINGS) * 2 * np.pi / PIN_HEADINGS])
    return choices


def pin_corners(pins: list[Pin], aspect: float) -> np.ndarray:
    """Corners of the rectangles around flag and plate, shape (pins, 4, 3)."""
    low = pin_free(aspect)
    return np.array([[pin.foot + pin.size * (x * pin.width * pin.heading + (low + y * PIN_HEIGHT) * pin.foot)
                      for x in (0, 1) for y in (0, 1)] for pin in pins])


def pin_boxes(view: View, corners: np.ndarray, aspect: float) -> np.ndarray:
    """Lower left and upper right corner of flag and plate on screen, as in `project`, shape (pins, 2, 2)."""
    screen = project(view, corners, aspect)
    return np.stack([screen.min(axis=1), screen.max(axis=1)], axis=1)


def overflow(boxes: np.ndarray) -> np.ndarray:
    """How far each box reaches beyond the image."""
    return np.nan_to_num(np.maximum(np.abs(boxes) - PIN_EDGE, 0), nan=9).sum(axis=(1, 2))


def facing(view: View, pins: list[Pin]) -> np.ndarray:
    """1 if the front of a plate points to the camera, -1 if it is the back, 0 if the plate is seen edge-on."""
    foot = pins[0].foot
    camera = view.position - view.position @ foot * foot
    camera /= max(np.linalg.norm(camera), 1e-9)
    return np.array([pin.heading for pin in pins]) @ np.cross(foot, camera)


def fit_distance(points: np.ndarray, target: np.ndarray, tilt: float, up: np.ndarray,
                 aspect: float, margin: float, pins: tuple[float, ...] = ()) -> float | None:
    """Smallest distance at which all points, and pins of the given widths at both ends, are in the frame."""
    for dist in np.geomspace(0.2, MAX_DIST, 120):
        view = look_at_surface(target, dist, tilt, up)
        if (np.all(np.abs(project(view, points, aspect)) < margin) and np.all(visible(view, points))
                and all(np.any((overflow(pin_boxes(view, pin_corners(choice, aspect), aspect)) == 0)
                               & (np.abs(facing(view, choice)) > PIN_READABLE))
                        for choice in pin_choices(points, pins, dist, aspect))):
            return float(dist)
    return None


def final_position(points: np.ndarray, target: np.ndarray, up: np.ndarray, aspect: float,
                   pins: tuple[float, ...]) -> tuple[float, float]:
    """Tilt and distance that show the whole route, and the poles as upright and long as possible."""
    found = []
    for tilt in TILTS if pins else [np.radians(8)]:
        dist = fit_distance(points, target, tilt, up, aspect, ROUTE_EDGE, pins)
        if dist:
            view = look_at_surface(target, dist, tilt, up)
            found.append((min((unit(points[end]) @ view.up for end in (0, -1)[:len(pins)]), default=0), float(tilt), dist))
    if found:
        nearest = min(dist for _, _, dist in found)
        return max(found, key=lambda item: item[0] - 0.5 * (item[2] / nearest - 1))[1:]
    if pins:
        return final_position(points, target, up, aspect, ())
    # Longer than half the globe: cannot be shown completely, so show the whole globe instead.
    return float(np.radians(8)), float(1 / np.sin(np.arctan(ROUTE_EDGE * min(half_extent(aspect)))) - 1)


def place_pins(views: list[View], points: np.ndarray, positions: np.ndarray, aspect: float,
               widths: tuple[float, ...]) -> list[Pin]:
    """Choose the direction of the pins, which then stay as they are for the whole video.

    The plates should be readable in the first and in the last picture, if possible also in between, and cover neither
    each other nor the route nor the plane. views, positions: of camera and plane in all frames until the arrival.
    """
    first, final = views[0], views[-1]
    route = project(final, points, aspect)[visible(final, points)]
    feet = project(final, points[[0, -1]], aspect)
    frames = np.unique(np.linspace(0, len(views) - 1, 60).astype(int))

    def inside(boxes: np.ndarray, at: np.ndarray) -> np.ndarray:
        """Share of the points that each box covers."""
        return np.mean(np.all((at > boxes[:, None, 0]) & (at < boxes[:, None, 1]), axis=-1), axis=-1)

    rated = []
    for end, choice in enumerate(pin_choices(points, widths, final.dist, aspect)):
        corners = pin_corners(choice, aspect)
        boxes = pin_boxes(final, corners, aspect)
        narrow = np.abs(facing(final, choice))
        cost = (100 * (overflow(boxes) > 0) + 20 * (narrow <= PIN_READABLE) + 10 * inside(boxes, route))
        if end == 0:
            narrow = np.minimum(narrow, np.abs(facing(first, choice)))
            cost += 10 * overflow(pin_boxes(first, corners, aspect))
        cost += 6 * (1 - narrow)
        shown = [view for view in (views[i] for i in frames) if visible(view, 1.0001 * choice[0].foot[None])[0]
                 and np.abs(project(view, choice[0].foot, aspect)).max() < 1]
        if shown:  # avoid plates that are seen edge-on in between
            cost += 20 * np.mean([np.abs(facing(view, choice)) < 0.4 for view in shown], axis=0)
        for i in frames:
            if visible(views[i], 1.0001 * choice[0].foot[None])[0]:
                plane = project(views[i], positions[i][None], aspect)
                cost += 5 / len(frames) * inside(np.nan_to_num(pin_boxes(views[i], corners, aspect)), plane)
        best = np.argsort(cost)[:40]
        rated.append([(choice[k], cost[k], boxes[k][None]) for k in best])

    def total(pair) -> float:
        value = sum(cost for _, cost, _ in pair)
        if len(pair) == 2:
            a, b = pair[0][2], pair[1][2]
            shared = np.minimum(a[0, 1], b[0, 1]) - np.maximum(a[0, 0], b[0, 0])
            value += 20 * (np.min(shared) > 0) + 5 * (inside(a, feet[1:])[0] + inside(b, feet[:1])[0])
        return value

    return [pin for pin, _, _ in min(product(*rated), key=total)]


def job_views(job: dict) -> list[View]:
    return camera_path(np.array(job["points"]), np.array(job["progress"]), job["width"] / job["height"],
                       tuple(pin_width(airport["city"]) for airport in job["airports"]),
                       job["intro_frames"], job["outro_frames"])


def rotate(v: np.ndarray, axis: np.ndarray, angle: float) -> np.ndarray:
    return v * np.cos(angle) + np.cross(axis, v) * np.sin(angle) + axis * (axis @ v) * (1 - np.cos(angle))


def zoom_out(arrival: View, centre: np.ndarray, aspect: float, frames: int) -> list[View]:
    """From the last view of the flight to the whole globe, with the centre of the route in the upper half.

    The camera stays in the plane through the centre of the earth, the centre of the route and the arrival view.
    """
    right = arrival.right
    south = np.cross(centre, right)
    south *= -np.sign(south @ arrival.up) or 1
    radius = np.linalg.norm(arrival.position)
    final_radius = max(1 / np.sin(np.arctan(GLOBE_EDGE * min(half_extent(aspect)))), 1.25 * radius)
    angle = np.arctan2(arrival.position @ south, arrival.position @ centre)
    views = []
    for frame in range(1, frames + 1):
        s = smoothstep(frame / frames)  # its speed is a parabola
        height = (radius - 1) * ((final_radius - 1) / (radius - 1)) ** s
        a = angle + (GLOBE_ANGLE - angle) * s
        position = (1 + height) * (np.cos(a) * centre + np.sin(a) * south)
        to_centre, down = unit(centre - position), unit(-position)
        # Turn from the route to the centre of the earth.
        turn = s ** 2 * np.arctan2(np.cross(to_centre, down) @ right, to_centre @ down)
        forward = rotate(to_centre, right, turn)
        views.append(View(position, right, np.cross(right, forward), forward, float(np.linalg.norm(centre - position))))
    return views


def camera_path(points: np.ndarray, progress: np.ndarray, aspect: float, pins: tuple[float, ...] = (),
                intro: int = 0, outro: int = 0) -> list[View]:
    """One view per frame: starts close above the departure, shows the whole route at the arrival, then the whole globe.

    pins: widths of the pins at departure and destination, which have to fit in as well.
    intro, outro: number of frames before the departure and after the arrival.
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

    tilt_start = np.radians(50 if pins else 30)  # seen from above, poles would be nothing but dots
    tilt_end, final = final_position(points, centre, up, aspect, pins)
    start = start_distance(final, bool(pins))

    views = []
    index = progress * (len(points) - 1)
    flight = len(progress) - intro - outro
    approach = intro + min(intro, flight // 2)  # goes on during the departure, so that the picture never stands still
    # From the side on which the camera turns less around the flag at the departure.
    side = APPROACH_TURN if np.cross(up, units[0]) @ units[-1] >= 0 else -APPROACH_TURN
    for frame, i in enumerate(index[:intro + flight]):
        u = max(frame - intro, 0) / max(flight - 1, 1)
        plane = np.array([np.interp(i, np.arange(len(points)), points[:, k]) for k in range(3)])
        w = smoothstep((u - 0.2) / 0.8)
        target = unit((1 - w) * unit(plane) + w * centre)
        tilt = tilt_start + (tilt_end - tilt_start) * smoothstep(u)
        dist = start * (final / start) ** smoothstep(u)
        dist = max(dist, fit_distance(plane[None], target, tilt, up, aspect, 0.75) or dist)
        ahead = max(1 - frame / approach, 0) ** 2 if approach else 0  # comes closer in an arc, slower and slower
        views.append(look_at_surface(target, dist * APPROACH_ZOOM ** ahead, tilt * (1 - 0.2 * ahead),
                                     rotate(up, target, side * ahead)))
    return views + zoom_out(views[-1], centre, aspect, outro)
