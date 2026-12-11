"""
load_supabase.py  (OPTIONAL)

Only used with:  python main.py --supabase
Uploads the same rows to Supabase so the Streamlit dashboard can read them.
The normal pipeline needs only the CSV files.
Needs: SUPABASE_URL and SUPABASE_KEY in .env (read with pydantic-settings).
"""

import logging

from supabase import create_client

from settings import Settings

logger = logging.getLogger(__name__)

BATCH_SIZE = 500  # rows per request


def to_records(df):
    """DataFrame -> list of dicts. Times become text, missing values become None."""
    df = df.astype(object).where(df.notna(), None)
    for column in ["time", "fetched_at"]:
        df[column] = df[column].astype(str)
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