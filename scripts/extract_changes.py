"""CLI: extract the changes and platform support of the release notes with Claude (for version comparison).

Usage: python scripts/extract_changes.py [--yes]
Without --yes it only lists the release notes that need (re-)extracting with an estimated cost, and calls nothing paid.
With --yes it runs the extraction (needs LLM_PROVIDER=anthropic and ANTHROPIC_API_KEY) and stores the results.
"""

import argparse
import sys
from pathlib import Path

from rag.comparison.extract import estimate_cost, pending_files
from rag.comparison.model import extraction_fingerprint
from rag.config import get_settings
from rag.dms.tags import TagRepository
from rag.health import check_extraction_services
from rag.providers import get_extractor
from rag.service import build_change_store, known_versions, prepare_changes


def main() -> int:
    settings = get_settings()
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--yes", action="store_true", help="run the extraction (calls the paid API)")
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
    pending = pending_files(documents_dir, store, extraction_fingerprint(settings.extraction_model))
    total = 0.0
    for file in pending:
        cost = estimate_cost(file.chars, settings.extraction_model)
        total += cost
        print(f"{file.source} · {file.reason} · ~${cost:.2f}")
    print(f"{len(pending)} file(s) to extract with {settings.extraction_model}, estimated ~${total:.2f} in total.")
    if not args.yes:
        print("Nothing was sent. Run again with --yes to extract.")
        return 0
    if not pending:
        print("Nothing to prepare.")

    try:
        extractor = get_extractor(settings)
    except ValueError as error:
        print(error, file=sys.stderr)
        return 1
    tags = TagRepository(settings.database_url, chunks_table=settings.vector_table)
    tags.create_tables()
    tags.seed()
    results = prepare_changes(settings, store, extractor, known_versions(tags),
                              progress=lambda done, count: print(f"[{done}/{count}]", flush=True))
    failed = 0
    for result in results:
        if result.error:
            failed += 1
            print(f"{result.source}: FAILED: {result.error}")
        else:
            print(f"{result.source}: {result.changes} changes, {result.platforms} platform rows, "
                  f"{result.dropped} dropped")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
