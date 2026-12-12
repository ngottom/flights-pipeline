# How it works

This is the walkthrough to read before talking about the project. It explains
what each part does, why it is built that way, and what I would change at a
larger scale. Every number here came from running the code on the full
dataset (4-core 2.1 GHz Xeon VM, Python 3.13, SQLite 3.45).

## The problem

Raw operational data is never clean. In this dataset alone: four destination
airports are missing from the airports table, 721 tail numbers have no plane
record, one weather row says the wind blew at 1,048 mph, departure times are
written as `517` for 05:17 and `2400` for midnight, and the weather file has
75 missing hours. A pipeline's job is to turn that into tables people can
trust, and to say clearly what it could not fix.

## The layers

**1. Raw (`load.py`).** Each file is copied into a `raw_*` table with every
value stored as text, `NA` included. Nothing is cleaned here. That way, when
a number in the report looks wrong, you can always compare it with exactly
what the source said. Each load writes a row to `etl_runs` with the run id,
row count and the file's SHA-256, so you can tell which version of the data
produced a result.

The loader checks the header against the expected columns, in order. If the
upstream system renames `wind_speed` to `wind_mph`, the load fails loudly
instead of filling a column with the wrong values. A row with the wrong
number of fields fails the same way.

Each table is replaced inside one transaction, so a failed load leaves the
previous table in place and a rerun never duplicates rows.

**2. Staging (`sql/01_staging.sql`).** Typed tables with the cleaning rules:

- `NA` becomes NULL.
- `HHMM` times get a minutes-after-midnight column; `2400` becomes minute
  1440, so it sorts after 23:59 instead of before 00:01.
- The actual departure timestamp is the scheduled timestamp plus the delay,
  not the `dep_time` digits. A flight scheduled at 23:50 that left at 00:20
  then lands on the next day correctly, which the raw digits alone get wrong.
- Each flight gets a status: `cancelled` (never departed), `arrival_unknown`
  (departed, but no arrival delay or air time, which usually means a
  diversion) or `completed`. Late-arrival rates use completed flights only.
- Physically impossible values are set to NULL and written to `dq_quarantine`
  with the source row, the column, the original value and the reason. I chose
  200 mph as the wind cut-off: far above anything measured in New York, and
  the next highest value in the file is about 42 mph, so nothing real is
  lost.
- Duplicate weather hours are removed, keeping the first row of the file.
- Four airports (BQN, PSE, SJU, STT, all in the Caribbean) are added from
  `seeds/airports_patch.csv`, only where the source has no row for them. The
  patch is versioned with the code, and each airport row says where it came
  from.

**3. Checks (`checks.py`).** 19 checks. Each is one SQL query that returns
the rows breaking a rule, so the query you read is exactly what runs, and the
first five failing rows are saved as a sample to make debugging fast. Results
go into `dq_results` with the run id, so you can see when an issue first
appeared.

Each check has a severity:

- `error` (10 checks): the data can't be trusted, for example a duplicate
  flight key, an unknown carrier, a delay that doesn't match the clock times,
  or a destination with no airport. Any failure stops the run before the
  marts are built.
- `warn` (9 checks): known issues that analysts need to know about, such as
  unmatched tail numbers or missing weather hours. The run continues, the
  affected rows are marked with a flag column, and the report lists them.

The key design point is what happens on failure: the marts are not touched,
so analysts keep querying the last good data while someone fixes the input.
A test checks exactly that.

**4. Marts (`sql/02_marts.sql`).** `fct_flights` has one row per flight with
the origin's weather for the scheduled hour joined in, and flag columns
(`weather_known`, `plane_known`, `dest_in_source_airports`) so an analysis
can include or exclude the problem rows on purpose. There are `dim_airport`,
`dim_carrier` and `dim_plane` tables and a `mart_daily_origin` summary.

Weather is joined on the scheduled hour in UTC (`time_hour` in both files),
not on local date and hour. That avoids being off by an hour around the
daylight saving changes.

**5. Report (`report.py`).** `reports/FINDINGS.md` is generated from the
marts, so rerunning the pipeline updates every number. It states plainly that
the comparisons are descriptive: a carrier's late rate also reflects its
routes, airports and times of day, which the report does not control for.

## What the data showed

From the generated report: 2.45% of flights were cancelled and 23.7% of
completed flights arrived more than 15 minutes late. The median departure
delay was -2 minutes (most flights leave a little early) but the mean was
12.6, pulled up by a long tail. Flights scheduled at 05:00 arrived late 9.9%
of the time; at 21:00 it was 36.6%, because delays pile up through the day.
In hours with precipitation of 0.1 inch or more, 54.4% of flights arrived
late, against 22.1% in dry hours.

## Two things the tests and timing caught

**A real transaction bug.** The loader originally wrapped the refresh in
`with con:` and its comment promised that a failed load leaves the old table
in place. A test that loads a broken file and then counts the old rows
failed: the table was gone. Python's `sqlite3` module doesn't open a
transaction before DDL like `DROP TABLE`, so the drop was committed at once.
The fix is an explicit `BEGIN`, with rollback on any error. SQL files run the
same way, wrapped in `BEGIN ... COMMIT`, so staging and marts apply fully or
not at all.

**Indexes.** The first full run took about 56 seconds, almost all of it in
two checks that join flights to weather by airport and hour without an index.
Adding indexes on those join keys in staging brought a full run down to about
6 seconds. The unique index on `(origin, hour_utc)` in `stg_weather` also
enforces the one-row-per-hour rule at the database level.

## Trade-offs and limits

- **Full refresh, not incremental.** Every run reloads everything. That is
  simple and correct for a year of data. With daily files I would load each
  day into its own partition and only rebuild the affected days.
- **Loads are atomic per table, not per run.** If the third file fails, the
  first two raw tables are already replaced. The marts are still safe
  because nothing downstream runs.
- **The checks live in Python.** In a team I would move them into a tool like
  dbt tests or Great Expectations, schedule the run with something like
  Airflow, and send failures to an alert channel instead of the terminal.
- **SQLite.** Fine for 337,000 rows and zero setup. For hundreds of millions
  of rows I would use a columnar engine (DuckDB locally, or a warehouse) with
  Parquet files.
- **Arrival times aren't timestamped.** Arrival clock times are local to the
  destination, so building an arrival timestamp needs the destination's time
  zone. I left that out; the report only uses the arrival delay.

## Questions to be ready for

- Why keep a raw layer of text instead of parsing on the way in?
- Why does a failed check leave the old marts in place, and what are the
  risks of that (stale data that looks fresh)? How would you signal it?
- How would you make the load incremental? What is the key for an upsert of
  a flight?
- How did you choose the 200 mph threshold, and how would you choose one for
  a column you know less about?
- Why join weather on the UTC hour?
- The late rate by carrier: what else would you control for before calling
  one airline worse?
