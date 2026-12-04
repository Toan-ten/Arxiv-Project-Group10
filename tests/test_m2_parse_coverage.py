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

    def parse(self, files, aid=AID, **kwargs):
        version = Path(self.temp.name) / aid.replace(".", "-") / "v1"
        for name, text in files.items():
            path = version / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8")
        return parse_versions(aid, [(1, version)], **kwargs)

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



class UnverifiedConstructTests(ParseCoverageCase):
    """ADR-003: opt-in tolerant rendering keeps uninterpreted prose instead of refusing."""

    def tolerant(self, body, preamble=""):
        return self.parse({"main.tex": tex(body, preamble)}, tolerant=True)["versions"][0], \
            self.parse_strict(body, preamble)

    def parse_strict(self, body, preamble=""):
        self.temp.cleanup()
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        return self.parse({"main.tex": tex(body, preamble)})["versions"][0]

    def test_unknown_command_kept_verbatim_and_counted(self):
        result = self.parse({"main.tex": tex(r"\section{Intro}We thank \affil[1]{Dept of Physics} for help.")},
                            tolerant=True)
        record = result["versions"][0]
        self.assertEqual(record["status"], "success", record.get("error"))
        self.assertEqual(record["unverified_constructs"], {"kept:affil": 1})
        self.assertIn(r"\affil[1]{Dept of Physics}", self.content(result))
        strict = self.parse_strict(r"\section{Intro}We thank \affil[1]{Dept of Physics} for help.")
        self.assertEqual(strict["status"], "parse_error")
        self.assertIn("Unsupported prose command: \\affil", strict["error"])

    def test_programming_and_path_commands_still_refuse(self):
        for body in (r"Text \expandafter\foo\bar more.", r"Text \ifthenelse{1}{a}{b} more.",
                     r"Text \includepdf{appendix.pdf} more.", r"Text \counterwithin{figure}{section} more."):
            with self.subTest(body=body):
                self.temp.cleanup()
                self.temp = tempfile.TemporaryDirectory()
                self.addCleanup(self.temp.cleanup)
                record = self.parse({"main.tex": tex(body)}, tolerant=True)["versions"][0]
                self.assertEqual(record["status"], "parse_error")

    def test_span_with_structure_refuses(self):
        record = self.parse({"main.tex": tex(r"Text \foo{a \section{B} c} more.")}, tolerant=True)["versions"][0]
        self.assertEqual(record["status"], "parse_error")

    def test_layout_command_dropped_with_arguments(self):
        result = self.parse({"main.tex": tex(r"\nolinenumbers\fancypagestyle{plain}{\fancyhf{}}Real sentence here.")},
                            tolerant=True)
        record = result["versions"][0]
        self.assertEqual(record["status"], "success", record.get("error"))
        self.assertEqual(record["unverified_constructs"],
                         {"dropped:fancypagestyle": 1, "dropped:nolinenumbers": 1})
        self.assertNotIn("fancyhf", self.content(result))
        self.assertIn("Real sentence here.", self.content(result))

    def test_unknown_environment_becomes_component(self):
        result = self.parse({"main.tex": tex(r"\begin{mybox}Boxed finding. Second one.\end{mybox}")}, tolerant=True)
        record = result["versions"][0]
        self.assertEqual(record["status"], "success", record.get("error"))
        kinds = {n["kind"]: n["content"] for n in result["elements"]}
        self.assertEqual(kinds["component"], "mybox")
        self.assertIn("Boxed finding.", self.content(result))

    def test_table_like_environment_is_one_figure_leaf(self):
        result = self.parse({"main.tex": tex(r"\begin{longtblr}{ll}A & B\\\end{longtblr}")}, tolerant=True)
        figures = [n["content"] for n in result["elements"] if n["kind"] == "figure"]
        self.assertEqual(figures, [r"\begin{longtblr}{ll}A & B\\\end{longtblr}"])

    def test_duplicate_bibtex_field_keeps_first_value_with_sidecar(self):
        bib = "@article{dup1,\n title={First Title},\n title={Second Title},\n author={Lee, A},\n year={2024}\n}\n"
        files = {"main.tex": tex(r"Claim \cite{dup1}.\bibliographystyle{plain}\bibliography{refs}"), "refs.bib": bib}
        result = self.parse(files, tolerant=True)
        record = result["versions"][0]
        self.assertEqual(record["status"], "success", record.get("error"))
        self.assertEqual([e["title"] for e in result["bibtex"]], ["First Title"])
        self.assertEqual(record["bibtex_duplicate_field_conflicts"],
                         [dict(key="dup1", field="title", kept="First Title", ignored="Second Title")])
        self.temp.cleanup()
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        strict = self.parse(files)["versions"][0]
        self.assertIn("Conflicting duplicate BibTeX field dup1.title", strict["error"])

    def test_tex_distribution_input_skipped_only_in_preamble_and_tolerant_mode(self):
        preamble = r"\newcommand{\R}{\mathbb{R}}\input{tcilatex}\input{amssym.def}"
        record = self.parse({"main.tex": tex("Text.", preamble)}, tolerant=True)["versions"][0]
        self.assertEqual(record["status"], "success", record.get("error"))
        for body, tolerant in ((r"\input{tcilatex} Text.", True), ("Text.", False)):
            with self.subTest(body=body, tolerant=tolerant):
                self.temp.cleanup()
                self.temp = tempfile.TemporaryDirectory()
                self.addCleanup(self.temp.cleanup)
                pre = preamble if body == "Text." else ""
                record = self.parse({"main.tex": tex(body, pre)}, tolerant=tolerant)["versions"][0]
                self.assertNotEqual(record["status"], "success")

    def test_oversized_bib_keeps_cited_entries_and_crossref_parents(self):
        filler = "".join(f"@misc{{pad{i},\n title={{{'x' * 900}}},\n year={{2020}}\n}}\n" for i in range(9500))
        bib = ("@string{acl = {Proc. ACL}}\n" + filler
               + "@inproceedings{cited1,\n title={Kept Paper},\n crossref={proc1},\n year={2021}\n}\n"
               + "@proceedings{proc1,\n title={Proceedings Volume},\n booktitle=acl,\n year={2021}\n}\n")
        self.assertGreater(len(bib.encode()), 8 * 1024 * 1024)
        files = {"main.tex": tex(r"Claim \cite{cited1}.\bibliographystyle{plain}\bibliography{anthology}"),
                 "anthology.bib": bib}
        result = self.parse(files, tolerant=True)
        record = result["versions"][0]
        self.assertEqual(record["status"], "success", record.get("error"))
        self.assertEqual({e["citation_key"] if "citation_key" in e else e["key"] for e in result["bibtex"]},
                         {"cited1"})
        self.temp.cleanup()
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        strict = self.parse(files)["versions"][0]
        self.assertNotEqual(strict["status"], "success")

    def test_root_inputenc_latin1_applies_to_included_file(self):
        root = tex(r"\input{sec}", r"\usepackage[latin1]{inputenc}")
        version = Path(self.temp.name) / AID.replace(".", "-") / "v1"
        version.mkdir(parents=True)
        (version / "main.tex").write_text(root, encoding="utf-8")
        (version / "sec.tex").write_bytes("Caf\u00e9 r\u00e9sum\u00e9 text.".encode("latin-1"))
        result = parse_versions(AID, [(1, version)], tolerant=True)
        self.assertEqual(result["versions"][0]["status"], "success", result["versions"][0].get("error"))
        self.assertIn("Café résumé text.", self.content(result))
        strict = parse_versions(AID, [(1, version)])
        self.assertNotEqual(strict["versions"][0]["status"], "success")

    def test_unreadable_algorithm_becomes_one_figure_leaf_with_rollback(self):
        algo = r"\begin{algorithm}\caption{Train}\begin{algorithmic}\State Before.\WeirdStep{x}\end{algorithmic}\end{algorithm}"
        body = "Intro sentence. " + algo + " After sentence."
        pre = r"\usepackage{algorithm}\usepackage{algpseudocode}"
        result = self.parse({"main.tex": tex(body, pre)}, tolerant=True)
        record = result["versions"][0]
        self.assertEqual(record["status"], "success", record.get("error"))
        if "algorithm_as_figure:algorithm" in record.get("unverified_constructs", {}):
            figures = [n["content"] for n in result["elements"] if n["kind"] == "figure"]
            self.assertEqual(figures, [algo])
            self.assertNotIn("Before.", [n["content"] for n in result["elements"] if n["kind"] == "sentence"])
        sentences = [n["content"] for n in result["elements"] if n["kind"] == "sentence"]
        self.assertIn("Intro sentence.", sentences)
        self.assertIn("After sentence.", sentences)

    def test_algorithm_fallback_on_forced_error(self):
        algo = r"\begin{algorithm}\caption{Train}\begin{algorithmic}\State Before. \ifthenelse{1}{a}{b}\end{algorithmic}\end{algorithm}"
        pre = r"\usepackage{algorithm}\usepackage{algpseudocode}"
        result = self.parse({"main.tex": tex("Intro sentence. " + algo + " After sentence.", pre)}, tolerant=True)
        record = result["versions"][0]
        self.assertEqual(record["status"], "success", record.get("error"))
        self.assertEqual(record["unverified_constructs"], {"algorithm_as_figure:algorithm": 1})
        self.assertEqual([n["content"] for n in result["elements"] if n["kind"] == "figure"], [algo])
        self.assertNotIn("Before.", [n["content"] for n in result["elements"] if n["kind"] != "figure"])
        self.temp.cleanup()
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        strict = self.parse({"main.tex": tex("Intro sentence. " + algo, pre)})["versions"][0]
        self.assertNotEqual(strict["status"], "success")

    def test_sample_layout_commands_dropped_and_parstart_projected(self):
        body = (r"\needspace{3\baselineskip}\LinesNotNumbered\IEEEtriggeratref{9}\starttwocolumn"
                r"\setcounterref{lemma}{lem:a}\PARstart{C}{ombinatorial} problems matter.")
        result = self.parse({"main.tex": tex(body)}, tolerant=True)
        record = result["versions"][0]
        self.assertEqual(record["status"], "success", record.get("error"))
        self.assertEqual([n["content"] for n in result["elements"] if n["kind"] == "sentence"],
                         ["Combinatorial problems matter."])
        self.assertEqual(record["unverified_constructs"]["projected:PARstart"], 1)

    def test_declared_cp1251_inputenc_decodes(self):
        version = Path(self.temp.name) / AID.replace(".", "-") / "v1"
        version.mkdir(parents=True)
        source = tex("Text with \u0433\u043e\u0434 inside.", r"\usepackage[cp1251]{inputenc}")
        (version / "main.tex").write_bytes(source.encode("cp1251"))
        result = parse_versions(AID, [(1, version)], tolerant=True)
        self.assertEqual(result["versions"][0]["status"], "success", result["versions"][0].get("error"))
        self.assertIn("\u0433\u043e\u0434", self.content(result))

    def sentences(self, result):
        return [n["content"] for n in result["elements"] if n["kind"] == "sentence"]

    def test_undelimited_def_parameters_expand_like_newcommand(self):
        pre = r"\def\eqrefx#1{(\ref{#1})}\def\pair#1#2{(#1, #2)}"
        result = self.parse({"main.tex": tex(r"See \eqrefx{eq:a} and \pair{x}{y}.", pre)}, tolerant=True)
        self.assertEqual(self.sentences(result), [r"See (\ref{eq:a}) and (x, y)."])
        for pre, body in ((r"\def\dlm#1.{[#1]}", r"See \dlm 3."), (r"\def\eqrefx#1{(#1)}", r"See \eqrefx eq.")):
            with self.subTest(pre=pre):
                self.temp.cleanup()
                self.temp = tempfile.TemporaryDirectory()
                self.addCleanup(self.temp.cleanup)
                record = self.parse({"main.tex": tex(body, pre)}, tolerant=True)["versions"][0]
                self.assertNotEqual(record["status"], "success")

    def test_definition_inside_selected_literal_branch(self):
        for pre, expected in ((r"\iftrue\def\model{GPT}\else\def\model{BERT}\fi", "Use GPT now."),
                              (r"\iffalse\def\model{GPT}\else\def\model{BERT}\fi", "Use BERT now."),
                              (r"\newif\ifdraft\ifdraft\def\model{A}\else\let\model\relax\def\model{\textbf{B}}\fi",
                               "Use B now.")):
            with self.subTest(pre=pre):
                self.temp.cleanup()
                self.temp = tempfile.TemporaryDirectory()
                self.addCleanup(self.temp.cleanup)
                result = self.parse({"main.tex": tex(r"Use \model{} now.", pre)}, tolerant=True)
                self.assertEqual(self.sentences(result), [expected], result["versions"][0].get("error"))
        self.temp.cleanup()
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        strict = self.parse({"main.tex": tex(r"Use \model{} now.", r"\iftrue\def\model{GPT}\fi")})
        self.assertIn("Declarations inside literal conditional", strict["versions"][0]["error"])

    def test_if_file_exists_decided_from_version_files(self):
        body = (r"\IfFileExists{fig/a.pdf}{Have alpha.}{No alpha.} \IfFileExists{fig/b.pdf}{Have beta.}{No beta.}")
        result = self.parse({"main.tex": tex(body), "fig/a.pdf": "%PDF"}, tolerant=True)
        self.assertEqual(self.sentences(result), ["Have alpha.", "No beta."])
        self.temp.cleanup()
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        pandoc = self.parse({"main.tex": tex("Body text.", r"\IfFileExists{upquote.sty}{\usepackage{upquote}}{}")},
                            tolerant=True)
        self.assertEqual(pandoc["versions"][0]["status"], "success", pandoc["versions"][0].get("error"))
        for body in (r"\IfFileExists{mystyle.sty}{A.}{B.}", r"\IfFileExists{\jobname.bbl}{A.}{B.}",
                     r"\IfFileExists{upquote.sty}{\usepackage{upquote}}{Fallback text.}"):
            with self.subTest(body=body):
                self.temp.cleanup()
                self.temp = tempfile.TemporaryDirectory()
                self.addCleanup(self.temp.cleanup)
                record = self.parse({"main.tex": tex(body)}, tolerant=True)["versions"][0]
                self.assertNotEqual(record["status"], "success")

    def test_code_named_environment_refuses(self):
        record = self.parse({"main.tex": tex(r"\begin{python}x = 1\end{python}")}, tolerant=True)["versions"][0]
        self.assertNotEqual(record["status"], "success")

    def test_code_math_and_local_environments_still_refuse(self):
        cases = ((r"\begin{Verbatim}x = 1\end{Verbatim}", ""),
                 (r"\begin{numcases}{x=}1\end{numcases}", ""),
                 (r"\begin{references}A. Author.\end{references}", ""))
        for body, preamble in cases:
            with self.subTest(body=body):
                self.temp.cleanup()
                self.temp = tempfile.TemporaryDirectory()
                self.addCleanup(self.temp.cleanup)
                record = self.parse({"main.tex": tex(body, preamble)}, tolerant=True)["versions"][0]
                self.assertNotEqual(record["status"], "success")


class MultiLineDisplayMathTests(ParseCoverageCase):
    """Every block formula is one compilable ``equation`` envelope (parsing.md, Math Normalization)."""

    def formulas(self, body):
        result = self.parse({"main.tex": tex("Lead text here.\n" + body, "\\usepackage{amsmath}\n")})
        self.assertEqual(result["versions"][0]["status"], "success", result["versions"][0].get("error"))
        return [e["content"] for e in result["elements"] if e["kind"] == "block_formula"]

    def test_alignat_keeps_column_count_on_alignedat(self):
        self.assertEqual(self.formulas(r"\begin{alignat}{2} a &= b &\quad c &= d \\ e &= f \end{alignat}"),
                         [r"\begin{equation}\begin{alignedat}{2} a &= b &\quad c &= d \\ e &= f \end{alignedat}\end{equation}"])
        self.assertEqual(self.formulas(r"\begin{alignat*}{1} a &= b \end{alignat*}"),
                         [r"\begin{equation}\begin{alignedat}{1} a &= b \end{alignedat}\end{equation}"])

    def test_alignat_without_literal_count_refuses(self):
        result = self.parse({"main.tex": tex(r"Lead text. \begin{alignat}{\n} a &= b \end{alignat}",
                                             "\\usepackage{amsmath}\n")})
        self.assertIn("alignat without a literal column count", result["versions"][0]["error"])

    def test_multiline_gather_and_multline_get_gathered(self):
        self.assertEqual(self.formulas(r"\begin{gather} p = q \\ r = s \end{gather}"),
                         [r"\begin{equation}\begin{gathered}p = q \\ r = s\end{gathered}\end{equation}"])
        self.assertEqual(self.formulas(r"\begin{multline*} a + b \\ \shoveleft{= c + {d}} \\ = e \end{multline*}"),
                         [r"\begin{equation}\begin{gathered}a + b \\ = c + {d} \\ = e\end{gathered}\end{equation}"])

    def test_single_line_displays_are_unchanged(self):
        self.assertEqual(self.formulas(r"\begin{gather} p = q \end{gather} \begin{multline} a = b \end{multline}"),
                         [r"\begin{equation}p = q\end{equation}", r"\begin{equation}a = b\end{equation}"])
        self.assertEqual(self.formulas(r"\begin{align} a &= b \\ c &= d \end{align}"),
                         [r"\begin{equation}\begin{aligned}a &= b \\ c &= d \end{aligned}\end{equation}"])


class RelaxedReferenceIdentityTests(ParseCoverageCase):
    """ADR-004: one reference written differently across or within versions gets one key."""

    def two_versions(self, bib1, bib2, body1=r"See \cite{a}.", body2=r"See \cite{b}."):
        self.case = getattr(self, "case", 0) + 1
        base = Path(self.temp.name) / f"case{self.case}" / "2501-02725"
        versions = []
        for number, (bib, body) in enumerate(((bib1, body1), (bib2, body2)), 1):
            path = base / f"v{number}"
            path.mkdir(parents=True)
            (path / "main.tex").write_text(tex(body + "\n\\bibliographystyle{plain}\\bibliography{refs}"), encoding="utf-8")
            (path / "refs.bib").write_text(bib, encoding="utf-8")
            versions.append((number, path))
        result = parse_versions(AID, versions)
        for record in result["versions"]:
            self.assertEqual(record["status"], "success", record.get("error"))
        return result

    TITLE = "Some dynamic properties of curvature driven flows"

    def entry(self, key, author, year="2005", extra=""):
        return f"@article{{{key},title={{{self.TITLE}}},author={{{author}}},year={{{year}}}{extra}}}\n"

    def test_same_key_with_reordered_author_names_keeps_one_key(self):
        result = self.two_versions(self.entry("a", "Joachim Escher and Kazuo Ito"),
                                   self.entry("a", "Escher, Joachim and Ito, Kazuo"),
                                   body2=r"See \cite{a}.")
        self.assertEqual([row["citation_key"] for row in result["bibtex"]], ["a"])
        self.assertEqual(result["bibliography_merges"],
                         [dict(citation_key="a", merged_key="a", version=2, rule="adr-004-v1")])

    def test_initials_and_tex_accents_merge_and_rename_cite(self):
        result = self.two_versions(self.entry("a", r"Harnois-D{\'e}raps, Joachim and Li, B."),
                                   self.entry("b", "Harnois-Déraps, J. and Li, Baojiu", extra=",doi={10.1/x}"))
        self.assertEqual(len(result["bibtex"]), 1)
        self.assertEqual(result["bibtex"][0]["doi"], "10.1/x")
        self.assertEqual(result["versions"][1]["citation_aliases"], {"b": "a"})
        sentences = [e["content"] for e in result["elements"] if e["kind"] == "sentence"]
        self.assertEqual(sentences, [r"See \cite{a}."])

    def test_contradicting_year_doi_or_authors_stay_apart(self):
        # Identical author strings already merged under the exact rule; these
        # differ in spelling so that only the ADR-004 rule could join them.
        cases = [(self.entry("a", "Ann Hill"), self.entry("b", "Hill, Ann", year="2006")),
                 (self.entry("a", "Ann Hill", extra=",doi={10.1/x}"), self.entry("b", "Hill, Ann", extra=",doi={10.1/y}")),
                 (self.entry("a", "Ann Hill"), self.entry("b", "Bob Hill")),
                 (self.entry("a", "Ann Hill"), self.entry("b", "Hill, Ann and Ray, Carl")),
                 (self.entry("a", "Hill, Ann"), self.entry("b", "Hill, Amy"))]
        for bib1, bib2 in cases:
            with self.subTest(bib2=bib2):
                result = self.two_versions(bib1, bib2)
                self.assertEqual(sorted(r["citation_key"] for r in result["bibtex"]), ["a", "b"])
                self.assertNotIn("bibliography_merges", result)

    def test_no_chaining_through_a_less_specific_entry(self):
        base = Path(self.temp.name) / "2501-02725" / "v1"
        base.mkdir(parents=True)
        bib = (self.entry("a", "Hill, A.") + self.entry("b", "Hill, Ann")
               + self.entry("c", "Hill, Amy"))
        (base / "main.tex").write_text(tex(r"See \cite{a,b,c}." "\n\\bibliographystyle{plain}\\bibliography{refs}"), encoding="utf-8")
        (base / "refs.bib").write_text(bib, encoding="utf-8")
        result = parse_versions(AID, [(1, base)])
        self.assertEqual(result["versions"][0]["status"], "success", result["versions"][0].get("error"))
        # a~b and a~c by initials, but Ann != Amy: c must not join the {a, b} group.
        self.assertEqual(sorted(r["citation_key"] for r in result["bibtex"]), ["a", "c"])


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


class EmptyBibitemKeyTests(unittest.TestCase):
    """An empty \\bibitem{} leftover must not export an empty citation_key (2507.20303)."""

    def parse(self, items):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "main.tex").write_text(
                r"\documentclass{article}\begin{document}See \cite{a}."
                r"\begin{thebibliography}{9}" + items + r"\end{thebibliography}\end{document}",
                encoding="utf8")
            return parse_versions("2507.20303", [(1, root)])

    def test_empty_leftover_item_is_dropped_and_real_items_kept(self):
        payload = self.parse("\\bibitem{a} Alice, A. Real work. 2020.\n\n\\bibitem{}\n\n\\bibitem{b} Bob, B. Other. 2021.")
        record = payload["versions"][0]
        self.assertEqual(record["status"], "success", record)
        self.assertEqual(sorted(r["citation_key"] for r in payload["bibtex"]), ["a", "b"])
        self.assertTrue(all(r["citation_key"] for r in payload["bibtex"]))
        self.assertNotIn("", record["citation_aliases"])

    def test_keyless_item_with_text_is_not_given_an_invented_key(self):
        payload = self.parse("\\bibitem{a} Alice, A. Real work. 2020.\n\\bibitem{} Somebody, S. Text. 2019.")
        record = payload["versions"][0]
        self.assertNotEqual(record["status"], "success")
        self.assertIn("no citation key", record["error"])
        self.assertFalse(any(r["citation_key"] == "" for r in payload["bibtex"]))


class ReferenceListDocumentTests(unittest.TestCase):
    """A second documentclass file holding only the reference list is not the paper (2502.09277 v2)."""

    MAIN = (r"\documentclass{article}\begin{document}\section{Intro}Drafting saves energy \cite{a}."
            r"\bibliographystyle{plain}\bibliography{references}\end{document}")
    BIB = "@article{a,title={Drafting in open water},author={Doe, Jane},year={2020}}"

    def parse(self, files):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for name, text in files.items():
                (root / name).write_text(text, encoding="utf8")
            return parse_versions("2502.09277", [(1, root)])

    def test_reference_list_document_is_excluded_and_main_paper_parsed(self):
        refs = (r"\documentclass{article}\begin{document}\section*{References}"
                r"\noindent (2020). Drafting. \textit{Soft Matter}.\end{document}")
        payload = self.parse({"paper.tex": self.MAIN, "references.tex": refs,
                              "references.bib": self.BIB, "references.bbl": ""})
        record = payload["versions"][0]
        self.assertEqual(record["status"], "success", record)
        self.assertEqual(record["root"], "paper.tex")
        self.assertTrue(any("Drafting saves energy" in (e["content"] or "") for e in payload["elements"]))

    def test_document_with_content_besides_references_keeps_the_ambiguity(self):
        other = (r"\documentclass{article}\begin{document}\section{Notes}Real text.\section*{References}"
                 r"x\end{document}")
        payload = self.parse({"paper.tex": self.MAIN, "notes.tex": other, "references.bib": self.BIB})
        self.assertNotEqual(payload["versions"][0]["status"], "success")


class EmptyTreeIsNotSuccessTests(unittest.TestCase):
    def test_body_that_is_only_a_reference_section_is_not_success(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "main.tex").write_text(
                r"\documentclass{article}\begin{document}\section*{References}"
                r"\noindent Doe, J. (2020). Drafting.\end{document}", encoding="utf8")
            payload = parse_versions("2502.09277", [(1, root)])
        record = payload["versions"][0]
        self.assertNotEqual(record["status"], "success")
        self.assertIn("No body content", record["error"])
        self.assertEqual(payload["hierarchy"], [])
