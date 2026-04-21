import re
from typing import Optional
import httpx

STORE = "https://store.steampowered.com"
WEB_API = "https://api.steampowered.com"

_LOGO_RE = re.compile(r"/apps/(\d+)/")
_HTML_RE = re.compile(r"<[^>]+>")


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
    params: dict = {"json": "1", "tags": ",".join(str(t) for t in tag_ids)}
    sort_map = {"price": "Price_ASC", "reviews": "Reviews_DESC", "release_date": "Released_DESC"}
    if sort in sort_map:
        params["sort_by"] = sort_map[sort]
    if price_max is not None:
        params["maxprice"] = int(price_max)

    async with httpx.AsyncClient(timeout=8) as client:
        resp = await client.get(f"{STORE}/search/results/", params=params)
        resp.raise_for_status()
        data = resp.json()

    app_ids = []
    for item in data.get("items", []):
        m = _LOGO_RE.search(item.get("logo", ""))
        if m:
            app_ids.append(int(m.group(1)))
    return app_ids


async def get_game_info(app_id: int) -> Optional[dict]:
    params = {"appids": app_id, "cc": "US", "l": "english"}
    async with httpx.AsyncClient(timeout=8) as client:
        resp = await client.get(f"{STORE}/api/appdetails", params=params)
        resp.raise_for_status()
        data = resp.json()

    entry = data.get(str(app_id), {})
    if not entry.get("success"):
        return None

    g = entry["data"]
    return {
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


async def get_player_count(app_id: int) -> int:
    params = {"appid": app_id}
    async with httpx.AsyncClient(timeout=5) as client:
        try:
            resp = await client.get(
                f"{WEB_API}/ISteamUserStats/GetNumberOfCurrentPlayers/v1/",
                params=params,
            )
            if resp.status_code != 200:
                return 0
            return resp.json().get("response", {}).get("player_count", 0)
        except Exception:
            return 0
