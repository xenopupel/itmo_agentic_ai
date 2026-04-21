import asyncio
from loguru import logger
from src.tools.steam import get_game_info, get_player_count
from src.core.config import settings
from src.core.state import RequestState

_SEM = asyncio.Semaphore(8)


async def _enrich(app_id: int) -> dict | None:
    async with _SEM:
        try:
            info, online = await asyncio.gather(
                get_game_info(app_id),
                get_player_count(app_id),
            )
            if info is None:
                return None
            info["online"] = online
            return info
        except Exception:
            return None


def _price_cents(game: dict) -> float | None:
    """Возвращает цену в долларах или None если бесплатно/неизвестно."""
    price_str = game.get("price") or ""
    if price_str == "Free" or not price_str:
        return 0.0
    import re
    m = re.search(r"[\d,.]+", price_str.replace(",", ""))
    return float(m.group()) if m else None


async def enricher(state: RequestState) -> dict:
    app_ids = state.get("app_ids") or []
    sse_queue = state.get("sse_queue")
    threshold = settings.dead_game_threshold
    price_max = (state.get("filters") or {}).get("price_max")

    results = await asyncio.gather(*[_enrich(aid) for aid in app_ids])
    games = [g for g in results if g is not None]

    # Постфильтр по цене — страховка если Steam вернул лишнее
    if price_max is not None:
        games = [g for g in games if (_price_cents(g) or 0) <= float(price_max)]

    alive = [g for g in games if g.get("online", 0) >= threshold]
    if len(alive) < 3:
        alive = [g for g in games if g.get("online", 0) >= threshold // 10]
    if not alive:
        alive = games

    alive.sort(key=lambda g: g.get("online", 0), reverse=True)
    top = alive[: settings.max_games]
    logger.info("enricher | fetched={} alive={} top={}", len(games), len(alive), len(top))

    if sse_queue:
        meta = [
            {k: g[k] for k in ("app_id", "name", "price", "header_image", "online", "store_url")}
            for g in top
        ]
        await sse_queue.put({"event": "ready_meta", "data": meta})

    return {"games": top}
