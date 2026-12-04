"""Nhận diện nhóm A và chọn BBL theo bằng chứng của đúng phiên bản."""
from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path, PurePosixPath
from .latex import BblIntegrityError, Gatherer, ParseError, mask_literals, root_document_inputs, root_selection_probe, safe_path


def _strip_tex_comments_bytes(raw: bytes) -> str:
    """Bỏ chú thích TeX ở mức byte để không vướng lỗi giải mã UTF-8 trong ghi chú."""
    active = bytearray()
    in_comment = False
    backslashes = 0
    for byte in raw:
        if in_comment:
            if byte in (10, 13):
                in_comment = False
                backslashes = 0
                active.append(byte)
            continue
        if byte == 37 and backslashes % 2 == 0:
            in_comment = True
            backslashes = 0
            continue
        active.append(byte)
        backslashes = backslashes + 1 if byte == 92 else 0
    return active.decode("latin-1")


def _tex_has_active_bibliography(tex_paths: list[Path]) -> bool:
    """Kiểm tra .tex có \\bibitem hoặc \\begin{thebibliography} đang hoạt động hay không."""
    for path in tex_paths:
        text = mask_literals(_strip_tex_comments_bytes(path.read_bytes()))
        text = re.sub(r"\\verb\*?([^\w\s])(?:(?!\1).)*\1", " ", text)
        if re.search(r"\\bibitem\b|\\begin\s*\{thebibliography\}", text):
            return True
    return False


def _tex_has_non_bbl_bib_resource(version_root: Path, tex_paths: list[Path]) -> bool:
    """Phát hiện nguồn BibTeX nằm trong tệp không mang đuôi .bib (ví dụ \\addbibresource{bib.tex})."""
    for path in tex_paths:
        text = mask_literals(_strip_tex_comments_bytes(path.read_bytes()))
        text = re.sub(r"\\verb\*?([^\w\s])(?:(?!\1).)*\1", " ", text)
        for match in re.finditer(r"\\(?:bibliography|addbibresource)(?:\s*\[[^\]]*\])?\s*\{([^{}]+)\}", text):
            for raw_target in match.group(1).split(","):
                target = raw_target.strip()
                if not target or re.search(r"[\\#{}$]", target) or ".." in target:
                    continue
                for base in (path.parent, version_root):
                    try:
                        candidate = safe_path(version_root, target, base)
                    except ParseError:
                        continue
                    if candidate.is_file() and candidate.suffix.lower() != ".bbl":
                        try:
                            sample = candidate.read_bytes()[:65536].decode("utf-8", errors="ignore")
                        except OSError:
                            continue
                        if re.search(r"(?m)^\s*@\s*[A-Za-z]+\s*[{(]", sample):
                            return True
    return False


def inspect_group_a(version_root: Path, arxiv_id: str | None, version: int | None, *, artifact_root=None) -> dict:
    """Xác định phiên bản nhóm A (có .bbl ở một trong hai layout, không .bib, không bibitem trong .tex)."""
    version_root = Path(version_root)
    paper = version_root.parent
    manifest_path = paper / "manifest.json"
    manifest_files = None
    policy = None
    if manifest_path.is_file():
        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            ver_record = (manifest.get("versions", {}).get(f"v{version}", {}) or {}) if version is not None else {}
            manifest_files = ver_record.get("files")
            policy = ver_record.get("bbl_policy")
        except (OSError, UnicodeError, json.JSONDecodeError):
            pass

    disk_files = (
        sorted(p for p in version_root.rglob("*") if p.is_file() and not p.is_symlink())
        if version_root.is_dir() else []
    )
    has_bib = (
        any(p.suffix.lower() == ".bib" for p in disk_files)
        or (isinstance(manifest_files, list) and any(str(f).lower().endswith(".bib") for f in manifest_files))
    )
    if has_bib:
        return {"is_group_a": False}

    corpus_bbl_paths = [p for p in disk_files if p.suffix.lower() == ".bbl"]
    has_corpus_bbl = bool(
        corpus_bbl_paths
        or (isinstance(manifest_files, list) and any(str(f).lower().endswith(".bbl") for f in manifest_files))
    )
    policy_items = policy.get("items", []) if isinstance(policy, dict) and isinstance(policy.get("items"), list) else []
    has_external_policy = bool(
        isinstance(policy, dict) and policy.get("index_path")
        and any(item.get("status") not in {"retained_conversion_failed", "removed_bib_present", "removed_bibitem_in_tex"}
                for item in policy_items)
    )
    ext_map = {}
    artifact_error = None
    if (isinstance(policy, dict) and policy.get("index_path")) or (paper / "bbl").exists():
        from .artifacts import verified_bbl_artifacts
        try:
            ext_map = verified_bbl_artifacts(version_root, arxiv_id, version, artifact_root=artifact_root)
        except BblIntegrityError as exc:
            artifact_error = str(exc)

    if not has_corpus_bbl and not ext_map and not has_external_policy and not artifact_error:
        return {"is_group_a": False}

    tex_paths = [p for p in disk_files if p.suffix.lower() == ".tex"]
    if _tex_has_active_bibliography(tex_paths) or _tex_has_non_bbl_bib_resource(version_root, tex_paths):
        return {"is_group_a": False}

    candidates = []
    for p in corpus_bbl_paths:
        rel = p.relative_to(version_root).as_posix()
        candidates.append(dict(
            disk_path=p,
            logical_path=rel,
            label=rel,
            sha256=hashlib.sha256(p.read_bytes()).hexdigest(),
            layout="corpus",
        ))
    for p, info in sorted(ext_map.items(), key=lambda kv: kv[1]["bbl_path"]):
        candidates.append(dict(
            disk_path=p,
            logical_path=info["bbl_path"],
            label=info.get("source_evidence_path") or info["bbl_path"],
            sha256=info["sha256"],
            layout="artifact",
        ))
    candidate_layouts = {c["layout"] for c in candidates}
    if candidate_layouts == {"corpus"} and not artifact_error:
        source_layout = "corpus"
    elif "artifact" in candidate_layouts or has_external_policy or artifact_error:
        source_layout = "artifact"
    else:
        source_layout = "corpus"

    if len(candidates) == 1:
        summary_path = candidates[0]["label"]
        summary_sha = candidates[0]["sha256"]
    elif candidates:
        summary_path = "; ".join(c["label"] for c in candidates)
        summary_sha = ""
    elif policy_items:
        external_items = [item for item in policy_items if item.get("status") != "retained_conversion_failed"]
        summary_path = "; ".join(
            item.get("source_evidence_path") or item.get("bbl_path", "") for item in external_items
        )
        summary_sha = external_items[0].get("bbl_sha256", "") if len(external_items) == 1 else ""
    else:
        summary_path = ""
        summary_sha = ""

    return {
        "is_group_a": True,
        "source_layout": source_layout,
        "candidates": candidates,
        "artifact_error": artifact_error,
        "summary_path": summary_path,
        "summary_sha256": summary_sha,
    }


def _scan_refsection_markers(text: str) -> tuple[bool, bool, int]:
    """Quét dấu hiệu gói biblatex và phân đoạn refsection trong văn bản TeX đã che literal."""
    has_biblatex_pkg = bool(
        re.search(r"\\(?:usepackage|RequirePackage)(?:\s*\[[^\]]*\])?\s*\{[^{}]*\bbiblatex\b[^{}]*\}", text)
    )
    has_refsection_opt = bool(
        re.search(
            r"\\(?:usepackage|RequirePackage)\s*\[[^\]]*\brefsection\s*=\s*(?!none\b)[A-Za-z0-9+]+[^\]]*\]"
            r"\s*\{[^{}]*\bbiblatex\b[^{}]*\}",
            text,
        )
    )
    explicit_count = len(re.findall(r"\\begin\s*\{refsection\}|\\newrefsection\b", text))
    return has_biblatex_pkg, has_refsection_opt, explicit_count


def _tex_refsection_evidence(version_root: Path, gatherer, body: str | None = None) -> dict:
    """Thu thập bằng chứng refsection hợp lệ từ TeX (khi body sạch hoặc quét rẻ nguồn khi TeX lỗi)."""
    has_pkg = "biblatex" in getattr(gatherer, "packages", set()) if gatherer is not None else False
    has_opt = False
    explicit_count = 0

    if body is not None and gatherer is not None and getattr(gatherer, "document_root", None) is not None:
        chunks = [mask_literals(body)]
        try:
            raw_root = gatherer.read_bytes(gatherer.document_root) if hasattr(gatherer, "read_bytes") else gatherer.document_root.read_bytes()
            chunks.append(mask_literals(_strip_tex_comments_bytes(raw_root)))
        except (OSError, ParseError):
            pass
        for chunk in chunks:
            pkg_hit, opt_hit, count = _scan_refsection_markers(chunk)
            has_pkg = has_pkg or pkg_hit
            has_opt = has_opt or opt_hit
            explicit_count += count
    else:
        tex_paths: list[Path] = []
        if gatherer is not None and getattr(gatherer, "document_root", None) is not None:
            tex_paths = [gatherer.document_root]
        elif gatherer is not None and getattr(gatherer, "candidate_roots", None):
            tex_paths = list(gatherer.candidate_roots)
        elif version_root.is_dir():
            probe_gatherer = Gatherer(version_root)
            try:
                probe_gatherer._discover_roots()
                tex_paths = list(probe_gatherer.candidate_roots)
            except (ParseError, OSError):
                tex_paths = []
            if not tex_paths:
                tex_paths = sorted(p for p in version_root.rglob("*.tex") if p.is_file() and not p.is_symlink())
        visited: set[Path] = set()
        queue = list(tex_paths)
        total_bytes = 0
        while queue and len(visited) < 64:
            cur = queue.pop(0)
            resolved = cur.resolve()
            if resolved in visited:
                continue
            visited.add(resolved)
            try:
                raw = cur.read_bytes()
            except OSError:
                continue
            total_bytes += len(raw)
            if len(raw) > 4 * 1024 * 1024 or total_bytes > 8 * 1024 * 1024:
                continue
            cleaned = mask_literals(_strip_tex_comments_bytes(raw))
            cleaned = re.sub(r"\\verb\*?([^\w\s])(?:(?!\1).)*\1", " ", cleaned)
            pkg_hit, opt_hit, count = _scan_refsection_markers(cleaned)
            has_pkg = has_pkg or pkg_hit
            has_opt = has_opt or opt_hit
            explicit_count += count
            try:
                edges = root_document_inputs(root_selection_probe(raw.decode("latin-1")), fragment=True, strict=False)
            except ParseError:
                edges = []
            for _, target in edges:
                if not target or re.search(r"[\\#{}$]", target) or ".." in target or target.lower().endswith(".bbl"):
                    continue
                names = [target] if target.lower().endswith(".tex") else [target, target + ".tex"]
                for base in (cur.parent, version_root):
                    found = None
                    for cand in names:
                        try:
                            cand_path = safe_path(version_root, cand, base)
                        except ParseError:
                            continue
                        if cand_path.is_file():
                            found = cand_path
                            break
                    if found is not None and found.resolve() not in visited:
                        queue.append(found)
                        break

    return {
        "has_evidence": bool(has_pkg and (explicit_count > 0 or has_opt)),
        "explicit_count": explicit_count,
        "has_auto_option": has_opt,
    }


def _root_bib_info(version_root: Path, root_path: Path, probe: str) -> dict:
    """Thu thập dấu hiệu trích dẫn và yêu cầu thư mục của một root \\documentclass."""
    visited = set()
    queue = [(root_path, probe, False)]
    has_bib_or_cite = False
    has_bibunits_pkg = False
    putbib_count = 0
    bibunit_env_count = 0
    bib_targets: list[str] = []
    total_bytes = 0

    while queue and len(visited) < 64:
        current, cur_probe, is_frag = queue.pop(0)
        resolved = current.resolve()
        if resolved in visited:
            continue
        visited.add(resolved)
        if re.search(
            r"\\(?:[cC]ite[a-zA-Z]*|nocite|bibliography|addbibresource|printbibliography|putbib)\b",
            cur_probe,
        ):
            has_bib_or_cite = True
        if re.search(
            r"\\(?:usepackage|RequirePackage)(?:\s*\[[^\]]*\])?\s*\{[^{}]*\bbibunits\b[^{}]*\}",
            cur_probe,
        ):
            has_bibunits_pkg = True
        putbib_count += len(re.findall(r"\\putbib\b", cur_probe))
        bibunit_env_count += len(re.findall(r"\\begin\s*\{bibunit\}", cur_probe))
        for match in re.finditer(r"\\(?:bibliography|addbibresource)(?:\s*\[[^\]]*\])?\s*\{([^{}]+)\}", cur_probe):
            for raw_target in match.group(1).split(","):
                target = raw_target.strip()
                if target and not re.search(r"[\\#{}$]", target) and ".." not in target:
                    stem = PurePosixPath(target).stem
                    if stem and stem not in bib_targets:
                        bib_targets.append(stem)
        for match in re.finditer(r"\\input\s*\{\s*([^{}]+?\.bbl)\s*\}", cur_probe, re.IGNORECASE):
            target = match.group(1).strip()
            if target and not re.search(r"[\\#{}$]", target) and ".." not in target:
                has_bib_or_cite = True
                stem = PurePosixPath(target).stem
                if stem and stem not in bib_targets:
                    bib_targets.append(stem)
        try:
            edges = root_document_inputs(cur_probe, fragment=is_frag, strict=False)
        except ParseError:
            edges = []
        for _, target in edges:
            if not target or re.search(r"[\\#{}$]", target) or ".." in target:
                continue
            if target.lower().endswith(".bbl"):
                has_bib_or_cite = True
                stem = PurePosixPath(target).stem
                if stem and stem not in bib_targets:
                    bib_targets.append(stem)
                continue
            names = [target] if target.lower().endswith(".tex") else [target, target + ".tex"]
            for base in (current.parent, version_root):
                found = None
                for cand in names:
                    try:
                        p = safe_path(version_root, cand, base)
                    except ParseError:
                        continue
                    if p.is_file():
                        found = p
                        break
                if found is not None and found.resolve() not in visited:
                    try:
                        raw = found.read_bytes()
                    except OSError:
                        break
                    total_bytes += len(raw)
                    if len(raw) <= 4 * 1024 * 1024 and total_bytes <= 8 * 1024 * 1024:
                        queue.append((found, root_selection_probe(raw.decode("latin-1")), True))
                    break

    return {
        "has_bib_or_cite": has_bib_or_cite,
        "bib_targets": bib_targets,
        "has_bibunits_pkg": has_bibunits_pkg,
        "putbib_count": putbib_count,
        "bibunit_env_count": bibunit_env_count,
    }


def _dedup_identical_bbls(candidates: list[dict], preferred_dir: Path | None = None) -> list[dict]:
    """Khử bản sao .bbl có cùng stem và cùng SHA-256 (ví dụ thư mục mirror)."""
    grouped: dict[tuple[str, str], list[dict]] = {}
    for cand in candidates:
        key = (PurePosixPath(cand["logical_path"]).stem, cand["sha256"])
        grouped.setdefault(key, []).append(cand)
    deduped = []
    pref_resolved = preferred_dir.resolve() if preferred_dir is not None else None
    for items in grouped.values():
        if len(items) == 1:
            deduped.append(items[0])
            continue
        chosen = None
        if pref_resolved is not None:
            for cand in items:
                if cand["disk_path"].resolve().parent == pref_resolved:
                    chosen = cand
                    break
        if chosen is None:
            chosen = min(
                items,
                key=lambda c: (len(PurePosixPath(c["logical_path"]).parts), c["logical_path"]),
            )
        deduped.append(chosen)
    return sorted(deduped, key=lambda c: c["label"])


def _select_bbl_candidates(version_root: Path, candidates: list[dict], gatherer) -> tuple[str, list[dict], str]:
    """Chọn ứng viên .bbl theo thứ tự quy tắc 1 -> 2 -> 3 -> 4 của Nhóm A."""
    if len(candidates) == 1:
        return "single", [candidates[0]], "single_bbl_fallback"

    preferred_dir = gatherer.document_root.parent if (gatherer is not None and gatherer.document_root is not None) else None
    deduped = _dedup_identical_bbls(candidates, preferred_dir=preferred_dir)

    if gatherer is not None and getattr(gatherer, "candidate_roots", None):
        roots = list(gatherer.candidate_roots)
        probes = dict(gatherer.root_probes)
        roles = dict(gatherer.root_roles)
    else:
        probe_gatherer = Gatherer(version_root)
        try:
            probe_gatherer._discover_roots()
            roots = list(probe_gatherer.candidate_roots)
            probes = dict(probe_gatherer.root_probes)
            roles = dict(probe_gatherer.root_roles)
        except (ParseError, OSError):
            roots, probes, roles = [], {}, {}

    bib_info = {
        r: _root_bib_info(version_root, r, probes.get(r, ""))
        for r in roots
    }

    def _try_single_root(target_root: Path) -> tuple[str, list[dict], str] | None:
        root_stem = target_root.stem
        # Quy tắc 1: .bbl có stem trùng stem của root \documentclass đang biên dịch.
        stem_matches = [c for c in deduped if PurePosixPath(c["logical_path"]).stem == root_stem]
        if len(stem_matches) == 1:
            return "single", [stem_matches[0]], "rule_1_root_stem_match"
        if len(stem_matches) > 1:
            return (
                "ambiguous",
                candidates,
                "Ambiguous .bbl files: "
                + ", ".join(c["label"] for c in candidates)
                + f" (conflicting .bbl checksums for root stem '{root_stem}')",
            )
        # Quy tắc 2: .bbl khớp tên trong \bibliography{...}/\addbibresource{...} của root.
        req_stems: list[str] = []
        if gatherer is not None and getattr(gatherer, "bibliography_requests", None):
            for req in gatherer.bibliography_requests:
                for raw_target in req.get("target", "").split(","):
                    t = raw_target.strip()
                    if t and not re.search(r"[\\#{}$]", t) and ".." not in t:
                        stem = PurePosixPath(t).stem
                        if stem and stem not in req_stems:
                            req_stems.append(stem)
        for stem in bib_info.get(target_root, {}).get("bib_targets", []):
            if stem not in req_stems:
                req_stems.append(stem)
        if req_stems:
            req_matches = [c for c in deduped if PurePosixPath(c["logical_path"]).stem in set(req_stems)]
            if len(req_matches) == 1:
                return "single", [req_matches[0]], "rule_2_bib_request_match"
            if len(req_matches) > 1:
                return (
                    "ambiguous",
                    candidates,
                    "Ambiguous .bbl files: "
                    + ", ".join(c["label"] for c in candidates)
                    + f" (multiple .bbl files match bibliography request {sorted(set(req_stems))})",
                )
        return None

    def _try_multi_root_union() -> tuple[str, list[dict], str] | None:
        if len(roots) < 2 or len(deduped) < 2:
            return None
        by_stem: dict[str, list[dict]] = {}
        for cand in deduped:
            by_stem.setdefault(PurePosixPath(cand["logical_path"]).stem, []).append(cand)
        if any(len(items) != 1 for items in by_stem.values()):
            return None

        doc_root = gatherer.document_root.resolve() if (gatherer is not None and gatherer.document_root is not None) else None

        def _root_sort_key(pair: tuple[Path, dict]):
            r, c = pair
            is_primary = 0 if (doc_root is not None and r.resolve() == doc_root) else (0 if not roles.get(r) else 1)
            rel = r.relative_to(version_root).as_posix()
            return (is_primary, len(PurePosixPath(rel).parts), rel, c["label"])

        roots_by_stem: dict[str, list[Path]] = {}
        for r in roots:
            roots_by_stem.setdefault(r.stem, []).append(r)
        matched_pairs: list[tuple[Path, dict]] = []
        exact_ok = True
        for stem, items in by_stem.items():
            stem_roots = roots_by_stem.get(stem, [])
            if len(stem_roots) != 1:
                exact_ok = False
                break
            matched_pairs.append((stem_roots[0], items[0]))
        if exact_ok and len(matched_pairs) >= 2 and any(bib_info.get(r, {}).get("has_bib_or_cite") for r, _ in matched_pairs):
            ordered = sorted(matched_pairs, key=_root_sort_key)
            return "union", [c for _, c in ordered], "rule_3_multi_root_union"

        # S4 cặp root-bbl theo tiền tố: số .bbl = số root (>= 2) và mỗi stem .bbl là tiền tố DUY NHẤT của đúng 1 root.
        if len(deduped) == len(roots):
            prefix_pairs: list[tuple[Path, dict]] = []
            prefix_ok = True
            for cand in deduped:
                bbl_stem = PurePosixPath(cand["logical_path"]).stem
                prefix_roots = [r for r in roots if bbl_stem and r.stem.startswith(bbl_stem)]
                if len(prefix_roots) != 1:
                    prefix_ok = False
                    break
                prefix_pairs.append((prefix_roots[0], cand))
            if (
                prefix_ok
                and len({r for r, _ in prefix_pairs}) == len(roots)
                and any(bib_info.get(r, {}).get("has_bib_or_cite") for r, _ in prefix_pairs)
            ):
                ordered = sorted(prefix_pairs, key=_root_sort_key)
                return "union", [c for _, c in ordered], "rule_3_multi_root_prefix_union"
        return None

    def _try_bibunits_union(target_roots: list[Path]) -> tuple[str, list[dict], str] | None:
        if len(deduped) < 2:
            return None
        parsed_units: list[tuple[int, dict]] = []
        seen_nums: set[int] = set()
        for cand in deduped:
            stem = PurePosixPath(cand["logical_path"]).stem
            match = re.fullmatch(r"bu([1-9]\d*)", stem)
            if not match:
                return None
            unit_num = int(match.group(1))
            if unit_num in seen_nums:
                return None
            seen_nums.add(unit_num)
            parsed_units.append((unit_num, cand))
        parsed_units.sort(key=lambda pair: pair[0])
        if [num for num, _ in parsed_units] != list(range(1, len(deduped) + 1)):
            return None

        doc_root = gatherer.document_root.resolve() if (gatherer is not None and gatherer.document_root is not None) else None
        gatherer_pkgs = getattr(gatherer, "packages", set()) if gatherer is not None else set()
        for root_path in target_roots:
            info = bib_info.get(root_path, {})
            has_pkg = info.get("has_bibunits_pkg") or (
                doc_root is not None and root_path.resolve() == doc_root and "bibunits" in gatherer_pkgs
            )
            unit_count = info.get("putbib_count", 0) or info.get("bibunit_env_count", 0)
            if has_pkg and unit_count == len(deduped):
                return "union", [cand for _, cand in parsed_units], "rule_s4_bibunits_union"
        return None

    # Kiểm tra trước nếu Gatherer đã chọn root chính nhưng có supplement bị loại trừ mang .bbl riêng (Quy tắc 3).
    if gatherer is not None and gatherer.document_root is not None:
        root_sel = getattr(gatherer, "root_selection", None) or {}
        if root_sel.get("excluded_supplements") or len(roots) >= 2:
            union_res = _try_multi_root_union()
            if union_res is not None:
                return union_res
        if len(getattr(gatherer, "bbl_files", [])) == 1 and len(deduped) == 1:
            used_path = gatherer.bbl_files[0].resolve()
            if deduped[0]["disk_path"].resolve() == used_path:
                assoc_rule = (
                    "rule_2_bib_request_match"
                    if any(ev.get("association") in {"bibliography_request", "explicit_input"}
                           for ev in getattr(gatherer, "bbl_evidence", []))
                    else "rule_1_root_stem_match"
                )
                return "single", [deduped[0]], assoc_rule
        res = _try_single_root(gatherer.document_root)
        if res is not None:
            return res
        bu_res = _try_bibunits_union([gatherer.document_root])
        if bu_res is not None:
            return bu_res

    # Nếu chưa xác định được document_root duy nhất (ví dụ Gatherer báo lỗi nhiều root):
    if gatherer is None or gatherer.document_root is None:
        if len(roots) == 1:
            res = _try_single_root(roots[0])
            if res is not None:
                return res
            bu_res = _try_bibunits_union([roots[0]])
            if bu_res is not None:
                return bu_res
        elif roots and len({r.stem for r in roots}) == 1:
            # Tất cả root đều chung một stem (ví dụ bản sao khác chỉnh sửa nhỏ).
            res = _try_single_root(roots[0])
            if res is not None:
                return res
            bu_res = _try_bibunits_union(roots)
            if bu_res is not None:
                return bu_res
        elif len(roots) >= 2:
            citing_roots = [r for r in roots if bib_info.get(r, {}).get("has_bib_or_cite")]
            if len(citing_roots) == 1:
                non_citing_stems = {r.stem for r in roots if r != citing_roots[0]}
                if not any(PurePosixPath(c["logical_path"]).stem in non_citing_stems for c in deduped):
                    res = _try_single_root(citing_roots[0])
                    if res is not None:
                        return res
                    bu_res = _try_bibunits_union([citing_roots[0]])
                    if bu_res is not None:
                        return bu_res
            union_res = _try_multi_root_union()
            if union_res is not None:
                return union_res

    # Quy tắc 4: còn lại -> not_converted với lý do cụ thể.
    if not roots:
        detail = "no \\documentclass root found to disambiguate candidates"
    elif len(roots) >= 2 and not any(bib_info.get(r, {}).get("has_bib_or_cite") for r in roots):
        detail = "multiple independent roots lack bibliography/citation evidence"
    elif len(roots) == 1:
        detail = f"root {roots[0].relative_to(version_root).as_posix()} stem and bibliography requests do not uniquely match candidates"
    else:
        root_labels = ", ".join(r.relative_to(version_root).as_posix() for r in roots[:4])
        detail = f"candidates do not uniquely map 1-to-1 to independent roots ({root_labels})"
    return (
        "ambiguous",
        candidates,
        "Ambiguous .bbl files: " + ", ".join(c["label"] for c in candidates) + f" ({detail})",
    )
