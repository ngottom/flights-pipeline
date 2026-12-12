-- Marts: the tables analysts query. Built only after the blocking checks pass.

DROP TABLE IF EXISTS fct_flights;
CREATE TABLE fct_flights AS
SELECT
    f.source_row,
    f.flight_date,
    CAST(strftime('%m', f.flight_date) AS INTEGER)          AS month,
    CAST(strftime('%w', f.flight_date) AS INTEGER)          AS weekday,  -- 0 = Sunday
    f.carrier,
    f.flight_number,
    f.tailnum,
    f.origin,
    f.dest,
    f.sched_dep_local,
    f.actual_dep_local,
    f.sched_dep_hour,
    f.dep_delay_min,
    f.arr_delay_min,
    f.air_time_min,
    f.distance_mi,
    f.status,
    f.arr_delay_min > 15                                     AS arrived_late,   -- the usual 15-minute rule
    f.dest IN (SELECT faa FROM raw_airports)                 AS dest_in_source_airports,
    f.tailnum IN (SELECT tailnum FROM stg_planes)            AS plane_known,
    -- Weather at the origin airport in the scheduled hour of departure.
    w.temp_f, w.wind_speed_mph, w.wind_gust_mph, w.precip_in, w.visibility_mi,
    w.source_row IS NOT NULL                                 AS weather_known
FROM stg_flights f
LEFT JOIN stg_weather w
       ON w.origin = f.origin AND w.hour_utc = f.sched_hour_utc;

CREATE INDEX IF NOT EXISTS ix_fct_flights_date ON fct_flights (flight_date, origin);
CREATE INDEX IF NOT EXISTS ix_fct_flights_carrier ON fct_flights (carrier);

DROP TABLE IF EXISTS dim_airport;
CREATE TABLE dim_airport AS SELECT * FROM stg_airports;

DROP TABLE IF EXISTS dim_carrier;
CREATE TABLE dim_carrier AS SELECT * FROM stg_airlines;

DROP TABLE IF EXISTS dim_plane;
CREATE TABLE dim_plane AS SELECT * FROM stg_planes;

-- One row per day and origin airport: the shape most dashboards want.
DROP TABLE IF EXISTS mart_daily_origin;
CREATE TABLE mart_daily_origin AS
SELECT
    flight_date,
    origin,
    COUNT(*)                                          AS flights,
    SUM(status = 'cancelled')                         AS cancelled,
    ROUND(AVG(dep_delay_min), 2)                      AS avg_dep_delay_min,
    ROUND(AVG(arrived_late) * 100, 1)                 AS pct_arrived_late,
    MAX(precip_in)                                    AS max_hourly_precip_in,
    MIN(visibility_mi)                                AS min_visibility_mi
FROM fct_flights
GROUP BY flight_date, origin;
