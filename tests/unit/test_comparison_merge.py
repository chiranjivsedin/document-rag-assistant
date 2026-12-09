from rag.comparison.merge import platform_diff, select_items
from rag.comparison.model import ChangeRow, PlatformRow


def row(kind, version, subject="Tempo Box integration", area="Other", source=None, deprecated_in=None,
        removed_in=None, summary="s", page=1):
    return ChangeRow(source or f"p/{version}/release-notes/n.pdf", "content-management", version, kind, "C",
                     area, subject, summary, page, "q", deprecated_in, removed_in)


def test_repeated_notice_is_one_item_with_all_citations():
    rows = [row("discontinued", "22.4", removed_in="22.4"),
            row("discontinued", "23.4", subject="The Tempo Box Integration", removed_in="22.4")]
    items = select_items(rows, "16.2", "24.4")
    assert len(items) == 1
    assert items[0].status == "removed"
    assert len(items[0].citations) == 2
    assert items[0].versions == ["22.4", "23.4"]


def test_deprecated_then_removed_in_range_is_one_removed_item():
    rows = [row("deprecated", "21.4", deprecated_in="21.4", removed_in="23.4"),
            row("discontinued", "23.4", removed_in="23.4")]
    items = select_items(rows, "16.2", "24.4")
    assert [i.status for i in items] == ["removed"]
    assert len(items[0].citations) == 2


def test_deprecated_group_keeps_removal_version():
    rows = [row("deprecated", "21.4", deprecated_in="21.4"),
            row("deprecated", "24.2", deprecated_in="24.2", removed_in="25.2")]
    items = select_items(rows, "16.2", "24.4")
    assert items[0].status == "deprecated" and items[0].will_be_removed_in == "25.2"


def test_removal_date_comes_from_the_latest_notice():
    # Release notes move planned removal dates: the 24.4 note said 25.2, the 25.1 note says 26.1.
    rows = [row("deprecated", "24.4", subject="Partner Database", deprecated_in="24.1", removed_in="25.2"),
            row("deprecated", "25.1", subject="Partner Database", deprecated_in="24.1", removed_in="26.1")]
    [item] = select_items(rows, "16.2", "24.4")
    assert item.status == "deprecated"
    assert item.will_be_removed_in == "26.1"
    assert item.earlier_removal_dates == ["25.2"]


def test_removal_date_no_longer_stated_when_the_latest_notice_gives_none():
    rows = [row("deprecated", "24.4", subject="Partner Database", deprecated_in="24.1", removed_in="25.2"),
            row("deprecated", "25.1", subject="Partner Database", deprecated_in="24.1", removed_in="26.1"),
            row("deprecated", "26.2", subject="Partner Database", deprecated_in="24.1")]
    [item] = select_items(rows, "16.2", "24.4")
    assert item.will_be_removed_in is None
    assert item.earlier_removal_dates == ["25.2", "26.1"]


def test_latest_release_with_two_notices_uses_the_one_that_gives_a_date():
    # The platform note and the Content Server note of one release: one names the date, one doesn't.
    rows = [row("deprecated", "24.2", subject="Old API", deprecated_in="24.1", removed_in="25.2"),
            row("deprecated", "24.3", subject="Old API", deprecated_in="24.1", removed_in="26.1"),
            row("deprecated", "24.3", subject="Old API", deprecated_in="24.1", source="p/24.3/cs-release-notes/x.pdf")]
    [item] = select_items(rows, "16.2", "24.4")
    assert item.will_be_removed_in == "26.1"
    assert item.earlier_removal_dates == ["25.2"]


def test_same_feature_in_two_releases_stays_two_items():
    items = select_items([row("new", "21.4"), row("new", "22.4")], "16.2", "24.4")
    assert [i.versions for i in items] == [["21.4"], ["22.4"]]


def test_same_subject_same_version_from_two_documents_merges():
    rows = [row("new", "16.4", source="p/16.4/release-notes/a.pdf"),
            row("new", "16.4", source="p/16.2/cs-release-notes/b.pdf")]
    items = select_items(rows, "16.2", "24.4")
    assert len(items) == 1 and len(items[0].citations) == 2


def test_items_are_ordered_removed_deprecated_new_by_area():
    rows = [row("changed", "22.4", subject="c"),
            row("new", "22.4", subject="n2", area="Search"),
            row("new", "22.4", subject="n1", area="Smart View & user interface"),
            row("new", "22.4", subject="n3", area="Mystery"),
            row("deprecated", "22.4", subject="d", deprecated_in="22.4"),
            row("discontinued", "22.4", subject="r", removed_in="22.4")]
    items = select_items(rows, "16.2", "24.4")
    assert [i.subject for i in items] == ["r", "d", "n1", "n2", "n3", "c"]


def prow(version, name, pver, edition="", category="database", source=None):
    return PlatformRow(source or f"p/{version}/release-notes/n.pdf", "content-management", version, category,
                       name, pver, edition, 1)


def test_platform_diff_ignores_edition():
    low = [prow("21.3", "SQL Server", "2016", "Standard"), prow("21.3", "Oracle", "12c")]
    high = [prow("24.4", "SQL Server", "2016", "Enterprise"), prow("24.4", "PostgreSQL", "16")]
    d = platform_diff(low, high)
    assert d.dropped == {"database": ["Oracle 12c"]}
    assert d.added == {"database": ["PostgreSQL 16"]}
    assert d.low_available and d.high_available and d.as_of_note is None


def test_platform_diff_when_one_end_missing():
    d = platform_diff([], [prow("24.4", "PostgreSQL", "16")])
    assert not d.low_available and d.high_available


def test_platform_diff_note_for_multi_version_content_server_source():
    low = [prow("16.2", "Oracle", "12c", source="p/16.2/cs-release-notes/cs.pdf")]
    d = platform_diff(low, [prow("24.4", "Oracle", "19c")])
    assert d.as_of_note == "16.2 platform list as of the last update of the 16.2 line (16.7)"


def test_platform_diff_ignores_case_and_spacing_but_not_the_version():
    low = [prow("21.3", "Oracle  Database 19c", ""), prow("21.3", "Windows Server 2019", "")]
    high = [prow("24.4", "oracle database 19c ", ""), prow("24.4", "Windows server  2019", " "),
            prow("24.4", "Oracle Database 19c", "19.21")]
    d = platform_diff(low, high)
    assert d.dropped == {}
    assert d.added == {"database": ["Oracle Database 19c 19.21"]}  # a precise version is a different entry
