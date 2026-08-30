from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    environment: str = "development"
    database_url: str = "postgresql+psycopg://keelfarms:keelfarms@localhost:5432/keelfarms"
    cors_origins: list[str] = ["http://localhost:5173"]

    quickbooks_client_id: str | None = None
    quickbooks_client_secret: str | None = None
    mobisoft_api_key: str | None = None


settings = Settings()
