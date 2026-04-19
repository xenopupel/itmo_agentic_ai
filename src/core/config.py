"""Application settings.

Priority: environment variables > .env file > defaults.
YAML config (config/config.yaml) provides a separate namespace for static
non-secret values (prompts paths, sanitizer limits, rank weights, etc.).

Usage:
    from src.core.config import get_settings, get_yaml_config

    settings = get_settings()        # env-backed Settings singleton
    yaml_cfg = get_yaml_config()     # yaml-backed YamlConfig singleton
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml
from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

from src.core.types import FallbackMode, LogLevel

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

_PROJECT_ROOT = Path(__file__).parents[2]


def _load_yaml(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    with open(path) as f:
        return yaml.safe_load(f) or {}


# ---------------------------------------------------------------------------
# Environment-backed settings (serving.md §2)
# ---------------------------------------------------------------------------


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        case_sensitive=False,
        extra="ignore",
    )

    # LLM
    llm_primary_url: str = "http://llm-server:8080/v1"
    llm_primary_model: str = "qwen3.5-4b"
    llm_fallback_url: str = "https://api.openai.com/v1"
    llm_fallback_model: str = "gpt-4o-mini"
    llm_fallback_mode: FallbackMode = "mock"
    openai_api_key: SecretStr | None = None

    # External services
    qdrant_url: str = "http://qdrant:6333"
    redis_url: str = "redis://redis:6379/0"
    langfuse_url: str = "http://langfuse:3000"
    langfuse_public_key: SecretStr | None = None
    langfuse_secret_key: SecretStr | None = None

    # Pipeline thresholds
    request_deadline_s: int = 35
    dead_game_online_threshold: int = 20
    min_results_per_ladder_step: int = 5
    steam_store_rate_limit_rps: float = 2.0
    steam_web_rate_limit_rps: float = 5.0
    llm_concurrency_global: int = 4
    explainer_parallel: int = 4
    request_max_tokens: int = 25_000

    # Feature flags
    enable_relevance_filter: bool = True
    enable_explainer: bool = True
    enable_online_filter: bool = True
    enable_sse: bool = True

    # Observability
    log_level: LogLevel = "INFO"
    prometheus_enabled: bool = True
    langfuse_enabled: bool = True

    # Populated by get_settings() — not read from env
    yaml_config: dict[str, Any] = Field(default_factory=dict, exclude=True)


@lru_cache
def get_settings() -> Settings:
    s = Settings()
    s.yaml_config = _load_yaml(_PROJECT_ROOT / "config" / "config.yaml")
    return s


# ---------------------------------------------------------------------------
# YAML-backed static config (serving.md §3)
# ---------------------------------------------------------------------------


class SanitizerConfig:
    def __init__(self, raw: dict[str, Any]) -> None:
        self.short_description_max_chars: int = raw.get("short_description_max_chars", 500)
        self.about_the_game_max_chars: int = raw.get("about_the_game_max_chars", 4000)


class InputGuardrailConfig:
    def __init__(self, raw: dict[str, Any]) -> None:
        self.max_query_length: int = raw.get("max_query_length", 500)
        self.blocked_categories: list[str] = raw.get(
            "blocked_categories", ["hate", "nsfw_real_people", "injection"]
        )


class RankWeights:
    def __init__(self, raw: dict[str, Any]) -> None:
        self.tag_match: float = raw.get("tag_match", 0.5)
        self.online_normalized: float = raw.get("online_normalized", 0.3)
        self.reviews: float = raw.get("reviews", 0.2)


class YamlConfig:
    def __init__(self, raw: dict[str, Any]) -> None:
        self.prompts: dict[str, str] = raw.get("prompts", {})
        self.sanitizer = SanitizerConfig(raw.get("sanitizer", {}))
        self.input_guardrail = InputGuardrailConfig(raw.get("input_guardrail", {}))
        self.rank_weights = RankWeights(raw.get("rank_weights", {}))
        self.dead_game_threshold_by_genre: dict[str, int] = raw.get(
            "dead_game_threshold_by_genre", {"default": 20}
        )


@lru_cache
def get_yaml_config() -> YamlConfig:
    raw = _load_yaml(_PROJECT_ROOT / "config" / "config.yaml")
    return YamlConfig(raw)
