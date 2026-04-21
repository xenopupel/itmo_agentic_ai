import re
from src.core.config import settings
from src.core import metrics
from openai import AsyncOpenAI

_client: AsyncOpenAI | None = None
_THINK_RE = re.compile(r"<think>.*?</think>", re.DOTALL)


def get_client() -> AsyncOpenAI:
    global _client
    if _client is None:
        _client = AsyncOpenAI(
            base_url=settings.llm_primary_url,
            api_key="dummy",
            timeout=settings.llm_timeout,
        )
    return _client


async def chat(
    messages: list[dict],
    max_tokens: int = 500,
    temperature: float = 0.1,
) -> str:
    try:
        resp = await get_client().chat.completions.create(
            model=settings.llm_model,
            messages=messages,
            max_tokens=max_tokens,
            temperature=temperature,
            extra_body={"chat_template_kwargs": {"enable_thinking": False}},
        )
        text = resp.choices[0].message.content or ""
        metrics.llm_call_total.labels(model=settings.llm_model, status="ok").inc()
        return _THINK_RE.sub("", text).strip()
    except Exception as exc:
        status = "timeout" if "timeout" in str(exc).lower() else "error"
        metrics.llm_call_total.labels(model=settings.llm_model, status=status).inc()
        raise
