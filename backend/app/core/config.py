from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    environment: str = "development"
    database_url: str = "postgresql+psycopg://keelfarms:keelfarms@localhost:5432/keelfarms"
    cors_origins: list[str] = ["http://localhost:5173"]

    quickbooks_client_id: str | None = None
    quickbooks_client_secret: str | None = None
    mobisoft_api_key: str | None = None

    # Local LLM (Ollama) for the dashboard summary chatbot -- runs on
    # infrastructure the team controls so account data never goes to a
    # third-party AI API.
    ollama_base_url: str = "http://localhost:11434"
    ollama_model: str = "llama3.2:3b"


settings = Settings()
