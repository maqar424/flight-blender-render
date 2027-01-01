import sys
from pathlib import Path

import numpy as np
import pytest

from app.config import Settings
from app.parse import Track, parse_file
from app.prep import prepare

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT / "render"))
from camera import (  # noqa: E402
    camera_path, pin_axes, pin_box, pin_size, pin_width, place_pins, project, sunk, visible)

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


@pytest.mark.parametrize("pins", [(), (0.2, 0.3)])
@pytest.mark.parametrize("aspect", ASPECTS)
@pytest.mark.parametrize("name", CASES)
def test_camera_keeps_plane_and_final_route_in_frame(name, aspect, pins):
    job = prepare(CASES[name](), Settings())
    points, progress = np.array(job["points"]), np.array(job["progress"])
    views = camera_path(points, progress, aspect, pins)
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
    pins = place_pins(view, points, aspect, widths)
    boxes = [pin_box(view, view, pin, aspect) for pin in pins]
    assert all(np.abs(box).max() < 1 for box in boxes)
    assert all(sunk(view, view, pin, aspect) == 0 for pin in pins)
    assert (boxes[0][1] <= boxes[1][0]).any() or (boxes[1][1] <= boxes[0][0]).any()


@pytest.mark.parametrize("aspect", ASPECTS)
@pytest.mark.parametrize("name", CASES)
def test_pins_make_room_for_the_plane(name, aspect):
    points, progress = np.array(prepare(CASES[name](), Settings())["points"]), np.linspace(0, 1, 60)
    planes = np.stack([np.interp(progress * (len(points) - 1), np.arange(len(points)), points[:, k]) for k in range(3)], 1)
    widths = (0.2, 0.2)
    views = camera_path(points, progress, aspect, widths)

    def covered(pins) -> int:
        count = 0
        for view, plane in zip(views, planes):
            at = project(view, plane[None], aspect)[0]
            for low, high in (pin_box(view, views[-1], pin, aspect) for pin in pins):
                count += bool(np.all((at > low) & (at < high)))
        return count

    pins = place_pins(views[-1], points, aspect, widths, (views, planes))
    assert covered(pins) <= covered(place_pins(views[-1], points, aspect, widths))
    assert all(np.abs(pin_box(views[-1], views[-1], pin, aspect)).max() < 1 for pin in pins)


@pytest.mark.parametrize("name", CASES)
def test_pins_stand_on_the_ground_and_move_smoothly(name):
    points = np.array(prepare(CASES[name](), Settings())["points"])
    views = camera_path(points, np.linspace(0, 1, 120), 16 / 9, (0.2, 0.2))
    for pin in place_pins(views[-1], points, 16 / 9, (0.2, 0.2)):
        assert np.linalg.norm(pin.foot) == pytest.approx(1)
        seen = [view for view in views if visible(view, 1.0001 * pin.foot[None])[0]]
        axes = [np.array(pin_axes(view, pin)) for view in seen]
        for view, (right, up, front) in zip(seen, axes):
            assert np.allclose(np.array([right, up, front]) @ np.array([right, up, front]).T, np.eye(3))
            assert up @ pin.foot > 0.1  # not lying on the ground
            assert up @ view.up > 0.6 and right @ view.right > 0.5 and front @ (view.position - pin.foot) > 0  # readable
        turns = [np.degrees(np.arccos(np.clip((a * b).sum(axis=1), -1, 1))).max() for a, b in zip(axes, axes[1:])]
        sizes = [pin_size(view, views[-1], pin.foot, 16 / 9) for view in seen]
        assert max(turns) < 6
        assert max(abs(b / a - 1) for a, b in zip(sizes, sizes[1:])) < 0.1


def test_round_trip_has_one_pin():
    points = np.array(prepare(CASES["hop"](), Settings())["points"])
    view = camera_path(points, np.array([0.0, 1.0]), 1, (0.2,))[-1]
    assert len(place_pins(view, points, 1, (0.2,))) == 1
