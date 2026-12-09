from types import SimpleNamespace

from rag.voyage import BATCH_SIZE, RATE_LIMIT_RETRIES, RATE_LIMIT_WAIT_SECONDS, VoyageEmbeddings


class FakeClient:
    """Stands in for voyageai.Client: records each call and answers one vector per text ([index, length])."""

    def __init__(self):
        self.calls = []

    def embed(self, texts, model=None, input_type=None, **kwargs):
        self.calls.append({"texts": list(texts), "model": model, "input_type": input_type})
        start = sum(len(call["texts"]) for call in self.calls[:-1])
        return SimpleNamespace(embeddings=[[float(start + i), float(len(t))] for i, t in enumerate(texts)])


def test_documents_are_embedded_as_documents_in_batches_and_in_order():
    client = FakeClient()
    texts = [f"passage {i}" for i in range(BATCH_SIZE * 2 + 3)]
    vectors = VoyageEmbeddings(client, "voyage-4").embed_documents(texts)
    assert [len(call["texts"]) for call in client.calls] == [BATCH_SIZE, BATCH_SIZE, 3]
    assert {call["input_type"] for call in client.calls} == {"document"}
    assert {call["model"] for call in client.calls} == {"voyage-4"}
    assert [v[0] for v in vectors] == [float(i) for i in range(len(texts))]  # one vector per text, same order


def test_a_question_is_embedded_as_a_query():
    # Voyage embeds questions and passages differently; marking each improves retrieval.
    client = FakeClient()
    vector = VoyageEmbeddings(client, "voyage-4").embed_query("How do I enable Records Management?")
    assert client.calls == [{"texts": ["How do I enable Records Management?"], "model": "voyage-4",
                             "input_type": "query"}]
    assert vector == [0.0, 35.0]


def test_no_documents_make_no_call():
    client = FakeClient()
    assert VoyageEmbeddings(client, "voyage-4").embed_documents([]) == []
    assert client.calls == []


class RateLimitedClient(FakeClient):
    """Refuses the first `refusals` calls with Voyage's rate-limit error, then answers."""

    def __init__(self, refusals):
        super().__init__()
        self.refusals = refusals

    def embed(self, texts, model=None, input_type=None, **kwargs):
        import voyageai.error

        if self.refusals:
            self.refusals -= 1
            raise voyageai.error.RateLimitError("429: too many requests")
        return super().embed(texts, model=model, input_type=input_type, **kwargs)


def test_a_rate_limited_request_waits_a_full_minute_and_retries():
    # An account without a payment method gets 3 requests / 10K tokens a minute; the SDK's own retries give up
    # after ~31 s, inside the same minute.
    waits = []
    embeddings = VoyageEmbeddings(RateLimitedClient(refusals=2), "voyage-4", sleep=waits.append)
    assert embeddings.embed_documents(["a", "b"]) == [[0.0, 1.0], [1.0, 1.0]]
    assert waits == [RATE_LIMIT_WAIT_SECONDS, RATE_LIMIT_WAIT_SECONDS] and RATE_LIMIT_WAIT_SECONDS >= 60


def test_a_rate_limit_that_does_not_clear_is_raised():
    import pytest
    import voyageai.error

    waits = []
    embeddings = VoyageEmbeddings(RateLimitedClient(refusals=99), "voyage-4", sleep=waits.append)
    with pytest.raises(voyageai.error.RateLimitError):
        embeddings.embed_documents(["a"])
    assert len(waits) == RATE_LIMIT_RETRIES


def test_a_rate_limited_question_does_not_wait():
    import pytest
    import voyageai.error

    waits = []
    embeddings = VoyageEmbeddings(RateLimitedClient(refusals=1), "voyage-4", sleep=waits.append)
    with pytest.raises(voyageai.error.RateLimitError):
        embeddings.embed_query("q")
    assert waits == []
