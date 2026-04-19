"""Tests for health endpoints.

Reference: docs/specs/serving.md §11 (test_healthz, test_readyz_*)
"""

from fastapi.testclient import TestClient

from src.api.app import create_app

_client = TestClient(create_app())


class TestHealthz:
    def test_200(self) -> None:
        resp = _client.get("/healthz")
        assert resp.status_code == 200

    def test_body(self) -> None:
        resp = _client.get("/healthz")
        assert resp.json() == {"status": "ok"}


class TestReadyz:
    def test_200(self) -> None:
        resp = _client.get("/readyz")
        assert resp.status_code == 200

    def test_status_ok(self) -> None:
        data = _client.get("/readyz").json()
        assert data["status"] == "ok"

    def test_checks_present(self) -> None:
        data = _client.get("/readyz").json()
        assert "checks" in data
        checks = data["checks"]
        assert "qdrant" in checks
        assert "llm" in checks
        assert "redis" in checks


class TestMetrics:
    def test_200(self) -> None:
        resp = _client.get("/metrics")
        assert resp.status_code == 200

    def test_content_type_text(self) -> None:
        resp = _client.get("/metrics")
        assert "text/plain" in resp.headers["content-type"]
