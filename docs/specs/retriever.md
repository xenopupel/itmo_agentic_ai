# Spec: Retriever (Tag Embedding RAG)

Контур retrieval — единственный источник знания вне трёх Steam-ручек. Даёт Tag Selector'у короткий список релевантных тегов на каждую семантическую фразу запроса.

Архитектурный контекст — [`../system-design.md`](../system-design.md) §5.

## 0. Инварианты

- Индексируются **только теги Steam**, не игры.
- Список тегов — разовый парсинг со SteamDB.info, артефакт в репозитории.
- Эмбеддинг-модель и Qdrant — локально, без внешних вызовов.
- Tag Selector **не получает** полный список тегов в промпт — только top-K кандидатов от Qdrant.

## 1. Источник данных

| Параметр | Значение |
|---|---|
| Файл | `data/steam_tags.json` |
| Формат | массив объектов `{tag_id: int, name: str, description_short: str}` |
| Размер | ~450 тегов, ~50 KB |
| Парсер | `scripts/parse_steamdb_tags.py` — разовый запуск, не часть runtime |
| Обновление | ручной прогон скрипта + diff-чек, ~1 раз/месяц (governance R6) |
| Source of truth | SteamDB.info (он парсит страницу Steam тегов) |

## 2. Embedding-модель

| Параметр | Значение |
|---|---|
| Модель | `BAAI/bge-small-en-v1.5` |
| Размерность | 384 |
| Distance | cosine |
| Runtime | `sentence-transformers`, локально, **CPU** |
| Размер весов | ~120 MB |
| Тротлинг | не нужен: ~20мс на фразу на CPU, фраз на запрос 2–5 |

**Prompt template для тега** (при индексации): `f"{name}: {description_short}"`.
**Prompt для запроса** (онлайн): фраза как есть (английская — Query Analyzer переводит, R3).

## 3. Индекс (Qdrant)

| Параметр | Значение |
|---|---|
| Коллекция | `steam_tags` |
| Vector size | 384 |
| Distance | cosine |
| HNSW | `m=16`, `ef_construct=100`, `ef=64` |
| Payload per point | `{tag_id, name, description_short, source_version}` |
| Размер в памяти | ~20 MB |

`source_version` в payload = хеш `data/steam_tags.json`; используется startup-чеком в `scripts/bootstrap.py` (см. [`serving.md`](serving.md) §6).

## 4. Offline build (`tag_index_builder`)

Pipeline `scripts/build_tag_index.py`:

1. Загрузить `data/steam_tags.json`.
2. Посчитать sha256 содержимого → `new_version`.
3. Если Qdrant коллекция уже существует и `payload.source_version == new_version` — skip.
4. Иначе: дропнуть коллекцию, пересчитать эмбеддинги, upsert батчами по 64.
5. Smoke-тест: 5 фикстурных запросов → top-1 должен совпадать с ожидаемым `tag_id` (fixtures: `tests/retriever/fixtures/smoke_queries.jsonl`).
6. Если smoke-тест падает — rollback не делаем (коллекция уже дропнута), выбрасываем ошибку — процесс bootstrap падает, контейнер не стартует.

Запускается:
- на первом `make setup` (локально);
- автоматически из `bootstrap.py` при несовпадении версий (см. serving.md §6).

## 5. Online search

Вызывается из ноды `tag_selector` графа:

```python
async def retrieve_candidates(phrases: list[str]) -> list[TagCandidate]:
    model = get_embedding_model()  # singleton
    query_vectors = model.encode(phrases, convert_to_numpy=True)

    candidates_by_phrase = await asyncio.gather(*[
        qdrant.search(
            collection_name="steam_tags",
            query_vector=vec,
            limit=TOP_K,       # 8
            with_payload=True,
        )
        for vec in query_vectors
    ])

    # merge + dedup by tag_id, keep best score per tag
    merged: dict[int, TagCandidate] = {}
    for phrase, hits in zip(phrases, candidates_by_phrase):
        for hit in hits:
            c = TagCandidate(
                tag_id=hit.payload["tag_id"],
                name=hit.payload["name"],
                description_short=hit.payload["description_short"],
                score=hit.score,
                matched_phrase=phrase,
            )
            if c.tag_id not in merged or merged[c.tag_id].score < c.score:
                merged[c.tag_id] = c
    return sorted(merged.values(), key=lambda x: -x.score)
```

`TOP_K = 8` per фраза; после merge — обычно 15–25 уникальных кандидатов на запрос.

## 6. Контракт `TagCandidate`

```python
class TagCandidate(BaseModel):
    tag_id: int
    name: str
    description_short: str
    score: float              # cosine similarity (-1..1, на практике 0.2..0.9)
    matched_phrase: str       # какая фраза дала этот тег
```

Передаётся в LLM Tag Selector как список; LLM возвращает JSON с ладдером наборов `tag_id`. Whitelist-валидация (§7) отбрасывает tag_id, которых нет в `data/steam_tags.json`.

## 7. Failure modes

| Случай | Поведение |
|---|---|
| Qdrant down (`/readyz` fail) | Honest fail: 503 пользователю (system-design §7.1). RAG обязателен, degraded-режима нет. |
| Top-1 score < 0.3 для фразы | Фраза помечается `low_confidence`; Tag Selector в system prompt получает предупреждение «эта фраза слабо совпала с тегами». |
| Пустой результат от Qdrant для всех фраз | Honest fail с hint переформулировать (редкий случай). |
| LLM вернул `tag_id`, которого нет в whitelist | Отбрасываем этот tag; warn-лог; метрика `tag_selector_unknown_tag_rate`. |
| Diff `data/steam_tags.json` > 2% при плановом апдейте | Алерт `tag_index_drift` (governance R6) → ручной review → пересборка. |
| Embedding-модель не загрузилась на старте | Backend не стартует (crash loop); алерт на health check. |

## 8. Обновление индекса

Процесс ручной (cron нет в PoC):

```bash
# скачать свежий список тегов
python scripts/parse_steamdb_tags.py --out data/steam_tags.json

# diff-чек
python scripts/check_tag_diff.py   # warn, если изменений > 2%

# пересборка
python scripts/build_tag_index.py
```

Всё версионируется через sha256 файла. `bootstrap.py` сам подхватит новый индекс при рестарте backend'а.

## 9. Тесты

Папка `tests/retriever/`:

- `test_build_index.py` — smoke-сборка на фикстуре из 10 тегов; проверка что коллекция создана, smoke-query проходит.
- `test_online_search.py` — recall@5 ≥ 0.8 на `fixtures/queries_to_tags.jsonl` (50 пар).
- `test_embedding_determinism.py` — один и тот же вход → один и тот же вектор (для воспроизводимости трейсов).
- `test_unknown_tag_filter.py` — LLM-output содержит `tag_id=999999999` → он отфильтровывается до Searcher'а.
- `test_low_confidence_flag.py` — фраза с заведомо низкой близостью → `low_confidence=true` в state.
- `test_source_version_mismatch.py` — изменили `steam_tags.json` → bootstrap пересобирает индекс.
