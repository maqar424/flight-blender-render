import sys
from pathlib import Path

import numpy as np
import pytest

from app.config import Settings
from app.parse import Track, parse_file
from app.prep import prepare

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT / "render"))
from camera import camera_path, pin_box, pin_width, place_pins, project, visible  # noqa: E402

ASPECTS = [16 / 9, 9 / 16, 1, 4, 1 / 4]


def route(lat, lon) -> Track:
    return Track(np.arange(len(lat)) * 3600.0, np.array(lat, float), np.array(lon, float), np.full(len(lat), 1e4))


CASES = {
    "fra-sin": lambda: parse_file("a.csv", (ROOT / "samples/fra-sin.csv").read_bytes()),
    "cgn-pmi": lambda: parse_file("a.csv", (ROOT / "samples/cgn-pmi.csv").read_bytes()),
    "pacific": lambda: route([35.5, 45, 33.9], [139.8, -170, -118.4]),
    "polar": lambda: route([25.3, 70, 88, 70, 33.9], [55.4, 55, 60, -120, -118.4]),
    "short": lambda: route([50, 50.2], [8, 8.2]),
    "hop": lambda: route([40.75, 40.60, 40.64], [-74.0, -74.0, -73.78]),
}


@pytest.mark.parametrize("aspect", ASPECTS)
@pytest.mark.parametrize("name", CASES)
def test_camera_keeps_plane_and_final_route_in_frame(name, aspect):
    job = prepare(CASES[name](), Settings())
    points, progress = np.array(job["points"]), np.array(job["progress"])
    views = camera_path(points, progress, aspect)
    assert len(views) == job["frames"]
    for view, p in zip(views, progress):
        plane = points[round(p * (len(points) - 1))][None]
        assert np.abs(project(view, plane, aspect)).max() < 0.85
        assert visible(view, plane).all()
    assert np.abs(project(views[-1], points, aspect)).max() < 0.85
    assert visible(views[-1], points).all()
    # No sudden jumps or rolls between frames.
    turn = [np.arccos(np.clip(a.up.dot(b.up), -1, 1)) for a, b in zip(views, views[1:])]
    assert np.degrees(max(turn)) < 4
    move = [np.linalg.norm(b.position - a.position) / a.dist for a, b in zip(views, views[1:])]
    assert max(move) < 0.06


@pytest.mark.parametrize("cities", [("Ulm", "Rom"), ("Frankfurt am Main", "Palma de Mallorca")])
@pytest.mark.parametrize("aspect", ASPECTS)
@pytest.mark.parametrize("name", CASES)
def test_pins_are_inside_the_final_image_and_apart(name, aspect, cities):
    points = np.array(prepare(CASES[name](), Settings())["points"])
    widths = tuple(pin_width(city) for city in cities)
    view = camera_path(points, np.array([0.0, 1.0]), aspect, widths)[-1]
    feet = project(view, points[[0, -1]], aspect)
    boxes = [pin_box(foot, width, *place, aspect)
             for foot, width, place in zip(feet, widths, place_pins(view, points, aspect, widths))]
    assert all(np.abs(box).max() < 1 for box in boxes)
    assert (boxes[0][1] <= boxes[1][0]).any() or (boxes[1][1] <= boxes[0][0]).any()


@pytest.mark.parametrize("aspect", ASPECTS)
@pytest.mark.parametrize("name", CASES)
def test_pins_make_room_for_the_plane(name, aspect):
    points, progress = np.array(prepare(CASES[name](), Settings())["points"]), np.linspace(0, 1, 60)
    planes = np.stack([np.interp(progress * (len(points) - 1), np.arange(len(points)), points[:, k]) for k in range(3)], 1)
    widths = (0.2, 0.2)
    views = camera_path(points, progress, aspect, widths)

    def covered(places) -> int:
        count = 0
        for view, plane in zip(views, planes):
            at = project(view, plane[None], aspect)[0]
            for foot, place in zip(project(view, points[[0, -1]], aspect), places):
                low, high = pin_box(foot, 0.2, *place, aspect)
                count += bool(np.all((at > low) & (at < high)))
        return count

    places = place_pins(views[-1], points, aspect, widths, (views, planes))
    assert covered(places) <= covered(place_pins(views[-1], points, aspect, widths))
    boxes = [pin_box(foot, 0.2, *place, aspect) for foot, place in zip(project(views[-1], points[[0, -1]], aspect), places)]
    assert all(np.abs(box).max() < 1 for box in boxes)


def test_round_trip_has_one_pin():
    points = np.array(prepare(CASES["hop"](), Settings())["points"])
    view = camera_path(points, np.array([0.0, 1.0]), 1, (0.2,))[-1]
    assert len(place_pins(view, points, 1, (0.2,))) == 1
