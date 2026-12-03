"""Voyage AI embeddings (EMBEDDING_PROVIDER=voyage) as a LangChain `Embeddings`.

Anthropic has no embedding model; Voyage AI is the hosted one it recommends. Passages are embedded as
`input_type="document"` and questions as `"query"`: Voyage embeds the two differently, which helps retrieval.
Built by `providers.get_embeddings()`; tests pass a fake client.
"""

from typing import Any

from langchain_core.embeddings import Embeddings

# Texts per request. Voyage accepts far more, but an account without a payment method has a low tokens-per-
# minute limit: about 32 passages of ~1,000 characters (~8,000 tokens) keep one request under it.
BATCH_SIZE = 32
# The SDK waits and retries a rate-limited (429) or failed request this many times.
MAX_RETRIES = 6
TIMEOUT_SECONDS = 120


class VoyageEmbeddings(Embeddings):
    def __init__(self, client: Any, model: str):
        self.client = client
        self.model = model

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        vectors: list[list[float]] = []
        for start in range(0, len(texts), BATCH_SIZE):
            batch = texts[start:start + BATCH_SIZE]
            vectors.extend(self.client.embed(batch, model=self.model, input_type="document").embeddings)
        return vectors

    def embed_query(self, text: str) -> list[float]:
        return self.client.embed([text], model=self.model, input_type="query").embeddings[0]


def voyage_embeddings(api_key: str | None, model: str) -> VoyageEmbeddings:
    import voyageai

    return VoyageEmbeddings(voyageai.Client(api_key=api_key, max_retries=MAX_RETRIES, timeout=TIMEOUT_SECONDS),
                            model)
