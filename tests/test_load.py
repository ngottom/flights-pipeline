import pytest

from flights_pipeline.load import SOURCES, SchemaError, load_all, load_source, next_run_id

from .conftest import COLUMNS, FLIGHTS, make_dataset, write_csv


def test_raw_tables_keep_values_as_text(con, dataset):
    counts = load_all(con, *dataset, run_id=1)
    assert counts["raw_flights"] == len(FLIGHTS)
    # 'NA' is kept as written: cleaning is staging's job
    (dep,) = con.execute("SELECT dep_time FROM raw_flights WHERE _row = 2").fetchone()
    assert dep == "NA"


def test_reload_replaces_instead_of_appending(con, dataset):
    load_all(con, *dataset, run_id=1)
    load_all(con, *dataset, run_id=2)
    (n,) = con.execute("SELECT COUNT(*) FROM raw_flights").fetchone()
    assert n == len(FLIGHTS)
    assert next_run_id(con) == 3


def test_each_load_is_recorded_with_a_checksum(con, dataset):
    load_all(con, *dataset, run_id=1)
    rows = con.execute("SELECT table_name, row_count, length(sha256) FROM etl_runs").fetchall()
    assert ("raw_flights", len(FLIGHTS), 64) in rows


def test_renamed_column_is_rejected(con, tmp_path):
    data, _ = make_dataset(tmp_path / "d")
    header = list(COLUMNS["weather.csv"])
    header[header.index("wind_speed")] = "wind_mph"  # an upstream rename
    write_csv(data / "weather.csv", header, [])
    weather = next(s for s in SOURCES if s.table == "raw_weather")
    with pytest.raises(SchemaError, match="wind_speed"):
        load_source(con, weather, data, run_id=1)


def test_short_row_is_rejected_and_old_table_survives(con, tmp_path):
    data, seeds = make_dataset(tmp_path / "d")
    load_all(con, data, seeds, run_id=1)
    write_csv(data / "airlines.csv", COLUMNS["airlines.csv"], ["UA,United", "BROKEN"])
    airlines = next(s for s in SOURCES if s.table == "raw_airlines")
    with pytest.raises(SchemaError, match="line 3"):
        load_source(con, airlines, data, run_id=2)
    # the failed load rolled back, so yesterday's table is still there
    (n,) = con.execute("SELECT COUNT(*) FROM raw_airlines").fetchone()
    assert n == 4
