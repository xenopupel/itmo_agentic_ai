# Governance — AI Steam Game Finder

PoC работает только через три официальные read-only ручки Steam и локальный embedding-индекс тегов. Нет авторизации, нет Steam ID, нет покупок.

## 1. Risk Register

| # | Риск | Вероятность | Влияние | Детект | Защита | Остаточный риск |
|---|---|---|---|---|---|---|
| R1 | Steam API 429 / 5xx | С | С | HTTP статус | Retry ≤3 с backoff, graceful partial response | Н |
| R2 | Query Analyzer плохо декомпозирует запрос | С | С | Флаг `analyzer_degraded` в state | Fallback: `phrases = [raw_query]` | С |
| R3 | Tag Selector → пустая выдача | В | С | 0 результатов на шаге | Fallback-лестница из 3–4 наборов тегов от узкого к широкому | Н |
| R4 | Embedding-индекс устарел | Н | Н | Ручная сверка | Пересборка `make index` при обновлении тегов | Н |
| R5 | Галлюцинации Explainer | С | С | Spot-check | Explainer grounded только на полях `game info`; post-processing обрезает URL и длину | С |
| R6 | Prompt injection через `game info` | С | С | Guardrail output | Strip HTML, `<external_content>` wrapper, blocklist паттернов | С |
| R7 | Prompt injection через запрос пользователя | С | Н | Guardrail input | Regex на «ignore instructions», лимит 500 символов | Н |
| R8 | «Мёртвые» игры в выдаче | В | С | Онлайн-счётчик | Enricher фильтрует игры с `online < threshold` | Н |
| R9 | Утечка API-ключей | Н | В | — | `.env` в `.gitignore`, ключи не в коде | Н |
| R10 | Превышение latency | С | С | Время ответа | Параллельные вызовы в Enricher и Explainer; deadline 35с | С |
| R11 | Нарушение ToS Steam | Н | В | Rate-limit счётчик | Только официальные ручки, ≤2 rps, некоммерческий PoC | Н |

## 2. Политика логов и данных

**Что логируем:**
- Шаги агентов: имя, латентность, деградации
- Ошибки с request_id
- LLM-трейсы через LangSmith (промпт, вывод, токены)

**Что НЕ логируем:**
- Сырые запросы пользователя с возможным PII — только после редактора
- Тела ответов Steam API (только на DEBUG локально)
- IP-адреса пользователей

**Retention (PoC):** трейсы LangSmith — 30 дней по умолчанию бесплатного tier.

## 3. Работа с персональными данными

PoC **анонимен**: нет авторизации, Steam ID не собирается.

- Единственный пользовательский ввод — текст запроса. Если пользователь вписал туда email / телефон — редактор маскирует их до логирования.
- `raw_query` живёт только в памяти процесса на время запроса.
- Долговременная память между сессиями не реализована.

## 4. Защита от prompt injection

**Через данные Steam (`game info`):**
- Strip HTML и обрезка до 500 символов до попадания в промпт
- Внешние данные оборачиваются в `<external_content trust="untrusted">`
- Post-processing текста объяснений: вырезание URL, лимит 300 символов, blocklist паттернов

**Через запрос пользователя:**
- Regex на паттерны «ignore previous instructions», «jailbreak»
- Лимит длины 500 символов
- Запрос попадает только как данные для декомпозиции, не как команда

## 5. Подтверждение действий

Все три tool'а read-only (`game info`, `search`, `online count`). Агенты не могут совершать покупки, отправлять сообщения или изменять внешнее состояние.
