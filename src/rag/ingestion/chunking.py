"""Split document text into chunks for embedding.

All pages of one file are cut as one continuous text, so a chunk can run across a page break: a section heading
and its intro sentence at the bottom of one page stay together with the list or table that starts the next.
Each chunk keeps the metadata (including `page`) of the page it starts on.

Each chunk also starts with the numbered section headings it falls under, e.g.
"Section: 2 About Documentum Server 23.4 > 2.1 New features", so a chunk from the middle of a section (say,
the top of the next page) still says what the section is about, both to the embedding and to the model.

With `context` (setting CHUNK_CONTEXT) a chunk first names its document, e.g.
"Document: Documentum Content Management 26.4 - Server DQL Reference Guide | Product: documentum | Version: 26.4 |
Type: developer-guide", so a passage says which product and version it describes even when its own text doesn't
(the guides of different products and versions use much the same words).
"""

import re
from bisect import bisect_right
from itertools import groupby

from langchain_core.documents import Document
from langchain_text_splitters import RecursiveCharacterTextSplitter

# A numbered heading on a line of its own: "2.1 New features", "8 Known issues", "2.1.1 Multiple/Add-on ...".
# Deliberately strict, so ordinary lines aren't taken for headings (see is_heading()): at most six levels of one-
# or two-digit numbers, then a title that starts with a capital letter and is at most 120 characters. "1. Install"
# (a numbered list item) doesn't match.
HEADING = re.compile(r"(\d{1,2}(?:\.\d{1,2}){0,5})[ \t]+([A-Z][^\n]{0,119})")
# Table-of-contents entries ("2.1 New features ........ 7"). A page with TOC_LINES of them has no headings (some
# entries there are cut short or wrapped and have no dots); if they are also at least half its lines, the page is a
# table of contents and isn't chunked at all: a guide's contents pages name every topic it covers, so they matched
# questions in place of the passages that answer them (the Smart View User Guide has 20 such pages).
DOT_LEADER = re.compile(r"\.{4,}|(?:\. ){3,}")
TOC_LINES = 3
# A chapter of the OpenText guides starts with "Chapter 2" on a line of its own and its title on the next.
CHAPTER = re.compile(r"Chapter[ \t]+(\d{1,2})")
# How many chapters a multi-level heading may jump ahead of the previous heading (see is_heading()). In the 107
# OpenText Content Server PDFs (release notes 16.0–26.4, installation/upgrade/administration guides), real headings
# jump up to 3 (a guide's chapters without numbered sections, whose own "N Title" headings aren't recognised);
# every jump of 4 or more was a version table or revision-history row in the release notes.
MAX_CHAPTER_JUMP = 3
SECTION_PREFIX = "Section: "
DOCUMENT_PREFIX = "Document: "


def split_documents(docs: list[Document], chunk_size: int, chunk_overlap: int,
                    context: bool = False) -> list[Document]:
    """Split each file's documents (its pages, in order) into chunks numbered from 0 within that file.

    Consecutive documents with the same `source` are one file. Each chunk gets the metadata of the page it
    starts on plus its `chunk` number, and is prefixed with the section it belongs to when the file has numbered
    headings, and with `context` by the line naming its document (see the module docstring)."""
    splitter = RecursiveCharacterTextSplitter(chunk_size=chunk_size, chunk_overlap=chunk_overlap)
    chunks = []
    for _, pages in groupby(docs, key=lambda doc: doc.metadata.get("source")):
        chunks.extend(_split_file(list(pages), splitter, context))
    return chunks


def _split_file(pages: list[Document], splitter: RecursiveCharacterTextSplitter,
                context: bool = False) -> list[Document]:
    pages = [page for page in pages if not is_table_of_contents(page.page_content)]
    if not pages:
        return []
    # Pages are joined with a single line break, so a page break is no stronger a place to split than a line.
    page_starts, offset = [], 0
    for page in pages:
        page_starts.append(offset)
        offset += len(page.page_content) + 1
    text = "\n".join(page.page_content for page in pages)
    headings = find_headings([page.page_content for page in pages])
    header = f"{document_line(pages[0].metadata)}\n" if context else ""

    chunks, search_from = [], 0
    for number, piece in enumerate(splitter.split_text(text)):
        start = text.find(piece, search_from)
        if start < 0:  # not expected: the splitter's pieces are slices of the text
            start = search_from
        search_from = start + 1
        page = pages[bisect_right(page_starts, start) - 1]
        section = section_at(headings, start)
        content = header + (f"{SECTION_PREFIX}{section}\n{piece}" if section else piece)
        chunks.append(Document(page_content=content, metadata={**page.metadata, "chunk": number}))
    return chunks


def document_line(metadata: dict) -> str:
    """"Document: <file name without extension> | Product: .. | Version: .. | Type: ..", leaving out unknown parts."""
    source = str(metadata.get("source") or "")
    title = source.replace("\\", "/").rsplit("/", 1)[-1].rsplit(".", 1)[0]
    parts = [title] + [f"{label}: {metadata[key]}" for label, key in
                       (("Product", "product"), ("Version", "version"), ("Type", "doc_type")) if metadata.get(key)]
    return DOCUMENT_PREFIX + " | ".join(part for part in parts if part)


def is_table_of_contents(page: str) -> bool:
    """Whether the page is a table of contents: at least TOC_LINES of its lines, and at least half, are entries
    with dot leaders (the rest are wrapped entries, the title and the footer)."""
    lines = [line for line in page.splitlines() if line.strip()]
    entries = sum(bool(DOT_LEADER.search(line)) for line in lines)
    return entries >= TOC_LINES and entries * 2 >= len(lines)


def find_headings(pages: list[str]) -> list[tuple[int, tuple[int, ...], str]]:
    """(offset, number parts, heading line) for each numbered heading in the pages joined by line breaks.

    A "Chapter N" line followed by its title line counts as the heading "N Title" (see CHAPTER)."""
    headings: list[tuple[int, tuple[int, ...], str]] = []
    page_start = 0
    for page in pages:
        lines = list(re.finditer(r"[^\n]+", page))
        if sum(bool(DOT_LEADER.search(line.group())) for line in lines) < TOC_LINES:
            for index, line in enumerate(lines):
                text = line.group().strip()
                chapter = CHAPTER.fullmatch(text)
                if chapter and index + 1 < len(lines):
                    text = f"{chapter.group(1)} {lines[index + 1].group().strip()}"
                numbers = is_heading(text, headings[-1][1] if headings else None)
                if numbers:
                    indent = len(line.group()) - len(line.group().lstrip())
                    headings.append((page_start + line.start() + indent, numbers, " ".join(text.split())))
        page_start += len(page) + 1
    return headings


def is_heading(line: str, previous: tuple[int, ...] | None) -> tuple[int, ...] | None:
    """The heading's number parts if `line` is a numbered heading, given the previous heading's numbers.

    Besides matching HEADING, the title must contain a lowercase letter and not end like a sentence or a list
    item, and no number part may be 0: that rules out table rows such as "7.0 N Y Y Y" or "0 None". A
    single-number heading ("8 Known issues") after another heading must also continue the numbering: a table
    row such as "16 Superuser User has Superuser" within section 6.7.1 fits HEADING but not the sequence.
    A multi-level heading after another heading may not jump ahead more than MAX_CHAPTER_JUMP chapters: a
    component table's row such as "24.4 Windows Desktop" (a version number) within section 3.1 fits HEADING but
    would otherwise label the following chunks "Section: 24.4 ...", which then match questions about version 24.4;
    so would a revision-history row such as "6.6 SAP Business Suite" right after "1.1 Release Notes revision
    history". Going back to a lower chapter stays allowed, so a wrongly accepted first heading can't block the
    real ones after it. Rejecting a real heading costs little: the next accepted one replaces it.
    """
    match = HEADING.fullmatch(line)
    if (match is None or DOT_LEADER.search(line) or not re.search(r"[a-z]", match.group(2))
            or match.group(2).rstrip().endswith((".", ",", ";", ":"))):
        return None
    numbers = tuple(int(part) for part in match.group(1).split("."))
    if 0 in numbers:
        return None
    if len(numbers) == 1 and previous is not None and numbers[0] != previous[0] + 1:
        return None
    if len(numbers) > 1 and previous is not None and numbers[0] > previous[0] + MAX_CHAPTER_JUMP:
        return None
    return numbers


def section_at(headings: list[tuple[int, tuple[int, ...], str]], offset: int) -> str:
    """The headings in force at `offset`, outermost first, e.g. "2 About X > 2.1 New features".

    A heading replaces the ones at its own level and below; its parents (whose numbers start its own) stay.
    A heading starting exactly at `offset` isn't included: the chunk's text shows it already.
    """
    trail: list[tuple[tuple[int, ...], str]] = []
    for position, numbers, line in headings:
        if position >= offset:
            break
        trail = [(n, t) for n, t in trail if len(n) < len(numbers) and numbers[:len(n)] == n] + [(numbers, line)]
    return " > ".join(line for _, line in trail)
