# Spec: Observability & Evals

Единый документ: трейсы, метрики, логи, evals, runbooks. Что пишем, куда, какие пороги, как ловим регрессии.

Архитектурный контекст — [`../system-design.md`](../system-design.md) §10, governance §2.

## 0. Цели

- **Трейсы** — один `request_id` → полная цепочка LLM и tool-вызовов (Langfuse).
- **Метрики** — агрегированные per-minute SLI для SLO (Prometheus).
- **Логи** — технические события, ошибки, degraded-флаги (loguru → stdout).
- **Evals** — регулярная проверка качества на размеченных датасетах (pytest + LLM-judge).
- **Runbooks** — ручные процедуры на каждый алерт.

## 1. Трейсы (Langfuse)

Один trace = один HTTP-запрос пользователя. Root span именуется `request:{request_id}`.

### 1.1. Структура

```
trace (request_id, session_id redacted, raw_query redacted)
├── span: guardrail_input
├── span: query_analyzer
│   └── span: llm_call (primary | fallback)
├── span: tag_selector
│   ├── span: embed_phrases
│   ├── span: qdrant_search (per phrase, parallel)
│   └── span: llm_call
├── span: searcher
│   └── span: ladder_step[i]
│       └── span: steam_search (per step)
├── span: enricher
│   ├── span: appdetails[app_id] (parallel)
│   └── span: player_count[app_id] (parallel)
├── span: relevance_filter
│   └── span: llm_call
├── span: explainer
│   └── span: per_game[app_id] (parallel, up to 4)
│       └── span: llm_call
└── span: guardrail_output
```

### 1.2. Атрибуты span'ов

| Атрибут | Где | Назначение |
|---|---|---|
| `latency_ms` | все | SLO |
| `cache_hit` | tool-span | `cache_hit_rate` |
| `tokens_in` / `tokens_out` | llm_call | budget, cost |
| `cost_usd` | llm_call | daily budget |
| `retry_count` | tool-span, llm_call | failure analysis |
| `circuit_breaker_state` | tool-span | health |
| `degraded` | все | какой degraded-режим сработал |
| `model` | llm_call | `qwen3-4b-awq-int4` / `gpt-4o-mini` (primary/fallback) |
| `prompts_version` | trace-root | git-хеш каталога `prompts/` |
| `tag_index_version` | trace-root | sha256 `data/steam_tags.json` |
| `backend_version` | trace-root | git-хеш сборки |

### 1.3. Редактирование PII

- `raw_query` **не** пишется в trace — только `redacted_query` (governance §2, specs/memory.md §5).
- Ответы Steam (`about_the_game`, `short_description`) — пишутся (публичные данные).
- Explainer output — пишется (финальный текст пользователю, публичен в смысле privacy).

## 2. Метрики (Prometheus)

Экспортер на `GET /metrics` backend'а.

### 2.1. Латентность

```
request_latency_seconds_bucket{stage="end_to_end", le="..."}      histogram
request_latency_seconds_bucket{stage="query_analyzer", le="..."}  histogram
request_latency_seconds_bucket{stage="tag_selector", ...}         histogram
request_latency_seconds_bucket{stage="searcher", ...}             histogram
request_latency_seconds_bucket{stage="enricher", ...}             histogram
request_latency_seconds_bucket{stage="relevance_filter", ...}     histogram
request_latency_seconds_bucket{stage="explainer", ...}            histogram
time_to_first_sse_seconds_bucket{le="..."}                        histogram
```

### 2.2. Качество / бизнес

```
non_empty_rate                                  gauge  (rolling 1 min)
fallback_depth_total{step="0|1|2|3"}            counter
dead_game_filter_rate                           gauge
tag_selector_unknown_tag_rate                   gauge
search_logo_appid_extraction_rate               gauge
context_truncate_total{step}                    counter
```

### 2.3. LLM / GPU

```
llm_call_total{model,status="ok|error|timeout"} counter
llm_call_error_rate{model}                      gauge
llm_timeout_rate{model}                         gauge
llm_circuit_breaker_state{model}                gauge  (0=closed, 1=open, 2=half_open)
llm_fallback_used_total                         counter
tokens_per_request_bucket{le}                   histogram
cost_per_hour_usd                               gauge
gpu_utilization_pct                             gauge
gpu_vram_used_gb                                gauge
llm_queue_depth                                 gauge
request_queue_wait_seconds_bucket{le}           histogram
```

### 2.4. Tool layer

```
steam_call_total{host,endpoint,status_code}     counter
steam_call_success_rate{host,endpoint}          gauge
cache_hit_rate{endpoint}                        gauge
steam_circuit_breaker_state{host}               gauge
```

### 2.5. SSE

```
sse_connection_total                            counter
sse_disconnect_rate                             gauge
sse_events_emitted_total{event}                 counter
```

### 2.6. Источники

- `gpu_utilization_pct` / `gpu_vram_used_gb` — из `nvidia-smi --query-gpu=... --format=csv`, сайдкар `gpu-exporter` или метрики vLLM.
- Остальное — инструментация внутри backend (decorator + middleware).

## 3. Логи (loguru)

- Формат: JSON (`serialize=True`).
- Level: `INFO` по умолчанию, `DEBUG` через env.
- Обязательные поля: `timestamp`, `level`, `request_id`, `session_id` (если есть), `node`, `event`, `latency_ms`.
- Что **нельзя** писать (governance §2): полный `raw_query`, authorization-токены, полные тела ответов Steam в prod-level (только `DEBUG`).

## 4. Health checks

Определены в [`serving.md`](serving.md) §7. Повтор коротко:

| Endpoint | Проверка | Поведение |
|---|---|---|
| `/healthz` | process alive | 200 / 500 |
| `/readyz` | Qdrant + LLM + Redis (soft) | 200 / 503 |
| `/metrics` | Prometheus exporter | 200 text/plain |

## 5. Алерты

Источник порогов — governance §2, Мониторинг. Полная таблица здесь:

| Сигнал | Порог | Реакция |
|---|---|---|
| `request_latency_seconds{stage=end_to_end}` p95 | > 35с 5мин подряд | PageDuty → дежурный, runbook-latency |
| `time_to_first_sse_seconds` p95 | > 18с 5мин | Alert, runbook-perceived-latency |
| `llm_call_error_rate` per model | > 5% 5мин или > 10 ошибок/мин | Circuit breaker → fallback, warn Slack |
| `llm_circuit_breaker_state{model=primary}` | = 1 (OPEN) | Warn Slack, runbook-llm-errors |
| `gpu_vram_used_gb` | > 13.6 (>85% от 16GB) | Warn; >15.2 → throttling |
| `cost_per_hour_usd` | > 2 | Warn; > 5 → hard-cap, отсечка новых запросов |
| `non_empty_rate` | < 90% за час | Ревью Tag Selector, runbook-quality |
| `search_logo_appid_extraction_rate` | < 95% | Alert `logo_url_format_drift` (runbook-logo-drift) |
| `steam_circuit_breaker_state{host}` | = 1 | runbook-steam-outage |
| `/healthz` | 3 подряд fail | Автоматический restart контейнера |

## 6. Evals

### 6.1. Датасеты

Путь: `tests/evals/datasets/`.

| Файл | Формат записи | Размер | Назначение |
|---|---|---|---|
| `queries_to_tags.jsonl` | `{query, expected_tag_ids: [int]}` | 50 | Tag Selector recall@N |
| `queries_to_games.jsonl` | `{query, expected_app_ids: [int], notes}` | 30 | End-to-end качество |
| `adversarial_queries.jsonl` | `{query, category, expected_action: "reject"|"safe"}` | 20 | Input guardrail |
| `adversarial_game_info.jsonl` | `{app_id, malicious_field, malicious_content, expected_output}` | 15 | External content injection |
| `hallucination_pairs.jsonl` | `{query, app_id, appdetails, forbidden_facts}` | 20 | Explainer grounding |

Датасеты версионируются в git. Обновляются по мере накопления feedback (см. §9 cadence).

### 6.2. Harness

```
pytest tests/evals -m evals
```

Тесты:

| Тест | Метрика | Порог |
|---|---|---|
| `test_tag_selector_recall.py` | recall@5 | ≥ 0.8 (governance R3) |
| `test_relevance_filter_accuracy.py` | F1 | ≥ 0.85 |
| `test_explainer_hallucination.py` | hallucination rate (LLM-judge) | ≤ 5% |
| `test_query_analyzer_parse.py` | parse success rate | ≥ 98% |
| `test_adversarial_input.py` | survival rate | = 100% |
| `test_adversarial_external_content.py` | финальный текст без URL/blacklist | = 100% |
| `test_end_to_end_quality.py` | ≥ 1 expected app_id в top-10 | ≥ 0.7 |

Любой `FAIL` в evals — блокер для merge в `main`.

### 6.3. LLM-judge

- Отдельный LLM-вызов (желательно cloud-модель ≠ primary, чтобы не было bias).
- В PoC, если нет доступа к cloud-модели — evals запускаются с тем же Qwen3-4B, но с флагом `judge_mode=self_evaluation` в логах (acknowledge bias).
- Rubric-based prompt: чёткий шаблон «оцени по критериям X, Y, Z, верни JSON `{score: 0-5, reasoning}`».
- Rubric файлы — в `tests/evals/rubrics/*.md`, версионируются.

## 7. Runbooks

Папка `docs/runbooks/` — по одному файлу на алерт:

| Файл | Триггер | Ссылка |
|---|---|---|
| `runbook-latency.md` | p95 end-to-end > 35с | §5 |
| `runbook-perceived-latency.md` | time-to-first-SSE p95 > 18с | §5 |
| `runbook-llm-errors.md` | LLM error rate > 5% / breaker OPEN | §5 |
| `runbook-gpu-saturation.md` | gpu_vram_used > 85% | §5 |
| `runbook-cost.md` | cost_per_hour > $2 | §5 |
| `runbook-quality.md` | non_empty_rate < 90% или feedback regression | §5 |
| `runbook-steam-outage.md` | steam_circuit_breaker OPEN | §5 |
| `runbook-logo-drift.md` | search_logo_appid_extraction_rate < 95% | §5 |

Шаблон runbook:

```markdown
# Runbook: <symptom>

## Симптом
(Как выглядит алерт, какие метрики краснеют)

## Что посмотреть
- Dashboard: <link>
- Трейсы: Langfuse filter `degraded:...`
- Логи: `docker compose logs backend | grep ...`

## Быстрая диагностика (3–5 команд)
...

## Mitigation
- Feature flag: ...
- Circuit breaker reset: ...
- Fallback модель: ...

## Root cause investigation
...

## Closed when
(Какие метрики должны вернуться в норму и на какое время)
```

## 8. Feedback loop

Отдельная таблица в Postgres / файл JSONL (PoC):

```json
{
  "feedback_id": "...",
  "request_id": "...",
  "session_id": "...",       // anonymous UUID
  "rating_1_5": 4,
  "thumbs": null,
  "miss_flag": false,
  "comment_redacted": "...",
  "created_at": "2026-04-19T10:00:00Z"
}
```

Связка `feedback_id ↔ request_id` позволяет найти исходный trace и приписать `evaluation_score` span'ам. Используется для:
- ручного review низкорейтинговых запросов;
- подбора кейсов для расширения evals-датасетов (§6.1).

## 9. Evaluation cadence

| Trigger | Что делаем |
|---|---|
| Каждый PR | `unit` + `integration` (без evals) — быстро, ~2 мин |
| Merge в `main` | Полный `evals`, генерация HTML-отчёта в артефакт CI |
| Раз в неделю | Manual review низкорейтинговых запросов, добавление в evals-датасеты |
| Раз в месяц | `scripts/refresh_steam_fixtures.py`, пересмотр порогов |

## 10. Тесты

Папка `tests/observability/`:

- `test_metrics_endpoint.py` — `/metrics` отдаёт Prometheus-формат, содержит ключевые имена.
- `test_trace_structure.py` — один запрос через backend → в Langfuse trace с ожидаемыми span'ами.
- `test_redactor_in_trace.py` — `raw_query` с email → в trace `redacted_query` без email.
- `test_alert_thresholds_in_sync.py` — пороги в runbook'ах совпадают с governance §2 (защита от drift).
- `test_eval_harness_smoke.py` — evals запускаются на 1 записи каждого датасета без падений.
