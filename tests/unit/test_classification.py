import pytest

from rag.dms.classification import find_mismatches
from rag.dms.tags import TagCategory, TagValue

LISTS = {
    "product": [("content-management", "Content Management"), ("documentum", "Documentum")],
    "version": [("16.2", "16.2"), ("22.4", "22.4"), ("24.4", "24.4"), ("26.4", "26.4")],
    "doc_type": [("release-notes", "Release notes"), ("cs-release-notes", "Content Server release notes"),
                 ("installation-guide", "Installation guide"), ("admin-guide", "Administration guide")],
}
CATEGORIES = [TagCategory(key, key, True, False, [TagValue(i, key, code, label, True, i)
                                                  for i, (code, label) in enumerate(values)])
              for key, values in LISTS.items()]
CHOSEN = {"product": "content-management", "version": "24.4", "doc_type": "admin-guide"}


def check(filename, *pages, **chosen):
    return {m.field: m.suggested for m in find_mismatches(filename, pages, {**CHOSEN, **chosen}, CATEGORIES)}


@pytest.mark.parametrize("filename, chosen", [
    ("Content Server 24.4 - System Administration Guide.pdf", {}),
    ("Content_Server_24.4.1_Installation_and_Administration_Guide.pdf", {}),  # a patch, and two types at once
    ("Content Server Release Notes 16.2.pdf", {"version": "16.2", "doc_type": "cs-release-notes"}),
    ("scan001.pdf", {}),  # says nothing
])
def test_no_warning_when_the_name_fits_or_says_nothing(filename, chosen):
    assert check(filename, **chosen) == {}


def test_the_file_name_can_disagree_with_every_choice():
    assert check("Documentum 26.4 - Installation Guide.pdf") == {
        "product": "documentum", "version": "26.4", "doc_type": "installation-guide"}


def test_the_text_is_used_when_the_name_says_nothing():
    imprint = "This documentation has been created for OpenText Documentum CE 22.4."
    assert check("scan001.pdf", "", "Installation Guide\nDocumentum", imprint) == {
        "product": "documentum", "version": "22.4", "doc_type": "installation-guide"}


def test_section_numbers_in_the_text_are_not_versions():
    assert check("scan001.pdf", "Contents\n12.4 Workflows\n13.1 Searching") == {}


def test_an_unlisted_version_is_a_warning_without_a_suggestion():
    [mismatch] = find_mismatches("xPlore 22.1.pdf", [], CHOSEN, CATEGORIES)
    assert mismatch.message == "Version: you chose 24.4, but the file name says 22.1."
    assert mismatch.suggested is None
