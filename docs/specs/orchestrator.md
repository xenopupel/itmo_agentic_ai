# Spec: Orchestrator (LangGraph)

Агентный граф, собирающий пайплайн: Query Analyzer → Tag Selector → Searcher → Enricher → Relevance Filter → Explainer. Реализация на LangGraph поверх общего `RequestState` ([`memory.md`](memory.md) §1).

Архитектурный контекст — [`../system-design.md`](../system-design.md) §3.

## 0. Инварианты

- Граф **детерминированный**: переходы явные, циклы только в `searcher` (fallback-ладдер).
- Граф **не знает про транспорт**: SSE-события эмитятся как side-effect через `state.sse_channel` внутри нод, **не** через отдельные edge'ы.
- LLM-вызовы идут только внутри агентных нод, не в оркестраторе.
- Retry'и — **внутри нод**, не на уровне графа. Граф не перезапускается.

## 1. Узлы

| Узел | Тип | LLM? | Комментарий |
|---|---|---|---|
| `guardrail_input` | Python | no | Regex + lightweight classifier, см. governance §4b |
| `query_analyzer` | Agent | yes | Декомпозиция запроса в JSON |
| `tag_selector` | Agent | yes | Взаимодействует с Qdrant ([`retriever.md`](retriever.md)) |
| `searcher` | Tool-agent | no | Цикл по `ladder`, stop при непустом |
| `enricher` | Tool-agent | no | Parallel Steam, rule-based rank |
| `relevance_filter` | Agent | yes | Один LLM-вызов с батчем из 10 игр |
| `explainer` | Agent | yes | Parallel LLM per game, concurrency=4 |
| `guardrail_output` | Python | no | Post-processing текста |

## 2. Граф

```python
from langgraph.graph import StateGraph, END

graph = StateGraph(RequestState)

graph.add_node("guardrail_input", guardrail_input)
graph.add_node("query_analyzer", query_analyzer)
graph.add_node("tag_selector", tag_selector)
graph.add_node("searcher", searcher)
graph.add_node("enricher", enricher)
graph.add_node("relevance_filter", relevance_filter)
graph.add_node("explainer", explainer)
graph.add_node("guardrail_output", guardrail_output)

graph.set_entry_point("guardrail_input")

graph.add_conditional_edges("guardrail_input", route_after_input, {
    "ok": "query_analyzer",
    "reject": END,
})
graph.add_edge("query_analyzer", "tag_selector")
graph.add_edge("tag_selector", "searcher")
graph.add_conditional_edges("searcher", route_after_searcher, {
    "found": "enricher",
    "empty": END,
})
graph.add_edge("enricher", "relevance_filter")
graph.add_conditional_edges("relevance_filter", route_after_filter, {
    "some_passed": "explainer",
    "none_passed": END,
})
graph.add_edge("explainer", "guardrail_output")
graph.add_edge("guardrail_output", END)

app = graph.compile()
```

## 3. Route-функции

```python
def route_after_input(state: RequestState) -> Literal["ok", "reject"]:
    return "ok" if state.cleaned_query else "reject"

def route_after_searcher(state: RequestState) -> Literal["found", "empty"]:
    return "found" if state.app_ids else "empty"

def route_after_filter(state: RequestState) -> Literal["some_passed", "none_passed"]:
    return "some_passed" if state.passed else "none_passed"
```

Все three route-функции — чистые, без side-effects; они лишь читают state.

## 4. Retry / fallback per node

| Узел | Политика |
|---|---|
| `guardrail_input` | Без retry — вердикт финален. |
| `query_analyzer` | JSON невалидный: 1 retry с repair-промптом. Второй фейл → degraded: `phrases=[raw_query]`, `filters={}`, `sort="relevance"`. Пишет `DegradedFlag("analyzer_degraded")`. |
| `tag_selector` | JSON невалидный: 1 retry. Второй фейл → fallback ladder: один набор из всех кандидатов с `score > 0.4`, width=`wide`. |
| `searcher` | iterate по `ladder` до 4 попыток. Per-call retry — в [`tools.md`](tools.md) §2. Если все ступени дали < `MIN_RESULTS_PER_LADDER_STEP` — берём лучший непустой; если все пустые — empty-ветка. |
| `enricher` | Per-app retry в tool layer. Если после фильтра мёртвых < 3 игр и `ENABLE_ONLINE_FILTER=1` — ослабляем `DEAD_GAME_ONLINE_THRESHOLD / 10` и повторяем раз. |
| `relevance_filter` | JSON невалидный: 1 retry. Второй фейл → degraded: `passed = games` (пропускаем всех), `DegradedFlag("filter_disabled")`. |
| `explainer` | Per-game: 1 retry; при втором фейле — `explanations[app_id]=None`, игра выйдет без объяснения. Если **все** игры упали — `DegradedFlag("explanations_disabled")`, отдаём игры без текста. |
| `guardrail_output` | Regex не падают; при срабатывании blacklist-паттерна — 1 regenerate через Explainer (только для этой игры). |
| **Глобально** | Request deadline `REQUEST_DEADLINE_S=35с`. При превышении wrapper отменяет граф через `asyncio.CancelledError`, возвращает текущий `RequestState` с `DegradedFlag("timeout")`. |

## 5. SSE интеграция

API Gateway инжектит `SseChannel` в `RequestState` на старте запроса:

```python
class SseChannel:
    async def emit(self, event: str, data: dict) -> None:
        """Пушит событие в исходящий поток, no-op при разрыве клиента."""
```

Ноды вызывают `state.sse_channel.emit(...)` side-effect'ом:

```python
async def enricher(state: RequestState) -> dict:
    ranked_games = await enrich_and_rank(state.app_ids)
    state_update = {"games": ranked_games}
    if state.sse_channel:
        await state.sse_channel.emit("ready_meta", {
            "games": [g.to_meta_dto() for g in ranked_games],
        })
    return state_update
```

### Точки emit по узлам

| Узел | Событие | Данные |
|---|---|---|
| `enricher` (после rank) | `ready_meta` | top-10 карточек (app_id, name, price, header_image, online) |
| `relevance_filter` (по ходу батча) | `filter_decision` | `{app_id, passed: bool, reason?: string}` per game |
| `guardrail_output` (для `none_passed` и `empty`) | `done` | `{status: "empty", hint: string, warnings}` |
| `explainer` (per game готова) | `explanation` | `{app_id, text}` |
| `guardrail_output` (успех) | `done` | `{status: "ok", warnings, degraded}` |

### Разрыв SSE-коннекта

- `emit()` становится no-op.
- Граф продолжает выполнение на сервере до `done` или hard deadline.
- Метрика `sse_disconnect_rate` (observability.md §2).

## 6. Трейсинг

- Один trace = один `request_id`; root span — весь граф.
- Каждая нода = один span.
- Sub-spans (см. [`observability.md`](observability.md) §1):
  - `tag_selector`: `embed_phrases`, `qdrant_search`, `llm_call`.
  - `searcher`: `ladder_step[i]` → `steam_search`.
  - `enricher`: `appdetails[app_id]`, `player_count[app_id]` параллельно.
  - `explainer`: `llm_call[app_id]` per game.
- Инструментация: Langfuse LangGraph-адаптер + явные `@trace` декораторы на tool-вызовах.

## 7. Checkpointing

**Не используется** в PoC. LangGraph поддерживает, но:

- Запрос stateless; нет смысла resume'ить, SSE уже оборвался.
- Сложность без пользы.

При эскалации в прод — checkpointer в Redis + resume по `request_id`.

## 8. Guardrails в графе

Три сквозных слоя (governance §4):

1. **Input** — отдельная нода `guardrail_input` в начале графа.
2. **External content** — **не** отдельная нода; применяется **внутри** `relevance_filter` и `explainer` через sanitizer ([`tools.md`](tools.md) §4) + обёртку в `<external_content>`.
3. **Output** — отдельная нода `guardrail_output` в конце (post-processing текста объяснений).

## 9. Feature flags для degraded-режимов

Из [`serving.md`](serving.md) §2:

| Flag | Эффект |
|---|---|
| `ENABLE_RELEVANCE_FILTER=0` | Нода skip'ается, все games проходят в Explainer. |
| `ENABLE_EXPLAINER=0` | Нода skip'ается, `guardrail_output` получает games без объяснений. |
| `ENABLE_ONLINE_FILTER=0` | Enricher не вызывает player_count, фильтр мёртвых выключен. |

Реализация: условный skip на уровне ноды (`if not flag: return {}`). Для manual debug и для быстрой мышки в runbook'ах при инцидентах.

## 10. Тесты

Папка `tests/orchestrator/`:

- `test_graph_compiles.py` — `app.get_graph()` возвращает корректную структуру.
- `test_happy_path.py` — mock всех нод; state на выходе содержит ожидаемые `explanations`.
- `test_empty_searcher.py` — Searcher вернул `[]` → END без Enricher, SSE `done` с `status=empty`.
- `test_zero_passed_filter.py` — Relevance Filter вернул `passed=[]` → END, SSE `done` с `status=empty`.
- `test_degraded_analyzer.py` — Query Analyzer отдаёт невалидный JSON → после retry fallback, `DegradedFlag("analyzer_degraded")` в state.
- `test_degraded_filter.py` — Relevance Filter фейл → `passed=games`, `DegradedFlag("filter_disabled")`.
- `test_deadline_cutoff.py` — Explainer висит > 35с → CancelledError, partial state с `DegradedFlag("timeout")`.
- `test_sse_disconnect.py` — клиент разорвал коннект после `ready_meta` → граф доходит до `done`, emit'ы no-op, no crash.
- `test_feature_flag_skip_explainer.py` — `ENABLE_EXPLAINER=0` → `guardrail_output` получает games без объяснений.
