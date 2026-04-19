.PHONY: setup test evals integration test-cov lint fmt run-backend docker-up docker-down docker-build dev clean help

# ---------------------------------------------------------------------------
# Default target
# ---------------------------------------------------------------------------
help:
	@echo "itmo-a2a — AI Steam Game Finder"
	@echo ""
	@echo "  make setup        poetry install + copy .env.example -> .env (if missing)"
	@echo "  make test         Run unit tests (no LLM/Qdrant required)"
	@echo "  make evals        Run eval tests (requires LLM + Qdrant)"
	@echo "  make lint         ruff check + mypy"
	@echo "  make fmt          ruff format (in-place)"
	@echo "  make run-backend  Start backend on :8000 with hot-reload"
	@echo "  make docker-up    Start infra services (Qdrant, Redis, Langfuse, Prometheus)"
	@echo "  make docker-down  docker compose down"
	@echo "  make clean        docker compose down -v"
	@echo ""
	@echo "  Windows: run these commands in Git Bash or WSL"

# ---------------------------------------------------------------------------
# Dev setup
# ---------------------------------------------------------------------------
setup:
	poetry install
	@if [ ! -f .env ]; then cp .env.example .env; echo "Created .env from .env.example — fill in LLM_PRIMARY_URL"; fi

# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------
test:
	poetry run pytest -m "not evals and not integration" --tb=short

evals:
	poetry run pytest -m evals --tb=short

integration:
	poetry run pytest -m integration --tb=short

test-cov:
	poetry run pytest -m "not evals and not integration" --cov=src --cov-report=term-missing --tb=short

# ---------------------------------------------------------------------------
# Code quality
# ---------------------------------------------------------------------------
lint:
	poetry run ruff check src/ tests/
	poetry run mypy src/

fmt:
	poetry run ruff format src/ tests/
	poetry run ruff check --fix src/ tests/

# ---------------------------------------------------------------------------
# Run
# ---------------------------------------------------------------------------
run-backend:
	poetry run uvicorn src.api.app:create_app --factory --reload --host 0.0.0.0 --port 8000

# ---------------------------------------------------------------------------
# Docker
# ---------------------------------------------------------------------------
docker-up:
	docker compose up -d qdrant redis langfuse langfuse-db prometheus

docker-down:
	docker compose down

docker-build:
	docker compose build backend

dev:
	docker compose up -d qdrant redis langfuse langfuse-db
	$(MAKE) run-backend

# ---------------------------------------------------------------------------
# Cleanup
# ---------------------------------------------------------------------------
clean:
	docker compose down -v
