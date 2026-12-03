"""Lỗi M2 có nguồn gốc xác định trên corpus thật; fixtures tổng hợp, ngoại tuyến."""
from pathlib import Path
import socket
import tempfile
import unittest
from unittest.mock import patch

from src.m2.parser import parse_versions


AID = "2501.02725"


def tex(body, preamble=""):
    return "\\documentclass{article}\n" + preamble + "\\begin{document}\n" + body + "\n\\end{document}\n"


class ParseCoverageCase(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        network = patch.object(socket.socket, "connect", side_effect=AssertionError("No network in M2"))
        network.start()
        self.addCleanup(network.stop)

    def parse(self, files, aid=AID):
        version = Path(self.temp.name) / aid.replace(".", "-") / "v1"
        for name, text in files.items():
            path = version / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8")
        return parse_versions(aid, [(1, version)])

    def content(self, result):
        return " ".join(node["content"] for node in result["elements"])


BIB = "@inproceedings{hill2025mamat,\n  title={Mamat Title},\n  author={Hill, Ann},\n  year={2025}\n}\n"


class BibtexCaseInsensitiveKeyTests(ParseCoverageCase):
    def test_case_mismatched_cite_resolves_to_single_bib_entry(self):
        result = self.parse({"main.tex": tex(r"See \cite{Hill2025MAMAT}. \bibliography{refs}"),
                             "refs.bib": BIB})
        record = result["versions"][0]
        self.assertEqual(record["status"], "success", record.get("error"))
        self.assertEqual([row["citation_key"] for row in result["bibtex"]], ["hill2025mamat"])
        self.assertEqual(result["bibtex"][0]["title"], "Mamat Title")
        self.assertIn(r"\cite{hill2025mamat}", self.content(result))
        self.assertNotIn("Hill2025MAMAT", self.content(result))
        self.assertIn("BibTeX case-insensitive key matched: Hill2025MAMAT -> hill2025mamat",
                      record["normalization_notes"])
        self.assertEqual(record["source_citation_aliases"], {"Hill2025MAMAT": "hill2025mamat"})

    def test_exact_key_still_wins_over_case_variant(self):
        bib = BIB + "@article{Hill2025MAMAT,\n  title={Exact Title},\n  year={2024}\n}\n"
        result = self.parse({"main.tex": tex(r"See \cite{Hill2025MAMAT}. \bibliography{refs}"),
                             "refs.bib": bib})
        self.assertEqual(result["versions"][0]["status"], "success", result["versions"][0].get("error"))
        self.assertEqual([row["title"] for row in result["bibtex"]], ["Exact Title"])

    def test_two_case_variants_stay_unresolved(self):
        bib = BIB + "@article{HILL2025mamat,\n  title={Other},\n  year={2024}\n}\n"
        result = self.parse({"main.tex": tex(r"See \cite{Hill2025MAMAT}. \bibliography{refs}"),
                             "refs.bib": bib})
        record = result["versions"][0]
        self.assertEqual(record["status"], "parse_error")
        self.assertIn("Cited bibliography entries unavailable", record["error"])

    def test_biblatex_keys_stay_case_sensitive(self):
        source = tex(r"See \cite{Hill2025MAMAT}. \printbibliography",
                     preamble="\\usepackage{biblatex}\n\\addbibresource{refs.bib}\n")
        result = self.parse({"main.tex": source, "refs.bib": BIB})
        record = result["versions"][0]
        self.assertNotEqual(record["status"], "success")
        self.assertNotIn("source_citation_aliases", record)

    def test_bibitem_keys_stay_case_sensitive(self):
        body = (r"See \cite{Key}.\begin{thebibliography}{1}\bibitem{key}A.\newblock Title.\newblock 2025."
                r"\end{thebibliography}")
        record = self.parse({"main.tex": tex(body)})["versions"][0]
        self.assertEqual(record["status"], "parse_error")
        self.assertIn("Cited bibliography entries unavailable", record["error"])


def figure(caption, preamble=""):
    return tex(r"Intro sentence. \begin{figure}\centering\includegraphics{plot}\caption{" + caption
               + r"}\end{figure} Outro sentence.", preamble)


class CaptionStandardCommandTests(ParseCoverageCase):
    def assert_caption_kept(self, caption, preamble=""):
        result = self.parse({"main.tex": figure(caption, preamble)})
        record = result["versions"][0]
        self.assertEqual(record["status"], "success", record.get("error"))
        figures = [node["content"] for node in result["elements"] if node["kind"] == "figure"]
        self.assertEqual(len(figures), 1)
        self.assertIn(caption, figures[0])
        return result

    def test_standard_notation_commands_keep_their_source(self):
        cases = [
            (r"Yield of \ce{H2O} at \SI{300}{\kelvin} and \num{629380} runs, \qty{5}{\metre}.",
             "\\usepackage{siunitx}\n\\usepackage[version=4]{mhchem}\n"),
            (r"Lines of \ion{Fe}{ii} with $x$ fixed.", ""),
            (r"Checked \checkmark, 5\,\textmu m, 30\degree{} and \dag{} marks.", "\\usepackage{amssymb,gensymb}\n"),
            (r"Bold {\boldmath $x$} and \ttfamily code\normalfont{} text.", ""),
            (r"Cell \cellcolor{gray}{} and rule \rule{1cm}{0.4pt}.", "\\usepackage[table]{xcolor}\n"),
            (r"Height \vphantom{X}\smash{y} kept.", ""),
        ]
        for caption, preamble in cases:
            with self.subTest(caption=caption):
                self.assert_caption_kept(caption, preamble)

    def test_text_argument_is_still_checked_as_prose(self):
        result = self.parse({"main.tex": figure(r"Shows \text{model \cite{k}}. \bibliography{refs}"),
                             "refs.bib": "@article{k,\n  title={T},\n  year={2020}\n}\n"})
        record = result["versions"][0]
        self.assertEqual(record["status"], "success", record.get("error"))
        self.assertEqual([row["citation_key"] for row in result["bibtex"]], ["k"])

    def test_content_transforming_commands_stay_unverified(self):
        for caption in (r"\uppercase{abc} result.", r"Item \romannumeral 3 shown."):
            with self.subTest(caption=caption):
                record = self.parse({"main.tex": figure(caption)})["versions"][0]
                self.assertEqual(record["status"], "parse_error")
                self.assertIn("Unverified caption command", record["error"])

    def test_locally_redefined_name_uses_macro_path(self):
        source = figure(r"Value \num{3} shown.", "\\newcommand{\\num}[1]{N#1}\n")
        record = self.parse({"main.tex": source})["versions"][0]
        self.assertNotIn("Unverified caption command", record.get("error") or "")


TEMPLATE = tex(r"\section{How to use this template}Template instructions.")
PAPER = tex(r"\section{Results}Real paper finding. See \cite{k}. \bibliography{refs}")
BBL = "\\begin{thebibliography}{1}\n\\bibitem{k} A. Author. \\newblock Real Title. \\newblock 2020.\n\\end{thebibliography}\n"


class RecordedJobnameRootTests(ParseCoverageCase):
    def test_unique_jobname_match_selects_root_with_evidence(self):
        result = self.parse({"paper.tex": PAPER, "paper.bbl": BBL, "template.tex": TEMPLATE})
        record = result["versions"][0]
        self.assertEqual(record["status"], "success", record.get("error"))
        self.assertEqual(record["root"], "paper.tex")
        selection = record["root_selection"]
        self.assertEqual((selection["policy"], selection["decision"], selection["selected"]),
                         ("recorded_bbl_jobname", "ADR-002", "paper.tex"))
        self.assertEqual(selection["jobname_evidence"], [dict(bbl_path="paper.bbl", source="version_source")])
        self.assertEqual(selection["excluded_documents"], ["template.tex"])
        self.assertIn("Real paper finding.", self.content(result))
        self.assertNotIn("Template instructions.", self.content(result))

    def assert_still_refused(self, files):
        record = self.parse(files)["versions"][0]
        self.assertEqual(record["status"], "parse_error")
        self.assertIn("Expected exactly one documentclass root, found 2", record["error"])
        self.assertNotIn("root_selection", record)

    def test_no_matching_jobname_keeps_refusal(self):
        self.assert_still_refused({"paper.tex": PAPER, "other.bbl": BBL, "template.tex": TEMPLATE})

    def test_two_matching_jobnames_keep_refusal(self):
        self.assert_still_refused({"paper.tex": PAPER, "paper.bbl": BBL,
                                   "template.tex": TEMPLATE, "template.bbl": BBL})

    def test_bbl_outside_root_directory_is_not_jobname_evidence(self):
        self.assert_still_refused({"src/paper.tex": PAPER, "paper.bbl": BBL, "template.tex": TEMPLATE})


IMPORT = "\\usepackage{import}\n"


class ImportPackageTests(ParseCoverageCase):
    def test_import_and_nested_subimport_follow_import_directories(self):
        result = self.parse({
            "main.tex": tex(r"Root text. \import{sections/}{intro}", IMPORT),
            "sections/intro.tex": r"Intro text. \subimport{parts/}{detail}",
            "sections/parts/detail.tex": "Detail text.",
            "parts/detail.tex": "Wrong detail.",
        })
        record = result["versions"][0]
        self.assertEqual(record["status"], "success", record.get("error"))
        text = self.content(result)
        for sentence in ("Root text.", "Intro text.", "Detail text."):
            self.assertIn(sentence, text)
        self.assertNotIn("Wrong detail.", text)

    def test_import_directory_is_relative_to_compile_directory(self):
        # \import trong tệp đã import vẫn tính từ thư mục biên dịch, không từ sections/.
        result = self.parse({
            "main.tex": tex(r"\import{./sections/}{a}", IMPORT),
            "sections/a.tex": r"A text. \import{extra/}{b}",
            "extra/b.tex": "Top-level B.",
            "sections/extra/b.tex": "Nested B.",
        })
        self.assertEqual(result["versions"][0]["status"], "success", result["versions"][0].get("error"))
        self.assertIn("Top-level B.", self.content(result))
        self.assertNotIn("Nested B.", self.content(result))

    def test_refusals(self):
        cases = {
            "without package": ({"main.tex": tex(r"\import{s/}{a}"), "s/a.tex": "A."},
                                "Unsupported conditional/dynamic compilation command: import"),
            "starred": ({"main.tex": tex(r"\import*{s/}{a}", IMPORT), "s/a.tex": "A."},
                        "Starred import"),
            "missing file": ({"main.tex": tex(r"\import{s/}{a}", IMPORT), "a.tex": "A."},
                             "Missing compilation resource"),
            "escape": ({"main.tex": tex(r"\import{../}{a}", IMPORT)}, "escapes version directory"),
            "ambiguous nested input": ({"main.tex": tex(r"\import{s/}{a}", IMPORT),
                                        "s/a.tex": r"\input{b}", "s/b.tex": "One.", "b.tex": "Two."},
                                       "Ambiguous input inside imported file"),
        }
        for label, (files, message) in cases.items():
            with self.subTest(label):
                self.temp.cleanup()
                self.temp = tempfile.TemporaryDirectory()
                self.addCleanup(self.temp.cleanup)
                record = self.parse(files)["versions"][0]
                self.assertEqual(record["status"], "parse_error")
                self.assertIn(message, record["error"])


def test_m1_artifact_jobname_selects_root(m2_external_bbl):
    import hashlib
    import json
    case = m2_external_bbl(names=("main.bbl",))
    (case["source"] / "template.tex").write_text(TEMPLATE, encoding="utf-8")
    manifest = case["manifest"]
    entry = manifest["versions"]["v1"]
    entry["files"].append("template.tex")
    entry["file_checksums"]["template.tex"] = hashlib.sha256(TEMPLATE.encode()).hexdigest()
    (case["paper"] / "manifest.json").write_text(json.dumps(manifest), encoding="utf8")
    assert not list(case["source"].rglob("*.bbl"))  # chỉ còn bằng chứng ngoài corpus
    record = parse_versions(case["aid"], [(1, case["source"])])["versions"][0]
    assert record["root"] == "main.tex", record.get("error")
    assert record["root_selection"]["policy"] == "recorded_bbl_jobname"
    assert {item["bbl_path"] for item in record["root_selection"]["jobname_evidence"]} == {"main.bbl"}



def test_quality_regather_reproduces_adr002_root_with_external_bbl(m2_external_bbl, tmp_path):
    """The B2 quality gate re-gathers the version; it must see the same BBL evidence.

    Corpus-real failure (24120232 cohorts 0111, 0119): the native run selected the
    root by the M1 artifact jobname, the quality re-gather had no artifact root and
    refused the two documentclass files.
    """
    import hashlib
    import json
    import shutil
    import pytest
    from scripts import m2_b2_release as b2
    case = m2_external_bbl(names=("main.bbl",))
    # No extracted entry: the gate then inspects the compilation path itself.
    body = tex(r"\section{Results}Real paper finding without citations.")
    (case["source"] / "main.tex").write_text(body, encoding="utf-8")
    (case["source"] / "template.tex").write_text(TEMPLATE, encoding="utf-8")
    manifest = case["manifest"]
    entry = manifest["versions"]["v1"]
    entry["files"].append("template.tex")
    entry["file_checksums"]["main.tex"] = hashlib.sha256(body.encode()).hexdigest()
    entry["file_checksums"]["template.tex"] = hashlib.sha256(TEMPLATE.encode()).hexdigest()
    (case["paper"] / "manifest.json").write_text(json.dumps(manifest), encoding="utf8")
    external = tmp_path / "external_bbl"
    shutil.move(str(case["paper"] / "bbl"), str(external))
    payload = parse_versions(case["aid"], [(1, case["source"])], artifact_root=external)
    record = payload["versions"][0]
    assert (record["status"], record["root"]) == ("success", "main.tex"), record.get("error")
    sources = {(case["aid"], 1): case["source"]}
    with pytest.raises(Exception, match="Expected exactly one documentclass root"):
        b2.bibliography_policy([payload], source_versions=sources)
    quality = b2.bibliography_policy([payload], source_versions=sources, artifact_root=external)
    assert quality["status"] == "CLEAR", quality["issues"]


if __name__ == "__main__":
    unittest.main()
