"""Flightradar24 CSV and KML parsers. Error messages are shown to the user, hence German."""
from __future__ import annotations

import csv
import io
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from html import unescape

import numpy as np
from lxml import etree

FT_TO_M = 0.3048
EARTH_RADIUS_KM = 6371.0
# Nominal speed for files without timestamps; only the order of points matters later on.
NOMINAL_SPEED_KMS = 800 / 3600


class ParseError(ValueError):
    """The uploaded file is unusable."""


@dataclass
class Track:
    t: np.ndarray      # unix seconds
    lat: np.ndarray    # degrees
    lon: np.ndarray    # degrees
    alt_m: np.ndarray

    def __len__(self) -> int:
        return len(self.t)

    def select(self, index: np.ndarray) -> "Track":
        return Track(self.t[index], self.lat[index], self.lon[index], self.alt_m[index])


@dataclass
class FlightInfo:
    """What the header of an FR24 KML says about the flight; empty strings if unknown."""
    flight: str = ""
    origin: str = ""       # IATA code
    destination: str = ""
    origin_city: str = ""  # in English
    destination_city: str = ""

    @property
    def title(self) -> str:
        route = f"{self.origin}–{self.destination}" if self.origin else ""
        return " ".join(part for part in (self.flight, route) if part)


def haversine_km(lat1, lon1, lat2, lon2):
    lat1, lon1, lat2, lon2 = (np.radians(v) for v in (lat1, lon1, lat2, lon2))
    a = np.sin((lat2 - lat1) / 2) ** 2 + np.cos(lat1) * np.cos(lat2) * np.sin((lon2 - lon1) / 2) ** 2
    return 2 * EARTH_RADIUS_KM * np.arcsin(np.sqrt(np.clip(a, 0, 1)))


def parse_file(filename: str, data: bytes) -> Track:
    if not data.strip():
        raise ParseError("Die Datei ist leer.")
    name = filename.lower()
    if name.endswith(".csv"):
        return parse_csv(data)
    if name.endswith(".kml"):
        return parse_kml(data)
    raise ParseError("Nur CSV- und KML-Dateien werden unterstützt.")


def _track(rows: list[tuple[float, float, float, float]]) -> Track:
    if len(rows) < 2:
        raise ParseError("Die Datei enthält weniger als zwei gültige Positionen.")
    return Track(*np.array(rows, dtype=float).T)


def _timestamp(raw: str) -> float:
    try:
        value = float(raw)
        return value / 1000 if value > 1e11 else value  # milliseconds
    except ValueError:
        parsed = datetime.fromisoformat(raw.strip().replace("Z", "+00:00"))
        return (parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)).timestamp()


def parse_csv(data: bytes) -> Track:
    text = data.decode("utf-8-sig", errors="replace")
    reader = csv.reader(io.StringIO(text))
    try:
        header = [column.strip().lower() for column in next(reader, [])]
        col = {name: i for i, name in enumerate(header)}

        def find(*names: str) -> int | None:
            return next((col[n] for n in names if n in col), None)

        time_i, pos_i = find("timestamp", "utc", "time"), find("position")
        lat_i, lon_i = find("latitude", "lat"), find("longitude", "lon", "lng")
        alt_i = find("altitude", "alt")
        if time_i is None or (pos_i is None and (lat_i is None or lon_i is None)):
            raise ParseError("Unbekanntes CSV-Format: erwartet werden die Spalten Timestamp und Position "
                             "(oder Latitude und Longitude).")
        rows = []
        for row in reader:
            try:
                lat, lon = row[pos_i].split(",") if pos_i is not None else (row[lat_i], row[lon_i])
                alt = float(row[alt_i] or 0) * FT_TO_M if alt_i is not None else 0.0
                rows.append((_timestamp(row[time_i]), float(lat), float(lon), alt))
            except (ValueError, IndexError):
                continue  # tolerate single broken lines
    except csv.Error as exc:
        raise ParseError(f"Die CSV-Datei ist nicht lesbar: {exc}") from exc
    return _track(rows)


def _coords(text: str | None, separator: str | None) -> tuple[float, float, float]:
    """'lon lat alt' or 'lon,lat,alt' -> (lat, lon, alt)."""
    parts = [float(v) for v in (text or "").strip().split(separator)]
    return parts[1], parts[0], parts[2] if len(parts) > 2 else 0.0


def _kml_root(data: bytes) -> etree._Element:
    parser = etree.XMLParser(resolve_entities=False, no_network=True, load_dtd=False, huge_tree=False)
    try:
        return etree.fromstring(data, parser)
    except etree.XMLSyntaxError as exc:
        raise ParseError(f"Die KML-Datei ist kein gültiges XML: {exc}") from exc


def parse_kml_info(data: bytes) -> FlightInfo:
    """Flight number and airports, e.g. from the name 'AA71/AAL71' and '<h3>FRA</h3>Frankfurt' in the description."""
    document = _kml_root(data).find("{*}Document")
    if document is None:
        return FlightInfo()
    names = (document.findtext("{*}name") or "").split("/")
    flight = next((name for name in names if re.fullmatch(r"[A-Z0-9]{2,8}", name)), "")
    airports = re.findall(r"<h3[^>]*>\s*([A-Z]{3})\s*</h3>([^<]*)", document.findtext("{*}description") or "")
    if len(airports) != 2:
        return FlightInfo(flight)
    codes, cities = zip(*airports)
    return FlightInfo(flight, *codes, *("".join(filter(str.isprintable, unescape(city))).strip() for city in cities))


def parse_kml(data: bytes) -> Track:
    root = _kml_root(data)

    def every(node, name: str):
        return node.iter(f"{{*}}{name}")

    rows: list[tuple[float, float, float, float]] = []
    try:
        for track in every(root, "Track"):
            for when, coord in zip(every(track, "when"), every(track, "coord")):
                if (coord.text or "").strip():
                    rows.append((_timestamp(when.text or ""), *_coords(coord.text, None)))
        if len(rows) >= 2:
            return _track(rows)

        # FR24 exports one placemark with TimeStamp and Point per position.
        rows = []
        for mark in every(root, "Placemark"):
            when, point = next(every(mark, "when"), None), next(every(mark, "Point"), None)
            coord = next(every(point, "coordinates"), None) if point is not None else None
            if when is not None and coord is not None:
                rows.append((_timestamp(when.text or ""), *_coords(coord.text, ",")))
        if len(rows) >= 2:
            return _track(rows)

        points = [_coords(item, ",") for line in every(root, "LineString")
                  for coord in every(line, "coordinates") for item in (coord.text or "").split()]
    except (ValueError, IndexError) as exc:
        raise ParseError(f"Die KML-Datei enthält ungültige Koordinaten oder Zeitangaben: {exc}") from exc
    if len(points) < 2:
        raise ParseError("Die KML-Datei enthält keine Flugroute (gx:Track oder LineString).")
    lat, lon, alt = np.array(points).T
    steps = haversine_km(lat[:-1], lon[:-1], lat[1:], lon[1:])
    return Track(np.concatenate([[0], np.cumsum(steps)]) / NOMINAL_SPEED_KMS, lat, lon, alt)
