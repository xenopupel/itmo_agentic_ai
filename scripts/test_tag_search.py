"""
Тестирует поиск тегов в Qdrant по произвольным фразам.

    poetry run python scripts/test_tag_search.py
    poetry run python scripts/test_tag_search.py "souls-like with co-op"
"""
import sys
from pathlib import Path
from sentence_transformers import SentenceTransformer
from qdrant_client import QdrantClient

ROOT = Path(__file__).parent.parent
QDRANT_PATH = str(ROOT / "data" / "qdrant")
COLLECTION = "steam_tags"
TOP_K = 10

EXAMPLES = [
    "souls-like",
    "atmospheric horror",
    "co-op multiplayer",
    "basketball sports",
    "roguelike dungeon",
    "open world survival",
    "anime visual novel",
    "strategy city building",
]


def search(model: SentenceTransformer, client: QdrantClient, phrase: str) -> list[tuple[str, float]]:
    vec = model.encode(phrase).tolist()
    results = client.query_points(collection_name=COLLECTION, query=vec, limit=TOP_K).points
    return [(r.payload["name"], round(r.score, 3)) for r in results]


def main():
    print("Loading model and connecting to Qdrant...")
    model = SentenceTransformer("BAAI/bge-small-en-v1.5")
    client = QdrantClient(path=QDRANT_PATH)

    phrases = sys.argv[1:] if len(sys.argv) > 1 else EXAMPLES

    for phrase in phrases:
        tags = search(model, client, phrase)
        print(f"\n>>> {phrase!r}")
        for name, score in tags:
            bar = "█" * int(score * 20)
            print(f"  {score:.3f} {bar:<20} {name}")


if __name__ == "__main__":
    main()
