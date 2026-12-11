"""
load.py

LOAD stage: write the validated data to CSV files in data/processed/.
    air_quality_hourly.csv    one row per city and hour   key: (city, time)
    air_quality_current.csv   one row per city            key: city

Running the pipeline again does NOT add duplicate rows:
  1. read the old CSV with pd.read_csv (if it exists)
  2. add the new rows with pd.concat
  3. drop_duplicates on the key, keep="last" (the newest row wins)
  4. write everything back with df.to_csv(path, index=False)

index=False: without it pandas writes its row numbers 0,1,2,... as an extra
first column. That is not data, and when you read the file again it comes
back as a column called "Unnamed: 0", so the file would grow a new column
on every run.
"""

import logging
from pathlib import Path

import pandas as pd

logger = logging.getLogger(__name__)

OUT_DIR = Path(__file__).resolve().parent.parent / "data" / "processed"
HOURLY_CSV = OUT_DIR / "air_quality_hourly.csv"
CURRENT_CSV = OUT_DIR / "air_quality_current.csv"


def read_csv(path):
    """Read one of our CSV files (time columns become real datetimes)."""
    return pd.read_csv(path, parse_dates=["time", "fetched_at"])


def save_csv(new_df, path, key):
    """Merge new_df into the CSV file without duplicates. Returns the row count."""
    path.parent.mkdir(parents=True, exist_ok=True)

    if path.exists():
        old_df = read_csv(path)
        df = pd.concat([old_df, new_df], ignore_index=True)
    else:
        df = new_df

    n_before = len(df)
    df = df.drop_duplicates(subset=key, keep="last")  # new rows are at the end
    df = df.sort_values(key)
    for column in ["ow_aqi", "us_aqi_calc"]:  # keep them whole numbers (no 168.0)
        df[column] = df[column].astype("Int64")

    df.to_csv(path, index=False)
    logger.info("%s: %d rows before, %d duplicates replaced, %d rows saved",
                path.name, n_before, n_before - len(df), len(df))
    return len(df)


def load_all(hourly_df, current_df):
    """Write both tables. Returns (hourly_rows, current_rows) now in the files."""
    hourly_rows = save_csv(hourly_df, HOURLY_CSV, ["city", "time"])
    current_rows = save_csv(current_df, CURRENT_CSV, ["city"])
    return hourly_rows, current_rows


if __name__ == "__main__":
    for file in [HOURLY_CSV, CURRENT_CSV]:
        if file.exists():
            df = read_csv(file)
            print(file.name, "->", len(df), "rows")
            print(df.head(3).to_string(index=False), "\n")
        else:
            print(file.name, "does not exist yet. Run: python main.py")