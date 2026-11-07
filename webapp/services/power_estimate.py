"""Schätzung der Ø Leistung aus einer Tourdatei für Touren ohne Leistungsmessung.

Radfahren: Physikmodell aus Roll-, Luftwiderstand und Steigung je Abschnitt (~100 m), negative
Leistung (Rollen, Bremsen) zählt als 0. Gehen: Energiebedarf aus Strecke und Höhenmetern.
Ergebnis ist die Ø Leistung bezogen auf die übergebene Zeitbasis (Fahrzeit bzw. Gesamtdauer),
damit "Watt * Sekunden / 1000" (calories_calc) die geschätzten Kalorien ergibt.
"""
import gpxpy

from .gpx_utils import haversine
from .tcx_utils import TCX_NS, _load_activity, _read_trackpoints
from .track_files import track_extension

GRAVITY = 9.81
AIR_DENSITY = 1.2           # kg/m³
ROLLING_RESISTANCE = 0.006  # Crr, Touren-/Trekkingreifen auf Asphalt
DRAG_AREA = 0.5             # CdA in m², aufrechte Sitzposition
DRIVETRAIN_EFFICIENCY = 0.97
BIKE_WEIGHT_KG = 18.0
EBIKE_WEIGHT_KG = 25.0
# Anteil der Leistung, den beim E-Bike der Fahrer selbst aufbringt (Rest: Motor); abgeleitet aus
# Bosch-TCX-Touren, bei denen die Fahrerleistung gemessen ist (~85-90 % der Modellleistung)
EBIKE_RIDER_SHARE = 0.8
# Höhere Ø Werte deuten auf eine fehlerhafte Datei (Track passt nicht zur Tourdauer)
MAX_PLAUSIBLE_WATTS = 600

# Gehen: Energiebedarf in kcal je kg Körpergewicht und km, Höhenmeter mit 25 % Wirkungsgrad
WALKING_KCAL_PER_KG_KM = 0.5
MUSCLE_EFFICIENCY = 0.25
JOULE_PER_KCAL = 4184.0

# Abschnittslänge für das Physikmodell, glättet GPS- und Höhenrauschen
CHUNK_LENGTH_M = 100.0
# Langsamer gilt als Pause, schneller als GPS-Sprung
MIN_MOVING_SPEED_MS = 1.0
MAX_SPEED_MS = 30.0

WALKING_TYPES = {"hiking", "hike", "wandern", "spaziergang", "walk", "walking", "running", "run", "lauf"}
EBIKE_TYPES = {"ebikeride", "e-bike-radfahrt"}


def _load_points(file_path: str):
    """Trackpunkte als (lat, lon, Höhe oder None, Zeit) in Dateireihenfolge."""
    extension = track_extension(file_path)
    if extension == ".gpx":
        with open(file_path, "r", encoding="utf-8") as file_handle:
            gpx = gpxpy.parse(file_handle)
        return [
            (p.latitude, p.longitude, p.elevation, p.time)
            for track in gpx.tracks for segment in track.segments for p in segment.points
        ]
    if extension == ".tcx":
        activity = _load_activity(file_path)
        points = [p for lap in activity.findall(f"{TCX_NS}Lap") for p in _read_trackpoints(lap)]
        return [
            (p["lat"], p["lon"], p["altitude"], p["time"])
            for p in points if p["lat"] is not None and p["lon"] is not None
        ]
    return []


def _moving_intervals(points):
    """Abschnitte in Bewegung als (Distanz m, Dauer s, Höhendifferenz m oder None)."""
    intervals = []
    for previous, current in zip(points, points[1:]):
        if previous[3] is None or current[3] is None:
            continue
        duration = (current[3] - previous[3]).total_seconds()
        if duration <= 0:
            continue
        distance = haversine(previous[0], previous[1], current[0], current[1])
        speed = distance / duration
        if speed < MIN_MOVING_SPEED_MS or speed > MAX_SPEED_MS:
            continue
        climb = current[2] - previous[2] if previous[2] is not None and current[2] is not None else None
        intervals.append((distance, duration, climb))
    return intervals


def _cycling_energy_j(intervals, system_mass_kg: float) -> float:
    energy = 0.0
    chunk_distance = chunk_duration = chunk_climb = 0.0

    def flush():
        speed = chunk_distance / chunk_duration
        power = (
            ROLLING_RESISTANCE * system_mass_kg * GRAVITY * speed
            + system_mass_kg * GRAVITY * chunk_climb / chunk_duration
            + 0.5 * AIR_DENSITY * DRAG_AREA * speed ** 3
        ) / DRIVETRAIN_EFFICIENCY
        return max(power, 0.0) * chunk_duration

    for distance, duration, climb in intervals:
        chunk_distance += distance
        chunk_duration += duration
        chunk_climb += climb or 0.0
        if chunk_distance >= CHUNK_LENGTH_M:
            energy += flush()
            chunk_distance = chunk_duration = chunk_climb = 0.0
    if chunk_duration > 0:
        energy += flush()
    return energy


def _walking_energy_j(intervals, rider_kg: float) -> float:
    distance_km = sum(distance for distance, _, _ in intervals) / 1000
    ascent_m = sum(climb for _, _, climb in intervals if climb and climb > 0)
    kcal = rider_kg * WALKING_KCAL_PER_KG_KM * distance_km
    kcal += rider_kg * GRAVITY * ascent_m / MUSCLE_EFFICIENCY / JOULE_PER_KCAL
    # Rückrechnung in "mechanische" Joule, damit Watt * Sekunden / 1000 wieder die kcal ergibt
    return kcal * 1000


def estimate_avg_watts(file_path: str, activity_type: str, rider_kg: float, time_base_s) -> int | None:
    """Geschätzte Ø Leistung (W) über time_base_s Sekunden; None, wenn keine Schätzung möglich ist."""
    if not time_base_s or time_base_s <= 0 or not rider_kg or rider_kg <= 0:
        return None
    try:
        points = _load_points(file_path)
    except Exception:
        return None

    intervals = _moving_intervals(points)
    if not intervals:
        return None

    kind = (activity_type or "").strip().lower()
    if kind in WALKING_TYPES:
        energy_j = _walking_energy_j(intervals, rider_kg)
    elif kind in EBIKE_TYPES:
        energy_j = _cycling_energy_j(intervals, rider_kg + EBIKE_WEIGHT_KG) * EBIKE_RIDER_SHARE
    else:
        energy_j = _cycling_energy_j(intervals, rider_kg + BIKE_WEIGHT_KG)

    watts = int(round(energy_j / time_base_s))
    return watts if 0 < watts <= MAX_PLAUSIBLE_WATTS else None
