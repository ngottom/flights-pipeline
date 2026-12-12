"""Data-quality checks.

Each check is one SQL query that returns the rows breaking a rule, so the
query you read is exactly what runs. A check has a severity:

* ``error``: the data cannot be trusted. The pipeline stops before it builds
  the marts, so nobody queries a broken table.
* ``warn``: a known issue that analysts must know about. The pipeline goes on
  and the issue is written into the report.

Every result is stored in ``dq_results`` with the run id, so you can compare
runs and see when an issue appeared.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass


@dataclass(frozen=True)
class Check:
    name: str
    table: str
    severity: str  # "error" or "warn"
    description: str
    failing_rows_sql: str  # a SELECT returning one row per problem
    max_failures: int = 0  # how many failing rows are tolerated before it fails


CHECKS: tuple[Check, ...] = (
    # ---- blocking checks: these must hold or the marts are not built
    Check("flights_not_empty", "stg_flights", "error",
          "The flights table has rows.",
          "SELECT 1 WHERE (SELECT COUNT(*) FROM stg_flights) = 0"),
    Check("flights_unique_key", "stg_flights", "error",
          "No two flights share carrier, flight number, origin and scheduled departure.",
          """SELECT carrier, flight_number, origin, sched_dep_local, COUNT(*)
             FROM stg_flights GROUP BY 1, 2, 3, 4 HAVING COUNT(*) > 1"""),
    Check("flights_required_fields", "stg_flights", "error",
          "Date, carrier, origin, destination and scheduled time are always present.",
          """SELECT source_row FROM stg_flights
             WHERE flight_date IS NULL OR carrier IS NULL OR origin IS NULL
                OR dest IS NULL OR sched_dep_hhmm IS NULL"""),
    Check("flights_valid_clock_times", "stg_flights", "error",
          "HHMM times have hours 0-24 and minutes 0-59.",
          """SELECT source_row FROM stg_flights
             WHERE sched_dep_hhmm % 100 > 59 OR sched_dep_hhmm / 100 > 24
                OR (dep_hhmm IS NOT NULL AND (dep_hhmm % 100 > 59 OR dep_hhmm / 100 > 24))
                OR (arr_hhmm IS NOT NULL AND (arr_hhmm % 100 > 59 OR arr_hhmm / 100 > 24))"""),
    Check("flights_delay_matches_times", "stg_flights", "error",
          "Departure delay equals actual minus scheduled time, allowing for midnight.",
          """SELECT source_row FROM stg_flights
             WHERE dep_minute IS NOT NULL AND dep_delay_min IS NOT NULL
               AND ((dep_minute - sched_dep_minute - dep_delay_min) % 1440 + 1440) % 1440 <> 0"""),
    Check("flights_origin_is_nyc", "stg_flights", "error",
          "Every flight leaves from one of the three New York airports in scope.",
          "SELECT source_row FROM stg_flights WHERE origin NOT IN ('JFK', 'LGA', 'EWR')"),
    Check("flights_known_carrier", "stg_flights", "error",
          "Every carrier code exists in the airlines table.",
          """SELECT DISTINCT carrier FROM stg_flights
             WHERE carrier NOT IN (SELECT carrier FROM stg_airlines)"""),
    Check("flights_known_destination", "stg_flights", "error",
          "Every destination exists in the airport dimension (source file plus hand patch).",
          """SELECT DISTINCT dest FROM stg_flights
             WHERE dest NOT IN (SELECT faa FROM stg_airports)"""),
    Check("flights_positive_distance", "stg_flights", "error",
          "Distance is positive.",
          "SELECT source_row FROM stg_flights WHERE distance_mi IS NULL OR distance_mi <= 0"),
    Check("weather_unique_hour", "stg_weather", "error",
          "One weather row per airport and hour after de-duplication.",
          "SELECT origin, hour_utc FROM stg_weather GROUP BY 1, 2 HAVING COUNT(*) > 1"),

    # ---- warnings: known issues that go into the report
    Check("airports_missing_from_source", "stg_flights", "warn",
          "Destinations missing from airports.csv and filled from seeds/airports_patch.csv.",
          """SELECT dest, COUNT(*) AS flights FROM stg_flights
             WHERE dest NOT IN (SELECT faa FROM raw_airports) GROUP BY dest"""),
    Check("tailnum_missing", "stg_flights", "warn",
          "Flights with no tail number.",
          "SELECT source_row FROM stg_flights WHERE tailnum IS NULL"),
    Check("tailnum_not_in_planes", "stg_flights", "warn",
          "Tail numbers that have no row in planes.csv.",
          """SELECT DISTINCT tailnum FROM stg_flights
             WHERE tailnum IS NOT NULL AND tailnum NOT IN (SELECT tailnum FROM stg_planes)"""),
    Check("arrival_unknown", "stg_flights", "warn",
          "Flights that departed but have no arrival delay (likely diverted).",
          "SELECT source_row FROM stg_flights WHERE status = 'arrival_unknown'"),
    Check("implausible_speed", "stg_flights", "warn",
          "Average airborne speed above 600 mph, faster than airliners cruise.",
          """SELECT source_row FROM stg_flights
             WHERE air_time_min > 0 AND distance_mi * 60.0 / air_time_min > 600"""),
    Check("weather_hours_missing", "stg_weather", "warn",
          "Hours of the year with no weather row, per airport.",
          """WITH RECURSIVE hours(h) AS (
                 SELECT datetime(MIN(hour_utc)) FROM stg_weather
                 UNION ALL
                 SELECT datetime(h, '+1 hour') FROM hours
                 WHERE h < (SELECT datetime(MAX(hour_utc)) FROM stg_weather)
             ),
             airports(origin) AS (SELECT DISTINCT origin FROM stg_weather)
             SELECT a.origin, hours.h FROM airports a CROSS JOIN hours
             WHERE NOT EXISTS (
                 SELECT 1 FROM stg_weather w
                 WHERE w.origin = a.origin
                   AND w.hour_utc = strftime('%Y-%m-%dT%H:%M:%SZ', hours.h))"""),
    Check("weather_values_quarantined", "dq_quarantine", "warn",
          "Physically impossible weather values that staging set to NULL.",
          """SELECT * FROM dq_quarantine
             WHERE run_id = (SELECT run_id FROM _run) AND table_name = 'raw_weather'"""),
    Check("flights_without_weather", "stg_flights", "warn",
          "Flights whose origin airport has no weather row for the scheduled hour.",
          """SELECT f.source_row FROM stg_flights f
             LEFT JOIN stg_weather w ON w.origin = f.origin AND w.hour_utc = f.sched_hour_utc
             WHERE w.source_row IS NULL"""),
    Check("planes_missing_year", "stg_planes", "warn",
          "Planes with no year of manufacture.",
          "SELECT tailnum FROM stg_planes WHERE year_built IS NULL"),
)

DQ_RESULTS_DDL = """
CREATE TABLE IF NOT EXISTS dq_results (
    run_id        INTEGER NOT NULL,
    check_name    TEXT    NOT NULL,
    table_name    TEXT    NOT NULL,
    severity      TEXT    NOT NULL,
    failing_rows  INTEGER NOT NULL,
    passed        INTEGER NOT NULL,
    description   TEXT    NOT NULL,
    sample        TEXT
)"""


@dataclass(frozen=True)
class CheckResult:
    check: Check
    failing_rows: int
    sample: list[tuple]

    @property
    def passed(self) -> bool:
        return self.failing_rows <= self.check.max_failures


def run_checks(con: sqlite3.Connection, run_id: int, checks=CHECKS) -> list[CheckResult]:
    con.execute(DQ_RESULTS_DDL)
    results = []
    for check in checks:
        (count,) = con.execute(f"SELECT COUNT(*) FROM ({check.failing_rows_sql})").fetchone()
        sample = con.execute(f"SELECT * FROM ({check.failing_rows_sql}) LIMIT 5").fetchall()
        results.append(CheckResult(check, count, sample))
    with con:
        con.execute("DELETE FROM dq_results WHERE run_id = ?", (run_id,))
        con.executemany(
            "INSERT INTO dq_results VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            [(run_id, r.check.name, r.check.table, r.check.severity, r.failing_rows,
              int(r.passed), r.check.description, repr(r.sample)) for r in results],
        )
    return results


def blocking_failures(results: list[CheckResult]) -> list[CheckResult]:
    return [r for r in results if r.check.severity == "error" and not r.passed]
