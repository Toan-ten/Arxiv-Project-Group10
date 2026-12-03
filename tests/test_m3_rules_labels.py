"""Offline coverage of fixed matching rules, review sheets and human quotas."""
import csv
import json

import pytest

from src.m3.data import Corpus, MemberInputs, Publication
from src.m3.labels import (
    label_drift,
    MANUAL_FIELDS, ManualLabelError, auto_labels, quota_report, read_manual_sheet,
    read_manual_sheets, write_manual_template,
)
from src.m3.rules import RULE_VERSION, RuleMatch, match_entry
from src.m3.types import Label, Source, Status


def reference(aid="2001.00001", title="A carefully constructed matching example"):
    return {"ref_arxiv_id": aid, "ref_title": title,
            "ref_authors": ["Alice Smith", "Bob Jones"]}


def publication(aid="2501.00001", member="one", n=3):
    entries = tuple({"arxiv_id": aid, "citation_key": f"k{i:02}",
                     "title": "A carefully constructed matching example"} for i in range(n))
    return Publication(aid, member, entries, (reference(),))


def corpus_of(*pubs, members=("one",)):
    inputs = {m: MemberInputs(m, 5000, "files", "content", {}, {}) for m in members}
    return Corpus({p.arxiv_id: p for p in pubs}, inputs)


def sheet_rows(pub):
    return [{"arxiv_id": pub.arxiv_id, "citation_key": e["citation_key"],
             "groundtruth_arxiv_id": pub.reference_ids[0], "reviewer": "Reviewer",
             "evidence": "  checked source  ", "input_fingerprint": pub.fingerprint()}
            for e in pub.entries]


def write_sheet(path, rows, fields=MANUAL_FIELDS):
    with path.open("w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)
    return path


@pytest.mark.parametrize("field,value", [
    ("url", "https://arxiv.org/pdf/2001.00001v2.pdf"),
    ("doi", "https://doi.org/10.48550/arXiv.2001.00001"),
    ("journal", "arXiv:2001.00001v3"),
    ("url", "https://arxiv.org/abs/hep-th/9901001"),
])
def test_identifier_rule_and_precedence(field, value):
    aid = "hep-th/9901001" if "hep-th" in value else "2001.00001"
    refs = [reference(aid, "different"), reference("2001.00002", "exact title")]
    assert match_entry({field: value, "title": "exact title"}, refs) == RuleMatch(
        aid, "arxiv_id_in_entry")
    assert match_entry({field: value}, refs).rule == "arxiv_id_in_entry"


def test_exact_title_normalization_and_ambiguous_identifiers():
    refs = [reference("2001.00001", "{Café} matching"), reference("2001.00002", "other")]
    assert match_entry({"title": "Cafe matching"}, refs).rule == "unique_title_exact"
    entry = {"url": "arXiv:2001.00001 arXiv:2001.00002", "title": "other"}
    assert match_entry(entry, refs) == RuleMatch("2001.00002", "unique_title_exact")
    unmatched = match_entry({"title": "a", "doi": "10.48550/arXiv.9999.99999"}, refs)
    assert unmatched.ref_arxiv_id is None


def test_title_author_rule_requires_margin_and_authors():
    title = "A carefully constructed matching examples"
    entry = {"title": title, "authors": ["Alice Smith"]}
    assert match_entry(entry, [reference()]) == RuleMatch("2001.00001", "title_author_rule")
    assert match_entry({**entry, "authors": []}, [reference()]).rule == "no_rule_match"
    assert match_entry({**entry, "authors": ["Someone Else"]}, [reference()]).ref_arxiv_id is None
    refs = [reference(), reference("2001.00002", title + "s")]
    assert match_entry(entry, refs).ref_arxiv_id is None
    assert match_entry({**entry, "title": "unrelated"}, [reference()]).ref_arxiv_id is None


def test_ties_abstain_independently_of_reference_order():
    refs = [reference("2001.00002"), reference("2001.00001")]
    entry = {"title": refs[0]["ref_title"], "authors": refs[0]["ref_authors"]}
    expected = RuleMatch(None, "no_rule_match")
    assert match_entry(entry, refs) == match_entry(entry, refs[::-1]) == expected
    assert match_entry({}, refs) == RuleMatch(None, "no_title")
    assert match_entry({"title": "something"}, []) == RuleMatch(None, "no_rule_match")
    assert match_entry({"title": "  {} ", "journal": "arXiv:9999.99999"}, refs).rule == "no_title"


def test_auto_labels_cover_every_entry_and_keep_provenance():
    pub = Publication("2501.00001", "one", (
        {"citation_key": "exact", "title": reference()["ref_title"]},
        {"citation_key": "missing", "title": None},
        {"citation_key": "negative", "title": "unrelated"},
    ), (reference(),))
    labels = auto_labels(pub)
    assert [label.status for label in labels.values()] == [
        Status.MATCHED, Status.UNRESOLVED, Status.HEURISTIC_NO_MATCH]
    assert all(label.source is Source.AUTO and label.rule_version == RULE_VERSION
               for label in labels.values())
    assert labels[pub.arxiv_id, "exact"].provenance == "unique_title_exact"


def test_manual_sheet_and_union_happy_path(tmp_path):
    first, second = publication(n=4), publication("2501.00002")
    corpus = corpus_of(first, second)
    rows = sheet_rows(first)
    for row, answer in zip(rows, [first.reference_ids[0], "NO_MATCH", "UNRESOLVED", ""]):
        row["groundtruth_arxiv_id"] = answer
        if answer in ("UNRESOLVED", ""):
            row["reviewer"] = ""
    path = write_sheet(tmp_path / "first.csv", rows)
    labels = read_manual_sheet(path, corpus)
    assert [label.status for label in labels.values()] == [
        Status.MATCHED, Status.NO_MATCH, Status.UNRESOLVED, Status.UNRESOLVED]
    assert all(label.source is Source.MANUAL and label.rule_version is None
               for label in labels.values())
    assert labels[first.arxiv_id, "k00"].evidence == "  checked source  "
    assert labels[first.arxiv_id, "k00"].provenance == "Reviewer"
    other = write_sheet(tmp_path / "second.csv", sheet_rows(second))
    assert len(read_manual_sheets([path, other], corpus)) == 7
    combined = write_sheet(tmp_path / "combined.csv", rows + sheet_rows(second))
    assert len(read_manual_sheet(combined, corpus)) == 7
    with pytest.raises(ManualLabelError, match="across files"):
        read_manual_sheets([path, path], corpus)


def test_manual_errors_are_aggregated(tmp_path):
    pub = publication()
    rows = sheet_rows(pub)
    rows[0].update(groundtruth_arxiv_id="different-publication-ref", reviewer="",
                   input_fingerprint="old")
    duplicate = dict(rows[0])
    unknown_entry = dict(rows[1], citation_key="unknown")
    unknown_pub = dict(rows[1], arxiv_id="missing")
    path = write_sheet(tmp_path / "bad.csv", [rows[0], duplicate, unknown_entry, unknown_pub])
    with pytest.raises(ManualLabelError) as caught:
        read_manual_sheet(path, corpus_of(pub))
    problems = "\n".join(caught.value.problems)
    for fragment in ("duplicate row", "unknown publication", "unknown entry", "answer not among",
                     "missing reviewer", "stale input_fingerprint", "missing entry"):
        assert fragment in problems
    with pytest.raises(ManualLabelError) as union:
        read_manual_sheets([path, path], corpus_of(pub))
    assert len(union.value.problems) == 2 * len(caught.value.problems)


def test_stale_and_missing_fingerprints(tmp_path):
    pub = publication()
    rows = sheet_rows(pub)
    rows[0]["input_fingerprint"] = "old"
    rows[1]["input_fingerprint"] = ""
    path = write_sheet(tmp_path / "stale.csv", rows)
    with pytest.raises(ManualLabelError) as caught:
        read_manual_sheet(path, corpus_of(pub))
    assert len(caught.value.problems) == 2
    with pytest.warns(UserWarning, match="Allowed stale"):
        assert len(read_manual_sheet(path, corpus_of(pub), allow_stale=True)) == 3


def test_missing_columns_and_template_no_overwrite(tmp_path):
    pub = publication()
    path = tmp_path / "review" / "labels.csv"
    write_manual_template(path, [pub])
    original = path.read_bytes()
    assert len(read_manual_sheet(path, corpus_of(pub))) == 3
    with pytest.raises(FileExistsError):
        write_manual_template(path, [pub])
    assert path.read_bytes() == original
    broken = write_sheet(tmp_path / "broken.csv", [], fields=("arxiv_id",))
    with pytest.raises(ManualLabelError, match="missing columns"):
        read_manual_sheet(broken, corpus_of(pub))


def test_quota_counts_matched_pairs_not_entry_or_decision_counts():
    pubs = [publication(f"2501.{i:05}", n=30) for i in range(6)]
    corpus = corpus_of(*pubs, members=("one", "empty"))
    manual = {}
    for index, pub in enumerate(pubs):
        for i, entry in enumerate(pub.entries):
            status = Status.MATCHED if i < (19 if index == 0 else 20) else Status.NO_MATCH
            label = Label(pub.arxiv_id, entry["citation_key"], Source.MANUAL, status,
                          pub.reference_ids[0] if status is Status.MATCHED else None, "Reviewer")
            manual[label.key] = label
    report = quota_report(manual, corpus)
    member = report["members"]["one"]
    assert member["qualifying_publications"] == 5 and member["matched"] == 119
    assert member["passes"] and not member["publications"][0]["qualifies"]
    assert not report["group"]["passes"]  # configured member without labels
    assert not quota_report(manual, corpus, min_member_pairs=120)["members"]["one"]["passes"]
    missing = {k: label for k, label in manual.items() if k[0] != pubs[-1].arxiv_id}
    assert not quota_report(missing, corpus)["members"]["one"]["passes"]
    assert quota_report(manual, corpus_of(*pubs))["group"]["passes"]
    json.dumps(report)


def _redrawn(pub, **ref_changes):
    """Same publication after a new S2 crawl: reference metadata changed in place."""
    refs = tuple(dict(r, **ref_changes) for r in pub.references)
    return Publication(pub.arxiv_id, pub.member, pub.entries, refs)


def test_label_fingerprint_ignores_reference_metadata_drift(tmp_path):
    pub = publication()
    drifted = _redrawn(pub, ref_authors=["A. Smith", "B. Jones"], ref_submission_date="2020-01-02")
    assert drifted.fingerprint() != pub.fingerprint()
    assert drifted.label_fingerprint() == pub.label_fingerprint()
    rows = sheet_rows(pub)
    for row in rows:
        row["input_fingerprint"] = pub.label_fingerprint()
    path = write_sheet(tmp_path / "labels.csv", rows)
    assert len(read_manual_sheet(path, corpus_of(drifted))) == 3
    # a sheet stamped with the former full-row fingerprint stays valid on unchanged data
    legacy = write_sheet(tmp_path / "legacy.csv", sheet_rows(pub))
    assert len(read_manual_sheet(legacy, corpus_of(pub))) == 3
    with pytest.raises(ManualLabelError, match="stale input_fingerprint"):
        read_manual_sheet(legacy, corpus_of(drifted))


def test_label_fingerprint_tracks_entries_and_candidate_ids():
    pub = publication()
    other_ref = Publication(pub.arxiv_id, pub.member, pub.entries,
                            pub.references + (reference("2002.00002", "Another"),))
    other_entry = Publication(pub.arxiv_id, pub.member,
                              pub.entries[:-1] + (dict(pub.entries[-1], title="Changed"),), pub.references)
    assert len({pub.label_fingerprint(), other_ref.label_fingerprint(),
                other_entry.label_fingerprint()}) == 3


def test_template_uses_label_fingerprint(tmp_path):
    pub = publication()
    write_manual_template(tmp_path / "t.csv", [pub])
    with (tmp_path / "t.csv").open(encoding="utf-8") as stream:
        assert {r["input_fingerprint"] for r in csv.DictReader(stream)} == {pub.label_fingerprint()}


def test_label_drift_classifies_rows(tmp_path):
    pub = publication(n=4)
    rows = sheet_rows(pub)
    for row in rows:
        row["input_fingerprint"] = pub.label_fingerprint()
    rows[1]["groundtruth_arxiv_id"] = "NO_MATCH"
    path = write_sheet(tmp_path / "labels.csv", rows)
    assert label_drift([path], corpus_of(_redrawn(pub, ref_authors=["X"])))["counts"] == {"valid": 4}
    # new crawl: answer reference gone, one entry renamed, one candidate added
    refs = (reference("2002.00002", "Another"),)
    entries = pub.entries[:-1] + (dict(pub.entries[-1], citation_key="renamed"),)
    report = label_drift([path], corpus_of(Publication(pub.arxiv_id, pub.member, entries, refs)))
    assert report["counts"] == {"answer_gone": 2, "orphan_entry": 1, "review": 1}
    assert {r["state"] for r in report["rows"]} == {"answer_gone", "orphan_entry", "review"}
