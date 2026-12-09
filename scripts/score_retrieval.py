"""CLI: score the app's passage search against a retrieval test set (no answer model, nothing paid but embeddings).

Usage: python scripts/score_retrieval.py TEST_SET.json [--no-version] [--set KEY=VALUE ...] [--label NAME]
Needs the database and the embedding service of the current settings (.env), as for asking questions.

For each question it asks find_passages() for 3, 5 and 10 passages (each its own search: a search for more passages
gathers more candidates, so the top 3 of a top-10 search can differ from a top-3 search) and records the rank of the
first right passage: one from the question's guide that contains one of its markers (spacing, case and curly quotes
ignored). It prints how many questions have a right passage in the top 3, 5 and 10, the mean reciprocal rank (from
the top-10 search), and each question's rank. Before scoring it checks that every marker is in some indexed passage,
so a question can't fail because its marker was mistyped.

--set overrides a setting for this run only (e.g. --set HYBRID_SEARCH=false); --no-version ignores the set's
version filter. The test set is a JSON file:
  {"version": "24.4",
   "questions": [{"id": "sec-session", "question": "What is the default session timeout?",
                  "guide": "Security Hardening", "markers": ["<words from the answering passage>"]}, ...]}
"guide" is part of the answering file's name. Markers quote the documents, so keep test sets that quote licensed
text out of this repository (ours are in the developer's acceptance folder).
"""

import argparse
import json
import os
import sys
import time
from pathlib import Path

from dotenv import load_dotenv

from rag import database
from rag.config import get_settings
from rag.service import build_services, find_passages

DEPTHS = (3, 5, 10)
REPO_ENV = Path(__file__).resolve().parents[1] / ".env"


def fold(text: str) -> str:
    return " ".join(text.replace("’", "'").split()).casefold()


def is_right(passage, item: dict) -> bool:
    content = fold(passage.page_content)
    return item["guide"] in passage.metadata["source"] and any(fold(m) in content for m in item["markers"])


def markers_missing(settings, items: list[dict], version: str | None) -> list[str]:
    """Ids of the questions whose markers are in no indexed passage of their guide (within the version, if any)."""
    with database.connect(database.plain_database_url(settings.database_url)) as connection:
        if version:
            rows = connection.execute(
                f"select source, content from {settings.vector_table} where version = %s", (version,)).fetchall()
        else:
            rows = connection.execute(f"select source, content from {settings.vector_table}").fetchall()
    passages = [(source, fold(content)) for source, content in rows]
    return [item["id"] for item in items
            if not any(item["guide"] in source and any(fold(m) in content for m in item["markers"])
                       for source, content in passages)]


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("test_set", type=Path)
    parser.add_argument("--set", action="append", default=[], metavar="KEY=VALUE", dest="pairs")
    parser.add_argument("--no-version", action="store_true", help="search all versions (ignore the set's version)")
    parser.add_argument("--label", default="")
    args = parser.parse_args(argv)
    args.overrides = dict(pair.split("=", 1) for pair in args.pairs)
    return args


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    data = json.loads(args.test_set.read_text(encoding="utf-8"))
    load_dotenv(REPO_ENV)  # the repository's .env, then this run's overrides
    settings = get_settings({**os.environ, **args.overrides})
    items = data["questions"]
    version = None if args.no_version else data.get("version")

    missing = markers_missing(settings, items, version)
    if missing:
        print("Markers not found in any indexed passage (fix the test set first):", ", ".join(missing))
        return 2

    services = build_services(settings)
    ranks, hits, started = {}, dict.fromkeys(DEPTHS, 0), time.time()
    for item in items:
        for k in DEPTHS:
            passages = find_passages(services, item["question"], k=k, version=version)
            rank = next((i for i, p in enumerate(passages, 1) if is_right(p, item)), None)
            hits[k] += rank is not None
            if k == DEPTHS[-1]:
                ranks[item["id"]] = rank

    n = len(items)
    mrr = sum(1 / r for r in ranks.values() if r) / n
    print(f"== {args.label or args.test_set.name}: {n} questions, version {version or 'any'}, "
          f"{time.time() - started:.0f} s" + (f", overrides {args.overrides}" if args.overrides else ""))
    print("   " + "   ".join(f"top {k}: {hits[k]}/{n}" for k in DEPTHS) + f"   MRR {mrr:.2f}")
    for item in items:
        rank = ranks[item["id"]]
        print(f"   {item['id']:16} rank {rank if rank else '-':>2}   {item['question']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
