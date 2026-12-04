"""Đọc BBL theo phiên bản, chuyển nhóm A và dựng notes bảo toàn bằng chứng."""
from __future__ import annotations

import hashlib
import re
from pathlib import Path, PurePosixPath
from .latex import BblIntegrityError, Gatherer, ParseError, command, environment, group, mask_literals, citation_keys, grouped_natbib_keys, mask_root_inline_verbatim
from .bibliography import unify, parse_bibtex
from .bbl_thebibliography import parse_bbl, parse_bibitems
from .bbl_decode import decode_bbl
from .bbl_projection import bbl_item_group_projection, bibliography_groups, bibliography_citation_probe
from .bbl_selection import inspect_group_a, _tex_refsection_evidence, _select_bbl_candidates

NOTE_COLUMNS = ["arxiv_id", "version", "bbl_path", "bbl_sha256",
                "source_layout", "status", "entries", "reason"]
NOTES_COLUMNS = ["mssv", *NOTE_COLUMNS]

def _merge_refsection_entries(aid: str, rendered: list[dict], *, allow_conflicting: bool) -> list[dict]:
    """Hợp nhất các refsection đã xác minh trong cùng tệp .bbl bằng cơ chế unify."""
    by_section: dict[str | None, list[dict]] = {}
    for entry in rendered:
        sec_id = (entry.get("biblatex_metadata") or {}).get("refsection_id")
        by_section.setdefault(sec_id, []).append(entry)
    sections_list = list(by_section.values())
    sub_map = {f"sec_{idx}": sec_entries for idx, sec_entries in enumerate(sections_list)}
    rows, sec_aliases, _ = unify(aid or "refsection", sub_map)
    key_to_canons: dict[str, set[str]] = {}
    for idx, sec_entries in enumerate(sections_list):
        amap = sec_aliases[f"sec_{idx}"]
        for entry in sec_entries:
            key_to_canons.setdefault(entry["key"], set()).add(amap[entry["key"]])
    if not allow_conflicting and any(len(canons) > 1 for canons in key_to_canons.values()):
        raise ParseError(
            "BibLaTeX refsections have conflicting keys across scopes; "
            "cannot merge into the M2 publication bibliography"
        )
    row_by_key = {row["citation_key"]: row for row in rows}
    merged_by_key: dict[str, dict] = {}
    merged_order: list[str] = []
    for idx, sec_entries in enumerate(sections_list):
        amap = sec_aliases[f"sec_{idx}"]
        for entry in sec_entries:
            canon_key = amap[entry["key"]]
            if canon_key not in merged_by_key:
                item = dict(entry)
                item.setdefault("original_key", entry["key"])
                item["key"] = canon_key
                canon_row = row_by_key.get(canon_key)
                if canon_row is not None:
                    for field in ("title", "authors", "year", "doi", "journal", "url"):
                        if item.get(field) is None and canon_row.get(field) is not None:
                            item[field] = canon_row[field]
                merged_by_key[canon_key] = item
                merged_order.append(canon_key)
            else:
                existing = merged_by_key[canon_key]
                new_aliases = (entry.get("biblatex_metadata") or {}).get("key_aliases") or []
                if new_aliases and isinstance(existing.get("biblatex_metadata"), dict):
                    cur_aliases = existing["biblatex_metadata"].setdefault("key_aliases", [])
                    for alias in new_aliases:
                        if alias not in cur_aliases:
                            cur_aliases.append(alias)
    return [merged_by_key[k] for k in merged_order]


def _collect_bbl_key_aliases(entries: list[dict]) -> dict[str, str]:
    """Thu thập ánh xạ keyalias -> canonical key từ metadata BibLaTeX mà không tạo entry giả."""
    primary_keys = {entry["key"] for entry in entries}
    alias_map: dict[str, str] = {}
    for entry in entries:
        key_aliases = (entry.get("biblatex_metadata") or {}).get("key_aliases") or ()
        for alias in key_aliases:
            if alias in primary_keys:
                continue
            if alias in alias_map and alias_map[alias] != entry["key"]:
                raise ParseError(f"Conflicting BibLaTeX keyalias across bibliography sources: {alias}")
            alias_map[alias] = entry["key"]
    return alias_map


def _bibtex_case_key_aliases(citations, entries, gatherer) -> dict[str, str]:
    """Nối \\cite{Foo} với @entry{foo} theo cách BibTeX cổ điển tra khóa .bib.

    BibTeX so khóa không phân biệt hoa/thường (chỉ cảnh báo case mismatch);
    biber, \\bibitem và .bbl đã render thì phân biệt nên không áp dụng. Chỉ nối
    khi đúng một khóa .bib khớp sau casefold; nhiều ứng viên vẫn để thiếu.
    """
    if "biblatex" in getattr(gatherer, "packages", set()) or getattr(gatherer, "multibib_suffixes", None):
        return {}
    known = {entry["key"] for entry in entries} | set(getattr(gatherer, "bbl_key_aliases", {}))
    folded = {}
    for entry in entries:
        folded.setdefault(entry["key"].casefold(), []).append(entry)
    aliases = {}
    for key in citations:
        if key == "*" or key in known:
            continue
        candidates = folded.get(key.casefold(), [])
        if len({entry["key"] for entry in candidates}) == 1 and all(
                entry["provider"] == "bibtex" for entry in candidates):
            aliases[key] = candidates[0]["key"]
    return aliases


def _register_bibtex_case_aliases(citations, entries, gatherer) -> None:
    aliases = _bibtex_case_key_aliases(citations, entries, gatherer)
    gatherer.bbl_key_aliases.update(aliases)
    gatherer.bibtex_case_aliases = {**getattr(gatherer, "bibtex_case_aliases", {}), **aliases}


def _read_bbl_entries(path, gatherer, *, use_projection=True, allow_missing_global=False,
                      allow_conflicting_refsections=False, aid=""):
    """Đọc tệp .bbl qua cùng một đường parse_bbl của nhánh nền."""
    raw_bytes = gatherer.read_bytes(path) if hasattr(gatherer, "read_bytes") else path.read_bytes()
    raw_text, encoding = decode_bbl(raw_bytes)
    if gatherer is not None:
        gatherer.encoding[gatherer.source_label(path)] = encoding
    projected = bbl_item_group_projection(raw_text, gatherer) if use_projection else raw_text
    if projected == raw_text:
        rendered = parse_bbl(raw_bytes, enriched=True, allow_missing_global=allow_missing_global)
    else:
        rendered = parse_bbl(projected, enriched=True, allow_missing_global=allow_missing_global)
        bbl_sha = hashlib.sha256(raw_bytes).hexdigest()
        for entry in rendered:
            entry.setdefault("source_provenance", {"encoding": encoding, "sha256": bbl_sha})
    scopes = {entry.get("biblatex_metadata", {}).get("refsection_id")
              for entry in rendered if entry["provider"] == "biblatex_bbl"}
    if any(scope not in {None, "0"} for scope in scopes):
        if not allow_missing_global:
            raise ParseError("BibLaTeX refsections require source-scoped citation mapping; "
                             "cannot merge into the M2 publication bibliography")
        rendered = _merge_refsection_entries(aid, rendered, allow_conflicting=allow_conflicting_refsections)
        if gatherer is not None:
            gatherer.math_aliases_used.add("BibLaTeX non-global refsections merged with TeX evidence")
    return rendered


def _resolve_used_source_layout(paths, candidates_by_path, recorded_paths, fallback_layout):
    layouts = []
    for p in paths:
        resolved = p.resolve()
        info = candidates_by_path.get(resolved)
        if info is not None:
            layouts.append(info["layout"])
        elif resolved in recorded_paths:
            layouts.append("artifact")
        else:
            layouts.append("corpus")
    if not layouts:
        return fallback_layout
    unique = set(layouts)
    if len(unique) == 1:
        return next(iter(unique))
    return "artifact" if "artifact" in unique else "corpus"


def _note_for_used_bbl(aid, version, group_a, gatherer, entries, status, reason):
    """Tạo dòng ghi chú cho phiên bản nhóm A đã đọc BBL qua đường biên dịch chuẩn."""
    candidates_by_path = {c["disk_path"].resolve(): c for c in group_a["candidates"]}
    recorded_paths = {p.resolve() for p in (getattr(gatherer, "_recorded_bbl", None) or {})}
    used = [p for p in getattr(gatherer, "bbl_files", [])]
    if len(used) == 1:
        info = candidates_by_path.get(used[0].resolve())
        if info is not None:
            bbl_path, bbl_sha = info["label"], info["sha256"]
        else:
            bbl_path = gatherer.source_label(used[0])
            bbl_sha = hashlib.sha256(used[0].read_bytes()).hexdigest()
    elif used:
        labels = []
        shas = []
        for p in used:
            info = candidates_by_path.get(p.resolve())
            labels.append(info["label"] if info is not None else gatherer.source_label(p))
            shas.append(info["sha256"] if info is not None else hashlib.sha256(p.read_bytes()).hexdigest())
        bbl_path = "; ".join(labels)
        bbl_sha = "; ".join(shas)
    else:
        bbl_path = group_a["summary_path"]
        bbl_sha = group_a["summary_sha256"]
    source_layout = _resolve_used_source_layout(
        used, candidates_by_path, recorded_paths, group_a["source_layout"]
    )
    return dict(
        arxiv_id=aid,
        version=version,
        bbl_path=bbl_path,
        bbl_sha256=bbl_sha,
        source_layout=source_layout,
        status=status,
        entries=len(entries) if status != "not_converted" else 0,
        reason=reason,
    )


def _unify_multi_bbl_entries(aid: str, version: int, chosen_list: list[dict], entries_per_bbl: list[list[dict]], *, source_mappings=None, scope_evidence=None, scope_conflicts=None) -> list[dict]:
    """Hợp nhất nhiều .bbl theo cơ chế union/alias của unify, giữ provenance source_file."""
    sub_map = {}
    for idx, (bbl_info, bbl_entries) in enumerate(zip(chosen_list, entries_per_bbl)):
        unify(aid, {version: bbl_entries})
        sub_map[f"{version}__bbl_{idx}"] = bbl_entries

    rows, aliases, conflicts = unify(aid, sub_map)
    if scope_conflicts is not None:
        scope_conflicts.extend(conflicts)
    row_by_key = {row["citation_key"]: row for row in rows}
    merged: list[dict] = []
    seen_keys: set[str] = set()
    for idx, (bbl_info, bbl_entries) in enumerate(zip(chosen_list, entries_per_bbl)):
        amap = aliases[f"{version}__bbl_{idx}"]
        for entry in bbl_entries:
            canon_key = amap[entry["key"]]
            if source_mappings is not None:
                source_mappings.append(dict(source_index=idx, source_file=bbl_info["label"],
                    original_key=entry["key"], projected_key=canon_key))
            if scope_evidence is not None:
                scope_evidence.append(dict(entry, original_key=entry["key"],
                    source_file=bbl_info["label"], projected_key=canon_key))
            if canon_key in seen_keys:
                continue
            seen_keys.add(canon_key)
            item = dict(entry)
            item.setdefault("original_key", entry["key"])
            item["key"] = canon_key
            item["source_file"] = bbl_info["label"]
            canon_row = row_by_key.get(canon_key)
            if canon_row is not None:
                for field in ("title", "authors", "year", "doi", "journal", "url"):
                    if item.get(field) is None and canon_row.get(field) is not None:
                        item[field] = canon_row[field]
            merged.append(item)
    return merged


def _attempt_group_a_fallback(aid, version, path, gatherer, group_a, tex_error, tex_origin,
                              *, gather_completed=False, integrity_failed=False, artifact_root=None):
    """Chuyển đổi BBL cho nhóm A khi thân TeX lỗi theo quy tắc 1-4."""
    def not_converted(reason, bbl_path=None, bbl_sha="", source_layout=None):
        return None, dict(
            arxiv_id=aid,
            version=version,
            bbl_path=group_a["summary_path"] if bbl_path is None else bbl_path,
            bbl_sha256=group_a["summary_sha256"] if bbl_path is None else bbl_sha,
            source_layout=group_a["source_layout"] if source_layout is None else source_layout,
            status="not_converted",
            entries=0,
            reason=reason,
        )

    if integrity_failed or group_a["artifact_error"]:
        return not_converted(group_a["artifact_error"] or tex_error)

    candidates = group_a["candidates"]
    if not candidates:
        return not_converted("Missing verified BBL evidence")

    mode, selected, rule_reason = _select_bbl_candidates(Path(path), candidates, gatherer)
    if mode == "ambiguous":
        return not_converted(
            rule_reason,
            bbl_path="; ".join(c["label"] for c in candidates),
            bbl_sha="",
        )

    reader = (
        gatherer if gather_completed and gatherer is not None
        else Gatherer(path, arxiv_id=aid, version=version, artifact_root=artifact_root)
    )
    refsection_evidence = _tex_refsection_evidence(Path(path), reader)
    entries_per_bbl: list[list[dict]] = []
    for chosen in selected:
        reader._artifact_hashes[chosen["disk_path"]] = chosen["sha256"]
        try:
            rendered = _read_bbl_entries(
                chosen["disk_path"],
                reader,
                use_projection=gather_completed,
                allow_missing_global=refsection_evidence["has_evidence"],
                allow_conflicting_refsections=True,
                aid=aid,
            )
        except (BblIntegrityError, ParseError, UnicodeError, OSError) as exc:
            return not_converted(
                f"{chosen['label']}: {exc}",
                bbl_path=chosen["label"],
                bbl_sha=chosen["sha256"],
                source_layout=chosen["layout"],
            )
        cleaned = []
        for entry in rendered:
            if entry["entry_type"].lower() == "ieeetranbstctl":
                continue
            item = dict(entry)
            item["source_file"] = chosen["label"]
            cleaned.append(item)
        if not cleaned and len(selected) == 1:
            return not_converted(
                f"{chosen['label']}: No bibliography entries in .bbl",
                bbl_path=chosen["label"],
                bbl_sha=chosen["sha256"],
                source_layout=chosen["layout"],
            )
        entries_per_bbl.append(cleaned)

    if not any(entries_per_bbl):
        labels = "; ".join(c["label"] for c in selected)
        shas = "; ".join(c["sha256"] for c in selected)
        layouts = {c["layout"] for c in selected}
        err_layout = next(iter(layouts)) if len(layouts) == 1 else "artifact"
        return not_converted(
            f"{labels}: No bibliography entries in .bbl",
            bbl_path=labels,
            bbl_sha=shas,
            source_layout=err_layout,
        )

    source_mappings, scope_evidence, scope_conflicts = [], [], []
    try:
        if len(selected) == 1:
            fallback_entries = entries_per_bbl[0]
            unify(aid, {version: fallback_entries})
        else:
            fallback_entries = _unify_multi_bbl_entries(aid, version, selected, entries_per_bbl,
                source_mappings=source_mappings, scope_evidence=scope_evidence, scope_conflicts=scope_conflicts)
            unify(aid, {version: fallback_entries})
    except ParseError as exc:
        labels = "; ".join(c["label"] for c in selected)
        shas = "; ".join(c["sha256"] for c in selected)
        layouts = {c["layout"] for c in selected}
        err_layout = next(iter(layouts)) if len(layouts) == 1 else "artifact"
        return not_converted(f"{labels}: {exc}", bbl_path=labels, bbl_sha=shas, source_layout=err_layout)

    bbl_path_str = "; ".join(c["label"] for c in selected)
    bbl_sha_str = "; ".join(c["sha256"] for c in selected)
    layouts = {c["layout"] for c in selected}
    combined_layout = next(iter(layouts)) if len(layouts) == 1 else "artifact"

    source_file = (
        gatherer.source_label(gatherer.document_root)
        if (gatherer is not None and gatherer.document_root is not None)
        else selected[0]["label"]
    )
    bbl_sources = []
    for chosen in selected:
        assoc = (
            "m1_bbl_artifact" if chosen["layout"] == "artifact"
            else "document_jobname" if (gatherer is not None and gatherer.document_root is not None
                                        and PurePosixPath(chosen["logical_path"]).stem == gatherer.document_root.stem)
            else "bibunits_union" if rule_reason == "rule_s4_bibunits_union"
            else "multi_root_union" if mode == "union"
            else "bibliography_request" if rule_reason == "rule_2_bib_request_match"
            else "single_bbl_fallback"
        )
        bbl_sources.append(dict(
            file=chosen["label"],
            association=assoc,
            source_file=source_file,
            target=chosen["logical_path"],
        ))

    note_reason = f"{rule_reason}: {tex_error}" if (mode == "union" or rule_reason.startswith("rule_")) and tex_error else (tex_error or rule_reason)
    provenance = dict(
        bbl_path=bbl_path_str,
        bbl_sha256=bbl_sha_str,
        entries=len(fallback_entries),
        source_layout=combined_layout,
        tex_error=tex_error,
        selection_rule=rule_reason,
    )
    note = dict(
        arxiv_id=aid,
        version=version,
        bbl_path=bbl_path_str,
        bbl_sha256=bbl_sha_str,
        source_layout=combined_layout,
        status="bbl_fallback",
        entries=len(fallback_entries),
        reason=note_reason,
    )
    update = dict(
        status="bbl_fallback",
        error=tex_error,
        error_origin=tex_origin,
        encodings=dict(reader.encoding) if reader.encoding else None,
        bibliography_status="bbl",
        bibliography_files=[c["label"] for c in selected],
        bibliography_sources=[dict(kind=".bbl", paths=[c["label"] for c in selected])],
        bbl_sources=bbl_sources,
        bibliography_evidence=fallback_entries,
        bbl_provenance=provenance,
        bbl_conversion_note=note,
    )
    if source_mappings:
        update.update(bibliography_source_aliases=source_mappings,
                      bibliography_scope_evidence=scope_evidence,
                      bibliography_source_conflicts=scope_conflicts)
    return (fallback_entries, update), note


def prepare_version(aid, version, path, bbl_fallback=False, artifact_root=None, *,
                    Tree, error_origin, bibliography_reader=None, citation_validator=None, tolerant=False):
    ready = valid = False
    gather_completed = False
    integrity_failed = False
    body, entries = None, []
    record = dict(version=version, status="parse_error", root=None, included_files=[],
                  bibliography_status=None, error=None)
    gatherer = None
    group_a = inspect_group_a(path, aid, version, artifact_root=artifact_root) if bbl_fallback else {"is_group_a": False}
    try:
        gatherer = Gatherer(path, arxiv_id=aid, version=version, artifact_root=artifact_root, tolerant=tolerant)
        root, body = gatherer.gather()
        gather_completed = True
        record.update(root=root, included_files=gatherer.visited)
        body, entries, missing = (bibliography_reader or bibliography)(gatherer, body)
        record.update(root=root, included_files=gatherer.visited,
                      encodings=gatherer.encoding, bibliography_files=[gatherer.source_label(p) for p in (*gatherer.bib_files, *gatherer.bbl_files)],
                      bibliography_status=("bibtex+bbl" if gatherer.bib_files and gatherer.bbl_files else
                                           "bbl" if gatherer.bbl_files else
                                           "bibtex" if gatherer.bib_files else "bibitem" if entries else "missing"),
                      missing_citation_keys=missing, bibliography_evidence=entries)
        if gatherer.biblatex_rendering:
            record["bibliography_rendering_declarations"] = gatherer.biblatex_rendering
        if missing:
            if not getattr(gatherer, "tolerant", False):
                raise ParseError("Cited bibliography entries unavailable: " + ", ".join(missing[:12]))
            # ADR-006: LaTeX prints "?" for a key no bibliography defines; the text
            # stays, the key stays literal and is declared on the version.
            record["unresolved_citation_keys"] = sorted(missing)
        unify(aid, {version: entries})
        sources = []
        for kind, paths in ((".bib", gatherer.bib_files), (".bbl", gatherer.bbl_files)):
            if paths:
                sources.append(dict(kind=kind, paths=[gatherer.source_label(p) for p in paths]))
        if gatherer.inline_bibliography:
            # Body đã gộp qua include; đây là đường biên dịch, không khẳng định
            # mọi tệp trong danh sách đều chứa bibitem.
            sources.append(dict(kind="thebibliography", compilation_files=list(gatherer.visited)))
        record["bibliography_sources"] = sources
        ready = True
    except BblIntegrityError as exc:
        integrity_failed = True
        record["error"] = str(exc)
        record["error_origin"] = error_origin(str(exc), gatherer)
    except (ParseError, OSError, UnicodeError) as exc:
        record["error"] = str(exc)
        record["error_origin"] = error_origin(str(exc), gatherer)
    finally:
        if gatherer is not None and gatherer.root_selection:
            record["root_selection"] = gatherer.root_selection
        if gatherer is not None and gatherer.bbl_evidence:
            record["bbl_sources"] = gatherer.bbl_evidence
        if gatherer is not None and gatherer.missing_bib_resources:
            record["unavailable_bib_resources"] = gatherer.missing_bib_resources
    if ready:
        try:
            tree = Tree(aid, version, gatherer, {})
            tree.parse(body)
        except ParseError as exc:
            record.update(error=str(exc), error_origin=error_origin(str(exc), gatherer))
            if entries:
                record["status"] = "bibliography_only"
                if group_a["is_group_a"]:
                    note = _note_for_used_bbl(aid, version, group_a, gatherer, entries, "bbl_fallback", record["error"])
                    record["bbl_conversion_note"] = note
                    record["bbl_provenance"] = dict(
                        bbl_path=note["bbl_path"], bbl_sha256=note["bbl_sha256"],
                        entries=len(entries), source_layout=note["source_layout"], tex_error=record["error"],
                    )
                return gatherer, body, entries, record, False
        else:
            try:
                # Macro expansion can reveal citations absent from the literal body.
                # Never certify a tree whose cited keys lack bibliography evidence.
                if citation_validator is not None:
                    citation_validator(gatherer, tree.nodes)
                expanded_citations = {key for node in tree.nodes for key in citation_keys(node["content"], allow_empty=getattr(gatherer, "tolerant", False))}
                used = expanded_citations - {"*"}
                _register_bibtex_case_aliases(used, [*entries, *gatherer.bibliography_candidates], gatherer)
                bbl_key_aliases = getattr(gatherer, "bbl_key_aliases", {})
                used_targets = {bbl_key_aliases.get(key, key) for key in used}
                if gatherer.missing_bib_resources and not gatherer.bbl_files:
                    required = used_targets.intersection(getattr(gatherer, "bibliography_unresolved_keys", set()))
                    if required or "*" in expanded_citations:
                        raise ParseError(gatherer.missing_bib_resources[0]["error"] +
                            "; bibliography resource required after citation expansion: " +
                            ", ".join(sorted(required) if required else ["*"]))
                retained_keys = {entry["key"] for entry in entries}
                entries.extend(entry for entry in gatherer.bibliography_candidates
                               if (entry["key"] in used_targets or "*" in expanded_citations)
                               and entry["key"] not in retained_keys)
                available = {entry["key"] for entry in entries}
                unavailable = sorted(used_targets - available)
                if unavailable and not getattr(gatherer, "tolerant", False):
                    raise ParseError("Cited bibliography entries unavailable after expansion: " + ", ".join(unavailable[:12]))
                # ADR-006: the declared list is the final one, after expansion,
                # case aliases and candidates; a key resolved since is not declared.
                unresolved = {key for key in (*record.get("unresolved_citation_keys", ()), *unavailable)
                              if bbl_key_aliases.get(key, key) not in available}
                if unresolved:
                    record["unresolved_citation_keys"] = sorted(unresolved)
                else:
                    record.pop("unresolved_citation_keys", None)
                case_aliases = getattr(gatherer, "bibtex_case_aliases", {})
                for cited_alias in sorted(used & set(bbl_key_aliases)):
                    label = ("BibTeX case-insensitive key matched" if cited_alias in case_aliases
                             else "BibLaTeX keyalias resolved")
                    gatherer.math_aliases_used.add(
                        f"{label}: {cited_alias} -> {bbl_key_aliases[cited_alias]}"
                    )
                unify(aid, {version: entries})  # Reject an ambiguous key in this version only.
                valid = True
            except ParseError as exc:
                record["error"] = str(exc)
                record["error_origin"] = error_origin(str(exc), gatherer)
                if "Ambiguous citation key" in str(exc):
                    # Lỗi trùng khóa mâu thuẫn trong chính BBL không được fallback.
                    integrity_failed = True
    if valid:
        if group_a["is_group_a"]:
            if gatherer.bbl_files:
                # Nếu root chính dựng cây thành công và có supplement bị loại trừ mang .bbl riêng (Quy tắc 3),
                # hợp nhất thêm .bbl của supplement mà không làm hỏng elements/hierarchy của root chính.
                note_reason = ""
                if len(group_a["candidates"]) > len(gatherer.bbl_files):
                    mode, selected, rule_reason = _select_bbl_candidates(Path(path), group_a["candidates"], gatherer)
                    if mode == "union" and len(selected) > len(gatherer.bbl_files):
                        used_paths = {p.resolve() for p in gatherer.bbl_files}
                        extra_bbls = [c for c in selected if c["disk_path"].resolve() not in used_paths]
                        extra_entries_list: list[list[dict]] = []
                        extra_ok = True
                        for extra in extra_bbls:
                            gatherer._artifact_hashes[extra["disk_path"]] = extra["sha256"]
                            try:
                                rendered = _read_bbl_entries(extra["disk_path"], gatherer, use_projection=True)
                            except (BblIntegrityError, ParseError, UnicodeError, OSError):
                                extra_ok = False
                                break
                            cleaned = [dict(e, source_file=extra["label"]) for e in rendered if e["entry_type"].lower() != "ieeetranbstctl"]
                            if cleaned:
                                extra_entries_list.append(cleaned)
                        if extra_ok and extra_entries_list:
                            primary_bbls = [
                                next(
                                    (c for c in selected if c["disk_path"].resolve() == p.resolve()),
                                    dict(disk_path=p, logical_path=gatherer.source_label(p), label=gatherer.source_label(p),
                                         sha256=hashlib.sha256(p.read_bytes()).hexdigest(), layout=group_a["source_layout"]),
                                )
                                for p in gatherer.bbl_files
                            ]
                            ordered_chosen = primary_bbls + extra_bbls[:len(extra_entries_list)]
                            try:
                                source_mappings, scope_evidence, scope_conflicts = [], [], []
                                entries = _unify_multi_bbl_entries(aid, version, ordered_chosen,
                                    [entries, *extra_entries_list], source_mappings=source_mappings,
                                    scope_evidence=scope_evidence, scope_conflicts=scope_conflicts)
                                unify(aid, {version: entries})
                            except ParseError as exc:
                                record["supplement_bibliography_unresolved"] = dict(
                                    error=str(exc), files=[c["label"] for c in ordered_chosen])
                            else:
                                # File-scoped original keys cannot be flattened into one
                                # namespace: the body belongs to the primary compilation.
                                primary_aliases = {m["original_key"]: m["projected_key"]
                                                   for m in source_mappings if m["source_index"] == 0}
                                old_aliases = gatherer.bbl_key_aliases
                                gatherer.bbl_key_aliases = dict(primary_aliases)
                                gatherer.bbl_key_aliases.update({alias: primary_aliases.get(target, target)
                                                                for alias, target in old_aliases.items()})
                                record["bibliography_source_aliases"] = source_mappings
                                record["bibliography_scope_evidence"] = scope_evidence
                                record["bibliography_source_conflicts"] = scope_conflicts
                                for extra in extra_bbls[:len(extra_entries_list)]:
                                    gatherer.register_bbl(extra["disk_path"], "multi_root_union", gatherer.document_root, extra["logical_path"])
                                record["bibliography_evidence"] = entries
                                record["bibliography_files"] = [gatherer.source_label(p) for p in (*gatherer.bib_files, *gatherer.bbl_files)]
                                record["bibliography_sources"] = [
                                    dict(kind=".bbl", paths=[c["label"] for c in ordered_chosen])
                                ]
                                record["bbl_sources"] = gatherer.bbl_evidence
                                note_reason = rule_reason
                note = _note_for_used_bbl(aid, version, group_a, gatherer, entries, "converted", note_reason)
                if note_reason:
                    used_by_disk = {c["disk_path"].resolve(): c for c in group_a["candidates"]}
                    shas = [
                        used_by_disk[p.resolve()]["sha256"] if p.resolve() in used_by_disk
                        else hashlib.sha256(p.read_bytes()).hexdigest()
                        for p in gatherer.bbl_files
                    ]
                    note["bbl_sha256"] = "; ".join(shas)
                record["bbl_conversion_note"] = note
            elif not gatherer.bib_files and not gatherer.inline_bibliography:
                record["bbl_conversion_note"] = _note_for_used_bbl(
                    aid, version, group_a, gatherer, [], "not_converted",
                    "No bibliography request or citation in parsed TeX")
        return gatherer, body, entries, record, True
    if bbl_fallback and group_a["is_group_a"]:
        result, note = _attempt_group_a_fallback(
            aid, version, path, gatherer, group_a,
            record["error"], record.get("error_origin"),
            gather_completed=gather_completed,
            integrity_failed=integrity_failed,
            artifact_root=artifact_root,
        )
        if result is not None:
            fallback_entries, update = result
            record.update(update)
            return gatherer, body, fallback_entries, record, False
        record["bbl_conversion_note"] = note
    return gatherer, body, entries, record, False


def no_tex_bbl_entries(aid, version, path):
    """Đọc bibliography của phiên bản M1 ``no_tex_source`` chỉ còn đúng một ``.bbl``.

    Đề M2 giữ phiên bản không có TeX là bản ghi rỗng (không element, không
    hierarchy). Q&A M2 câu 2 cho phép đưa BBL đọc được vào bảng ``bibtex`` để
    không mất nguồn tham khảo. Không có thân bài nên không có ``\\cite`` để lọc:
    BBL do BibTeX/biber sinh ra vốn chỉ chứa mục đã được trích dẫn khi biên
    dịch, vì vậy mọi mục (trừ mục điều khiển IEEEtran) đều được giữ.
    Trả ``(entries, note)``; lỗi đọc là ``ParseError`` để caller ghi
    ``not_converted`` mà không dừng cả lượt chạy.
    """
    root = Path(path)
    files = sorted(p for p in root.rglob("*") if p.is_file())
    if len(files) != 1 or files[0].suffix.lower() != ".bbl":
        raise ParseError("No-TeX bibliography needs exactly one .bbl in the version directory")
    bbl = files[0]
    raw = bbl.read_bytes()
    label = bbl.relative_to(root).as_posix()
    sha = hashlib.sha256(raw).hexdigest()
    rendered = _read_bbl_entries(bbl, None, use_projection=False, aid=aid)
    entries = []
    for entry in rendered:
        if entry["entry_type"].lower() == "ieeetranbstctl":
            continue
        entry["source_file"] = label
        entry.setdefault("source_provenance", {"sha256": sha})
        entries.append(entry)
    if not entries:
        raise ParseError("No bibliography entries in no-TeX .bbl")
    note = dict(arxiv_id=aid, version=version, bbl_path=label, bbl_sha256=sha,
                source_layout="corpus_no_tex", status="converted_no_tex",
                entries=len(entries), reason="M1 no_tex_source; bibliography read from the version's .bbl")
    return entries, note


def bibliography(gatherer, body):
    entries = []
    gatherer.inline_bibliography = False
    pattern = re.compile(r"\\begin\s*\{thebibliography\}")
    while (match := pattern.search(mask_literals(body))):
        gatherer.inline_bibliography = True
        start = match.end()
        _, start = group(body, start)  # widest label argument
        raw, end = environment(body, start, "thebibliography")
        # Only exact source-defined, zero-argument aliases of \bibitem are
        # structural markers. Do not expand arbitrary bibliography macros or
        # commands occurring inside a field's balanced group.
        aliases = {name for name, definition in gatherer.macros.items()
                   if definition == (0, None, r"\bibitem")}
        if aliases:
            structural = "|".join(re.escape(n) for n in aliases | {"bibitem"})
            if re.search(r"\\(?:def|gdef|edef|xdef|let|newcommand|renewcommand|providecommand|DeclareRobustCommand)\s*\{?\s*\\(?:" + structural + r")(?![A-Za-z@])", raw):
                raise ParseError("Local bibliography marker redefinition requires scoped TeX semantics")
            rewritten, cursor = [], 0
            while cursor < len(raw):
                if raw[cursor] == "{":
                    _, stop = group(raw, cursor)
                elif raw[cursor] == "\\":
                    token, stop = command(raw, cursor)
                    if token in aliases:
                        rewritten.append(r"\bibitem")
                        gatherer.math_aliases_used.add("Bibliography marker alias from source: " + token + " -> bibitem")
                        cursor = stop
                        continue
                else:
                    stop = cursor + 1
                rewritten.append(raw[cursor:stop])
                cursor = stop
            raw = "".join(rewritten)
        raw = bibliography_groups(raw, gatherer)
        if re.search(r"\\(?:if[a-zA-Z]*|expandafter|else|fi)\b", raw):
            entries.extend(parse_bbl(r"\begin{thebibliography}{99}" + raw + r"\end{thebibliography}", enriched=True))
        else:
            entries.extend(parse_bibitems(raw, enriched=True))
        body = body[:match.start()] + "\n" + body[end:]
    if ("natbib" in gatherer.packages or (gatherer.document_class or "").startswith("revtex")
            or gatherer.document_class == "aa"):
        normalized = grouped_natbib_keys(body)
        if normalized != body:
            gatherer.math_aliases_used.add("Redundant groups around literal natbib keys removed")
        body = normalized
    if "shortcite" not in gatherer.macros and (
            "natbib" in gatherer.packages
            or any(p.startswith(("acl", "emnlp", "aaai", "ijcai", "naacl", "eacl")) for p in gatherer.packages)):
        # Chuẩn hóa kiểu trích năm; giữ key và kiểm tra bibliography như citeyear.
        probe = mask_root_inline_verbatim(mask_literals(body))
        edits, cursor = [], 0
        while cursor < len(probe):
            if probe[cursor] != "\\":
                cursor += 1
                continue
            token, end = command(probe, cursor)
            if token == "shortcite":
                edits.append((cursor, end))
            cursor = end
        for start, end in reversed(edits):
            body = body[:start] + r"\citeyear" + body[end:]
        if edits:
            gatherer.math_aliases_used.add("Source shortcite normalized to citeyear; citation keys unchanged")
    citations = citation_keys(bibliography_citation_probe(body, gatherer), allow_empty=getattr(gatherer, "tolerant", False))
    inline_keys = {e["key"] for e in entries}
    strings = {}
    for path in gatherer.bib_files:
        # BibTeX percentages inside a braced URL/abstract are data, not TeX comments.
        entries.extend(parse_bibtex(gatherer.read(path, comments=False), strings))
    missing = set(citations) - {"*"} - {e["key"] for e in entries}
    needs_bbl = bool(missing or gatherer.missing_bib_resources and (
        not inline_keys or "*" in citations))
    if needs_bbl and not gatherer.bbl_files:
        gatherer.fallback_bbl()
    refsection_evidence = _tex_refsection_evidence(gatherer.root, gatherer, body=body) if gatherer.bbl_files else {"has_evidence": False}
    for path in gatherer.bbl_files:
        try:
            rendered = _read_bbl_entries(
                path,
                gatherer,
                use_projection=True,
                allow_missing_global=refsection_evidence["has_evidence"],
                allow_conflicting_refsections=False,
                aid=gatherer.arxiv_id or "",
            )
        except ParseError as exc:
            raise ParseError(f"{gatherer.source_label(path)}: {exc}") from exc
        relative = gatherer.source_label(path)
        known = {e["key"] for e in entries}
        for entry in rendered:
            entry["source_file"] = relative
            # Verified .bib/inline fields take precedence; .bbl supplies absent keys.
            if entry["key"] not in known:
                entries.append(entry)
    if needs_bbl and gatherer.missing_bib_resources and not gatherer.bbl_files:
        raise ParseError(gatherer.missing_bib_resources[0]["error"] +
                         "; no .bbl associated with document root")
    bbl_key_aliases = _collect_bbl_key_aliases(entries)
    gatherer.bbl_key_aliases = bbl_key_aliases
    cited_targets = {bbl_key_aliases.get(c, c) for c in citations}
    controls = {entry["key"] for entry in entries if entry["entry_type"].lower()=="ieeetranbstctl"}
    gatherer.bst_control_keys = controls
    # Giữ ứng viên đã đọc từ đúng version đến khi biết citation thực sự được
    # gọi sau macro expansion; không xuất các entry chỉ có trong macro chưa dùng.
    gatherer.bibliography_candidates = [e for e in entries if e["key"] not in controls]
    # Manually rendered bibitems are included even without a \cite invocation.
    entries = [e for e in entries if e["entry_type"].lower()!="ieeetranbstctl" and (e["provider"].startswith("bibitem") or e["provider"] == "harvard_bbl" or "*" in citations or e["key"] in cited_targets)]
    missing = sorted(cited_targets - {"*"} - {e["key"] for e in entries})
    return body, entries, missing
