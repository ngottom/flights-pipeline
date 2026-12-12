"""Runs the layers in order: raw load, staging, checks, marts."""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass, field
from importlib import resources
from pathlib import Path

from .checks import CheckResult, blocking_failures, run_checks
from .load import load_all, next_run_id


class QualityGateFailed(RuntimeError):
    def __init__(self, failures: list[CheckResult]):
        self.failures = failures
        names = ", ".join(f"{f.check.name} ({f.failing_rows} rows)" for f in failures)
        super().__init__(f"blocking data-quality checks failed: {names}")


@dataclass
class RunResult:
    run_id: int
    row_counts: dict[str, int]
    checks: list[CheckResult] = field(default_factory=list)
    marts_built: bool = False


def run_sql_file(con: sqlite3.Connection, name: str) -> None:
    """Run one SQL file as a single transaction: it applies fully or not at all."""
    sql = resources.files("flights_pipeline").joinpath("sql", name).read_text(encoding="utf-8")
    try:
        con.executescript(f"BEGIN;\n{sql}\nCOMMIT;")
    except BaseException:
        if con.in_transaction:
            con.rollback()
        raise


def connect(db_path: Path | str) -> sqlite3.Connection:
    con = sqlite3.connect(db_path)
    con.execute("PRAGMA journal_mode = WAL")
    return con


def run(con: sqlite3.Connection, data_dir: Path, seeds_dir: Path) -> RunResult:
    run_id = next_run_id(con)
    counts = load_all(con, data_dir, seeds_dir, run_id)
    with con:
        con.execute("DROP TABLE IF EXISTS _run")
        con.execute("CREATE TABLE _run (run_id INTEGER)")
        con.execute("INSERT INTO _run VALUES (?)", (run_id,))
    run_sql_file(con, "01_staging.sql")
    result = RunResult(run_id, counts)
    result.checks = run_checks(con, run_id)
    failures = blocking_failures(result.checks)
    if failures:
        raise QualityGateFailed(failures)
    run_sql_file(con, "02_marts.sql")
    result.marts_built = True
    return result
