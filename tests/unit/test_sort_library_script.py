"""scripts/sort_library.py: downloaded PDFs sorted into the documents layout by file and folder name only."""

import csv
import importlib.util
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "sort_library.py"


def load_script():
    spec = importlib.util.spec_from_file_location("sort_library_script", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


sort_library = load_script()


@pytest.mark.parametrize(("folder", "name", "expected"), [
    ("24.4", "OpenText Content Management CE 24.4 Release Notes.pdf", ("24.4", "release-notes")),
    ("16.2", "Content Suite Platform 16.2.0 - Release Notes.pdf", ("16.2", "release-notes")),
    ("content-server-release-notes", "OpenText Content Server 16.2 Release Notes.pdf", ("16.2", "cs-release-notes")),
    ("content-server-release-notes", "OpenText Content Server 16 Release Notes.pdf", ("16.0", "cs-release-notes")),
    ("content-server-release-notes", "Content Server 20 Release Notes.pdf", ("20.2", "cs-release-notes")),
    ("24.4", "Content Server 24.4 - Installation Guide.pdf", ("24.4", "installation-guide")),
    ("16.2", "Content Server 16.2 - Content Server Module Installation and Upgrade Guide.pdf",
     ("16.2", "installation-guide")),
    ("24.4", "Content Server 24.4 - Upgrade Guide.pdf", ("24.4", "upgrade-guide")),
    ("24.4", "Content Server 24.4 - System Administration Guide.pdf", ("24.4", "admin-guide")),
    ("24.4", "Content Server 24.4 - Search Administration Guide.pdf", ("24.4", "admin-guide")),
    ("16.2", "Content Server 16.2 - Records Management Installation and Administration Guide.pdf",
     ("16.2", "admin-guide")),
    ("16.2", "Content Server 16.2 - Directory Services Tenant Management Guide.pdf", ("16.2", "admin-guide")),
    ("16.2", "Content Server 16.2 - Content Server Advanced Indexing and Searching Guide.pdf", ("16.2", "admin-guide")),
    ("24.4", "Content Server 24.4 - Directory Services Integration Administration Guide.pdf", ("24.4", "admin-guide")),
    ("24.4", "Content Server 24.4 - Cloud Deployment Guide.pdf", ("24.4", "deployment-guide")),
    ("24.4", "Content Server 24.4 - Security Hardening Guide.pdf", ("24.4", "security-guide")),
    ("24.4", "Content Server 24.4 - Smart View User Guide.pdf", ("24.4", "user-guide")),
    ("24.4", "Content Server 24.4 - Widget Configuration Guide.pdf", ("24.4", "config-guide")),
    ("24.4", "Content Server 24.4 - Enterprise Applications Integration and Configuration Guide.pdf",
     ("24.4", "config-guide")),
    ("24.4", "Content Server 24.4 - Document Generation Customization Guide.pdf", ("24.4", "config-guide")),
    ("16.2", "Content Server 16.2 - Workflow Designer Guide.pdf", ("16.2", "config-guide")),
    ("24.4", "Content Server 24.4 - Workflow Quick Start Guide.pdf", ("24.4", "config-guide")),
    ("24.4", "Content Server 24.4 - XML Import and Export Guide.pdf", ("24.4", "config-guide")),
])
def test_documents_are_classified_by_name(folder, name, expected):
    assert sort_library.classify(folder, name) == expected


@pytest.mark.parametrize(("folder", "name"), [
    ("24.4", "Content Server 24.4 - Unknown Thing.pdf"),          # no "Guide" title
    ("content-server-release-notes", "Content Server 99 Release Notes.pdf"),  # not a known Content Server note
    ("misc", "Content Server 24.4 - Search Administration Guide.pdf"),          # folder is not a version
])
def test_unknown_documents_are_not_guessed(folder, name):
    assert sort_library.classify(folder, name) is None


def make(root: Path, *paths: str) -> None:
    for path in paths:
        (root / path).parent.mkdir(parents=True, exist_ok=True)
        (root / path).write_bytes(b"%PDF-1.7 test")


def test_a_dry_run_copies_nothing(tmp_path, capsys):
    make(tmp_path / "in", "24.4/Content Server 24.4 - Upgrade Guide.pdf")
    assert sort_library.main([str(tmp_path / "in"), str(tmp_path / "out")]) == 0
    assert not (tmp_path / "out").exists()
    assert "1 to sort" in capsys.readouterr().out


def test_copy_sorts_into_the_layout_writes_a_manifest_and_never_overwrites(tmp_path):
    make(tmp_path / "in", "24.4/Content Server 24.4 - Upgrade Guide.pdf",
         "24.4/Content Server 24.4 - Users, Groups, and Domains Administration Guide.pdf",
         "24.4/notes.txt")
    out = tmp_path / "out"
    existing = out / "content-management/24.4/upgrade-guide/Content Server 24.4 - Upgrade Guide.pdf"
    existing.parent.mkdir(parents=True)
    existing.write_bytes(b"keep me")
    assert sort_library.main([str(tmp_path / "in"), str(out), "--copy"]) == 0
    assert existing.read_bytes() == b"keep me"  # never overwritten
    renamed = out / "content-management/24.4/admin-guide/Content Server 24.4 - Users_ Groups_ and Domains Administration Guide.pdf"
    assert renamed.exists()  # the app's file-name rules: commas are not allowed
    rows = list(csv.DictReader(open(out / "manifest.csv", encoding="utf-8")))
    assert sorted((r["version"], r["doc_type"], r["status"]) for r in rows) == [
        ("24.4", "admin-guide", "copied"), ("24.4", "upgrade-guide", "already there")]


def test_unsorted_pdfs_make_the_run_fail(tmp_path, capsys):
    make(tmp_path / "in", "24.4/Content Server 24.4 - Unknown Thing.pdf")
    assert sort_library.main([str(tmp_path / "in"), str(tmp_path / "out")]) == 1
    assert "Unknown Thing" in capsys.readouterr().out



def test_every_document_type_it_files_into_is_on_the_seeded_master_list():
    from rag.dms.tags import SEED_VALUES

    seeded = {code for code, _ in SEED_VALUES["doc_type"]}
    produced = {doc_type for doc_type, _ in sort_library.TITLE_RULES} | {"release-notes", "cs-release-notes"}
    assert produced <= seeded
