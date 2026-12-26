"""HTTP API over the RAG prototype.

Run: python -m uvicorn rag.api.app:app --host 127.0.0.1 --port 8000   (interactive docs at /docs)

Endpoints are plain `def` functions: FastAPI runs them in a thread pool, so a slow model call doesn't
block other requests, and the synchronous vector-store calls work exactly as they do in the scripts.
Ingestion jobs are tracked in memory (see rag.api.jobs): run a single worker process, and expect job
history to be gone after a restart.

Every request needs a signed-in user except the few public ones (rag.api.auth): users are added with
scripts/create_user.py and sign in at POST /auth/login.
"""

import logging
import threading
import time
from pathlib import Path

from fastapi import Depends, FastAPI, HTTPException, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from langchain_core.documents import Document

from rag.api.architecture import architecture_routes
from rag.api.auth import SIGN_IN_REQUIRED, RequireSignIn, auth_routes, current_user, require_role
from rag.api.comparison import comparison_routes
from rag.api.documents import UploadSizeLimit, document_routes
from rag.api.errors import backend_failure
from rag.api.frontend import serve_frontend
from rag.api.jobs import IngestJob, IngestJobs, JobAlreadyRunning, PrepareJobs
from rag.api.tags import tag_routes
from rag.api.users import user_routes
from rag.api.schemas import (
    ChatRequest,
    ChatResponse,
    ChatSource,
    ComparisonInfo,
    ErrorResponse,
    HealthResponse,
    IngestConflictResponse,
    IngestJobResponse,
    IngestReportBody,
    ProductScope,
    ScopedProduct,
)
from rag.auth.attempts import SignInAttempts
from rag.auth.manage import UserAdmin
from rag.auth.sessions import Authenticator
from rag.auth.store import UserStore
from rag.chat_limits import ChatLimitReached, ChatLimits, ChatUsageStore, DailyCounts
from rag.comparison.answer import Coverage
from rag.comparison.followup import keeps_versions
from rag.comparison.model import extraction_fingerprint
from rag.comparison.product import ProductChoice
from rag.comparison.question import (
    ComparisonQuery, is_about_upgrading, looks_like_comparison, parse_comparison,
)
from rag.comparison.store import ChangeStore
from rag.config import Settings, get_settings
from rag.dms.library import DocumentLibrary, build_library
from rag.dms.tags import TagNotFound, TagRepository
from rag.generation.conversation import ConversationTurn
from rag.generation.llm import Answer
from rag.generation.prompts import NO_ANSWER
from rag.health import check_services
from rag.ingestion.passages import IngestionRunning
from rag.ingestion.pipeline import IngestReport
from rag.question_log import QuestionLog, log_entry
from rag.retrieval.scope import SearchScope, choose_scope, question_replied_to, rewrite_fits
from rag.retrieval.version import choose_version, depends_on_product
from rag.service import (
    Services,
    ask,
    build_change_store,
    build_services,
    compare,
    comparison_product,
    direct_comparison,
    known_versions,
    product_names,
    release_note_versions,
    run_ingest,
    standalone_question,
    tag_sources,
)

logger = logging.getLogger(__name__)

INGEST_FAILED = "Ingestion failed unexpectedly; see the server log."


def create_app(settings: Settings | None = None, services: Services | None = None,
               library: DocumentLibrary | None = None, tags: TagRepository | None = None,
               change_store: ChangeStore | None = None, auth: Authenticator | None = None,
               chat_usage: DailyCounts | None = None) -> FastAPI:
    """Build the app. `services`, `library`, `tags`, `change_store`, `auth` and `chat_usage` can be passed in
    prebuilt (tests); otherwise they are built on first use."""
    settings = settings or get_settings()
    # require_role runs before every API route: users with the role "user" may use only rag.api.auth.USER_ROUTES.
    app = FastAPI(title="Docs Assistant API", version="0.1.0", dependencies=[Depends(require_role)])
    app.state.settings = settings
    # Added before CORS, so CORS stays the outer layer and its headers reach the browser on a 413 (and 401) too.
    app.add_middleware(UploadSizeLimit, max_upload_mb=settings.max_upload_mb)
    # Outside the upload limit, so a request without a session is refused before any upload is read.
    web_app = {"is_path": lambda method, path: False}  # set once the web app is served (serve_frontend)
    app.add_middleware(RequireSignIn, get_auth=lambda: get_auth(),
                       web_app_path=lambda method, path: web_app["is_path"](method, path))
    app.add_middleware(
        CORSMiddleware,
        allow_origins=list(settings.api_cors_origins),
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
        allow_headers=["Content-Type"],
    )

    # Built on the first request that needs them, not at startup, so the API (and /health) still
    # starts while Docker or Ollama is down. A failed build isn't cached; the next request retries.
    built = {"services": services, "library": library, "tags": tags, "change_store": change_store, "auth": auth,
             "chat_usage": chat_usage}
    build_lock = threading.Lock()

    def get_services() -> Services:
        with build_lock:
            if built["services"] is None:
                built["services"] = build_services(settings)
            return built["services"]

    def get_library() -> DocumentLibrary:
        with build_lock:
            if built["library"] is None:
                built["library"] = build_library(settings)
            return built["library"]

    def get_tags() -> TagRepository:
        with build_lock:
            if built["tags"] is None:
                built["tags"] = build_tags(settings)
            return built["tags"]

    def get_auth() -> Authenticator:
        with build_lock:
            if built["auth"] is None:
                built["auth"] = build_auth(settings)
            return built["auth"]

    def get_change_store() -> ChangeStore:
        with build_lock:
            if built["change_store"] is None:
                built["change_store"] = build_change_store(settings)
            return built["change_store"]

    def get_chat_usage() -> DailyCounts:
        with build_lock:
            if built["chat_usage"] is None:
                built["chat_usage"] = build_chat_usage(settings)
            return built["chat_usage"]

    # Only Claude costs money per question.
    limits = (ChatLimits(settings.chat_daily_limit, settings.chat_per_minute_limit, get_chat_usage)
              if settings.llm_provider == "anthropic" else None)
    jobs = IngestJobs()
    prepare_jobs = PrepareJobs()
    question_log = QuestionLog(Path(settings.question_log)) if settings.question_log else None

    @app.exception_handler(Exception)
    async def unexpected_error(request: Request, error: Exception) -> JSONResponse:
        # Details go to the server log only; clients never see internals such as connection strings.
        logger.error("Unhandled error on %s %s", request.method, request.url.path, exc_info=error)
        return JSONResponse(status_code=500, content={"detail": "Internal server error."})

    @app.get("/health", response_model=HealthResponse, response_model_exclude_none=True,
             responses={503: {"model": HealthResponse}})
    def health(request: Request, response: Response) -> HealthResponse:
        """Whether the model services and the database are reachable: 200 if so, 503 if not. Signed out, only the
        status is given: model names and problem details are for signed-in users."""
        problems = check_services(settings, need_chat_model=True)
        if problems:
            response.status_code = 503
        status = "unavailable" if problems else "ok"
        if current_user(request) is None:
            return HealthResponse(status=status)
        return HealthResponse(
            status=status,
            llm_model=settings.llm_model,
            embedding_model=settings.embedding_model,
            passages_per_question=settings.passages_per_question,
            problems=problems,
        )

    @app.post(
        "/chat",
        response_model=ChatResponse,
        responses={429: {"model": ErrorResponse}, 502: {"model": ErrorResponse}, 503: {"model": ErrorResponse}},
    )
    def chat(request: ChatRequest, http_request: Request) -> ChatResponse:
        """Answer a question from the indexed documents, optionally limited to a product, version, document type
        and extra tags. A question comparing two versions ("what changed between 16.2 and 24.4?") is answered from
        the release notes' extracted changes instead, honouring only the product filter; without one, the product
        named in the question counts, and the reply asks for the product when it isn't clear.

        With Claude, each user's questions are limited (rag.chat_limits): 429 with Retry-After when a limit is
        reached."""
        if limits is None:
            return answer_question(request)
        user = current_user(http_request)
        if user is None:  # not reachable through RequireSignIn; kept so that no question goes uncounted
            raise HTTPException(status_code=401, detail=SIGN_IN_REQUIRED)
        try:
            with limits.question(user):
                return answer_question(request)
        except ChatLimitReached as reached:
            if question_log is not None:
                question_log.write(log_entry(
                    question=request.question, product=request.product, version=request.version,
                    doc_type=request.doc_type, tags=request.tags,
                    k=settings.passages_per_question if request.k is None else request.k,
                    model=settings.llm_model, outcome="limited", status=429, elapsed_ms=0, error=str(reached),
                    history_turns=len(request.history or [])))
            raise HTTPException(status_code=429, detail=str(reached),
                                headers={"Retry-After": str(reached.retry_after)}) from None
        except HTTPException:
            raise
        except Exception as error:  # answer_question() reports its own failures: this is the daily count's database
            failure = backend_failure(error)
            if failure is None:
                raise
            logger.warning("Couldn't check the chat limits", exc_info=error)
            raise HTTPException(status_code=failure[0], detail=failure[1]) from None

    def answer_question(request: ChatRequest) -> ChatResponse:
        """What /chat does once the question may be asked."""
        started = time.monotonic()
        comparison: dict | None = None  # for the log: the range, then also what the comparison covered
        scope = SearchScope()  # the products an ordinary question is searched in
        question_version: str | None = None  # the version it names and is searched in, without a Version filter
        version_overruled: str | None = None  # another version the question names, overruled by the Version filter
        history = history_of(request)
        rewritten: str | None = None  # a follow-up rewritten into a complete question; None = searched as asked

        def elapsed_ms() -> int:
            return round((time.monotonic() - started) * 1000)

        def record(outcome: str, status: int, elapsed: int, answer: str | None = None,
                   passages: list[Document] | None = None, error: str | None = None) -> None:
            if question_log is not None:
                question_log.write(log_entry(
                    question=request.question, product=request.product, version=request.version,
                    doc_type=request.doc_type, tags=request.tags,
                    k=settings.passages_per_question if request.k is None else request.k,
                    model=settings.llm_model, outcome=outcome, status=status, elapsed_ms=elapsed,
                    answer=answer, passages=passages or [], error=error, comparison=comparison,
                    searched_products=list(scope.codes),
                    standalone_question=rewritten, history_turns=len(history),
                ))

        problems = check_services(settings, need_chat_model=True)
        if problems:
            record("unavailable", 503, elapsed_ms(), error=" ".join(problems))
            raise HTTPException(status_code=503, detail=" ".join(problems))

        started = time.monotonic()  # elapsed_ms covers answering, as before, not the service checks
        info: ComparisonInfo | None = None
        try:
            question = request.question
            direct = direct_comparison(get_tags, question, history)
            replied_to = None
            if direct is None and history:
                replied_to = question_replied_to(question, history, get_tags().categories())
            if replied_to is not None:  # which product was meant: the same question again, about that product
                question = rewritten = replied_to[0]
            elif direct is None and history and settings.follow_ups:
                rewrite = standalone_question(get_services(), question, history, follow_up_products())
                if looks_like_comparison(question):
                    fits = keeps_versions(question, rewrite.question, known_versions(get_tags()))
                else:  # upgrade instructions must not come back as a comparison
                    fits = not (is_about_upgrading(question) and looks_like_comparison(rewrite.question))
                # The earlier question added to a refused rewrite must not make this one a comparison.
                if rewrite.reason is not None and looks_like_comparison(rewrite.question):
                    fits = False
                if rewrite.rewritten and fits:
                    question = rewritten = rewrite.question
            # Only a question shaped like a comparison needs the master Version list.
            versions = known_versions(get_tags()) if direct or looks_like_comparison(question) else []
            query = direct.query if direct else parse_comparison(question, versions)
            if query is not None:
                typed, context = (direct.typed, direct.context) if direct else (request.question, question)
                comparison = {"from": query.low, "to": query.high}
                choice = comparison_product(get_tags(), get_change_store, request.product, typed, context, query)
                if choice.clarification is not None:
                    # The reply asks about the question as typed: showing a rewrite of it would only confuse.
                    comparison["clarification"] = choice.reason
                    elapsed = elapsed_ms()
                    record("clarification", 200, elapsed, answer=choice.clarification)
                    return ChatResponse(answer=choice.clarification, no_answer=False, sources=[],
                                        model=settings.llm_model, model_used=False, elapsed_ms=elapsed)
                if direct:
                    rewritten = direct.shown
                result, coverage = compare_versions(query, choice, versions)
                comparison["product"] = choice.code
                info = ComparisonInfo(
                    from_version=query.low, to=query.high, versions_covered=coverage.prepared,
                    versions_missing=[v for v in coverage.versions if v not in coverage.prepared])
                comparison = {**comparison, **info.model_dump(by_alias=True), "pending": coverage.pending,
                              "items_given": len(result.retrieved), "items_cited": len(result.sources)}
            else:
                categories = get_tags().categories()
                listed = [value.code for c in categories if c.key == "version" for value in c.values]
                scope = choose_scope(request.product, request.question, question, categories, history,
                                     needs_product=depends_on_product(request.question, question, listed))
                if rewritten is not None and replied_to is None and not rewrite_fits(
                        request.question, rewritten, scope, categories):
                    question, rewritten = request.question, None
                if scope.clarification is not None:
                    rewritten = None
                    elapsed = elapsed_ms()
                    record("clarification", 200, elapsed, answer=scope.clarification)
                    return ChatResponse(answer=scope.clarification, no_answer=False, sources=[],
                                        model=settings.llm_model, model_used=False, elapsed_ms=elapsed)
                chosen = any(code for codes in (request.tags or {}).values() for code in codes)
                sources = tag_sources(get_tags(), request.tags) if chosen else None
                if not request.version:  # the Version filter wins over a version named in the question
                    asked = question if replied_to else request.question
                    question_version = (replied_to[1] if replied_to else None) or choose_version(
                        asked, question, listed)
                else:  # only as typed: the conversation's version is no surprise once the filter was changed
                    named = choose_version(request.question, request.question, listed)
                    version_overruled = named if named != request.version else None
                result = ask(get_services(), question, k=request.k, version=request.version or question_version,
                             product=scope.codes or None, doc_type=request.doc_type, sources=sources,
                             history=history)
        except TagNotFound as error:
            raise HTTPException(status_code=422, detail=str(error)) from None
        except Exception as error:
            failure = backend_failure(error)
            if failure is None:
                # The exception's type only: its message may hold secrets (a connection string, a path).
                record("error", 500, elapsed_ms(), error=type(error).__name__)
                raise
            logger.warning("Backend failure during /chat", exc_info=error)
            record("error", failure[0], elapsed_ms(), error=failure[1])
            raise HTTPException(status_code=failure[0], detail=failure[1]) from None

        elapsed = elapsed_ms()
        no_answer = NO_ANSWER in result.text
        # A comparison logs its cited items, numbered as the answer cites them: all of them could be hundreds, and
        # their numbers before renumbering would not match the answer. Their count is in `comparison`.
        passages = result.sources if info is not None else result.retrieved
        record("no_answer" if no_answer else "answered", 200, elapsed, answer=result.text, passages=passages)
        return ChatResponse(
            answer=result.text,
            no_answer=no_answer,
            sources=[_source(number, doc) for number, doc in enumerate(result.sources, 1)],
            model=settings.llm_model,
            model_used=result.model_used,
            elapsed_ms=elapsed,
            comparison=info,
            product_scope=ProductScope(
                products=[ScopedProduct(code=code, label=label) for code, label in zip(scope.codes, scope.labels)],
                chosen_by=scope.chosen_by, overruled=list(scope.overruled), unrecognised=list(scope.unrecognised),
            ) if scope.codes else None,
            question_version=question_version,
            version_overruled=version_overruled,
            standalone_question=rewritten,
        )

    def follow_up_products() -> list[str]:
        """The master list's product names, for checking a rewritten follow-up; none when the lists can't be read
        (the rewrite then goes unchecked for products only, rather than the question failing)."""
        try:
            return product_names(get_tags().categories())
        except Exception as error:
            logger.warning("Product list unavailable for checking a follow-up (%s)", type(error).__name__)
            return []

    def compare_versions(query: ComparisonQuery, product: ProductChoice, versions: list[str]) -> tuple[Answer, Coverage]:
        """A comparison from the extracted changes. Which releases have a release note, and which notes changed
        since they were prepared, comes from the document library's records (no file is read)."""
        store = get_change_store()
        present, pending = release_note_versions(
            get_library().list(), store.prepared_files(), extraction_fingerprint(settings.extraction_model),
            product.code)
        return compare(get_services(), store, query, product.code, versions, present, pending,
                       label=product.label, overrides=product.overrides)

    @app.post(
        "/documents/ingest",
        status_code=202,
        response_model=IngestJobResponse,
        responses={409: {"model": IngestConflictResponse}, 500: {"model": ErrorResponse},
                   503: {"model": ErrorResponse}},
    )
    def start_ingest(response: Response) -> IngestJobResponse | JSONResponse:
        """Index the configured documents folder in a background job; poll the job until it finishes.

        Takes no input: the folder always comes from DOCUMENTS_DIR, never from the request.
        """
        documents_dir = Path(settings.documents_dir)
        if not documents_dir.is_dir():
            raise HTTPException(status_code=500, detail="The documents folder (DOCUMENTS_DIR) doesn't exist on the server.")
        problems = check_services(settings, need_chat_model=False)
        if problems:
            raise HTTPException(status_code=503, detail=" ".join(problems))

        try:
            job = start_job(documents_dir)
        except JobAlreadyRunning as running:
            return JSONResponse(
                status_code=409,
                content={"detail": "An ingestion job is already running.", "job_id": running.job.id},
            )
        response.headers["Location"] = f"/documents/ingest/{job.id}"
        return _job_body(job)

    def start_job(documents_dir: Path) -> IngestJob:
        """Register a job and run it in a background thread; raises JobAlreadyRunning if one is running."""
        job = jobs.start()
        try:
            threading.Thread(target=run_job, args=(job.id, documents_dir), name=f"ingest-{job.id[:8]}",
                             daemon=True).start()
        except Exception:
            jobs.fail(job.id, INGEST_FAILED)
            raise
        return job

    def start_indexing_if_idle() -> IngestJob | None:
        """Start an ingestion job if none is running and the services are up; otherwise do nothing (the
        waiting documents stay pending). Never raises: it runs after an upload has already succeeded."""
        documents_dir = Path(settings.documents_dir)
        try:
            if not documents_dir.is_dir() or check_services(settings, need_chat_model=False):
                return None
            return start_job(documents_dir)
        except JobAlreadyRunning:
            return None  # that job starts another one for documents still pending when it ends
        except Exception as error:
            logger.error("Couldn't start indexing", exc_info=error)
            return None

    def run_job(job_id: str, documents_dir: Path) -> None:
        try:
            report = tracked_ingest(documents_dir)
        except Exception as error:
            logger.error("Ingestion job %s failed", job_id, exc_info=error)
            jobs.fail(job_id, failure_message(error))
        else:
            jobs.succeed(job_id, report)
            # Documents uploaded while this job ran are still pending: index them too. The job is finished
            # first, so an upload either starts its own job or is seen here, never neither.
            if documents_waiting():
                start_indexing_if_idle()

    def tracked_ingest(documents_dir: Path) -> IngestReport:
        """The existing ingestion run, with the document library's statuses kept in step when it's available."""
        def ingest() -> IngestReport:
            return run_ingest(get_services(), documents_dir)

        library = None
        if settings.database_url:
            try:
                library = get_library()
            except Exception as error:
                logger.warning("Ingesting without updating document statuses: the document library is "
                               "unavailable", exc_info=error)
        return library.tracker.run(ingest, failure_message) if library else ingest()

    def documents_waiting() -> bool:
        library = built["library"]
        try:
            return library is not None and library.repository.count_pending() > 0
        except Exception as error:
            logger.warning("Couldn't check for documents waiting to be indexed", exc_info=error)
            return False

    @app.get(
        "/documents/ingest/{job_id}",
        response_model=IngestJobResponse,
        responses={404: {"model": ErrorResponse}},
    )
    def ingest_status(job_id: str) -> IngestJobResponse:
        """A job's state: running, then succeeded (with its report) or failed (with a reason)."""
        job = jobs.get(job_id)
        if job is None:
            raise HTTPException(
                status_code=404,
                detail="Unknown ingestion job. Job history is kept in memory and is lost when the server restarts.",
            )
        return _job_body(job)

    def get_user_admin() -> UserAdmin:
        auth = get_auth()
        return UserAdmin(auth.users, now=auth.now)

    attempts = SignInAttempts()
    password_attempts = SignInAttempts(reason="Too many wrong passwords.")  # for Change password
    app.include_router(auth_routes(settings, get_auth, get_user_admin, attempts, password_attempts))
    app.include_router(user_routes(get_user_admin, attempts, password_attempts))
    app.include_router(architecture_routes())
    app.include_router(document_routes(settings, get_library, jobs, start_indexing_if_idle))
    app.include_router(tag_routes(settings, get_tags))
    app.include_router(comparison_routes(settings, get_change_store, get_tags, jobs, prepare_jobs))
    if settings.frontend_dist:
        # last: it reserves the paths of the routes above
        web_app["is_path"] = serve_frontend(app, Path(settings.frontend_dist))
    return app


def build_tags(settings: Settings) -> TagRepository:
    """The master lists for tags, their tables created and seeded on first use."""
    if not settings.database_url:
        raise ValueError("DATABASE_URL is required for the tag lists")
    tags = TagRepository(settings.database_url, chunks_table=settings.vector_table)
    tags.create_tables()
    tags.seed()
    return tags


def build_auth(settings: Settings) -> Authenticator:
    """Sign-in over the users and sessions tables, created on first use."""
    if not settings.database_url:
        raise ValueError("DATABASE_URL is required for sign-in")
    users = UserStore(settings.database_url)
    users.create_tables()
    return Authenticator(users, session_hours=settings.session_hours)


def build_chat_usage(settings: Settings) -> ChatUsageStore:
    """The daily question counts, their table created on first use. The users table exists by then: a question needs
    a signed-in user (build_auth)."""
    if not settings.database_url:
        raise ValueError("DATABASE_URL is required for the chat limits")
    usage = ChatUsageStore(settings.database_url)
    usage.create_tables()
    return usage


def failure_message(error: Exception) -> str:
    """A client-safe reason for a failed ingestion run."""
    if isinstance(error, IngestionRunning):
        return str(error)
    failure = backend_failure(error)
    return failure[1] if failure else INGEST_FAILED


def history_of(request: ChatRequest) -> list[ConversationTurn]:
    """The conversation's earlier turns sent with a question (none for a first question)."""
    return [ConversationTurn(question=turn.question, answer=turn.answer,
                             products=tuple(code for code in turn.products if code)) for turn in request.history or []]


def _source(number: int, doc: Document) -> ChatSource:
    meta = doc.metadata
    return ChatSource(
        number=number,
        source=meta.get("source"),
        product=meta.get("product"),
        version=meta.get("version"),
        doc_type=meta.get("doc_type"),
        page=meta.get("page"),
        distance=meta.get("distance"),  # none for the items of a version comparison
        excerpt=doc.page_content,  # the whole passage the model read (section line + up to CHUNK_SIZE characters)
    )


def _job_body(job: IngestJob) -> IngestJobResponse:
    report = job.report
    return IngestJobResponse(
        job_id=job.id,
        status=job.status,
        started_at=job.started_at,
        finished_at=job.finished_at,
        report=None if report is None else IngestReportBody(
            added=report.added,
            updated=report.updated,
            unchanged=report.unchanged,
            removed=report.removed,
            no_text=report.no_text,
            failed=[{"source": source, "reason": reason} for source, reason in report.failed.items()],
            kept=report.kept,
            chunks_stored=report.chunks_stored,
        ),
        error=job.error,
    )


app = create_app()
