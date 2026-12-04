"""Đọc BibTeX gốc và hợp nhất trường/bí danh trong cùng một publication."""
from __future__ import annotations

import hashlib
import re
import unicodedata

from .latex import ParseError, command, environment, group, normalize, skip_space, strip_comments
from .bbl_fields import _value, _entry


FIELDS = ("title", "authors", "year", "doi", "journal", "url")


def plain(value):
    return normalize(value).replace("{", "").replace("}", "").strip() or None


def authors(value):
    if not value:
        return None
    parts, start, depth = [], 0, 0
    for m in re.finditer(r"\{|\}|\s+and\s+", value, re.I):
        if m[0] == "{":
            depth += 1
        elif m[0] == "}":
            depth -= 1
        elif depth == 0:
            parts.append(plain(value[start:m.start()]))
            start = m.end()
    parts.append(plain(value[start:]))
    return [p for p in parts if p] or None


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


# Legacy B2 reader API retained for frozen clients; converter readers use bbl_* modules.
def _top_level_bibitems(body):
    matches, cursor, depth = [], 0, 0
    while cursor < len(body):
        if body[cursor] == "\\":
            start = cursor
            name, cursor = command(body, cursor)
            if name == "bibitem" and depth == 0:
                cursor = skip_space(body, cursor)
                if body[cursor:cursor + 1] == "[":
                    label, cursor = group(body, cursor, "[", "]")
                    # An unbraced nested square label is not portable.
                    if re.search(r"(?<!\{)\[[^{}]*", label):
                        raise ParseError("malformed .bbl bibitem optional label")
                key, cursor = group(body, skip_space(body, cursor))
                matches.append((start, cursor, key.strip()))
        else:
            depth += int(body[cursor] == "{") - int(body[cursor] == "}")
            if depth < 0:
                raise ParseError("Unbalanced .bbl item braces")
            cursor += 1
    if depth:
        raise ParseError("Unbalanced .bbl item braces")
    return matches

def parse_bibitems(body: str) -> list[dict]:
    """Read top-level bibitems from an already selected bibliography body."""
    matches = _top_level_bibitems(body)
    entries = []
    for idx, (_, end, key) in enumerate(matches):
        raw = body[end:matches[idx + 1][0] if idx + 1 < len(matches) else len(body)].strip()
        if not key:
            # Same rule as bbl_thebibliography.parse_bibitems: drop an empty leftover,
            # never invent a key for one that has text.
            if not raw:
                continue
            raise ParseError("bibitem with text but no citation key")
        # Only explicit newblock boundaries justify author/title assignment.
        blocks = re.split(r"\\newblock\b", raw)
        fields = {}
        if len(blocks) >= 2:
            first, second = blocks[0].strip(), blocks[1].strip()
            year_in_first = re.search(r"(?<!\d)(?:18|19|20)\d{2}(?!\d)", first)
            if first and (not year_in_first or re.search(r"(?:18|19|20)\d{2}[a-z]?\)?(?:\s*(?:\\natexlab\{[A-Za-z]?\}|\{\\natexlab\{[A-Za-z]?\}\}))?\.?\s*$", first)):
                fields["author"] = first.strip(" .\n")
            if second.startswith(r"\href"):
                # A linked title has explicit display text; a DOI/URL-only
                # newblock still supplies no evidence of an article title.
                token, cursor = command(second, 0)
                if token == "href":
                    target, cursor = group(second, cursor)
                    label, cursor = group(second, cursor)
                    tail = second[cursor:].strip(" .\n")
                    if (not tail and label.strip() and label.strip() != target.strip()
                            and not re.match(r"(?i)(?:doi\s*:|https?://|www\.)", label.strip())):
                        fields["title"] = label.strip(" .\n")
            if second and not re.match(r"\\(?:url|href|path|doi)\b|In\s+\\?emph\b", second):
                fields["title"] = re.sub(
                    r"[,\s]+(?:(?:January|February|March|April|May|June|July|August|September|October|November|December)\s+)?"
                    r"(?:18|19|20)\d{2}\.?\s*$", "", second).strip(" .\n")
        doi = re.search(r"(10\.\d{4,9}/[-._;()/:A-Za-z0-9]+)", raw)
        url = re.search(r"\\(?:url|href)\{([^}]+)\}", raw)
        year = re.search(r"(?<!\d)((?:18|19|20)\d{2})(?!\d)", raw)
        if doi:
            fields["doi"] = doi[1].rstrip(".,")
        if url:
            fields["url"] = url[1]
        if year:
            fields["year"] = year[1]
        entry = _entry(key, "misc", fields, raw, "bibitem_conservative")
        if r"\bibinfo" in raw:
            # Inline thebibliography can contain the exact same labelled BBL
            # records as a separate file. Reuse its field reader, not a guess.
            _explicit_bibinfo(entry)
            from .bbl_formats import enrich_entry
            entry = enrich_entry(entry)
        entries.append(entry)
    return entries

def _bbl_setup(text):
    """Accept bounded style setup without executing it or dropping prose."""
    pos = 0
    noops = set()
    while (pos := skip_space(text, pos)) < len(text):
        if text[pos] != "\\":
            raise ParseError("Unsupported .bbl text outside bibliography items")
        name, pos = command(text, pos)
        if name in {"makeatletter", "makeatother", "relax", "bibcommenthead"}:
            continue
        if name in noops:
            cursor = skip_space(text, pos)
            if text[cursor:cursor + 2] == "{}":
                pos = cursor + 2
            continue
        if name == "itemsep":
            match = re.match(r"\s*=\s*-?\d+(?:\.\d+)?(?:pt|em|ex|mm|cm)\b", text[pos:])
            if not match:
                raise ParseError("Unsupported .bbl itemsep value")
            pos += match.end()
            continue
        if name == "urlstyle":
            style, pos = group(text, skip_space(text, pos))
            if style not in {"rm", "sf", "tt", "same"}:
                raise ParseError("Unsupported .bbl URL style")
            continue
        if name in {"mciteSetBstSublistMode", "mciteSetBstMaxWidthForm",
                    "mciteSetBstSublistLabelBeginEnd", "mciteSetBstMidEndSepPunct"}:
            arity = {"mciteSetBstSublistMode": 1,
                     "mciteSetBstMaxWidthForm": 2,
                     "mciteSetBstSublistLabelBeginEnd": 3,
                     "mciteSetBstMidEndSepPunct": 3}[name]
            arguments = []
            for _ in range(arity):
                argument, pos = group(text, skip_space(text, pos))
                arguments.append(argument)
            allowed = {
                "mciteSetBstSublistMode": {("f",)},
                "mciteSetBstMaxWidthForm": {("subitem", r"(\alph{mcitesubitemcount})")},
                "mciteSetBstSublistLabelBeginEnd": {
                    (r"\mcitemaxwidthsubitemform\space", r"\relax", r"\relax")
                },
                "mciteSetBstMidEndSepPunct": {
                    (r"\mcitedefaultmidpunct", r"\mcitedefaultendpunct",
                     r"\mcitedefaultseppunct")
                },
            }
            if tuple(arguments) not in allowed[name]:
                raise ParseError("Unsupported .bbl citation-list presentation setup: " + name)
            continue
        if name == "setlength":
            length, pos = group(text, skip_space(text, pos))
            value, pos = group(text, skip_space(text, pos))
            if (length not in {r"\itemsep", r"\parsep", r"\parskip"}
                    or not re.fullmatch(r"\s*-?\d+(?:\.\d+)?(?:pt|em|ex|mm|cm)\s*", value)):
                raise ParseError("Unsupported .bbl setlength value")
            continue
        if name == "csname":
            hook = re.match(r"\s*PreBibitemsHook\s*\\endcsname\b", text[pos:])
            if hook:
                pos += hook.end()
                continue
            match = re.match(
                r"\s*(?:url@samestyle|url@rmstyle)\s*\\endcsname\b", text[pos:])
            if not match:
                raise ParseError("Unsupported .bbl setup csname")
            pos += match.end()
            continue
        if name == "def":
            target, pos = command(text, skip_space(text, pos))
            if target == "cprime":
                replacement, pos = group(text, pos)
                if replacement.strip() != "$'$":
                    raise ParseError("Unsupported .bbl cprime definition")
                # Static prime glyph only. Keep source occurrences in entry
                # raw/fields; no item boundaries or author/title are discarded.
                continue
            if target.startswith("mn@"):
                brace = text.find("{", pos)
                if brace < 0 or len(text[pos:brace]) > 120:
                    raise ParseError("Malformed .bbl presentation definition")
                replacement, pos = group(text, brace)
                if re.search(r"\\(?:bibitem|harvarditem|entry|input|include)\b|\\(?:begin|end)\s*\{thebibliography\}", replacement):
                    raise ParseError("Structural command in .bbl presentation definition")
                continue
            if target == "gobbledotblock":
                match = re.match(r"\s*,\s*\{\s*\}", text[pos:])
                if not match:
                    raise ParseError("Unsupported .bbl punctuation helper definition")
                pos += match.end()
                continue
            parameters = re.match(r"\s*#1\s*", text[pos:])
            if target not in {"au", "ed", "yr", "at", "jt", "bt", "bvol",
                              "vol", "pg", "publ", "arxiv", "org", "st",
                              "@biblabel"} or not parameters:
                raise ParseError("Unsupported .bbl setup definition: " + target)
            brace = pos + parameters.end()
            replacement, pos = group(text, brace)
            normalized = re.sub(r"\s+", "", replacement)
            if normalized not in {
                    "#1", r"\textit{#1}", r"\textbf{#1}",
                    r"\textsc{#1}", r"\emph{#1}", "#1."}:
                raise ParseError("Unsupported .bbl presentation definition: " + target)
            continue
        if name in {"newcommand", "renewcommand", "providecommand", "DeclareRobustCommand"}:
            pos += int(text[pos:pos + 1] == "*")
            pos = skip_space(text, pos)
            if text[pos:pos + 1] == "{":
                target, pos = group(text, pos)
            else:
                target, pos = command(text, pos)
            if target.lstrip("\\") in {"bibitem", "begin", "end"}:
                raise ParseError("Unsupported .bbl structural command redefinition")
            arguments = []
            for _ in range(2):
                pos = skip_space(text, pos)
                if text[pos:pos + 1] == "[":
                    value, pos = group(text, pos, "[", "]")
                    arguments.append(value)
            replacement, pos = group(text, pos)
            mcite_arities = {
                "mciteSetBstSublistMode": "1",
                "mciteSetBstMaxWidthForm": "2",
                "mciteSetBstSublistLabelBeginEnd": "3",
                "mciteSetBstMidEndSepPunct": "3",
            }
            target_name = target.lstrip("\\")
            if (not arguments or arguments == ["0"]) and replacement.strip() in ("", r"\relax"):
                noops.add(target_name)
            elif target_name in mcite_arities:
                if arguments != [mcite_arities[target_name]] or replacement.strip():
                    raise ParseError("Unsupported .bbl mcite setup definition: " + target_name)
            elif target_name in {"mciteBstWouldAddEndPuncttrue",
                                 "mciteBstWouldAddEndPunctfalse"}:
                expected = {
                    "mciteBstWouldAddEndPuncttrue": r"\def\EndOfBibitem{\unskip.}",
                    "mciteBstWouldAddEndPunctfalse": r"\let\EndOfBibitem\relax",
                }
                if arguments or re.sub(r"\s+", "", replacement) != expected[target_name]:
                    raise ParseError("Unsupported .bbl mcite punctuation definition")
                noops.add(target_name)
            elif target_name == "natexlab":
                if arguments != ["1"] or replacement.strip() != "#1":
                    raise ParseError("Unsupported .bbl natbib label definition")
                noops.add("natexlab")
        elif name == "let":
            target, pos = command(text, skip_space(text, pos))
            if target in {"bibitem", "begin", "end"}:
                raise ParseError("Unsupported .bbl structural command alias")
            pos = skip_space(text, pos)
            if text[pos:pos + 1] == "=":
                pos = skip_space(text, pos + 1)
            _, pos = command(text, pos)
        elif name == "ifx":
            # ACM/BMC style defaults: only a known presentation helper may be
            # defined if undefined. Neither branch adds/removes bibliography
            # items. We keep item metadata raw instead of executing the helper
            # or assuming whether an external style already defined it.
            target, cursor = command(text, skip_space(text, pos))
            comparator, cursor = command(text, skip_space(text, cursor))
            definition, cursor = command(text, skip_space(text, cursor))
            defined, cursor = command(text, skip_space(text, cursor))
            if (target == "xfnm" and comparator in {"relax", "undefined"}
                    and definition == "def" and defined == "xfnm"):
                match = re.match(r"\s*\[#1\]\s*\{\\unskip,\\space#1\}\s*\\fi\b", text[cursor:])
                if not match:
                    raise ParseError("Unsupported .bbl xfnm definition")
                pos = cursor + match.end()
                continue
            allowed = {"showCODEN", "showDOI", "showISBNx", "showISBNxiii", "showISSN", "showLCCN", "shownote", "showarticletitle", "showURL", "bisbn", "binits", "bauthor", "batitle", "bjtitle", "bvolume", "byear", "bissue", "bfpage", "blpage", "burl", "doiurl", "betal", "binstitute", "binstitutionaled", "bctitle", "beditor", "bpublisher", "bbtitle", "bedition", "bseriesno", "blocation", "bsertitle", "bsnm", "bsuffix", "bparticle", "barticle", "bconfdate", "botherref", "url", "bchapter", "bbook", "bcomment", "oauthor", "citeauthoryear", "endbibitem", "bconflocation", "arxivurl"}
            if comparator != "undefined" or definition != "def" or target != defined or target not in allowed:
                raise ParseError("Unsupported .bbl setup ifx target/definition: " + target)
            brace = text.find("{", cursor)
            if brace < 0 or text[cursor:brace].strip() not in {"", "#1"}:
                raise ParseError("Unsupported .bbl setup ifx parameters: " + target)
            replacement, cursor = group(text, brace)
            commands = set(re.findall(r"\\([A-Za-z@]+)", replacement))
            if not commands <= {"relax", "unskip", "textbf", "textit", "textsf", "url", "burl"} or re.search(r"#(?!1)|[{}]", re.sub(r"\{[^{}]*\}", "", replacement)):
                raise ParseError("Unsupported .bbl setup ifx replacement: " + target)
            terminator, cursor = command(text, skip_space(text, cursor))
            if terminator != "fi":
                raise ParseError("Unsupported .bbl setup ifx branch: " + target)
            pos = cursor
        elif name == "expandafter":
            # Standard natbib URL-style guard. Both branches only define DOI
            # presentation; neither changes which references/items exist.
            identity = re.match(r"\s*\\ifx\s*\\csname\s+(?P<identity>natexlab|bibnamefont|bibfnamefont|citenamefont)\\endcsname\s*\\relax\s*\\def\s*\\(?P=identity)\s*#1\s*\{#1\}\s*\\fi\b", text[pos:])
            if identity:
                pos += identity.end()
                continue
            style_guard = re.match(
                r"\s*\\ifx\s*\\csname\s+urlstyle\\endcsname\s*\\relax"
                r"(.*?)\\else(.*?)\\fi\b", text[pos:], re.S)
            if style_guard and all(re.fullmatch(
                    r"\s*(?:\\urlstyle\{(?:rm|sf|tt|same)\}\s*)?",
                    branch) for branch in style_guard.groups()):
                pos += style_guard.end()
                continue
            href_guard = re.match(
                r"\s*\\ifx\s*\\csname\s+href\\endcsname\s*\\relax"
                r"(.*?)\\else(.*?)\\fi\b", text[pos:], re.S)
            if href_guard:
                branches = tuple(re.sub(r"\s+", "", branch)
                                 for branch in href_guard.groups())
                expected = (
                    r"\DeclareUrlCommand\doi{\urlstyle{rm}}\def\eprint#1#2{#2}",
                    r"\def\doi#1{\href{https://doi.org/#1}{\nolinkurl{#1}}}\let\eprint\href",
                )
                if branches == expected:
                    pos += href_guard.end()
                    continue
            guard = re.match(r"\s*\\ifx\s*\\csname\s+urlstyle\\endcsname\s*\\relax(.*?)\\else(.*?)\\fi\b",
                             text[pos:], re.S)
            if not guard:
                # IOP-generated URL fallbacks only affect presentation. Exact
                # patterns exclude structural changes or conditional items.
                literal = re.match(
                    r"\s*\\ifx\s*\\csname\s+url\\endcsname\s*\\relax\s*"
                        r"\\def\s*\\url\s*#1\s*\{(?:\{\\tt\s+#1\}|\\texttt\s*\{#1\}|\\burl\s*\{#1\})\}\s*\\fi\b", text[pos:])
                prefix = re.match(
                    r"\s*\\ifx\s*\\csname\s+urlprefix\\endcsname\s*\\relax\s*"
                        r"\\def\s*\\urlprefix\s*\{(?:URL: |URL |Available at )\}\s*\\fi\b", text[pos:])
                doi_prefix = re.match(
                    r"\s*\\ifx\s*\\csname\s+doiprefix\\endcsname\s*\\relax\s*"
                    r"\\def\s*\\doiprefix\s*\{(?:DOI: | )\}\s*\\fi\b", text[pos:])
                href = re.match(
                    r"\s*\\ifx\s*\\csname\s+href\\endcsname\s*\\relax\s*"
                    r"\\def\s*\\href\s*#1\s*#2\s*\{#2\}\s*"
                    r"\\def\s*\\path\s*#1\s*\{#1\}\s*\\fi\b", text[pos:])
                if literal or prefix or doi_prefix or href:
                    pos += (literal or prefix or doi_prefix or href).end()
                    continue
                raise ParseError("Unsupported .bbl setup conditional")
            for branch in guard.group(1, 2):
                if not re.match(r"\s*\\providecommand\s*\{\\doi\}", branch):
                    raise ParseError("Unsupported .bbl URL setup branch")
                _bbl_setup(branch)
            pos += guard.end()
        else:
            raise ParseError(f"Unsupported .bbl setup command: \\{name}")

def _explicit_bibinfo(entry):
    """Only labelled REVTeX fields; unknown name macros remain raw, not guessed."""
    values = {}
    for match in re.finditer(r"\\bibinfo\b", entry["raw"]):
        field, pos = group(entry["raw"], match.end())
        value, _ = group(entry["raw"], pos)
        values.setdefault(field.strip(), []).append(value)
    for field in ("title", "journal", "year"):
        if field in values:
            distinct = list(dict.fromkeys(plain(v) for v in values[field]))
            if len(distinct) != 1:
                raise ParseError(f"Conflicting labelled .bbl field: {entry['key']}.{field}")
            value = distinct[0]
            if value and re.search(r"\\(?:if[a-zA-Z]*|else|fi)\b", value):
                value = None  # Keep unresolved conditional metadata only in raw.
            entry[field] = (int(value) if value and re.fullmatch(r"\d{4}", value) else None) if field == "year" else value
            entry["fields"][field] = values[field][0]
    if "author" in values:
        names = []
        for value in values["author"]:
            value = re.sub(r"\\(?:bibfnamefont|bibnamefont|citenamefont)\b", "", value)
            value = re.sub(r"\\\s", " ", value)
            names.append(plain(value) if "\\" not in value else None)
        entry["authors"] = names if names and all(names) else None
        entry["fields"]["author"] = " and ".join(values["author"])

def _bbl_comments(text, *, biber_verbatim=False):
    """Protect data literals before TeX comment handling.

    Format probes also protect Biber's line-verbatim grammar. The default
    remains the rendered-BBL reader; no caller's original source is changed.
    """
    if "\x00" in text:
        raise ParseError("NUL in .bbl source")
    protected, out, pos = [], [], 0
    while pos < len(text):
        if text[pos] == "%":
            end = text.find("\n", pos)
            end = len(text) if end < 0 else end + 1
            out.append(text[pos:end])
            pos = end
        elif text[pos] == "\\":
            if biber_verbatim:
                literal = re.match(
                    r"\\verb\{[A-Za-z][A-Za-z0-9_-]*\}[\s\S]*?\\endverb\b",
                    text[pos:],
                )
                if literal:
                    out.append(f"\x00{len(protected)}\x00")
                    protected.append(literal[0])
                    pos += literal.end()
                    continue
            name, end = command(text, pos)
            start = skip_space(text, end)
            if name in {"url", "href", "path", "doi"} and text[start:start + 1] == "{":
                _, end = group(text, start)
                out.append(f"\x00{len(protected)}\x00")
                protected.append(text[pos:end])
            else:
                out.append(text[pos:end])
            pos = end
        else:
            out.append(text[pos])
            pos += 1
    result = strip_comments("".join(out))
    for number, original in enumerate(protected):
        result = result.replace(f"\x00{number}\x00", original)
    return result

def _normalize_mcite_wrapper(text: str) -> str:
    """Normalize the exact static mcite alias used for thebibliography."""
    text = _bbl_comments(text)
    start_alias = re.compile(
        r"\\providecommand\s*\*?\s*\\mcitethebibliography\s*\{\s*\\thebibliography\s*\}"
    )
    end_alias = re.compile(
        r"\\csname\s*@ifundefined\s*\\endcsname\s*"
        r"\{\s*endmcitethebibliography\s*\}\s*"
        r"\{\s*\\let\s*\\endmcitethebibliography\s*\\endthebibliography\s*\}\s*\{\s*\}"
    )
    starts, ends = list(start_alias.finditer(text)), list(end_alias.finditer(text))
    begin_envs = list(re.finditer(r"\\begin\s*\{mcitethebibliography\}", text))
    end_envs = list(re.finditer(r"\\end\s*\{mcitethebibliography\}", text))
    if not (len(starts) == len(ends) == len(begin_envs) == len(end_envs) == 1):
        raise ParseError("Unsupported .bbl mcite bibliography wrapper")
    if not (starts[0].start() < ends[0].start() < begin_envs[0].start() < end_envs[0].start()):
        raise ParseError("Unsupported .bbl mcite bibliography wrapper order")
    text = start_alias.sub("", text, count=1)
    text = end_alias.sub("", text, count=1)
    text = re.sub(r"\\begin\s*\{mcitethebibliography\}", r"\\begin{thebibliography}", text, count=1)
    text = re.sub(r"\\end\s*\{mcitethebibliography\}", r"\\end{thebibliography}", text, count=1)
    return text

def _bbl_format(text: str) -> str | None:
    """Select the existing reader without lexing another producer's grammar.

    This is only dispatch evidence; the selected reader must still validate
    the complete input. Keep the same precedence for specialized formats.
    Probe comments only after shielding Biber data from the inline lexer;
    commented producer markers are not evidence of another format.
    """
    text = _bbl_comments(text, biber_verbatim=True)
    if re.search(r"\\begin\s*\{bibdiv\}", text):
        return "amsrefs"
    if re.search(r"\\harvarditem\b", text):
        return "harvard"
    if "mcitethebibliography" in text or "endmcitethebibliography" in text:
        return "mcite"
    if (re.search(r"\\(?:refsection|datalist)\b", text)
            and re.search(r"\\entry\b", text)):
        return "biblatex"
    if re.search(r"\\begin\s*\{thebibliography\}", text):
        return "thebibliography"
    return None

def parse_bbl(text: str, *, enriched: bool = False) -> list[dict]:
    """Read one static thebibliography list; never execute .bbl control code."""
    from .bbl_formats import enrich_entry, parse_amsrefs, parse_harvard

    format_name = _bbl_format(text)
    if format_name == "amsrefs":
        entries = parse_amsrefs(text)
        return [enrich_entry(entry) for entry in entries] if enriched else entries
    if format_name == "harvard":
        entries = parse_harvard(text)
        return [enrich_entry(entry) for entry in entries] if enriched else entries
    if format_name == "mcite":
        text = _normalize_mcite_wrapper(text)
        format_name = _bbl_format(text)
    if format_name == "biblatex":
        from .biblatex import parse_biblatex
        entries = parse_biblatex(text)
        return [enrich_entry(entry) for entry in entries] if enriched else entries
    if format_name != "thebibliography":
        raise ParseError("Unsupported .bbl format: expected one thebibliography; BibLaTeX entry format is not supported")
    text = _bbl_comments(text)
    starts = list(re.finditer(r"\\begin\s*\{thebibliography\}", text))
    if len(starts) != 1:
        raise ParseError("Unsupported .bbl format: expected one thebibliography; BibLaTeX entry format is not supported")
    match = starts[0]
    _, pos = group(text, match.end())
    raw, end = environment(text, pos, "thebibliography")
    prefix, suffix = text[:match.start()], text[end:]
    # JHEP's static wrapper scopes raggedright around the whole bibliography.
    # Match BOTH boundaries and this exact layout payload; do not erase an
    # arbitrary group or allow setup definitions to leak outside their scope.
    wrapper = re.search(r"\\begingroup\s*\\raggedright\s*$", prefix)
    if wrapper:
        if not re.fullmatch(r"\s*\\endgroup\s*(?:\\endinput\s*)?", suffix):
            raise ParseError("Unbalanced/unsupported .bbl bibliography layout group")
        prefix, suffix = prefix[:wrapper.start()], ""
    _bbl_setup(prefix)
    if suffix.strip() not in ("", r"\endinput"):
        raise ParseError("Unsupported .bbl content after thebibliography")
    markers = _top_level_bibitems(raw)
    _bbl_setup(raw[:markers[0][0]] if markers else raw)
    entries = parse_bibitems(raw)
    if len(markers) != len(entries):
        raise ParseError("Unsupported or malformed .bbl bibitem label/key")
    if markers:
        # A conditional inside an author/accent argument remains opaque metadata.
        # A top-level conditional could hide/add whole items and is rejected.
        depth, cursor = 0, markers[0][0]
        forbidden = {"if", "ifx", "ifnum", "ifdefined", "iffalse", "iftrue", "ifmmode",
                     "ifdim", "ifcat", "ifodd", "ifcase", "ifhmode", "ifvmode", "ifcsname",
                     "else", "fi", "input", "include", "def", "gdef", "newcommand", "renewcommand"}
        while cursor < len(raw):
            if raw[cursor] == "\\":
                name, cursor = command(raw, cursor)
                if name == "bibitem" and depth == 0:
                    cursor = skip_space(raw, cursor)
                    if raw[cursor:cursor + 1] == "[":
                        _, cursor = group(raw, cursor, "[", "]")
                    _, cursor = group(raw, cursor)
                elif name in forbidden and depth == 0:
                    raise ParseError("Unsupported conditional/dynamic .bbl bibliography items")
            else:
                depth += int(raw[cursor] == "{") - int(raw[cursor] == "}")
                if depth < 0:
                    raise ParseError("Unbalanced .bbl item braces")
                cursor += 1
        if depth:
            raise ParseError("Unbalanced .bbl item braces")
    for entry in entries:
        if not entry["key"] or re.search(r"[\s{}\\]", entry["key"]):
            raise ParseError("Unsafe/empty .bbl citation key")
        if r"\bibinfo" in entry["raw"]:
            _explicit_bibinfo(entry)
    pdi_macros = bool(re.search(r"\\def\s*\\au\s*#1", text)
                      and re.search(r"\\def\s*\\at\s*#1", text))
    return [enrich_entry(entry, pdi_macros=pdi_macros) for entry in entries] if enriched else entries
