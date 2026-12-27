# Copyright (C) 2026 suisupokun. GPL-3.0-or-later with additional terms: see NOTICE.
"""Position formats for retained, time-filtered synthetic GPS observations."""

from dataclasses import dataclass
from datetime import UTC, datetime
from itertools import groupby
from xml.etree import ElementTree as ET

from .recording import Sample


_NS = 1_000_000_000
_DAY = 86400 * _NS
_UNITS = {"lat_deg": "deg", "lon_deg": "deg", "fix": "D", "alt_msl_m": "m",
          "speed_kmh": "km/h", "heading_deg": "deg", "satellites": "count"}


@dataclass(slots=True)
class Position:
    lat: Sample
    lon: float
    fix: int
    height: float | None
    sats: int | None
    speed: float | None
    heading: float | None


def positions(rows, devices):
    # Never combine independently retained coordinates from adjacent frames,
    # other devices, or different receipt/GPS clocks.
    for _, frame in groupby(rows, key=lambda r: (r.epoch, r.t_ns, r.seq)):
        by_source = {}
        for r in frame:
            if (devices[r.device_id] == "GPS" and r.quality == "valid" and r.value is not None
                    and _UNITS.get(r.channel) == r.unit):
                by_source.setdefault((r.device_id, r.rx_ns, r.gps_utc_ns), {})[r.channel] = r
        for fields in by_source.values():
            def value(key):
                return fields[key].value if key in fields else None

            lat, lon, fix = fields.get("lat_deg"), value("lon_deg"), value("fix")
            if (lat is None or lon is None or fix not in (2, 3) or
                    not -90 <= lat.value <= 90 or not -180 <= lon < 180):
                continue
            sats, speed, heading = value("satellites"), value("speed_kmh"), value("heading_deg")
            yield Position(lat, lon, int(fix), value("alt_msl_m") if fix == 3 else None,
                           sats if type(sats) is int and 0 <= sats <= 999 else None,
                           speed if speed is not None and speed >= 0 else None,
                           heading if heading is not None and 0 <= heading < 360 else None)


def _continuous(a, b, exclusions, max_gap_ns):
    if (a.device_id != b.device_id or a.epoch != b.epoch or a.seq + 1 != b.seq or b.rx_ns < a.rx_ns
            or not 0 < b.t_ns - a.t_ns <= max_gap_ns
            or any(a.t_ns < end and start <= b.t_ns for start, end in exclusions)):
        return False
    if a.gps_utc_ns is None or b.gps_utc_ns is None:
        return a.gps_utc_ns is b.gps_utc_ns
    return 0 < b.gps_utc_ns - a.gps_utc_ns <= max_gap_ns


def segments(points, exclusions, max_gap_ns):
    groups = []
    for point in points:
        if not groups or not _continuous(groups[-1][-1].lat, point.lat, exclusions, max_gap_ns):
            groups.append([])
        groups[-1].append(point)
    return groups


def gpx(groups):
    root = ET.Element("gpx", xmlns="http://www.topografix.com/GPX/1/1", version="1.1", creator="GLT synthetic")
    track = ET.SubElement(root, "trk")
    for group in groups:
        segment = ET.SubElement(track, "trkseg")
        for p in group:
            point = ET.SubElement(segment, "trkpt", lat=f"{p.lat.value:.9f}", lon=f"{p.lon:.9f}")
            if p.height is not None:
                ET.SubElement(point, "ele").text = f"{p.height:.3f}"
            if p.lat.gps_utc_ns is not None:
                seconds, fraction = divmod(p.lat.gps_utc_ns, _NS)
                stamp = datetime.fromtimestamp(seconds, UTC)
                ET.SubElement(point, "time").text = f"{stamp:%Y-%m-%dT%H:%M:%S}.{fraction:09d}Z"
            ET.SubElement(point, "fix").text = f"{p.fix}d"
            if p.sats is not None:
                ET.SubElement(point, "sat").text = str(p.sats)
    return ET.tostring(root, encoding="utf-8", xml_declaration=True)


def kml(groups):
    root = ET.Element("kml", xmlns="http://www.opengis.net/kml/2.2")
    document = ET.SubElement(root, "Document")
    for group in groups:
        for height, run in groupby(group, key=lambda p: p.height is not None):
            coords = [f"{p.lon:.9f},{p.lat.value:.9f}" + (f",{p.height:.3f}" if height else "") for p in run]
            place = ET.SubElement(document, "Placemark")
            shape = ET.SubElement(place, "Point" if len(coords) == 1 else "LineString")
            if height:
                ET.SubElement(shape, "altitudeMode").text = "absolute"
            ET.SubElement(shape, "coordinates").text = " ".join(coords)
    return ET.tostring(root, encoding="utf-8", xml_declaration=True)


# Fixed VBO columns must be present in the same frame. Do not silently
# substitute speed from OBD or zero-fill a missing satellite count or height.
def vbo_runs(groups):
    for group in groups:
        run = []
        for p in group:
            ns = p.lat.gps_utc_ns
            valid = p.fix == 3 and None not in (ns, p.sats, p.speed, p.heading, p.height)
            if run and (not valid or ns // _DAY != previous // _DAY or ns // 1_000_000 <= previous // 1_000_000):
                yield run
                run = []
            if valid:
                run.append(p)
                previous = ns
        if run:
            yield run


def vbo(run):
    start = datetime.fromtimestamp(run[0].lat.gps_utc_ns // _NS, UTC)
    lines = [f"File created on {start:%d/%m/%Y at %H:%M:%S}", "", "[header]", "satellites", "time",
             "latitude", "longitude", "velocity kmh", "heading", "height", "", "[channel units]",
             "count", "HHMMSS.sss", "minutes north", "minutes west", "km/h", "deg", "m", "",
             "[column names]", "sats time lat long velocity heading height", "", "[data]"]
    for p in run:
        seconds, fraction = divmod(p.lat.gps_utc_ns, _NS)
        stamp = datetime.fromtimestamp(seconds, UTC)
        lines.append(f"{p.sats:03d} {stamp:%H%M%S}.{fraction // 1_000_000:03d} "
                     f"{60 * p.lat.value:+.6f} {-60 * p.lon:+.6f} {p.speed:.3f} {p.heading:.5f} {p.height:+.3f}")
    return ("\r\n".join(lines) + "\r\n").encode("ascii")
