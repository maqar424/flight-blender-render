"""Turn a raw track into the job description for Blender: smooth, evenly spaced points on the unit globe."""
from __future__ import annotations

from typing import Any

import numpy as np
from scipy.signal import savgol_filter

from render.planes import choose

from .airports import describe
from .config import Settings
from .parse import FlightInfo, ParseError, Track, haversine_km

EARTH_RADIUS_M = 6_371_000
REFERENCE_KM = 10_260  # FRA-SIN, renders as 10 s
MAX_JUMP_KM, JUMP_WINDOW_S = 50, 60
MIN_ROUTE_KM = 5
POINTS = 1000
PREVIEW_SIDE, PREVIEW_FPS = 1280, 30
SAME_FLIGHT_KM, SAME_FLIGHT_S = 20, 600


def clean(track: Track) -> Track:
    valid = (np.isfinite(track.t) & np.isfinite(track.lat) & np.isfinite(track.lon)
             & (np.abs(track.lat) <= 90) & (np.abs(track.lon) <= 360)
             & ~((np.abs(track.lat) < 1e-6) & (np.abs(track.lon) < 1e-6)))
    track = track.select(valid)
    track = track.select(np.argsort(track.t, kind="stable"))
    track.alt_m = np.clip(np.nan_to_num(track.alt_m, posinf=0, neginf=0), 0, 30_000)

    def jump(a: int, b: int) -> bool:
        return (track.t[b] - track.t[a] < JUMP_WINDOW_S and
                haversine_km(track.lat[a], track.lon[a], track.lat[b], track.lon[b]) > MAX_JUMP_KM)

    # A bad first point must not take the good ones after it down with it.
    first = 1 if len(track) > 2 and jump(0, 1) and not jump(1, 2) else 0
    keep: list[int] = []
    for i in range(first, len(track)):
        if keep:
            last = keep[-1]
            same = track.lat[i] == track.lat[last] and track.lon[i] == track.lon[last]
            if same or track.t[i] == track.t[last] or jump(last, i):
                continue
        keep.append(i)
    if len(keep) < 2:
        raise ParseError("Nach der Bereinigung bleiben weniger als zwei gültige Positionen übrig.")
    return track.select(np.array(keep))


def same_flight(a: Track, b: Track) -> bool:
    """Two exports of one flight start and end at the same places, and start at the same time if both know it."""
    a, b = clean(a), clean(b)
    ends_match = all(haversine_km(a.lat[i], a.lon[i], b.lat[i], b.lon[i]) < SAME_FLIGHT_KM for i in (0, -1))
    have_time = min(a.t[0], b.t[0]) > 1e8  # files without timestamps count from 0
    return ends_match and (not have_time or abs(a.t[0] - b.t[0]) < SAME_FLIGHT_S)


def to_unit(lat_deg, lon_deg) -> np.ndarray:
    """lon 0 is +X, lon 90 E is +Y, north pole is +Z."""
    lat, lon = np.radians(lat_deg), np.radians(lon_deg)
    return np.stack([np.cos(lat) * np.cos(lon), np.cos(lat) * np.sin(lon), np.sin(lat)], axis=-1)


def _normalize(v: np.ndarray) -> np.ndarray:
    return v / np.linalg.norm(v, axis=-1, keepdims=True)


def _resample(vectors: np.ndarray, alt: np.ndarray, n: int, scale: float) -> tuple[np.ndarray, np.ndarray]:
    """n points evenly spaced along the 3D path, following great circles between samples."""
    xyz = vectors * (1 + alt[:, None] * scale)
    s = np.concatenate([[0], np.cumsum(np.linalg.norm(np.diff(xyz, axis=0), axis=1))])
    target = np.linspace(0, s[-1], n)
    i = np.clip(np.searchsorted(s, target, side="right") - 1, 0, len(s) - 2)
    f = (target - s[i]) / np.maximum(s[i + 1] - s[i], 1e-12)
    a, b = vectors[i], vectors[i + 1]
    angle = np.arccos(np.clip(np.sum(a * b, axis=1), -1, 1))
    sin = np.sin(angle)
    small = sin < 1e-6
    safe = np.where(small, 1, sin)
    wa = np.where(small, 1 - f, np.sin((1 - f) * angle) / safe)
    wb = np.where(small, f, np.sin(f * angle) / safe)
    return _normalize(a * wa[:, None] + b * wb[:, None]), alt[i] * (1 - f) + alt[i + 1] * f


def _smooth(values: np.ndarray, window: int) -> np.ndarray:
    result = savgol_filter(values, window, 2, axis=0, mode="interp")
    # Fade back to the original at both ends so start and destination stay exact.
    edge = np.minimum(np.arange(len(values)), np.arange(len(values))[::-1]) / (window // 2)
    weight = np.clip(edge, 0, 1).reshape(-1, *[1] * (values.ndim - 1))
    return values * (1 - weight) + result * weight


def build_path(track: Track, alt_exaggeration: float, n: int = POINTS) -> np.ndarray:
    """Evenly spaced world coordinates (earth radius 1), shape (n, 3)."""
    lon = np.degrees(np.unwrap(np.radians(track.lon)))
    scale = alt_exaggeration / EARTH_RADIUS_M
    vectors, alt = _resample(to_unit(track.lat, lon), track.alt_m, n, scale)
    vectors, alt = _normalize(_smooth(vectors, 31)), np.maximum(_smooth(alt, 61), 0)
    for _ in range(3):  # spacing converges quickly, one pass leaves a small error at sharp bends
        vectors, alt = _resample(vectors, alt, n, scale)
    return vectors * (1 + alt[:, None] * scale)


def route_km(track: Track) -> float:
    """Great circle distance, or path length for round trips."""
    direct = float(haversine_km(track.lat[0], track.lon[0], track.lat[-1], track.lon[-1]))
    path = float(np.sum(haversine_km(track.lat[:-1], track.lon[:-1], track.lat[1:], track.lon[1:])))
    return direct if direct > path / 2 else path


def duration_s(dist_km: float, cfg: Settings) -> float:
    return float(np.clip(10 * (dist_km / REFERENCE_KM) ** cfg.duration_exp, cfg.min_s, cfg.max_s))


def ease(frames: int, ramp: float = 0.12) -> np.ndarray:
    """Progress 0..1 per frame: constant speed with a soft start and stop."""
    u = np.linspace(0, 1, 2001)
    x = np.clip(np.minimum(u, 1 - u) / ramp, 0, 1)
    speed = x * x * (3 - 2 * x)
    position = np.concatenate([[0], np.cumsum((speed[1:] + speed[:-1]) / 2)])
    return np.interp(np.linspace(0, 1, frames), u, position / position[-1])


def output_size(width: int, height: int, preview: bool) -> tuple[int, int]:
    """Previews keep the aspect ratio, but the long side is at most PREVIEW_SIDE."""
    scale = min(1, PREVIEW_SIDE / max(width, height)) if preview else 1
    return 2 * round(width * scale / 2), 2 * round(height * scale / 2)


MAX_STEEPNESS = 0.15  # highest point of the drawn route relative to its length


def prepare(track: Track, cfg: Settings, title: str = "", preview: bool = False,
            size: tuple[int, int] | None = None, info: FlightInfo = FlightInfo(),
            fps: int | None = None, plane: tuple[str, str] | None = None) -> dict[str, Any]:
    track = clean(track)
    dist = route_km(track)
    if dist < MIN_ROUTE_KM:
        raise ParseError(f"Die Route ist zu kurz ({dist:.1f} km), nötig sind mindestens {MIN_ROUTE_KM} km.")
    # Short flights would climb like a rocket.
    exaggeration = min(cfg.alt_exaggeration, MAX_STEEPNESS * dist * 1000 / max(track.alt_m.max(), 1))
    duration = duration_s(dist, cfg)
    fps = fps or cfg.fps
    if preview:
        fps = min(fps, PREVIEW_FPS)
    flight_frames = max(2, round(duration * fps))
    intro, outro = round(cfg.start_hold_s * fps), round(cfg.zoom_out_s * fps)
    model, livery = plane or choose()
    airports = [describe(info.origin, info.origin_city), describe(info.destination, info.destination_city)]
    if not info.origin:
        airports = []
    elif info.origin == info.destination:  # round trip
        airports = airports[:1]
    width, height = output_size(*(size or (cfg.width, cfg.height)), preview)
    return {
        "title": title,
        "distance_km": round(dist, 1),
        "duration_s": round(duration, 3),
        "hold_s": cfg.hold_s,
        "fps": fps,
        "frames": intro + flight_frames + outro,
        "intro_frames": intro,  # the plane stands still, only the camera moves
        "outro_frames": outro,
        "width": width,
        "height": height,
        "quality": "preview" if preview else "full",
        "engine": cfg.render_engine,
        "allow_cpu": cfg.allow_cpu,
        "cycles_samples": min(16, cfg.cycles_samples) if preview else cfg.cycles_samples,
        "eevee_samples": 16 if preview else 32,
        "stars": str(cfg.stars_path),
        "plane": {"model": model, "livery": livery},
        "airports": airports,
        "points": build_path(track, exaggeration).round(7).tolist(),
        "progress": np.pad(ease(flight_frames), (intro, outro), constant_values=(0, 1)).round(6).tolist(),
    }
