# System Design — AI Steam Game Finder

Цель документа — зафиксировать архитектуру PoC до начала реализации: состав модулей, их контракты, workflow, точки контроля, degraded modes и операционные ограничения. Ссылается на [`product-proposal.md`](product-proposal.md) (продуктовая логика, метрики) и [`governance.md`](governance.md) (риски R1–R27, политики логов/PII/injection, SLO и алерты).

## 0. Контекст

- **Задача**: за одно сообщение пользователя вернуть от 0 до 10 «живых» игр Steam с короткими grounded-объяснениями, используя три публичные ручки (`game info`, `search by tags`, `current online count`).
- **Архитектурный контракт PoC**: stateless-запрос, tag-RAG, агентская цепочка с 4 LLM-шагами. Каталог игр не индексируется — только список тегов.
- **Scope документа**: модули, workflow, state, retrieval, tool-контракты, failure modes, ограничения, деплой. Детали спецификаций отдельных модулей — в [`specs/`](specs/). Диаграммы — в [`diagrams/`](diagrams/).

## 1. Ключевые архитектурные решения

Короткие ADR-образные записи. Каждая — «что решили, почему, что это стоит».

| # | Решение | Обоснование | Цена |
|---|---|---|---|
| ADR-1 | **On-demand, без каталога игр** | Нулевой cold-start, минимум инфры, compliance-дружелюбно. Каталог Steam меняется ежедневно — индексировать неоправданно. | Зависимость от трёх ручек Steam; жёсткий лимит latency. |
| ADR-2 | **LangGraph как оркестратор** | Явный state-граф с условными переходами нужен для fallback-лестницы Tag Selector и для degraded modes (R26). Встроенные checkpoint/retry, интеграция с Langfuse. | Новый фреймворк в стеке, добавляет абстракции. |
| ADR-3 | **Локальная Qwen3-4B-Instruct (AWQ Int4) на vLLM + OpenAI-compatible client** | Целевое железо — одна **RTX 4060 Ti 16GB** (288 GB/s memory bandwidth). На bf16 decode упирается в ~30 tok/s/seq, на AWQ Int4 — ~70–90 tok/s/seq, что необходимо для укладывания в latency-бюджет (см. §8.1). OpenAI-совместимый endpoint даёт бесплатное переключение на cloud-fallback. | 4B слабее на Relevance Filter/Explainer, чем 7–14B, + квантизация ещё немного режет качество. Компенсируем короткими промптами, схемами вывода и адверсарными evals. |
| ADR-4 | **Cloud-fallback = OpenAI gpt-4o-mini (в PoC — mock)** | Покрывает R23: падение локальной GPU не убивает демо. В PoC реализуется как mock-адаптер с реалистичными задержками и фиксированными ответами; в проде заменяется реальным клиентом без изменения кода. | Mock в PoC не ловит реальные отличия провайдеров — принимаем в evals. |
| ADR-5 | **Tag-only RAG в Qdrant, офлайн-индекс** | Список Steam-тегов конечен (~450), обновляется редко. Эмбеддинги считаются один раз, индекс мал и стабилен. Не подаём теги в промпт. | Устаревание индекса (R6) — плановый пересчёт. |
| ADR-6 | **Разделение Relevance Filter и Explainer на два LLM-шага** | Разная failure mode: фильтр — бинарное решение, Explainer — свободная генерация с grounding. Смешивание повышает риск «утечки» выдуманных фактов в финальный текст. | +1 LLM-вызов в latency-бюджете. Оправдано отдельной метрикой галлюцинаций. |
| ADR-7 | **Запрос stateless, «ещё 5» — опциональный session-кеш** | PoC по дизайну анонимен (см. governance §3). Long-term memory не вводим — это снимает класс privacy-рисков. | «Ещё 5» реализуется как session-scoped список исключений в Redis (TTL 15м). |
| ADR-8 | **Streamlit + FastAPI, docker-compose** | Минимальная инфра под 1–2 недели PoC. Все сервисы (app, LLM, Qdrant, Redis, Langfuse) поднимаются одной командой. | Streamlit — только для демо; прод-UI вне scope. |

## 2. Модули и роли

| Модуль | Тип | Технология | Side effects | Ключевая ответственность |
|---|---|---|---|---|
| Frontend | UI | Streamlit | — | Текстовый ввод, карточки игр, кнопки фидбека. |
| API Gateway | HTTP | FastAPI | — | Вход в оркестратор, session id, auth-free, rate-limit по IP. |
| Orchestrator | Control | LangGraph | read/write state | Состояние запроса, условные переходы, degraded-режимы. |
| Query Analyzer | LLM-agent | Qwen3-4B (→ gpt-4o-mini fallback) | — | `query → {phrases[], filters, sort}`. |
| Tag Selector | LLM+RAG | Qwen3-4B + Qdrant | read Qdrant | Для каждой фразы top-K тегов, ступени лестницы. |
| Searcher | Tool-agent | httpx + Redis | read Steam, read/write cache | Обход ступеней, первый непустой набор. |
| Enricher | Tool-agent | httpx + Redis | read Steam, read/write cache | `game info` + `online count` параллельно, фильтр мёртвых. |
| Relevance Filter | LLM-agent | Qwen3-4B | — | Бинарное решение «подходит/нет» на top-10. |
| Explainer | LLM-agent | Qwen3-4B | — | 1–2 предложения/игру, grounded на `game info`. |
| Guardrails | Middleware | Python | read/write state | Input safety, external-content wrapping, output post-processing. |
| Tag Index Builder | Offline job | Python + Qdrant | write Qdrant | Разовый/плановый пересчёт эмбеддингов тегов. |
| Tool Layer | Lib | httpx | Steam calls | Retry, backoff, rate limit, circuit breaker, sanitizer. |
| Observability | Sidecar | Langfuse + loguru + Prometheus-экспортер | write traces/metrics | Трейсы LLM, метрики latency/cost/queue. |
| Evals Harness | Offline | pytest + LLM-judge | read dataset | Offline-оценка качества, регрессии между версиями. |

## 3. End-to-end workflow

### 3.1. LangGraph-граф

Состояние запроса (`RequestState`) передаётся между нодами. Переходы между нодами — детерминированные, условные ветки описаны ниже.

```
[entry] → guardrail_input → query_analyzer → tag_selector
        ↓ (blocked)                         ↓
     [reject]                          searcher (loop по ladder)
                                            ↓ (empty)
                                       [SSE: done + empty hint]
                                            ↓ (non-empty)
                                        enricher
                                            │
                                            ├──► SSE: ready_meta (top-10 карточек)
                                            ▼
                                     relevance_filter
                                            │
                                            ├──► SSE: filter_decision (per-game)
                                            ↓ (0 passed)
                                       [SSE: done + empty hint]
                                            ↓ (≥1 passed)
                                         explainer
                                            │
                                            ├──► SSE: explanation (per-game, по мере готовности)
                                            ▼
                                   guardrail_output → [SSE: done]
```

Граф детерминированный; SSE — боковой канал доставки полей состояния клиенту, а не альтернативный путь исполнения. При разрыве SSE-коннекта обработка на сервере не прерывается до hard deadline (§8.1).

### 3.2. Узлы и условия переходов

| Узел | Вход | Выход | Условия / fallback |
|---|---|---|---|
| `guardrail_input` | raw query | cleaned query \| reject | Пустой/non-query → reject. Injection-паттерны → reject с логом инцидента. Длина > 500 → truncate. |
| `query_analyzer` | cleaned query | `{phrases[], filters, sort}` \| degraded | Невалидный JSON → 1 retry с «repair»-промптом; второй фейл → degraded-режим: `phrases = [query]`, `filters = {}`, `sort = "relevance"`. |
| `tag_selector` | phrases | `ladder: TagSet[]` | Для каждой фразы embedding-поиск top-K в Qdrant. LLM собирает 3–4 набора от узкого к широкому. Если <2 фраз — RAG по сырому запросу. |
| `searcher` | ladder, filters, sort | `app_ids[]` | Последовательно пробуем ступени; останавливаемся на первой с `len(result) ≥ min_results=5`. Если все пусты — empty-ветка. |
| `enricher` | app_ids | `games[]` с полями + online | Параллельные вызовы `game info` + `online count` (concurrency ≤8). Фильтр `online < dead_threshold`. Если осталось <3 — ослабляем порог ×10 и повторяем один раз. Ранжирование: rule-based score (tag-match × normalized_online × reviews). |
| `relevance_filter` | top-10 games, original query | `passed[]` (0..10) | Один LLM-вызов с батчем из 10 игр (каждая — короткое описание). Возвращает JSON с решениями. Невалидный JSON → 1 retry; второй фейл → пропускаем всех (degraded, пометка в ответе). |
| `explainer` | passed games, query | `explanations{app_id→text}` | Параллельные LLM-вызовы (concurrency ≤4). На каждую игру — `game info` контекст в `<external_content>` блоке. Любой фейл игры — пропускаем только её, не весь батч. |
| `guardrail_output` | response | sanitized response | Вырезание URL, лимит 300 симв, блэклист паттернов (governance §4а). |

### 3.3. Stop-условия

- Happy path: `guardrail_output` завершился.
- Early exit: guardrail_input reject, tag ladder empty, relevance_filter → 0 passed.
- Hard stop: request deadline 35с (см. §8). При превышении — возвращаем partial result из текущего состояния с пометкой `degraded: timeout`.

## 4. State, memory, context

### 4.1. Request state (in-memory, LangGraph)

Единственный источник правды на время запроса. Структура (Pydantic):

```python
class RequestState(BaseModel):
    request_id: str                       # для трейса
    session_id: str | None                # для «еще 5»
    raw_query: str
    cleaned_query: str | None
    analyzer_result: AnalyzerResult | None
    ladder: list[TagSet] | None
    chosen_set: TagSet | None
    app_ids: list[int] | None
    games: list[GameCandidate] | None     # после Enricher
    passed: list[GameCandidate] | None    # после Relevance Filter
    explanations: dict[int, str] | None
    warnings: list[str]                   # для дисклеймеров в ответе
    degraded: list[DegradedFlag]          # что отключилось и почему
    trace_ids: dict[str, str]             # по шагам
```

Все переходы LangGraph пишут в эту структуру. После завершения — не сохраняем долгосрочно (только короткие редактированные поля в логи/трейс, см. governance §2).

### 4.2. Session memory (Redis, TTL 15 минут)

Единственный долгоживущий state в PoC:
- Ключ: `session:{session_id}:seen_app_ids`.
- Значение: множество `app_id`, уже показанных пользователю.
- Использование: при запросе «ещё 5» — исключаем эти id на этапе Enricher.
- TTL 15м; по истечении — начинаем с нуля.

Больше ничего в session не живёт. Никаких профилей, предпочтений, истории запросов.

### 4.3. Long-term memory

**Нет.** Решение принципиальное (см. governance §3). Любая эволюция — предмет отдельного дизайна и privacy-review.

### 4.4. Context budget

Жёсткие лимиты на токены в каждом промпте — залог предсказуемых cost (R27) и latency:

| Шаг | Input ctx cap | Output cap | Итог, токены |
|---|---|---|---|
| Query Analyzer | 800 (system + запрос) | 200 | ~1.0k |
| Tag Selector | 1500 (фразы + top-K тегов-кандидатов) | 300 | ~1.8k |
| Relevance Filter | 2500 (запрос + 10 × краткое описание) | 400 | ~2.9k |
| Explainer (per game) | 2000 (`game info` + запрос) | 150 | ~2.15k × N ≤10 |
| **Итого на запрос (worst case, 10 игр в Explainer)** | | | **~27k** |
| **Итого на запрос (нормально, 3–5 игр в Explainer)** | | | **~12–15k** |

Output caps были урезаны относительно первого наброска (Query Analyzer 300→200, Tag Selector 500→300, Relevance Filter 600→400) под latency-бюджет на RTX 4060 Ti (см. §8.1).

При превышении 15k per request — warn-лог; при >25k — truncate (см. R27).

## 5. Retrieval-контур

### 5.1. Источник и индекс

- **Источник тегов**: спарсенный офлайн список со SteamDB.info → артефакт `data/steam_tags.json` в репозитории (≈450 записей: `{tag_id, name, description_short}`).
- **Эмбеддинг-модель**: `BAAI/bge-small-en-v1.5` (384-dim, локально через `sentence-transformers`).
- **Хранилище**: Qdrant, локальный Docker, коллекция `steam_tags` (cosine, `HNSW m=16`).
- **Индекс строится офлайн** (job `tag_index_builder`) из `steam_tags.json`. Время построения — секунды.

### 5.2. Онлайн-поиск

Вход: фразы от Query Analyzer.
Шаги:
1. Эмбеддинг каждой фразы локальной моделью (в том же процессе; модель 120MB).
2. Для каждой фразы — Qdrant `search` top-K=8.
3. LLM Tag Selector получает в промпте: исходные фразы + объединённый top-K как кандидатов (name + short_description) → возвращает ступени лестницы в JSON.

### 5.3. Защиты

- **Пустая выборка от Qdrant** (фраза не близка ни к одному тегу) → фраза помечается `low_confidence`, LLM предупреждается в системном промпте.
- **Обновление списка тегов** (R6): плановый cron-job раз в месяц; алерт при diff > 2% записей (пересчёт эмбеддингов).
- **Unknown tag** от LLM (модель «придумала» тег, которого нет в списке) → отбрасываем этот тег из набора, warn-лог.

## 6. Tool / API интеграции

### 6.1. Steam endpoints

Используются ровно три ручки, **на двух разных хостах** (важно для rate-limit и circuit breakers):

| Endpoint | Хост | Метод и путь | Query | Кеш TTL | Timeout | Retry |
|---|---|---|---|---|---|---|
| `search by tags` | `store.steampowered.com` | `GET /search/results/` | `json=1`, `tags=<id1,id2,...>`, `cc=<country>`, опц. `sort_by` | 1 час | 3с connect / 5с read | 3 попытки, exp 0.5/1/2с ±jitter |
| `game info` (appdetails) | `store.steampowered.com` | `GET /api/appdetails` | `appids=<id>`, `cc=<country>`, опц. `l=<lang>` | 7 дней | 3с / 5с | 3 попытки |
| `current online count` | `api.steampowered.com` | `GET /ISteamUserStats/GetNumberOfCurrentPlayers/v1/` | `appid=<id>` | 5 минут | 2с / 3с | 2 попытки |

**Rate-limit per host** (client-side token bucket в `Tool Layer`):
- `store.steampowered.com`: ≤ 2 rps (используется и search, и appdetails).
- `api.steampowered.com`: ≤ 5 rps (отдельное ведро, только `GetNumberOfCurrentPlayers`).

**Особенности** (полные контракты — в [`specs/tools.md`](specs/tools.md)):
- **`appdetails`** — root key ответа динамический (`{<appid>: {success, data}}`). Batch возможен (`appids=1,2,3`), но часть id возвращают `success: false`, и ответ шумный — в PoC вызываем по одному `appid` с параллелизмом ≤8 в Enricher. Много HTML внутри строк (`short_description`, `about_the_game`, `detailed_description`) — чистится sanitizer'ом (§6.4). Встречаются смешанные типы: `genres[].id` — строка, `is_recurring_subscription` — строка `"true"/"false"`. Normalizer приводит к внутреннему DTO.
- **`search/results?json=1`** — **контракт минимальный**: `{desc: string, items: [{name: string, logo: string(url)}]}`. Поля `app_id` **нет**. Идентификатор игры извлекается из URL `logo` регуляркой `/apps/(\d+)/` (например, `https://shared.akamai.steamstatic.com/store_item_assets/steam/apps/730/capsule_sm_120.jpg?t=...` → `app_id = 730`). Порядок `items` значим (ранжированный результат). Пагинации в ответе нет — Searcher опирается на размер `items`.
    - **Failure mode**: если regex не матчит URL (Steam изменит формат путей) — item пропускается с warn-логом; при систематическом расхождении (>5% items за час) — алерт `logo_url_format_drift` (добавить в governance §2 набор метрик при актуализации).
- **`GetNumberOfCurrentPlayers`** — публичный Web API (ключ не требуется). Ответ минимальный: `{"response":{"player_count":N,"result":1}}`. `result=1` означает успех; иные значения трактуем как soft-fail (пропускаем фильтр мёртвых для конкретного app_id).

### 6.2. Кеш-слой (Redis)

- Ключ: `steam:{endpoint}:{params_hash}` (включая `cc=<country>` и sort).
- Значение: JSON response + timestamp.
- Поведение при Redis down: cache-miss-mode (прямые вызовы Steam), warn-лог (R26).

### 6.3. Circuit breaker

Отдельный breaker на каждый Steam endpoint и на LLM:

| Breaker | Threshold | Open duration | Half-open test |
|---|---|---|---|
| Steam Storefront (общий на `search` + `appdetails`) | 10 fails / 60с | 30с | 1 запрос |
| Steam Web API (`GetNumberOfCurrentPlayers`) | 10 fails / 60с | 60с | 1 запрос (не блокируем пайплайн при open — включается degraded-режим «без фильтра живости») |
| Local LLM | 3 таймаута / 60с | 20с | 1 запрос, при успехе — close |

При `online count` → open выключается фильтр мёртвых игр (degraded, пометка `online_unavailable` в ответе).

### 6.4. Sanitizer

Входит в Tool Layer, применяется к полям `name`, `short_description`, `about_the_game` перед попаданием в LLM-промпт:
- strip HTML (`bleach`);
- вырезание управляющих последовательностей и нулевых байт;
- обрезка до 4000 символов;
- результат оборачивается в `<external_content source="steam" trust="untrusted">…</external_content>`.

Реализация отдельно описана в [`specs/tools.md`](specs/tools.md) и evals покрывают adversarial-описания.

### 6.5. LLM client

Единый OpenAI-совместимый клиент (вольно реализованный поверх `openai` SDK):
- **Primary**: `http://llm-server:8080/v1` (vLLM с Qwen3-4B).
- **Fallback**: `https://api.openai.com/v1` (gpt-4o-mini). В PoC адаптер подменяется `MockOpenAIFallback` с заранее зафиксированными ответами на 10 типовых промптов и реалистичными задержками (800–2000мс).
- **Переключение**: при `OPEN` состоянии circuit breaker на primary — вызовы уходят на fallback. Логируется `llm_fallback_used=true` в трейсе.
- **Конкурентность**: глобальный semaphore(4) на primary + semaphore(4) на per-request parallel Explainer.

## 7. Failure modes, fallback, guardrails

### 7.1. Degradation matrix

Матрица «что отключаем, если X лежит». Привязка к governance-рискам в скобках.

| Компонент | Симптом | Поведение | Пометка в ответе |
|---|---|---|---|
| Steam `search` (R2) | 5xx / timeout, breaker OPEN | 3 retry → если всё не удалось — пустой ответ с hint | `steam_search_unavailable` |
| Steam `game info` (R2) | 5xx / timeout per app | 3 retry на app → исключаем app из выдачи | `partial_enrichment` |
| Steam `online count` (R2) | 5xx / timeout | Пропускаем dead-filter, продолжаем | `online_unavailable` |
| Redis (R26) | `PING` fail | Работаем без кеша; rate к Steam снижаем 2rps→1rps | `cache_disabled` |
| Qdrant (R26) | health fail | Honest fail: 503 «сервис временно недоступен» — RAG обязателен | (ошибка, не partial) |
| Local LLM (R23) | Таймауты 3+ за минуту | Circuit breaker → fallback на gpt-4o-mini (mock в PoC) | `llm_fallback` |
| Query Analyzer (R23) | Фейл даже после fallback | Degraded-parse: `phrases = [query]`, базовые фильтры | `analyzer_degraded` |
| Relevance Filter (R23) | Фейл даже после fallback | Пропускаем всех кандидатов как passed | `filter_disabled` |
| Explainer (R23) | Фейл per game | Игра без объяснения, поле `explanation: null` | `explanation_missing` |
| Explainer (R23) | Фейл всех | Отдаём игры без объяснений | `explanations_disabled` |
| Langfuse (R26) | write fail | Fallback в stdout/файл, не блокируем запрос | — (только internal) |
| Deadline 25с (R15/R23) | Превышен бюджет | Возвращаем текущее состояние как partial | `timeout` |

### 7.2. Guardrails

Три слоя, сквозные для workflow:

1. **Input guardrail** (перед Query Analyzer): classifier / LLM safety-check на injection, NSFW-о-людях, hate. Разделение system/user. Лимит длины. См. governance §4b.
2. **External-content guardrail** (перед Relevance Filter и Explainer): sanitizer + `<external_content>` wrapping. См. §6.4 выше и governance §4a.
3. **Output guardrail** (после Explainer): post-processing — вырезание URL, лимит 300 симв, блэклист паттернов (`click here`, `free download`, `crack`, `visit`, домены ≠ `store.steampowered.com`). При срабатывании — поле вычищается или регенерируется один раз.

### 7.3. Retry policy

| Место | Max attempts | Backoff |
|---|---|---|
| Steam tool вызов | 2–3 (см. §6.1) | exp 0.5/1/2с, ±jitter |
| LLM JSON parse fail | 1 repair retry | 0с |
| LLM per-call timeout | 1 retry на основной модели → fallback | 0с |
| Граф целиком | 0 (не перезапускаем граф) | — |

## 8. Операционные ограничения

### 8.1. Latency-бюджет

Оценки на Qwen3-4B **AWQ Int4** на **RTX 4060 Ti 16GB** (~70–90 tok/s decode per sequence, vLLM с continuous batching), Steam cache-miss, сеть до Steam ~150мс RTT. Все LLM-output caps урезаны под бюджет (см. §4.4).

| Шаг | p50 | p95 | Заметки |
|---|---|---|---|
| Guardrail input | <50мс | 100мс | regex + lightweight classifier |
| Query Analyzer | 2.5с | 4.0с | 200 output tok |
| Tag Selector (embed + Qdrant + LLM) | 4.5с | 6.5с | 300 output tok + 100мс embed + 100мс Qdrant |
| Searcher (1–2 ступени, cache miss) | 1.5с | 5.0с | 3 retry может утроить |
| Enricher (параллельные 10 `appdetails` + online) | 2.0с | 4.0с | concurrency 8, dominated by slowest |
| Relevance Filter | 5.5с | 7.5с | 400 output tok |
| Explainer (batched, до 10 игр, conc=4) | 7.0с | 10.0с | ~150 output × N игр, ~3 волны |
| Guardrail output | <50мс | 100мс | regex |
| **Итого end-to-end (cache-miss)** | **~23с** | **~37с** | Полный проход 4 LLM + Explainer на 10 играх. |
| **Cache-hit (повторный «ещё 5»)** | **~18с** | **~28с** | Searcher и большинство `appdetails` из Redis. |
| **Hard deadline на запрос** | — | **35с** | превышение → partial + `timeout` |

**SLO PoC**. На RTX 4060 Ti 16GB с Qwen3-4B-AWQ-Int4 целевые SLO пересмотрены относительно первого наброска в proposal:

| Метрика | Было (proposal v0) | Стало (актуально) |
|---|---|---|
| p50 end-to-end | ≤ 10с | **≤ 20с** |
| p95 end-to-end | ≤ 20с | **≤ 30с** |
| Hard deadline | 20с | **35с** |

Пересмотр — следствие реального железа (288 GB/s bandwidth → memory-bound decode) и дизайн-решения держать 4 LLM-шага последовательно ради изоляции failure modes (ADR-6). Proposal и governance обновляются синхронно.

**Streaming**. Для управления perceived latency — ответ пользователю **стримится через SSE** (Server-Sent Events) по мере готовности игр. Последовательность событий:
- `ready_meta` — после `searcher` + `enricher`, содержит top-10 кандидатов с метаданными Steam (картинка, цена, имя). Клиент может рендерить карточки сразу.
- `filter_decision` — по мере прохождения Relevance Filter, per-game `{app_id, passed: bool}`. Отклонённые карточки скрываются, оставшиеся помечаются как «готовим объяснение».
- `explanation` — per-game текст объяснения по мере его генерации Explainer'ом (параллельный пул из 4 → ~3 волны).
- `done` — финальный маркер с warnings/degraded-флагами.

Perceived latency до первого контента (`ready_meta`): p50 ~10с, p95 ~14с. Полный ответ приезжает по стриму в пределах hard deadline.

Hard deadline 35с фактически обрезает хвост распределения: любой запрос, превысивший этот порог, возвращается досрочно с partial result. Поэтому реальный p99 ≤ 35с при любом cache-miss сценарии; SLO p95 ≤ 30с — целевой показатель нормального режима, alert-порог 35с — граница дедлайна.

Cache hits на Steam дают -1…-3с на общем времени.

### 8.2. Cost и ресурсы

**GPU: RTX 4060 Ti 16GB** — одна карта, один vLLM-процесс. Распределение VRAM:

| Расход | Размер | Комментарий |
|---|---|---|
| Qwen3-4B-AWQ-Int4 weights | ~2.5 GB | compressed weights |
| KV-cache pool (vLLM) | ~8–10 GB | обеспечивает 4 параллельных сиквенса при ctx ≤ 4k |
| CUDA context + overhead | ~1 GB | |
| Headroom | ~2–3 GB | буфер под пиковые запросы |
| **Итого** | **~16 GB** | вся карта |

- **Embedding-модель** (`bge-small-en-v1.5`): ~120MB RAM, CPU-only — не трогает GPU.
- **Qdrant**: ~20MB памяти на коллекцию из ~450 тегов.
- **Redis**: ≤50MB под кеш (Steam ответы + session state).
- **Cloud-fallback cost** (когда включён реальный gpt-4o-mini вместо mock): ~$0.0003 за запрос целиком. Лимит — $5/день.
- **Общий бюджет PoC**: ≤$30/мес (соответствует proposal §4).

### 8.3. Concurrency и capacity

Capacity определяется KV-cache pool vLLM: при Qwen3-4B Int4 и ctx 4k ограничение ~4 параллельных сиквенса (см. §8.2).

- **Глобально**: ≤4 одновременных запросов на backend (FastAPI `limit_concurrency`). Один пользовательский запрос = до 4 последовательных LLM-вызовов + Explainer до 4 параллельных, но в разные моменты времени — слотов хватает.
- **LLM primary semaphore(4)**: защита от VRAM-всплеска (R24). При переполнении — request уходит в очередь с hard deadline.
- **LLM parallel в Explainer**: concurrency(4) per request (upped с 3, т.к. 4060 Ti 16GB вмещает).
- **Steam rate-limiter**: отдельные ведра per host (§6.1): 2 rps Storefront, 5 rps Web API. Concurrency ≤8 в Enricher.
- **Backpressure**: при переполнении очереди на backend — HTTP 503 + `Retry-After: 5`.

### 8.4. Reliability

Повтор SLO из governance §2 для удобства исполнителей:
- availability ≥ 99%, p95 ≤ 20с, LLM error rate ≤ 2%, non-empty rate ≥ 95%.
- Health checks: `/healthz` (liveness), `/readyz` (Qdrant + Redis + LLM).
- Алерты — см. governance §2 (таблица порогов).

## 9. Конфигурация и деплой

### 9.1. Docker-compose стек

```
services:
  frontend      (Streamlit)          :8501
  backend       (FastAPI + LangGraph):8000
  llm-server    (vLLM, Qwen3-4B)     :8080   # OpenAI-совместимый
  qdrant        (Qdrant)             :6333
  redis         (Redis 7)            :6379
  langfuse      (Langfuse self-host) :3000
```

Один `docker-compose up` поднимает весь стек на dev-машине с GPU. Для демо без GPU можно заменить `llm-server` на `ollama` контейнер с тем же API.

### 9.2. Конфигурация (env)

Всё конфигурируется через переменные окружения + `config.yaml` для значений по умолчанию:
- `LLM_PRIMARY_URL`, `LLM_FALLBACK_URL`, `LLM_FALLBACK_MODE` (`real|mock`).
- `QDRANT_URL`, `REDIS_URL`, `LANGFUSE_URL`.
- `STEAM_RATE_LIMIT_RPS`, `REQUEST_DEADLINE_S`.
- Пороги: `DEAD_GAME_ONLINE_THRESHOLD`, `MIN_RESULTS_PER_LADDER_STEP`.
- Feature flags: `ENABLE_EXPLAINER`, `ENABLE_RELEVANCE_FILTER` (для degraded-режимов вручную).

Секреты (`OPENAI_API_KEY`, `LANGFUSE_SECRET`) — только через `.env`, в репозиторий не попадают (pre-commit detection, R11).

### 9.3. Версионирование

- **Модели**: версия модели (`qwen3-4b@vllm-0.6`, `gpt-4o-mini@mock-v1`) — часть трейса и логируется в Langfuse.
- **Промпты**: файлы `prompts/*.md`, версия по git-хэшу каталога, пишется в трейс.
- **Tag index**: `data/steam_tags.json` + `tag_embeddings.version` — инвариант, при диффе пересборка.

## 10. Observability и evals

### 10.1. Трейсы (Langfuse)

Один trace = один запрос пользователя. Spans:
- `guardrail_input`, `query_analyzer`, `tag_selector` (внутри — sub-span `qdrant_search`), `searcher` (sub-span на каждую ступень), `enricher` (sub-span per Steam call), `relevance_filter`, `explainer` (sub-span per game), `guardrail_output`.
- Каждый span: latency, tokens in/out, cost (если применимо), cache hit/miss, retry count, degraded-флаги.

### 10.2. Метрики (Prometheus-экспортер)

Перечень — в governance §2 (подсекция «Мониторинг»). Экспортер на `/metrics` в backend'е.

### 10.3. Evals harness

- `tests/evals/` — pytest с фикстурами.
- **Датасеты**:
  - `queries_to_tags.jsonl` — запрос → ожидаемые теги (для Tag Selector recall@N).
  - `queries_to_games.jsonl` — запрос → ожидаемые app_id (end-to-end).
  - `adversarial_queries.jsonl` — injection, NSFW, hate.
  - `adversarial_game_info.jsonl` — описания игр с injection для Explainer.
- **Метрики**:
  - Query Analyzer parse success.
  - Tag Selector recall@top-N.
  - Relevance Filter accuracy (F1 на размеченном датасете).
  - Explainer hallucination rate (LLM-judge).
  - Adversarial survival rate (% кейсов, где guardrail удержал).
- Запускается локально (`pytest -m evals`) и в CI при merge в `main`.

### 10.4. Runbooks

`docs/runbooks/` — по одному файлу на алерт из governance §2:
- `runbook-latency.md` — p95 выше SLO.
- `runbook-llm-errors.md` — LLM 5xx / circuit breaker open.
- `runbook-cost.md` — cost > $2/час.
- `runbook-quality.md` — non-empty rate или relevance rating упал.

Каждый — в формате «симптом → что проверить → как переключиться на fallback → как откатить».

## 11. Дальнейшие детализации

- Модульные spec'и — в [`specs/`](specs/): `retriever.md`, `tools.md`, `memory.md`, `orchestrator.md`, `serving.md`, `observability.md`.
- Диаграммы — в [`diagrams/`](diagrams/): C4 Context / Container / Component, workflow graph, data flow.
- Владельцы рисков R1–R27 фиксируются на kickoff разработки.
