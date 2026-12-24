"""A scripted AI provider for tests (M3-A6).

Needed because tests must never call Gemini (CLAUDE.md). FakeProvider plays back a list of
canned outcomes, one per call: a JSON answer, or an error to raise (timeout, 429, 5xx, bad
JSON). It also records what it was asked, so tests can prove no contact detail was sent and
that the sentence travelled as data. Lives in app/ai/ (not tests/) so the API tests can plug it
in through the same dependency the real provider uses. FakeEmbeddingProvider (M4-A1) does the
same for embedding vectors: deterministic vectors, pinned vectors and scripted failures.
"""

import hashlib
import json
import math
from dataclasses import dataclass, field
from typing import Any

from app.ai.adapter import (
    EmbeddingTask,
    GenerationOptions,
    PermanentProviderError,
    ProviderResult,
    TransientProviderError,
)

# One scripted outcome: a dict (sent as JSON), a raw string (sent as is, to test bad JSON) or an
# exception to raise.
Outcome = dict[str, Any] | str | Exception


@dataclass
class FakeCall:
    """What one call asked for, kept so tests can inspect it."""

    model: str
    system_prompt: str
    user_content: str
    response_schema: dict[str, Any]
    timeout_seconds: float
    temperature: float | None = None
    options: GenerationOptions | None = None


@dataclass
class FakeProvider:
    """Plays back scripted outcomes in order; the last one repeats when the script runs out."""

    outcomes: list[Outcome]
    calls: list[FakeCall] = field(default_factory=list)

    def generate(
        self,
        *,
        model: str,
        system_prompt: str,
        user_content: str,
        response_schema: dict[str, Any],
        timeout_seconds: float,
        temperature: float | None = None,
        options: GenerationOptions | None = None,
    ) -> ProviderResult:
        """Record the call, then return or raise the next scripted outcome."""
        self.calls.append(
            FakeCall(
                model,
                system_prompt,
                user_content,
                response_schema,
                timeout_seconds,
                temperature,
                options,
            )
        )
        index = min(len(self.calls), len(self.outcomes)) - 1
        outcome = self.outcomes[index]
        if isinstance(outcome, Exception):
            raise outcome
        text = outcome if isinstance(outcome, str) else json.dumps(outcome)
        return ProviderResult(text=text, input_tokens=10, output_tokens=5)

    def embed(
        self,
        *,
        model: str,
        text: str,
        task: EmbeddingTask,
        dimension: int,
        timeout_seconds: float,
    ) -> list[float]:
        """Not used by generate tests; present so the class satisfies AiProvider."""
        raise NotImplementedError("FakeProvider only generates; use FakeEmbeddingProvider")


@dataclass
class FakeEmbedCall:
    """What one embedding call asked for, kept so tests can inspect it (never sent anywhere)."""

    model: str
    text: str
    task: EmbeddingTask
    dimension: int
    timeout_seconds: float


def fake_vector(text: str, dimension: int) -> list[float]:
    """A deterministic unit vector for `text`: the same text always gives the same vector.

    Built from the SHA-256 of the text so two different texts almost never collide, which lets
    retrieval tests tell items apart without a real model.
    """
    digest = hashlib.sha256(text.encode()).digest()
    raw = [digest[index % len(digest)] + 1.0 for index in range(dimension)]
    norm = math.sqrt(sum(value * value for value in raw))
    return [value / norm for value in raw]


@dataclass
class FakeEmbeddingProvider:
    """Embeds with fake_vector, or plays back scripted failures first (then repeats the last).

    `failures` is a list of exceptions raised by the first calls, one per call; once it is used
    up every call succeeds. `vectors` pins the answer for exact texts, so a test can place two
    items at known distances from a query.
    """

    failures: list[Exception] = field(default_factory=list)
    vectors: dict[str, list[float]] = field(default_factory=dict)
    calls: list[FakeEmbedCall] = field(default_factory=list)
    # Answer for every text that is not pinned in `vectors` (T-618: lets an engine test place the
    # lead's query at a known distance from the stored item vectors without knowing the text).
    default_vector: list[float] | None = None

    def generate(
        self,
        *,
        model: str,
        system_prompt: str,
        user_content: str,
        response_schema: dict[str, Any],
        timeout_seconds: float,
        temperature: float | None = None,
        options: GenerationOptions | None = None,
    ) -> ProviderResult:
        """Not used by embedding tests; present so the class satisfies AiProvider."""
        raise NotImplementedError("FakeEmbeddingProvider only embeds")

    def embed(
        self,
        *,
        model: str,
        text: str,
        task: EmbeddingTask,
        dimension: int,
        timeout_seconds: float,
    ) -> list[float]:
        """Record the call, then raise the next scripted failure or return the vector."""
        self.calls.append(FakeEmbedCall(model, text, task, dimension, timeout_seconds))
        if len(self.calls) <= len(self.failures):
            raise self.failures[len(self.calls) - 1]
        return self.vectors.get(text) or self.default_vector or fake_vector(text, dimension)


def timeout_error() -> TransientProviderError:
    """A scripted timeout."""
    return TransientProviderError("timeout")


def rate_limited_error() -> TransientProviderError:
    """A scripted HTTP 429."""
    return TransientProviderError("429")


def server_error() -> TransientProviderError:
    """A scripted HTTP 5xx."""
    return TransientProviderError("503")


def rejected_error() -> PermanentProviderError:
    """A scripted non-retryable failure (for example a bad key)."""
    return PermanentProviderError("rejected")
