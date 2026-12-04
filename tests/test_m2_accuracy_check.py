"""Independent source counts agree with a correctly parsed fixture."""
import json

from scripts import m2_accuracy_check as acc
from src.m2.parser import parse_versions

SOURCE = (r"\documentclass{article}\begin{document}"
          r"\section{Introduction}Drafting reduces drag \cite{a}. % hidden \cite{ghost}" "\n"
          r"\subsection{Model}The energy is \begin{equation}E=mc^2\end{equation}"
          r"\begin{figure}\centering\caption{Swim groups.}\end{figure}"
          r"\section*{Acknowledgements}Thanks to everyone involved."
          r"\bibliographystyle{plain}\bibliography{refs}\end{document}")
BIB = "@article{a,title={Drafting in open water},author={Doe, Jane},year={2020}}"


def corpus(tmp_path):
    folder = tmp_path / "corpus" / "2502-09277" / "v1"
    folder.mkdir(parents=True)
    (folder / "main.tex").write_text(SOURCE, encoding="utf8")
    (folder / "refs.bib").write_text(BIB, encoding="utf8")
    return folder


def test_counts_agree_on_a_parsed_fixture(tmp_path):
    folder = corpus(tmp_path)
    payload = parse_versions("2502.09277", [(1, folder)])
    record = dict(payload["versions"][0], arxiv_id="2502.09277")
    assert record["status"] == "success", record
    row = acc.check(payload, record, folder)
    assert row["headings_source"] == row["headings_tree"] == 3
    assert row["display_source"] == row["display_tree"] == 1
    assert row["floats_source"] == row["floats_tree"] == 1
    # The commented \cite{ghost} is not a citation.
    assert row["citations_source"] == row["citations_resolved"] == 1
    assert row["word_recall"] == 1.0


def test_disagreement_reaches_review_sheet_and_summary_keeps_parts():
    rows = [dict(arxiv_id="x", version=1, headings_source=3, headings_tree=2, display_source=1, display_tree=1,
                 floats_source=0, floats_tree=0, citations_source=2, citations_resolved=2, words_source=10,
                 words_found=9, word_recall=0.9)]
    summary = acc.summarize(rows)
    assert summary["headings_exact_agreement"] == dict(numerator=0, denominator=1, value=0.0)
    assert summary["citation_keys_resolved"]["value"] == 1.0
    sheet = acc.review_sheet(rows)
    assert "| x | 1 | tiêu đề | 3 | 2 |" in sheet and "công thức khối" not in sheet
    assert acc.summarize([])["headings_exact_agreement"]["value"] is None


def test_cli_samples_only_success_versions_with_a_seed(tmp_path):
    folder = corpus(tmp_path)
    payload = parse_versions("2502.09277", [(1, folder)])
    checkpoint = tmp_path / "run" / "papers" / "2502-09277"
    checkpoint.mkdir(parents=True)
    (checkpoint / "result.json").write_text(json.dumps(dict(payload=payload)), encoding="utf8")
    out = tmp_path / "out"
    acc.main(["--checkpoints", str(tmp_path / "run"), "--corpus", str(tmp_path / "corpus"),
              "--output", str(out), "--sample", "5"])
    summary = json.loads((out / "accuracy_summary.json").read_text(encoding="utf8"))
    assert summary["sampled_versions"] == 1 and summary["candidates"] == 1
    assert (out / "review_sheet.md").read_text(encoding="utf8").count("\n| 2502") == 0
