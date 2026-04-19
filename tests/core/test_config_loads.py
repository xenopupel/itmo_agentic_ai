"""Tests for Settings and YamlConfig loading.

Reference: docs/specs/serving.md §11 (test_config_loads, test_feature_flag_override)
"""

import pytest
from src.core.config import Settings, get_yaml_config


class TestSettingsDefaults:
    def test_loads_with_defaults(self) -> None:
        s = Settings()
        assert s.request_deadline_s == 35
        assert s.llm_fallback_mode == "mock"
        assert s.llm_primary_model == "qwen3.5-4b"

    def test_feature_flags_enabled_by_default(self) -> None:
        s = Settings()
        assert s.enable_relevance_filter is True
        assert s.enable_explainer is True
        assert s.enable_online_filter is True
        assert s.enable_sse is True

    def test_thresholds(self) -> None:
        s = Settings()
        assert s.dead_game_online_threshold == 20
        assert s.min_results_per_ladder_step == 5
        assert s.llm_concurrency_global == 4
        assert s.explainer_parallel == 4
        assert s.request_max_tokens == 25_000

    def test_log_level_default(self) -> None:
        s = Settings()
        assert s.log_level == "INFO"


class TestSettingsEnvOverride:
    def test_request_deadline_override(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("REQUEST_DEADLINE_S", "60")
        s = Settings()
        assert s.request_deadline_s == 60

    def test_feature_flag_disable(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("ENABLE_EXPLAINER", "0")
        s = Settings()
        assert s.enable_explainer is False

    def test_log_level_override(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("LOG_LEVEL", "DEBUG")
        s = Settings()
        assert s.log_level == "DEBUG"

    def test_llm_url_override(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("LLM_PRIMARY_URL", "http://mylan:8080/v1")
        s = Settings()
        assert s.llm_primary_url == "http://mylan:8080/v1"


class TestYamlConfig:
    def test_yaml_loads(self) -> None:
        cfg = get_yaml_config()
        assert cfg.sanitizer.short_description_max_chars == 500
        assert cfg.sanitizer.about_the_game_max_chars == 4000

    def test_rank_weights(self) -> None:
        cfg = get_yaml_config()
        assert cfg.rank_weights.tag_match == pytest.approx(0.5)
        assert cfg.rank_weights.online_normalized == pytest.approx(0.3)
        assert cfg.rank_weights.reviews == pytest.approx(0.2)

    def test_genre_thresholds(self) -> None:
        cfg = get_yaml_config()
        assert cfg.dead_game_threshold_by_genre["default"] == 20
        assert cfg.dead_game_threshold_by_genre["multiplayer"] == 50

    def test_prompts_paths_present(self) -> None:
        cfg = get_yaml_config()
        assert "query_analyzer" in cfg.prompts
        assert cfg.prompts["query_analyzer"].endswith(".md")

    def test_input_guardrail(self) -> None:
        cfg = get_yaml_config()
        assert cfg.input_guardrail.max_query_length == 500
        assert "injection" in cfg.input_guardrail.blocked_categories
