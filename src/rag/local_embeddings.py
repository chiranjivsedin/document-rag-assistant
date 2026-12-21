"""Embeddings from an open-source model run inside this process (EMBEDDING_PROVIDER=fastembed): no API key, no
separate service.

fastembed runs the model with ONNX Runtime on the CPU. The model files (about 70 MB to 1.2 GB depending on the model)
are downloaded once from Hugging Face into fastembed's cache, or read from EMBEDDING_CACHE_DIR where they were copied
(for a server that can't download them). The model is loaded on the first call and kept for the process's lifetime.

Retrieval models are trained with a fixed prefix on the question, and some also on the passage; fastembed adds none, so
`prefixes()` adds them here. They are part of the model's identity: changing one needs a re-index, like changing the
model (the model name is already in the index fingerprint, and the prefixes only change with the model).
"""

from collections.abc import Iterable

from langchain_core.embeddings import Embeddings

# (question prefix, passage prefix) for models trained with them. Matched by the start of the model name.
_PREFIXES: tuple[tuple[str, tuple[str, str]], ...] = (
    ("BAAI/bge-", ("Represent this sentence for searching relevant passages: ", "")),
    ("snowflake/snowflake-arctic-embed", ("Represent this sentence for searching relevant passages: ", "")),
    ("mixedbread-ai/mxbai-embed", ("Represent this sentence for searching relevant passages: ", "")),
    ("nomic-ai/nomic-embed-text", ("search_query: ", "search_document: ")),
)
BATCH_SIZE = 32


def prefixes(model: str) -> tuple[str, str]:
    """(question prefix, passage prefix) for `model`; empty strings for a model trained without them."""
    for start, pair in _PREFIXES:
        if model.startswith(start):
            return pair
    return "", ""


class LocalEmbeddings(Embeddings):
    """LangChain embeddings over a fastembed model, loaded lazily so building the services stays cheap."""

    def __init__(self, model: str, cache_dir: str | None = None, threads: int | None = None):
        self.model = model
        self.cache_dir = cache_dir
        self.threads = threads
        self.query_prefix, self.passage_prefix = prefixes(model)
        self._model = None

    def _loaded(self):
        if self._model is None:
            from fastembed import TextEmbedding

            self._model = TextEmbedding(model_name=self.model, cache_dir=self.cache_dir, threads=self.threads)
        return self._model

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        if not texts:
            return []
        vectors = self._loaded().embed([self.passage_prefix + text for text in texts], batch_size=BATCH_SIZE)
        return _as_lists(vectors)

    def embed_query(self, text: str) -> list[float]:
        return _as_lists(self._loaded().embed([self.query_prefix + text]))[0]


def _as_lists(vectors: Iterable) -> list[list[float]]:
    return [[float(x) for x in vector] for vector in vectors]
