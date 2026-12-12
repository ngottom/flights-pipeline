"""Command line: `flights-pipeline run` builds everything and writes the report."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from . import pipeline
from .report import build_report



def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="flights-pipeline", description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    run = sub.add_parser("run", help="load, clean, check, build marts and write the report")
    run.add_argument("--db", default="warehouse.db", help="SQLite file (default: warehouse.db)")
    run.add_argument("--data", default="data/raw", help="folder with the raw files")
    run.add_argument("--seeds", default="seeds", help="folder with hand-maintained seed files")
    run.add_argument("--report", default="reports/FINDINGS.md", help="where to write the report")
    checks = sub.add_parser("checks", help="show the data-quality results of the latest run")
    checks.add_argument("--db", default="warehouse.db")
    args = parser.parse_args(argv)

    con = pipeline.connect(args.db)
    if args.command == "checks":
        return _show_checks(con)

    try:
        result = pipeline.run(con, Path(args.data), Path(args.seeds))
    except pipeline.QualityGateFailed as exc:
        print(f"STOPPED: {exc}", file=sys.stderr)
        for f in exc.failures:
            print(f"  {f.check.name}: {f.check.description} Sample: {f.sample}", file=sys.stderr)
        print("The marts were not rebuilt. Fix the data or the check, then run again.", file=sys.stderr)
        return 2

    for table, rows in result.row_counts.items():
        print(f"loaded {table:22s} {rows:>8,} rows")
    flagged = [c for c in result.checks if not c.passed]
    print(f"checks: {len(result.checks) - len(flagged)} passed, {len(flagged)} warnings")
    for c in flagged:
        print(f"  warn {c.check.name}: {c.failing_rows:,}")
    report_path = Path(args.report)
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(build_report(con, result.run_id), encoding="utf-8")
    print(f"run {result.run_id} done; report written to {report_path}")
    return 0


def _show_checks(con) -> int:
    rows = con.execute("""
        SELECT check_name, severity, failing_rows, passed FROM dq_results
        WHERE run_id = (SELECT MAX(run_id) FROM dq_results) ORDER BY severity, check_name""").fetchall()
    if not rows:
        print("no runs yet; use `flights-pipeline run` first")
        return 1
    for name, sev, n, ok in rows:
        print(f"{'ok  ' if ok else sev:5s} {name:32s} {n:>8,}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
