"""
load_supabase.py  (OPTIONAL)

Only used with:  python main.py --supabase
Uploads the same rows to Supabase so the Streamlit dashboard can read them.
The normal pipeline needs only the CSV files.
Needs: SUPABASE_URL and SUPABASE_KEY in .env (read with pydantic-settings).
"""

import logging

import pandas as pd
from supabase import create_client

import config
from settings import Settings

logger = logging.getLogger(__name__)

BATCH_SIZE = 500  # rows per request


def to_records(df):
    """DataFrame -> list of dicts. Times become text, missing values become None."""
    df = df.copy()
    # fetched_at is Pakistan time without a timezone. The Supabase column is timestamptz,
    # so we tell it the zone and send UTC, otherwise it would be stored 5 hours ahead.
    df["fetched_at"] = (pd.to_datetime(df["fetched_at"]).dt.tz_localize(config.TIMEZONE)
                        .dt.tz_convert("UTC").astype(str))
    df["time"] = df["time"].astype(str)  # "time" column has no timezone: stays Pakistan time
    df = df.astype(object).where(df.notna(), None)
    return df.to_dict(orient="records")


def load_all(hourly_df, current_df):
    settings = Settings()
    if not settings.supabase_url or not settings.supabase_key:
        raise RuntimeError("SUPABASE_URL or SUPABASE_KEY is missing in .env")
    client = create_client(settings.supabase_url, settings.supabase_key)

    # upsert = insert new rows, update rows that already exist.
    # on_conflict must match a UNIQUE constraint in the table:
    #   hourly : unique (city, "time")      current : primary key (city)
    for table, df, key in [
        ("openweather_air_quality", hourly_df, "city,time"),
        ("openweather_current_air_quality", current_df, "city"),
    ]:
        records = to_records(df)
        for start in range(0, len(records), BATCH_SIZE):
            client.table(table).upsert(records[start:start + BATCH_SIZE], on_conflict=key).execute()
        logger.info("Supabase: %d rows upserted into %s", len(records), table)