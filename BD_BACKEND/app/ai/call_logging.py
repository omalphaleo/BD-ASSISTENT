"""Decorator that records each model call of a provider in the daily call log (T-687).

Needed so Groq and Ollama are logged the same way without changing what they do; their
generate() methods are wrapped with it. Prompts and answers are never written here.
"""

import time
from collections.abc import Callable
from functools import wraps
from typing import Any

from app.core.ai_request_logger import status_code_of
from app.core.daily_call_logger import log_call


def logged_llm_call[**CallT, ResultT](
    provider_name: str,
) -> Callable[[Callable[CallT, ResultT]], Callable[CallT, ResultT]]:
    """Wrap a provider's generate(): one row per attempt, errors re-raised unchanged."""

    def decorate(generate: Callable[CallT, ResultT]) -> Callable[CallT, ResultT]:
        @wraps(generate)
        def wrapper(*args: CallT.args, **kwargs: CallT.kwargs) -> ResultT:
            provider: Any = args[0]
            # A local provider answers with its own model whatever was asked for.
            model = getattr(provider, "model_override", None) or kwargs.get("model")
            row: dict[str, Any] = {
                "call_type": "LLM_CALL",
                "action": "generate",
                "provider": f"{provider_name}/{model}",
            }
            started = time.perf_counter()
            try:
                result: Any = generate(*args, **kwargs)
            except Exception as error:
                cause = error.__cause__ or error
                log_call(
                    **row,
                    status="ERROR",
                    status_code=status_code_of(error),
                    latency_ms=(time.perf_counter() - started) * 1000,
                    notes=f"{type(cause).__name__}: {cause}",
                )
                raise
            log_call(
                **row,
                latency_ms=(time.perf_counter() - started) * 1000,
                tokens=f"in {result.input_tokens} / out {result.output_tokens}",
            )
            return result

        return wrapper

    return decorate
