from dotenv import load_dotenv
load_dotenv()  # прокидывает .env в os.environ — нужно для Langfuse и других SDK

from pydantic_settings import BaseSettings


class Settings(BaseSettings):
    llm_primary_url: str = "http://localhost:8080/v1"
    llm_model: str = "Qwen/Qwen3-4B-Instruct"
    llm_timeout: int = 30

    qdrant_url: str = "local"
    qdrant_collection: str = "steam_tags"

    dead_game_threshold: int = 100
    min_results: int = 5
    top_k_tags: int = 8
    max_games: int = 10
    request_deadline: int = 35
    phoenix_endpoint: str = "http://localhost:6006"
    redis_url: str = "redis://localhost:6379/0"
    prometheus_enabled: bool = True
    log_level: str = "INFO"

    class Config:
        env_file = ".env"
        extra = "ignore"


settings = Settings()
