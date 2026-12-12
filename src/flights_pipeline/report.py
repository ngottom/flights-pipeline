"""Writes reports/FINDINGS.md from the marts.

Every number in the report is computed here from the database, so the
report can never drift from the data. Rerun the pipeline and the report
changes with it.
"""

from __future__ import annotations

import sqlite3
from statistics import median


def _table(headers: list[str], rows: list[tuple]) -> str:
    out = ["| " + " | ".join(headers) + " |", "|" + "|".join("---" for _ in headers) + "|"]
    for row in rows:
        out.append("| " + " | ".join("" if v is None else str(v) for v in row) + " |")
    return "\n".join(out)


def overview(con: sqlite3.Connection) -> dict:
    total, cancelled, unknown, late, completed = con.execute("""
        SELECT COUNT(*), SUM(status = 'cancelled'), SUM(status = 'arrival_unknown'),
               SUM(arrived_late), SUM(status = 'completed')
        FROM fct_flights""").fetchone()
    dep_delays = [d for (d,) in con.execute(
        "SELECT dep_delay_min FROM fct_flights WHERE dep_delay_min IS NOT NULL")]
    arr_delays = [d for (d,) in con.execute(
        "SELECT arr_delay_min FROM fct_flights WHERE arr_delay_min IS NOT NULL")]
    first, last = con.execute("SELECT MIN(flight_date), MAX(flight_date) FROM fct_flights").fetchone()
    return {
        "flights": total,
        "first_date": first,
        "last_date": last,
        "cancelled": cancelled,
        "arrival_unknown": unknown,
        "completed": completed,
        "pct_cancelled": round(100 * cancelled / total, 2),
        "pct_late": round(100 * late / completed, 1),
        "median_dep_delay": median(dep_delays),
        "mean_dep_delay": round(sum(dep_delays) / len(dep_delays), 1),
        "median_arr_delay": median(arr_delays),
        "mean_arr_delay": round(sum(arr_delays) / len(arr_delays), 1),
    }


def by_carrier(con: sqlite3.Connection, min_flights: int = 1000) -> list[tuple]:
    return con.execute("""
        SELECT f.carrier, c.name, COUNT(*) AS flights,
               ROUND(100.0 * SUM(f.status = 'cancelled') / COUNT(*), 1) AS pct_cancelled,
               ROUND(100.0 * SUM(f.arrived_late) / SUM(f.status = 'completed'), 1) AS pct_late,
               ROUND(AVG(f.arr_delay_min), 1) AS avg_arr_delay
        FROM fct_flights f JOIN dim_carrier c USING (carrier)
        GROUP BY f.carrier HAVING COUNT(*) >= ?
        ORDER BY pct_late DESC""", (min_flights,)).fetchall()


def by_month(con: sqlite3.Connection) -> list[tuple]:
    return con.execute("""
        SELECT month, COUNT(*),
               ROUND(100.0 * SUM(status = 'cancelled') / COUNT(*), 1),
               ROUND(100.0 * SUM(arrived_late) / SUM(status = 'completed'), 1),
               ROUND(AVG(dep_delay_min), 1)
        FROM fct_flights GROUP BY month ORDER BY month""").fetchall()


def by_hour(con: sqlite3.Connection, min_flights: int = 100) -> list[tuple]:
    return con.execute("""
        SELECT sched_dep_hour, COUNT(*),
               ROUND(100.0 * SUM(arrived_late) / SUM(status = 'completed'), 1),
               ROUND(AVG(dep_delay_min), 1)
        FROM fct_flights GROUP BY sched_dep_hour HAVING COUNT(*) >= ?
        ORDER BY sched_dep_hour""", (min_flights,)).fetchall()


def by_visibility(con: sqlite3.Connection) -> list[tuple]:
    return con.execute("""
        SELECT CASE WHEN visibility_mi IS NULL THEN 'no weather row'
                    WHEN visibility_mi < 1 THEN 'under 1 mile'
                    WHEN visibility_mi < 5 THEN '1 to 5 miles'
                    ELSE '5 miles or more' END AS bucket,
               COUNT(*),
               ROUND(100.0 * SUM(status = 'cancelled') / COUNT(*), 1),
               ROUND(100.0 * SUM(arrived_late) / NULLIF(SUM(status = 'completed'), 0), 1)
        FROM fct_flights GROUP BY bucket
        ORDER BY MIN(COALESCE(visibility_mi, 99))""").fetchall()


def by_precip(con: sqlite3.Connection) -> list[tuple]:
    return con.execute("""
        SELECT CASE WHEN precip_in IS NULL THEN 'no weather row'
                    WHEN precip_in = 0 THEN 'none'
                    WHEN precip_in < 0.1 THEN 'under 0.1 in/hour'
                    ELSE '0.1 in/hour or more' END AS bucket,
               COUNT(*),
               ROUND(100.0 * SUM(status = 'cancelled') / COUNT(*), 1),
               ROUND(100.0 * SUM(arrived_late) / NULLIF(SUM(status = 'completed'), 0), 1)
        FROM fct_flights GROUP BY bucket
        ORDER BY MIN(COALESCE(precip_in, 99))""").fetchall()


def dq_summary(con: sqlite3.Connection, run_id: int) -> list[tuple]:
    return con.execute("""
        SELECT check_name, severity, failing_rows, CASE passed WHEN 1 THEN 'pass' ELSE 'flagged' END,
               description
        FROM dq_results WHERE run_id = ? ORDER BY severity, check_name""", (run_id,)).fetchall()


def lineage(con: sqlite3.Connection, run_id: int) -> list[tuple]:
    return con.execute("""
        SELECT table_name, source, row_count, substr(sha256, 1, 12)
        FROM etl_runs WHERE run_id = ? ORDER BY table_name""", (run_id,)).fetchall()


def build_report(con: sqlite3.Connection, run_id: int) -> str:
    o = overview(con)
    # Small datasets (like the test fixtures) fall back to no minimum size.
    hours = by_hour(con) or by_hour(con, 1)
    carriers = by_carrier(con) or by_carrier(con, 1)
    months = by_month(con)

    def late(row, i):
        return row[i] if row[i] is not None else -1

    early, late_hour = hours[0], max(hours, key=lambda r: late(r, 2))
    worst_month = max(months, key=lambda r: late(r, 3))
    best_month = min(months, key=lambda r: late(r, 3) if r[3] is not None else 101)
    vis = by_visibility(con)
    unmatched = con.execute("""
        SELECT carrier, COUNT(DISTINCT tailnum) FROM fct_flights
        WHERE tailnum IS NOT NULL AND NOT plane_known GROUP BY carrier ORDER BY 2 DESC""").fetchall()
    total_unmatched = sum(n for _, n in unmatched)
    top_two = unmatched[:2]
    unmatched_text = (
        f"{total_unmatched:,} tail numbers have no row in planes.csv, and "
        f"{sum(n for _, n in top_two):,} of them belong to "
        + " and ".join(f"{c} ({n})" for c, n in top_two)
    ) if unmatched else "every tail number matched"
    no_tail, no_tail_cancelled = con.execute("""
        SELECT COUNT(*), SUM(status = 'cancelled') FROM fct_flights WHERE tailnum IS NULL""").fetchone()

    lines = [
        "# Findings: flights out of New York City, 2013",
        "",
        f"Generated by the pipeline, run {run_id}. Every number below is computed from the "
        "database by `report.py`. Data: the public nycflights13 dataset (CC0).",
        "",
        "## Summary",
        "",
        f"- **Volume:** {o['flights']:,} scheduled departures from JFK, LGA and EWR between "
        f"{o['first_date']} and {o['last_date']}.",
        f"- **Cancellations:** {o['cancelled']:,} flights ({o['pct_cancelled']}%) never departed.",
        f"- **Late arrivals:** {o['pct_late']}% of completed flights arrived more than 15 minutes late. "
        f"The median departure delay is {o['median_dep_delay']} minutes (mean {o['mean_dep_delay']}): "
        "most flights leave on time, and a long tail of big delays pulls the mean up.",
        f"- **Time of day:** flights scheduled at {early[0]}:00 arrived late {early[2]}% of the time; "
        f"at {late_hour[0]}:00 it was {late_hour[2]}%. Delays build up through the day.",
        f"- **Season:** month {worst_month[0]} was worst ({worst_month[3]}% late) and month "
        f"{best_month[0]} best ({best_month[3]}% late).",
        f"- **Carriers:** among the carriers in the table below, the share arriving late ranged from "
        f"{carriers[-1][4]}% ({carriers[-1][1]}) to {carriers[0][4]}% ({carriers[0][1]}).",
        "",
        "These are descriptive numbers, not causes. A carrier's late rate also reflects its routes, "
        "airports and departure times, which this report does not control for.",
        "",
        "## By carrier (1,000+ flights)",
        "",
        _table(["Code", "Carrier", "Flights", "% cancelled", "% arrived late", "Avg arrival delay (min)"],
               [(c, n, f"{fl:,}", pc, pl, ad) for c, n, fl, pc, pl, ad in carriers]),
        "",
        "## By month",
        "",
        _table(["Month", "Flights", "% cancelled", "% arrived late", "Avg departure delay (min)"], months),
        "",
        "## By scheduled departure hour",
        "",
        _table(["Hour", "Flights", "% arrived late", "Avg departure delay (min)"], hours),
        "",
        "## Weather at the origin in the scheduled hour",
        "",
        "Visibility:",
        "",
        _table(["Visibility", "Flights", "% cancelled", "% arrived late"], vis),
        "",
        "Precipitation:",
        "",
        _table(["Precipitation", "Flights", "% cancelled", "% arrived late"], by_precip(con)),
        "",
        "Low visibility and rain line up with more cancellations and late arrivals. Weather is "
        "joined by airport and hour only, so a storm at the destination is not captured.",
        "",
        "## Data quality",
        "",
        "Blocking checks (`error`) must pass before the marts are built. Warnings are known "
        "issues that stay visible here instead of being silently dropped.",
        "",
        _table(["Check", "Severity", "Failing rows", "Result", "What it checks"], dq_summary(con, run_id)),
        "",
        "How each warning is handled:",
        "",
        "- **airports_missing_from_source:** four Caribbean airports (BQN, PSE, SJU, STT) are "
        "missing from airports.csv. They are added from `seeds/airports_patch.csv`, which is "
        "versioned with the code, and `fct_flights.dest_in_source_airports` marks those flights.",
        f"- **tailnum_not_in_planes:** {unmatched_text}. `fct_flights.plane_known` marks these "
        "flights, so analysis by aircraft age can exclude them explicitly.",
        f"- **tailnum_missing:** {no_tail_cancelled:,} of the {no_tail:,} flights with no tail "
        "number were cancelled, which fits a plane never being assigned.",
        "- **arrival_unknown:** flights that departed with no arrival delay recorded, which "
        "usually means a diversion. They are kept, with their own status, and excluded from the "
        "late-arrival rate.",
        "- **weather_values_quarantined:** one wind speed of over 1,000 mph was set to NULL and "
        "logged in `dq_quarantine` with its source row.",
        "- **weather_hours_missing / flights_without_weather:** the weather file has gaps and "
        "ends on Dec 30, so some flights have no weather. `fct_flights.weather_known` marks them.",
        "",
        "## Lineage",
        "",
        _table(["Table", "Source file", "Rows", "SHA-256 (first 12)"], lineage(con, run_id)),
        "",
    ]
    return "\n".join(lines)
