"""
config.py

All fixed settings of the project in one place.

Data source: OpenWeather Air Pollution API (needs an API key)
https://openweathermap.org/api/air-pollution

NOTE: the values are MODEL-BASED ESTIMATES (OpenWeather uses the SILAM model),
not measurements from ground stations.
The API key is NOT here. It is read from the .env file (see settings.py).
"""

API_BASE_URL = "https://api.openweathermap.org/data/2.5/air_pollution"
TIMEZONE = "Asia/Karachi"  # the API gives UTC times, we convert them to this zone

# Request settings
TIMEOUT_SECONDS = 30
MAX_RETRIES = 3
WAIT_SECONDS = 5           # wait before a retry (5 s, then 10 s, ...)
PAUSE_BETWEEN_CALLS = 1.2  # free plan: 60 calls per minute

HISTORY_DAYS = 2           # days of history for a normal run
MAX_HISTORY_DAYS = 30

# 8 cities: name -> (latitude, longitude, province)
CITIES = {
    "Lahore": (31.5204, 74.3587, "Punjab"),
    "Rawalpindi": (33.5651, 73.0169, "Punjab"),
    "Faisalabad": (31.4504, 73.1350, "Punjab"),
    "Multan": (30.1575, 71.5249, "Punjab"),
    "Karachi": (24.8607, 67.0011, "Sindh"),
    "Peshawar": (34.0151, 71.5249, "Khyber Pakhtunkhwa"),
    "Quetta": (30.1798, 66.9750, "Balochistan"),
    "Islamabad": (33.6844, 73.0479, "Islamabad Capital Territory"),
}

# The six pollutants we keep: API name -> column name (all in ug/m3).
# The API also sends NO and NH3; we do not use them.
POLLUTANTS = {
    "pm2_5": "pm2_5",
    "pm10": "pm10",
    "co": "carbon_monoxide",
    "so2": "sulphur_dioxide",
    "no2": "nitrogen_dioxide",
    "o3": "ozone",
}
POLLUTANT_COLUMNS = list(POLLUTANTS.values())