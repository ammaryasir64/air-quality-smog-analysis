"""
eda.py

Exploratory Data Analysis with pandas and Matplotlib.

Reads data/processed/air_quality_hourly.csv (written by the ETL) and answers
5 questions. Every question prints a number and a FINDING, and saves one chart
as an INTERACTIVE chart.

Run:
    python src/eda.py            # opens each chart in a window (close it to see the next)
    python src/eda.py --save     # also saves a PNG copy in charts/
    python src/eda.py --no-show  # no windows (only the printed findings)

In the window: the toolbar zooms and pans, and moving the mouse over a bar, a point
or a line shows its exact values (matplotlib events, see add_hover).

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
SHOW = "--no-show" not in sys.argv   # open the interactive window
SAVE = "--save" in sys.argv          # also write a PNG copy

VALUE_COLUMNS = ["us_aqi_calc", "ow_aqi"] + config.POLLUTANT_COLUMNS


def add_hover(fig, ax, items):
    """Show a small box with the exact values when the mouse is over a bar, point or line.

    items = list of (artist, describe). describe(info) returns ((x, y), text).
    This is matplotlib's event system: fig.canvas.mpl_connect("motion_notify_event", ...).
    """
    note = ax.annotate("", xy=(0, 0), xytext=(15, 15), textcoords="offset points",
                       bbox=dict(boxstyle="round", fc="lightyellow"),
                       arrowprops=dict(arrowstyle="->"), zorder=10)
    note.set_visible(False)

    def on_move(event):
        hit_item = None
        if event.inaxes == ax:
            for artist, describe in items:
                hit, info = artist.contains(event)
                if hit:
                    hit_item = describe(info)
                    break
        if hit_item is not None:
            note.xy, text = hit_item
            note.set_text(text)
        if hit_item is not None or note.get_visible():
            note.set_visible(hit_item is not None)
            fig.canvas.draw_idle()

    fig.canvas.mpl_connect("motion_notify_event", on_move)
    return on_move


def finish(fig, name):
    """Save a PNG copy (only with --save), open the interactive window, then close."""
    if SAVE:
        CHARTS_DIR.mkdir(exist_ok=True)
        fig.savefig(CHARTS_DIR / name, dpi=150)
        print("  chart saved:", name)
    if SHOW:
        plt.show()  # opens a window: zoom, pan, hover. Blocks until it is closed.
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
    # invisible full-height bars, so that a column with 0% missing can still be hovered
    ax.set_ylim(0, max(1, missing.max() * 1.25))
    hit_bars = ax.bar(missing.index, [ax.get_ylim()[1]] * len(missing), alpha=0, zorder=0)
    add_hover(fig, ax, [
        (hit, lambda info, bar=bar, name=name: (
            (bar.get_x() + bar.get_width() / 2, bar.get_height()),
            f"{name}\n{missing[name]:.2f}% missing"))
        for hit, bar, name in zip(hit_bars, bars, missing.index)
    ])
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
    add_hover(fig, ax, [
        (bar, lambda info, bar=bar, city=city: (
            (bar.get_width(), bar.get_y() + bar.get_height() / 2),
            f"{city}\nmean AQI {summary.loc[city, 'mean_aqi']}\n"
            f"max AQI {summary.loc[city, 'max_aqi']}\n"
            f"hours above 150: {summary.loc[city, 'pct_hours_above_150']}%"))
        for bar, city in zip(bars, low_to_high.index)
    ])
    finish(fig, "q2_city_ranking.png")
    return summary


def q3_time_of_day(w):
    print("\n=== Q3. At what time of day is the air worst? ===")
    by_hour = w.groupby(w["time"].dt.hour)["pm2_5"].mean().round(1)
    worst, best = by_hour.idxmax(), by_hour.idxmin()
    print(f"FINDING: PM2.5 is highest at {worst}:00 ({by_hour[worst]} µg/m³) and "
          f"lowest at {best}:00 ({by_hour[best]} µg/m³), Pakistan time.")

    fig, ax = plt.subplots(figsize=(8, 4), layout="constrained")
    (line,) = ax.plot(by_hour.index, by_hour.values, "o-")
    ax.axvline(worst, color="red", linestyle="--", label=f"worst hour: {worst}:00")
    ax.set(title="Q3: Average PM2.5 by hour of the day (all cities)",
           xlabel="hour of day", ylabel="PM2.5 (µg/m³)")
    ax.set_xticks(range(0, 24, 2))
    ax.grid(True)
    ax.legend()
    add_hover(fig, ax, [(line, lambda info: (
        tuple(line.get_xydata()[info["ind"][0]]),
        f"{by_hour.index[info['ind'][0]]}:00\nPM2.5 {by_hour.iloc[info['ind'][0]]} µg/m³"))])
    finish(fig, "q3_time_of_day.png")


def q4_trend(w, summary):
    print("\n=== Q4. How does the AQI change from day to day in the worst 3 cities? ===")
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
    lines = []
    for city in top3:
        (line,) = ax.plot(daily.index, daily[city], "o-", label=city)
        lines.append((line, city))
    ax.set(title="Q4: Daily average US AQI, 3 worst cities", xlabel="day", ylabel="US AQI")
    ax.tick_params(axis="x", rotation=30)
    ax.grid(True)
    ax.legend()
    add_hover(fig, ax, [
        (line, lambda info, line=line, city=city: (
            tuple(line.get_xydata()[info["ind"][0]]),
            f"{city}\n{daily.index[info['ind'][0]]}\nAQI {daily[city].iloc[info['ind'][0]]}"))
        for line, city in lines
    ])
    finish(fig, "q4_daily_trend.png")


def q5_pm_relationship(w):
    print("\n=== Q5. Do PM2.5 and PM10 rise together? ===")
    both = w[["pm2_5", "pm10"]].dropna()
    r = both["pm2_5"].corr(both["pm10"])
    print(f"correlation PM2.5 vs PM10: {r:.2f}")
    print(f"FINDING: correlation is {r:.2f}, so they "
          f"{'rise and fall together' if r > 0.7 else 'do not move closely together'}.")

    fig, ax = plt.subplots(figsize=(6, 5), layout="constrained")
    points = ax.scatter(both["pm10"], both["pm2_5"], s=8, alpha=0.4)
    ax.set(title=f"Q5: PM2.5 vs PM10 (correlation {r:.2f})",
           xlabel="PM10 (µg/m³)", ylabel="PM2.5 (µg/m³)")
    ax.grid(True)
    add_hover(fig, ax, [(points, lambda info: (
        tuple(points.get_offsets()[info["ind"][0]]),
        f"{w.loc[both.index[info['ind'][0]], 'city']}, "
        f"{w.loc[both.index[info['ind'][0]], 'time']:%d %b %H:%M}\n"
        f"PM10 {both['pm10'].iloc[info['ind'][0]]:.0f}, PM2.5 {both['pm2_5'].iloc[info['ind'][0]]:.0f}"))])
    finish(fig, "q5_pm25_vs_pm10_scatter.png")


def main():
    w = get_data()
    q1_missing_values(w)
    summary = q2_worst_city(w)
    q3_time_of_day(w)
    q4_trend(w, summary)
    q5_pm_relationship(w)
    print("\nDone.")


if __name__ == "__main__":
    main()