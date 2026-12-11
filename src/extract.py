"""
extract.py

EXTRACT stage: get the data from the OpenWeather Air Pollution API.

Endpoint (GET, answer is JSON):
    /air_pollution            current reading
    /air_pollution/history    hourly readings between start and end
    /air_pollution/forecast   4-day hourly forecast

Query parameters:
    lat, lon     city coordinates (config.CITIES)
    start, end   history window in UNIX seconds (UTC)
    appid        the API key (from .env, see settings.py)

Status codes and what we do:
    200          OK, the JSON has a "list" of hourly rows
    401 / 403    key missing or rejected -> stop everything
    429          too many requests       -> wait, then try again
    500 and up   server error            -> wait, then try again
    other 4xx    our request is wrong    -> no retry, skip this city
A city that still fails is skipped and logged. The pipeline stops only if
EVERY city fails.
"""

import json
import logging
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

import requests
from pydantic import ValidationError

import config
from settings import Settings

logger = logging.getLogger(__name__)

RAW_DIR = Path(__file__).resolve().parent.parent / "data" / "raw_openweather"


class ApiKeyError(RuntimeError):
    """The key is missing or wrong. Trying the other cities is pointless."""


@dataclass
class CityData:
    """The raw answers of the API for one city (data used inside our code)."""
    city: str
    fetched_at: datetime
    current: list
    history: list
    forecast: list


def get_api_key():
    """Read the key from .env with pydantic-settings."""
    try:
        return Settings().openweather_api_key
    except ValidationError:
        raise ApiKeyError("OPENWEATHER_API_KEY is missing in the .env file")


def api_get(path, params):
    """One API call with retries. Returns the list of hourly rows."""
    key = get_api_key()
    for attempt in range(1, config.MAX_RETRIES + 1):
        try:
            r = requests.get(
                config.API_BASE_URL + path,
                params={**params, "appid": key},
                timeout=config.TIMEOUT_SECONDS,
            )
            r.raise_for_status()  # 4xx / 5xx -> HTTPError
            return r.json()["list"]
        except requests.exceptions.HTTPError as e:
            code = e.response.status_code
            if code in (401, 403):
                raise ApiKeyError(f"HTTP {code}: the API key was rejected")
            if code != 429 and code < 500:
                raise RuntimeError(f"HTTP {code}: bad request, no retry")
            logger.warning("%s: HTTP %d (attempt %d/%d)", path or "/current", code,
                           attempt, config.MAX_RETRIES)
        except (requests.exceptions.RequestException, KeyError, ValueError) as e:
            # timeout, no internet, or an answer without "list"
            logger.warning("%s: %s (attempt %d/%d)", path or "/current",
                           str(e).replace(key, "***"), attempt, config.MAX_RETRIES)
        time.sleep(config.WAIT_SECONDS * attempt)  # wait longer each time
    raise RuntimeError(f"all {config.MAX_RETRIES} attempts failed for {path or '/current'}")


def fetch_city(city, days, fetched_at):
    """Current + history + forecast for one city (3 API calls)."""
    lat, lon, province = config.CITIES[city]
    now = int(time.time())
    where = {"lat": lat, "lon": lon}

    current = api_get("", where)
    time.sleep(config.PAUSE_BETWEEN_CALLS)
    history = api_get("/history", {**where, "start": now - days * 86400, "end": now})
    time.sleep(config.PAUSE_BETWEEN_CALLS)
    forecast = api_get("/forecast", where)

    if not current or not history:
        raise ValueError("the API returned no current or history rows")
    return CityData(city, fetched_at, current, history, forecast)


def save_raw_json(data):
    """Keep the raw answer as a JSON file (the key is never inside)."""
    folder = RAW_DIR / data.city
    folder.mkdir(parents=True, exist_ok=True)
    stamp = data.fetched_at.strftime("%Y%m%dT%H%M%SZ")
    path = folder / f"{data.city}_{stamp}.json"
    payload = {
        "city": data.city,
        "fetched_at_utc": data.fetched_at.isoformat(),
        "current": data.current,
        "history": data.history,
        "forecast": data.forecast,
    }
    with open(path, "w", encoding="utf-8") as f:
        json.dump(payload, f, indent=2)
    return path


def extract_all(days=None, only=None):
    """Fetch all cities (or only the given ones). Returns a list of CityData."""
    get_api_key()  # fail early with a clear message
    days = days or config.HISTORY_DAYS
    if not 1 <= days <= config.MAX_HISTORY_DAYS:
        raise ValueError(f"days must be between 1 and {config.MAX_HISTORY_DAYS}")

    names = only or list(config.CITIES)
    for name in names:
        if name not in config.CITIES:
            raise ValueError(f"Unknown city: {name}")

    fetched_at = datetime.now(timezone.utc)
    results, failed = [], []
    for city in names:
        try:
            data = fetch_city(city, days, fetched_at)
            path = save_raw_json(data)
            results.append(data)
            logger.info("%s: OK (current %d, history %d, forecast %d rows) -> %s", city,
                        len(data.current), len(data.history), len(data.forecast), path.name)
        except ApiKeyError:
            raise  # same key for every city: stop now
        except Exception as e:
            logger.error("%s: FAILED, city skipped: %s", city, e)
            failed.append(city)
        time.sleep(config.PAUSE_BETWEEN_CALLS)

    if not results:
        raise RuntimeError("Extract failed for ALL cities. Stopping pipeline.")
    if failed:
        logger.warning("Extract finished, but these cities failed: %s", ", ".join(failed))
    logger.info("Extract done: %d cities OK, %d failed", len(results), len(failed))
    return results


if __name__ == "__main__":
    import sys

    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    cities = sys.argv[1:] or ["Lahore"]
    for item in extract_all(only=cities):
        print(item.city, "->", len(item.current), len(item.history), len(item.forecast), "rows")