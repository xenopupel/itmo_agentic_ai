import re
from typing import Optional
import httpx
from loguru import logger

from src.core.circuit_breaker import CircuitBreaker, CircuitBreakerOpenError, State
from src.core.redis_cache import cache_get, cache_set
from src.core import metrics
from src.core.metrics import _RollingRate

STORE = "https://store.steampowered.com"
WEB_API = "https://api.steampowered.com"

_LOGO_RE = re.compile(r"/apps/(\d+)/")
_HTML_RE = re.compile(r"<[^>]+>")

_storefront_breaker = CircuitBreaker(
    name="storefront",
    failure_threshold=10,
    window_s=60,
    open_duration_s=30,
)
_webapi_breaker = CircuitBreaker(
    name="webapi",
    failure_threshold=10,
    window_s=60,
    open_duration_s=60,
)

_CB_STATE = {State.CLOSED: 0, State.OPEN: 1, State.HALF_OPEN: 2}
_CACHE_TTL = {"search_by_tags": 3600, "get_game_info": 604800, "get_player_count": 300}

_rates: dict[str, dict[str, _RollingRate]] = {
    k: {"hit": _RollingRate(), "success": _RollingRate()}
    for k in ("search_by_tags", "get_game_info", "get_player_count")
}


def _strip_html(text: str) -> str:
    return _HTML_RE.sub("", text).strip()


def _parse_price(game: dict) -> Optional[str]:
    if game.get("is_free"):
        return "Free"
    po = game.get("price_overview")
    if po:
        return po.get("final_formatted")
    return None


async def search_by_tags(
    tag_ids: list[int],
    sort: str = "relevance",
    price_max: float | None = None,
) -> list[int]:
    endpoint = "search_by_tags"
    host = "store.steampowered.com"
    cache_key = f"steam:store:search:{','.join(str(t) for t in sorted(tag_ids))}:{sort}"

    cached = await cache_get(cache_key)
    if cached is not None:
        rate = _rates[endpoint]["hit"].record(True)
        metrics.cache_hit_rate.labels(endpoint=endpoint).set(rate)
        return cached

    rate = _rates[endpoint]["hit"].record(False)
    metrics.cache_hit_rate.labels(endpoint=endpoint).set(rate)
    metrics.steam_circuit_breaker_state.labels(host=host).set(
        _CB_STATE[_storefront_breaker.state]
    )

    _storefront_breaker.check()

    params: dict = {"json": "1", "tags": ",".join(str(t) for t in tag_ids)}
    sort_map = {"price": "Price_ASC", "reviews": "Reviews_DESC", "release_date": "Released_DESC"}
    if sort in sort_map:
        params["sort_by"] = sort_map[sort]
    if price_max is not None:
        params["maxprice"] = int(price_max)

    try:
        async with httpx.AsyncClient(timeout=8) as client:
            resp = await client.get(f"{STORE}/search/results/", params=params)
            resp.raise_for_status()
            data = resp.json()
        _storefront_breaker.record_success()
        metrics.steam_call_total.labels(host=host, endpoint=endpoint, status_code=str(resp.status_code)).inc()
    except (httpx.HTTPError, Exception) as exc:
        _storefront_breaker.record_failure()
        metrics.steam_call_total.labels(host=host, endpoint=endpoint, status_code="error").inc()
        logger.warning("search_by_tags | error={}", exc)
        raise

    success_rate = _rates[endpoint]["success"].record(True)
    metrics.steam_call_success_rate.labels(host=host, endpoint=endpoint).set(success_rate)

    app_ids = []
    for item in data.get("items", []):
        m = _LOGO_RE.search(item.get("logo", ""))
        if m:
            app_ids.append(int(m.group(1)))
        else:
            logger.warning("search_by_tags | logo app_id extraction failed for item={}", item.get("name"))

    await cache_set(cache_key, app_ids, _CACHE_TTL[endpoint])
    return app_ids


async def get_game_info(app_id: int) -> Optional[dict]:
    endpoint = "get_game_info"
    host = "store.steampowered.com"
    cache_key = f"steam:store:appdetails:{app_id}:US:english"

    cached = await cache_get(cache_key)
    if cached is not None:
        rate = _rates[endpoint]["hit"].record(True)
        metrics.cache_hit_rate.labels(endpoint=endpoint).set(rate)
        return cached

    rate = _rates[endpoint]["hit"].record(False)
    metrics.cache_hit_rate.labels(endpoint=endpoint).set(rate)
    metrics.steam_circuit_breaker_state.labels(host=host).set(
        _CB_STATE[_storefront_breaker.state]
    )

    _storefront_breaker.check()

    params = {"appids": app_id, "cc": "US", "l": "english"}
    try:
        async with httpx.AsyncClient(timeout=8) as client:
            resp = await client.get(f"{STORE}/api/appdetails", params=params)
            resp.raise_for_status()
            data = resp.json()
        _storefront_breaker.record_success()
        metrics.steam_call_total.labels(host=host, endpoint=endpoint, status_code=str(resp.status_code)).inc()
    except (httpx.HTTPError, Exception) as exc:
        _storefront_breaker.record_failure()
        metrics.steam_call_total.labels(host=host, endpoint=endpoint, status_code="error").inc()
        logger.warning("get_game_info | app_id={} error={}", app_id, exc)
        raise

    success_rate = _rates[endpoint]["success"].record(True)
    metrics.steam_call_success_rate.labels(host=host, endpoint=endpoint).set(success_rate)

    entry = data.get(str(app_id), {})
    if not entry.get("success"):
        return None

    g = entry["data"]
    result = {
        "app_id": app_id,
        "name": g.get("name", ""),
        "short_description": _strip_html(g.get("short_description", ""))[:500],
        "price": _parse_price(g),
        "release_date": g.get("release_date", {}).get("date", ""),
        "header_image": g.get("header_image", ""),
        "genres": [x["description"] for x in g.get("genres", [])],
        "categories": [x["description"] for x in g.get("categories", [])],
        "recommendations": g.get("recommendations", {}).get("total"),
        "store_url": f"https://store.steampowered.com/app/{app_id}",
    }
    await cache_set(cache_key, result, _CACHE_TTL[endpoint])
    return result


async def get_player_count(app_id: int) -> int:
    endpoint = "get_player_count"
    host = "api.steampowered.com"
    cache_key = f"steam:web:player_count:{app_id}"

    cached = await cache_get(cache_key)
    if cached is not None:
        rate = _rates[endpoint]["hit"].record(True)
        metrics.cache_hit_rate.labels(endpoint=endpoint).set(rate)
        return cached["count"]

    rate = _rates[endpoint]["hit"].record(False)
    metrics.cache_hit_rate.labels(endpoint=endpoint).set(rate)

    # Soft breaker: OPEN → return 0, don't block the pipeline.
    if not _webapi_breaker.allow_request():
        logger.warning("get_player_count | webapi breaker OPEN, skipping app_id={}", app_id)
        metrics.steam_circuit_breaker_state.labels(host=host).set(_CB_STATE[_webapi_breaker.state])
        return 0

    metrics.steam_circuit_breaker_state.labels(host=host).set(_CB_STATE[_webapi_breaker.state])

    params = {"appid": app_id}
    async with httpx.AsyncClient(timeout=5) as client:
        try:
            resp = await client.get(
                f"{WEB_API}/ISteamUserStats/GetNumberOfCurrentPlayers/v1/",
                params=params,
            )
            if resp.status_code != 200:
                _webapi_breaker.record_failure()
                metrics.steam_call_total.labels(host=host, endpoint=endpoint, status_code=str(resp.status_code)).inc()
                _rates[endpoint]["success"].record(False)
                return 0
            count = resp.json().get("response", {}).get("player_count", 0)
            _webapi_breaker.record_success()
            metrics.steam_call_total.labels(host=host, endpoint=endpoint, status_code="200").inc()
            success_rate = _rates[endpoint]["success"].record(True)
            metrics.steam_call_success_rate.labels(host=host, endpoint=endpoint).set(success_rate)
            await cache_set(cache_key, {"count": count}, _CACHE_TTL[endpoint])
            return count
        except Exception as exc:
            _webapi_breaker.record_failure()
            metrics.steam_call_total.labels(host=host, endpoint=endpoint, status_code="error").inc()
            _rates[endpoint]["success"].record(False)
            logger.warning("get_player_count | app_id={} error={}", app_id, exc)
            return 0
