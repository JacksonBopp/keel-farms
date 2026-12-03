from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    environment: str = "development"
    database_url: str = "postgresql+psycopg://keelfarms:keelfarms@localhost:5432/keelfarms"
    cors_origins: list[str] = ["http://localhost:5173", "http://127.0.0.1:5173"]
    local_only: bool = False

    quickbooks_client_id: str | None = None
    quickbooks_client_secret: str | None = None
    quickbooks_redirect_uri: str | None = None
    quickbooks_realm_id: str | None = None
    mobisoft_api_key: str | None = None

    # Local LLM (Ollama) for the dashboard summary chatbot -- runs on
    # infrastructure the team controls so account data never goes to a
    # third-party AI API.
    ollama_base_url: str = "http://localhost:11434"
    ollama_model: str = "llama3.2:3b"

    # Self-hosted OSRM for real driving distances (see docker-compose.yml
    # and scripts/prepare_osrm_data.sh). Routing falls back to straight-
    # line distance if this isn't reachable, so it's not a hard
    # dependency for teammates who haven't set it up yet.
    osrm_base_url: str = "http://localhost:5001"

    # Whether this server accepts data from files and outside sources
    # (Mobisoft uploads, route-sheet imports, data-source uploads). Unset:
    # only when the database is local -- so the public demo, whose database
    # is hosted, can't be fed real records by anyone with its URL. Keep
    # imports disabled on the publicly hosted synthetic demonstration.
    allow_data_imports: bool | None = None


settings = Settings()
