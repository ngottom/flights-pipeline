from flights_pipeline.cli import main

from .conftest import FLIGHTS, make_dataset


def test_run_writes_report(tmp_path, dataset, capsys):
    data, seeds = dataset
    report = tmp_path / "out" / "FINDINGS.md"
    code = main(["run", "--db", str(tmp_path / "w.db"), "--data", str(data), "--seeds", str(seeds),
                 "--report", str(report)])
    assert code == 0 and report.exists()
    assert main(["checks", "--db", str(tmp_path / "w.db")]) == 0
    assert "flights_unique_key" in capsys.readouterr().out


def test_gate_failure_exits_2(tmp_path, capsys):
    data, seeds = make_dataset(tmp_path / "bad", flights=[*FLIGHTS, FLIGHTS[0]])
    code = main(["run", "--db", str(tmp_path / "w.db"), "--data", str(data), "--seeds", str(seeds),
                 "--report", str(tmp_path / "r.md")])
    assert code == 2
    assert "flights_unique_key" in capsys.readouterr().err
    assert not (tmp_path / "r.md").exists()
