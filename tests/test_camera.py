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
    camera_path, facing, pin_boxes, pin_corners, pin_width, place_pins, project, unit, visible)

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


def flight(name, aspect, widths, frames=60):
    points, progress = np.array(prepare(CASES[name](), Settings())["points"]), np.linspace(0, 1, frames)
    positions = np.stack([np.interp(progress * (len(points) - 1), np.arange(len(points)), points[:, k]) for k in range(3)], 1)
    return camera_path(points, progress, aspect, widths), points, positions


@pytest.mark.parametrize("cities", [("Ulm", "Rom"), ("Frankfurt am Main", "Palma de Mallorca")])
@pytest.mark.parametrize("aspect", ASPECTS)
@pytest.mark.parametrize("name", CASES)
def test_pins_are_inside_the_final_image_and_apart(name, aspect, cities):
    widths = tuple(pin_width(city) for city in cities)
    views, points, positions = flight(name, aspect, widths)
    pins = place_pins(views, points, positions, aspect, widths)
    boxes = pin_boxes(views[-1], pin_corners(pins, aspect), aspect)
    assert np.abs(boxes).max() < 1
    assert (boxes[0][1] <= boxes[1][0]).any() or (boxes[1][1] <= boxes[0][0]).any()
    assert all(abs(facing(views[-1], [pin])[0]) > 0.69 for pin in pins)


@pytest.mark.parametrize("aspect", ASPECTS)
@pytest.mark.parametrize("name", CASES)
def test_pins_stand_upright_on_the_ground(name, aspect):
    views, points, positions = flight(name, aspect, (0.2, 0.2))
    pins = place_pins(views, points, positions, aspect, (0.2, 0.2))
    corners = pin_corners(pins, aspect)
    for pin, end, (low, high, _, _) in zip(pins, (0, -1), corners):
        assert np.allclose(pin.foot, points[end] / np.linalg.norm(points[end]))
        assert np.allclose(np.cross(high - low, pin.foot), 0) and (high - low) @ pin.foot > 0  # the pole is vertical
        assert abs(pin.heading @ pin.foot) < 1e-9
        assert pin.foot @ views[-1].up > 0  # and points up in the final picture
    heights = np.linalg.norm(corners[:, 1], axis=1)
    assert heights[0] == pytest.approx(heights[1])  # both poles have the same height


def test_round_trip_has_one_pin():
    views, points, positions = flight("hop", 1, (0.2,))
    assert len(place_pins(views, points, positions, 1, (0.2,))) == 1


@pytest.mark.parametrize("backwards", [False, True])
@pytest.mark.parametrize("name", ["fra-sin", "cgn-pmi", "pacific"])
def test_departure_plate_is_never_seen_edge_on(name, backwards):
    points = np.array(prepare(CASES[name](), Settings())["points"])[::-1 if backwards else 1]
    progress = np.pad(np.linspace(0, 1, 150), (30, 0))
    positions = np.stack([np.interp(progress * (len(points) - 1), np.arange(len(points)), points[:, k]) for k in range(3)], 1)
    views = camera_path(points, progress, 16 / 9, (0.2, 0.2), 30)
    pin = place_pins(views, points, positions, 16 / 9, (0.2, 0.2))[0]
    shown = [view for view in views if visible(view, 1.0001 * pin.foot[None])[0]
             and np.abs(project(view, pin.foot, 16 / 9)).max() < 1]
    assert min(abs(facing(view, [pin])[0]) for view in shown) > 0.3


@pytest.mark.parametrize("pins", [(), (0.2, 0.2)])
@pytest.mark.parametrize("aspect", [16 / 9, 9 / 16])
@pytest.mark.parametrize("name", CASES)
def test_camera_moves_before_departure_and_zooms_out_after_arrival(name, aspect, pins):
    job = prepare(CASES[name](), Settings())
    points, intro, outro = np.array(job["points"]), job["intro_frames"], job["outro_frames"]
    views = camera_path(points, np.array(job["progress"]), aspect, pins, intro, outro)
    assert len(views) == job["frames"]
    move = np.array([np.linalg.norm(b.position - a.position) / a.dist for a, b in zip(views, views[1:])])
    turn = [np.degrees(np.arccos(np.clip([a.up @ b.up, a.forward @ b.forward], -1, 1))).max() for a, b in zip(views, views[1:])]
    assert move[:intro].min() > 0.005  # no frame stands still
    assert move.max() < 0.06 and max(turn) < 4  # no jumps, also not between the three parts
    for view in views[:intro]:
        assert np.abs(project(view, points[:1], aspect)).max() < 0.85 and visible(view, 1.0001 * points[:1]).all()

    zoom = np.diff(np.log([np.linalg.norm(view.position) - 1 for view in views[-outro - 1:]]))
    u = (np.arange(outro) + 0.5) / outro
    np.testing.assert_allclose(zoom / zoom.max(), 4 * u * (1 - u), atol=0.01)  # the speed is a parabola
    for view in views[-outro:]:
        assert np.abs(project(view, points, aspect)).max() < 0.95
    last = views[-1]  # the whole globe, in the middle of the picture
    edge = np.sqrt(1 - 1 / (last.position @ last.position))
    limb = [edge * (np.cos(a) * last.right + np.sin(a) * last.up) + unit(last.position) / np.linalg.norm(last.position)
            for a in np.linspace(0, 2 * np.pi, 40)]
    assert np.allclose(last.forward, -unit(last.position))
    assert 0.3 < np.abs(project(last, np.array(limb), aspect)).max() < 0.9


def test_without_intro_and_outro():
    points = np.array(prepare(CASES["cgn-pmi"](), Settings(start_hold_s=0, zoom_out_s=0))["points"])
    assert len(camera_path(points, np.linspace(0, 1, 20), 1, (), 0, 0)) == 20
