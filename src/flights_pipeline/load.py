"""Raw layer: copy each source file into SQLite exactly as it is.

Every value is stored as TEXT, including the literal string 'NA'. Nothing is
cleaned here, so the raw tables are a faithful copy you can always go back to
when a later step looks wrong. Each load is recorded in `etl_runs` with the
file's SHA-256, so you can tell which version of the data produced a result.
"""

from __future__ import annotations

import csv
import gzip
import hashlib
import io
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path


class SchemaError(ValueError):
    """The file's columns are not the ones the pipeline was written for."""


@dataclass(frozen=True)
class Source:
    table: str      # raw table name
    filename: str   # file inside the data directory
    columns: tuple[str, ...]  # the expected header, in order


SOURCES = (
    Source("raw_flights", "flights.csv.gz", (
        "year", "month", "day", "dep_time", "sched_dep_time", "dep_delay", "arr_time",
        "sched_arr_time", "arr_delay", "carrier", "flight", "tailnum", "origin", "dest",
        "air_time", "distance", "hour", "minute", "time_hour",
    )),
    Source("raw_weather", "weather.csv", (
        "origin", "year", "month", "day", "hour", "temp", "dewp", "humid", "wind_dir",
        "wind_speed", "wind_gust", "precip", "pressure", "visib", "time_hour",
    )),
    Source("raw_airports", "airports.csv", ("faa", "name", "lat", "lon", "alt", "tz", "dst", "tzone")),
    Source("raw_planes", "planes.csv", (
        "tailnum", "year", "type", "manufacturer", "model", "engines", "seats", "speed", "engine",
    )),
    Source("raw_airlines", "airlines.csv", ("carrier", "name")),
)

SEED_SOURCES = (
    Source("seed_airports_patch", "airports_patch.csv",
           ("faa", "name", "lat", "lon", "alt", "tz", "dst", "tzone", "note")),
)

ETL_RUNS_DDL = """
CREATE TABLE IF NOT EXISTS etl_runs (
    run_id     INTEGER NOT NULL,
    table_name TEXT    NOT NULL,
    source     TEXT    NOT NULL,
    sha256     TEXT    NOT NULL,
    row_count  INTEGER NOT NULL,
    loaded_at  TEXT    NOT NULL
)"""


def _open_text(path: Path) -> io.TextIOBase:
    if path.suffix == ".gz":
        return io.TextIOWrapper(gzip.open(path, "rb"), encoding="utf-8", newline="")
    return open(path, encoding="utf-8", newline="")


def sha256_of(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def load_source(con: sqlite3.Connection, source: Source, directory: Path, run_id: int) -> int:
    """Replace one raw table with the file's contents. Returns the row count."""
    path = directory / source.filename
    with _open_text(path) as f:
        reader = csv.reader(f)
        header = tuple(next(reader))
        if header != source.columns:
            missing = set(source.columns) - set(header)
            extra = set(header) - set(source.columns)
            raise SchemaError(
                f"{source.filename}: header does not match. missing={sorted(missing)} "
                f"extra={sorted(extra)} (order matters too)"
            )
        cols = ", ".join(f'"{c}" TEXT' for c in source.columns)
        placeholders = ", ".join("?" for _ in source.columns)
        # Full refresh inside one transaction: a failed load leaves the old
        # table untouched, and re-running never duplicates rows. The explicit
        # BEGIN matters: Python's sqlite3 does not open a transaction before
        # DDL on its own, so without it the DROP would commit immediately.
        con.execute("BEGIN")
        try:
            con.execute(f"DROP TABLE IF EXISTS {source.table}")
            con.execute(f"CREATE TABLE {source.table} (_row INTEGER, {cols})")
            rows = 0
            batch = []
            for row in reader:
                if len(row) != len(source.columns):
                    raise SchemaError(f"{source.filename}: line {rows + 2} has {len(row)} fields")
                rows += 1
                batch.append((rows, *row))
                if len(batch) == 10_000:
                    con.executemany(f"INSERT INTO {source.table} VALUES (?, {placeholders})", batch)
                    batch.clear()
            if batch:
                con.executemany(f"INSERT INTO {source.table} VALUES (?, {placeholders})", batch)
            con.execute(ETL_RUNS_DDL)
            con.execute(
                "INSERT INTO etl_runs VALUES (?, ?, ?, ?, ?, ?)",
                (run_id, source.table, source.filename, sha256_of(path), rows,
                 datetime.now(timezone.utc).isoformat(timespec="seconds")),
            )
        except BaseException:
            con.rollback()
            raise
        con.commit()
    return rows


def next_run_id(con: sqlite3.Connection) -> int:
    con.execute(ETL_RUNS_DDL)
    (last,) = con.execute("SELECT COALESCE(MAX(run_id), 0) FROM etl_runs").fetchone()
    return last + 1


def load_all(con: sqlite3.Connection, data_dir: Path, seeds_dir: Path, run_id: int) -> dict[str, int]:
    counts = {}
    for source in SOURCES:
        counts[source.table] = load_source(con, source, data_dir, run_id)
    for source in SEED_SOURCES:
        counts[source.table] = load_source(con, source, seeds_dir, run_id)
    return counts
