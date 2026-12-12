def flight(con, carrier, number):
    con.row_factory = None
    cols = [d[1] for d in con.execute("PRAGMA table_info(stg_flights)")]
    row = con.execute("SELECT * FROM stg_flights WHERE carrier = ? AND flight_number = ?",
                      (carrier, number)).fetchone()
    return dict(zip(cols, row))


def test_na_becomes_null(built):
    con, _ = built
    f = flight(con, "AA", 100)
    assert f["dep_hhmm"] is None and f["tailnum"] is None and f["dep_delay_min"] is None


def test_status_is_classified(built):
    con, _ = built
    assert flight(con, "UA", 1545)["status"] == "completed"
    assert flight(con, "AA", 100)["status"] == "cancelled"
    assert flight(con, "UA", 400)["status"] == "arrival_unknown"


def test_2400_means_end_of_day(built):
    con, _ = built
    f = flight(con, "B6", 200)
    assert f["dep_minute"] == 1440
    assert f["sched_dep_local"] == "2013-01-01 23:59:00"
    assert f["actual_dep_local"] == "2013-01-02 00:00:00"


def test_delay_past_midnight_moves_to_next_day(built):
    con, _ = built
    f = flight(con, "DL", 300)
    assert f["sched_dep_local"] == "2013-01-01 23:50:00"
    assert f["actual_dep_local"] == "2013-01-02 00:20:00"


def test_impossible_wind_is_quarantined_and_nulled(built):
    con, result = built
    (speed,) = con.execute("SELECT wind_speed_mph FROM stg_weather WHERE origin = 'JFK'").fetchone()
    assert speed is None
    q = con.execute("SELECT run_id, column_name, bad_value FROM dq_quarantine").fetchall()
    assert q == [(result.run_id, "wind_speed", "1048.36")]


def test_duplicate_weather_hour_keeps_first_row(built):
    con, _ = built
    rows = con.execute("SELECT temp_f FROM stg_weather WHERE origin = 'EWR'").fetchall()
    assert rows == [(39.02,)]


def test_seed_patch_fills_only_missing_airports(built):
    con, _ = built
    rows = dict(con.execute("SELECT faa, source FROM stg_airports WHERE faa IN ('BQN', 'IAH')"))
    assert rows == {"BQN": "seeds/airports_patch.csv", "IAH": "airports.csv"}


def test_quarantine_is_not_duplicated_on_rerun(con, dataset):
    from flights_pipeline import pipeline

    pipeline.run(con, *dataset)
    pipeline.run(con, *dataset)
    assert con.execute("SELECT run_id, COUNT(*) FROM dq_quarantine GROUP BY run_id").fetchall() == [
        (1, 1), (2, 1)]
