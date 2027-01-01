"""Synthetic KML in the layout of a Flightradar24 export."""


CITIES = {"FRA": "Frankfurt", "DFW": "Dallas", "MUC": "Munich"}


def fr24_kml(name: str = "AA71/AAL71", airports: tuple[str, ...] = ("FRA", "DFW"), start: int = 0) -> bytes:
    heads = "".join(f'<a href="#"><h3 style="margin: 0;">{code}</h3>{CITIES.get(code, "")}</a>' for code in airports)
    marks = "".join(
        f"<Placemark><name>P{i}</name><TimeStamp><when>2026-01-09T{start + i:02d}:00:00+00:00</when></TimeStamp>"
        f"<Point><coordinates>{lon},{lat},{alt}</coordinates></Point></Placemark>"
        for i, (lat, lon, alt) in enumerate(((50.03, 8.57, 0), (65, -40, 11000), (32.9, -97.04, 0))))
    return ('<?xml version="1.0" encoding="UTF-8"?><kml xmlns="http://www.opengis.net/kml/2.2"><Document>'
            f"<name>{name}</name><description><![CDATA[<div>{heads}</div>]]></description>"
            f"<Folder><name>Route</name>{marks}</Folder></Document></kml>").encode()
