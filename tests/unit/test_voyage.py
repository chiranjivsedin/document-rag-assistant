from types import SimpleNamespace

from rag.voyage import BATCH_SIZE, VoyageEmbeddings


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
