import pytest
from langchain_core.language_models.fake_chat_models import FakeListChatModel

from rag.comparison.answer import (NOTHING_PREPARED, PLATFORM_CAVEAT, Coverage, coverage_line, item_documents,
                                   write_answer)
from rag.comparison.merge import Item, PlatformDiff
from rag.comparison.model import ChangeRow
from rag.comparison.question import ComparisonQuery


def row(kind, version, subject, area="Other", deprecated_in=None, removed_in=None, page=3, quote="q"):
    return ChangeRow(f"content-management/{version}/release-notes/notes.pdf", "content-management", version, kind,
                     "C", area, subject, f"{subject} summary.", page, quote, deprecated_in, removed_in)


def item(status, version, subject, area="Other", will_be=None, **kwargs):
    kind = {"removed": "discontinued"}.get(status, status)
    r = row(kind, version, subject, area, **kwargs)
    return Item(status, area, subject, r.summary, [version], will_be, [r])


ITEMS = [
    # found in the 23.4 note, which says it was removed in 22.4
    item("removed", "23.4", "Tempo Box integration", removed_in="22.4", quote="Tempo Box ended with 22.4"),
    item("deprecated", "24.2", "Classic View", deprecated_in="24.1", removed_in="25.2", will_be="25.2"),
    item("new", "21.4", "Navigation menu", area="Smart View & user interface", page=7),
    item("changed", "24.4", "Search filters", area="Search"),
]
PLATFORMS = PlatformDiff(dropped={"database": ["SQL Server 2016"]}, added={"database": ["SQL Server 2022"]},
                         low_available=True, high_available=True, as_of_note=None)
COVERAGE = Coverage(versions=["20.2", "21.4", "22.4", "23.4", "24.4"], prepared=["21.4", "22.4", "23.4", "24.4"],
                    missing_notes=[], not_prepared=["20.2"], pending=[])
QUERY = ComparisonQuery(low="16.2", high="24.4", topic="", only=None)


class RecordingModel(FakeListChatModel):
    """Replies like FakeListChatModel and keeps the prompts it was given."""

    prompts: list = []

    def _call(self, messages, stop=None, run_manager=None, **kwargs):
        self.prompts.append("\n".join(str(m.content) for m in messages))
        return super()._call(messages, stop=stop, run_manager=run_manager, **kwargs)


class RaisingModel(FakeListChatModel):
    def _call(self, *args, **kwargs):
        raise AssertionError("the model should not be called")


def test_coverage_line_lists_missing_and_unprepared():
    c = Coverage(versions=[f"v{n}" for n in range(22)], prepared=[], missing_notes=["26.3"], not_prepared=["20.3"],
                 pending=["24.4"])
    assert coverage_line(c, "16.2", "24.4") == ("Covers 22 releases after 16.2 up to 24.4; no release notes: 26.3; "
                                                "not prepared yet: 20.3; re-extraction pending: 24.4")
    one = Coverage(versions=["24.4"], prepared=["24.4"], missing_notes=[], not_prepared=[], pending=[])
    assert coverage_line(one, "24.3", "24.4") == "Covers 1 release after 24.3 up to 24.4"


def test_nothing_prepared_gives_fixed_reply_without_model():
    nothing = Coverage(versions=["24.4"], prepared=[], missing_notes=[], not_prepared=["24.4"], pending=[])
    result = write_answer(QUERY, [], PLATFORMS, nothing, RaisingModel(responses=["x"]))
    assert result.text == NOTHING_PREPARED.format(product="")
    assert result.sources == [] and result.retrieved == []
    assert result.model_used is False


def test_moved_or_dropped_removal_dates_are_said_plainly():
    moved = item("deprecated", "25.1", "Partner Database", deprecated_in="24.1", removed_in="26.1", will_be="26.1")
    moved.earlier_removal_dates = ["25.2"]
    dropped = item("deprecated", "26.2", "Project and Community", deprecated_in="24.2")
    dropped.earlier_removal_dates = ["25.4", "26.1"]
    plain = write_answer(QUERY, [moved, dropped], PLATFORMS, COVERAGE, None).text
    assert "(24.1, will be removed in 26.1; earlier notes said 25.2) [1]" in plain
    assert "(24.2, removal date no longer stated; earlier notes said 25.4, 26.1) [2]" in plain
    model = RecordingModel(responses=["Partner Database is going [1]."])
    write_answer(QUERY, [moved, dropped], PLATFORMS, COVERAGE, model)
    assert "will be removed in 26.1 (earlier notes said 25.2)" in model.prompts[0]
    assert "removal date no longer stated (earlier notes said 25.4, 26.1)" in model.prompts[0]


def test_a_citation_only_reply_falls_back_to_the_list_not_written_by_the_model():
    result = write_answer(QUERY, ITEMS, PLATFORMS, COVERAGE, FakeListChatModel(responses=["[1] [2]"]))
    assert "- Tempo Box integration: Tempo Box integration summary. (22.4) [1]" in result.text
    assert result.model_used is False


def test_item_documents_take_the_first_citation():
    docs = item_documents(ITEMS[:1])
    assert docs[0].page_content == "Tempo Box ended with 22.4"
    assert docs[0].metadata == {"source": "content-management/23.4/release-notes/notes.pdf",
                                "product": "content-management", "version": "23.4", "doc_type": "release-notes",
                                "page": 3}


def test_plain_rendering_without_model_cites_every_item():
    result = write_answer(QUERY, ITEMS, PLATFORMS, COVERAGE, None)
    text = result.text
    assert text.startswith(coverage_line(COVERAGE, "16.2", "24.4"))
    headings = [line for line in text.splitlines() if line.startswith("## ")]
    assert headings == ["## Removed", "## Deprecated", "## Platform support",
                        "## New and changed: Smart View & user interface", "## New and changed: Search"]
    assert "- Tempo Box integration: Tempo Box integration summary. (22.4) [1]" in text  # removal version
    assert "- Classic View: Classic View summary. (24.1, will be removed in 25.2) [2]" in text
    assert "- Navigation menu: Navigation menu summary. (21.4) [3]" in text
    assert "- Search filters: Search filters summary. (24.4, changed) [4]" in text
    assert PLATFORM_CAVEAT in text
    assert "SQL Server 2016" in text and "SQL Server 2022" in text
    assert [d.metadata["version"] for d in result.sources] == ["23.4", "24.2", "21.4", "24.4"]
    assert result.retrieved == result.sources
    assert result.model_used is False  # listed, not written by a model


def test_plain_rendering_only_removed_keeps_removal_sections():
    query = ComparisonQuery(low="16.2", high="24.4", topic="", only="removed")
    result = write_answer(query, ITEMS, PLATFORMS, COVERAGE, None)
    headings = [line for line in result.text.splitlines() if line.startswith("## ")]
    assert headings == ["## Removed", "## Deprecated", "## Platform support"]
    assert "SQL Server 2022" not in result.text  # only what is no longer supported
    assert len(result.sources) == 2


def test_plain_rendering_says_when_a_platform_list_is_missing():
    missing = PlatformDiff(dropped={}, added={"database": ["SQL Server 2022"], "browser": ["Edge"]},
                           low_available=False, high_available=True, as_of_note=None)
    text = write_answer(QUERY, ITEMS, missing, COVERAGE, None).text
    assert "No platform list for 16.2 is available" in text
    assert "SQL Server 2022" in text and "Edge" not in text  # only the categories an upgrade depends on most


def test_model_answer_sources_are_cited_items_renumbered():
    many = ITEMS + [item("new", "22.4", "Extra", area="Search")]
    model = FakeListChatModel(responses=["Removed: X [5]. New: Y [2]."])
    result = write_answer(QUERY, many, PLATFORMS, COVERAGE, model)
    assert result.text == coverage_line(COVERAGE, "16.2", "24.4") + "\n\nRemoved: X [1]. New: Y [2]."
    # items go to the model in section order: removed, deprecated, then new and changed by area, version order
    # within an area, so [5] is "Search filters" (24.4), after "Extra" (22.4)
    assert [d.metadata["version"] for d in result.sources] == ["24.4", "24.2"]
    assert len(result.retrieved) == 5
    assert result.model_used is True


def test_prompt_contains_items_coverage_and_only_filter():
    model = RecordingModel(responses=["Removed: Tempo Box [1]."], prompts=[])
    query = ComparisonQuery(low="16.2", high="24.4", topic="Smart View", only="removed")
    result = write_answer(query, ITEMS, PLATFORMS, COVERAGE, model)
    prompt = model.prompts[0]
    assert coverage_line(COVERAGE, "16.2", "24.4") in prompt
    assert "[1]" in prompt and "Tempo Box integration" in prompt and "removed in 22.4" in prompt
    assert "Classic View" in prompt and "will be removed in 25.2" in prompt
    assert "Navigation menu" not in prompt  # only removals were asked for
    assert "only" in prompt.lower() and "removal" in prompt.lower()
    assert "Smart View" in prompt  # the topic
    assert PLATFORM_CAVEAT in prompt
    assert "Smart View changes between 16.2 and 24.4" in prompt  # the follow-up hint
    assert len(result.retrieved) == 2


def test_no_items_lists_platforms_without_calling_the_model():
    from rag.comparison.answer import NO_CHANGES

    result = write_answer(QUERY, [], PLATFORMS, COVERAGE, RaisingModel(responses=["x"]))
    assert NO_CHANGES in result.text and "## Platform support" in result.text
    assert result.sources == []


def test_deprecation_before_the_range_keeps_its_version():
    # a 23.4 note says "deprecated in 16.0, removed in 26.1": in 16.2 -> 24.4 it is a warning, deprecated in 16.0
    old = item("deprecated", "23.4", "Old API", deprecated_in="16.0", removed_in="26.1", will_be="26.1")
    plain = write_answer(QUERY, [old], PLATFORMS, COVERAGE, None).text
    assert "- Old API: Old API summary. (16.0, before this range, will be removed in 26.1) [1]" in plain
    model = RecordingModel(responses=["Old API [1]."], prompts=[])
    write_answer(QUERY, [old], PLATFORMS, COVERAGE, model)
    assert "[1] Old API (deprecated in 16.0 (before this range); will be removed in 26.1)" in model.prompts[0]


def test_no_release_notes_in_range_gives_its_own_reply():
    from rag.comparison.answer import NO_NOTES_IN_RANGE

    expected = NO_NOTES_IN_RANGE.format(product="", low="16.2", high="24.4")
    none = Coverage(versions=["20.2", "24.4"], prepared=[], missing_notes=["20.2", "24.4"], not_prepared=[],
                    pending=[])
    empty = Coverage(versions=[], prepared=[], missing_notes=[], not_prepared=[], pending=[])
    for coverage in (none, empty):
        result = write_answer(QUERY, [], PLATFORMS, coverage, RaisingModel(responses=["x"]))
        assert result.text == expected and result.sources == []
    assert expected == "There are no release notes in the library for the releases after 16.2 up to 24.4."


def test_prompt_asks_to_keep_the_whole_platform_notice():
    missing = PlatformDiff(dropped={}, added={"database": ["SQL Server 2022"]}, low_available=False,
                           high_available=True, as_of_note="16.2 platform list as of the last update (16.7)")
    model = RecordingModel(responses=["Fine [1]."], prompts=[])
    write_answer(QUERY, ITEMS, missing, COVERAGE, model)
    notice = (PLATFORM_CAVEAT + " 16.2 platform list as of the last update (16.7).\n"
              "No platform list for 16.2 is available, so what is no longer supported can't be listed.")
    assert "include these lines as written:\n" + notice + "\n" in model.prompts[0]


def test_follow_up_hint_names_the_first_area_with_new_items():
    model = RecordingModel(responses=["Fine [1]."], prompts=[])
    write_answer(QUERY, [ITEMS[3]], PLATFORMS, COVERAGE, model)
    assert "Ask e.g. 'Search changes between 16.2 and 24.4'" in model.prompts[0]


def test_prompt_names_the_only_markdown_the_answer_view_shows():
    model = RecordingModel(responses=["Fine [1]."], prompts=[])
    write_answer(QUERY, ITEMS, PLATFORMS, COVERAGE, model)
    prompt = model.prompts[0]
    assert "Use only `## ` headings and `- ` bullet lines" in prompt
    assert "no bold, italics, tables, numbered or nested lists, and no other heading levels" in prompt
    assert "Write Markdown sections" not in prompt


WIDE = ITEMS + [item("new", "22.4", "Faceted browsing", area="Search"),
                item("changed", "23.1", "Teams tab", area="Microsoft 365 / Office / Teams / Outlook")]


def test_a_wide_range_sends_new_and_changed_items_by_name_only(monkeypatch):
    from rag.comparison import answer

    monkeypatch.setattr(answer, "COMPACT_ABOVE", 3)
    model = RecordingModel(responses=["Fine [1]."], prompts=[])
    write_answer(QUERY, WIDE, PLATFORMS, COVERAGE, model)
    prompt = model.prompts[0]
    # removals and deprecations keep their summaries: an upgrade depends on them
    assert "[1] Tempo Box integration (removed in 22.4): Tempo Box integration summary." in prompt
    assert "Classic View summary." in prompt
    # new and changed items go by name and version only
    assert "Navigation menu (new in 21.4)" in prompt and "Navigation menu summary." not in prompt
    assert "Teams tab (changed in 23.1)" in prompt and "Teams tab summary." not in prompt
    assert "by name only" in prompt


def test_a_narrow_range_keeps_every_summary(monkeypatch):
    from rag.comparison import answer

    monkeypatch.setattr(answer, "COMPACT_ABOVE", len(WIDE))
    model = RecordingModel(responses=["Fine [1]."], prompts=[])
    write_answer(QUERY, WIDE, PLATFORMS, COVERAGE, model)
    assert "Navigation menu summary." in model.prompts[0] and "by name only" not in model.prompts[0]


def test_a_wide_range_keeps_full_detail_for_the_area_the_question_names(monkeypatch):
    from rag.comparison import answer

    monkeypatch.setattr(answer, "COMPACT_ABOVE", 3)
    model = RecordingModel(responses=["Fine [1]."], prompts=[])
    query = ComparisonQuery(low="16.2", high="24.4", topic="Search changes", only=None)
    write_answer(query, WIDE, PLATFORMS, COVERAGE, model)
    prompt = model.prompts[0]
    assert "Search filters summary." in prompt and "Faceted browsing summary." in prompt  # the Search area
    assert "Navigation menu summary." not in prompt  # other areas stay short
    teams = ComparisonQuery(low="16.2", high="24.4", topic="Teams", only=None)
    write_answer(teams, WIDE, PLATFORMS, COVERAGE, model)
    assert "Teams tab summary." in model.prompts[1] and "Search filters summary." not in model.prompts[1]


class CutOffModel(FakeListChatModel):
    reason: str = "max_tokens"

    def _call(self, *args, **kwargs):
        from rag.claude import ClaudeIncomplete

        raise ClaudeIncomplete("cut off", self.reason, 1000, 16000)


def test_an_answer_cut_off_by_the_model_falls_back_to_the_plain_list():
    result = write_answer(QUERY, ITEMS, PLATFORMS, COVERAGE, CutOffModel(responses=["x"]))
    assert "- Tempo Box integration: Tempo Box integration summary. (22.4) [1]" in result.text
    assert result.model_used is False and len(result.sources) == len(ITEMS)


def test_a_declined_answer_still_raises():
    import pytest

    from rag.claude import ClaudeIncomplete

    with pytest.raises(ClaudeIncomplete):
        write_answer(QUERY, ITEMS, PLATFORMS, COVERAGE, CutOffModel(responses=["x"], reason="refusal"))


@pytest.mark.parametrize("topic", ["What changed in Content Server", "Content Management", "the rest of the changes",
                                   "changes in the folder view", "Records Center"])
def test_product_and_common_words_name_no_area(topic):
    from rag.comparison.answer import topic_areas

    assert "Content Aviator & AI" not in topic_areas(topic)
    assert "REST API & development" not in topic_areas(topic)
    assert "Smart View & user interface" not in topic_areas(topic)
    assert "Archive Center & storage" not in topic_areas(topic)


def test_area_names_still_select_their_area():
    from rag.comparison.answer import topic_areas

    assert topic_areas("Smart View changes") == {"Smart View & user interface"}
    assert topic_areas("Aviator") == {"Content Aviator & AI"}
    assert topic_areas("REST API changes") == {"REST API & development"}
    assert topic_areas("Archive Center") == {"Archive Center & storage"}


def test_the_product_is_named_in_the_answer_and_the_prompt():
    model = RecordingModel(responses=["Removed: X [1]."], prompts=[])
    text = write_answer(QUERY, ITEMS, PLATFORMS, COVERAGE, model, product="Documentum").text
    assert text.startswith("Product: Documentum. Covers ")
    assert "Product: Documentum\nReleases compared:" in model.prompts[0]


def test_a_product_that_cannot_be_prepared_gets_no_advice_to_prepare():
    from rag.comparison.answer import NOT_AVAILABLE

    waiting = Coverage(["24.4"], [], [], ["24.4"], [])
    text = write_answer(QUERY, [], PLATFORMS, waiting, None, product="Documentum", can_prepare=False).text
    assert text == NOT_AVAILABLE.format(product="Documentum ")
    assert "administrator" not in text
