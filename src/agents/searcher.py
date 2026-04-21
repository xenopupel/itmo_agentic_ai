from loguru import logger
from src.tools.steam import search_by_tags
from src.core.tags import get_tag_id
from src.core.config import settings
from src.core.state import RequestState


async def searcher(state: RequestState) -> dict:
    ladder = state.get("ladder") or []
    sort = state.get("sort") or "relevance"
    filters = state.get("filters") or {}
    price_max = filters.get("price_max")
    best: list[int] = []

    for step in ladder:
        tag_ids = [tid for name in step if (tid := get_tag_id(name)) is not None]
        if not tag_ids:
            continue
        try:
            app_ids = await search_by_tags(tag_ids, sort=sort, price_max=price_max)
        except Exception as e:
            logger.warning("searcher | step={} tags={} error={}", step, tag_ids, e)
            continue

        logger.info("searcher | step={} tags={} results={}", step, tag_ids, len(app_ids))
        if len(app_ids) >= settings.min_results:
            return {"app_ids": app_ids[:20]}

        if len(app_ids) > len(best):
            best = app_ids

    return {"app_ids": best[:20]}
