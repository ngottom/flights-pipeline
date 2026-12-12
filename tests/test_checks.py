import pytest

from flights_pipeline import pipeline

from .conftest import FLIGHTS, make_dataset


def results(con, run_id):
    return {name: (sev, n, ok) for name, sev, n, ok in con.execute(
        "SELECT check_name, severity, failing_rows, passed FROM dq_results WHERE run_id = ?",
        (run_id,))}


def test_clean_data_passes_every_blocking_check(built):
    con, result = built
    assert result.marts_built
    errors = {k: v for k, v in results(con, result.run_id).items() if v[0] == "error"}
    assert errors and all(ok for _, _, ok in errors.values())


def test_warnings_count_the_planted_issues(built):
    con, result = built
    r = results(con, result.run_id)
    assert r["airports_missing_from_source"][1] == 1  # BQN
    assert r["tailnum_missing"][1] == 1
    assert r["tailnum_not_in_planes"][1] == 2  # N111B6, N222DL
    assert r["arrival_unknown"][1] == 1
    assert r["weather_values_quarantined"][1] == 1
    assert r["flights_without_weather"][1] == 3


@pytest.mark.parametrize("bad_row, check", [
    (FLIGHTS[0], "flights_unique_key"),  # the same flight twice
    (FLIGHTS[0].replace(",UA,", ",ZZ,"), "flights_known_carrier"),
    (FLIGHTS[0].replace(",IAH,", ",XXX,"), "flights_known_destination"),
    (FLIGHTS[0].replace("517,515,2", "517,515,9"), "flights_delay_matches_times"),
    (FLIGHTS[0].replace("517,515", "575,515").replace(",UA,1545,", ",UA,9,"),
     "flights_valid_clock_times"),
    (FLIGHTS[0].replace(",EWR,IAH,", ",BOS,IAH,"), "flights_origin_is_nyc"),
])
def test_bad_row_stops_the_pipeline(con, tmp_path, bad_row, check):
    data = make_dataset(tmp_path / "bad", flights=[*FLIGHTS, bad_row])
    with pytest.raises(pipeline.QualityGateFailed) as exc:
        pipeline.run(con, *data)
    assert check in {f.check.name for f in exc.value.failures}


def test_failed_run_leaves_last_good_marts_in_place(con, tmp_path):
    good = make_dataset(tmp_path / "good")
    pipeline.run(con, *good)
    bad = make_dataset(tmp_path / "bad", flights=[*FLIGHTS, FLIGHTS[0]])
    with pytest.raises(pipeline.QualityGateFailed):
        pipeline.run(con, *bad)
    (n,) = con.execute("SELECT COUNT(*) FROM fct_flights").fetchone()
    assert n == len(FLIGHTS)  # analysts still see the last good data
    # and the failed run is on record
    assert con.execute("SELECT MAX(run_id), SUM(NOT passed) FROM dq_results WHERE run_id = 2 "
                       "AND severity = 'error'").fetchone() == (2, 1)
