"""Voyage AI embeddings (EMBEDDING_PROVIDER=voyage) as a LangChain `Embeddings`.

Anthropic has no embedding model; Voyage AI is the hosted one it recommends. Passages are embedded as
`input_type="document"` and questions as `"query"`: Voyage embeds the two differently, which helps retrieval.
Built by `providers.get_embeddings()`; tests pass a fake client.
"""

import time
from collections.abc import Callable
from typing import Any

from langchain_core.embeddings import Embeddings

# Texts per request. Voyage accepts far more, but an account without a payment method has a low tokens-per-
# minute limit: about 32 passages of ~1,000 characters (~8,000 tokens) keep one request under it.
BATCH_SIZE = 32
# The SDK waits and retries a failed request this many times, about 31 s in all: enough for a blip, not for a
# per-minute rate limit.
MAX_RETRIES = 6
TIMEOUT_SECONDS = 120
# While indexing, a request still rate-limited (429) after the SDK's retries waits this long, so the per-minute
# window has passed, and is tried again, up to RATE_LIMIT_RETRIES times before the error is raised. A question's
# embedding doesn't wait: a person asking gets the error (a 502) instead of a reply minutes later.
RATE_LIMIT_WAIT_SECONDS = 65
RATE_LIMIT_RETRIES = 5


class VoyageEmbeddings(Embeddings):
    def __init__(self, client: Any, model: str, sleep: Callable[[float], None] = time.sleep):
        self.client = client
        self.model = model
        self._sleep = sleep

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        vectors: list[list[float]] = []
        for start in range(0, len(texts), BATCH_SIZE):
            vectors.extend(self._embed(texts[start:start + BATCH_SIZE], "document", RATE_LIMIT_RETRIES))
        return vectors

    def embed_query(self, text: str) -> list[float]:
        return self._embed([text], "query", retries=0)[0]

    def _embed(self, texts: list[str], input_type: str, retries: int) -> list[list[float]]:
        from voyageai.error import RateLimitError

        for attempt in range(retries + 1):
            try:
                return self.client.embed(texts, model=self.model, input_type=input_type).embeddings
            except RateLimitError:
                if attempt == retries:
                    raise
                self._sleep(RATE_LIMIT_WAIT_SECONDS)
        raise AssertionError("unreachable")


def voyage_embeddings(api_key: str | None, model: str) -> VoyageEmbeddings:
    import voyageai

    return VoyageEmbeddings(voyageai.Client(api_key=api_key, max_retries=MAX_RETRIES, timeout=TIMEOUT_SECONDS),
                            model)
