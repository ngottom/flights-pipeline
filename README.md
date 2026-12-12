# flights-pipeline

A small batch data pipeline in Python and SQL. It loads a year of flights out
of New York City (336,776 flights, plus weather, airports, planes and
airlines), cleans them, runs 19 data-quality checks, builds analysis tables
and writes a findings report in which every number is computed from the data.

It uses only the Python standard library and SQLite, so it runs anywhere
Python 3.11+ does.

```
raw files ──► raw_* tables ──► stg_* tables ──► quality checks ──► fct_/dim_/mart_ tables ──► FINDINGS.md
  (CSV)       exact copies      typed, cleaned      gate: errors stop     what analysts query     report
              + checksums       bad values logged   the run here
```

## Run it

```bash
python -m venv .venv && source .venv/bin/activate    # Windows: .venv\Scripts\activate
pip install -e ".[dev]"
flights-pipeline run          # about 10 seconds; writes warehouse.db and reports/FINDINGS.md
flights-pipeline checks       # the data-quality results of the latest run
pytest                        # 30 tests, about 10 seconds
```

Then open `reports/FINDINGS.md`, or query the database:

```bash
python - <<'PY'
import sqlite3
con = sqlite3.connect("warehouse.db")
print(con.execute("""
    SELECT origin, ROUND(AVG(arrived_late) * 100, 1) AS pct_late
    FROM fct_flights WHERE status = 'completed' GROUP BY origin""").fetchall())
PY
```

## What's in the data

The data is the public [nycflights13](https://github.com/tidyverse/nycflights13)
dataset (CC0 license): every flight that left JFK, LaGuardia or Newark in
2013, from the US Bureau of Transportation Statistics, with hourly weather
and reference tables. The raw files are in `data/raw/` unchanged, except that
`flights.csv` is gzipped to keep the repo small.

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

## Things to try

- Break the data and watch the gate. Copy the raw files, add one duplicate
  flight, and run against the copy:

  ```bash
  mkdir -p /tmp/bad && cp data/raw/* /tmp/bad/
  python -c "import gzip; p='/tmp/bad/flights.csv.gz'; l=gzip.open(p,'rt').read().splitlines(); gzip.open(p,'wt').write('\n'.join(l + [l[1]]) + '\n')"
  flights-pipeline run --data /tmp/bad
  ```

  The run stops on `flights_unique_key` and exits with code 2, and the marts
  from the last good run are still there to query.
- Add a check, for example "arrival delay matches arrival minus scheduled
  arrival", and see how many flights fail it and why.
- Add a mart: on-time rate per route, or per aircraft age group using
  `dim_plane.year_built`.
