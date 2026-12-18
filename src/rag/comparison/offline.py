"""Release-note extraction without the API: the same batches, prompt, schema and checks, with the answers written
by a person's Claude session (e.g. Claude Code on a team plan) instead of an API call.

`export_file()` writes, per release note, one task file per batch: exactly the user message the API route sends,
plus the system prompt and the JSON schema once. Whoever extracts writes one `<batch>.json` answer beside each task.
`ReplayExtractor` then plays those answers back through the unchanged `extract.prepare_file()`, so every check
(page exists, quote on its page, versions the note covers) and the storage are the API route's own.
"""

import hashlib
import json
import re
from pathlib import Path

from rag.claude import JsonReply
from rag.comparison import extract
from rag.comparison.extract import SCHEMA, SYSTEM_PROMPT, PendingFile, _pages, _user_message, page_batches

_PAGE_MARKER = re.compile(r"^=== page (\d+) ===$", re.MULTILINE)
_UNSAFE = re.compile(r"[^A-Za-z0-9.]+")


class MissingReply(Exception):
    """No usable answer file for a batch (absent, not JSON, or without the lists the schema requires)."""


def batch_name(batch: list[tuple[int, str]]) -> str:
    return f"pages-{batch[0][0]:04d}-{batch[-1][0]:04d}"


def folder_name(file: PendingFile) -> str:
    """A short, filesystem-safe folder for one release note's tasks and answers. It ends with a short hash of the
    source, so names that only differ in punctuation, extension or after the cut still get their own folder."""
    readable = _UNSAFE.sub("-", f"{file.version}-{file.doc_type}-{Path(file.source).stem}").strip("-")[:71]
    return f"{readable}-{hashlib.sha256(file.source.encode('utf-8')).hexdigest()[:8]}"


def check_folder(folder: Path, file: PendingFile, documents_dir: Path) -> str | None:
    """Why `folder`'s answers can't be imported for `file` (None when they can): the folder must have been exported
    from this file, as it is now. Answers to an older copy of a release note would otherwise be stored under the new
    copy's hash, and the new text would never be prepared."""
    try:
        exported = json.loads((folder / "file.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return "No exported tasks for this file: run export first."
    if exported.get("source") != file.source:
        return f"The folder was exported from another file ({exported.get('source')}): export this one again."
    if exported.get("file_hash") != extract.file_metadata(file.path, documents_dir)["file_hash"]:
        return "The file has changed since it was exported: export it again and answer the new tasks."
    return None


def export_file(file: PendingFile, documents_dir: Path, out_dir: Path) -> list[Path]:
    """Write the prompt, the schema and this file's batch tasks under out_dir; returns the task files."""
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "SYSTEM_PROMPT.md").write_text(SYSTEM_PROMPT, encoding="utf-8")
    (out_dir / "schema.json").write_text(json.dumps(SCHEMA, indent=2), encoding="utf-8")
    folder = out_dir / folder_name(file)
    folder.mkdir(exist_ok=True)
    file_hash = extract.file_metadata(file.path, documents_dir)["file_hash"]
    (folder / "file.json").write_text(json.dumps({"source": file.source, "version": file.version,
                                                  "doc_type": file.doc_type, "file_hash": file_hash}, indent=2),
                                      encoding="utf-8")
    written = []
    for batch in page_batches(_pages(file.path, documents_dir)):
        task = folder / f"{batch_name(batch)}.txt"
        task.write_text(_user_message(file, batch), encoding="utf-8")
        written.append(task)
    return written


class ReplayExtractor:
    """An extract.Extractor that answers each batch from `<folder>/<batch>.json` (no API call, no token use)."""

    def __init__(self, folder: Path):
        self.folder = folder

    def extract(self, system: str, user: str, schema: dict) -> JsonReply:
        numbers = [int(n) for n in _PAGE_MARKER.findall(user)]
        if not numbers:
            raise MissingReply("the batch has no page markers")
        answer = self.folder / f"pages-{numbers[0]:04d}-{numbers[-1]:04d}.json"
        try:
            data = json.loads(answer.read_text(encoding="utf-8"))
        except (OSError, ValueError) as error:
            raise MissingReply(f"no usable answer: {answer.name}") from error
        # The API enforces the schema; here a wrong shape would import as "0 changes" and mark the note prepared.
        if not isinstance(data, dict) or any(not isinstance(data.get(key), list)
                                             for key in schema.get("required", ())):
            raise MissingReply(f"not the JSON object the schema describes: {answer.name}")
        return JsonReply(data=data, input_tokens=0, output_tokens=0)
