import os
from dataclasses import dataclass, field


def _int(name: str, default: int) -> int:
    try:
        return int(os.environ.get(name, default))
    except ValueError:
        return default


@dataclass
class Settings:
    search_provider: str = field(default_factory=lambda: os.environ.get("SEARCH_PROVIDER", "searxng").lower())
    searxng_url: str = field(default_factory=lambda: os.environ.get("SEARXNG_URL", "http://localhost:8080"))
    brave_api_key: str = field(default_factory=lambda: os.environ.get("BRAVE_API_KEY", ""))
    tavily_api_key: str = field(default_factory=lambda: os.environ.get("TAVILY_API_KEY", ""))
    serpapi_api_key: str = field(default_factory=lambda: os.environ.get("SERPAPI_API_KEY", ""))
    default_provincia: str = field(default_factory=lambda: os.environ.get("DEFAULT_PROVINCIA", "Salta"))
    db_path: str = field(default_factory=lambda: os.environ.get("DB_PATH", "data/buscador.db"))
    api_key: str = field(default_factory=lambda: os.environ.get("API_KEY", ""))
    rate_limit_per_min: int = field(default_factory=lambda: _int("RATE_LIMIT_PER_MIN", 30))
    max_web_queries: int = field(default_factory=lambda: _int("MAX_WEB_QUERIES", 4))
    max_pages: int = field(default_factory=lambda: _int("MAX_PAGES", 12))
    cache_ttl_min: int = field(default_factory=lambda: _int("CACHE_TTL_MIN", 60))
    auto_refresh_hours: int = field(default_factory=lambda: _int("AUTO_REFRESH_HOURS", 0))
    auto_refresh_top: int = field(default_factory=lambda: _int("AUTO_REFRESH_TOP", 20))
    min_catalog_hits: int = field(default_factory=lambda: _int("MIN_CATALOG_HITS", 5))
    user_agent: str = "buscador-productos-ar/1.0 (+https://github.com/Maurezg7/buscador-productos-ar)"
