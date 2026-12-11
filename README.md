# Air Quality & Smog Analysis (Pakistan)

ETL + EDA pipeline on the OpenWeather Air Pollution API for 8 Pakistani cities
(Lahore, Rawalpindi, Faisalabad, Multan, Karachi, Peshawar, Quetta, Islamabad).

**Important:** OpenWeather uses the SILAM model. All values are model-based estimates,
not ground-station measurements. `us_aqi_calc` is a US AQI calculated by this project
from PM2.5 and PM10 (the larger of the two sub-indices, capped at 500).

## Pipeline

```
extract.py  ->  transform.py  ->  validate.py  ->  load.py  ->  eda.py
 API calls      pandas cleaning    Pydantic         CSV files    8 questions
 raw JSON       row counts         rejects bad      no dupes     matplotlib PNGs
                                   rows             on rerun
                                        \-> load_supabase.py (optional) -> dashboard/
```

`main.py` runs the first four steps. Exit code 1 on failure, so GitHub Actions shows a red run.

## Setup (Windows PowerShell)

```powershell
git clone https://github.com/ammaryasir64/air-quality-smog-analysis.git
cd air-quality-smog-analysis
python -m venv venv313
Set-ExecutionPolicy -Scope Process -ExecutionPolicy RemoteSigned
.\venv313\Scripts\Activate.ps1
python -m pip install -r requirements.txt
```

Create a `.env` file in the project folder (never commit it, it is in `.gitignore`):

```text
OPENWEATHER_API_KEY=your_key
SUPABASE_URL=your_url          # only for --supabase and the dashboard
SUPABASE_KEY=your_key          # only for --supabase
SUPABASE_ANON_KEY=your_key     # only for the dashboard (read-only)
```

## Run

```powershell
python main.py                      # all 8 cities, 2 days of history
python main.py --days 14            # 14 days of history
python main.py Lahore Karachi       # only some cities
python main.py --supabase           # also upload to Supabase (optional)
python src/eda.py                   # EDA: prints findings, saves charts/*.png
python -m pytest tests -q           # 9 offline tests (fake API, no key needed)
streamlit run dashboard/app.py      # dashboard (reads Supabase)
```

Each source file also has a small demo: `python src/extract.py Lahore`,
`python src/transform.py`, `python src/validate.py`, `python src/load.py`.

## Files

| File | Job |
|---|---|
| `src/config.py` | URL, cities, retry/timeout settings |
| `src/settings.py` | reads `.env` with pydantic-settings (`BaseSettings`) |
| `src/extract.py` | API calls, status-code handling, raw JSON in `data/raw_openweather/` |
| `src/transform.py` | pandas cleaning, AQI calculation, cleaning report |
| `src/validate.py` | Pydantic `BaseModel` + `Field`, rejected rows in `data/rejected/rejected_rows.csv` |
| `src/load.py` | `to_csv(index=False)`, merge with old CSV, no duplicates |
| `src/load_supabase.py` | optional upsert to Supabase |
| `src/eda.py` | 8 questions, pandas statistics, matplotlib charts |
| `dashboard/` | Streamlit dashboard (reads Supabase) |
| `tests/test_pipeline.py` | 9 offline tests |
| `.github/workflows/air-quality-update.yml` | runs tests + pipeline every 12 hours, commits CSVs |

## Viva cheat sheet

### 1. Extract
- Endpoints: `/air_pollution` (current), `/history` (needs `start` and `end` as UNIX seconds), `/forecast`.
- Query parameters: `lat`, `lon`, `appid`.
- `requests.get(..., timeout=)` then `raise_for_status()`.
- 401/403: wrong key, stop everything (`ApiKeyError`). 429 and 5xx: wait and retry, up to 3 times.
  Other 4xx (for example 404): no retry, skip this city and log it.
  The pipeline stops only if all cities fail.
- The key is in `.env`, read by `Settings(BaseSettings)`. It is not in the code or in git.

### 2. Transform (real run: `--days 14`, 8 cities)
3456 rows in, 3448 rows out. Steps, in order:
1. `to_numeric(errors="coerce")`: text to numbers.
2. `to_datetime(unit="s")`, convert to `Asia/Karachi`, remove the timezone.
3. `mask()` negative concentrations to missing.
4. `mask()` `ow_aqi` outside 1 to 5 to missing.
5. `drop_duplicates(subset="time", keep="first")`: 8 duplicate hours dropped (history is kept over forecast).
6. Calculate `us_aqi_calc` (EPA breakpoints for PM2.5 and PM10, take the max, cap 500).
The per-city counts are in the cleaning report printed by `main.py`.

### 3. Validate
`AirQualityRecord(BaseModel)` with `Field(ge=, le=)`: concentrations at least 0, `ow_aqi` 1 to 5,
`us_aqi_calc` 0 to 500, city must be one of the 8. Run `python src/validate.py` to see one valid
record and 5 rejected ones, each with the constraint it broke (`greater_than_equal`, `less_than_equal`,
`value_error`, `datetime_type`).
A bad row is **rejected, not a crash**: it is saved with the reason in `data/rejected/rejected_rows.csv`.
If no valid rows are left, or more than 50% are rejected, the pipeline stops on purpose.

### 4. Load
`to_csv(path, index=False)` (so no `Unnamed: 0` column). On rerun: `read_csv` the old file,
`concat` with the new rows, `drop_duplicates(subset=["city","time"], keep="last")`, write again.
Real run: first run 3448 rows. Second run: 6896 rows before, 3448 duplicates replaced, 3448 saved.
The current table is keyed by `city` (16 rows before, 8 after).
Supabase has the same logic: `upsert` on the unique constraint `(city, time)`.

### 5. EDA (`python src/eda.py`)
Window: 2026-11-26 to 2026-12-10, past hours only (forecast rows left out), 8 cities, 2688 rows.
| Question | Finding |
|---|---|
| Q1 Missing values? | none |
| Q2 Worst city by mean AQI? | Islamabad 316.6, Rawalpindi 314.4, Lahore 313.3 ... Quetta 78.2 (best) |
| Q3 PM2.5 vs PM10? | PM2.5 is about 65% of PM10. Lahore has the highest PM2.5 |
| Q4 Time of day? | PM2.5 highest at 08:00, lowest at 14:00 |
| Q5 Trend over days? | highest daily average 493.7 (Islamabad, 2026-11-28) |
| Q6 AQI categories? | "Very Unhealthy or worse" is the most common (51.7%) |
| Q7 Spread by city? | Rawalpindi varies most (std 163.2) |
| Q8 PM2.5 and PM10 related? | correlation 0.96 |

Why Q2 (Islamabad) and Q3 (Lahore) disagree: AQI is the larger of the PM2.5 and PM10 sub-indices,
capped at 500. Islamabad's PM10 is higher than Lahore's.

### Live pandas questions (examples)
```python
import pandas as pd
df = pd.read_csv("data/processed/air_quality_hourly.csv", parse_dates=["time"])
df.groupby("city")["pm2_5"].mean().sort_values(ascending=False)     # mean PM2.5 per city
df[df["city"] == "Lahore"]["us_aqi_calc"].describe()                # statistics for one city
df.loc[df["pm10"].idxmax(), ["city", "time", "pm10"]]               # worst PM10 hour
df.groupby(df["time"].dt.hour)["pm2_5"].mean()                      # by hour of day
df.duplicated(["city", "time"]).sum()                               # must be 0
```

### Honest limits
- Model estimates, not station readings.
- Islamabad and Rawalpindi are very close together, so their values are almost the same.
- `us_aqi_calc` uses only PM2.5 and PM10, not all pollutants.

## GitHub Actions
`.github/workflows/air-quality-update.yml` runs every 12 hours (05:00 and 17:00 Pakistan time) and on demand.
It runs the tests, then `python main.py --days 14 --supabase`, then commits the updated
`data/processed/*.csv`. Secrets needed: `OPENWEATHER_API_KEY`, `SUPABASE_URL`, `SUPABASE_KEY`.