# Spec: Tool Layer (Steam API)

Полные контракты трёх Steam-ручек, используемых в PoC, + операционные правила (timeout, retry, кеш, circuit breaker, sanitizer, normalizer). Общая архитектура ссылается на этот документ из [`system-design.md`](../system-design.md) §6.

## 0. Инварианты

- **Ключ доступа**: ни одна из трёх ручек не требует Steam API key (публичный storefront + публичный Web API метод).
- **Хосты**: `store.steampowered.com` (Storefront, ручки 1 и 2) и `api.steampowered.com` (Web API, ручка 3). Rate-limit и circuit breakers — **per host**.
- **Side effects**: все ручки read-only (см. governance §6).
- **Клиент**: единый `httpx.AsyncClient` per-host, с общим retry/backoff хелпером и декоратором для кеша.
- **Кеш**: Redis, ключ `steam:{host}:{endpoint}:{params_hash}`, значение — JSON-ответ + `fetched_at`.
- **Нормализация**: каждый клиент возвращает внутренний DTO (см. секции ниже), а не сырой ответ Steam.

---

## 1. `GET /api/appdetails` (Storefront)

### 1.1. Назначение

Получение детальной карточки приложения (game/dlc/software/demo) по `app_id`. Источник для Enricher и Explainer.

### 1.2. Запрос

`GET https://store.steampowered.com/api/appdetails`

| Param | Type | Required | Default | Notes |
|---|---|---:|---|---|
| `appids` | integer | yes | — | В PoC — **всегда один app_id**. Batch (`1,2,3`) не используется: часть id возвращает `success: false`, ответ шумный. |
| `cc` | string (ISO country) | no | `ru` для PoC | Влияет на `price_overview`, регионы. |
| `l` | string (locale) | no | `english` | Язык строковых полей. В PoC — english, чтобы грамотно работал Relevance Filter и Explainer. |

### 1.3. Контракт ответа (сырой)

Top-level: объект с **динамическим ключом** = строковое представление `app_id`.

```json
{
  "<app_id>": {
    "success": true,
    "data": { ... }
  }
}
```

#### 1.3.1. Поля `data` (полное описание)

##### Core identity
| Path | Type | Req. | Nullable | Example |
|---|---|---:|---:|---|
| `type` | string | yes | no | `"game"` |
| `name` | string | yes | no | `"Worms Armageddon"` |
| `steam_appid` | integer | yes | no | `217200` |
| `required_age` | integer | yes | no | `0` |
| `is_free` | boolean | yes | no | `false` |

##### Descriptions & media
| Path | Type | Req. | Nullable | Notes |
|---|---|---:|---:|---|
| `detailed_description` | string (HTML) | yes | no | HTML |
| `about_the_game` | string (HTML) | yes | no | HTML |
| `short_description` | string | yes | no | Plain text |
| `supported_languages` | string (HTML) | yes | no | HTML |
| `header_image` | string(url) | yes | no | |
| `capsule_image` | string(url) | yes | no | |
| `capsule_imagev5` | string(url) | yes | no | |
| `website` | string | no | yes | Может быть пустой |

##### Requirements (полиморфные — могут быть `{}` / `[]` / `{minimum, recommended}`)
| Path | Type | Req. | Nullable |
|---|---|---:|---:|
| `pc_requirements` | object \| array | no | yes |
| `pc_requirements.minimum` | string (HTML) | no | yes |
| `pc_requirements.recommended` | string (HTML) | no | yes |
| `mac_requirements` | object \| array | no | yes |
| `linux_requirements` | object \| array | no | yes |

##### Companies & pricing
| Path | Type | Req. | Nullable | Notes |
|---|---|---:|---:|---|
| `developers` | array[string] | no | yes | |
| `publishers` | array[string] | no | yes | |
| `price_overview` | object | no | yes | Отсутствует у free / unreleased |
| `price_overview.currency` | string (ISO-like) | yes* | no | |
| `price_overview.initial` | integer | yes* | no | Цена в минимальных единицах валюты |
| `price_overview.final` | integer | yes* | no | Цена после скидки |
| `price_overview.discount_percent` | integer | yes* | no | |
| `price_overview.initial_formatted` | string | no | yes | |
| `price_overview.final_formatted` | string | no | yes | |

\* Обязательны, если `price_overview` присутствует.

##### Packages (опускаем в DTO — PoC не показывает edition-ы)
| Path | Type | Notes |
|---|---|---|
| `packages` | array[integer] | Не используется |
| `package_groups` | array[object] | Не используется |

##### Platforms, taxonomy, assets
| Path | Type | Req. | Nullable | Notes |
|---|---|---:|---:|---|
| `platforms` | object | no | yes | |
| `platforms.windows` | boolean | yes* | no | |
| `platforms.mac` | boolean | yes* | no | |
| `platforms.linux` | boolean | yes* | no | |
| `categories` | array[object] | no | yes | |
| `categories[].id` | integer | yes | no | |
| `categories[].description` | string | yes | no | |
| `genres` | array[object] | no | yes | |
| `genres[].id` | **string** | yes | no | **Смешение типов** — id приходит строкой |
| `genres[].description` | string | yes | no | |
| `screenshots` | array[object] | no | yes | |
| `screenshots[].id` | integer | yes | no | |
| `screenshots[].path_thumbnail` | string(url) | yes | no | |
| `screenshots[].path_full` | string(url) | yes | no | |

##### Social proof & release
| Path | Type | Req. | Nullable | Notes |
|---|---|---:|---:|---|
| `recommendations` | object | no | yes | Может отсутствовать у новинок |
| `recommendations.total` | integer | yes* | no | Число положительных рекомендаций |
| `release_date` | object | no | yes | |
| `release_date.coming_soon` | boolean | yes* | no | |
| `release_date.date` | string | yes* | no | Локализованная, не ISO |

##### Support & background
| Path | Type | Req. | Nullable |
|---|---|---:|---:|
| `support_info` | object | no | yes |
| `support_info.url` | string | no | yes |
| `support_info.email` | string | no | yes |
| `background` | string(url) | no | yes |
| `background_raw` | string(url) | no | yes |

##### Content descriptors & ratings
| Path | Type | Req. | Nullable | Notes |
|---|---|---:|---:|---|
| `content_descriptors` | object | no | yes | |
| `content_descriptors.ids` | array[integer] | no | yes | |
| `content_descriptors.notes` | string | no | yes | |
| `ratings` | object | no | yes | Динамический объект по рейтинговым системам |
| `ratings.<agency>.rating` | string | no | yes | `esrb`, `pegi`, … |
| `ratings.<agency>.descriptors` | string | no | yes | |

### 1.4. Внутренний DTO (после normalize)

```python
class AppDetails(BaseModel):
    app_id: int
    success: bool
    type: Literal["game", "dlc", "software", "demo", "music", "video", "unknown"] = "unknown"
    name: str | None = None
    is_free: bool = False
    short_description: str | None = None          # после strip_html
    about_html: str | None = None                 # raw HTML для Explainer, sanitized
    header_image: str | None = None
    price: PriceDTO | None = None                 # currency, amount_minor, formatted
    platforms: dict[str, bool] = {}               # {"windows": true, "mac": false, "linux": false}
    genres: list[str] = []                        # description only, id отбрасываем
    categories: list[str] = []                    # description only
    release_date_raw: str | None = None           # локализованная строка
    coming_soon: bool = False
    recommendations_total: int | None = None
    developers: list[str] = []
    publishers: list[str] = []
    fetched_at: datetime
    cache_hit: bool = False
```

**Правила normalize**:
- `genres[].id` (string) → отбрасываем; остаётся только `description`.
- `price_overview` → `PriceDTO(currency, amount_minor=final, formatted=final_formatted)`. Если нет — `None`.
- `short_description`, `about_the_game` → sanitizer: `bleach.clean(tags=[], strip=True)` + ограничение длины (short ≤ 500, about ≤ 4000 символов).
- `release_date.date` — сохраняем как есть; парсинг в дату не критичен для PoC (формат локализованный, нестабильный).
- Отсутствующие поля → `None`/пустые списки; не крашимся.

### 1.5. Операционные правила

| Правило | Значение |
|---|---|
| Timeout | connect 3с / read 5с |
| Retry | 3 попытки, exp backoff 0.5/1/2с ±jitter |
| Кеш TTL | 7 дней (игры меняются редко) |
| Кеш ключ | `steam:store:appdetails:{app_id}:{cc}:{l}` |
| Circuit breaker | общий на Storefront — см. §1.7 |
| Concurrency | ≤ 8 одновременных в Enricher (bounded semaphore) |
| Obligatory rate-limit | ≤ 2 rps на Storefront (общее ведро с `search/results`) |

### 1.6. Failure modes

| Случай | Поведение |
|---|---|
| HTTP 429 | Retry с удвоенным backoff; если повторяется — warn, кеш на 2× TTL |
| HTTP 5xx | Retry до 3; финальный фейл → ошибка на уровне Enricher'а, app_id пропускается, warn-лог |
| `<app_id>.success: false` | app_id пропускается, warn-лог; не считается ошибкой клиента |
| Поле `name` отсутствует | DTO возвращается с `name=None`; Explainer пропустит эту игру (см. system-design §7.1) |
| HTML в `short_description` ломает sanitizer | Fallback на strip_tags-regex; если и это ломается — поле `null` + warn |
| Redis down | Cache bypass, прямой вызов Steam, warn-лог |

### 1.7. Circuit breaker

Общий для всего Storefront — считает ошибки и `search/results`, и `appdetails` в одну корзину:
- **Threshold**: 10 fails за 60с.
- **Open duration**: 30с.
- **Half-open**: 1 запрос.
- **При OPEN** — ни `search`, ни `appdetails` не вызываются; пайплайн уходит в degraded-режим (см. system-design §7.1).

---

## 2. `GET /search/results` (Storefront, JSON)

### 2.1. Назначение

Поиск игр по комбинации tag_id с возвратом ранжированного списка карточек. Источник для Searcher.

### 2.2. Запрос

`GET https://store.steampowered.com/search/results/`

| Param | Type | Required | Default | Notes |
|---|---|---:|---|---|
| `json` | integer (boolean-like) | yes | `1` | Просит JSON-ответ |
| `tags` | string | yes | — | CSV-список tag_id: `9,3859,1685` |
| `cc` | string (ISO country) | no | `ru` | |
| `sort_by` | string | no | — | `Released_DESC`, `Reviews_DESC`, `Name_ASC`, `Price_ASC`, … |

### 2.3. Контракт ответа (сырой)

```json
{
  "desc": "",
  "items": [
    {
      "name": "Counter-Strike 2",
      "logo": "https://shared.akamai.steamstatic.com/store_item_assets/steam/apps/730/capsule_sm_120.jpg?t=1749053861"
    }
  ]
}
```

| Field | Type | Required | Nullable | Notes |
|---|---|---:|---:|---|
| `desc` | string | yes | no | Служебный; в примере пустой — не используем |
| `items` | array[object] | yes | no | Ранжированный список результатов |
| `items[].name` | string | yes | no | Название игры |
| `items[].logo` | string(url) | yes | no | URL capsule-картинки, **единственный источник `app_id`** |

**Критический момент**: в ответе **нет поля `app_id`**. Он извлекается из URL `logo`.

### 2.4. Извлечение `app_id`

- **Regex**: `r"/apps/(\d+)/"`
- **Пример**: `https://shared.akamai.steamstatic.com/store_item_assets/steam/apps/730/capsule_sm_120.jpg?t=1749053861` → `app_id = 730`.
- **Если regex не матчит** — item игнорируется с warn-логом; учитывается в метрике `search_logo_appid_extraction_rate` (governance §2). При систематическом расхождении (> 5% items/час) — алерт `logo_url_format_drift`.

### 2.5. Внутренний DTO

```python
class SearchItem(BaseModel):
    app_id: int              # извлечён из logo
    name: str                # из items[].name
    logo_url: str
    rank: int                # позиция в items[]

class SearchResult(BaseModel):
    filters: SearchFilters   # tags, cc, sort_by, эхо запроса
    items: list[SearchItem]  # после фильтрации items без app_id
    items_raw_count: int     # len(raw items)
    extraction_success_rate: float  # для метрики
    fetched_at: datetime
    cache_hit: bool = False
```

### 2.6. Операционные правила

| Правило | Значение |
|---|---|
| Timeout | connect 3с / read 5с |
| Retry | 3 попытки, exp backoff 0.5/1/2с ±jitter |
| Кеш TTL | 1 час |
| Кеш ключ | `steam:store:search:{sorted_tags}:{cc}:{sort_by}` |
| Circuit breaker | общий с `appdetails` (см. §1.7) |
| Concurrency | ≤ 1 (вызываем последовательно по ступеням лестницы) |

### 2.7. Failure modes

| Случай | Поведение |
|---|---|
| Пустой `items` | Searcher переходит к следующей ступени лестницы |
| HTTP 429 / 5xx | Retry; финальный фейл — переход к следующей ступени (не весь запрос) |
| Контракт изменился (нет `items`) | Ошибка на уровне клиента, circuit breaker пробьёт |
| `logo` без app_id паттерна | item пропускается, метрика |

---

## 3. `GET /ISteamUserStats/GetNumberOfCurrentPlayers/v1/` (Web API)

### 3.1. Назначение

Текущее число игроков онлайн — источник для Enricher, фильтра «мёртвых» игр.

### 3.2. Запрос

`GET https://api.steampowered.com/ISteamUserStats/GetNumberOfCurrentPlayers/v1/`

| Param | Type | Required | Notes |
|---|---|---:|---|
| `appid` | integer | yes | **singular**, `appid` (не `appids`) |

### 3.3. Контракт ответа

```json
{
  "response": {
    "player_count": 279,
    "result": 1
  }
}
```

| Field | Type | Required | Notes |
|---|---|---:|---|
| `response` | object | yes | |
| `response.player_count` | integer | yes | Point-in-time число игроков онлайн |
| `response.result` | integer | yes | `1` — успех; иные значения трактуем как soft-fail |

### 3.4. Внутренний DTO

```python
class PlayerCount(BaseModel):
    app_id: int               # добавляем на своей стороне
    player_count: int | None  # None при soft-fail
    collected_at: datetime
    status: Literal["ok", "soft_fail", "error"]
    cache_hit: bool = False
```

### 3.5. Операционные правила

| Правило | Значение |
|---|---|
| Timeout | connect 2с / read 3с |
| Retry | 2 попытки, exp backoff 0.5/1с ±jitter |
| Кеш TTL | 5 минут (volatile метрика) |
| Кеш ключ | `steam:web:player_count:{app_id}` |
| Circuit breaker | отдельный на Web API — см. §3.7 |
| Concurrency | ≤ 8 (параллельно с `appdetails` в Enricher) |
| Obligatory rate-limit | ≤ 5 rps на Web API |

### 3.6. Failure modes

| Случай | Поведение |
|---|---|
| `result != 1` | `status = "soft_fail"`, `player_count = None`; игра **не отсеивается** фильтром живости |
| HTTP 5xx | Retry; финальный фейл — `status = "error"`, ведёт себя как soft-fail |
| Breaker OPEN | Пропускаем весь шаг live-фильтра для всего запроса, пометка `online_unavailable` в ответе пользователю (см. system-design §7.1) |

### 3.7. Circuit breaker

Отдельный от Storefront:
- **Threshold**: 10 fails / 60с.
- **Open duration**: 60с.
- **Half-open**: 1 запрос.
- **При OPEN** — пайплайн продолжается без live-фильтра (degraded, но функциональный).

---

## 4. Sanitizer (общий для всех ручек)

Применяется к любому строковому полю, которое попадёт в LLM-промпт (в первую очередь `appdetails.about_the_game` и `appdetails.short_description`).

Pipeline:
1. `bleach.clean(tags=[], attributes={}, strip=True)` — удаление всех HTML-тегов и атрибутов.
2. Удаление управляющих и нулевых байтов: `re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", "", s)`.
3. Обрезка по длине: `short_description` ≤ 500, `about_the_game` ≤ 4000 символов.
4. Оборачивание в `<external_content source="steam" trust="untrusted">…</external_content>` при сборке промпта.

Тесты — на adversarial-описаниях (governance §4a).

---

## 5. Тесты клиента

Минимум в `tests/tools/`:
- `test_appdetails_contract.py` — фикстуры с реальными и синтетическими ответами (game, dlc, free, unreleased, с injection в `about_the_game`).
- `test_search_contract.py` — фикстуры с разным `items`, включая items без матча regex в logo.
- `test_player_count_contract.py` — happy path + `result=2` + timeout.
- `test_circuit_breakers.py` — открытие/закрытие на симулированных 5xx.
- `test_cache_keys.py` — нормализация ключей (порядок tag_id не должен влиять).
- `test_sanitizer.py` — adversarial HTML и injection-паттерны.

Фикстуры — в `tests/tools/fixtures/*.json`, синкаются с реальными ответами при старте сессии разработки через отдельный скрипт `scripts/refresh_steam_fixtures.py` (не в CI — требует живого Steam).
