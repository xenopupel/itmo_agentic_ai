# Spec: Serving, Config, Deployment

Деплой PoC: всё в docker-compose, одной командой на dev-машине с GPU.

Архитектурный контекст — [`../system-design.md`](../system-design.md) §9.

## 0. Стек

| Сервис | Образ / исполняемое | Порт | Назначение |
|---|---|---|---|
| `frontend` | `python:3.11` + streamlit | 8501 | UI демо |
| `backend` | `python:3.11` + fastapi + langgraph | 8000 | Граф, API, SSE |
| `llm-server` | `vllm/vllm-openai:latest` | 8080 | Qwen3-4B-AWQ-Int4, OpenAI-совместимый |
| `qdrant` | `qdrant/qdrant:latest` | 6333 | Векторный индекс тегов |
| `redis` | `redis:7-alpine` | 6379 | Кеш Steam + session state |
| `langfuse-db` | `postgres:16` | (internal) | БД Langfuse |
| `langfuse` | `langfuse/langfuse:latest` | 3000 | Трейсы LLM |
| `prometheus` (опц.) | `prom/prometheus` | 9090 | Scrape `/metrics` |

Все сервисы — в одной docker network `itmo_a2a`.

## 1. Запуск

```bash
# однократно
make setup                  # pull образов, build tag index, smoke-тест

# рабочий цикл
docker compose up -d llm-server qdrant redis langfuse
docker compose up backend frontend
```

Make-цели (`Makefile`):

| Цель | Что делает |
|---|---|
| `make setup` | pull всех образов, `scripts/build_tag_index.py`, smoke LLM-вызов |
| `make test` | `pytest -m "not evals"` |
| `make evals` | `pytest -m evals` (требует LLM-server, Qdrant) |
| `make fixtures` | `scripts/refresh_steam_fixtures.py` — обновление реальных ответов |
| `make lint` | `ruff check . && mypy src/` |
| `make fmt` | `ruff format .` |
| `make clean` | `docker compose down -v` |

## 2. Переменные окружения (`.env.example`)

### LLM

```
LLM_PRIMARY_URL=http://llm-server:8080/v1
LLM_PRIMARY_MODEL=qwen3-4b-awq-int4
LLM_FALLBACK_URL=https://api.openai.com/v1
LLM_FALLBACK_MODEL=gpt-4o-mini
LLM_FALLBACK_MODE=mock               # mock | real
OPENAI_API_KEY=
```

### Внешние сервисы

```
QDRANT_URL=http://qdrant:6333
REDIS_URL=redis://redis:6379/0
LANGFUSE_URL=http://langfuse:3000
LANGFUSE_PUBLIC_KEY=
LANGFUSE_SECRET_KEY=
```

### Пороги пайплайна

```
REQUEST_DEADLINE_S=35
DEAD_GAME_ONLINE_THRESHOLD=20
MIN_RESULTS_PER_LADDER_STEP=5
STEAM_STORE_RATE_LIMIT_RPS=2
STEAM_WEB_RATE_LIMIT_RPS=5
LLM_CONCURRENCY_GLOBAL=4
EXPLAINER_PARALLEL=4
REQUEST_MAX_TOKENS=25000
```

### Feature flags

```
ENABLE_RELEVANCE_FILTER=1
ENABLE_EXPLAINER=1
ENABLE_ONLINE_FILTER=1
ENABLE_SSE=1
```

### Observability

```
LOG_LEVEL=INFO
PROMETHEUS_ENABLED=1
LANGFUSE_ENABLED=1
```

ENV **перегружает** значения из `config/config.yaml` (§3).

## 3. `config/config.yaml`

Значения, которые редко меняются и удобнее держать в yaml (промпты, словари, таблицы):

```yaml
prompts:
  query_analyzer: prompts/query_analyzer.md
  tag_selector: prompts/tag_selector.md
  relevance_filter: prompts/relevance_filter.md
  explainer: prompts/explainer.md

sanitizer:
  short_description_max_chars: 500
  about_the_game_max_chars: 4000

input_guardrail:
  max_query_length: 500
  blocked_categories: [hate, nsfw_real_people, injection]

rank_weights:
  tag_match: 0.5
  online_normalized: 0.3
  reviews: 0.2

dead_game_threshold_by_genre:
  default: 20
  multiplayer: 50
  singleplayer: 5
```

## 4. Секреты

- Только через `.env` локально; в репозиторий не попадают (governance R11).
- Pre-commit hook `detect-secrets` + `gitleaks` блокирует commit при обнаружении.
- Для прод-деплоя (вне scope PoC) — secret manager (AWS SM / Vault).

## 5. Версионирование

| Артефакт | Где хранится версия | Попадает в трейс? |
|---|---|---|
| LLM-модель (primary/fallback) | ENV | да (атрибут `llm_model` на каждом llm_call) |
| Промпты | git-хеш каталога `prompts/` | да (`prompts_version`) |
| `data/steam_tags.json` | sha256 в `tag_index.version` (Qdrant payload) | да (`tag_index_version`) |
| Код backend | git-хеш при сборке образа (через build arg) | да (`backend_version`) |

Каждый trace содержит все 4 версии — запрос воспроизводится точно по `request_id`.

## 6. Startup sequence

Порядок важен: backend зависит от Qdrant/Redis/LLM:

1. `qdrant`, `redis`, `langfuse-db` (параллельно).
2. `langfuse` — ждёт `langfuse-db`.
3. `llm-server` — vLLM warm-up ~40с (загрузка весов, prefill CUDA).
4. `backend` — wait-for-it на зависимости, затем `scripts/bootstrap.py`:
   - Версия `tag_index`: sha256 `data/steam_tags.json` vs `payload.source_version` в Qdrant. При расхождении — `scripts/build_tag_index.py`.
   - Smoke LLM: 1 вызов с фиксированным промптом → должен вернуть ожидаемую строку. При фейле — backend стартует в degraded-режиме (все LLM-ноды идут на fallback), warn.
   - Регистрация fallback-адаптера: `MockOpenAIFallback` при `LLM_FALLBACK_MODE=mock`, иначе — реальный клиент.
5. `frontend` — ждёт backend `/healthz`.

Параметры wait-for-it:
- max wait 120с,
- check interval 2с.

## 7. Health checks

### Endpoints backend

| Endpoint | Проверка | Успех |
|---|---|---|
| `GET /healthz` | Процесс жив | 200 {"status":"ok"} |
| `GET /readyz` | Qdrant `collection_exists("steam_tags")`, Redis `PING`, LLM `/v1/models` | 200 при всех трёх; 503 при любом обязательном down |
| `GET /metrics` | Prometheus экспортёр | 200, text/plain |

Redis **не** блокирует `/readyz` — включается degraded-mode (system-design §7.1). Qdrant и LLM — блокируют.

Периодичность: 30с; три подряд fail → restart контейнера (docker-compose `restart: on-failure`).

## 8. Логи

- Все контейнеры → stdout.
- `docker compose logs -f backend` для дебага.
- Формат backend'а — JSON (loguru + `serialize=True`), структурированные поля: `request_id`, `node`, `event`, `latency_ms`.
- Для демо отдельный log shipper не нужен; в прод — fluentbit → OpenSearch (вне scope).

## 9. CI (GitHub Actions, схема)

| Job | Trigger | Что делает |
|---|---|---|
| `lint` | PR | `ruff check`, `mypy`, `detect-secrets` |
| `unit` | PR | `pytest -m "not evals"` — без LLM/Qdrant |
| `integration` | PR | `docker compose up qdrant redis`, `pytest tests/integration/` |
| `evals` | merge to `main` | gated runner с GPU + LLM-server, `pytest -m evals` |
| `build-image` | git tag `v*` | `docker build` backend + push (ручной trigger) |

## 10. Ограничения PoC-деплоя

- Одна машина, одна GPU — нет HA.
- Нет автоскейла, нет rolling update.
- Нет persistent volumes вне dev — Qdrant/Redis/Langfuse данные живут в named volumes docker-compose, на `make clean` — вайпаются.
- Прод-переход требует: k8s + secret manager + managed Redis/Qdrant + GPU-pool + observability stack (вне scope).

## 11. Тесты

Папка `tests/serving/`:

- `test_config_loads.py` — `.env.example` + `config/config.yaml` валидны для Pydantic Settings модели.
- `test_bootstrap_tag_index.py` — изменили файл → пересборка срабатывает; не изменили → skip.
- `test_bootstrap_llm_smoke_ok.py` — mock vLLM отвечает корректно → backend стартует.
- `test_bootstrap_llm_smoke_fail.py` — vLLM отвечает 500 → warn-лог, backend стартует в degraded-mode.
- `test_healthz.py` — `GET /healthz` 200.
- `test_readyz_qdrant_down.py` — Qdrant down → `/readyz` 503.
- `test_readyz_redis_down.py` — Redis down → `/readyz` **200** (degraded, но ready).
- `test_feature_flag_override.py` — ENV перегружает config.yaml.
