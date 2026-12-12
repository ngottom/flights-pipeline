from flights_pipeline.report import build_report, overview


def test_fact_table_joins_weather_and_flags(built):
    con, _ = built
    row = con.execute("""SELECT weather_known, temp_f, plane_known, arrived_late
                         FROM fct_flights WHERE carrier = 'UA' AND flight_number = 1545""").fetchone()
    assert row == (1, 39.02, 1, 0)
    (late,) = con.execute(
        "SELECT arrived_late FROM fct_flights WHERE carrier = 'DL'").fetchone()
    assert late == 1
    (in_source,) = con.execute(
        "SELECT dest_in_source_airports FROM fct_flights WHERE dest = 'BQN'").fetchone()
    assert in_source == 0


def test_daily_mart_adds_up(built):
    con, _ = built
    (total,) = con.execute("SELECT SUM(flights) FROM mart_daily_origin").fetchone()
    (cancelled,) = con.execute("SELECT SUM(cancelled) FROM mart_daily_origin").fetchone()
    assert (total, cancelled) == (5, 1)


def test_overview_numbers(built):
    con, _ = built
    o = overview(con)
    assert o["flights"] == 5 and o["cancelled"] == 1 and o["completed"] == 3
    assert o["pct_late"] == 33.3  # 1 of 3 completed flights more than 15 minutes late


def test_report_renders(built):
    con, result = built
    text = build_report(con, result.run_id)
    assert "# Findings" in text and "flights_unique_key" in text and "| raw_flights |" in text
