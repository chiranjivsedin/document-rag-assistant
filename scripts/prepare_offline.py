"""Prepare release notes for version comparison without the API (no cost): export tasks, answer them in a Claude
session (e.g. Claude Code on a team plan), then import the answers through the API route's own checks.

    prepare_offline.py export OUT_DIR --only 23.4/release-notes   # one task file per 12-page batch + prompt + schema
    (write <batch>.json beside each <batch>.txt: the JSON the schema describes, following SYSTEM_PROMPT.md)
    prepare_offline.py import OUT_DIR --only 23.4/release-notes   # check and store; a file with a missing answer is
                                                                  # skipped and keeps its old rows

The stored rows get the API route's stamp (EXTRACTION_MODEL + extraction version): the prompt, schema and checks are
the same, so answer them with that model. Keep OUT_DIR outside the repository: it holds licensed release-note text.
"""

import argparse
import sys
from pathlib import Path

from rag.comparison.extract import PREPARATION_RUNNING_ELSEWHERE, pending_files, prepare_file, select_files
from rag.comparison.model import extraction_fingerprint
from rag.comparison.offline import ReplayExtractor, check_folder, export_file, folder_name
from rag.config import get_settings
from rag.dms.tags import TagRepository
from rag.health import check_extraction_services
from rag.service import build_change_store, known_versions


def main() -> int:
    settings = get_settings()
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("step", choices=["export", "import"])
    parser.add_argument("out_dir", type=Path, help="folder for the tasks and answers (outside the repository)")
    parser.add_argument("--only", action="append", default=[], metavar="SOURCE",
                        help="only release notes whose source path contains this (repeatable)")
    args = parser.parse_args()

    documents_dir = Path(settings.documents_dir)
    problems = check_extraction_services(settings, need_claude=False)
    if problems:
        print("\n".join(problems), file=sys.stderr)
        return 1
    store = build_change_store(settings)
    stamp = extraction_fingerprint(settings.extraction_model)
    chosen = select_files(pending_files(documents_dir, store, stamp), args.only)
    if not chosen:
        print("No pending release note matches." if args.only else "Nothing to prepare.")
        return 0

    if args.step == "export":
        for file in chosen:
            tasks = export_file(file, documents_dir, args.out_dir)
            print(f"{file.source} -> {folder_name(file)}/ ({len(tasks)} task(s))")
        return 0

    tags = TagRepository(settings.database_url, chunks_table=settings.vector_table)
    tags.create_tables()
    tags.seed()
    versions = set(known_versions(tags))
    lock = store.try_preparation_lock()
    if lock is None:
        print(PREPARATION_RUNNING_ELSEWHERE, file=sys.stderr)
        return 1
    failed = 0
    with lock:
        for file in chosen:
            folder = args.out_dir / folder_name(file)
            problem = check_folder(folder, file, documents_dir)
            if problem:
                failed += 1
                print(f"{file.source} · FAILED: {problem}")
                continue
            result = prepare_file(file, documents_dir, store, ReplayExtractor(folder), stamp, versions)
            if result.error:
                failed += 1
                print(f"{file.source} · FAILED: {result.error}")
            else:
                print(f"{file.source} · {result.changes} changes, {result.platforms} platform rows, "
                      f"{result.dropped} dropped")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
