"""Đọc BibTeX gốc và hợp nhất trường/bí danh trong cùng một publication."""
from __future__ import annotations

import hashlib
import re
import unicodedata

from .latex import ParseError, group, normalize, skip_space
from .bbl_fields import FIELDS, _entry, plain


def bibtex_group(text, pos, opening="{", closing="}"):
    """BibTeX's own delimiter matching: every brace counts, backslash or not.

    ADR-005 fallback only. BibTeX does not treat ``\\}`` as an escaped brace, so
    ``{Temkin, H.\\}`` ends the field at that brace.
    """
    pos = skip_space(text, pos)
    if pos >= len(text) or text[pos] != opening:
        raise ParseError(f"Expected {opening!r} near {text[pos:pos + 70]!r}")
    depth, cursor = 0, pos + 1
    while cursor < len(text):
        char = text[cursor]
        if char == closing and depth == 0:
            return text[pos + 1:cursor], cursor + 1
        if char == "{":
            depth += 1
        elif char == "}":
            depth -= 1
            if depth < 0:
                raise ParseError("Unbalanced BibTeX braces")
        cursor += 1
    raise ParseError(f"Unclosed BibTeX entry near {text[pos:pos + 70]!r}")


def _value(text, pos, strings, unresolved_strings=None, string_dependencies=None, raw_braces=False):
    chunks = []
    while True:
        pos = skip_space(text, pos)
        if pos >= len(text):
            raise ParseError("Missing BibTeX field value")
        if text[pos] == "{":
            chunk, pos = (bibtex_group if raw_braces else group)(text, pos)
        elif text[pos] == '"':
            start, pos, depth = pos + 1, pos + 1, 0
            while pos < len(text):
                if text[pos] == "\\" and not raw_braces:
                    pos += 2
                    continue
                depth += int(text[pos] == "{") - int(text[pos] == "}")
                if text[pos] == '"' and depth == 0:
                    break
                pos += 1
            if pos >= len(text):
                raise ParseError("Unclosed BibTeX quoted value")
            chunk, pos = text[start:pos], pos + 1
        else:
            m = re.match(r"[^,#\s]+", text[pos:])
            if not m:
                raise ParseError("Invalid BibTeX value")
            token = m[0].lower()
            if (unresolved_strings is not None and token not in strings
                    and not re.fullmatch(r"[+-]?\d+(?:\.\d+)?", m[0])):
                unresolved_strings.add(token)
            if unresolved_strings is not None and string_dependencies is not None:
                unresolved_strings.update(string_dependencies.get(token, ()))
            chunk, pos = strings.get(token, m[0]), pos + len(m[0])
        chunks.append(chunk)
        pos = skip_space(text, pos)
        if text[pos:pos + 1] != "#":
            return "".join(chunks), pos
        pos += 1


def parse_bibtex(text, strings=None, *, unresolved_strings=None, resolution_state=None,
                 duplicate_conflicts=None, skipped_entries=None, raw_braces=False):
    # duplicate_conflicts (ADR-003): when a list is given, a conflicting repeated field
    # keeps its FIRST value, as BibTeX itself does ("I'm ignoring ... extra field"),
    # and the discarded value is appended there; by default the conflict refuses.
    # skipped_entries (ADR-005): when a list is given, an entry whose citation key
    # is missing, empty or unsafe is skipped and listed there, as BibTeX itself
    # does ("I'm skipping whatever remains of this entry"); by default it refuses.
    entries, pos = [], 0
    strings = {} if strings is None else strings
    # Working dependency evidence only; exported entries/schema stay unchanged.
    dependencies = resolution_state.setdefault("strings", {}) if resolution_state is not None else None
    entry_dependencies = resolution_state.setdefault("entries", {}) if resolution_state is not None else None
    field_dependencies = resolution_state.setdefault("entry_fields", {}) if resolution_state is not None else None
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
        body, pos = (bibtex_group if raw_braces else group)(text, opening, m[2], "}" if m[2] == "{" else ")")
        if typ in {"comment", "preamble"}:
            continue
        if typ == "string":
            match = re.match(r"\s*([\w:.-]+)\s*=", body)
            if not match:
                raise ParseError("Invalid BibTeX @string")
            unknown = set() if dependencies is not None else unresolved_strings
            strings[match[1].lower()], _ = _value(body, match.end(), strings, unknown, dependencies, raw_braces)
            if dependencies is not None:
                dependencies[match[1].lower()] = unknown
                if unresolved_strings is not None:
                    unresolved_strings.update(unknown)
            continue
        if "," not in body and skipped_entries is None:
            raise ParseError("BibTeX entry has no citation key separator")
        # BibTeX accepts "@misc{key}": a key closed by the entry delimiter, no fields.
        key, rest = body.split(",", 1) if "," in body else (body, "")
        key = key.strip()
        if not key or re.search(r"[\s{}\\]", key):
            if skipped_entries is not None:
                skipped_entries.append(dict(entry_type=typ, reason="unsafe_or_empty_key", text=body[:80]))
                continue
            raise ParseError("Unsafe/empty BibTeX citation key")
        body = rest
        fields, cursor = {}, 0
        unknown = set() if entry_dependencies is not None else unresolved_strings
        local_fields = {} if field_dependencies is not None else None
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
            field_unknown = set() if local_fields is not None else unknown
            value, cursor = _value(body, cursor + match.end(), strings, field_unknown, dependencies, raw_braces)
            if local_fields is not None:
                local_fields.setdefault(field, set()).update(field_unknown)
                unknown.update(field_unknown)
            if field in fields and fields[field] != value:
                if duplicate_conflicts is None:
                    raise ParseError(f"Conflicting duplicate BibTeX field {key}.{field}")
                duplicate_conflicts.append(dict(key=key, field=field, kept=fields[field], ignored=value))
                continue
            fields[field] = value
        entries.append(_entry(key, typ, fields, body, "bibtex"))
        if field_dependencies is not None:
            target = field_dependencies.setdefault(key, {})
            for field, values in local_fields.items():
                target.setdefault(field, set()).update(values)
        if entry_dependencies is not None:
            entry_dependencies.setdefault(key, set()).update(unknown)
            if unresolved_strings is not None:
                unresolved_strings.update(unknown)
    # Resolve inherited metadata without dropping raw crossref evidence.
    by_key = {e["key"]: e for e in entries}
    for e in entries:
        parent = by_key.get(e["fields"].get("crossref"))
        if parent:
            for f, val in parent["fields"].items():
                if f != "crossref":
                    if field_dependencies is not None and f not in e["fields"]:
                        field_dependencies[e["key"]][f] = set(field_dependencies.get(parent["key"], {}).get(f, ()))
                    e["fields"].setdefault(f, val)
            e.update(_entry(e["key"], e["entry_type"], e["fields"], e["raw"], "bibtex"))
    if entry_dependencies is not None:
        # Conservative dependency propagation for inherited fields. Cross-file
        # inheritance is not reconstructed here, so it cannot justify relaxing
        # a missing-library guard.
        for e in entries:
            parent_key = e["fields"].get("crossref")
            if parent_key and parent_key not in by_key:
                entry_dependencies[e["key"]].add("crossref-needs-evidence:" + parent_key)
        for _ in entries:
            changed = False
            for e in entries:
                parent_key = e["fields"].get("crossref")
                if parent_key in by_key:
                    previous = len(entry_dependencies[e["key"]])
                    entry_dependencies[e["key"]].update(entry_dependencies[parent_key])
                    changed |= previous != len(entry_dependencies[e["key"]])
            if not changed:
                break
    return entries


def _norm(value):
    return re.sub(r"\W+", "", unicodedata.normalize("NFKC", value or "").casefold())


def _r_package_release(entry):
    """Recognize explicit release evidence, never infer it from a key/year."""
    note = plain(entry.get("fields", {}).get("note") or "") or ""
    match = re.fullmatch(r"R package version\s+([0-9]+(?:\.[0-9]+)*(?:[-+][A-Za-z0-9][A-Za-z0-9.-]*)?)",
                         note, re.I)
    return match[1] if match else None


def _same(left, right):
    left_release, right_release = _r_package_release(left), _r_package_release(right)
    if left_release and right_release and left_release != right_release:
        # A package family/title (or shared concept DOI) does not identify an
        # exact release. Keep both cited artifacts and their source metadata.
        return False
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


# ADR-004: the same work written with different author/accent spellings.
_TEX_ACCENT = re.compile(r"\\[`'^\"~=.]\s*|\\[uvHtcdbrk](?![A-Za-z])\s*")
_TEX_LETTER = {"o": "o", "O": "o", "l": "l", "L": "l", "ss": "ss", "ae": "ae", "AE": "ae",
               "oe": "oe", "OE": "oe", "aa": "a", "AA": "a", "i": "i", "j": "j"}
_UNICODE_LETTER = str.maketrans({"ø": "o", "Ø": "o", "ł": "l", "Ł": "l", "ß": "ss", "æ": "ae",
                                 "Æ": "ae", "œ": "oe", "Œ": "oe", "đ": "d", "Đ": "d", "ı": "i"})
_ET_AL = {"others", "etal", "etal."}


def _fold(value):
    """Comparison key only: TeX accents and Unicode diacritics read as base letters."""
    text = _TEX_ACCENT.sub("", value or "")
    text = re.sub(r"\\(ss|ae|AE|oe|OE|aa|AA|o|O|l|L|i|j)(?![A-Za-z])\s*",
                  lambda m: _TEX_LETTER[m[1]], text)
    text = unicodedata.normalize("NFKD", text.translate(_UNICODE_LETTER))
    text = "".join(ch for ch in text if not unicodedata.combining(ch))
    return re.sub(r"\W+", "", text.casefold())


def _person(name):
    """(surname key, folded given names) from 'Given Surname' or 'Surname, Given'."""
    name = re.sub(r"[{}]", "", name or "").strip()
    if "," in name:
        surname, given = name.split(",", 1)
    else:
        words = name.split()
        surname, given = (words[-1], " ".join(words[:-1])) if words else ("", "")
    names = tuple(_fold(w) for w in re.split(r"[\s.~-]+", given) if _fold(w))
    return _fold(surname), names


def _given_compatible(left, right):
    """Given names agree where both are written; an initial matches its full name."""
    for one, two in zip(left, right):
        if one != two and not ((len(one) == 1 or len(two) == 1) and one[0] == two[0]):
            return False
    return True


def _people_compatible(left, right):
    """Same authors, in order; an initial may abbreviate a given name; 'others' ends a list."""
    def people(names):
        rows = [_person(n) for n in names or ()]
        open_end = bool(rows) and (rows[-1][0] in _ET_AL or _fold(names[-1]) in _ET_AL)
        return [r for r in rows if r[0] and r[0] not in _ET_AL], open_end
    (lp, l_open), (rp, r_open) = people(left), people(right)
    if not lp or not rp:
        return False
    if len(lp) != len(rp):
        shorter, longer, open_end = (lp, rp, l_open) if len(lp) < len(rp) else (rp, lp, r_open)
        if not open_end:
            return False
        lp, rp = shorter, longer[:len(shorter)]
    for (ls, li), (rs, ri) in zip(lp, rp):
        if ls != rs or not _given_compatible(li, ri):
            return False
    return True


def _same_work(left, right):
    """ADR-004 relaxed identity, applied only when the exact rule (_same) fails.

    Titles must be equal after accent folding, authors compatible, and nothing
    contradicts: two DOIs, two years or two R package releases that differ keep
    the entries apart.
    """
    left_release, right_release = _r_package_release(left), _r_package_release(right)
    if left_release and right_release and left_release != right_release:
        return False
    lf = left.get("_identity_fields", left)
    rf = right.get("_identity_fields", right)
    if _norm(lf["doi"]) and _norm(rf["doi"]) and _norm(lf["doi"]) != _norm(rf["doi"]):
        return False
    if lf["year"] is not None and rf["year"] is not None and lf["year"] != rf["year"]:
        return False
    title = _fold(lf["title"])
    return (len(title) >= 15 and title == _fold(rf["title"])
            and _people_compatible(lf["authors"], rf["authors"]))


def unify(arxiv_id, per_version, *, primary_versions=None, merges=None):
    """Version-ordered first key, field union, conflicts and per-version aliases.

    ``merges``, when a list, receives one record per ADR-004 relaxed merge.
    """
    canonical, aliases, conflicts = [], {}, []
    members = {}
    # Selection/dict insertion order must not choose a different canonical key
    # or conflicting value. This order is deterministic, not conflict adjudication.
    priority = set(per_version) if primary_versions is None else set(primary_versions)
    for version in sorted(per_version, key=lambda v: (v not in priority, v)):
        entries = per_version[version]
        amap = aliases[version] = {}
        for e in entries:
            found = next((c for c in canonical if _same(c, e)), None)
            if found is None:
                # A relaxed merge must fit every member of the group (no chaining)
                # and exactly one group; otherwise the entries stay apart.
                fits = [c for c in canonical
                        if all(_same_work(m, e) for m in members[id(c)])]
                if len(fits) == 1:
                    found = fits[0]
                    if merges is not None:
                        merges.append(dict(citation_key=found["key"], merged_key=e["key"],
                                           version=version, rule="adr-004-v1"))
            if found is None:
                found = dict(e)
                used = {c["key"] for c in canonical}
                if found["key"] in used:
                    base = found["key"] + "__" + hashlib.sha256(e["raw"].encode()).hexdigest()[:10]
                    found["key"], serial = base, 2
                    # Equal raw evidence can have distinct parsed metadata;
                    # never allocate a key that already belongs to another row.
                    while found["key"] in used:
                        found["key"] = base + "__" + str(serial)
                        serial += 1
                canonical.append(found)
                members[id(found)] = [e]
            else:
                members[id(found)].append(e)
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
                for field in ("entry_type", *FIELDS):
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
