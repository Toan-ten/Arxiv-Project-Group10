"""Literal citation scanning without macro expansion or key invention."""
from __future__ import annotations

import re
from ._latex_errors import ParseError
from ._latex_scanner import (
    command,
    group,
    mask_literals,
    mask_root_inline_verbatim,
    options,
    skip_space,
)
from ._latex_options import listing_options


def grouped_natbib_keys(text):
    """Remove only redundant groups around individual literal natbib keys."""
    probe = mask_root_inline_verbatim(mask_literals(text));edits=[];cursor=0
    while cursor < len(probe):
        if probe[cursor] != "\\":
            cursor += 1;continue
        name,end = command(probe,cursor);cursor=end
        if not re.fullmatch(r"(?:[cC]ite(?:p|t|alp|alt|author|year|yearpar|num|s)?|[tT]extcite|[pP]arencite|[aA]utocite|onlinecite)",name):
            continue
        end += int(text[end:end+1]=="*")
        start=options(text,options(text,end))
        raw,stop=group(text,start);keys=[];changed=False
        for token in raw.split(","):
            key=token.strip()
            if key.startswith("{"):
                inner,tail=group(key,0)
                if tail!=len(key) or not re.fullmatch(r"[^{}\s\\,*]+(?: [^{}\s\\,*]+)*",inner):
                    raise ParseError("Unsupported grouped citation key: "+repr(key))
                key=inner;changed=True
            keys.append(key)
        if changed:edits.append((start,stop,"{"+",".join(keys)+"}"))
        cursor=stop
    for start,stop,value in reversed(edits):text=text[:start]+value+text[stop:]
    return text


def citation_keys(text, *, allow_empty=False):
    """Read literal citation keys with balanced notes; never expand key macros.

    ``allow_empty`` (ADR-005, tolerant mode): an empty item such as ``\\cite{a,}``
    requests no entry, as in LaTeX, instead of refusing the version.
    """
    result, pos = [], 0
    while pos < len(text):
        if text[pos] != "\\":
            pos += 1
            continue
        name, end = command(text, pos)
        if name == "verb":
            start = end + int(text[end:end + 1] == "*")
            delimiter = text[start:start + 1]
            stop = text.find(delimiter, start + 1) if delimiter else -1
            if stop < 0:
                raise ParseError("Unclosed citation-scanning verbatim")
            pos = stop + 1
            continue
        if name == "begin":
            env, after = group(text, end)
            if env in {"verbatim", "verbatim*", "lstlisting"}:
                if env == "lstlisting":
                    cursor = skip_space(text, after)
                    if text[cursor:cursor + 1] == "[":
                        raw_options, cursor = group(text, cursor, "[", "]")
                        caption = listing_options(raw_options).get("caption")
                        if caption:
                            result.extend(citation_keys(caption, allow_empty=allow_empty))
                closing = r"\end{" + env + "}"
                stop = text.find(closing, after)
                if stop < 0:
                    raise ParseError("Unclosed literal environment: " + env)
                pos = stop + len(closing)
                continue
        if re.fullmatch(r"(?:[cC]ite[a-zA-Z]*|[tT]extcite|[pP]arencite|[aA]utocite|onlinecite)", name) or name == "nocite":
            end += int(text[end:end + 1] == "*")
            start = options(text, end)
            start = options(text, start)
            raw, end = group(text, start)
            for part in raw.split(","):
                key = part.strip()
                # Manual \bibitem identifiers may contain literal spaces.
                # Preserve their spelling and require an exact bibliography
                # match downstream; do not expand macros or invent empty keys.
                # Repeated/non-ASCII whitespace is outside this bounded subset
                # because prose normalization must not change key identity.
                if not key and allow_empty:
                    # LaTeX only warns for an empty item (\cite{a,} or \cite{})
                    # and prints "?": no bibliography entry is requested.
                    continue
                literal_key = re.fullmatch(r"[^{}\\\s]+(?: [^{}\\\s]+)*", key)
                # "*" is a legal BibTeX key character; only the bare "*" is the
                # \nocite wildcard and stays reserved to \nocite.
                if not literal_key or (key == "*" and name != "nocite"):
                    raise ParseError("Unsupported/empty citation key syntax: " + repr(key))
                result.append(key)
        pos = end
    return result
