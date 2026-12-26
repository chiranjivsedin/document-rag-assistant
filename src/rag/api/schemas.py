"""Request and response bodies of the HTTP API; FastAPI also publishes them in its OpenAPI schema."""

import uuid
from datetime import datetime
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from rag.config import MAX_PASSAGES
from rag.generation.conversation import MAX_TURNS

# Optional filter: surrounding spaces trimmed; an empty value means "no filter", as in retrieve().
Filter = Annotated[str, StringConstraints(strip_whitespace=True, max_length=100)]
TagKey = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=32)]
Question = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000)]


class ErrorResponse(BaseModel):
    detail: str


class HealthResponse(BaseModel):
    status: Literal["ok", "unavailable"]
    # The rest only for a signed-in user (left out of the response otherwise).
    llm_model: str | None = None
    embedding_model: str | None = None
    passages_per_question: int | None = None  # used for a question that doesn't say
    problems: list[str] | None = None  # one plain-English line per problem; empty when status is "ok"


class HistoryTurn(BaseModel):
    """An earlier question of the same conversation and the answer it got (the web app cuts long answers)."""

    model_config = ConfigDict(extra="forbid")

    question: Question
    answer: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=4000)]
    products: list[Filter] = Field(
        default_factory=list, max_length=20,
        description="Codes of the products its answer was searched in (product_scope), unless the Product filter chose "
                    "them. A follow-up naming no product stays with the conversation's most recent ones")


class ChatRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")  # a misspelt filter is an error, not silently ignored

    question: Question
    product: Filter | None = None
    version: Filter | None = None
    doc_type: Filter | None = None
    tags: dict[TagKey, Annotated[list[Filter], Field(max_length=100)]] | None = Field(
        default=None, max_length=20,
        description="Extra tags: category key -> codes. Only documents having, for every category given, one of its "
                    "codes are searched; an empty list means no filter for that category")
    k: int | None = Field(default=None, ge=1, le=MAX_PASSAGES,
                          description="Number of passages to retrieve; left out, the server's PASSAGES_PER_QUESTION")
    history: list[HistoryTurn] | None = Field(
        default=None, max_length=MAX_TURNS,
        description="The conversation's most recent earlier turns, oldest first, used only to understand what a "
                    "follow-up question refers to")


class ChatSource(BaseModel):
    number: int = Field(description="Matches the [n] citations in the answer")
    source: str | None
    product: str | None
    version: str | None
    doc_type: str | None
    page: int | None
    distance: float | None = Field(
        description="Cosine distance to the question: 0 = same meaning, larger = less related. Null for a version "
                    "comparison, whose sources are release-note changes, not search results")
    excerpt: str = Field(description="The whole passage given to the model, so the answer can be checked against it; "
                                     "for a version comparison, the change's quote from its release note")


class ComparisonInfo(BaseModel):
    """What a version comparison covered: every release after `from` up to and including `to`."""

    model_config = ConfigDict(populate_by_name=True, serialize_by_alias=True)

    from_version: str = Field(alias="from")
    to: str
    versions_covered: list[str] = Field(description="Releases in the range whose release notes are prepared")
    versions_missing: list[str] = Field(
        description="Releases in the range left out: no release note in the library, or not prepared yet")


class ScopedProduct(BaseModel):
    code: str
    label: str


class ProductScope(BaseModel):
    """The products an ordinary answer was searched in: nothing from another product was looked at."""

    products: list[ScopedProduct]
    chosen_by: Literal["filter", "question", "conversation"] = Field(
        description="The Product filter, the question as typed, or the earlier question a follow-up refers to")
    overruled: list[str] = Field(description="Products the question names that the Product filter overruled")
    unrecognised: list[str] = Field(description="Products the question also names that aren't in the master list")


class ChatResponse(BaseModel):
    answer: str
    no_answer: bool = Field(description="True when the documents don't contain the answer")
    sources: list[ChatSource]  # empty when no_answer is true
    model: str
    model_used: bool = Field(
        default=True, description="False when no model wrote the answer: a version comparison listed from its "
                                  "prepared changes (LLM_PROVIDER=ollama), or a fixed reply (nothing prepared, or a "
                                  "question back about the product)")
    elapsed_ms: int
    comparison: ComparisonInfo | None = Field(
        default=None, description="Set when the question compared two versions (answered from the release notes' "
                                  "extracted changes; the version and document type filters don't apply)")
    product_scope: ProductScope | None = Field(
        default=None, description="The products searched, for an ordinary answer. None = the whole library (no "
                                  "product filtered on or named), a version comparison, or a question back")
    question_version: str | None = Field(
        default=None, description="Set when no Version filter was chosen and the question names one version of the "
                                  "master list: only its documents were searched")
    version_overruled: str | None = Field(
        default=None, description="Set when the question names one version of the master list but the Version filter "
                                  "is set to another: the filter's was searched, not this one")
    standalone_question: str | None = Field(
        default=None, description="Set when a follow-up question (sent with history) was rewritten into a complete "
                                  "question, or had the earlier question it is about added: what was searched and "
                                  "answered. None = the question as asked")


class FailedFileBody(BaseModel):
    source: str
    reason: str


class IngestReportBody(BaseModel):
    """What one ingestion run did; each list holds paths relative to the documents folder."""

    added: list[str]
    updated: list[str]
    unchanged: list[str]
    removed: list[str]
    no_text: list[str] = Field(description="Files with no extractable text (e.g. scanned PDFs), skipped")
    failed: list[FailedFileBody] = Field(description="Files that couldn't be indexed; the rest of the run went on")
    kept: list[str] = Field(description="Files that weren't found but whose passages were kept, because their folder is "
                                        "missing, empty or couldn't be read")
    chunks_stored: int


class IngestJobResponse(BaseModel):
    job_id: str
    status: Literal["running", "succeeded", "failed"]
    started_at: datetime
    finished_at: datetime | None
    report: IngestReportBody | None = Field(description="Set when status is succeeded")
    error: str | None = Field(description="Set when status is failed")


class IngestConflictResponse(BaseModel):
    detail: str
    job_id: str = Field(description="The job that is already running")


class MismatchBody(BaseModel):
    field: Literal["product", "version", "doc_type"]
    message: str
    suggested: str | None = Field(description="The code the file points at, when there is exactly one in the list")


class MismatchResponse(BaseModel):
    detail: str
    mismatches: list[MismatchBody]


class DocumentTagBody(BaseModel):
    """One of a document's extra tags (product, version and doc_type are the document's own fields)."""

    id: int = Field(description="The tag value's id")
    category: str = Field(description="The extra category's key")
    code: str
    label: str
    active: bool = Field(description="False = the value is retired (the document keeps it)")


class DocumentResponse(BaseModel):
    """One document in the library: its original file and whether it is in the index yet."""

    id: uuid.UUID
    source: str = Field(description="Path relative to the documents folder, as in a chat source")
    filename: str = Field(description="The name to show: the uploaded file's own name")
    product: str | None
    version: str | None
    doc_type: str | None
    content_type: str
    size_bytes: int
    file_hash: str = Field(description="SHA-256 of the content")
    origin: Literal["upload", "folder"] = Field(description="upload: added here; folder: found in the documents folder")
    status: Literal["pending", "processing", "indexed", "failed"]
    error: str | None = Field(description="Set when status is failed")
    chunk_count: int | None
    added_at: datetime
    indexed_at: datetime | None
    tags: list[DocumentTagBody] = Field(default_factory=list, description="Its extra tags")
    unlisted: list[str] = Field(
        default_factory=list,
        description="product, version or doc_type when the document's value for it isn't in the master list "
                    "(e.g. a file copied into the folder by hand)")


class DocumentTagsRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    value_ids: list[int] = Field(max_length=200, description="All of the document's extra tags (tag value ids)")


class UploadedDocumentResponse(DocumentResponse):
    ingest_job_id: str | None = Field(
        description="The ingestion job this upload started (follow it at /documents/ingest/{job_id}). Null when a "
                    "job was already running (it indexes this document next) or a model service or the database is down "
                    "(the document stays pending until indexing is started)"
    )


class DocumentListResponse(BaseModel):
    documents: list[DocumentResponse]  # most recently added first


class DeletionFailedResponse(BaseModel):
    detail: str
    file_deleted: bool = Field(description="The original file is gone (it may already have been missing)")
    chunks_deleted: bool = Field(description="Its passages are out of the index")
    record_deleted: bool = Field(description="It is no longer listed")


# Master data for tags (rag.dms.tags, endpoints in rag.api.tags).

class TagValueBody(BaseModel):
    id: int
    code: str = Field(description="Stable: what documents store (for product, version and doc_type, the folder name)")
    label: str = Field(description="The name to show")
    active: bool = Field(description="False = retired: no new use, still shown and still filtering")


class TagCategoryBody(BaseModel):
    key: str = Field(description="product, version, doc_type, or an extra category's key")
    label: str
    builtin: bool = Field(description="product, version and doc_type: the document's folders")
    multiple: bool = Field(description="Whether a document may have several values")
    values: list[TagValueBody]  # active and retired, in sort order


class TagListResponse(BaseModel):
    categories: list[TagCategoryBody]  # built-ins first


class NewTagCategory(BaseModel):
    model_config = ConfigDict(extra="forbid")

    key: str = Field(max_length=100, description="Lowercase letters, digits and hyphens, starting with a letter")
    label: str = Field(max_length=200)
    multiple: bool = False


class NewTagValue(BaseModel):
    model_config = ConfigDict(extra="forbid")

    code: str = Field(max_length=100, description="Letters, digits, dots, hyphens, underscores; never renamed")
    label: str = Field(max_length=200)


class TagValueChange(BaseModel):
    """Only the fields given change; a code never changes."""

    model_config = ConfigDict(extra="forbid")

    label: str | None = Field(default=None, max_length=200)
    active: bool | None = None
    sort_order: int | None = Field(default=None, ge=0, le=1_000_000)


class PendingNote(BaseModel):
    source: str
    version: str
    reason: Literal["new", "changed", "settings"]
    estimated_cost: float = Field(description="Estimated US dollars to extract this file")


class PrepareFileResult(BaseModel):
    source: str
    changes: int
    platforms: int
    dropped: int
    error: str | None = Field(description="A fixed sentence (never an exception's text); null when it succeeded")
    input_tokens: int = Field(description="Claude input tokens used for this file, retries included")
    output_tokens: int = Field(description="Claude output tokens used for this file, retries included")


class PrepareJobResponse(BaseModel):
    job_id: str
    status: Literal["running", "succeeded", "failed"]
    started_at: datetime
    finished_at: datetime | None
    done: int
    total: int
    results: list[PrepareFileResult]
    error: str | None = Field(description="Set when status is failed")


class ComparisonStatusResponse(BaseModel):
    pending: list[PendingNote]
    total_estimated_cost: float
    last_job: PrepareJobResponse | None


class PrepareStarted(BaseModel):
    job_id: str
