"""
validate.py

VALIDATE stage: check every row with a Pydantic model before it is saved.

Rules (see the Field(...) constraints below):
  - city must be one of our cities
  - time and fetched_at must exist
  - pollutant values must be >= 0 (or missing)
  - ow_aqi must be 1 to 5 (or missing)
  - us_aqi_calc must be 0 to 500 (or missing)

A bad row NEVER crashes the pipeline. It is rejected, logged (which field broke
which constraint) and saved with the reason in data/rejected/rejected_rows.csv.
The pipeline stops only if NO row is valid, or if more than half of the rows
are rejected (that points to a systematic problem).
"""

import logging
import math
from datetime import datetime
from pathlib import Path

import pandas as pd
from pydantic import BaseModel, Field, ValidationError, field_validator

import config

logger = logging.getLogger(__name__)

REJECTED_CSV = Path(__file__).resolve().parent.parent / "data" / "rejected" / "rejected_rows.csv"
MAX_REJECTED_SHARE = 0.5


class AirQualityRecord(BaseModel):
    """One row of the hourly or current table."""

    city: str
    time: datetime
    fetched_at: datetime

    ow_aqi: int | None = Field(default=None, ge=1, le=5)
    us_aqi_calc: int | None = Field(default=None, ge=0, le=500)

    pm2_5: float | None = Field(default=None, ge=0)
    pm10: float | None = Field(default=None, ge=0)
    carbon_monoxide: float | None = Field(default=None, ge=0)
    sulphur_dioxide: float | None = Field(default=None, ge=0)
    nitrogen_dioxide: float | None = Field(default=None, ge=0)
    ozone: float | None = Field(default=None, ge=0)

    @field_validator("*", mode="before")
    @classmethod
    def nan_to_none(cls, value):
        """pandas marks missing values as NaN, Pydantic wants None."""
        if isinstance(value, float) and math.isnan(value):
            return None
        return value

    @field_validator("city")
    @classmethod
    def city_must_be_known(cls, value):
        if value not in config.CITIES:
            raise ValueError(f"unknown city: {value}")
        return value


def validate_rows(df, label):
    """Check every row. Returns (valid_df, rejected_df)."""
    valid_rows, rejected_rows = [], []

    for number, row in enumerate(df.to_dict(orient="records")):
        try:
            valid_rows.append(AirQualityRecord(**row).model_dump())
        except ValidationError as err:
            first = err.errors()[0]
            field = str(first["loc"][0])
            rejected_rows.append({**row, "source": label, "broken_field": field,
                                  "broken_constraint": first["type"], "reason": first["msg"]})
            if len(rejected_rows) <= 5:  # do not flood the log
                logger.warning("%s row %d rejected: %s -> %s (%s)", label, number, field,
                               first["type"], first["msg"])

    if not valid_rows:
        raise ValueError(f"Validation failed: no valid {label} rows. Stopping pipeline.")
    if len(rejected_rows) / len(df) > MAX_REJECTED_SHARE:
        raise ValueError(f"Validation failed: {len(rejected_rows)} of {len(df)} {label} "
                         f"rows rejected. Stopping pipeline.")

    valid_df = pd.DataFrame(valid_rows)
    for column in ["ow_aqi", "us_aqi_calc"]:  # whole numbers, missing allowed
        valid_df[column] = valid_df[column].astype("Int64")
    return valid_df, pd.DataFrame(rejected_rows)


def validate_all(hourly_df, current_df):
    """Validate both tables. Returns (valid_hourly, valid_current)."""
    valid_hourly, bad_hourly = validate_rows(hourly_df, "hourly")
    valid_current, bad_current = validate_rows(current_df, "current")

    rejected = pd.concat([bad_hourly, bad_current], ignore_index=True)
    if rejected.empty:
        REJECTED_CSV.unlink(missing_ok=True)  # no old file from an earlier run
    else:
        REJECTED_CSV.parent.mkdir(parents=True, exist_ok=True)
        rejected.to_csv(REJECTED_CSV, index=False)
        logger.warning("%d rejected rows saved in %s", len(rejected), REJECTED_CSV.name)

    logger.info("Validate done: hourly %d OK / %d rejected, current %d OK / %d rejected",
                len(valid_hourly), len(bad_hourly), len(valid_current), len(bad_current))
    return valid_hourly, valid_current


if __name__ == "__main__":
    # Demo for the viva: one good record, then one bad record per constraint.
    good = {
        "city": "Lahore", "time": "2026-12-09 10:00:00", "fetched_at": "2026-12-09 05:00:00",
        "ow_aqi": 4, "us_aqi_calc": 168, "pm2_5": 82.1, "pm10": 140.3,
        "carbon_monoxide": 900.0, "sulphur_dioxide": 12.0,
        "nitrogen_dioxide": 30.0, "ozone": 20.0,
    }
    print("Valid record:", AirQualityRecord(**good).model_dump(), "\n")

    bad_cases = {
        "negative pm2_5": {"pm2_5": -5.0},
        "ow_aqi above 5": {"ow_aqi": 7},
        "us_aqi_calc above 500": {"us_aqi_calc": 600},
        "unknown city": {"city": "Atlantis"},
        "missing time": {"time": None},
    }
    for name, change in bad_cases.items():
        try:
            AirQualityRecord(**{**good, **change})
            print("NOT REJECTED:", name)
        except ValidationError as err:
            e = err.errors()[0]
            print(f"REJECTED {name:22} field={e['loc'][0]:12} constraint={e['type']:20} {e['msg']}")