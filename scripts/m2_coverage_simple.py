"""Thin Colab orchestration; frozen parser/engine are never modified.

Only the coordinator calls the frozen engine or writes durable files.
Member finalization streams publication row groups and retains opaque evidence.
"""
from __future__ import annotations
import argparse
from collections import Counter
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import uuid
import zipfile

RUNTIME_SHA = "36c47d174c604177054fb9d2f260e0ccaad1b001"
PARSER_SHA = "7c1482b5006eadf09f37575dc276cb92336ebc8e"
PARSER_FP = "94b3cdd49f7d6a482f0fa0d406d2ad65fb135a7ccfd9221a70bb220f465ffa46"


def engine():
    from scripts import m2_coverage_colab as m
    if (m.PARSER_SHA, m.PARSER_FP) != (PARSER_SHA, PARSER_FP):
        raise ValueError("Wrong frozen engine/parser pair")
    return m


def member_range(student):
    m = engine()
    numbers = [n for n in range(1, 201) if m.archive.expected_ids(n)[0] == student]
    if len(numbers) != 50:
        raise ValueError("Select a Group 10 STUDENT_ID")
    return numbers[0], numbers[-1]


def discover_inputs(drive, student, start, end):
    """Try standard paths first; bounded shallow fallback follows shortcuts.

    File contents are not read here. The frozen engine subsequently verifies
    manifest headers and full source/archive checksums at their normal stages.
    """
    drive = Path(drive)
    mydrive = drive / "MyDrive"
    expected = {f"cohort_{n:04d}_corpus" for n in range(start, end + 1)}
    found = {}
    visited = set()

    def inspect(folder):
        if not folder.is_dir():
            return
        real = folder.resolve(strict=True)
        if real in visited:
            return
        visited.add(real)
        for stem in expected:
            paths = [folder / (stem + suffix) for suffix in
                     (".tar.gz", ".manifest.json", ".tar.gz.sha256")]
            if not any(p.exists() for p in paths):
                continue
            missing = [str(p) for p in paths if not p.is_file()]
            if missing:
                raise ValueError("Missing M1 triplet files: " + ", ".join(missing))
            if stem in found:
                raise ValueError(f"Duplicate cohort {stem}: {found[stem]} and {folder}")
            found[stem] = real

    bases = [mydrive / "M1-pipeline-optimization-full" / student,
             mydrive / "M2_ALL_ARCHIVES" / student,
             mydrive / student]
    for base in bases:
        for folder in (base / "archives", base / "01_archives", base):
            inspect(folder)
    if set(found) != expected:
        # Metadata-only fallback, no unbounded rglob of Google Drive. Keep the
        # scan away from output trees; resolve visited paths to stop link cycles.
        queue = [(mydrive, 0)]
        scanned = set()
        while queue:
            folder, depth = queue.pop(0)
            if not folder.is_dir():
                continue
            real = folder.resolve(strict=True)
            if real in scanned:
                continue
            scanned.add(real)
            if len(scanned) > 300:
                raise ValueError("Input discovery limit reached; add a MyDrive shortcut named M1-pipeline-optimization-full")
            inspect(folder)
            if depth < 4:
                for child in sorted(folder.iterdir()):
                    if child.name.startswith(("M2_", ".")) and child.name != "M2_ALL_ARCHIVES":
                        continue
                    if child.is_dir():
                        queue.append((child, depth + 1))
    missing = sorted(expected - set(found))
    if missing:
        raise ValueError("Missing input under " + str(mydrive) + ": " + ", ".join(missing) +
                         "; expected <M1-pipeline-optimization-full>/<STUDENT_ID>/archives (or 01_archives)")
    return sorted({str(p) for p in found.values()})


def configure(student, input_root, output_root, scratch="/content/m2-coverage-first-scratch", *, start_cohort=None, end_cohort=None):
    """Use only the explicitly selected roots; never discover an alternative.

    Validate selected manifests/ownership/sidecars and archive hashes before any
    parse. The frozen engine retains its own source checks and all audit gates.
    The shared root must already exist; only a unique temporary permission probe
    is written here. Member/campaign directories are created by the engine.
    """
    m = engine()
    assigned_start, assigned_end = member_range(student)
    start = assigned_start if start_cohort is None else start_cohort
    end = assigned_end if end_cohort is None else end_cohort
    if (type(start) is not int or type(end) is not int or
            not assigned_start <= start <= end <= assigned_end):
        raise ValueError(f'Selected range must belong to {student}: {assigned_start:04d}-{assigned_end:04d}')
    paths = {}
    for label, value in [('INPUT_ROOT', input_root), ('OUTPUT_ROOT', output_root)]:
        if not isinstance(value, str) or not value.strip() or not Path(value).is_absolute():
            raise ValueError(label + ' must be an explicit absolute directory path')
        path = Path(value)
        if not path.is_dir():
            raise ValueError(label + ' must be an existing directory: ' + str(path))
        paths[label] = path
    source, output = paths['INPUT_ROOT'], paths['OUTPUT_ROOT']
    resolved_source, resolved_output = source.resolve(strict=True), output.resolve(strict=True)
    overlap = resolved_source.is_relative_to(resolved_output) or resolved_output.is_relative_to(resolved_source)
    # OS-resolvable symlinks/aliases are checked too. Drive folder-ID equality
    # across different FUSE mounts/accounts is not inferred from path strings.
    for first, second in [(source, output), (output, source)]:
        for parent in [second, *second.parents]:
            try: overlap = overlap or first.samefile(parent)
            except OSError: pass
    if overlap:
        raise ValueError('INPUT_ROOT and OUTPUT_ROOT overlap: ' + str(source) + ' ; ' + str(output))
    m.progress('Explicit selected paths; no input discovery/fallback', student_id=student,
               input_root=str(source), output_root=str(output), start_cohort=start, end_cohort=end, workers=2)
    try:
        with tempfile.TemporaryDirectory(prefix='.m2-write-probe-', dir=output) as tmp:
            probe = Path(tmp) / 'probe'
            token = uuid.uuid4().bytes
            probe.write_bytes(token)
            if probe.read_bytes() != token:
                raise OSError('Write/read-back differs')
    except OSError as error:
        raise ValueError('OUTPUT_ROOT needs read/write directory permission: ' + str(output)) from error
    missing = [str(source / (f'cohort_{n:04d}_corpus' + suffix))
               for n in range(start, end + 1) for suffix in ('.tar.gz', '.manifest.json', '.tar.gz.sha256')
               if not (source / (f'cohort_{n:04d}_corpus' + suffix)).is_file()]
    if missing:
        raise ValueError('Missing selected M1 triplet files: ' + ', '.join(missing))
    items = {}
    for n in range(start, end + 1):
        items[n] = m.inspect_triplet(source, n)
        stem = f'cohort_{n:04d}_bbl_artifacts'
        if any((source / (stem + suffix)).exists() for suffix in ('.tar.gz', '.manifest.json', '.tar.gz.sha256')):
            m.inspect_triplet(source, n, 'bbl_artifacts')
    for n, item in items.items():
        path = source / item['archive']
        m.progress('Verify selected M1 archive SHA-256', cohort=n, path=str(path))
        if m.filehash(path) != item['sha256']:
            raise ValueError('Selected INPUT_ROOT archive checksum differs: ' + str(path))
    return dict(student_id=student, start_cohort=start, end_cohort=end, workers=2,
                input_roots=[str(source)], output_root=str(output),
                scratch_root=str(scratch), runtime_sha=RUNTIME_SHA,
                parse_timeout_seconds=300, local_development=False, resume_lock_token="")


def report(config):
    m = engine()
    ctx = m.context(config)
    ctx['scratch'].mkdir(parents=True, exist_ok=True)
    summary, records = m.summarize([ctx])
    observations = [m.read(p) for p in (ctx['campaign'] / 'reports').glob('resources-*.json')]
    summary.update(campaign=str(ctx['campaign']), failed_or_nonbody_versions=
                   summary['versions'] - sum(summary['statuses'].get(s, 0) for s in ('strict_success', 'partial_success')),
                   peak_observed_process_tree_rss_bytes=max((r['peak_process_tree_rss_bytes'] for r in observations), default=None),
                   ram_scope='100ms sampled coordinator+descendants RSS sum per observed cohort; shared pages may double count',
                   bibliography_records=summary['rows'].get('bibtex', 0))
    m.progress('Member report; audited results only', **summary)
    return summary


def tool_identity():
    path = Path(__file__).resolve()
    m = engine()
    git = ['git', '-c', 'safe.directory=' + path.parents[1].as_posix(), '-C', str(path.parents[1])]
    head = subprocess.check_output(git + ['rev-parse', 'HEAD'], text=True).strip()
    return dict(commit=head, helper_sha256=m.filehash(path))


def verify_export(root, **kwargs):
    # A rejected native audit can retain Parquet handles in traceback locals.
    # Release only those finished frames before our test-owned/local scratch is
    # removed on Windows; retain the original error, traceback and all guards.
    import traceback
    try:
        return engine().cf.verify_export(root, **kwargs)
    except BaseException as error:
        traceback.clear_frames(error.__traceback__)
        raise


def verified_package(ctx, number, local):
    """Same receipt predicates as the frozen completed(); retain local audit copy.

    This adapter avoids copying/re-auditing each Drive package twice solely to
    keep its verified local row groups for finalization. No parser is invoked.
    """
    m = engine()
    receipt = m.read(ctx['campaign'] / 'completed' / f'{number:04d}.json')
    if receipt['number'] != number or receipt['identity_sha256'] != m.sha(m.encoded(ctx['identity'])):
        raise ValueError('Completed receipt identity differs')
    source = ctx['campaign'] / receipt['package']
    if not source.resolve().is_relative_to(ctx['campaign'].resolve()) or not source.is_file():
        raise ValueError('Missing/unsafe completed package')
    package = local / 'package.zip'
    shutil.copyfile(source, package)
    if m.filehash(package) != receipt['package_sha256']:
        raise ValueError('Completed package checksum differs')
    root = local / 'export'
    m.unpack_package(package, root)
    verify_export(root)
    manifest = m.read(root / 'manifest.json')
    versions = m.read(root / 'version_results.json')
    if (manifest['identity'] != ctx['identity'] or manifest['scope'] != 'cohort' or
        manifest['cohort'] != number or manifest['rows'] != receipt['rows'] or
        len(versions) != receipt['versions'] or manifest['versions'] != len(versions) or
        dict(Counter(r['status'] for r in versions)) != receipt['statuses'] or
        len(manifest['provenance']) != receipt['publications'] or
        len({p['arxiv_id'] for p in manifest['provenance']}) != receipt['publications'] or
        receipt.get('table_payload_sha256') != m.sha(m.encoded(manifest['provenance']))):
        raise ValueError('Receipt completeness/scope differs')
    return root, receipt, manifest, versions


def finalize(config):
    """One selected complete member campaign; no cross-campaign/publication merge.

    All versions of each publication already share a native cohort union.
    Preserve publication row groups exactly; reject duplicate ownership/IDs.
    Partial data remains explicitly dataset_ready=False even with 50 receipts.
    """
    import pyarrow.parquet as pq
    m = engine()
    ctx = m.context(config)
    ctx['scratch'].mkdir(parents=True, exist_ok=True)
    missing = [n for n in ctx['items'] if not (ctx['campaign'] / 'completed' / f'{n:04d}.json').is_file()]
    if missing:
        raise ValueError('Finalize needs all selected audited cohorts; missing ' + ','.join(f'{n:04d}' for n in missing))
    identity = tool_identity()
    receipts = {str(n): m.filehash(ctx['campaign'] / 'completed' / f'{n:04d}.json') for n in sorted(ctx['items'])}
    release = dict(campaign_identity_sha256=m.sha(m.encoded(ctx['identity'])), receipt_sha256=receipts, tools=identity)
    target = ctx['campaign'] / ('member-export-' + m.sha(m.encoded(release))[:20])
    with m.writer(ctx):
        if (target / 'COMPLETE.json').exists():
            marker = m.read(target / 'COMPLETE.json')
            if marker.get('release') != release or marker.get('dataset_ready') is not False:
                raise ValueError('Finalized identity differs')
            # Re-audit frozen source receipts and packages too; no trusted-log shortcut.
            for n in sorted(ctx['items']):
                if not m.completed(ctx, n):
                    raise ValueError('Missing source completion')
            with tempfile.TemporaryDirectory(dir=ctx['scratch']) as tmp:
                root = Path(tmp)
                manifest = m.read(target / 'manifest.json')
                for name in [*manifest['checksums'], 'manifest.json', 'COMPLETE.json']:
                    path = m.archive.safe(root, name)
                    path.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copyfile(target / name, path)
                verify_export(root)
            return dict(output=str(target), reused=True, dataset_ready=False)
        with tempfile.TemporaryDirectory(prefix='member-finalize-', dir=ctx['scratch']) as tmp:
            stage = Path(tmp)
            schemas = m.cf.arrow_schemas()
            writers = {n: pq.ParquetWriter(stage / (n + '.parquet'), s, compression='zstd') for n, s in schemas.items()}
            counts = Counter(); versions = []; proofs = []; seen = set(); omitted = []
            try:
                with zipfile.ZipFile(stage / 'raw_and_audit.zip', 'x', compression=zipfile.ZIP_STORED) as evidence:
                    for n in sorted(ctx['items']):
                        m.progress('Finalize re-audit/append; no parsing', cohort=n)
                        with tempfile.TemporaryDirectory(dir=stage) as local:
                            root, receipt, manifest, rows = verified_package(ctx, n, Path(local))
                            if m.filehash(ctx['campaign'] / 'completed' / f'{n:04d}.json') != receipts[str(n)]:
                                raise ValueError('Source receipt changed during finalization')
                            for proof in manifest['provenance']:
                                if proof['arxiv_id'] in seen:
                                    raise ValueError('Duplicate publication across cohorts')
                                seen.add(proof['arxiv_id'])
                            for name, writer in writers.items():
                                with pq.ParquetFile(root / (name + '.parquet')) as file:
                                    for group in range(file.num_row_groups):
                                        table = file.read_row_group(group)
                                        writer.write_table(table, row_group_size=max(1, len(table)))
                                        counts[name] += len(table)
                            for kind in ('raw', 'audit'):
                                for path in sorted((root / kind).glob('*.json.gz')):
                                    info = zipfile.ZipInfo(path.relative_to(root).as_posix(), (1980, 1, 1, 0, 0, 0))
                                    with path.open('rb') as src, evidence.open(info, 'w') as dst:
                                        shutil.copyfileobj(src, dst, 1024**2)
                            versions.extend(rows); proofs.extend(manifest['provenance'])
                            omitted.append(dict(cohort=n, omitted_m1_publications=receipt['omitted_m1_publications']))
            finally:
                for writer in writers.values():
                    writer.close()
            (stage / 'version_results.json').write_bytes(m.encoded(versions))
            m.write_csv(stage / 'version_results.csv', versions)
            statuses = dict(Counter(r['status'] for r in versions))
            summary = dict(scope_complete=True, dataset_ready=False, output_label='PARTIAL_COVERAGE_FIRST',
                           cohorts=sorted(ctx['items']), publications=len(proofs), versions=len(versions), statuses=statuses,
                           rows=dict(counts), omitted_m1_publications=omitted,
                           strict_success_rate=statuses.get('strict_success', 0)/len(versions) if versions else None,
                           body_export_coverage_rate=sum(statuses.get(s,0) for s in ('strict_success','partial_success'))/len(versions) if versions else None)
            (stage / 'benchmark_summary.json').write_bytes(m.encoded(summary))
            manifest = dict(mode=m.cf.MODE, profile=m.cf.PROFILE, workflow='coverage-first-member-finalize-v1',
                            dataset_ready=False, identity=ctx['identity'], release=release, rows=dict(counts),
                            versions=len(versions), statuses=statuses, provenance=proofs,
                            evidence_archive='raw_and_audit.zip',
                            checksums={p.name:m.filehash(p) for p in stage.iterdir() if p.is_file()})
            (stage / 'manifest.json').write_bytes(m.encoded(manifest))
            verification = verify_export(stage, require_complete=False)
            (stage / 'verification.json').write_bytes(m.encoded(verification))
            marker = dict(verified=True, dataset_ready=False, release=release, manifest_sha256=m.filehash(stage / 'manifest.json'))
            (stage / 'COMPLETE.json').write_bytes(m.encoded(marker))
            verify_export(stage)
            target.mkdir(exist_ok=True)
            for path in sorted(stage.iterdir(), key=lambda p:p.name == 'COMPLETE.json'):
                m.publish(ctx, path, target / path.name)
            return dict(output=str(target), dataset_ready=False, rows=dict(counts), versions=len(versions))


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--config', type=Path, required=True)
    cli.add_argument('--action', choices=['configure', 'resume', 'report', 'finalize'], required=True)
    cli.add_argument('--student')
    cli.add_argument('--input-root')
    cli.add_argument('--output-root')
    cli.add_argument('--start-cohort', type=int)
    cli.add_argument('--end-cohort', type=int)
    args = cli.parse_args()
    m = engine()
    if args.action == 'configure':
        config = configure(args.student, args.input_root, args.output_root, start_cohort=args.start_cohort, end_cohort=args.end_cohort)
        args.config.write_bytes(m.encoded(config))
        m.operate(config, 'plan')
    else:
        config = m.read(args.config)
        result = m.operate(config, 'resume') if args.action == 'resume' else globals()[args.action](config)
        m.progress('Simple action finished', result=result)


if __name__ == '__main__':
    main()
