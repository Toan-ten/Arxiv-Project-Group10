"""Kiểm định BBL/bibitem ngoại tuyến, chỉ đọc nguồn và bảng M2.

Chạy: python -m scripts.audit_m2_bibliography --corpus INPUT_DIR
      --bibtex bibtex.parquet --outcomes version_outcomes.json --output audit.json

LOST cần bằng chứng trường trong nguồn; ABSENT chỉ dùng cho trường có nhãn
hoặc mẫu bỏ trường đã nhận diện. REVIEW giữ các ca chưa đủ bằng chứng, không
được tính như ABSENT. Các số đo theo entry nguồn (có thể lặp qua phiên bản)
và theo dòng bảng được ghi riêng. Công cụ không xác nhận đường biên dịch:
BBL không liên kết/BBL của tài liệu phụ vẫn nằm trong kiểm kê nguồn.
"""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
import hashlib
import json
from pathlib import Path, PurePosixPath
import re
import subprocess
import tarfile
from typing import Iterator
import unicodedata

from src.m2.bbl_thebibliography import parse_bbl, parse_bibitems
from src.m2.latex import ParseError, group, skip_space, strip_comments

FIELDS = ("title", "authors", "year")
YEAR = r"(?:18|19|20)\d{2}"
FORMATTING = re.compile(r"\\[A-Za-z@]+")


def formatting_outside_math(value: str | None) -> list[str]:
    """Giữ số đo legacy riêng; ký hiệu toán hợp lệ không phải lỗi định dạng."""
    prose = re.sub(r"(?<!\\)\$[^$]*(?<!\\)\$", "", value or "")
    formatting = {"emph", "textit", "textbf", "textrm", "textsf", "texttt", "textsc", "underline", "mbox", "mathrm", "path", "pathdoi", "textnormal", "enquote", "hbox", "BIBforeignlanguage", "uppercase", "color", "it", "em", "rm", "bf", "sf", "tt", "sc", "normalfont", "itshape", "bfseries", "small", "footnotesize", "protect", "tiny", "scriptsize", "normalsize", "raisebox", "hspace", "ttfamily", "rmfamily", "sffamily", "slshape", "scshape", "upshape", "mdseries"}
    tokens = [name for name in re.findall(r"\\([A-Za-z@]+)", prose) if name in formatting]
    tokens.extend(re.findall(r"\\(?:mathrm|mathbf|mathit|mathsf|mathtt|mathnormal|mathcal|mathbb)[A-Za-z]+", value or ""))
    return tokens


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def fingerprint(path: Path) -> dict:
    hasher = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            hasher.update(block)
    return {"path": str(path.resolve()), "bytes": path.stat().st_size,
            "sha256": hasher.hexdigest()}


def archive_files(path: Path) -> Iterator[tuple[str, bytes]]:
    """Đọc tar tuần tự, không giải nén và không đi theo liên kết."""
    with tarfile.open(path, "r|gz") as archive:
        for member in archive:
            name = PurePosixPath(member.name)
            if name.is_absolute() or ".." in name.parts:
                raise ValueError(f"Đường dẫn tar không an toàn: {member.name}")
            if member.issym() or member.islnk():
                raise ValueError(f"Liên kết trong tar: {member.name}")
            if not member.isfile() or name.suffix.lower() not in {".tex", ".bib", ".bbl"}:
                continue
            stream = archive.extractfile(member)
            assert stream is not None
            with stream:
                yield member.name, stream.read()


def scan_corpus(paths: list[Path]) -> tuple[dict, list[dict]]:
    """Kiểm kê phiên bản và lấy BBL/thebibliography, giữ hash nguồn gốc."""
    versions, documents, seen = {}, [], set()
    for path in paths:
        for name, data in archive_files(path):
            parts = PurePosixPath(name).parts
            if len(parts) < 3 or not re.fullmatch(r"v\d+", parts[1]):
                continue
            identity = (parts[0], parts[1], "/".join(parts[2:]))
            if identity in seen:
                raise ValueError(f"Nguồn lặp giữa các tar: {name}")
            seen.add(identity)
            aid, version = parts[0].replace("-", "."), int(parts[1][1:])
            record = versions.setdefault((aid, version), dict(tex=0, bib=0, bbl=0, inline=False))
            suffix = PurePosixPath(name).suffix.lower()
            record[suffix[1:]] += 1
            if suffix == ".bib":
                continue
            text = data.decode("utf-8", errors="replace")
            if suffix == ".tex" and not re.search(r"\\begin\s*\{thebibliography\}", text):
                continue
            base = dict(arxiv_id=aid, version=version, archive=path.name,
                        path=name, sha256=digest(data), decoding_replacement="\ufffd" in text)
            if suffix == ".bbl":
                documents.append(dict(base, kind="bbl", text=text))
                continue
            try:
                cleaned = strip_comments(text)
            except ParseError as exc:
                # Lỗi thân TeX không được làm dừng kiểm kê BBL của phiên bản.
                record.setdefault("scan_warnings", []).append(dict(path=name, error=str(exc)))
                cleaned = re.sub(r"(?<!\\)%[^\n]*", "", text)
            starts = list(re.finditer(r"\\begin\s*\{thebibliography\}", cleaned))
            if starts:
                record["inline"] = True
            blocks = list(re.finditer(
                r"\\begin\s*\{thebibliography\}[\s\S]*?\\end\s*\{thebibliography\}", cleaned))
            if len(starts) != len(blocks):
                record.setdefault("scan_warnings", []).append(dict(
                    path=name, error="thebibliography không có ranh giới đóng khớp"))
            for index, match in enumerate(blocks):
                documents.append(dict(base, kind="inline", block=index, text=match[0]))
    return versions, documents


def command_arguments(raw: str, name: str, arity: int) -> list[list[str]]:
    """Đọc đối số cân bằng, độc lập với bộ gán trường của parser."""
    values = []
    for match in re.finditer(r"\\" + re.escape(name) + r"\b", raw):
        pos, args = match.end(), []
        try:
            for _ in range(arity):
                value, pos = group(raw, skip_space(raw, pos))
                args.append(value)
        except ParseError:
            continue
        values.append(args)
    return values


def quoted_title(raw: str) -> re.Match | None:
    """Chỉ nhận title trích dẫn có tiền tố tác giả và hậu tố venue kiểu IEEE."""
    match = re.search(r"``([\s\S]+?)''|“([\s\S]+?)”", raw)
    if match:
        depth, cursor = 0, 0
        while cursor < match.start():
            if raw[cursor] == "\\":
                token = re.match(r"\\(?:[A-Za-z@]+|.)", raw[cursor:], re.S)
                cursor += len(token[0]) if token else 1
                continue
            depth += int(raw[cursor] == "{") - int(raw[cursor] == "}")
            cursor += 1
        if depth:
            return None
    if not match or not raw[:match.start()].strip(" ,\n"):
        return None
    prefix, suffix = raw[:match.start()], raw[match.end():]
    if re.search(r"\\(?:bibinfo|bibfield|href|newblock)\b", prefix):
        return None
    if not re.match(r"\s*,?\s*(?:in\b|\\(?:emph|textit)\b|\{\\em\b)", suffix, re.I):
        return None
    return match


def source_evidence(raw: str, entry: dict | None = None) -> dict:
    """Nhận diện bằng chứng mà không sửa hay suy metadata từ ID/key."""
    evidence = {}

    def put(field: str, value: str, method: str) -> None:
        if re.sub(r"[{}\s]", "", value):
            if field == "year" and not re.fullmatch(YEAR, value.strip()):
                return  # Năm khoảng/n.d. không chứng minh một giá trị integer bị mất.
            evidence.setdefault(field, dict(source=value, method=method))

    labels = command_arguments(raw, "bibinfo", 2)
    for label, value in labels:
        if label in {"title", "year", "author", "person"}:
            put("authors" if label in {"author", "person"} else label, value, "bibinfo")
    for name, field in (("batitle", "title"), ("showarticletitle", "title"),
                        ("APACrefatitle", "title"), ("APACrefbtitle", "title"), ("bctitle", "title"), ("btitle", "title"), ("bauthor", "authors"),
                        ("byear", "year"), ("APACrefYearMonthDay", "year"), ("APACrefYear", "year")):
        for args in command_arguments(raw, name, 1):
            put(field, args[0], name)
    apa = bool(re.search(r"\\APAC[A-Za-z]+\b", raw))
    if apa:
        for match in re.finditer(r"\\begin\s*\{APACrefauthors\}([\s\S]*?)\\end\s*\{APACrefauthors\}", raw):
            put("authors", match[1], "apa_author_environment")
    for label, value in command_arguments(raw, "field", 2):
        if label in {"title", "year"}:
            put(label, value, "biblatex_field")
    names = command_arguments(raw, "name", 4)
    for label, count, _, value in names:
        if label == "author" and count != "0":
            put("authors", value, "biblatex_name")
    quote = quoted_title(raw)
    if quote and quote.start() > 0:
        put("title", quote[1] or quote[2], "rendered_quote")
        prefix = raw[:quote.start()].strip(" ,\n")
        if prefix:
            put("authors", prefix, "prefix_before_quote")
    # AMSRefs/Harvard có trường ngày tường minh; không lấy năm của hội nghị/erratum.
    if re.match(r"\s*\\bib\s*\{", raw):
        for match in re.finditer(r"\b(author|title|year|date)\s*=\s*(?=\{)", raw):
            try:
                value, _ = group(raw, match.end())
            except ParseError:
                continue
            label = match[1]
            if label == "date" and re.fullmatch(r"\d{4}(?:-\d{2}(?:-\d{2})?)?", value):
                put("year", value[:4], "amsrefs_date")
            else:
                put("authors" if label == "author" else label, value, "amsrefs_label")
    harvard = command_arguments(raw, "harvarditem", 3)
    if harvard:
        put("authors", harvard[0][0], "harvard_label")
        put("year", harvard[0][1], "harvard_label")
    blocks = re.split(r"\\newblock\b", raw)
    dated = re.fullmatch(r"(.+?)\s+\(((?:18|19|20)\d{2})(?:[a-z]|\{?\\natexlab\{[A-Za-z]\}\}?)?\)\s+(.+)", blocks[0].strip(), re.S)
    if dated and not re.search(r"\d|\\(?:href|url)\b|``|''", dated[1]):
        put("authors", dated[1], "author_year_prefix")
        if len(blocks) >= 2:
            put("title", dated[3].strip(" .\n"), "author_year_title")
    elif len(blocks) >= 2 and not apa:
        first = blocks[0].strip(" .\n")
        if not re.search(YEAR, first):
            put("authors", first, "newblock_prefix")
        elif re.search(YEAR + r"(?:[a-z]|\{?\\natexlab\{[A-Za-z]\}\}?)?\)?\.?\s*$", first):
            put("authors", first, "newblock_prefix")
        second = blocks[1].strip()
        displayed = re.sub(r"\\(?:textit|emph)\s*\{([^{}]*)\}", r"\1", second)
        displayed = re.sub(r"\{(DOI|doi)\}", r"\1", displayed)
        metadata = re.match(r"\\(?:url|href|path|pathdoi|doi|doarXiv|urlprefix)\b|In\s+\\?emph\b|arxiv\s+preprint\b|(?:arxiv|doi|URL)\s*:|available\s+(?:at|online)\b", displayed, re.I)
        labelled_container = bool(re.search(r"\\bibinfo\s*\{", raw) and not re.search(r"\\bibinfo\s*\{title\}", raw))
        if second and "authors" in evidence and not metadata and not labelled_container and not re.fullmatch(r"[\d\W]+", second):
            title_source = re.sub(r",\s*(?:(?:January|February|March|April|May|June|July|August|September|October|November|December)\s+)?" + YEAR + r"(?:[a-z]|\{?\\natexlab\{[A-Za-z]\}\}?)?\.?\s*$", "", second)
            put("title", title_source.strip(" .\n"), "newblock_title")
    # Che trên chuỗi gốc, độc lập với giá trị do parser trả về.
    masked = list(raw)
    patterns = [r"\b(?:accessed|retrieved|visited|access\s+date)\b[^\n]*", r"\b(?:pp?\.|pages?)\s*\d+\s*(?:--|–|-)\s*\d+", r"\b(?:pp?\.|pages?)\s*\d+",
                r"https?://[^\s{}]+|10\.\d{4,9}/[^\s{}]+", r"(?:arXiv\s*:\s*)?\b\d{4}\.\d{4,5}(?:v\d+)?",
                r"\b(?:ISBN(?:-1[03])?|ISSN)\s*:?\s*[\dX][\dX\s,;-]*[\dX]",
                r"\b(?:vol(?:ume)?\.?|no\.|number|issue)\s*\d+", r"\b\d+\s*(?:--|–|-)\s*\d+\b",
                r"\\(?:aj|apj|apjl|apjs|aap|mnras)\b\s*,\s*\d+(?:\s*,\s*\d+)?"]
    for pattern in patterns:
        for match in re.finditer(pattern, raw, re.I):
            masked[match.start():match.end()] = " " * (match.end()-match.start())
    title = evidence.get("title", {}).get("source")
    if title and (start := raw.find(title)) >= 0:
        masked[start:start+len(title)] = " "*len(title)
    masked = "".join(masked)
    years = list(re.finditer(r"(?<![\w./])(" + YEAR + r")(?!\d|[./:]\d|-)", masked))
    credible = [m for m in years if re.search(r"[,(]\s*$", masked[:m.start()])
                or re.match(r"(?:[a-z]|\{?\\natexlab\{[A-Za-z]\}\}?)?\)?[.,\s]*(?:\\(?:BibitemShut|endbibitem)|$)", masked[m.end():])]
    unique = {m[1] for m in years}
    labelled_date = any(label == "year" for label, _ in labels)
    structured = bool(command_arguments(raw, "field", 2))
    if len(unique) == 1 and "year" not in evidence and not structured and not labelled_date and not apa:
        put("year", unique.pop(), "publication_year_context")
    if entry:
        for field in FIELDS:
            if entry.get(field) not in (None, "", []):
                evidence.setdefault(field, dict(source=entry[field], method="parser_value"))
    return evidence


def classify_missing(raw: str, field: str, evidence: dict, entry: dict | None = None) -> dict:
    """Phân biệt mất trường, nguồn vắng trường và trường cần rà soát."""
    if field == "year" and field not in evidence:
        labelled_years = [v for label,v in command_arguments(raw,"bibinfo",2) + command_arguments(raw,"field",2) if label=="year"]
        if any(v.strip() and not re.fullmatch(r"(?i)n\.?d\.?|unknown",v.strip()) for v in labelled_years):
            return dict(classification="REVIEW",method="non_integer_source_year",source=labelled_years)
    if field in evidence:
        if "\ufffd" in str(evidence[field]["source"]):
            return dict(classification="REVIEW", method="decoding_replacement", source=evidence[field]["source"])
        return dict(classification="LOST", **evidence[field])
    if field == "title" and any(label == "booktitle" for label, _ in command_arguments(raw, "bibinfo", 2) + command_arguments(raw, "field", 2)):
        return dict(classification="REVIEW", method="booktitle_role_unverified", source=None)
    structured = bool(re.search(r"\\(?:field|name)\s*\{", raw))
    labelled = bool(command_arguments(raw, "bibinfo", 2))
    if structured or labelled:
        return dict(classification="ABSENT", method="no_source_label", source=None)
    # AAS chỉ in tác giả, năm, journal; không có vùng tiêu đề trong mẫu này.
    if field == "title" and re.search(r"\\(?:aj|apj|apjl|apjs|aap|mnras)\b", raw):
        return dict(classification="ABSENT", method="aas_omitted_title", source=None)
    return dict(classification="REVIEW", method="unrecognized_or_ambiguous_source", source=None)


def norm(value: str | None) -> str:
    return re.sub(r"\W+", "", unicodedata.normalize("NFKC", value or "").casefold())


def match_row(entry: dict, rows: list[dict], aliases: dict | None = None) -> tuple[dict | None, str]:
    """Ưu tiên alias đúng phiên bản, sau đó key và bằng chứng định danh duy nhất."""
    key = (aliases or {}).get(entry["key"], entry["key"])
    exact = [r for r in rows if r["citation_key"] == key]
    if len(exact) == 1:
        return exact[0], "version_alias" if key != entry["key"] else "key"
    candidates = []
    for row in rows:
        doi = norm(entry.get("doi"))
        same_doi = doi and doi == norm(row.get("doi"))
        same_metadata = (entry.get("title") and entry.get("authors")
                         and norm(entry["title"]) == norm(row.get("title"))
                         and norm(" ".join(entry["authors"])) == norm(" ".join(row.get("authors") or [])))
        if same_doi or same_metadata:
            candidates.append(row)
    if len(candidates) == 1:
        return candidates[0], "identity_candidate"
    return None, "ambiguous_identity" if candidates else "unmatched"


def raw_items(text: str) -> list[dict]:
    """Chỉ kiểm kê marker khi BBL bị từ chối; không chứng nhận entry hợp lệ."""
    try:
        cleaned = strip_comments(text)
    except ParseError:
        cleaned = re.sub(r"(?<!\\)%[^\n]*", "", text)
    matches = list(re.finditer(r"\\bibitem\s*(?:\[[\s\S]*?\]\s*)?\{([^{}]+)\}", cleaned))
    return [dict(key=m[1], raw=cleaned[m.end():matches[i + 1].start() if i + 1 < len(matches) else len(cleaned)])
            for i, m in enumerate(matches)]


def outcomes_with_aliases(outcomes: list[dict], rows: list[dict], checkpoints: list[Path]) -> list[dict]:
    """Khôi phục alias từ checkpoint có checksum và dòng bảng khớp hoàn toàn.

    Không suy alias từ DOI/title. Bản xuất coverage cũ chỉ giữ trạng thái;
    checkpoint theo bài giữ mapping nguồn thật, không sửa các tệp đầu vào.
    """
    result = [dict(row, citation_aliases=dict(row.get("citation_aliases") or {})) for row in outcomes]
    by_version = {(r["arxiv_id"], int(str(r["version"]).removeprefix("v"))): r for r in result}
    table = {(r["arxiv_id"], r["citation_key"]): r for r in rows}
    for path in checkpoints:
        envelope = json.loads(path.read_text(encoding="utf-8"))
        payload = envelope["payload"]
        encoded = json.dumps(payload, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False).encode("utf-8")
        if digest(encoded) != envelope["sha256"]:
            raise ValueError(f"Checkpoint checksum mismatch: {path}")
        checkpoint_rows = {(r["arxiv_id"], r["citation_key"]): r for r in payload["bibtex"]}
        for version in payload["versions"]:
            identity = (version["arxiv_id"], int(str(version["version"]).removeprefix("v")))
            outcome = by_version.get(identity)
            if outcome is None:
                continue
            if outcome["status"] != version["status"]:
                raise ValueError(f"Checkpoint version status mismatch: {identity}")
            source_keys = {e["key"] for e in version.get("bibliography_evidence", [])}
            for key, canonical in (version.get("citation_aliases") or {}).items():
                row_key = (identity[0], canonical)
                if key not in source_keys or row_key not in table or checkpoint_rows.get(row_key) != table[row_key]:
                    raise ValueError(f"Checkpoint alias lacks matching source/table evidence: {identity}, {key}")
                old = outcome["citation_aliases"].get(key)
                if old is not None and old != canonical:
                    raise ValueError(f"Conflicting checkpoint alias: {identity}, {key}")
                outcome["citation_aliases"][key] = canonical
    return result


def audit(versions: dict, documents: list[dict], rows: list[dict], outcomes: list[dict]) -> dict:
    """Đếm sáu nhóm lỗi, giữ chi tiết để truy vết từng trường bị thiếu."""
    by_paper = defaultdict(list)
    for row in rows:
        by_paper[row["arxiv_id"]].append(row)
    outcome_map = {}
    for row in outcomes:
        identity = (row["arxiv_id"], int(str(row["version"]).removeprefix("v")))
        if identity in outcome_map:
            raise ValueError(f"Trạng thái phiên bản lặp: {identity}")
        outcome_map[identity] = row
    group_a = {key for key, v in versions.items() if v["bbl"] and not v["bib"] and not v["inline"]}
    files, missing, wrong_years, commands, gaps, quote_losses, bibinfo_losses = [], [], [], [], [], [], []
    counts = Counter()
    table_wrong_years, table_quote_losses = {}, set()
    readable_a, seen_table_fields = set(), set()
    for document in documents:
        aid, version = document["arxiv_id"], document["version"]
        identity = (aid, version)
        status = outcome_map.get(identity, {}).get("status", "unrecorded")
        ref = {k: v for k, v in document.items() if k != "text"}
        try:
            entries = (parse_bbl(document["text"], enriched=True) if document["kind"] == "bbl"
                       else parse_bibitems(re.sub(r"\\end\s*\{thebibliography\}\s*$", "", document["text"]), enriched=True))
            files.append(dict(ref, status="readable", entries=len(entries)))
            if document["kind"] == "bbl":
                counts["bbl_readable"] += 1
                if identity in group_a:
                    readable_a.add(identity)
        except (ParseError, UnicodeError, ValueError) as exc:
            files.append(dict(ref, status="parse_error", error=f"{type(exc).__name__}: {exc}"))
            counts[document["kind"] + "_unreadable"] += 1
            # Không đánh đồng marker trong file bị chặn với mục bibliography tĩnh.
            for item in raw_items(document["text"]):
                evidence = source_evidence(item["raw"])
                for field in FIELDS:
                    missing.append(dict(ref, key=item["key"], field=field, scope="blocked_source",
                                        classification="REVIEW", method="bbl_unreadable",
                                        candidate_evidence=evidence.get(field)))
            continue
        counts["source_entries"] += len(entries)
        for entry in entries:
            raw = entry["raw"]
            evidence = source_evidence(raw, entry)
            eref = dict(ref, key=entry["key"], raw_sha256=digest(raw.encode()), version_status=status)
            for field in FIELDS:
                if entry.get(field) in (None, "", []):
                    missing.append(dict(eref, field=field, scope="source_parser",
                                        **classify_missing(raw, field, evidence, entry)))
            quote = quoted_title(raw)
            if quote and not entry.get("title"):
                quote_losses.append(eref)
            if re.search(r"\\bibinfo\s*\{title\}", raw) and not entry.get("title"):
                bibinfo_losses.append(eref)
            year_evidence = evidence.get("year", {})
            expected = str(year_evidence.get("source", "")).strip()
            if (entry.get("year") is not None and re.fullmatch(YEAR, expected)
                    and year_evidence.get("method") != "parser_value"
                    and entry["year"] != int(expected)):
                arxiv_prefix = bool(re.search(r"(?:arXiv\s*:\s*|arxiv\.org/abs/)" + str(entry["year"]) + r"\.\d+", raw, re.I))
                wrong_years.append(dict(eref, actual=entry["year"], expected=int(expected),
                                        method=year_evidence["method"], arxiv_prefix=arxiv_prefix))
            if entry.get("title") and FORMATTING.search(entry["title"]):
                commands.append(dict(eref, title=entry["title"],
                                     commands=FORMATTING.findall(entry["title"])))
            row, method = match_row(entry, by_paper[aid], outcome_map.get(identity, {}).get("citation_aliases"))
            if status == "success" and not any(r["citation_key"] == entry["key"] for r in by_paper[aid]):
                gaps.append(dict(eref, resolution=method, candidate_key=row["citation_key"] if row else None))
            if row is not None:
                table_key = (aid, row["citation_key"])
                if quote and not row.get("title"):
                    table_quote_losses.add(table_key)
                if (row.get("year") is not None and re.fullmatch(YEAR, expected)
                        and year_evidence.get("method") != "parser_value"
                        and row["year"] != int(expected)):
                    table_wrong_years.setdefault(table_key, dict(eref,
                        canonical_key=row["citation_key"], actual=row["year"], expected=int(expected)))
                for field in FIELDS:
                    table_identity = (aid, row["citation_key"], field)
                    if row.get(field) in (None, "", []):
                        seen_table_fields.add(table_identity)
                        missing.append(dict(eref, field=field, scope="table_source_occurrence",
                                            canonical_key=row["citation_key"], match_method=method,
                                            **classify_missing(raw, field, evidence, entry)))
            else:
                for field in FIELDS:
                    missing.append(dict(eref, field=field, scope="table_unmatched_source",
                        classification="REVIEW", method="retention_or_alias_unverified",
                        candidate_evidence=evidence.get(field), match_method=method))
    papers_a = {aid for aid, _ in group_a}
    no_rows = {aid for aid in papers_a if not by_paper[aid]}
    classification_counts = {}
    for scope in ("source_parser", "table_source_occurrence", "table_unmatched_source", "blocked_source"):
        scope_counts = Counter(m["classification"] for m in missing if m["scope"] == scope)
        classification_counts[scope] = {name: scope_counts[name] for name in ("LOST", "ABSENT", "REVIEW")}
    return dict(
        schema_version=1,
        scope=dict(versions=len(versions), documents=len(documents), table_rows=len(rows),
                   group_a_versions=len(group_a), group_a_papers=len(papers_a),
                   source_entries=counts["source_entries"], table_missing_fields_with_source=len(seen_table_fields)),
        metrics={
            "1_body_error_bibliography_loss": dict(papers_without_rows=len(no_rows),
                papers_without_rows_readable_bbl=len({aid for aid, _ in readable_a} & no_rows),
                versions_parse_error_readable_bbl=sum(outcome_map.get(k, {}).get("status") == "parse_error" for k in readable_a),
                paper_ids=sorted(no_rows)),
            "2_quoted_title_loss": dict(source_entries=len(quote_losses),
                success_source_entries=sum(e["version_status"] == "success" for e in quote_losses),
                bbl_success_source_entries=sum(e["version_status"] == "success" and e["kind"] == "bbl" for e in quote_losses),
                table_rows=len(table_quote_losses), entries=quote_losses),
            "3_wrong_year": dict(source_entries=len(wrong_years), entries=wrong_years,
                bbl_source_entries=sum(e["kind"] == "bbl" for e in wrong_years),
                bbl_arxiv_prefix_entries=sum(e["kind"] == "bbl" and e["arxiv_prefix"] for e in wrong_years),
                table_rows=len(table_wrong_years), table_entries=list(table_wrong_years.values())),
            "4_title_latex_commands": dict(source_entries=len(commands), entries=commands,
                bbl_source_entries=sum(e["kind"] == "bbl" for e in commands),
                formatting_outside_math_source_entries=sum(bool(formatting_outside_math(e["title"])) for e in commands),
                formatting_outside_math_table_rows=sum(bool(formatting_outside_math(r.get("title"))) for r in rows),
                table_rows=sum(bool(r.get("title") and FORMATTING.search(r["title"])) for r in rows)),
            "5_bbl_unreadable": dict(files=counts["bbl_unreadable"], readable=counts["bbl_readable"]),
            "6_bibinfo_and_keys": dict(bibinfo_title_missing=len(bibinfo_losses),
                success_keys_not_literal=len(gaps),
                bbl_success_keys_not_literal=sum(e["kind"] == "bbl" for e in gaps),
                bbl_verified_aliases=sum(e["kind"] == "bbl" and e["resolution"] == "version_alias" for e in gaps),
                bbl_unresolved_keys=sum(e["kind"] == "bbl" and e["resolution"] in {"unmatched", "ambiguous_identity"} for e in gaps),
                unresolved_keys=sum(g["resolution"] in {"unmatched", "ambiguous_identity"} for g in gaps),
                bibinfo_entries=bibinfo_losses, keys=gaps)},
        missing_field_counts=classification_counts, missing_fields=missing, files=files,
        scan_warnings=[dict(arxiv_id=aid, version=version, **warning)
                       for (aid, version), value in versions.items()
                       for warning in value.get("scan_warnings", [])],
        limitations=[
            "REVIEW không phải ABSENT; nguồn mơ hồ hoặc BBL bị chặn cần rà soát.",
            "Đếm entry nguồn theo file/phiên bản; không phải dòng bibtex đã dedup.",
            "Không xác minh đường biên dịch; inline/BBL có thể thuộc tài liệu phụ.",
            "Key vắng trực tiếp có thể là alias; identity_candidate chưa chứng minh alias.",
            "Các dòng bảng không có nguồn BBL/bibitem khớp nằm ngoài phân loại trường.",
            "Lệnh trong title là tín hiệu rà soát, có thể là ký hiệu toán mang nội dung."])


def main(argv: list[str] | None = None) -> int:
    """Đọc đầu vào bất biến và ghi một JSON kiểm định mới."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--corpus", type=Path, required=True)
    parser.add_argument("--bibtex", type=Path, required=True)
    parser.add_argument("--outcomes", type=Path, required=True)
    parser.add_argument("--alias-checkpoint", type=Path, action="append", default=[],
                        help="result.json theo bài có checksum; có thể lặp để kiểm alias của coverage cũ")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args(argv)
    paths = sorted(args.corpus.glob("cohort_*_corpus.tar.gz")) if args.corpus.is_dir() else [args.corpus]
    if not paths:
        parser.error("Không tìm thấy corpus tar")
    for source in [args.corpus, args.bibtex.parent, args.outcomes.parent]:
        if args.output.resolve().is_relative_to(source.resolve()):
            parser.error("Output phải nằm ngoài thư mục đầu vào")
    if args.output.exists():
        parser.error("Output đã tồn tại; chọn tên mới để giữ bằng chứng")
    import pyarrow.parquet as pq
    versions, documents = scan_corpus(paths)
    rows = pq.read_table(args.bibtex).to_pylist()
    outcomes = outcomes_with_aliases(json.loads(args.outcomes.read_text(encoding="utf-8")),
                                    rows, args.alias_checkpoint)
    result = audit(versions, documents, rows, outcomes)
    code = subprocess.run(["git", "rev-parse", "HEAD"], cwd=Path(__file__).resolve().parents[1],
                          capture_output=True, text=True, check=True).stdout.strip()
    result["provenance"] = dict(code_commit=code, audit_sha256=digest(Path(__file__).read_bytes()),
        parser_sources={p.name: digest(p.read_bytes()) for p in sorted(
            (Path(__file__).resolve().parents[1] / "src/m2").glob("*.py"))},
        corpus=[fingerprint(p) for p in paths], bibtex=fingerprint(args.bibtex), outcomes=fingerprint(args.outcomes),
        alias_checkpoints=[fingerprint(p) for p in args.alias_checkpoint],
        table_parser_commits=sorted({o.get("parser_commit", "unknown") for o in json.loads(args.outcomes.read_text())}))
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open("x", encoding="utf-8") as stream:
        json.dump(result, stream, ensure_ascii=False, indent=2)
        stream.write("\n")
    print(json.dumps({"scope": result["scope"], "missing_field_counts": result["missing_field_counts"],
                      "output": str(args.output)}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
