from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    gemini_api_key: str = ""
    key_encryption_secret: str = ""
    supabase_url: str = ""
    supabase_publishable_key: str = ""
    database_url: str = ""

    model_config = SettingsConfigDict(
        hide_input_in_errors=True, env_file=".env", env_file_encoding="utf-8"
    )


settings = Settings()
