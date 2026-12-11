"""
main.py

Runs the whole ETL pipeline:  Extract -> Transform -> Validate -> Load (CSV)

Usage:
    python main.py                  # normal run: 2 days of history + 4-day forecast
    python main.py --days 14        # first run: about 2 weeks of history for the EDA
    python main.py Lahore Karachi   # only these cities
    python main.py --supabase       # also upload to Supabase (optional)

If something essential fails, the pipeline stops with exit code 1
(so GitHub Actions shows the run as failed).
"""

import argparse
import logging
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "src"))  # so "import config" works

import extract  # noqa: E402
import load  # noqa: E402
import transform  # noqa: E402
import validate  # noqa: E402

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
logger = logging.getLogger("main")


def run_pipeline(days=None, only=None, to_supabase=False):
    start = time.time()

    logger.info("=== 1/4 EXTRACT ===")
    extracted = extract.extract_all(days=days, only=only)

    logger.info("=== 2/4 TRANSFORM ===")
    hourly_df, current_df, report_df = transform.transform_all(extracted)

    logger.info("=== 3/4 VALIDATE ===")
    valid_hourly, valid_current = validate.validate_all(hourly_df, current_df)

    logger.info("=== 4/4 LOAD (CSV) ===")
    hourly_rows, current_rows = load.load_all(valid_hourly, valid_current)

    if to_supabase:
        import load_supabase  # only imported when asked: needs the supabase package

        logger.info("=== OPTIONAL: SUPABASE ===")
        load_supabase.load_all(valid_hourly, valid_current)

    logger.info(
        "DONE in %.1f s: %d cities | %d API rows in -> %d valid hourly rows | "
        "CSV files now hold %d hourly and %d current rows",
        time.time() - start, len(extracted), report_df["rows_in"].sum(),
        len(valid_hourly), hourly_rows, current_rows,
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Air quality ETL pipeline")
    parser.add_argument("cities", nargs="*", help="city names (default: all)")
    parser.add_argument("--days", type=int, default=None, help="days of history")
    parser.add_argument("--supabase", action="store_true", help="also upload to Supabase")
    args = parser.parse_args()

    try:
        run_pipeline(days=args.days, only=args.cities or None, to_supabase=args.supabase)
    except Exception as e:
        logger.error("PIPELINE FAILED: %s", e)
        sys.exit(1)