from rag.comparison.model import ChangeRow, classify, covered_versions, normalise_subject, version_for_update


def row(kind, version, deprecated_in=None, removed_in=None, subject="Tempo Box integration"):
    return ChangeRow("p/x.pdf", "content-management", version, kind, "C", "Other", subject, "s", 1, "q",
                     deprecated_in, removed_in)


def test_update_labels_map_to_master_versions():
    assert [version_for_update(u) for u in ("16.0.7", "16.2.0", "16.2.3", "16.2.4", "16.2.5", "16.2.6", "16.2.9",
                                            "16.2.10", "16.2.11", "20.3", "21.2", "16.2.12", "banana")] == \
        ["16.0", "16.2", "16.2", "16.4", "16.4", "16.6", "16.6", "16.7", "16.7", "20.3", "21.2", None, None]


def test_update_labels_are_found_inside_headings():
    labels = {"Changes – 16.2.7": "16.6", "16.2.7 (EP5)": "16.6", "Update 16.2.10": "16.7", "16.2": "16.2",
              "16.0": "16.0", "16.0.3": "16.0", "21.1.0": "21.1", "20.4.1": "20.4", "Changes – 20.3": "20.3",
              "21.2": "21.2", "16.4": "16.4", "": None, "EP5": None, "Update 22.1": None, "16.3": None}
    assert {label: version_for_update(label) for label in labels} == labels


def test_covered_versions():
    assert covered_versions("16.2", "cs-release-notes") == ["16.2", "16.4", "16.6", "16.7"]
    assert covered_versions("20.2", "cs-release-notes") == ["20.2", "20.3", "20.4"]
    assert covered_versions("21.1", "cs-release-notes") == ["21.1"]
    assert covered_versions("16.2", "release-notes") == ["16.2"]


def test_new_rows_count_toward_their_note():
    assert classify(row("new", "24.4"), "16.2", "24.4") == ("new", None)
    assert classify(row("new", "16.2"), "16.2", "24.4") is None  # 16.2's own changes are excluded


def test_back_referencing_notice_counts_toward_the_version_it_names():
    repeated = row("discontinued", "24.4", removed_in="22.4")  # the 24.4 note repeats "ended with 22.4"
    assert classify(repeated, "23.4", "24.4") is None
    assert classify(repeated, "16.2", "24.4") == ("removed", None)
    later_note = row("discontinued", "25.1", removed_in="24.2")
    assert classify(later_note, "16.2", "24.4") == ("removed", None)


def test_deprecated_with_removal_after_the_range_is_a_warning():
    notice = row("deprecated", "24.4", deprecated_in="24.1", removed_in="25.2")
    assert classify(notice, "16.2", "24.4") == ("deprecated", "25.2")
    assert classify(notice, "16.2", "25.2") == ("removed", None)
    announced = row("discontinued", "24.4", removed_in="25.2")  # announced in range, takes effect later
    assert classify(announced, "16.2", "24.4") == ("deprecated", "25.2")


def test_normalise_subject():
    assert normalise_subject("  The Tempo-Box Integration. ") == normalise_subject("tempo box integration")
