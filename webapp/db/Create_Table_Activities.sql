use bikedesk;

CREATE TABLE `activities` (
  `activity_id` bigint NOT NULL AUTO_INCREMENT,
  `activity_date` datetime NOT NULL,
  `activity_name` varchar(255) COLLATE utf8mb4_unicode_ci NOT NULL,
  `activity_type` varchar(50) COLLATE utf8mb4_unicode_ci NOT NULL,
  `elapsed_time_s` int DEFAULT NULL,
  `distance_km` decimal(10,3) DEFAULT NULL,
  `gear_name` varchar(255) COLLATE utf8mb4_unicode_ci DEFAULT NULL,
  `filename` varchar(255) COLLATE utf8mb4_unicode_ci DEFAULT NULL,
  `elevation_gain_m` decimal(6,1) DEFAULT NULL,
  `min_elevation_m` decimal(6,1) DEFAULT NULL,
  `max_elevation_m` decimal(6,1) DEFAULT NULL,
  `avg_watts` int DEFAULT NULL,
  `calories` int DEFAULT NULL,
  `is_commute` tinyint(1) DEFAULT NULL,
  `bike_id` bigint DEFAULT NULL,
  `media` varchar(255) CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci DEFAULT NULL,
  `temp_min_c` decimal(4,1) DEFAULT NULL,
  `temp_max_c` decimal(4,1) DEFAULT NULL,
  -- Zusatzfelder aus TCX-Dateien (z. B. Bosch eBike Connect)
  `moving_time_s` int DEFAULT NULL,
  `max_speed_kmh` decimal(5,1) DEFAULT NULL,
  `avg_cadence_rpm` smallint DEFAULT NULL,
  `max_cadence_rpm` smallint DEFAULT NULL,
  `max_watts` int DEFAULT NULL,
  `avg_heart_rate_bpm` smallint DEFAULT NULL,
  `max_heart_rate_bpm` smallint DEFAULT NULL,
  `device_name` varchar(255) COLLATE utf8mb4_unicode_ci DEFAULT NULL,
  -- Aus dem Track geschätzte Ø Leistung für Touren ohne Leistungsmessung
  `avg_watts_est` int DEFAULT NULL,
  -- Kalorien aus Ø Leistung (gemessen, sonst geschätzt) und Fahrzeit (ohne Fahrzeit: Gesamtdauer):
  -- Watt * Sekunden / 1000
  `calories_calc` int GENERATED ALWAYS AS (
    ROUND(COALESCE(NULLIF(avg_watts, 0), NULLIF(avg_watts_est, 0))
      * COALESCE(NULLIF(moving_time_s, 0), NULLIF(elapsed_time_s, 0)) / 1000)
  ) STORED,
  PRIMARY KEY (`activity_id`)
) ENGINE=InnoDB AUTO_INCREMENT=16710935280 DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

