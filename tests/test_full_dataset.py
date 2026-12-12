"""Runs the real pipeline on the full 2013 dataset (about 10 seconds).

These numbers were checked by hand against the raw files. If one changes,
either the data or the cleaning rules changed, and you should know which.
"""

from pathlib import Path

import pytest

from flights_pipeline import pipeline

ROOT = Path(__file__).resolve().parents[1]

pytestmark = pytest.mark.skipif(not (ROOT / "data/raw/flights.csv.gz").exists(),
                                reason="full dataset not present")


@pytest.fixture(scope="module")
def full(tmp_path_factory):
    con = pipeline.connect(tmp_path_factory.mktemp("full") / "w.db")
    result = pipeline.run(con, ROOT / "data/raw", ROOT / "seeds")
    yield con, result
    con.close()


def test_row_counts(full):
    con, result = full
    assert result.row_counts["raw_flights"] == 336_776
    assert dict(con.execute("SELECT status, COUNT(*) FROM fct_flights GROUP BY status")) == {
        "completed": 327_346, "cancelled": 8_255, "arrival_unknown": 1_175}


def test_known_issues_are_found(full):
    con, result = full
    found = {c.check.name: c.failing_rows for c in result.checks}
    assert found["airports_missing_from_source"] == 4
    assert found["tailnum_not_in_planes"] == 721
    assert found["weather_values_quarantined"] == 1
    assert found["weather_hours_missing"] == 75
    assert all(c.passed for c in result.checks if c.check.severity == "error")
