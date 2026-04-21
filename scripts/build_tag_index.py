"""
Запускать один раз перед стартом:
    poetry run python scripts/build_tag_index.py

Шаги:
  1. Если data/steam_tags.json не существует — скачивает теги из Steam
  2. Строит Qdrant-коллекцию steam_tags с эмбеддингами bge-small-en-v1.5
"""
import asyncio
import json
import sys
from pathlib import Path

import httpx
from sentence_transformers import SentenceTransformer
from qdrant_client import QdrantClient
from qdrant_client.models import Distance, VectorParams, PointStruct

ROOT = Path(__file__).parent.parent
DATA_FILE = ROOT / "data" / "steam_tags.json"
TAGS_URL = "https://store.steampowered.com/tagdata/populartags/english"
QDRANT_URL = "local"  # "local" = файловое хранилище без Docker
COLLECTION = "steam_tags"


def load_tags(path: Path) -> list[dict]:
    """Поддерживает оба формата:
    - {"id": "name", ...}  (твой формат)
    - [{"tagid": id, "name": "..."}]  (Steam API формат)
    """
    with open(path) as f:
        raw = json.load(f)
    if isinstance(raw, dict):
        return [{"tagid": int(k), "name": v} for k, v in raw.items()]
    return raw


async def fetch_tags() -> list[dict]:
    print("Fetching Steam tags...")
    async with httpx.AsyncClient(timeout=15) as client:
        resp = await client.get(TAGS_URL)
        resp.raise_for_status()
        raw = resp.json()
        if isinstance(raw, dict):
            return [{"tagid": int(k), "name": v} for k, v in raw.items()]
        return raw


def build_index(tags: list[dict]) -> None:
    print(f"Building index for {len(tags)} tags...")
    model = SentenceTransformer("BAAI/bge-small-en-v1.5")
    if QDRANT_URL == "local":
        qdrant_path = str(ROOT / "data" / "qdrant")
        client = QdrantClient(path=qdrant_path)
    else:
        client = QdrantClient(url=QDRANT_URL)

    if client.collection_exists(COLLECTION):
        client.delete_collection(COLLECTION)
    client.create_collection(
        collection_name=COLLECTION,
        vectors_config=VectorParams(size=384, distance=Distance.COSINE),
    )

    points = []
    names = [t["name"] for t in tags]
    embeddings = model.encode(names, batch_size=64, show_progress_bar=True)

    for i, (tag, vec) in enumerate(zip(tags, embeddings)):
        points.append(PointStruct(
            id=i,
            vector=vec.tolist(),
            payload={"name": tag["name"], "tagid": tag["tagid"]},
        ))

    for i in range(0, len(points), 100):
        client.upsert(collection_name=COLLECTION, points=points[i:i + 100])

    print(f"Done. Indexed {len(points)} tags into '{COLLECTION}'.")


async def main():
    DATA_FILE.parent.mkdir(exist_ok=True)

    if not DATA_FILE.exists():
        tags = await fetch_tags()
        with open(DATA_FILE, "w") as f:
            json.dump(tags, f, indent=2)
        print(f"Saved {len(tags)} tags → {DATA_FILE}")
    else:
        tags = load_tags(DATA_FILE)
        print(f"Loaded {len(tags)} tags from {DATA_FILE}")

    build_index(tags)


if __name__ == "__main__":
    asyncio.run(main())
