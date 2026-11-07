"""Kürzen einer Tourdatei (GPX oder TCX) am Anfang und/oder Ende.

Die Indizes beziehen sich auf die Koordinatenliste aus load_track_data (bei GPX alle Trackpunkte
aller Tracks/Segmente, bei TCX nur Trackpunkte mit Position), also genau auf die Punkte, die die
Detailseite anzeigt. Behalten werden die Punkte start_index bis end_index (einschließlich).
"""
import xml.etree.ElementTree as ET
from datetime import datetime, timezone

import gpxpy

from .tcx_utils import TCX_NS, TPX_NS
from .track_files import track_extension

# Mindestens so viele Punkte müssen nach dem Kürzen übrig bleiben
MIN_REMAINING_POINTS = 2


def _check_range(start_index: int, end_index: int, total: int, expected_count) -> None:
    if expected_count is not None and expected_count != total:
        raise ValueError("Die Tourdatei hat sich geändert. Bitte die Seite neu laden.")
    if start_index < 0 or end_index > total - 1 or end_index - start_index + 1 < MIN_REMAINING_POINTS:
        raise ValueError("Ungültiger Bereich zum Kürzen.")
    if start_index == 0 and end_index == total - 1:
        raise ValueError("Es wurde nichts gekürzt.")


def _trim_gpx(file_path: str, out_path: str, start_index: int, end_index: int, expected_count) -> None:
    with open(file_path, "r", encoding="utf-8") as file_handle:
        gpx = gpxpy.parse(file_handle)

    total = sum(len(segment.points) for track in gpx.tracks for segment in track.segments)
    _check_range(start_index, end_index, total, expected_count)

    offset = 0
    for track in gpx.tracks:
        for segment in track.segments:
            count = len(segment.points)
            low = max(start_index - offset, 0)
            high = min(end_index - offset + 1, count)
            segment.points = segment.points[low:high] if low < high else []
            offset += count
        track.segments = [segment for segment in track.segments if segment.points]
    gpx.tracks = [track for track in gpx.tracks if track.segments]

    # Zeit in den Metadaten auf den neuen Start setzen
    first_time = next((p.time for t in gpx.tracks for s in t.segments for p in s.points if p.time), None)
    if first_time and gpx.time:
        gpx.time = first_time

    with open(out_path, "w", encoding="utf-8") as file_handle:
        file_handle.write(gpx.to_xml())


def _parse_time(value):
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def _child_float(element, path):
    found = element.find(path)
    if found is None or found.text is None:
        return None
    try:
        return float(found.text)
    except ValueError:
        return None


def _set_child(element, path, value) -> None:
    found = element.find(path)
    if found is not None:
        found.text = value


def _format_number(value: float) -> str:
    return f"{value:.1f}"


def _trim_tcx(file_path: str, out_path: str, start_index: int, end_index: int, expected_count) -> None:
    ET.register_namespace("", TCX_NS[1:-1])
    ET.register_namespace("ax2", TPX_NS[1:-1])
    ET.register_namespace("xsi", "http://www.w3.org/2001/XMLSchema-instance")

    tree = ET.parse(file_path)
    activity = tree.getroot().find(f"{TCX_NS}Activities/{TCX_NS}Activity")
    if activity is None:
        raise ValueError("TCX enthält keine Aktivität")

    # Alle Trackpunkte in Dateireihenfolge; nur Punkte mit Position zählen als Index
    sequence = []
    positioned = []
    for lap in activity.findall(f"{TCX_NS}Lap"):
        for track in lap.findall(f"{TCX_NS}Track"):
            for trackpoint in track.findall(f"{TCX_NS}Trackpoint"):
                has_position = (
                    _child_float(trackpoint, f"{TCX_NS}Position/{TCX_NS}LatitudeDegrees") is not None
                    and _child_float(trackpoint, f"{TCX_NS}Position/{TCX_NS}LongitudeDegrees") is not None
                )
                if has_position:
                    positioned.append(len(sequence))
                sequence.append((lap, track, trackpoint))

    _check_range(start_index, end_index, len(positioned), expected_count)
    # Punkte ohne Position am nicht gekürzten Ende bleiben erhalten
    first_kept = positioned[start_index] if start_index > 0 else 0
    last_kept = positioned[end_index] if end_index < len(positioned) - 1 else len(sequence) - 1

    def lap_span(lap):
        times = [_parse_time(tp.findtext(f"{TCX_NS}Time")) for tp in lap.iter(f"{TCX_NS}Trackpoint")]
        times = [t for t in times if t]
        return (max(times) - min(times)).total_seconds() if len(times) > 1 else 0.0

    def lap_distance_range(lap):
        values = [_child_float(tp, f"{TCX_NS}DistanceMeters") for tp in lap.iter(f"{TCX_NS}Trackpoint")]
        values = [v for v in values if v is not None]
        return (values[0], values[-1]) if values else None

    # Lap-Kennzahlen vor dem Kürzen merken, um sie anteilig anzupassen
    laps = activity.findall(f"{TCX_NS}Lap")
    spans_before = {id(lap): lap_span(lap) for lap in laps}
    ranges_before = {id(lap): lap_distance_range(lap) for lap in laps}
    changed_laps = set()

    for position, (lap, track, trackpoint) in enumerate(sequence):
        if position < first_kept or position > last_kept:
            track.remove(trackpoint)
            changed_laps.add(id(lap))

    for lap in laps:
        for track in lap.findall(f"{TCX_NS}Track"):
            if track.find(f"{TCX_NS}Trackpoint") is None:
                lap.remove(track)

        points = list(lap.iter(f"{TCX_NS}Trackpoint"))
        if not points:
            activity.remove(lap)
            continue
        if id(lap) not in changed_laps:
            continue

        first_time = points[0].findtext(f"{TCX_NS}Time")
        if first_time:
            lap.set("StartTime", first_time.strip())

        # Fahrzeit und Kalorien im Verhältnis der verbliebenen Zeitspanne kürzen
        old_span = spans_before.get(id(lap)) or 0.0
        ratio = min(lap_span(lap) / old_span, 1.0) if old_span else 1.0
        total_time = _child_float(lap, f"{TCX_NS}TotalTimeSeconds")
        if total_time is not None:
            _set_child(lap, f"{TCX_NS}TotalTimeSeconds", _format_number(total_time * ratio))
        calories = _child_float(lap, f"{TCX_NS}Calories")
        if calories is not None:
            _set_child(lap, f"{TCX_NS}Calories", str(int(round(calories * ratio))))

        # Lap-Distanz um die am Anfang und Ende weggefallene Strecke verringern
        old_distance = _child_float(lap, f"{TCX_NS}DistanceMeters")
        if old_distance is not None:
            old_range = ranges_before.get(id(lap))
            new_range = lap_distance_range(lap)
            if old_range and new_range:
                removed = (new_range[0] - old_range[0]) + (old_range[1] - new_range[1])
                new_distance = old_distance - max(removed, 0.0)
            else:
                new_distance = old_distance * ratio
            _set_child(lap, f"{TCX_NS}DistanceMeters", _format_number(max(new_distance, 0.0)))

        speeds = [
            s for s in (_child_float(tp, f"{TCX_NS}Extensions/{TPX_NS}TPX/{TPX_NS}Speed") for tp in points)
            if s is not None
        ]
        if speeds and lap.find(f"{TCX_NS}MaximumSpeed") is not None:
            _set_child(lap, f"{TCX_NS}MaximumSpeed", f"{max(speeds):.6f}")

    # Distanzwerte der Trackpunkte beginnen wieder bei 0
    kept_points = [tp for _, _, tp in sequence[first_kept:last_kept + 1]]
    distance_offset = next(
        (d for d in (_child_float(tp, f"{TCX_NS}DistanceMeters") for tp in kept_points) if d is not None), 0.0
    )
    if distance_offset:
        for trackpoint in kept_points:
            value = _child_float(trackpoint, f"{TCX_NS}DistanceMeters")
            if value is not None:
                _set_child(trackpoint, f"{TCX_NS}DistanceMeters", _format_number(max(value - distance_offset, 0.0)))

    tree.write(out_path, encoding="UTF-8", xml_declaration=True)


TRIMMERS = {
    ".gpx": _trim_gpx,
    ".tcx": _trim_tcx,
}


def trim_track_file(file_path: str, out_path: str, start_index: int, end_index: int, expected_count=None) -> None:
    """Schreibt die gekürzte Tour nach out_path; die Originaldatei bleibt unverändert."""
    trimmer = TRIMMERS.get(track_extension(file_path))
    if trimmer is None:
        raise ValueError("Dieses Dateiformat kann nicht gekürzt werden.")
    trimmer(file_path, out_path, start_index, end_index, expected_count)
