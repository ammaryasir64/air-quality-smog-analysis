"""
eda.py

Exploratory Data Analysis with pandas and Matplotlib.

Reads data/processed/air_quality_hourly.csv (written by the ETL) and answers
8 questions. Every question prints a number and a FINDING, and saves one chart
in charts/.

Run:
    python src/eda.py            # saves the PNG charts
    python src/eda.py --show     # also opens each chart in a window

Only PAST hours are used (the CSV also holds forecast hours = estimates of the
future). All cities are compared over the same time window.
Values are MODEL-BASED ESTIMATES (OpenWeather / SILAM), not station readings.
"""

import sys
from pathlib import Path

import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

import config
import load

CHARTS_DIR = Path(__file__).resolve().parent.parent / "charts"
SUMMARY_CSV = load.OUT_DIR / "eda_city_summary.csv"
SHOW = "--show" in sys.argv

VALUE_COLUMNS = ["us_aqi_calc", "ow_aqi"] + config.POLLUTANT_COLUMNS


def finish(fig, name):
    """Save the chart as PNG (and show it if --show), then close it."""
    CHARTS_DIR.mkdir(exist_ok=True)
    fig.savefig(CHARTS_DIR / name, dpi=150)
    print("  chart saved:", name)
    if SHOW:
        plt.show()
    plt.close(fig)  # free the memory


def get_data():
    """Read the CSV, keep past hours only, and use one common window for all cities."""
    if not load.HOURLY_CSV.exists():
        raise SystemExit("No CSV found. Run the pipeline first:  python main.py --days 14")
    df = load.read_csv(load.HOURLY_CSV)

    now = pd.Timestamp.now(tz=config.TIMEZONE).tz_localize(None)
    past = df[df["time"] <= now]

    start = past.groupby("city")["time"].min().max()  # latest start of any city
    end = past.groupby("city")["time"].max().min()    # earliest end of any city
    window = past[(past["time"] >= start) & (past["time"] <= end)].copy()

    print("=== DATA OVERVIEW ===")
    print("rows in CSV:", len(df), "| forecast rows left out:", len(df) - len(past))
    print("cities:", window["city"].nunique(), "| window:", start, "to", end)
    print("rows analysed:", len(window))
    return window


def aqi_category(value):
    if value <= 50:
        return "Good"
    if value <= 100:
        return "Moderate"
    if value <= 150:
        return "Unhealthy for Sensitive Groups"
    if value <= 200:
        return "Unhealthy"
    return "Very Unhealthy or worse"


# One colour per AQI category (green = good ... purple = bad)
CATEGORY_COLORS = {
    "Good": "#22c55e",
    "Moderate": "#eab308",
    "Unhealthy for Sensitive Groups": "#f97316",
    "Unhealthy": "#ef4444",
    "Very Unhealthy or worse": "#a855f7",
}


def q1_missing_values(w):
    print("\n=== Q1. How complete is the data? ===")
    missing = w[VALUE_COLUMNS].isna().mean() * 100  # % missing per column
    print(missing.round(2).to_string())
    worst = missing.idxmax()
    if missing[worst] == 0:
        print("FINDING: no column has missing values.")
    else:
        print(f"FINDING: {worst} has the most gaps ({missing[worst]:.1f}% missing).")

    fig, ax = plt.subplots(figsize=(8, 4), layout="constrained")
    bars = ax.bar(missing.index, missing.values, color="C0")
    ax.bar_label(bars, fmt="%.1f%%", padding=3)
    ax.set(title="Q1: Missing values per column", ylabel="missing (%)")
    ax.tick_params(axis="x", rotation=30)
    finish(fig, "q1_missing_values.png")


def q2_worst_city(w):
    print("\n=== Q2. Which city has the worst air? (average US AQI) ===")
    summary = w.groupby("city").agg(
        hours=("time", "count"),
        mean_aqi=("us_aqi_calc", "mean"),
        max_aqi=("us_aqi_calc", "max"),
        mean_pm25=("pm2_5", "mean"),
        mean_pm10=("pm10", "mean"),
    ).round(1)
    summary["pct_hours_above_150"] = (
        w.assign(bad=w["us_aqi_calc"] > 150).groupby("city")["bad"].mean() * 100
    ).round(1)
    summary = summary.sort_values("mean_aqi", ascending=False)
    print(summary.to_string())
    summary.to_csv(SUMMARY_CSV)  # keeps the city names (they are the index)

    worst, best = summary.index[0], summary.index[-1]
    print(f"FINDING: {worst} is worst (mean AQI {summary.loc[worst, 'mean_aqi']}), "
          f"{best} is best ({summary.loc[best, 'mean_aqi']}).")

    low_to_high = summary.sort_values("mean_aqi")  # barh draws the first bar at the bottom
    colors = [CATEGORY_COLORS[aqi_category(v)] for v in low_to_high["mean_aqi"]]
    fig, ax = plt.subplots(figsize=(8, 5), layout="constrained")
    bars = ax.barh(low_to_high.index, low_to_high["mean_aqi"], color=colors)
    ax.bar_label(bars, fmt="%.0f", padding=3)
    ax.set(title="Q2: Average US AQI (calculated) by city", xlabel="average US AQI")
    finish(fig, "q2_city_ranking.png")
    return summary


def q3_pm25_vs_pm10(summary):
    print("\n=== Q3. How do PM2.5 and PM10 compare between cities? ===")
    print(summary[["mean_pm25", "mean_pm10"]].to_string())
    ratio = (summary["mean_pm25"] / summary["mean_pm10"]).mean()
    print(f"FINDING: PM2.5 is on average {ratio:.0%} of PM10 "
          f"(highest PM2.5: {summary['mean_pm25'].idxmax()}).")

    x = np.arange(len(summary))  # 0, 1, 2, ... one position per city
    width = 0.4
    fig, ax = plt.subplots(figsize=(9, 4.5), layout="constrained")
    ax.bar(x - width / 2, summary["mean_pm25"], width, label="PM2.5")
    ax.bar(x + width / 2, summary["mean_pm10"], width, label="PM10")
    ax.set_xticks(x, summary.index)
    ax.set(title="Q3: Average PM2.5 and PM10 by city", ylabel="µg/m³")
    ax.legend()
    ax.tick_params(axis="x", rotation=30)
    finish(fig, "q3_pm25_vs_pm10.png")


def q4_time_of_day(w):
    print("\n=== Q4. At what time of day is the air worst? ===")
    by_hour = w.groupby(w["time"].dt.hour)["pm2_5"].mean().round(1)
    worst, best = by_hour.idxmax(), by_hour.idxmin()
    print(f"FINDING: PM2.5 is highest at {worst}:00 ({by_hour[worst]} µg/m³) and "
          f"lowest at {best}:00 ({by_hour[best]} µg/m³), Pakistan time.")

    fig, ax = plt.subplots(figsize=(8, 4), layout="constrained")
    ax.plot(by_hour.index, by_hour.values, "o-")
    ax.axvline(worst, color="red", linestyle="--", label=f"worst hour: {worst}:00")
    ax.set(title="Q4: Average PM2.5 by hour of the day (all cities)",
           xlabel="hour of day", ylabel="PM2.5 (µg/m³)")
    ax.set_xticks(range(0, 24, 2))
    ax.grid(True)
    ax.legend()
    finish(fig, "q4_time_of_day.png")


def q5_trend(w, summary):
    print("\n=== Q5. How does the AQI change from day to day in the worst 3 cities? ===")
    top3 = list(summary.index[:3])
    daily = (
        w[w["city"].isin(top3)]
        .groupby([w["time"].dt.date, "city"])["us_aqi_calc"].mean()
        .unstack()  # one column per city
        .round(1)
    )
    print(daily.to_string())
    print(f"FINDING: highest daily average: {daily.max().max()} "
          f"({daily.max().idxmax()}, {daily.max(axis=1).idxmax()}).")

    fig, ax = plt.subplots(figsize=(9, 4.5), layout="constrained")
    for city in top3:
        ax.plot(daily.index, daily[city], "o-", label=city)
    ax.set(title="Q5: Daily average US AQI, 3 worst cities", xlabel="day", ylabel="US AQI")
    ax.tick_params(axis="x", rotation=30)
    ax.grid(True)
    ax.legend()
    finish(fig, "q5_daily_trend.png")


def q6_distribution(w):
    print("\n=== Q6. How is the hourly AQI distributed? ===")
    shares = w["us_aqi_calc"].dropna().map(aqi_category).value_counts(normalize=True) * 100
    print(shares.round(1).to_string())
    print(f"FINDING: the most common category is '{shares.idxmax()}' "
          f"({shares.max():.1f}% of all hours).")

    fig, ax = plt.subplots(figsize=(8, 4), layout="constrained")
    ax.hist(w["us_aqi_calc"].dropna(), bins=30, edgecolor="white")
    for limit in [50, 100, 150, 200]:
        ax.axvline(limit, color="gray", linestyle=":")
    ax.set(title="Q6: Distribution of hourly US AQI (all cities)",
           xlabel="US AQI", ylabel="number of hours")
    finish(fig, "q6_aqi_histogram.png")


def q7_spread_by_city(w, summary):
    print("\n=== Q7. Which city varies the most from hour to hour? (boxplot) ===")
    order = list(summary.sort_values("mean_aqi").index)
    groups = [w.loc[w["city"] == city, "us_aqi_calc"].dropna() for city in order]
    spread = w.groupby("city")["us_aqi_calc"].std().round(1)
    print(spread.sort_values(ascending=False).to_string())
    print(f"FINDING: {spread.idxmax()} varies the most (std {spread.max()}).")

    fig, ax = plt.subplots(figsize=(9, 4.5), layout="constrained")
    ax.boxplot(groups, showmeans=True)
    ax.set_xticks(range(1, len(order) + 1), order)
    ax.set(title="Q7: US AQI spread by city", ylabel="US AQI")
    ax.tick_params(axis="x", rotation=30)
    finish(fig, "q7_spread_by_city.png")


def q8_pm_relationship(w):
    print("\n=== Q8. Do PM2.5 and PM10 rise together? ===")
    both = w[["pm2_5", "pm10"]].dropna()
    r = both["pm2_5"].corr(both["pm10"])
    print(f"correlation PM2.5 vs PM10: {r:.2f}")
    print(f"FINDING: correlation is {r:.2f}, so they "
          f"{'rise and fall together' if r > 0.7 else 'do not move closely together'}.")

    fig, ax = plt.subplots(figsize=(6, 5), layout="constrained")
    ax.scatter(both["pm10"], both["pm2_5"], s=8, alpha=0.4)
    ax.set(title=f"Q8: PM2.5 vs PM10 (correlation {r:.2f})",
           xlabel="PM10 (µg/m³)", ylabel="PM2.5 (µg/m³)")
    ax.grid(True)
    finish(fig, "q8_pm25_vs_pm10_scatter.png")


def main():
    w = get_data()
    q1_missing_values(w)
    summary = q2_worst_city(w)
    q3_pm25_vs_pm10(summary)
    q4_time_of_day(w)
    q5_trend(w, summary)
    q6_distribution(w)
    q7_spread_by_city(w, summary)
    q8_pm_relationship(w)
    print("\nDone. Charts are in the charts/ folder.")


if __name__ == "__main__":
    main()