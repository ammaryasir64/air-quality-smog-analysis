"""
transform.py

TRANSFORM stage: raw API rows -> two clean pandas DataFrames.
    hourly_df   one row per city and hour (history + forecast)
    current_df  one row per city (the latest reading)
    report_df   how many rows each cleaning step removed or changed (for the viva)

Cleaning steps (each one is counted):
  1. types       pollutant columns -> numbers (pd.to_numeric); API time (UNIX
                 seconds, UTC) -> datetime in Asia/Karachi, rounded down to the hour.
                 Why: maths, sorting and grouping need real numbers and datetimes.
  2. missing     impossible values become missing (NaN): a negative concentration,
                 or ow_aqi outside 1-5. We never invent or fill values.
  3. duplicates  the same hour can come twice (end of history = start of forecast).
                 We keep one row per city and hour (history wins).
                 Why: (city, time) must be unique.

US AQI (column us_aqi_calc) is calculated here, because OpenWeather only gives a
1-5 index (ow_aqi). We use the EPA table for PM2.5 and PM10 and take the higher
of the two. It is an approximation from model data, not an official AQI.
"""

import logging

import numpy as np
import pandas as pd

import config

logger = logging.getLogger(__name__)

# EPA breakpoints: (conc_low, conc_high, aqi_low, aqi_high), concentration in ug/m3
PM25_BREAKPOINTS = [
    (0.0, 9.0, 0, 50),
    (9.1, 35.4, 51, 100),
    (35.5, 55.4, 101, 150),
    (55.5, 125.4, 151, 200),
    (125.5, 225.4, 201, 300),
    (225.5, 325.4, 301, 500),
]
PM10_BREAKPOINTS = [
    (0, 54, 0, 50),
    (55, 154, 51, 100),
    (155, 254, 101, 150),
    (255, 354, 151, 200),
    (355, 424, 201, 300),
    (425, 604, 301, 500),
]

COLUMNS = ["city", "time", "ow_aqi", "us_aqi_calc"] + config.POLLUTANT_COLUMNS + ["fetched_at"]


def sub_index(conc, breakpoints):
    """AQI of one concentration: a straight line inside the matching breakpoint row."""
    if pd.isna(conc):
        return np.nan
    for c_low, c_high, i_low, i_high in breakpoints:
        if conc <= c_high:
            conc = max(conc, c_low)
            return round((i_high - i_low) / (c_high - c_low) * (conc - c_low) + i_low)
    return 500  # above the table: the highest value


def rows_to_df(rows):
    """List of API rows (dicts) -> DataFrame with the columns we need."""
    records = []
    for row in rows:
        record = {"time": row["dt"], "ow_aqi": row["main"]["aqi"]}
        for api_name, column in config.POLLUTANTS.items():
            record[column] = row["components"].get(api_name)
        records.append(record)
    return pd.DataFrame(records)


def clean(df, stats):
    """Steps 1 and 2: types and impossible values. `stats` collects the counts."""
    # step 1: types
    for column in config.POLLUTANT_COLUMNS + ["ow_aqi"]:
        df[column] = pd.to_numeric(df[column], errors="coerce")
    df["time"] = (
        pd.to_datetime(df["time"], unit="s", utc=True)
        .dt.tz_convert(config.TIMEZONE)
        .dt.tz_localize(None)  # keep local time, drop the time zone label
        .dt.floor("h")
    )

    # step 2: impossible values -> NaN
    negative = df[config.POLLUTANT_COLUMNS] < 0
    stats["negative_to_missing"] += int(negative.sum().sum())
    df[config.POLLUTANT_COLUMNS] = df[config.POLLUTANT_COLUMNS].mask(negative)

    bad_index = df["ow_aqi"].notna() & ~df["ow_aqi"].between(1, 5)
    stats["bad_ow_aqi_to_missing"] += int(bad_index.sum())
    df["ow_aqi"] = df["ow_aqi"].mask(bad_index)
    return df


def add_aqi(df):
    """us_aqi_calc = the higher AQI of PM2.5 and PM10."""
    aqi_pm25 = df["pm2_5"].apply(sub_index, breakpoints=PM25_BREAKPOINTS)
    aqi_pm10 = df["pm10"].apply(sub_index, breakpoints=PM10_BREAKPOINTS)
    df["us_aqi_calc"] = pd.concat([aqi_pm25, aqi_pm10], axis=1).max(axis=1)
    return df


def transform_city(data):
    """One city -> (hourly rows, current row, counts of the cleaning steps)."""
    stats = {"city": data.city, "negative_to_missing": 0, "bad_ow_aqi_to_missing": 0}
    fetched_at = pd.Timestamp(data.fetched_at).tz_convert(config.TIMEZONE).tz_localize(None)

    # history first, so that history wins over forecast when we drop duplicates
    rows = list(data.history) + list(data.forecast)
    stats["rows_in"] = len(rows)
    hourly = clean(rows_to_df(rows), stats)

    # step 3: duplicates
    hourly = hourly.drop_duplicates(subset="time", keep="first")
    stats["duplicates_dropped"] = stats["rows_in"] - len(hourly)

    hourly = add_aqi(hourly).sort_values("time")
    hourly["city"] = data.city
    hourly["fetched_at"] = fetched_at
    stats["rows_out"] = len(hourly)
    stats["missing_us_aqi"] = int(hourly["us_aqi_calc"].isna().sum())

    current = clean(rows_to_df(data.current[:1]), stats)
    current = add_aqi(current)
    current["city"] = data.city
    current["fetched_at"] = fetched_at
    return hourly[COLUMNS], current[COLUMNS], stats


def transform_all(extracted):
    """All cities. Returns (hourly_df, current_df, report_df)."""
    hourly_parts, current_parts, report = [], [], []
    for data in extracted:
        try:
            hourly, current, stats = transform_city(data)
        except Exception as e:
            logger.error("%s: transform failed, city skipped: %s", data.city, e)
            continue
        hourly_parts.append(hourly)
        current_parts.append(current)
        report.append(stats)

    if not hourly_parts:
        raise ValueError("Transform failed: no usable data for any city")

    hourly_df = pd.concat(hourly_parts, ignore_index=True)
    current_df = pd.concat(current_parts, ignore_index=True)
    report_df = pd.DataFrame(report)

    total = report_df.drop(columns="city").sum()
    logger.info(
        "Transform: %d rows in -> %d rows out (%d negative values -> missing, "
        "%d bad ow_aqi -> missing, %d duplicate hours dropped, %d rows without AQI)",
        total["rows_in"], total["rows_out"], total["negative_to_missing"],
        total["bad_ow_aqi_to_missing"], total["duplicates_dropped"], total["missing_us_aqi"],
    )
    return hourly_df, current_df, report_df


if __name__ == "__main__":
    # Quick demo of the AQI maths (values you can check in the EPA table)
    print("PM2.5 9.0  ->", sub_index(9.0, PM25_BREAKPOINTS), "(expected 50)")
    print("PM2.5 35.4 ->", sub_index(35.4, PM25_BREAKPOINTS), "(expected 100)")
    print("PM2.5 51.6 ->", sub_index(51.6, PM25_BREAKPOINTS), "(expected 141)")
    print("PM10  154  ->", sub_index(154, PM10_BREAKPOINTS), "(expected 100)")