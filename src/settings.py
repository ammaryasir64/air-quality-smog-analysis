"""
settings.py

Reads the API key from the .env file with pydantic-settings.
The key is never written in the code and .env is never committed (see .gitignore).

.env file (next to main.py):
    OPENWEATHER_API_KEY=your_key_here

The Supabase lines are optional (only for `python main.py --supabase`).
"""

from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

PROJECT_ROOT = Path(__file__).resolve().parent.parent


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=PROJECT_ROOT / ".env", extra="ignore")

    openweather_api_key: str          # required: Settings() fails if it is missing
    supabase_url: str | None = None   # optional
    supabase_key: str | None = None   # optional