"""Every environment variable the app reads, typed and in one place."""

from functools import lru_cache

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    # Blank lines in .env mean "not set", so defaults still apply.
    model_config = SettingsConfigDict(env_file=".env", extra="ignore", env_ignore_empty=True)

    # AI. The small model routes and chats; the large one writes itineraries.
    groq_api_key: SecretStr | None = None
    groq_model: str = "openai/gpt-oss-20b"
    groq_planner_model: str = "openai/gpt-oss-120b"
    groq_base_url: str | None = None
    # Prompt plus reserved output for one request. 8000 fits Groq's free tier; raise it on a paid plan.
    groq_request_tokens: int = 8000

    # Optional extras. Everything else uses keyless public data.
    tavily_api_key: SecretStr | None = None
    aviationstack_api_key: SecretStr | None = None

    # Wikipedia and Wikivoyage allow more requests when this names a contact, for example
    # "my-travel-app/1.0 (me@example.com)". It is sent to every public data source.
    http_user_agent: str = "travel-planner/1.0"

    # Storage. Without DATABASE_URL trips live in memory until restart.
    database_url: str | None = None
    redis_url: str | None = None
    cache_enabled: bool = True
    database_pool_size: int = 10
    auto_migrate: bool = True
    # Encrypts the Groq key a visitor saves in their browser. Set it to any long random text so
    # those keys survive restarts and work across several servers.
    session_secret: SecretStr | None = None

    # Guard rails
    max_trip_days: int = 14
    max_message_chars: int = 2000
    runs_per_window: int = 20
    rate_window_seconds: int = 600
    # Most runs per day, across all visitors, on the server's own Groq key. 0 means no cap.
    site_runs_per_day: int = 0
    run_timeout_seconds: int = 420

    # Server
    host: str = "127.0.0.1"
    port: int = 8000
    reload: bool = False
    cors_origins: str = ""
    cookie_secure: bool = False
    trust_proxy_headers: bool = False
    log_level: str = "INFO"
    log_json: bool = False

    @property
    def cors_origin_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]

    @property
    def database_dsn(self) -> str | None:
        """Managed Postgres expects TLS, so require it unless told otherwise."""
        url = self.database_url
        if url and "sslmode=" not in url:
            url += ("&" if "?" in url else "?") + "sslmode=require"
        return url


@lru_cache
def get_settings() -> Settings:
    return Settings()
