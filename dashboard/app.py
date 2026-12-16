"""
dashboard/app.py

Air Quality & Smog Analysis dashboard (Streamlit), plain dark-blue design, left icon sidebar.

Pages: Home, Air Quality Analytics, Live Monitoring (map, AQI categories, table), Historical Data, Health Advisory.

Charts: only the EDA questions of src/eda.py (Q2 to Q5), drawn with Streamlit's own charts
(st.bar_chart, st.line_chart, st.scatter_chart). Hover shows the values, drag pans, scroll zooms.
Every chart is on one page only.

Data: ALL of it comes live from Supabase (read-only key SUPABASE_ANON_KEY). The CSV files are not used.
  openweather_current_air_quality : latest stored reading per city
  openweather_air_quality         : hourly rows (past hours and the 4-day model forecast)

Source: OpenWeather Air Pollution API (SILAM model). Values are MODEL-BASED ESTIMATES, not
ground-station readings. us_aqi_calc is a US AQI calculated by our ETL from PM2.5 and PM10.
No number on this dashboard is invented.

Run:  python -m streamlit run dashboard/app.py
"""

import os
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import streamlit as st

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "dashboard"))
import config  # noqa: E402
import theme  # noqa: E402

st.set_page_config(page_title="Pakistan Air Quality", page_icon=":material/air:", layout="wide",
                   initial_sidebar_state="expanded")
theme.inject_theme()

CACHE_SECONDS = 900  # data is cached for 15 minutes

# ------------------------------------------------------------ loading screen (chasing squares)
# Shown ONLY when the dashboard is opened (first run of the session). It is removed at the very END of
# the script (last lines of this file). Clicking another page later does not show it again.
first_open = not st.session_state.get("ready", False)
loader_slot = st.empty()
if first_open:
    loader_slot.markdown(theme.loader_html(), unsafe_allow_html=True)

import pandas as pd  # noqa: E402
from dotenv import load_dotenv  # noqa: E402
from supabase import create_client  # noqa: E402

load_dotenv(ROOT / ".env")

# chart boxes (a container whose key starts with "chart_")
st.markdown(
    "<style>[class*='st-key-chart_']{background:#050b16;border:1px solid rgba(148,163,184,.16);"
    "border-radius:16px;padding:16px 18px 6px 18px;}"
    "[data-testid='stMain'] [data-stale='true']{display:none !important;}"
    "[class*='st-key-map_preload']{position:fixed;left:-3000px;top:0;width:900px;}"
    "[data-testid='stSkeleton']{display:none !important;}</style>", unsafe_allow_html=True)

LOCAL_TZ = config.TIMEZONE
CURRENT_TABLE = "openweather_current_air_quality"
HOURLY_TABLE = "openweather_air_quality"
HOURLY_COLUMNS = "city,time,ow_aqi,us_aqi_calc," + ",".join(config.POLLUTANT_COLUMNS)
PAGE_SIZE = 1000      # Supabase returns at most 1000 rows per request
HISTORY_DAYS = 14     # same as: python main.py --days 14

PAGES = ["Home", "Air Quality Analytics", "Live Monitoring", "Historical Data", "Health Advisory"]
ICONS = ["home", "bar_chart", "sensors", "history", "favorite"]
POLLUTANTS = [("pm2_5", "PM2.5"), ("pm10", "PM10"), ("carbon_monoxide", "Carbon Monoxide (CO)"),
              ("sulphur_dioxide", "Sulphur Dioxide (SO₂)"), ("nitrogen_dioxide", "Nitrogen Dioxide (NO₂)"),
              ("ozone", "Ozone (O₃)")]
OW_LABELS = {1: "Good", 2: "Fair", 3: "Moderate", 4: "Poor", 5: "Very Poor"}
COLORS = {"Good": "#22c55e", "Moderate": "#eab308", "Unhealthy for Sensitive Groups": "#f97316",
          "Unhealthy": "#ef4444", "Very Unhealthy": "#a855f7", "Hazardous": "#9f1239", "No data": "#94a3b8"}
ORDER = list(COLORS)[:-1]
RANGES = {
    "Good": "0 to 50",
    "Moderate": "51 to 100",
    "Unhealthy for Sensitive Groups": "101 to 150",
    "Unhealthy": "151 to 200",
    "Very Unhealthy": "201 to 300",
    "Hazardous": "301 and above",
}
ADVICE = {
    "Good": "Air quality is satisfactory. Normal outdoor activity is fine.",
    "Moderate": "Acceptable for most people. Unusually sensitive people may limit long outdoor exertion.",
    "Unhealthy for Sensitive Groups": "Children, older adults and people with heart or lung disease should reduce prolonged outdoor exertion.",
    "Unhealthy": "Everyone may feel effects. Sensitive groups should avoid outdoor exertion; others should limit it.",
    "Very Unhealthy": "Health alert. Avoid outdoor activity; sensitive groups should stay indoors.",
    "Hazardous": "Emergency conditions. Everyone should avoid outdoor exertion.",
}
BLUE, PURPLE, ORANGE = "#38bdf8", "#a78bfa", "#f59e0b"


# ------------------------------------------------------------ data from Supabase
def get_setting(name):
    try:
        if name in st.secrets:
            return str(st.secrets[name]).strip()
    except Exception:
        pass
    value = os.getenv(name)
    return value.strip() if value else None


@st.cache_resource
def get_client():
    url, key = get_setting("SUPABASE_URL"), get_setting("SUPABASE_ANON_KEY")
    if not url or not key:
        raise RuntimeError("SUPABASE_URL or SUPABASE_ANON_KEY is missing")
    return create_client(url, key)


@st.cache_data(ttl=CACHE_SECONDS, show_spinner=False)
def load_current():
    """The latest stored reading per city (one small table, one request)."""
    df = pd.DataFrame(get_client().table(CURRENT_TABLE).select("*").execute().data)
    if df.empty:
        return df
    df = df[df["city"].isin(config.CITIES)].copy()
    if df.empty:
        return df
    df["fetched_at"] = pd.to_datetime(df["fetched_at"], utc=True).dt.tz_convert(LOCAL_TZ)
    df["time"] = pd.to_datetime(df["time"])
    df["province"] = df["city"].map(lambda c: config.CITIES[c][2])
    df["latitude"] = df["city"].map(lambda c: config.CITIES[c][0])
    df["longitude"] = df["city"].map(lambda c: config.CITIES[c][1])
    return df.reset_index(drop=True)


@st.cache_data(ttl=CACHE_SECONDS, show_spinner=False)
def load_hourly_all():
    """Hourly rows of the 8 cities: last 14 days plus the forecast (about 3,500 rows = 4 requests).
    Every page and city switch then works on this table, with no new database call."""
    client = get_client()
    since = (pd.Timestamp.now(tz=LOCAL_TZ).tz_localize(None) - pd.Timedelta(days=HISTORY_DAYS)
             ).strftime("%Y-%m-%d %H:%M:%S")
    started = time.time()

    def one_page(start):
        # order by (city, time): both together are unique, so paging never skips or repeats a row
        return (client.table(HOURLY_TABLE).select(HOURLY_COLUMNS).in_("city", list(config.CITIES))
                .gte("time", since).order("city").order("time")
                .range(start, start + PAGE_SIZE - 1).execute().data)

    # all pages are requested at the same time (6 x 1000 rows is more than we ever have), not one after another
    with ThreadPoolExecutor(max_workers=6) as pool:
        pages = list(pool.map(one_page, range(0, 6 * PAGE_SIZE, PAGE_SIZE)))
    rows = [row for page in pages for row in page]
    print(f"[dashboard] {len(rows)} hourly rows loaded in {time.time() - started:.1f} s")
    df = pd.DataFrame(rows, columns=HOURLY_COLUMNS.split(","))
    if not df.empty:
        df["time"] = pd.to_datetime(df["time"])
        for column in ["ow_aqi", "us_aqi_calc"] + config.POLLUTANT_COLUMNS:
            df[column] = pd.to_numeric(df[column], errors="coerce")
    return df


def load_hourly(city):
    allh = load_hourly_all()
    return allh if allh.empty else allh[allh["city"] == city].reset_index(drop=True)


@st.cache_data(ttl=CACHE_SECONDS, show_spinner=False)
def eda_window(hourly_all):
    """Same rule as src/eda.py: past hours only, one common time window for all cities."""
    if hourly_all.empty:
        return hourly_all
    now = pd.Timestamp.now(tz=LOCAL_TZ).tz_localize(None)
    past = hourly_all[hourly_all["time"] <= now]
    if past.empty:
        return past
    start = past.groupby("city")["time"].min().max()  # latest start of any city
    end = past.groupby("city")["time"].max().min()    # earliest end of any city
    return past[(past["time"] >= start) & (past["time"] <= end)].copy()


def category(v):
    if pd.isna(v):
        return "No data"
    for limit, name in [(50, "Good"), (100, "Moderate"), (150, "Unhealthy for Sensitive Groups"),
                        (200, "Unhealthy"), (300, "Very Unhealthy")]:
        if v <= limit:
            return name
    return "Hazardous"


def fmt(v, d=1):
    return "Data Not Available" if pd.isna(v) else f"{v:.{d}f}"


def fmt_time(ts):
    return "N/A" if pd.isna(ts) else ts.strftime("%d %b %Y, %I:%M %p")


def ow_text(v):
    if pd.isna(v):
        return "Data Not Available"
    return f"{int(v)} ({OW_LABELS.get(int(v), '?')})"


# ------------------------------------------------------------ EDA charts (Streamlit's own charts)
def draw(kind, data, **kwargs):
    """kind = 'bar', 'line' or 'scatter'. Hover shows values, drag pans, scroll zooms."""
    func = {"bar": st.bar_chart, "line": st.line_chart, "scatter": st.scatter_chart}[kind]
    try:
        func(data, width="stretch", **kwargs)
    except TypeError:  # older Streamlit
        func(data, use_container_width=True, **kwargs)


def forecast_chart(fut, city):
    """Hourly forecast line (interactive). The grey lines mark the AQI category limits."""
    df = pd.DataFrame({"Forecast US AQI": fut.set_index("time")["us_aqi_calc"]})
    colors = ["#a78bfa"]
    for limit in (50, 100, 150, 200, 300):
        if limit < fut["us_aqi_calc"].max() * 1.3:
            df[f"Limit {limit}"] = float(limit)
            colors.append("#64748b")
    st.caption(f"Hourly US AQI for {city}. Grey lines = AQI category limits.")
    with st.container(key="chart_forecast"):
        draw("line", df, color=colors, x_label="Time", y_label="US AQI (calculated)")


def city_summary(w):
    summary = w.groupby("city").agg(hours=("time", "count"), mean_aqi=("us_aqi_calc", "mean"),
                                    max_aqi=("us_aqi_calc", "max")).round(1)
    return summary.sort_values("mean_aqi", ascending=False)


def q2_ranking(w, summary):
    """Q2: which city has the worst air? One colour per AQI band."""
    worst, best = summary.index[0], summary.index[-1]
    finding = (f"{worst} is worst (mean AQI {summary.loc[worst, 'mean_aqi']}), "
               f"{best} is best ({summary.loc[best, 'mean_aqi']}).")
    present = [name for name in ORDER if name in set(summary["mean_aqi"].map(category))]
    wide = pd.DataFrame(0.0, index=summary.index, columns=present)  # one column per AQI band
    for city_name, value in summary["mean_aqi"].items():
        wide.loc[city_name, category(value)] = value
    draw("bar", wide, horizontal=True, color=[COLORS[name] for name in present], height=360)
    return finding


def q3_hour_of_day(w, summary=None):
    """Q3: at what time of day is the air worst?"""
    by_hour = w.groupby(w["time"].dt.hour)["pm2_5"].mean().round(1)
    worst, best = int(by_hour.idxmax()), int(by_hour.idxmin())
    finding = (f"PM2.5 is highest at {worst}:00 ({by_hour[worst]} µg/m³) and lowest at {best}:00 "
               f"({by_hour[best]} µg/m³), Pakistan time.")
    d = pd.DataFrame({"hour": by_hour.index.astype(int), "pm25": by_hour.values})
    draw("line", d, x="hour", y="pm25", color=BLUE, x_label="Hour of the day (Pakistan time)",
         y_label="Average PM2.5 (µg/m³)", height=360)
    return finding


def q4_trend(w, cities):
    """Q4: how does the AQI change from day to day? (default: the 3 worst cities)"""
    daily = (w[w["city"].isin(cities)].groupby([w["time"].dt.normalize(), "city"])["us_aqi_calc"]
             .mean().unstack().round(1))
    daily = daily[[c for c in cities if c in daily.columns]]  # keep the order of `cities`
    if daily.empty:
        raise ValueError("no complete data for the selected cities")
    peak_city = daily.max().idxmax()
    finding = (f"highest daily average: {daily.max().max()} ({peak_city}, "
               f"{daily[peak_city].idxmax():%Y-%m-%d}).")
    palette = [BLUE, PURPLE, ORANGE, "#22c55e", "#ef4444", "#eab308", "#f472b6", "#94a3b8"]
    draw("line", daily, color=palette[:daily.shape[1]], x_label="Day",
         y_label="Daily average US AQI", height=380)
    return finding


def q5_relationship(w, summary=None):
    """Q5: do PM2.5 and PM10 rise together? One colour per city."""
    both = w[["city", "pm2_5", "pm10"]].dropna()
    r = both["pm2_5"].corr(both["pm10"])
    finding = (f"correlation is {r:.2f}, so they "
               f"{'rise and fall together' if r > 0.7 else 'do not move closely together'}.")
    draw("scatter", both, x="pm10", y="pm2_5", color="city", x_label="PM10 (µg/m³)",
         y_label="PM2.5 (µg/m³)", height=380)
    return finding


# question -> (title, why the chart is needed)
EDA_INFO = {
    "q2": ("City Ranking by Average AQI",
           "A ranking answers the first question everybody asks. A bar chart compares cities side by "
           "side, the way air-quality sites rank cities by AQI. Longer bar = worse air; colours are the "
           "US AQI bands."),
    "q3": ("PM2.5 by Hour of the Day",
           "Pollution follows a daily rhythm (traffic, cooking, temperature). Grouping by hour shows when "
           "to avoid going out. Each point is the average PM2.5 of that hour over all cities."),
    "q4": ("Daily AQI Trend",
           "A time series shows trends and spikes that a single average hides. One line per city; "
           "drag to pan, scroll to zoom, hover for the exact day."),
    "q5": ("PM2.5 vs PM10",
           "A scatter plot shows the relationship between two measurements. If they move together, one "
           "source (smog, dust, smoke) probably drives both. Each dot is one city-hour, coloured by city."),
}


def eda_card(key, build):
    """One EDA question: title, chart, finding, and a 'Why this chart?' box."""
    title, why = EDA_INFO[key]
    with st.container(key=f"chart_{key}"):
        st.markdown(f"**{title}**")
        try:
            finding = build()
            st.caption(f"Finding: {finding}")
        except Exception as exc:  # one broken chart must not break the page
            st.warning(f"This chart could not be drawn: {exc}")
        with st.expander("About this chart"):
            st.markdown(why)


# ------------------------------------------------------------ navigation state
st.session_state.setdefault("page", PAGES[0])
st.session_state.setdefault("nav_open", False)


def toggle_nav():
    st.session_state.nav_open = not st.session_state.nav_open


def go_to(name):
    st.session_state.page = name


def nav_button(label, **kwargs):
    """Full-width button, so every sidebar box has the same size (works on old and new Streamlit)."""
    try:
        return st.button(label, width="stretch", **kwargs)
    except TypeError:
        return st.button(label, use_container_width=True, **kwargs)


# ------------------------------------------------------------ load data (the squares are still on screen)
try:
    current = load_current()
    if not current.empty:
        load_hourly_all()  # fetched now, behind the squares; later clicks are instant
except Exception as exc:
    loader_slot.empty()
    st.error(f"Could not load data from Supabase: {exc}")
    st.stop()

if current.empty:
    loader_slot.empty()
    st.warning("No data in the OpenWeather tables yet. Run the ETL pipeline first.")
    st.stop()

# ------------------------------------------------------------ sidebar: icon rail + menu button
st.markdown(theme.nav_css(st.session_state.nav_open), unsafe_allow_html=True)
open_ = st.session_state.nav_open
with st.sidebar:
    if open_:
        brand_col, toggle_col = st.columns([4, 1], vertical_alignment="center")
        brand_col.markdown(theme.sidebar_brand(True), unsafe_allow_html=True)
        with toggle_col:
            st.button(" ", icon=":material/menu:", key="nav_toggle", on_click=toggle_nav,
                      help="Close the menu")
    else:
        nav_button(" ", icon=":material/menu:", key="nav_toggle", on_click=toggle_nav,
                   help="Open the menu")
    for name, icon in zip(PAGES, ICONS):
        nav_button((name if open_ else " "), icon=f":material/{icon}:", key=f"nav_{name}",
                   on_click=go_to, args=(name,), help=name,
                   type="primary" if st.session_state.page == name else "secondary")
page = st.session_state.page if st.session_state.page in PAGES else PAGES[0]

# ------------------------------------------------------------ header: brand + LIVE badge, city selector
cities_sorted = sorted(config.CITIES)
head_a, head_b = st.columns([3, 2])
head_a.markdown(
    '<div class="brand"><span style="display:inline-flex;align-items:center;gap:10px">'
    + theme.logo_svg(30) + 'Pakistan Air Quality</span>'
    '<div class="live-row">'
    '<span class="live-pill"><i class="live-dot"></i>LIVE</span>'
    '</div></div>',
    unsafe_allow_html=True)
city = head_b.selectbox("City", cities_sorted,
                        index=cities_sorted.index("Lahore") if "Lahore" in cities_sorted else 0,
                        key="city", label_visibility="collapsed")

match = current[current["city"] == city]
if match.empty:
    st.warning(f"No stored reading for {city} yet.")
    st.stop()
row = match.iloc[0]
aqi_value = None if pd.isna(row["us_aqi_calc"]) else float(row["us_aqi_calc"])
cat = category(row["us_aqi_calc"])
color = COLORS[cat]

hourly_all = load_hourly_all()
window = eda_window(hourly_all)
summary = city_summary(window) if not window.empty else None


def city_map(height):
    """Map of the cities, dot colour = AQI category."""
    m = current.dropna(subset=["us_aqi_calc", "latitude", "longitude"]).copy()
    m["color"] = m["us_aqi_calc"].map(lambda v: COLORS[category(v)])
    m["size"] = 9000
    try:
        st.map(m, latitude="latitude", longitude="longitude", color="color", size="size", zoom=4.6, height=height)
    except TypeError:  # older Streamlit: no zoom / height argument
        st.map(m, latitude="latitude", longitude="longitude", color="color", size="size")


def pollutant_cards(cols_per_row=3):
    for i in range(0, len(POLLUTANTS), cols_per_row):
        cols = st.columns(cols_per_row)
        for col, (key, label) in zip(cols, POLLUTANTS[i:i + cols_per_row]):
            col.markdown(theme.glass_card(label, fmt(row[key]), "µg/m³",
                                          f"Model estimate for {city}"),
                         unsafe_allow_html=True)


# ------------------------------------------------------------ pages
if page == "Home":
    st.title("Air Quality and Smog Analysis")
    st.caption("Monitoring Pakistan's Air Quality • Understanding Smog • Model Forecasts")
    c1, right = st.columns([2, 2])
    hero = ('<div class="glass hero-glass">'
            f'<div>{theme.gauge_svg(aqi_value, "US AQI (calculated)", color)}</div>'
            '<div class="hero-text">'
            f'<div class="hero-title">{city}, {row["province"]}</div>'
            f'<div class="hero-cat" style="color:{color}">{cat}</div>'
            f'<div class="hero-sub">OpenWeather index: {ow_text(row["ow_aqi"])}</div></div></div>')
    c1.markdown(hero, unsafe_allow_html=True)
    top_row = right.columns(2)
    bottom_row = right.columns(2)
    top_row[0].markdown(theme.glass_card("PM2.5", fmt(row["pm2_5"]), "µg/m³",
                                         "Fine particles (model estimate)", "#38bdf8"),
                        unsafe_allow_html=True)
    top_row[1].markdown(theme.glass_card("PM10", fmt(row["pm10"]), "µg/m³",
                                         "Coarse particles (model estimate)", "#a78bfa"),
                        unsafe_allow_html=True)
    bottom_row[0].markdown(theme.glass_card("Nitrogen Dioxide (NO₂)", fmt(row["nitrogen_dioxide"]), "µg/m³",
                                            "Mostly from vehicles and burning fuel (model estimate)",
                                            "#22c55e"),
                           unsafe_allow_html=True)
    bottom_row[1].markdown(theme.glass_card("Ozone (O₃)", fmt(row["ozone"]), "µg/m³",
                                            "Forms when sunlight reacts with other pollutants (model estimate)",
                                            "#f59e0b"),
                           unsafe_allow_html=True)
    if window.empty:
        st.info("Data Not Available: no hourly records stored in the last 14 days.")
    else:
        left, right = st.columns(2)
        with left:
            eda_card("q3", lambda: q3_hour_of_day(window))
        with right:
            eda_card("q2", lambda: q2_ranking(window, summary))
    a, b = st.columns(2)
    a.markdown(theme.glass_card("Health advisory", cat, "",
                                ADVICE.get(cat, "No advisory available."), color), unsafe_allow_html=True)
    worst = current.dropna(subset=["us_aqi_calc"]).nlargest(3, "us_aqi_calc")
    txt = "<br>".join(f"{r.city}: US AQI {r.us_aqi_calc:.0f} ({category(r.us_aqi_calc)})"
                      for r in worst.itertuples())
    b.markdown(theme.glass_card("Highest US AQI right now (top 3)", f"{len(worst)} cities", "", txt, "#ef4444"),
               unsafe_allow_html=True)


elif page == "Air Quality Analytics":
    st.title("Air Quality Analytics")
    pollutant_cards()
    if window.empty:
        st.info("Data Not Available: no hourly records stored in the last 14 days.")
    else:
        eda_card("q5", lambda: q5_relationship(window))

elif page == "Live Monitoring":
    st.title("Live Monitoring")
    city_map(420)
    legend = "".join(
        f'<span style="display:inline-flex;align-items:center;gap:6px;margin-right:16px;font-size:.82rem;'
        f'color:#cbd5e1"><span style="width:11px;height:11px;border-radius:50%;background:{COLORS[n]}"></span>{n}</span>'
        for n in ORDER)
    st.markdown(f'<div style="margin:6px 0 14px 0">{legend}</div>', unsafe_allow_html=True)

    st.subheader("Cities by AQI category")
    counts = current["us_aqi_calc"].apply(category).value_counts().reindex(ORDER, fill_value=0)
    for start in range(0, len(ORDER), 3):
        cols = st.columns(3)
        for col, name in zip(cols, ORDER[start:start + 3]):
            n = int(counts[name])
            col.markdown(theme.glass_card(name, str(n), "city" if n == 1 else "cities",
                                          f"US AQI {RANGES[name]}", COLORS[name]), unsafe_allow_html=True)
    st.markdown(theme.glass_card(f"{city} AQI category", cat, f"US AQI {fmt(row['us_aqi_calc'], 0)}",
                                 ADVICE.get(cat, ""), color), unsafe_allow_html=True)

    st.subheader("All cities")
    t = current[["city", "province", "us_aqi_calc", "ow_aqi", "pm2_5", "pm10", "fetched_at"]].sort_values(
        "us_aqi_calc", ascending=False).copy()
    t["us_aqi_calc"] = t["us_aqi_calc"].astype("Int64")
    t["ow_aqi"] = t["ow_aqi"].astype("Int64")
    t["fetched_at"] = t["fetched_at"].dt.strftime("%d %b %I:%M %p")
    t.columns = ["City", "Province", "US AQI (calculated)", "OpenWeather index (1-5)",
                 "PM2.5 (µg/m³)", "PM10 (µg/m³)", "Fetched (PKT)"]
    table_html = t.to_html(index=False, border=0, na_rep="Data Not Available",
                           float_format=lambda v: f"{v:.1f}", classes="aq-table")
    st.markdown(
        "<style>.aq-table{width:100%;border-collapse:collapse;font-size:.85rem;color:#e2e8f0}"
        ".aq-table th{text-align:left;padding:8px 10px;color:#94a3b8;"
        "border-bottom:1px solid rgba(56,189,248,.25)}"
        ".aq-table td{padding:7px 10px;border-bottom:1px solid rgba(148,163,184,.1)}"
        ".aq-table tr:hover td{background:rgba(56,189,248,.08)}</style>",
        unsafe_allow_html=True,
    )
    st.markdown(
        '<div class="glass" style="overflow-x:auto">' + table_html.replace("\n", "") + "</div>",
        unsafe_allow_html=True,
    )

elif page == "Historical Data":
    st.title("Historical Data")
    if window.empty:
        st.info("Data Not Available: no stored history yet.")
    else:
        days = window["time"].dt.date.nunique()
        st.caption(f"Stored history: {days} day(s).")
        worst3 = list(summary.index[:3])
        picks = st.multiselect("Compare cities (default: the 3 worst)", sorted(config.CITIES), default=worst3)
        if not picks:
            st.info("Select at least one city.")
        else:
            eda_card("q4", lambda: q4_trend(window, picks))

    st.divider()
    st.subheader("Model Forecast")
    st.caption("Forecast hours supplied by OpenWeather (next 4 days).")
    hourly = load_hourly(city)
    hourly = hourly.dropna(subset=["us_aqi_calc"]) if not hourly.empty else hourly
    now = pd.Timestamp.now(tz=LOCAL_TZ).tz_localize(None)
    fut = hourly[hourly["time"] > now] if not hourly.empty else hourly
    if fut.empty:
        st.info("Data Not Available: no forecast hours stored for this city.")
    else:
        peak = fut.loc[fut["us_aqi_calc"].idxmax()]
        st.markdown(theme.glass_card(f"Highest forecast US AQI (calculated) for {city}", f"{peak['us_aqi_calc']:.0f}", "",
                                     f"At {fmt_time(peak['time'])} (PKT), from stored model forecast hours",
                                     COLORS[category(peak['us_aqi_calc'])]), unsafe_allow_html=True)
        forecast_chart(fut, city)

else:  # Health Advisory
    st.title("Health Advisory")
    st.caption("General guidance by US AQI category (US EPA scheme). It is not medical advice.")
    st.markdown(theme.glass_card(f"{city} right now", cat, f"US AQI {fmt(row['us_aqi_calc'], 0)}",
                                 ADVICE.get(cat, ""), color), unsafe_allow_html=True)
    for name in ORDER:
        st.markdown(theme.glass_card(name, RANGES[name], "US AQI range", ADVICE[name], COLORS[name]),
                    unsafe_allow_html=True)

# ------------------------------------------------------------ footer (Home page only)
if page == "Home":
    st.divider()
    st.info("**Data source:** OpenWeather Air Pollution API (SILAM atmospheric model). Values are model-based "
            "estimates, not direct ground-station measurements, and not guaranteed minute-by-minute live readings.")

# ------------------------------------------------------------ page is complete: remove the squares
if first_open:
    # Draw the map once, off-screen, behind the squares: Streamlit then has the map code and the map
    # tiles ready, so Live Monitoring opens at once later.
    with st.container(key="map_preload"):
        city_map(420)
    time.sleep(0.4)  # let the charts finish drawing behind the squares
    loader_slot.empty()
    st.session_state["ready"] = True
