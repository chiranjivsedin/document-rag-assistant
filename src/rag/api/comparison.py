"""The version comparison's "Prepare for comparison" button: what is waiting to be extracted (open to everyone, with
a cost estimate) and the admin-only job that extracts it with Claude. The job runs in a background thread; clients
poll it by its id. Like ingestion it lives in memory and one runs at a time, and it never starts while an
ingestion job runs. A PostgreSQL advisory lock, held from the request until the job ends, also keeps it from
running at the same time as scripts/extract_changes.py (or another server process).

File errors in the results are extract.py's fixed sentences, shown as they are: these endpoints are open, so no
exception text ever reaches them."""

import logging
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, Depends, Header, HTTPException
from fastapi.responses import JSONResponse

from rag.api.errors import backend_failure
from rag.api.jobs import IngestJobs, JobAlreadyRunning, PrepareJob, PrepareJobs
from rag.api.schemas import (
    ComparisonStatusResponse,
    ErrorResponse,
    PendingNote,
    PrepareFileResult,
    PrepareJobResponse,
    PrepareStarted,
)
from rag.api.tags import require_admin
from rag.comparison.extract import PREPARATION_RUNNING_ELSEWHERE, estimate_cost, pending_files
from rag.comparison.model import extraction_fingerprint
from rag.comparison.store import ChangeStore
from rag.config import Settings
from rag.dms.tags import TagRepository
from rag.health import check_extraction_services
from rag.providers import get_extractor
from rag.service import known_versions, prepare_changes

logger = logging.getLogger(__name__)

PREPARE_FAILED = "Preparing the comparison failed. See the server log."


def failure_message(error: Exception) -> str:
    """A client-safe reason for a failed preparation job."""
    failure = backend_failure(error)
    return failure[1] if failure else PREPARE_FAILED


def job_body(job: PrepareJob) -> PrepareJobResponse:
    return PrepareJobResponse(
        job_id=job.id, status=job.status, started_at=job.started_at, finished_at=job.finished_at,
        done=job.done, total=job.total, error=job.error,
        results=[PrepareFileResult(source=r.source, changes=r.changes, platforms=r.platforms, dropped=r.dropped,
                                   error=r.error, input_tokens=r.input_tokens, output_tokens=r.output_tokens)
                 for r in job.results])


def comparison_routes(settings: Settings, get_store: Callable[[], ChangeStore],
                      get_tags: Callable[[], TagRepository], ingest_jobs: IngestJobs,
                      prepare_jobs: PrepareJobs) -> APIRouter:
    router = APIRouter(prefix="/comparison", tags=["comparison"])

    def admin(x_admin_key: Annotated[str | None, Header()] = None) -> None:
        require_admin(settings, x_admin_key)

    def guarded(call):
        """Call something that touches the database; a database that is down becomes a 503."""
        try:
            return call()
        except Exception as error:
            failure = backend_failure(error)
            if failure is None:
                raise
            raise HTTPException(status_code=failure[0], detail=failure[1])

    def conflict(detail: str, job_id: str) -> JSONResponse:
        return JSONResponse(status_code=409, content={"detail": detail, "job_id": job_id})

    @router.get("/status", response_model=ComparisonStatusResponse, responses={503: {"model": ErrorResponse}})
    def status() -> ComparisonStatusResponse:
        """Release notes whose changes are not extracted yet (new, changed, or extracted with other settings),
        with an estimated cost each. Loads each pending file to count its text, so it is not instant."""
        files = guarded(lambda: pending_files(Path(settings.documents_dir), get_store(),
                                              extraction_fingerprint(settings.extraction_model)))
        pending = [PendingNote(source=f.source, version=f.version, reason=f.reason,
                               estimated_cost=estimate_cost(f.chars, settings.extraction_model)) for f in files]
        last = prepare_jobs.last()
        return ComparisonStatusResponse(pending=pending, total_estimated_cost=sum(p.estimated_cost for p in pending),
                                        last_job=job_body(last) if last else None)

    @router.post("/prepare", status_code=202, response_model=PrepareStarted, dependencies=[Depends(admin)],
                 responses={401: {"model": ErrorResponse}, 403: {"model": ErrorResponse},
                            409: {"model": ErrorResponse}, 503: {"model": ErrorResponse}})
    def prepare():
        """Start extracting the pending release notes with Claude (costs money; admin only)."""
        ingesting = ingest_jobs.running()
        if ingesting is not None:
            return conflict("An ingestion job is running; wait for it to finish.", ingesting.id)
        running = prepare_jobs.running()
        if running is not None:
            return conflict("A preparation job is already running.", running.id)
        problems = check_extraction_services(settings, need_claude=True)
        if problems:
            raise HTTPException(status_code=503, detail=" ".join(problems))
        try:
            extractor = get_extractor(settings)
        except ValueError as error:
            raise HTTPException(status_code=503, detail=str(error))
        store = guarded(get_store)
        versions = guarded(lambda: known_versions(get_tags()))
        lock = guarded(store.try_preparation_lock)
        if lock is None:
            return JSONResponse(status_code=409, content={"detail": PREPARATION_RUNNING_ELSEWHERE})
        try:
            job = prepare_jobs.start()
        except JobAlreadyRunning as already:
            lock.release()
            return conflict("A preparation job is already running.", already.job.id)
        except BaseException:
            lock.release()
            raise
        try:
            threading.Thread(target=run_job, args=(job.id, store, extractor, versions, lock),
                             name=f"prepare-{job.id[:8]}", daemon=True).start()
        except BaseException:
            lock.release()
            prepare_jobs.fail(job.id, PREPARE_FAILED)
            raise
        return PrepareStarted(job_id=job.id)

    def run_job(job_id, store, extractor, versions, lock) -> None:
        # The lock is released before the job is marked finished, so a client that sees it finished can start the
        # next one at once.
        try:
            results = prepare_changes(settings, store, extractor, versions,
                                      progress=lambda done, total: prepare_jobs.progress(job_id, done, total))
        except Exception as error:
            logger.error("Preparation job %s failed", job_id, exc_info=error)
            lock.release()
            prepare_jobs.fail(job_id, failure_message(error))
        else:
            lock.release()
            prepare_jobs.succeed(job_id, results)
        finally:
            lock.release()  # releasing again does nothing

    @router.get("/prepare/{job_id}", response_model=PrepareJobResponse, responses={404: {"model": ErrorResponse}})
    def prepare_status(job_id: str) -> PrepareJobResponse:
        job = prepare_jobs.get(job_id)
        if job is None:
            raise HTTPException(status_code=404, detail="Unknown preparation job. Job history is kept in memory "
                                                        "and is lost when the server restarts.")
        return job_body(job)

    return router
