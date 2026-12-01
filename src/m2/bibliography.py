"""Đọc BibTeX gốc và hợp nhất trường/bí danh trong cùng một publication."""
from __future__ import annotations

import hashlib
import re
import unicodedata

from .latex import ParseError, group, normalize, skip_space
from .bbl_fields import _value, _entry


FIELDS = ("title", "authors", "year", "doi", "journal", "url")


def parse_bibtex(text, strings=None):
    entries, pos = [], 0
    strings = {} if strings is None else strings
    while True:
        m = re.search(r"@([A-Za-z]+)\s*([{(])", text[pos:])
        if not m:
            break
        absolute_start = pos + m.start()
        line_start = text.rfind("\n", 0, absolute_start) + 1
        if "%" in text[line_start:absolute_start]:
            newline = text.find("\n", absolute_start)
            if newline < 0:
                break
            pos = newline + 1
            continue
        typ = m[1].lower()
        opening = pos + m.end() - 1
        body, pos = group(text, opening, m[2], "}" if m[2] == "{" else ")")
        if typ in {"comment", "preamble"}:
            continue
        if typ == "string":
            match = re.match(r"\s*([\w:.-]+)\s*=", body)
            if not match:
                raise ParseError("Invalid BibTeX @string")
            strings[match[1].lower()], _ = _value(body, match.end(), strings)
            continue
        if "," not in body:
            raise ParseError("BibTeX entry has no citation key separator")
        key, body = body.split(",", 1)
        key = key.strip()
        if not key or re.search(r"[\s{}\\]", key):
            raise ParseError("Unsafe/empty BibTeX citation key")
        fields, cursor = {}, 0
        while cursor < len(body):
            cursor = skip_space(body, cursor)
            if body[cursor:cursor + 1] == "%":
                newline = body.find("\n", cursor)
                cursor = len(body) if newline < 0 else newline + 1
                continue
            if body[cursor:cursor + 1] == ",":
                cursor += 1
                continue
            if cursor >= len(body):
                break
            match = re.match(r"([A-Za-z_][\w-]*)\s*=", body[cursor:])
            if not match:
                raise ParseError(f"Malformed BibTeX fields for {key}: {body[cursor:cursor+40]!r}")
            field = match[1].lower()
            value, cursor = _value(body, cursor + match.end(), strings)
            if field in fields and fields[field] != value:
                raise ParseError(f"Conflicting duplicate BibTeX field {key}.{field}")
            fields[field] = value
        entries.append(_entry(key, typ, fields, body, "bibtex"))
    # Resolve inherited metadata without dropping raw crossref evidence.
    by_key = {e["key"]: e for e in entries}
    for e in entries:
        parent = by_key.get(e["fields"].get("crossref"))
        if parent:
            for f, val in parent["fields"].items():
                if f != "crossref":
                    e["fields"].setdefault(f, val)
            e.update(_entry(e["key"], e["entry_type"], e["fields"], e["raw"], "bibtex"))
    return entries


def _norm(value):
    return re.sub(r"\W+", "", unicodedata.normalize("NFKC", value or "").casefold())


def _same(left, right):
    left_fields = left.get("_identity_fields", left)
    right_fields = right.get("_identity_fields", right)
    ld, rd = _norm(left_fields["doi"]), _norm(right_fields["doi"])
    if ld and rd:
        return ld == rd
    if (left_fields["title"] and right_fields["title"]
            and left_fields["authors"] and right_fields["authors"]):
        return (_norm(left_fields["title"]) == _norm(right_fields["title"])
                and _norm(" ".join(left_fields["authors"])) == _norm(" ".join(right_fields["authors"])))
    return left["provider"] == right["provider"] and normalize(left["raw"]) == normalize(right["raw"])


def unify(arxiv_id, per_version):
    """Stable first key, field union, explicit conflicts and per-version aliases."""
    canonical, aliases, conflicts = [], {}, []
    for version, entries in per_version.items():
        amap = aliases[version] = {}
        for e in entries:
            found = next((c for c in canonical if _same(c, e)), None)
            if found is None:
                found = dict(e)
                used = {c["key"] for c in canonical}
                if found["key"] in used:
                    found["key"] += "__" + hashlib.sha256(e["raw"].encode()).hexdigest()[:10]
                canonical.append(found)
            else:
                # Trường bổ sung không được đổi identity/alias của bản success.
                # Vẫn union bằng chứng cũ để các lần ghép tiếp theo giữ hành vi nền.
                if "_identity_fields" in found or "_identity_fields" in e:
                    identity = dict(found.get("_identity_fields", {
                        field: found[field] for field in FIELDS}))
                    observed = e.get("_identity_fields", e)
                    for field in FIELDS:
                        if identity[field] is None:
                            identity[field] = observed[field]
                    found["_identity_fields"] = identity
                for field in FIELDS:
                    if found[field] is None:
                        found[field] = e[field]
                    elif e[field] is not None and found[field] != e[field]:
                        conflicts.append(dict(citation_key=found["key"], field=field,
                                              kept=found[field], observed=e[field], version=version))
            if e["key"] in amap and amap[e["key"]] != found["key"]:
                raise ParseError(f"Ambiguous citation key within {version}: {e['key']}")
            amap[e["key"]] = found["key"]
    rows = [dict(arxiv_id=arxiv_id, citation_key=e["key"], entry_type=e["entry_type"],
                 **{f: e[f] for f in FIELDS}) for e in canonical]
    return rows, aliases, conflicts
