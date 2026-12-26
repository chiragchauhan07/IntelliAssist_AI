from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    gemini_api_key: str = ""
    supabase_url: str = ""
    supabase_publishable_key: str = ""
    database_url: str = ""
    data_dir: Path = Path("data")
    environment: str = "development"

    model_config = SettingsConfigDict(
        hide_input_in_errors=True, env_file=".env", env_file_encoding="utf-8"
    )


settings = Settings()
