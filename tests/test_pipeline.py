"""
Offline tests (no internet, no API key). The API is faked.
Run:  python -m pytest tests -q
"""

import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd
import pytest
import requests

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

import config  # noqa: E402
import extract  # noqa: E402
import load  # noqa: E402
import transform  # noqa: E402
import validate  # noqa: E402


class FakeResponse:
    def __init__(self, status=200, rows=None):
        self.status_code = status
        self._rows = rows or []

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.exceptions.HTTPError(response=self)

    def json(self):
        return {"list": self._rows}


def make_rows(start, hours, pm25=40.0):
    return [
        {"dt": start + h * 3600, "main": {"aqi": 3},
         "components": {"co": 400.0, "no2": 20.0, "o3": 50.0, "so2": 5.0,
                        "pm2_5": pm25 + h % 5, "pm10": 80.0, "nh3": 1.0, "no": 0.1}}
        for h in range(hours)
    ]


@pytest.fixture(autouse=True)
def fast(monkeypatch):
    monkeypatch.setattr(time, "sleep", lambda s: None)
    monkeypatch.setattr(extract, "get_api_key", lambda: "KEY")


# ---------------------------------------------------------------- extract
def test_429_is_retried(monkeypatch):
    calls = []

    def fake_get(url, params, timeout):
        calls.append(1)
        return FakeResponse(429) if len(calls) == 1 else FakeResponse(200, [{"dt": 1}])

    monkeypatch.setattr(extract.requests, "get", fake_get)
    assert extract.api_get("", {}) == [{"dt": 1}]
    assert len(calls) == 2


def test_500_fails_after_all_attempts(monkeypatch):
    calls = []
    monkeypatch.setattr(extract.requests, "get",
                        lambda *a, **k: calls.append(1) or FakeResponse(500))
    with pytest.raises(RuntimeError, match="3 attempts"):
        extract.api_get("", {})
    assert len(calls) == config.MAX_RETRIES


def test_401_stops_at_once(monkeypatch):
    calls = []
    monkeypatch.setattr(extract.requests, "get",
                        lambda *a, **k: calls.append(1) or FakeResponse(401))
    with pytest.raises(extract.ApiKeyError):
        extract.api_get("", {})
    assert len(calls) == 1


def test_404_is_not_retried(monkeypatch):
    calls = []
    monkeypatch.setattr(extract.requests, "get",
                        lambda *a, **k: calls.append(1) or FakeResponse(404))
    with pytest.raises(RuntimeError, match="no retry"):
        extract.api_get("", {})
    assert len(calls) == 1


# -------------------------------------------------------------- transform
def fake_city(city="Lahore", hours=72, extra=None):
    start = int(pd.Timestamp("2026-12-01", tz="UTC").timestamp())
    history = make_rows(start, hours) + (extra or [])
    forecast = make_rows(start + (hours - 6) * 3600, 30)  # overlaps the last 6 hours
    current = make_rows(start + (hours - 1) * 3600, 1)
    return extract.CityData(city, datetime(2026, 12, 4, tzinfo=timezone.utc),
                            current, history, forecast)


def test_aqi_maths():
    assert transform.sub_index(9.0, transform.PM25_BREAKPOINTS) == 50
    assert transform.sub_index(35.4, transform.PM25_BREAKPOINTS) == 100
    assert transform.sub_index(51.6, transform.PM25_BREAKPOINTS) == 141
    assert transform.sub_index(154, transform.PM10_BREAKPOINTS) == 100
    assert pd.isna(transform.sub_index(float("nan"), transform.PM25_BREAKPOINTS))


def test_transform_cleans_and_counts():
    start = int(pd.Timestamp("2026-12-01", tz="UTC").timestamp())
    bad = make_rows(start + 10 * 3600, 1)       # the same hour again -> duplicate
    bad[0]["components"]["pm2_5"] = -9.0         # negative -> missing
    hourly, current, report = transform.transform_all([fake_city(extra=bad)])
    r = report.iloc[0]
    assert r["rows_in"] == 72 + 1 + 30
    assert r["negative_to_missing"] == 1
    assert r["duplicates_dropped"] == 6 + 1
    assert r["rows_out"] == len(hourly) == 96  # hours 0..95
    assert not hourly.duplicated(["city", "time"]).any()
    assert len(current) == 1


# --------------------------------------------------------------- validate
def test_bad_rows_are_rejected_not_crashing(tmp_path, monkeypatch):
    monkeypatch.setattr(validate, "REJECTED_CSV", tmp_path / "rejected.csv")
    hourly, current, _ = transform.transform_all([fake_city()])
    hourly.loc[0, "pm2_5"] = -1.0
    hourly.loc[1, "city"] = "Atlantis"
    valid, bad = validate.validate_rows(hourly, "hourly")
    assert len(valid) == len(hourly) - 2
    assert set(bad["broken_field"]) == {"pm2_5", "city"}
    assert "greater_than_equal" in set(bad["broken_constraint"])


def test_too_many_bad_rows_stop_the_pipeline():
    hourly, _, _ = transform.transform_all([fake_city()])
    hourly["pm2_5"] = -1.0
    with pytest.raises(ValueError):
        validate.validate_rows(hourly, "hourly")


# ------------------------------------------------------------------- load
def test_rerun_adds_no_duplicates(tmp_path, monkeypatch):
    monkeypatch.setattr(load, "HOURLY_CSV", tmp_path / "hourly.csv")
    monkeypatch.setattr(load, "CURRENT_CSV", tmp_path / "current.csv")
    hourly, current, _ = transform.transform_all([fake_city()])
    hourly, current = validate.validate_all(hourly, current)

    first = load.load_all(hourly, current)
    second = load.load_all(hourly, current)  # the same data again
    assert first == second

    saved = pd.read_csv(tmp_path / "hourly.csv")
    assert "Unnamed: 0" not in saved.columns  # index=False
    assert not saved.duplicated(["city", "time"]).any()
    assert len(saved) == len(hourly)