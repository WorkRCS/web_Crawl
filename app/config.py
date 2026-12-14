from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    mongodb_uri: str = "mongodb://localhost:27017"
    mongodb_db: str = "webcrawl"
    api_key: str = ""
    user_agent: str = "WebCrawlBot/0.1 (+https://github.com/WorkRCS/web_Crawl)"
    request_timeout_seconds: float = 20.0
    domain_delay_seconds: float = 1.0
    max_response_bytes: int = 5_000_000
    max_text_chars: int = 750_000
    max_links_per_page: int = 200
    max_redirects: int = 5
    worker_poll_seconds: float = 2.0
    worker_max_retries: int = 3
    allow_private_networks: bool = False
    enable_playwright: bool = False
    playwright_min_text_chars: int = 500


@lru_cache
def get_settings() -> Settings:
    return Settings()


settings = get_settings()
