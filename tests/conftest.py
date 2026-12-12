"""Small hand-made datasets. Each row exists to exercise one rule."""

from __future__ import annotations

import csv
import gzip
from pathlib import Path

import pytest

from flights_pipeline.load import SEED_SOURCES, SOURCES

ROOT = Path(__file__).resolve().parents[1]

COLUMNS = {s.filename: s.columns for s in (*SOURCES, *SEED_SOURCES)}

# year,month,day,dep_time,sched_dep_time,dep_delay,arr_time,sched_arr_time,arr_delay,
# carrier,flight,tailnum,origin,dest,air_time,distance,hour,minute,time_hour
FLIGHTS = [
    # on time, completed, has weather
    "2013,1,1,517,515,2,830,819,11,UA,1545,N14228,EWR,IAH,227,1400,5,15,2013-01-01T10:00:00Z",
    # cancelled: no departure time, no tail number
    "2013,1,1,NA,1930,NA,NA,2140,NA,AA,100,NA,JFK,MIA,NA,1089,19,30,2013-01-02T00:00:00Z",
    # left at 24:00 (written 2400), to an airport only in the seed patch
    "2013,1,1,2400,2359,1,330,325,5,B6,200,N111B6,JFK,BQN,190,1576,23,59,2013-01-02T04:00:00Z",
    # scheduled 23:50, left 00:20 the next day, arrived late
    "2013,1,1,20,2350,30,230,150,40,DL,300,N222DL,LGA,ATL,110,762,23,50,2013-01-02T04:00:00Z",
    # departed, but no arrival delay or air time (a diversion)
    "2013,1,1,1000,1000,0,1300,1210,NA,UA,400,N14228,EWR,ORD,NA,719,10,0,2013-01-01T15:00:00Z",
]

# origin,year,month,day,hour,temp,dewp,humid,wind_dir,wind_speed,wind_gust,precip,pressure,visib,time_hour
WEATHER = [
    "EWR,2013,1,1,5,39.02,26.06,59.37,270,10.35,NA,0,1012,10,2013-01-01T10:00:00Z",
    "EWR,2013,1,1,5,99,99,99,99,99,NA,0,1012,10,2013-01-01T10:00:00Z",  # duplicate hour
    "JFK,2013,1,1,19,35.6,19.4,50,40,1048.36,NA,0.02,1010,0.5,2013-01-02T00:00:00Z",  # broken sensor
]

AIRPORTS = [
    "EWR,Newark Liberty Intl,40.69,-74.17,18,-5,A,America/New_York",
    "JFK,John F Kennedy Intl,40.64,-73.78,13,-5,A,America/New_York",
    "LGA,La Guardia,40.78,-73.87,22,-5,A,America/New_York",
    "IAH,George Bush Intercontinental,29.98,-95.34,97,-6,A,America/Chicago",
    "MIA,Miami Intl,25.79,-80.29,8,-5,A,America/New_York",
    "ATL,Hartsfield Jackson Atlanta Intl,33.64,-84.43,1026,-5,A,America/New_York",
    "ORD,Chicago Ohare Intl,41.98,-87.90,668,-6,A,America/Chicago",
]

PLANES = ["N14228,1999,Fixed wing multi engine,BOEING,737-824,2,149,NA,Turbo-fan"]

AIRLINES = ["UA,United Air Lines Inc.", "AA,American Airlines Inc.", "B6,JetBlue Airways",
            "DL,Delta Air Lines Inc."]

SEEDS = [
    "BQN,Rafael Hernandez Airport,,,,-4,N,America/Puerto_Rico,test",
    "IAH,Should be ignored because airports.csv has it,,,,-6,A,America/Chicago,test",
]


def write_csv(path: Path, header, rows: list[str]) -> None:
    text = ",".join(header) + "\n" + "".join(r + "\n" for r in rows)
    if path.suffix == ".gz":
        with gzip.open(path, "wt", encoding="utf-8", newline="") as f:
            f.write(text)
    else:
        path.write_text(text, encoding="utf-8")


def make_dataset(base: Path, *, flights=None, weather=None, airports=None, planes=None,
                 airlines=None, seeds=None) -> tuple[Path, Path]:
    data, seed_dir = base / "raw", base / "seeds"
    data.mkdir(parents=True, exist_ok=True)
    seed_dir.mkdir(parents=True, exist_ok=True)
    for name, rows in [("flights.csv.gz", flights or FLIGHTS), ("weather.csv", weather or WEATHER),
                       ("airports.csv", airports or AIRPORTS), ("planes.csv", planes or PLANES),
                       ("airlines.csv", airlines or AIRLINES)]:
        write_csv(data / name, COLUMNS[name], rows)
    write_csv(seed_dir / "airports_patch.csv", COLUMNS["airports_patch.csv"], seeds or SEEDS)
    return data, seed_dir


@pytest.fixture
def dataset(tmp_path):
    return make_dataset(tmp_path / "data")


@pytest.fixture
def con(tmp_path):
    from flights_pipeline.pipeline import connect

    c = connect(tmp_path / "test.db")
    yield c
    c.close()


@pytest.fixture
def built(con, dataset):
    """A database after one successful run on the small dataset."""
    from flights_pipeline import pipeline

    result = pipeline.run(con, *dataset)
    return con, result
