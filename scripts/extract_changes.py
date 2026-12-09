"""CLI: extract the changes and platform support of the release notes with Claude (for version comparison).

Usage: python scripts/extract_changes.py [--only SOURCE ...] [--limit N] [--yes]
Without --yes it only lists the release notes that need (re-)extracting with an estimated cost, and calls nothing paid.
With --yes it runs the extraction (needs LLM_PROVIDER=anthropic and ANTHROPIC_API_KEY), stores the results and prints,
per file, the rows stored and dropped and the API usage. --only (repeatable; a source path or part of one) and
--limit (the first N pending files, in version order) choose the files, for the preview and the run alike.
"""

import argparse
import sys
from pathlib import Path

from rag.comparison.extract import (
    PREPARATION_RUNNING_ELSEWHERE,
    FileResult,
    estimate_cost,
    pending_files,
    select_files,
    usage_cost,
)
from rag.comparison.model import extraction_fingerprint
from rag.config import get_settings
from rag.dms.tags import TagRepository
from rag.health import check_extraction_services
from rag.providers import get_extractor
from rag.service import build_change_store, known_versions, prepare_changes


def positive(text: str) -> int:
    value = int(text)
    if value < 1:
        raise argparse.ArgumentTypeError("must be 1 or more")
    return value


def usage(input_tokens: int, output_tokens: int, model: str) -> str:
    return (f"{input_tokens:,} input / {output_tokens:,} output tokens, "
            f"${usage_cost(input_tokens, output_tokens, model):.2f}")


def result_line(result: FileResult, model: str) -> str:
    spent = usage(result.input_tokens, result.output_tokens, model)
    if result.error:
        return f"{result.source}: FAILED: {result.error} ({spent})"
    return (f"{result.source}: {result.changes} changes, {result.platforms} platform rows, "
            f"{result.dropped} dropped; {spent}")


def main() -> int:
    settings = get_settings()
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--yes", action="store_true", help="run the extraction (calls the paid API)")
    parser.add_argument("--only", action="append", default=[], metavar="SOURCE",
                        help="only release notes whose source path contains this (repeatable)")
    parser.add_argument("--limit", type=positive, metavar="N", help="only the first N pending release notes")
    args = parser.parse_args()

    documents_dir = Path(settings.documents_dir)
    if not documents_dir.is_dir():
        print(f"Documents folder not found: {documents_dir}", file=sys.stderr)
        return 1
    problems = check_extraction_services(settings, need_claude=args.yes)
    if problems:
        print("\n".join(problems), file=sys.stderr)
        return 1

    store = build_change_store(settings)
    model = settings.extraction_model
    pending = pending_files(documents_dir, store, extraction_fingerprint(model))
    chosen = select_files(pending, args.only, args.limit)
    if args.only and not chosen:
        print(f"No pending release note matches --only {' / '.join(args.only)}.")
    total = 0.0
    for file in chosen:
        cost = estimate_cost(file.chars, model)
        total += cost
        print(f"{file.source} · {file.reason} · ~${cost:.2f}")
    left_out = f" (of {len(pending)} pending)" if len(chosen) != len(pending) else ""
    print(f"{len(chosen)} file(s) to extract{left_out} with {model}, estimated ~${total:.2f} in total.")
    if not args.yes:
        print("Nothing was sent. Run again with --yes to extract.")
        return 0
    if not chosen:
        print("Nothing to prepare.")
        return 0

    try:
        extractor = get_extractor(settings)
    except ValueError as error:
        print(error, file=sys.stderr)
        return 1
    tags = TagRepository(settings.database_url, chunks_table=settings.vector_table)
    tags.create_tables()
    tags.seed()
    lock = store.try_preparation_lock()
    if lock is None:
        print(PREPARATION_RUNNING_ELSEWHERE, file=sys.stderr)
        return 1
    with lock:
        results = prepare_changes(settings, store, extractor, known_versions(tags),
                                  progress=lambda done, count: print(f"[{done}/{count}]", flush=True),
                                  sources=[file.source for file in chosen])
    for result in results:
        print(result_line(result, model))
    failed = sum(1 for result in results if result.error)
    spent = usage(sum(r.input_tokens for r in results), sum(r.output_tokens for r in results), model)
    print(f"Total: {spent}" + (f"; {failed} file(s) failed" if failed else ""))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
