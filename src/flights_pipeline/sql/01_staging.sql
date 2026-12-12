-- Staging layer: typed, cleaned copies of the raw tables.
-- Rules applied here:
--   * the literal 'NA' becomes NULL
--   * times stored as HHMM integers (517 = 05:17) get a minutes-after-midnight column
--   * physically impossible values are set to NULL and logged in dq_quarantine
--   * exact duplicate keys are removed, keeping the first row of the file
-- The run id comes from the one-row table _run, filled by the Python runner.

CREATE TABLE IF NOT EXISTS dq_quarantine (
    run_id      INTEGER,
    table_name  TEXT,
    source_row  INTEGER,
    column_name TEXT,
    bad_value   TEXT,
    reason      TEXT
);
DELETE FROM dq_quarantine WHERE run_id = (SELECT run_id FROM _run);

-- ---------------------------------------------------------------- flights
DROP TABLE IF EXISTS stg_flights;
CREATE TABLE stg_flights AS
WITH typed AS (
    SELECT
        _row                                         AS source_row,
        printf('%04d-%02d-%02d', CAST(year AS INTEGER), CAST(month AS INTEGER), CAST(day AS INTEGER))
                                                     AS flight_date,
        CAST(NULLIF(dep_time, 'NA') AS INTEGER)      AS dep_hhmm,
        CAST(sched_dep_time AS INTEGER)              AS sched_dep_hhmm,
        CAST(NULLIF(dep_delay, 'NA') AS INTEGER)     AS dep_delay_min,
        CAST(NULLIF(arr_time, 'NA') AS INTEGER)      AS arr_hhmm,
        CAST(sched_arr_time AS INTEGER)              AS sched_arr_hhmm,
        CAST(NULLIF(arr_delay, 'NA') AS INTEGER)     AS arr_delay_min,
        carrier,
        CAST(flight AS INTEGER)                      AS flight_number,
        NULLIF(tailnum, 'NA')                        AS tailnum,
        origin,
        dest,
        CAST(NULLIF(air_time, 'NA') AS INTEGER)      AS air_time_min,
        CAST(distance AS INTEGER)                    AS distance_mi,
        time_hour                                    AS sched_hour_utc  -- scheduled hour, in UTC
    FROM raw_flights
)
SELECT
    *,
    (sched_dep_hhmm / 100) * 60 + sched_dep_hhmm % 100            AS sched_dep_minute,
    CASE WHEN dep_hhmm IS NOT NULL
         THEN (dep_hhmm / 100) * 60 + dep_hhmm % 100 END          AS dep_minute,
    sched_dep_hhmm / 100                                          AS sched_dep_hour,
    -- Scheduled and actual departure as local timestamps. The actual time is
    -- built from the delay, not from dep_hhmm, so a flight scheduled at 23:50
    -- that leaves at 00:20 lands on the next day automatically.
    datetime(flight_date, ((sched_dep_hhmm / 100) * 60 + sched_dep_hhmm % 100) || ' minutes')
                                                                  AS sched_dep_local,
    CASE WHEN dep_delay_min IS NOT NULL
         THEN datetime(flight_date,
                       ((sched_dep_hhmm / 100) * 60 + sched_dep_hhmm % 100 + dep_delay_min) || ' minutes')
    END                                                           AS actual_dep_local,
    CASE WHEN dep_hhmm IS NULL      THEN 'cancelled'
         WHEN arr_delay_min IS NULL THEN 'arrival_unknown'  -- departed, but no arrival delay: usually a diversion
         ELSE 'completed' END                                     AS status
FROM typed;

-- ---------------------------------------------------------------- weather
-- Wind speeds above 200 mph are not plausible at a New York airport (the
-- strongest gusts ever measured in the city are far lower), so they are
-- treated as recording errors.
INSERT INTO dq_quarantine
SELECT (SELECT run_id FROM _run), 'raw_weather', _row, 'wind_speed', wind_speed, 'wind speed above 200 mph'
FROM raw_weather
WHERE wind_speed <> 'NA' AND CAST(wind_speed AS REAL) > 200;

DROP TABLE IF EXISTS stg_weather;
CREATE TABLE stg_weather AS
WITH typed AS (
    SELECT
        _row                                          AS source_row,
        origin,
        time_hour                                     AS hour_utc,
        printf('%04d-%02d-%02d', CAST(year AS INTEGER), CAST(month AS INTEGER), CAST(day AS INTEGER))
                                                      AS local_date,
        CAST(hour AS INTEGER)                         AS local_hour,
        CAST(NULLIF(temp, 'NA') AS REAL)              AS temp_f,
        CAST(NULLIF(dewp, 'NA') AS REAL)              AS dewpoint_f,
        CAST(NULLIF(humid, 'NA') AS REAL)             AS humidity_pct,
        CAST(NULLIF(wind_dir, 'NA') AS INTEGER)       AS wind_dir_deg,
        CASE WHEN wind_speed <> 'NA' AND CAST(wind_speed AS REAL) <= 200
             THEN CAST(wind_speed AS REAL) END        AS wind_speed_mph,
        CAST(NULLIF(wind_gust, 'NA') AS REAL)         AS wind_gust_mph,
        CAST(NULLIF(precip, 'NA') AS REAL)            AS precip_in,
        CAST(NULLIF(pressure, 'NA') AS REAL)          AS pressure_mb,
        CAST(NULLIF(visib, 'NA') AS REAL)             AS visibility_mi,
        ROW_NUMBER() OVER (PARTITION BY origin, time_hour ORDER BY _row) AS dup_rank
    FROM raw_weather
)
SELECT source_row, origin, hour_utc, local_date, local_hour, temp_f, dewpoint_f, humidity_pct,
       wind_dir_deg, wind_speed_mph, wind_gust_mph, precip_in, pressure_mb, visibility_mi
FROM typed
WHERE dup_rank = 1;

-- ---------------------------------------------------------------- reference tables
DROP TABLE IF EXISTS stg_airports;
CREATE TABLE stg_airports AS
SELECT faa, name,
       CAST(NULLIF(lat, '') AS REAL) AS lat, CAST(NULLIF(lon, '') AS REAL) AS lon,
       CAST(NULLIF(alt, '') AS INTEGER) AS alt_ft, CAST(tz AS INTEGER) AS utc_offset_h,
       dst, tzone, 'airports.csv' AS source
FROM raw_airports
UNION ALL
-- Hand-added airports, only where the source file has no row for them.
SELECT faa, name, NULL, NULL, NULL, CAST(tz AS INTEGER), dst, tzone, 'seeds/airports_patch.csv'
FROM seed_airports_patch
WHERE faa NOT IN (SELECT faa FROM raw_airports);

DROP TABLE IF EXISTS stg_planes;
CREATE TABLE stg_planes AS
SELECT tailnum,
       CAST(NULLIF(year, 'NA') AS INTEGER)    AS year_built,
       type, manufacturer, model,
       CAST(NULLIF(engines, 'NA') AS INTEGER) AS engines,
       CAST(NULLIF(seats, 'NA') AS INTEGER)   AS seats,
       engine
FROM raw_planes;

DROP TABLE IF EXISTS stg_airlines;
CREATE TABLE stg_airlines AS SELECT carrier, name FROM raw_airlines;

-- Indexes for the joins that the checks and marts run.
CREATE UNIQUE INDEX IF NOT EXISTS ix_stg_weather_hour ON stg_weather (origin, hour_utc);
CREATE INDEX IF NOT EXISTS ix_stg_flights_hour ON stg_flights (origin, sched_hour_utc);
CREATE INDEX IF NOT EXISTS ix_stg_planes_tailnum ON stg_planes (tailnum);
CREATE INDEX IF NOT EXISTS ix_stg_airports_faa ON stg_airports (faa);
