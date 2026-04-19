"""Tests for RequestState serialization and field contracts.

Reference: docs/specs/memory.md §6 (test_request_state_roundtrip)
"""

import json

from src.core.state import AnalyzerResult, DegradedFlag, GameCandidate, QueryFilters, RequestState
from src.core.sse_channel import NullChannel


class TestRequestStateMinimal:
    def test_minimal_construction(self) -> None:
        s = RequestState(request_id="req-1", raw_query="coop games")
        assert s.request_id == "req-1"
        assert s.raw_query == "coop games"
        assert s.session_id is None
        assert s.degraded == []
        assert s.warnings == []

    def test_model_dump_json_roundtrip(self) -> None:
        s = RequestState(request_id="req-1", raw_query="test query")
        serialised = s.model_dump_json()
        data = json.loads(serialised)
        assert data["request_id"] == "req-1"
        assert data["raw_query"] == "test query"

    def test_sse_channel_excluded_from_serialisation(self) -> None:
        channel = NullChannel()
        s = RequestState(request_id="req-1", raw_query="test", sse_channel=channel)
        data = s.model_dump()
        assert "sse_channel" not in data

    def test_sse_channel_excluded_from_json(self) -> None:
        channel = NullChannel()
        s = RequestState(request_id="req-1", raw_query="test", sse_channel=channel)
        raw_json = s.model_dump_json()
        assert "sse_channel" not in raw_json


class TestRequestStateWithChannel:
    def test_with_channel_attaches(self) -> None:
        s = RequestState(request_id="req-1", raw_query="test")
        assert s.sse_channel is None
        channel = NullChannel()
        s2 = s.with_channel(channel)
        assert s2.sse_channel is channel

    def test_with_channel_leaves_original_unchanged(self) -> None:
        s = RequestState(request_id="req-1", raw_query="test")
        _ = s.with_channel(NullChannel())
        assert s.sse_channel is None


class TestRequestStateDegradedFlags:
    def test_degraded_flags_serialised(self) -> None:
        flag = DegradedFlag(code="timeout", reason="35s exceeded", node="explainer")
        s = RequestState(request_id="req-1", raw_query="test", degraded=[flag])
        data = json.loads(s.model_dump_json())
        assert len(data["degraded"]) == 1
        assert data["degraded"][0]["code"] == "timeout"
        assert data["degraded"][0]["node"] == "explainer"

    def test_multiple_flags(self) -> None:
        flags = [
            DegradedFlag(code="llm_fallback", reason="primary timeout", node="query_analyzer"),
            DegradedFlag(code="online_unavailable", reason="circuit open", node="enricher"),
        ]
        s = RequestState(request_id="req-1", raw_query="test", degraded=flags)
        assert len(s.degraded) == 2


class TestRequestStateAnalyzerResult:
    def test_analyzer_result_embedded(self) -> None:
        result = AnalyzerResult(
            phrases=["coop", "strategy"],
            filters=QueryFilters(release_year_min=2020),
            sort="reviews_desc",
        )
        s = RequestState(request_id="req-1", raw_query="coop strategy 2020+")
        s.analyzer_result = result
        data = s.model_dump()
        assert data["analyzer_result"]["phrases"] == ["coop", "strategy"]
        assert data["analyzer_result"]["sort"] == "reviews_desc"
