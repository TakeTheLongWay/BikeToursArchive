import os
import shutil
from datetime import date

from flask import Blueprint, current_app, jsonify, request, send_file

from ..db.database import mysql_connection_wrapper
from ..services.track_files import MIME_TYPES, load_track_data, parse_track_file, track_extension
from ..services.track_trim import trim_track_file
from ..utils import (
    build_gpx_path,
    activity_type_condition,
    format_date_display,
    format_duration_hm,
    is_all_month_selection,
    parse_year_value,
)

tours_bp = Blueprint("tours", __name__)


@tours_bp.route("/api/tours", methods=["GET"])
@mysql_connection_wrapper
def api_tours(cursor):
    try:
        type_sql, type_params = activity_type_condition(request.args.get("type"), "a.activity_type")
        month = request.args.get("month")
        year = request.args.get("year")
        # "Touren mit Bildern": alle Touren mit Einträgen in activities.media, unabhängig von Monat/Jahr
        with_media = request.args.get("media") == "with"
        if with_media:
            month = year = None

        sql = (
            "SELECT "
            "a.activity_id, "
            "a.activity_name, "
            "a.activity_date, "
            "a.elapsed_time_s, "
            "a.distance_km, "
            "COALESCE(b.name, '') AS bike_name "
            "FROM activities a "
            "LEFT JOIN bikes b ON b.id = a.bike_id "
            "WHERE 1 = 1"
        )
        sql += type_sql
        params = list(type_params)

        if with_media:
            sql += " AND TRIM(COALESCE(a.media, '')) <> ''"

        if year:
            year_i = parse_year_value(year)
            sql += " AND YEAR(a.activity_date) = %s"
            params.append(year_i)

            if isAllMonthSelection := is_all_month_selection(month):
                today = date.today()
                if year_i == today.year:
                    sql += " AND a.activity_date <= %s"
                    params.append(today)
            elif month:
                sql += " AND MONTH(a.activity_date) = %s"
                params.append(int(month))
        elif month and not is_all_month_selection(month):
            sql += " AND MONTH(a.activity_date) = %s"
            params.append(int(month))

        sql += " ORDER BY a.activity_date DESC"
        cursor.execute(sql, params)
        rows = cursor.fetchall() or []

        tours = []
        for row in rows:
            tours.append(
                {
                    "id": row["activity_id"],
                    "name": row["activity_name"],
                    "date_display": format_date_display(row["activity_date"]),
                    "duration_hm": format_duration_hm(row["elapsed_time_s"]),
                    "distance_km": round(float(row["distance_km"] or 0), 2),
                    "bike_name": row["bike_name"] or "n/a",
                }
            )

        return jsonify(tours)
    except Exception as exc:
        current_app.logger.error("FEHLER in api_tours: %s", exc)
        return jsonify({"error": str(exc)}), 500


@tours_bp.route("/api/tour-names", methods=["GET"])
@mysql_connection_wrapper
def api_tour_names(cursor):
    # Zuletzt verwendete Namen (jüngste Tour mit diesem Namen) zuoberst,
    # nie verwendete Namen alphabetisch am Ende
    cursor.execute(
        """
        SELECT tn.name
        FROM tour_names tn
        LEFT JOIN (
            SELECT TRIM(activity_name) AS name, MAX(activity_date) AS last_used
            FROM activities
            GROUP BY TRIM(activity_name)
        ) a ON a.name = tn.name
        ORDER BY a.last_used IS NULL, a.last_used DESC, tn.name ASC
        """
    )
    return jsonify([row["name"] for row in cursor.fetchall()])


@tours_bp.route("/api/tours/<int:tour_id>/name", methods=["PUT"])
@mysql_connection_wrapper
def api_update_tour_name(cursor, tour_id):
    try:
        data = request.get_json(silent=True) or {}
        new_name = str(data.get("name", "")).strip()

        if not new_name:
            return jsonify({"status": "error", "message": "Der Tourname darf nicht leer sein."}), 400

        if len(new_name) > 255:
            return jsonify({"status": "error", "message": "Der Tourname ist zu lang."}), 400

        cursor.execute("SELECT activity_id FROM activities WHERE activity_id = %s", (tour_id,))
        row = cursor.fetchone()
        if not row:
            return jsonify({"status": "error", "message": "Tour nicht gefunden."}), 404

        cursor.execute(
            "UPDATE activities SET activity_name = %s WHERE activity_id = %s",
            (new_name, tour_id),
        )

        # Neue Namen in die Auswahlliste aufnehmen; vorhandene bleiben unverändert
        cursor.execute("INSERT IGNORE INTO tour_names (name) VALUES (%s)", (new_name,))
        name_added = cursor.rowcount == 1

        return jsonify({"status": "ok", "tour_id": tour_id, "name": new_name, "name_added": name_added})
    except Exception as exc:
        current_app.logger.error("FEHLER beim Umbenennen der Tour %s: %s", tour_id, exc)
        return jsonify({"status": "error", "message": str(exc)}), 500


@tours_bp.route("/api/tours/<int:tour_id>/bike", methods=["PUT"])
@mysql_connection_wrapper
def api_update_tour_bike(cursor, tour_id):
    try:
        data = request.get_json(silent=True) or {}
        bike_id = data.get("bike_id")

        cursor.execute("SELECT activity_id FROM activities WHERE activity_id = %s", (tour_id,))
        activity_row = cursor.fetchone()
        if not activity_row:
            return jsonify({"status": "error", "message": "Tour nicht gefunden."}), 404

        if bike_id in (None, "", "null"):
            cursor.execute(
                "UPDATE activities SET bike_id = NULL WHERE activity_id = %s",
                (tour_id,),
            )
            return jsonify({"status": "ok", "tour_id": tour_id, "bike_id": None})

        try:
            bike_id_int = int(bike_id)
        except (TypeError, ValueError):
            return jsonify({"status": "error", "message": "Ungültige Bike-ID."}), 400

        cursor.execute("SELECT id, name FROM bikes WHERE id = %s", (bike_id_int,))
        bike_row = cursor.fetchone()
        if not bike_row:
            return jsonify({"status": "error", "message": "Bike nicht gefunden."}), 404

        cursor.execute(
            "UPDATE activities SET bike_id = %s WHERE activity_id = %s",
            (bike_id_int, tour_id),
        )

        return jsonify(
            {
                "status": "ok",
                "tour_id": tour_id,
                "bike_id": bike_id_int,
                "bike_name": bike_row["name"],
            }
        )
    except Exception as exc:
        current_app.logger.error("FEHLER beim Speichern des Bikes für Tour %s: %s", tour_id, exc)
        return jsonify({"status": "error", "message": str(exc)}), 500


@tours_bp.route("/api/bikes", methods=["GET"])
@mysql_connection_wrapper
def api_bikes(cursor):
    try:
        cursor.execute(
            """
            SELECT
                b.id,
                b.name,
                b.init_km,
                COALESCE(SUM(a.distance_km), 0) AS tour_km
            FROM bikes b
            LEFT JOIN activities a ON a.bike_id = b.id
            WHERE b.endDate IS NULL
            GROUP BY b.id, b.name, b.init_km
            ORDER BY b.name ASC
            """
        )
        rows = cursor.fetchall() or []
        bikes = []
        for row in rows:
            init_km = float(row["init_km"] or 0)
            tour_km = float(row["tour_km"] or 0)
            bikes.append(
                {
                    "id": row["id"],
                    "name": row["name"],
                    "total_km": round(init_km + tour_km, 1),
                }
            )
        return jsonify(bikes)
    except Exception as exc:
        current_app.logger.error("FEHLER in api_bikes: %s", exc)
        return jsonify({"error": str(exc)}), 500



@tours_bp.route("/api/tours/<int:tour_id>/gpx", methods=["GET"])
@mysql_connection_wrapper
def api_download_gpx(cursor, tour_id):
    try:
        cursor.execute(
            "SELECT activity_name, filename FROM activities WHERE activity_id = %s",
            (tour_id,)
        )
        row = cursor.fetchone()
        if not row:
            return jsonify({"status": "error", "message": "Tour nicht gefunden."}), 404

        filename = row.get("filename")
        if not filename:
            return jsonify({"status": "error", "message": "Keine Tourdatei vorhanden."}), 404

        gpx_base = current_app.config["GPX_BASE_PATH"]
        gpx_path = os.path.join(gpx_base, filename)

        if not os.path.exists(gpx_path):
            return jsonify({"status": "error", "message": "Tourdatei nicht gefunden."}), 404

        # Dateiname aus Tourname ableiten (Sonderzeichen bereinigen)
        tour_name = row.get("activity_name", f"tour_{tour_id}")
        safe_name = "".join(c if c.isalnum() or c in " _-" else "_" for c in tour_name).strip()
        # Endung und MIME-Typ der gespeicherten Datei (GPX oder TCX) übernehmen
        extension = track_extension(filename) or ".gpx"
        download_name = f"{safe_name}{extension}"

        return send_file(
            gpx_path,
            as_attachment=True,
            download_name=download_name,
            mimetype=MIME_TYPES.get(extension, "application/octet-stream"),
        )
    except Exception as exc:
        current_app.logger.error("FEHLER beim GPX-Download Tour %s: %s", tour_id, exc)
        return jsonify({"status": "error", "message": str(exc)}), 500


# Spalten, die nach dem Kürzen aus der neu eingelesenen Datei übernommen werden (wenn vorhanden);
# Name, Typ, Bike und Temperaturen bleiben unverändert
TRIM_UPDATE_COLUMNS = (
    "activity_date",
    "elapsed_time_s",
    "distance_km",
    "elevation_gain_m",
    "min_elevation_m",
    "max_elevation_m",
    "avg_watts",
    "max_watts",
    "calories",
    "moving_time_s",
    "max_speed_kmh",
    "avg_cadence_rpm",
    "max_cadence_rpm",
    "avg_heart_rate_bpm",
    "max_heart_rate_bpm",
)


@tours_bp.route("/api/tours/<int:tour_id>/trim", methods=["POST"])
@mysql_connection_wrapper
def api_trim_tour(cursor, tour_id):
    data = request.get_json(silent=True) or {}
    try:
        start_index = int(data.get("start"))
        end_index = int(data.get("end"))
        expected_count = int(data["count"]) if data.get("count") is not None else None
    except (TypeError, ValueError):
        return jsonify({"status": "error", "message": "Ungültiger Bereich zum Kürzen."}), 400

    cursor.execute("SELECT filename FROM activities WHERE activity_id = %s", (tour_id,))
    row = cursor.fetchone()
    if not row:
        return jsonify({"status": "error", "message": "Tour nicht gefunden."}), 404

    track_path = build_gpx_path(current_app.config["GPX_BASE_PATH"], row.get("filename"))
    if not track_path or not os.path.exists(track_path):
        return jsonify({"status": "error", "message": "Tourdatei nicht gefunden."}), 404

    extension = track_extension(track_path)
    tmp_path = f"{track_path}.trim{extension}"
    try:
        trim_track_file(track_path, tmp_path, start_index, end_index, expected_count)

        track_data = parse_track_file(tmp_path)
        # Min./Max. Höhe aus den verbliebenen Punkten (GPX liefert sie beim Einlesen nicht)
        coords, _ = load_track_data(tmp_path)
        elevations = [point[2] for point in coords if point[2] is not None]
        if elevations:
            track_data.setdefault("min_elevation_m", round(min(elevations), 1))
            track_data.setdefault("max_elevation_m", round(max(elevations), 1))

        updates = {column: track_data[column] for column in TRIM_UPDATE_COLUMNS if column in track_data}
        # Geschätzte Leistung verwerfen, die Detailseite schätzt sie für den gekürzten Track neu
        updates["avg_watts_est"] = None
        assignments = ", ".join(f"{column} = %s" for column in updates)
        cursor.execute(
            f"UPDATE activities SET {assignments} WHERE activity_id = %s",
            (*updates.values(), tour_id),
        )

        # Original einmalig sichern, damit sich das Kürzen rückgängig machen lässt
        backup_path = f"{track_path}.orig"
        if not os.path.exists(backup_path):
            shutil.copy2(track_path, backup_path)
        os.replace(tmp_path, track_path)
    except ValueError as exc:
        return jsonify({"status": "error", "message": str(exc)}), 400
    except Exception as exc:
        current_app.logger.error("FEHLER beim Kürzen der Tour %s: %s", tour_id, exc)
        raise
    finally:
        if os.path.exists(tmp_path):
            os.remove(tmp_path)

    return jsonify({
        "status": "ok",
        "tour_id": tour_id,
        "distance_km": float(updates.get("distance_km") or 0),
        "elapsed_time_s": updates.get("elapsed_time_s"),
    })


@tours_bp.route("/api/tours/<int:tour_id>", methods=["DELETE"])
@mysql_connection_wrapper
def api_delete_tour(cursor, tour_id):
    try:
        cursor.execute("SELECT activity_id FROM activities WHERE activity_id = %s", (tour_id,))
        row = cursor.fetchone()
        if not row:
            return jsonify({"status": "error", "message": "Tour nicht gefunden."}), 404

        cursor.execute("DELETE FROM activities WHERE activity_id = %s", (tour_id,))

        return jsonify({"status": "ok", "tour_id": tour_id})
    except Exception as exc:
        current_app.logger.error("FEHLER beim Löschen der Tour %s: %s", tour_id, exc)
        return jsonify({"status": "error", "message": str(exc)}), 500