import pytest
from langchain_core.documents import Document

from rag.ingestion.chunking import find_headings, is_heading, section_at, split_documents

META = {"source": "documentum/16.2/release-notes/notes.pdf", "version": "16.2", "page": 4}


def paragraphs(count: int) -> str:
    return "\n\n".join(f"Paragraph {i}: " + "feature details " * 8 for i in range(count))


def test_short_text_stays_one_chunk():
    chunks = split_documents([Document(page_content="Webtop is deprecated.", metadata=META)], 1000, 150)
    assert len(chunks) == 1
    assert chunks[0].page_content == "Webtop is deprecated."
    assert chunks[0].metadata == {**META, "chunk": 0}


def test_long_text_is_split_within_size_and_keeps_metadata():
    chunks = split_documents([Document(page_content=paragraphs(20), metadata=META)], 300, 50)
    assert len(chunks) > 1
    assert all(len(c.page_content) <= 300 for c in chunks)
    assert [c.metadata["chunk"] for c in chunks] == list(range(len(chunks)))
    assert all(c.metadata["source"] == META["source"] and c.metadata["page"] == 4 for c in chunks)


def test_splits_on_paragraph_boundaries_when_possible():
    chunks = split_documents([Document(page_content=paragraphs(6), metadata=META)], 300, 0)
    assert all(c.page_content.startswith("Paragraph") for c in chunks)


def test_overlap_repeats_text_between_neighbouring_chunks():
    text = " ".join(f"word{i}" for i in range(400))
    chunks = split_documents([Document(page_content=text, metadata=META)], 200, 60)
    first_tail = chunks[0].page_content.split()[-3:]
    assert " ".join(first_tail) in chunks[1].page_content


def test_chunk_numbers_run_through_a_file_and_restart_per_file():
    docs = [
        Document(page_content=paragraphs(10), metadata={**META, "page": 1}),
        Document(page_content=paragraphs(10), metadata={**META, "page": 2}),
        Document(page_content=paragraphs(10), metadata={**META, "source": "other.pdf", "page": 1}),
    ]
    chunks = split_documents(docs, 300, 50)
    first_file = [c.metadata["chunk"] for c in chunks if c.metadata["source"] == META["source"]]
    assert first_file == list(range(len(first_file)))
    assert [c.metadata["chunk"] for c in chunks if c.metadata["source"] == "other.pdf"][0] == 0


def test_does_not_modify_input_metadata():
    doc = Document(page_content=paragraphs(10), metadata=dict(META))
    split_documents([doc], 300, 50)
    assert doc.metadata == META


def test_no_documents_gives_no_chunks():
    assert split_documents([], 1000, 150) == []


# Pages of one file are chunked as one text, and chunks carry their section. The fixtures are the page breaks
# from the live test on OpenText Documentum 23.4 release notes, where the answer sat on the page after its heading.

SERVER_PAGE_2 = """1 Introduction
These Release Notes provide an overview of Documentum Server 23.4.
2 About Documentum Server 23.4
This section provides an overview of Documentum Server 23.4.
Documentum Foundation Services (DFS) is no longer installed with Documentum Server.
2.1 New features
Documentum Server 23.4 includes the following new features."""
SERVER_PAGE_3 = """2.1.1 Multiple/Add-on repository provisioning
Documentum customers can add-on repositories to their cloud deployments.
2.1.2 Oracle Linux/Alpine Linux containers
Documentum Platform containers now ship with Linux Slim as the base operating system."""
THUMBNAIL_PAGE_7 = """7 Fixed issues
There are no fixed issues in this release.
8 Known issues
The following known issues exist in this release."""
THUMBNAIL_PAGE_8 = """Issue number Issue description
TSERVER-471 Thumbnail server installation is only supported on primary Documentum Server.
TSERVER-289 Thumbnail Server does not support failover scenario in a clustered Documentum Server setup."""


def pages(*texts: str, first: int = 2) -> list[Document]:
    return [Document(page_content=text, metadata={**META, "page": number}) for number, text in enumerate(texts, first)]


def test_a_heading_at_the_bottom_of_a_page_stays_with_the_list_on_the_next():
    chunks = split_documents(pages(SERVER_PAGE_2, SERVER_PAGE_3), 1000, 150)
    with_heading = [c for c in chunks if "includes the following new features" in c.page_content]
    assert any("2.1.1 Multiple/Add-on repository provisioning" in c.page_content for c in with_heading)


def test_a_chunk_starting_on_the_next_page_names_its_section():
    chunks = split_documents(pages(SERVER_PAGE_2, SERVER_PAGE_3), 200, 0)
    first_on_page_3 = next(c for c in chunks if "2.1.1 Multiple/Add-on" in c.page_content)
    assert first_on_page_3.metadata["page"] == 3
    assert first_on_page_3.page_content.startswith("Section: 2 About Documentum Server 23.4 > 2.1 New features\n")


def test_a_table_after_a_page_break_names_its_section():
    # "What are the known issues?" never retrieved page 8: nothing on it said "known issues"
    chunks = split_documents(pages(THUMBNAIL_PAGE_7, THUMBNAIL_PAGE_8, first=7), 200, 0)
    table = next(c for c in chunks if "TSERVER-289" in c.page_content)
    assert table.page_content.startswith("Section: 8 Known issues\n")
    assert table.metadata["page"] == 8


def test_page_is_where_the_chunk_starts():
    chunks = split_documents(pages("alpha " * 100, "beta " * 100, first=1), 200, 0)
    assert {c.metadata["page"] for c in chunks} == {1, 2}
    for chunk in chunks:
        assert chunk.page_content.startswith({1: "alpha", 2: "beta"}[chunk.metadata["page"]])


def test_text_without_numbered_headings_gets_no_prefix():
    chunks = split_documents([Document(page_content=paragraphs(10), metadata=META)], 300, 50)
    assert not any(c.page_content.startswith("Section:") for c in chunks)


def test_a_chunk_starting_with_its_heading_lists_only_the_parents():
    text = "2 About X\nIntro.\n2.1 New features\n" + "Feature detail. " * 20
    headings = find_headings([text])
    assert section_at(headings, text.index("2.1 New features")) == "2 About X"
    assert section_at(headings, text.index("Feature detail.")) == "2 About X > 2.1 New features"
    assert section_at(headings, 0) == ""


def test_a_heading_replaces_its_level_and_below():
    text = "1 Intro\n1.1 History\n1.1.1 Details\n2 About\n2.1 New features\nBody"
    headings = find_headings([text])
    assert section_at(headings, text.index("Body")) == "2 About > 2.1 New features"


# Shaped like the OpenText Content Management 24.4 guides (pilot of 2026-11-30), wording invented: a table-of-contents
# page, mostly entries with dot leaders plus a wrapped entry, its title and the page footer; and a chapter that
# starts with "Chapter N" on one line and its title on the next.
GUIDE_TOC_PAGE = """Table of Contents
1 Administering Widgets .........................................................  5
1.1 Configure Widget Settings .........................................................  6
1.2 Administering the Widget Scheduler .......................................  11
1.5 Administering Access to the Widget Scheduler and the Widget Store .. 15
1.8 Enable messages that report the results of scheduled widget
updates ............................................................................................  14
DOC-CODE-01 Example Product iii"""
GUIDE_CHAPTER_1 = """Chapter 1
Administering Widgets
This chapter explains the settings that control how widgets behave."""
GUIDE_CHAPTER_2 = """Chapter 2
Installation Requirements
Before you start, prepare the items in this chapter.
A Cloud Platform Account
Sign in to the cloud platform you deploy to."""


def test_table_of_contents_pages_are_not_chunked():
    # Their entries name every topic of the guide, so they matched questions in place of the real passages.
    chunks = split_documents(pages(GUIDE_TOC_PAGE, GUIDE_CHAPTER_1, first=3), 1000, 0)
    assert len(chunks) == 1
    assert "......" not in chunks[0].page_content
    assert chunks[0].metadata["page"] == 4
    assert chunks[0].metadata["chunk"] == 0


def test_a_page_with_a_few_dot_leaders_among_body_text_is_kept():
    body = "\n".join(f"Step {i}: enter the value in the field." for i in range(8))
    form = "Name ..........\nDate ..........\nSignature ..........\n" + body
    chunks = split_documents(pages(form), 1000, 0)
    assert len(chunks) == 1 and "Signature" in chunks[0].page_content


def test_a_file_of_only_table_of_contents_gives_no_chunks():
    assert split_documents(pages(GUIDE_TOC_PAGE), 1000, 0) == []


def test_a_chapter_heading_on_two_lines_names_its_section():
    # The Cloud Deployment Guide's requirements were labelled "Section: 1.1 About this guide".
    headings = find_headings(["1.1 About this guide\nThis guide describes the deployment.", GUIDE_CHAPTER_2])
    text = "1.1 About this guide\nThis guide describes the deployment.\n" + GUIDE_CHAPTER_2
    assert section_at(headings, text.index("Sign in to the cloud")) == "2 Installation Requirements"


def test_the_first_chapter_heading_starts_the_numbering():
    headings = find_headings([GUIDE_CHAPTER_1])
    assert [(numbers, line) for _, numbers, line in headings] == [((1,), "1 Administering Widgets")]
    assert section_at(headings, GUIDE_CHAPTER_1.index("This chapter explains")) == "1 Administering Widgets"


def test_a_chapter_heading_keeps_its_sections_under_it():
    text = GUIDE_CHAPTER_2 + "\n2.1 Microsoft Azure Installation Requirements\nAn Azure account."
    headings = find_headings([text])
    assert section_at(headings, text.index("An Azure account")) == (
        "2 Installation Requirements > 2.1 Microsoft Azure Installation Requirements")


def test_a_repeated_chapter_line_is_not_a_new_heading():
    # A running header repeats "Chapter 2" on the chapter's later pages; it must not restart the section.
    text = GUIDE_CHAPTER_2 + "\n2.1 Azure\nBody.\nChapter 2\nInstallation Requirements\nMore body."
    headings = find_headings([text])
    assert section_at(headings, text.index("More body")) == "2 Installation Requirements > 2.1 Azure"


@pytest.mark.parametrize("lines", [
    "Chapter 2\nthe following steps.",   # the title must look like one
    "Chapter 2",                          # nothing after it
    "See Chapter 2\nInstallation Requirements",
])
def test_lines_that_are_not_chapter_headings(lines):
    assert find_headings([lines]) == []


def test_table_of_contents_pages_have_no_headings():
    toc = ("Table of Contents\n1 Overview ....................  9\n2 Upgrade overview ............  11\n"
           "2.1 Upgrade and migration ..........  11\n3.5.4 Upgrade matrices for Documentum Server ... 27")
    body = "2.1 Upgrade and migration\nThis guide covers upgrade."
    headings = find_headings([toc, body])
    assert [line for _, _, line in headings] == ["2.1 Upgrade and migration"]
    assert headings[0][0] == len(toc) + 1  # offsets are in the pages joined by line breaks


@pytest.mark.parametrize("line", [
    "2.1 New features",
    "8.3 Known issues specific to Docker and Kubernetes",
    "2.1.1 Multiple/Add-on repository provisioning",
    "2.1.7 Improvements and new certifications in CE 23.4",
    "4.6.6 Removing log4j 1.x files",
])
def test_numbered_headings(line):
    assert is_heading(line, None)  # the line's form only; the numbering rules are tested below


@pytest.mark.parametrize("line", [
    "7.0 N Y Y Y Y Y Y",  # a version matrix row
    "6.7 SP2 Y Y Y Y",
    "0 None User has no special",  # a table row
    "1. Documentum Server",  # a numbered list item
    "2.1 New features ................ 7",  # a table-of-contents entry
    "3 servers are needed for this.",  # a sentence
    "2.1 The following features have been discontinued in this release:",
    "Documentum Server 23.4 Release Notes 3",
])
def test_lines_that_are_not_headings(line):
    assert is_heading(line, (2, 1)) is None


def test_a_single_number_heading_must_continue_the_numbering():
    assert is_heading("1 Introduction", None) == (1,)
    assert is_heading("7 Fixed issues", None) == (7,)  # the first heading may have any number
    assert is_heading("3 Downloads", (2, 2, 2)) == (3,)
    assert is_heading("8 Sysadmin User has System", (6, 7, 1)) is None  # a table row in the Fundamentals Guide
    assert is_heading("16 Superuser User has Superuser", (6, 7, 1)) is None
    assert is_heading("2 Browse The user can look at property", (6, 7, 1)) is None


def test_a_multi_level_heading_may_not_jump_far_ahead():
    assert is_heading("24.4 Windows Desktop", None) == (24, 4)  # the first heading may have any number
    assert is_heading("3.2 Licensed functionality", (3, 1)) == (3, 2)
    assert is_heading("2.5 Discontinued Features", (2, 4, 9, 4)) == (2, 5)
    # Content Server administration guides: chapters without numbered sections leave real gaps of 2 and 3
    assert is_heading("27.1 Administer Usage Privileges", (25, 1)) == (27, 1)
    assert is_heading("30.1 Installing a Content Server Module on the", (27, 3, 1)) == (30, 1)
    # rows of a component table in the OpenText Content Management 24.4 release notes (component, version, ...)
    assert is_heading("24.4 Windows Desktop", (3, 1)) is None
    assert is_heading("24.4 Web Service Interface", (3, 1)) is None
    assert is_heading("16.6.13 Content Suite Viewer", (2, 5)) is None
    # a revision-history table row (the section a revision changed) right after "1.1 Release Notes revision history"
    assert is_heading("6.6 SAP Business Suite", (1, 1)) is None
    assert is_heading("2.4 New features", (24, 4)) == (2, 4)  # a wrongly accepted first heading doesn't stick
