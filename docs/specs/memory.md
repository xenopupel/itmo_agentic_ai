# Spec: State, Memory, Context

PoC по дизайну stateless: между сессиями памяти нет. Внутри запроса — LangGraph state. Одна короткоживущая сессионная абстракция — `seen_app_ids` для «ещё 5».

Архитектурный контекст — [`../system-design.md`](../system-design.md) §4.

## 0. Три слоя

| Слой | Время жизни | Хранилище | Назначение |
|---|---|---|---|
| Request state | на время запроса | LangGraph in-memory | Передача между нодами графа |
| Session state | 15 минут (TTL) | Redis | Исключения для «ещё 5» |
| Long-term | — | нет | Не реализуем, см. governance §3 |

## 1. Request state (LangGraph)

Единственный источник правды на время запроса. Определяется Pydantic-моделью, передаётся LangGraph'ом между нодами.

### 1.1. Схема

```python
class RequestState(BaseModel):
    # identity
    request_id: str                           # UUIDv4, корень трейса
    session_id: str | None                    # UUIDv4 от фронта, опц.

    # input
    raw_query: str                            # оригинал (не логируется)
    cleaned_query: str | None = None          # после guardrail_input

    # pipeline outputs
    analyzer_result: AnalyzerResult | None = None
    ladder: list[TagSet] | None = None
    chosen_set: TagSet | None = None
    app_ids: list[int] | None = None          # после Searcher
    games: list[GameCandidate] | None = None  # после Enricher
    passed: list[GameCandidate] | None = None # после Relevance Filter
    explanations: dict[int, str] | None = None

    # meta
    warnings: list[str] = []
    degraded: list[DegradedFlag] = []
    trace_ids: dict[str, str] = {}            # per-span
    sse_channel: SseChannel | None = None     # см. orchestrator.md §5
```

### 1.2. Вложенные модели

```python
class AnalyzerResult(BaseModel):
    phrases: list[str]
    filters: QueryFilters
    sort: Literal["relevance", "release_desc", "price_asc", "reviews_desc"]

class QueryFilters(BaseModel):
    release_year_min: int | None = None
    release_year_max: int | None = None
    price_max_minor: int | None = None        # в минорных единицах (коп/цент)
    language: str | None = None

class TagSet(BaseModel):
    tag_ids: list[int]                        # для Steam search
    tag_names: list[str]                      # для логов, трейсов
    width: Literal["narrow", "medium", "wide", "last_resort"]
    ladder_step: int                          # 0..3

class GameCandidate(BaseModel):
    app_id: int
    name: str
    appdetails: AppDetails                    # см. specs/tools.md §1.4
    player_count: PlayerCount | None          # см. specs/tools.md §3.4
    tag_match_score: float                    # из Tag Selector
    rank_score: float                         # rule-based

class DegradedFlag(BaseModel):
    code: str                                 # "llm_fallback", "online_unavailable", ...
    reason: str
    node: str                                 # какой узел выставил
```

### 1.3. Правила работы

- **Immutable-by-convention**: каждая нода возвращает новый state (или словарь с полями для merge). LangGraph делает merge.
- **Сериализуемость**: RequestState должен сериализоваться в JSON (для трейсов и потенциального checkpointer'а). `sse_channel` помечен `exclude=True`.
- **После завершения запроса**: state **не сохраняется долгосрочно**. В Langfuse уходит редактированная копия без `raw_query` (только санитизированная версия).

## 2. Session state (Redis)

**Единственная** сессионная сущность PoC — `seen_app_ids` для фичи «ещё 5».

### 2.1. Схема

| Параметр | Значение |
|---|---|
| Ключ | `session:{session_id}:seen_app_ids` |
| Тип Redis | `SET` |
| Значение | множество `app_id` (integer как string) |
| TTL | 900 секунд (15 минут) |
| Set-операции | `SADD` на этапе финализации ответа, `SMEMBERS` на этапе Enricher |

### 2.2. Работа

- `session_id` генерирует **фронт** (UUIDv4), backend не создаёт session сам.
- При первом запросе с новым `session_id` — ключа нет, `SMEMBERS` вернёт пустое множество.
- После успешного ответа — `SADD session:{id}:seen_app_ids app_id1 app_id2 ...` + `EXPIRE session:{id}:seen_app_ids 900`.
- При «ещё 5» — Enricher исключает из кандидатов `app_id` из множества **до** вызовов `appdetails`.
- Истечение TTL — множество пропадает; пользователь может снова увидеть ранее показанные игры (допустимо).

### 2.3. Failure modes

| Случай | Поведение |
|---|---|
| Redis down | Session-фича не работает: SMEMBERS возвращает пустое множество, SADD тихо пропускается. Warn-лог. Степень деградации — visible: пользователь повторно увидит те же игры на «ещё 5». |
| Ключ не существует (TTL истёк) | Считаем пустым множеством — нормальный сценарий. |
| Коллизия `session_id` (UUIDv4) | Теоретически невозможна; если случится — пользователь увидит seen чужой session. Impact ограничен (нет PII в множестве). |

### 2.4. Что НЕ хранится в session

- История запросов.
- Feedback (он уходит в отдельную `feedback`-таблицу, **не** привязан к session как к «профилю»).
- Preferences.
- Эмбеддинги / персонализация.

## 3. Long-term memory

**Не реализуем.** Это принципиальное решение, мотивированное governance §3:

- Нет авторизации, Steam ID не собираем.
- Любая persist между сессиями создаёт privacy-риск.
- Эволюция (например, профили предпочтений) — предмет отдельного дизайна + privacy-review.

## 4. Context budget (per agent)

Повтор таблицы из [`../system-design.md`](../system-design.md) §4.4 с уточнениями для исполнителя.

| Шаг | System prompt | User/Context | Output cap | Жёсткий total |
|---|---|---|---|---|
| Query Analyzer | ~400 | ~200 (запрос + 1-shot) | 200 | 1000 |
| Tag Selector | ~500 | ~1000 (фразы + ~20 кандидатов) | 300 | 1800 |
| Relevance Filter | ~500 | ~2000 (10 × short_description 200 симв) | 400 | 2900 |
| Explainer (per game) | ~500 | ~1500 (about_the_game 2000 симв + запрос) | 150 | 2150 |

### 4.1. Enforcement

LLM-клиент считает `tokens_in + max_tokens`. Если превышает hard cap — **truncate** по правилу агента, warn-лог, метрика `context_truncate_total{step}`.

### 4.2. Truncate-правила

| Агент | Стратегия |
|---|---|
| Query Analyzer | Usercode: запрос `[:500]` (guardrail уже обрезал). Дальше не режем — если всё ещё превышает, это баг промпта. |
| Tag Selector | Отрезаем хвост кандидатов с наименьшим score до влезания. |
| Relevance Filter | Режем `short_description` каждой игры 200→150→100 симв. Если всё ещё не влазит — обрезаем список игр до топ-5 по rank_score. |
| Explainer | Режем `about_the_game` 3000→2000→1500 симв. Если всё ещё не влазит — fallback на `short_description`. |

### 4.3. Request-level budget

- Нормально: ≤ 15k токенов.
- Warn: > 15k → лог + метрика `request_tokens_p95`.
- Truncate: > 25k — применяется последнее правило агента (governance R27).

## 5. Redactor (отдельно от memory, но живёт рядом)

PII-redactor применяется **перед** любой записью в:
- логи (loguru);
- Langfuse-трейс (атрибут `user_query_redacted`);
- `feedback`-таблицу.

Маски: email, телефон (E.164 и локальные), имя (если совпало с common names — осторожно, FP высоки), номера карт (Luhn-check).

В `RequestState.raw_query` поле живёт **только в памяти процесса**; оно не сериализуется в трейс. Для персистентного лога используется `redacted_query = redactor(raw_query)`.

## 6. Тесты

Папка `tests/memory/`:

- `test_request_state_roundtrip.py` — `RequestState.model_dump_json()` не теряет полей (кроме `sse_channel`).
- `test_session_ttl.py` — SADD + EXPIRE → через 16 мин ключа нет.
- `test_session_redis_down.py` — имитация недоступного Redis: `SMEMBERS` → `[]`, SADD не бросает исключение.
- `test_session_collision.py` — два запроса с одним `session_id` корректно склеивают множества.
- `test_context_truncate_relevance_filter.py` — 10 игр с описаниями по 1000 симв → срабатывает truncate 200→150→100, warn-лог.
- `test_context_truncate_explainer.py` — `about_the_game` 6000 симв → обрезка до 1500, метрика инкременится.
- `test_redactor_email.py` — `user@example.com` → `<email>` в redacted query.
- `test_redactor_phone.py` — `+7 999 123-45-67` → `<phone>`.
