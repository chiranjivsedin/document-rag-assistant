"""Shared steps behind the entry points (the CLI scripts now, the HTTP API next).

Builds the vector store and chat model once, runs an ingest against what the database already
holds, and answers a question, so each entry point doesn't repeat this glue.
"""

from collections.abc import Callable, Iterable, Mapping, Sequence, Set
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Protocol

from langchain_core.documents import Document
from langchain_core.embeddings import Embeddings
from langchain_core.language_models import BaseChatModel
from langchain_core.vectorstores import VectorStore

from rag.comparison.answer import Coverage, write_answer
from rag.comparison.extract import DOC_TYPES, Extractor, FileResult, prepare
from rag.comparison.followup import DirectComparison, may_be_direct, read_directly, reply_hint
from rag.comparison.merge import platform_diff, select_items
from rag.comparison.model import DEFAULT_COMPARISON_PRODUCT, covered_versions, extraction_fingerprint
from rag.comparison.product import ProductChoice, choose_product, words_of
from rag.comparison.question import ComparisonQuery
from rag.comparison.store import ChangeStore
from rag.config import Settings
from rag.database import indexed_files
from rag.generation.conversation import ConversationTurn
from rag.generation.llm import Answer, answer
from rag.dms.tags import TagCategory, version_sort_key
from rag.generation.prompts import NO_ANSWER
from rag.generation.rewrite import Rewrite, condense
from rag.ingestion.pipeline import IngestReport, ingest
from rag.providers import (
    COMPARISON_MAX_RETRIES,
    COMPARISON_TIMEOUT_SECONDS,
    get_chat_model,
    get_embeddings,
    get_keyword_search,
    get_rewrite_model,
    get_vector_store,
    open_passages,
)
from rag.retrieval.search import Hybrid, KeywordSearch, Preference, retrieve


class TagLists(Protocol):
    """What chat needs from the tag lists (rag.dms.tags.TagRepository)."""

    def sources_with_tags(self, selected: Mapping[str, Sequence[str]]) -> set[str]: ...

    def categories(self) -> list[TagCategory]: ...


@dataclass(frozen=True)
class Services:
    settings: Settings
    store: VectorStore
    chat_model: BaseChatModel | None  # None when built only for ingesting
    keyword_search: KeywordSearch | None = None  # None = vector search only (HYBRID_SEARCH off)
    # Claude for version comparison answers: a longer timeout and fewer retries than chat_model. None without
    # Claude (the items are then listed without a model) or when built only for ingesting.
    comparison_model: BaseChatModel | None = None
    # Rewrites a follow-up question into a complete one (REWRITE_MODEL). None with FOLLOW_UPS off or when built only
    # for ingesting: every question is then searched as asked.
    rewrite_model: BaseChatModel | None = None
    embeddings: Embeddings | None = None  # what the store searches with; ingestion embeds passages with it


def build_services(settings: Settings, with_chat_model: bool = True) -> Services:
    """Connect to the vector store (creating its table on first use) and set up the chat model (with Claude, also
    the comparison model) and, with HYBRID_SEARCH, the keyword search."""
    embeddings = get_embeddings(settings)
    store = get_vector_store(settings, embeddings)
    chat_model = get_chat_model(settings) if with_chat_model else None
    comparison_model = None
    if with_chat_model and settings.llm_provider == "anthropic":
        comparison_model = get_chat_model(settings, timeout_seconds=COMPARISON_TIMEOUT_SECONDS,
                                          max_retries=COMPARISON_MAX_RETRIES)
    rewrite_model = None
    if with_chat_model and settings.follow_ups:
        same = settings.llm_provider == "ollama" and settings.rewrite_model == settings.llm_model
        rewrite_model = chat_model if same else get_rewrite_model(settings)
    return Services(settings=settings, store=store, chat_model=chat_model,
                    keyword_search=get_keyword_search(settings), comparison_model=comparison_model,
                    rewrite_model=rewrite_model, embeddings=embeddings)


def standalone_question(services: Services, question: str, history: Sequence[ConversationTurn],
                        products: Iterable[str] = ()) -> Rewrite:
    """The question to search and answer with: a follow-up rewritten into a complete question from the conversation
    (rag.generation.rewrite), or the question as asked (a first question, FOLLOW_UPS off, or a rewrite that failed
    its checks; a short question then gets the earlier question it is about added). `products`: the master list's product codes and labels (product_names())."""
    if not history or services.rewrite_model is None or not services.settings.follow_ups:
        return Rewrite(question, False)
    return condense(question, history, services.rewrite_model, products)


def product_names(categories: Iterable[TagCategory]) -> list[str]:
    """Every product code and label of the master list (retired ones too: old conversations may name them)."""
    for category in categories:
        if category.key == "product":
            return [name for value in category.values for name in (value.code, value.label)]
    return []


def run_ingest(services: Services, documents_dir: Path) -> IngestReport:
    """Bring the store in line with documents_dir; files already stored unchanged are skipped.

    Every way of indexing (the API's jobs and scripts/ingest.py) goes through here. Raises IngestionRunning when
    another run is filling the same table, in this process or another."""
    settings = services.settings
    with open_passages(settings) as store:  # first the lock, so what is already indexed can't change after it is read
        indexed = indexed_files(settings.database_url, settings.vector_table)
        return ingest(documents_dir, store, indexed, settings, services.embeddings)


def ask(
    services: Services,
    question: str,
    k: int | None = None,
    version: str | None = None,
    product: str | Sequence[str] | None = None,
    doc_type: str | None = None,
    sources: Set[str] | None = None,
    history: Sequence[ConversationTurn] = (),
) -> Answer:
    """Retrieve passages and answer from them; `sources` is empty when the model found no answer, `retrieved` always
    holds every passage the model was given. With `sources` (from tag_sources()), only those documents are searched;
    an empty set means no document has the chosen tags, so the answer is the fixed "I don't know" reply, without
    searching or calling the model. `history`: the conversation's earlier turns (oldest first), for follow-ups."""
    if services.chat_model is None:
        raise ValueError("ask() needs services built with a chat model")
    if sources is not None and not sources:
        return Answer(text=NO_ANSWER, sources=[], retrieved=[])
    docs = find_passages(services, question, k=k, version=version, product=product, doc_type=doc_type,
                         sources=sources)
    result = answer(question, docs, services.chat_model)
    return Answer(text=result.text, sources=sources_to_show(result.text, docs), retrieved=docs)


def find_passages(
    services: Services,
    question: str,
    k: int | None = None,
    version: str | None = None,
    product: str | Sequence[str] | None = None,
    doc_type: str | None = None,
    sources: Set[str] | None = None,
) -> list[Document]:
    """The k passages to answer from (None = PASSAGES_PER_QUESTION), best first: vector search, merged with
    keyword search when HYBRID_SEARCH is on, then the configured document-type preference. `sources` limits the search to those files."""
    settings = services.settings
    prefer = None
    if settings.preferred_doc_type and settings.preferred_doc_type_slots > 0:
        prefer = Preference(settings.preferred_doc_type, settings.preferred_doc_type_slots,
                            settings.preferred_doc_type_max_gap)
    hybrid = None
    if settings.hybrid_search and services.keyword_search is not None:
        hybrid = Hybrid(services.keyword_search, settings.hybrid_rrf_k)
    k = settings.passages_per_question if k is None else k
    return retrieve(services.store, question, k=k, version=version, product=product, prefer=prefer, hybrid=hybrid,
                    doc_type=doc_type, sources=sources, dedupe_versions=settings.dedupe_versions)


def tag_sources(tags: TagLists, selected: Mapping[str, Sequence[str]] | None) -> set[str] | None:
    """The source files of the documents having the chosen extra tags (every category, any of its values), or None
    when no value is chosen (no filter). Raises the tag lists' TagNotFound for a category that isn't an extra one."""
    chosen = {key: [code for code in codes if code] for key, codes in (selected or {}).items()}
    chosen = {key: codes for key, codes in chosen.items() if codes}
    if not chosen:
        return None
    return tags.sources_with_tags(chosen)


def sources_to_show(answer_text: str, docs: list[Document]) -> list[Document]:
    """The passages to list under an answer: none when the model said it doesn't know."""
    return [] if NO_ANSWER in answer_text else docs


def build_change_store(settings: Settings) -> ChangeStore:
    """The store of extracted release-note changes, with its tables created if missing."""
    store = ChangeStore(settings.database_url)
    store.create_tables()
    return store


def known_versions(tags: TagLists) -> list[str]:
    """The version category's codes (active or retired) in version order."""
    for category in tags.categories():
        if category.key == "version":
            return sorted((value.code for value in category.values), key=version_sort_key)
    return []


def direct_comparison(tags: Callable[[], TagLists], question: str,
                      history: Sequence[ConversationTurn]) -> DirectComparison | None:
    """The comparison a question states by itself, or by answering which product was meant: read by rule, so it needs
    no rewrite (rag.comparison.followup). `tags` is called only when the question could be one."""
    if not may_be_direct(question, history):
        return None
    lists = tags()
    return read_directly(question, history, known_versions(lists), lists.categories())


def comparison_product(tags: TagLists, store: Callable[[], ChangeStore], filter_code: str | None, typed: str,
                       searched: str, query: ComparisonQuery) -> ProductChoice:
    """The product a comparison question is about, or what to ask the person (rag.comparison.product). `store` is
    called only when a product would be assumed and the question holds a name to check against its changes."""
    def own_words(code: str) -> set[str]:
        return words_of(text for row in store().changes(code)
                        for text in (row.component, row.area, row.subject, row.summary))
    choice = choose_product(filter_code, typed, searched, tags.categories(), own_words)
    if choice.can_reply:
        return replace(choice, clarification=f"{choice.clarification} {reply_hint(query.low, query.high)}")
    return choice


class LibraryDocument(Protocol):
    """What release_note_versions() reads of a document in the library (rag.dms.repository.DocumentRecord)."""

    source: str
    product: str | None
    version: str | None
    doc_type: str | None
    file_hash: str


def release_note_versions(documents: Iterable[LibraryDocument], prepared_files: Mapping[str, tuple[str, str]],
                          extracted_with: str, product: str) -> tuple[set[str], set[str]]:
    """(present, pending) for compare(): the product's versions with a release note in the library, and those whose
    prepared rows are stale because the note's file changed since (its hash in the library differs) or it was
    prepared with other settings. A Content Server note counts for every version it covers. Reads no files."""
    present: set[str] = set()
    pending: set[str] = set()
    for document in documents:
        if document.doc_type not in DOC_TYPES or document.product != product or not document.version:
            continue
        versions = covered_versions(document.version, document.doc_type)
        present.update(versions)
        prepared = prepared_files.get(document.source)
        if prepared is not None and prepared != (document.file_hash, extracted_with):
            pending.update(versions)
    return present, pending


def prepare_changes(settings: Settings, store: ChangeStore, extractor: Extractor, versions: list[str],
                    progress: Callable[[int, int], None] | None = None,
                    sources: Iterable[str] | None = None) -> list[FileResult]:
    """Extract the changes of every release note whose stored rows are missing or out of date (with `sources`, only
    of those files). Callers hold store.try_preparation_lock() around it, so only one process prepares at a time."""
    return prepare(Path(settings.documents_dir), store, extractor, extraction_fingerprint(settings.extraction_model),
                   set(versions), progress, None if sources is None else set(sources))


def compare(services: Services, store: ChangeStore, query: ComparisonQuery, product: str, versions: list[str],
            present_notes: set[str], pending_versions: set[str], label: str | None = None,
            overrides: Sequence[str] = ()) -> tuple[Answer, Coverage]:
    """Answer a version comparison from the extracted release-note changes: every release after query.low up to
    query.high (of the master `versions`). `present_notes` are the versions with a release note in the library,
    `pending_versions` those whose rows are stale (still used, and flagged). The chat model writes the answer only
    with LLM_PROVIDER=anthropic; otherwise the items are listed plainly. With nothing prepared in the range, the
    fixed reply comes back without reading any rows. Every reply names the product by its `label` (default: its
    code), and the products the question names that the filter overruled (`overrides`)."""
    naming = {"product": label or product, "overrides": overrides,
              "can_prepare": product == DEFAULT_COMPARISON_PRODUCT}
    low, high = version_sort_key(query.low), version_sort_key(query.high)
    in_range = [v for v in sorted(versions, key=version_sort_key) if low < version_sort_key(v) <= high]
    prepared = store.prepared_versions(product)
    coverage = Coverage(
        versions=in_range,
        prepared=[v for v in in_range if v in prepared],
        missing_notes=[v for v in in_range if v not in prepared and v not in present_notes],
        not_prepared=[v for v in in_range if v not in prepared and v in present_notes],
        pending=[v for v in in_range if v in prepared and v in pending_versions],
    )
    if not coverage.prepared:
        return write_answer(query, [], platform_diff([], []), coverage, None, **naming), coverage
    items = select_items(store.changes(product), query.low, query.high)
    platforms = platform_diff(store.platforms(product, query.low), store.platforms(product, query.high))
    chat_model = None
    if services.settings.llm_provider == "anthropic":
        chat_model = services.comparison_model or services.chat_model
    return write_answer(query, items, platforms, coverage, chat_model, **naming), coverage
