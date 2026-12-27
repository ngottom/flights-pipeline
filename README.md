# flights-pipeline

A batch data pipeline in Python and SQL. It loads a year of flights out of
New York City (336,776 flights, plus weather, airports, planes and airlines),
cleans the data, runs 19 data-quality checks, builds analysis tables and
writes a summary report from them. It uses only the Python standard library
and SQLite.

```
raw CSV -> raw_* tables -> stg_* tables -> quality checks -> fct_/dim_/mart_ tables -> FINDINGS.md
```

A failing blocking check stops the run before the analysis tables are rebuilt.

## Run it

Requires Python 3.11+.

```bash
python -m venv .venv && source .venv/bin/activate    # Windows: .venv\Scripts\activate
pip install -e ".[dev]"
flights-pipeline run          # writes warehouse.db and reports/FINDINGS.md
flights-pipeline checks       # data-quality results of the latest run
pytest
```

To query the database directly:

```bash
python - <<'PY'
import sqlite3
con = sqlite3.connect("warehouse.db")
print(con.execute("""
    SELECT origin, ROUND(AVG(arrived_late) * 100, 1) AS pct_late
    FROM fct_flights WHERE status = 'completed' GROUP BY origin""").fetchall())
PY
```

## Data

The data is the public [nycflights13](https://github.com/tidyverse/nycflights13)
dataset (CC0 license): every flight that left JFK, LaGuardia or Newark in
2013, with hourly weather and reference tables. The raw files are in
`data/raw/`, with `flights.csv` gzipped.

## Layout

| Path | What it does |
|---|---|
| `src/flights_pipeline/load.py` | Copies each file into a `raw_*` table, all values as text, and records its SHA-256 in `etl_runs`. Rejects files whose columns changed. |
| `src/flights_pipeline/sql/01_staging.sql` | Builds typed `stg_*` tables: `NA` to NULL, clock times to minutes, timestamps, flight status, impossible values to `dq_quarantine`. |
| `src/flights_pipeline/checks.py` | The 19 data-quality checks. Each is one SQL query returning the rows that break a rule. |
| `src/flights_pipeline/sql/02_marts.sql` | Builds `fct_flights` (with origin weather joined in), `dim_*` tables and a daily summary. |
| `src/flights_pipeline/pipeline.py` | Runs the layers in order and stops before the marts if a blocking check fails. |
| `src/flights_pipeline/report.py` | Writes `reports/FINDINGS.md` from the marts. |
| `src/flights_pipeline/cli.py` | The `flights-pipeline` command. |
| `seeds/airports_patch.csv` | Four airports missing from the source, added by hand and versioned with the code. |
| `tests/` | Small hand-made datasets with planted problems, plus one test on the full dataset. |
| `HOW_IT_WORKS.md` | The design, the decisions and the trade-offs, in more detail. |

## Testing the quality gate

Add a duplicate flight to a copy of the raw data and run against it:

```bash
mkdir -p /tmp/bad && cp data/raw/* /tmp/bad/
python -c "import gzip; p='/tmp/bad/flights.csv.gz'; l=gzip.open(p,'rt').read().splitlines(); gzip.open(p,'wt').write('\n'.join(l + [l[1]]) + '\n')"
flights-pipeline run --data /tmp/bad
```

The run stops on `flights_unique_key` with exit code 2, and the tables from
the last good run are left in place.
