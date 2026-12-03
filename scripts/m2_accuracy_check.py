"""Compare parsed trees with counts taken independently from the LaTeX source.

For a seeded sample of ``success`` versions, the source files on the version's
compilation path (``included_files``) are read with comments removed, and five
things are counted with simple regular expressions that share no code with the
parser:

1. sectioning headings (References/Bibliography headings excluded, as in the tree);
2. display-math blocks;
3. figure and table floats;
4. citation keys, and whether each reaches a ``bibtex`` row through the version's
   ``citation_aliases``;
5. prose words (letters only, length >= 4, outside math and command names), and the
   share of them found in the version's element contents.

Agreement with these counts is evidence, not ground truth: a regex can be wrong
where the parser is right (macros, conditionals). Every disagreement is listed in a
review sheet so a person can decide which side is correct.

Inputs: native ``papers/*/result.json`` checkpoints (``--checkpoints``, searched
recursively) and the extracted M1 corpus they came from (``--corpus``).
"""
from __future__ import annotations

import argparse
from collections import Counter
import csv
import json
from pathlib import Path
import random
import re

SECTION = re.compile(r"\\(?:chapter|section|subsection|subsubsection|paragraph)\*?\s*(?:\[[^\]]*\])?\s*\{([^{}]*)")
REFERENCE_TITLE = re.compile(r"\s*(?:references?|bibliography)\s*", re.I)
DISPLAY = re.compile(r"\\begin\{(?:equation|align|alignat|gather|multline|eqnarray|flalign|displaymath)\*?\}"
                     r"|\\\[|\$\$.+?\$\$", re.S)
FLOAT = re.compile(r"\\begin\{(?:figure|table|sidewaysfigure|sidewaystable|wrapfigure|wraptable|SCfigure|algorithm)\*?\}")
CITE = re.compile(r"\\(?:[cC]ite[a-zA-Z]*|nocite)\*?\s*(?:\[[^\]]*\]\s*){0,2}\{([^{}]*)\}")
MATH = re.compile(r"\$\$.*?\$\$|\$[^$]*\$|\\\[.*?\\\]|\\\(.*?\\\)"
                  r"|\\begin\{(equation|align|alignat|gather|multline|eqnarray|flalign|displaymath)\*?\}.*?\\end\{\1\*?\}", re.S)
WORD = re.compile(r"[A-Za-z]{4,}")
FIELDS = ["arxiv_id", "version", "headings_source", "headings_tree", "display_source", "display_tree",
          "floats_source", "floats_tree", "citations_source", "citations_resolved", "words_source",
          "words_found", "word_recall"]


def strip_comments(text):
    """Remove % comments, comment environments and \\iffalse blocks: LaTeX prints none of them."""
    text = re.sub(r"(?<!\\)%[^\n]*", "", text)
    text = re.sub(r"\\begin\{comment\}.*?\\end\{comment\}", " ", text, flags=re.S)
    return re.sub(r"\\iffalse(?![A-Za-z@]).*?\\fi(?![A-Za-z@])", " ", text, flags=re.S)


def body_of(text):
    begin = re.search(r"\\begin\s*\{document\}", text)
    end = re.search(r"\\end\s*\{document\}", text)
    if begin:
        text = text[begin.end():end.start() if end and end.start() > begin.end() else len(text)]
    return text


def without_reference_list(text):
    """The reference list is outside the tree by the M2 rules."""
    text = re.sub(r"\\begin\{thebibliography\}.*?\\end\{thebibliography\}", " ", text, flags=re.S)
    return re.sub(r"\\(?:bibliography|printbibliography)(?![A-Za-z@])\s*(?:\[[^\]]*\])?\s*(?:\{[^{}]*\})?", " ", text)


def source_text(directory, record):
    """Root body plus every other file on the compilation path (they are fragments)."""
    root = record.get("root")
    parts = []
    for name in record.get("included_files") or []:
        path = Path(directory) / name
        if path.is_file():
            text = strip_comments(path.read_bytes().decode("utf8", errors="replace"))
            parts.append(body_of(text) if name == root else text)
    return without_reference_list("\n".join(parts))


NON_PROSE_ARGUMENT = re.compile(
    r"\\(?:begin|end|label|ref|eqref|autoref|cref|Cref|pageref|cite[a-zA-Z]*|nocite|includegraphics|input|include"
    r"|usepackage|bibliographystyle|bibliography|url|href|hypersetup|setlength|vspace|hspace)\*?"
    r"\s*(?:\[[^\]]*\])?\s*\{[^{}]*\}")


def prose_words(text):
    text = MATH.sub(" ", text)
    text = NON_PROSE_ARGUMENT.sub(" ", text)
    text = re.sub(r"\\[A-Za-z@]+\*?", " ", text)
    return set(WORD.findall(text))


def version_tree(payload, version):
    """One entry per hierarchy edge: identical content repeated in a version shares
    an element_id but keeps one edge per occurrence, so occurrences are counted."""
    elements = {e["element_id"]: e for e in payload["elements"]}
    return [elements[e["element_id"]] for e in payload["hierarchy"]
            if e["version"] == version and e["element_id"] in elements]


def check(payload, record, directory):
    text = source_text(directory, record)
    tree = version_tree(payload, record["version"])
    kinds = Counter(e["kind"] for e in tree)
    # An algorithm float is a figure leaf when kept whole, or an "algorithm" component when expanded.
    headings = [t for t in SECTION.findall(text) if not REFERENCE_TITLE.fullmatch(t)]
    keys = {k.strip() for group in CITE.findall(text) for k in group.split(",") if k.strip() and k.strip() != "*"}
    aliases = record.get("citation_aliases", {})
    rows = {r["citation_key"] for r in payload["bibtex"]}
    words = prose_words(text)
    found_text = " ".join((e.get("content") or "") for e in tree)
    found = {w for w in words if w in found_text}
    return dict(arxiv_id=record.get("arxiv_id"), version=record["version"],
                headings_source=len(headings), headings_tree=kinds.get("heading", 0),
                display_source=len(DISPLAY.findall(text)), display_tree=kinds.get("block_formula", 0),
                floats_source=len(FLOAT.findall(text)), floats_tree=kinds.get("figure", 0) + sum(1 for e in tree if e["kind"] == "component" and e.get("content") == "algorithm"),
                citations_source=len(keys), citations_resolved=sum(1 for k in keys if aliases.get(k) in rows),
                words_source=len(words), words_found=len(found),
                word_recall=(len(found) / len(words)) if words else None)


def summarize(rows):
    def agreement(a, b):
        return dict(numerator=sum(1 for r in rows if r[a] == r[b]), denominator=len(rows),
                    value=(sum(1 for r in rows if r[a] == r[b]) / len(rows)) if rows else None)
    cited = sum(r["citations_source"] for r in rows)
    resolved = sum(r["citations_resolved"] for r in rows)
    recalls = sorted(r["word_recall"] for r in rows if r["word_recall"] is not None)
    return dict(
        sampled_versions=len(rows),
        headings_exact_agreement=agreement("headings_source", "headings_tree"),
        display_math_exact_agreement=agreement("display_source", "display_tree"),
        floats_exact_agreement=agreement("floats_source", "floats_tree"),
        citation_keys_resolved=dict(numerator=resolved, denominator=cited, value=(resolved / cited) if cited else None),
        word_recall_median=recalls[len(recalls) // 2] if recalls else None,
        word_recall_min=recalls[0] if recalls else None,
        note="Agreement with independent regex counts; not human-labelled ground truth.",
    )


def review_sheet(rows):
    lines = ["# Phiếu rà soát M2", "",
             "Mỗi dòng là một phiên bản có số đếm từ nguồn khác số trong cây. Người rà mở tệp nguồn,",
             "ghi `parser` nếu cây đúng, `nguồn` nếu đếm regex đúng, `cả hai sai` nếu cả hai sai.", "",
             "| arXiv | v | Mục | Nguồn | Cây | Kết luận |", "|---|---|---|---|---|---|"]
    for r in rows:
        for label, a, b in (("tiêu đề", "headings_source", "headings_tree"),
                            ("công thức khối", "display_source", "display_tree"),
                            ("hình/bảng", "floats_source", "floats_tree"),
                            ("trích dẫn tra được", "citations_source", "citations_resolved")):
            if r[a] != r[b]:
                lines.append(f"| {r['arxiv_id']} | {r['version']} | {label} | {r[a]} | {r[b]} | |")
    return "\n".join(lines) + "\n"


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--checkpoints", nargs="+", required=True, help="directories searched for papers/*/result.json")
    parser.add_argument("--corpus", nargs="+", required=True, help="extracted M1 corpus directories (<paper>/vN/)")
    parser.add_argument("--sample", type=int, default=60)
    parser.add_argument("--seed", type=int, default=20261204)
    parser.add_argument("--output", required=True)
    args = parser.parse_args(argv)
    folders = {p.name: p for root in args.corpus for p in Path(root).iterdir() if p.is_dir()}
    candidates = []
    for root in args.checkpoints:
        for path in sorted(Path(root).rglob("papers/*/result.json")):
            folder = path.parent.name
            if folder not in folders:
                continue
            payload = json.loads(path.read_text(encoding="utf8"))["payload"]
            for record in payload["versions"]:
                if record["status"] == "success":
                    candidates.append((path, folder, record["version"]))
    chosen = sorted(random.Random(args.seed).sample(candidates, min(args.sample, len(candidates))))
    rows = []
    for path, folder, version in chosen:
        payload = json.loads(path.read_text(encoding="utf8"))["payload"]
        record = next(r for r in payload["versions"] if r["version"] == version)
        record = dict(record, arxiv_id=record.get("arxiv_id") or payload["elements"][0]["arxiv_id"])
        rows.append(check(payload, record, folders[folder] / f"v{version}"))
    out = Path(args.output)
    out.mkdir(parents=True, exist_ok=True)
    with (out / "accuracy_versions.csv").open("w", newline="", encoding="utf8") as stream:
        writer = csv.DictWriter(stream, fieldnames=FIELDS)
        writer.writeheader()
        writer.writerows(rows)
    summary = dict(summarize(rows), seed=args.seed, candidates=len(candidates))
    (out / "accuracy_summary.json").write_text(json.dumps(summary, indent=2, ensure_ascii=False) + "\n", encoding="utf8")
    (out / "review_sheet.md").write_text(review_sheet(rows), encoding="utf8")
    print(json.dumps(summary, ensure_ascii=False))


if __name__ == "__main__":
    main()
