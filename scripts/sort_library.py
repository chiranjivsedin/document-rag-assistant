"""CLI: sort downloaded OpenText PDFs into the documents layout (<product>/<version>/<doc_type>/<file>).

Usage: python scripts/sort_library.py SOURCE TARGET [--copy] [--product content-management]
SOURCE holds the downloads as they were saved: one folder per version (e.g. 24.4/) with release notes and guides
named "Content Server <version> - <title> Guide.pdf", plus a content-server-release-notes/ folder. Each PDF is
classified by its folder and file name only (see classify()). Without --copy it only lists what it would do.
With --copy it copies into TARGET (never overwriting) and writes TARGET/manifest.csv. A PDF it can't classify is
listed and makes the run fail, so nothing is filed under a wrong type silently.

TARGET is a staging folder: copy its contents into DOCUMENTS_DIR and run indexing (see docs/document-library.md).
"""

import argparse
import csv
import re
import shutil
import sys
from pathlib import Path

from rag.dms.storage import check_folder_name, clean_filename

CS_NOTES_FOLDER = "content-server-release-notes"
# Content Server release notes cover several platform versions; each is filed under the first version it covers,
# which the version comparison maps to the versions it covers (comparison/model.py).
CS_NOTE_VERSIONS = {"16": "16.0", "16.2": "16.2", "20": "20.2", "21.1": "21.1", "21.2": "21.2"}
VERSION = re.compile(r"\d+(?:\.\d+)+")
GUIDE = re.compile(r"Content Server (?P<version>[\d.]+) - (?P<title>.+) Guide\.pdf", re.IGNORECASE)
CS_NOTE = re.compile(r"(?:OpenText )?Content Server (?P<version>[\d.]+) Release Notes\.pdf", re.IGNORECASE)

# Title rules, first match wins. A title is the part between "Content Server <version> - " and " Guide.pdf".
TITLE_RULES: list[tuple[str, re.Pattern[str]]] = [
    ("installation-guide", re.compile(r"^(Installation|.*Module Installation and Upgrade)$")),
    ("upgrade-guide", re.compile(r"^Upgrade$")),
    ("deployment-guide", re.compile(r"Cloud Deployment")),
    ("security-guide", re.compile(r"Security Hardening")),
    ("user-guide", re.compile(r" User$")),
    ("config-guide", re.compile(r"Configuration$|Customization|Designer|Quick Start|Import and Export")),
    ("admin-guide", re.compile(r"Administration|Tenant Management|Indexing and Searching")),
]
MANIFEST_FIELDS = ["version", "doc_type", "file", "source", "status"]


def classify(folder: str, name: str) -> tuple[str, str] | None:
    """(version, doc_type) for a downloaded PDF from its folder and file name, or None if it doesn't fit a rule."""
    if folder == CS_NOTES_FOLDER:
        match = CS_NOTE.fullmatch(name)
        version = CS_NOTE_VERSIONS.get(match.group("version")) if match else None
        return (version, "cs-release-notes") if version else None
    if not VERSION.fullmatch(folder):
        return None
    if "Release Notes" in name:
        return folder, "release-notes"
    match = GUIDE.fullmatch(name)
    if not match:
        return None
    for doc_type, rule in TITLE_RULES:
        if rule.search(match.group("title")):
            return folder, doc_type
    return None


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("source", type=Path)
    parser.add_argument("target", type=Path)
    parser.add_argument("--copy", action="store_true", help="copy the files (without it, only list what would happen)")
    parser.add_argument("--product", default="content-management")
    args = parser.parse_args(argv)
    if not args.source.is_dir():
        print(f"Source folder not found: {args.source}", file=sys.stderr)
        return 1
    check_folder_name(args.product, "product")

    rows, unsorted = [], []
    for pdf in sorted(args.source.rglob("*.pdf")):
        found = classify(pdf.parent.name, pdf.name)
        if found is None:
            unsorted.append(pdf)
            continue
        version, doc_type = found
        target = args.target / args.product / check_folder_name(version, "version") / doc_type / clean_filename(pdf.name)
        status = "already there" if target.exists() else ("copied" if args.copy else "to copy")
        if args.copy and status == "copied":
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(pdf, target)
        rows.append({"version": version, "doc_type": doc_type, "file": target.name, "source": str(pdf),
                     "status": status})

    by_type: dict[str, int] = {}
    for row in rows:
        by_type[row["doc_type"]] = by_type.get(row["doc_type"], 0) + 1
    print(f"{len(rows)} to sort: " + ", ".join(f"{t} {n}" for t, n in sorted(by_type.items())))
    if args.copy:
        args.target.mkdir(parents=True, exist_ok=True)
        with open(args.target / "manifest.csv", "w", newline="", encoding="utf-8") as out:
            writer = csv.DictWriter(out, fieldnames=MANIFEST_FIELDS)
            writer.writeheader()
            writer.writerows(rows)
        print(f"copied {sum(r['status'] == 'copied' for r in rows)}, already there "
              f"{sum(r['status'] == 'already there' for r in rows)}; manifest: {args.target / 'manifest.csv'}")
    else:
        print("Nothing was copied. Run again with --copy to copy.")
    if unsorted:
        print(f"{len(unsorted)} PDF(s) match no rule and were left out:")
        for pdf in unsorted:
            print(f"  {pdf}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
