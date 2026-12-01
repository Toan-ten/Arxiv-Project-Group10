#!/usr/bin/env python3
"""Đóng băng cặp khóa BibTeX/BBL và đánh giá trường hoàn toàn ngoại tuyến.

Không thực thi TeX hoặc giải nén tar. JSONL giữ bytes BBL dưới dạng base64 để
đánh giá lại mà không quét archive hoặc phụ thuộc corpus có thể thay đổi.
"""
from __future__ import annotations

import argparse
import base64
import csv
from collections import Counter, defaultdict
import hashlib
import json
from pathlib import Path
import random
import re
import tarfile
import unicodedata

from src.m2.bibliography import parse_bbl, parse_bibtex, title_plain

FIELDS = ('title', 'authors', 'year', 'doi', 'journal', 'entry_type')
SEED = 20261201


def sha(data):
    return hashlib.sha256(data).hexdigest()


def decode(data):
    for encoding in ('utf-8-sig', 'cp1252', 'latin-1'):
        try:
            text = data.decode(encoding)
        except UnicodeDecodeError:
            continue
        if not any(unicodedata.category(c) == 'Cc' and c not in '\n\r\t' for c in text):
            return text
    raise ValueError('No clean source decoding')


def style(raw):
    if re.search(r'\\bibinfo\s*\{', raw):
        return 'bibinfo/revtex'
    if r'\enquote' in raw:
        return 'enquote'
    if r'\newblock' in raw:
        return 'natbib newblock'
    if re.search(r'\\emph\s*\{', raw):
        return 'AMS emph'
    if re.search(r'\.:\s', raw):
        return 'LNCS colon'
    if re.search(r'\b(?:18|19|20)\d{2}[a-z]?,', raw):
        return 'astro author-year'
    if re.search(r',.+,.*\((?:18|19|20)\d{2}\)', raw, re.S):
        return 'elsarticle comma'
    return 'other'


def norm_text(value):
    if value is None:
        return None
    try:
        value = title_plain(str(value)) or ''
    except Exception:
        value = str(value)
    value = unicodedata.normalize('NFC', value).replace('{', '').replace('}', '')
    value = re.sub(r'\\(?:[A-Za-z@]+|.)', '', value)
    return re.sub(r'\s+', ' ', value).strip(' \t\n.,').casefold() or None


def norm_name(value):
    """Đổi thứ tự tên BibTeX, so chữ đầu tên và giữ token họ."""
    value = norm_text(value) or ''
    chunks = [v.strip() for v in value.split(',')]
    if len(chunks) >= 2:
        family, given = chunks[0], chunks[-1]
    else:
        words = value.split()
        if len(words) < 2:
            return value
        # Giữ thành tố họ trong cả hai cách in tên.
        split = len(words) - 1
        while split > 0 and words[split - 1] in {'de', 'van', 'von', 'der', 'den', 'del', 'da', 'di', 'la', 'le'}:
            split -= 1
        family, given = ' '.join(words[split:]), ' '.join(words[:split])
    initials = ''.join(p[0] for p in re.findall(r'[^\W\d_]+', given))
    return (family, initials)


def normalized(field, value):
    if field == 'entry_type' and value in (None, 'misc'):
        return None  # misc biểu thị chưa đủ bằng chứng suy loại.
    if field == 'authors':
        return [norm_name(v) for v in value] if value else None
    return norm_text(value)


def freeze(inputs, gold_dir):
    if (gold_dir / 'manifest.json').exists():
        raise ValueError('Gold already frozen; use evaluate, never overwrite it')
    gold_dir.mkdir(parents=True, exist_ok=True)
    records, audits = [], []
    bundles = defaultdict(list)
    for path in inputs:
        bundles[(str(path.parent), path.name.split('_corpus')[0].split('_bbl_artifacts')[0])].append(path)
    for bundle in bundles.values():
        versions = defaultdict(dict)
        for archive in sorted(bundle):
            with tarfile.open(archive, 'r|gz') as tar:
                for member in tar:
                    path = Path(member.name)
                    match = re.search(r'(\d{4})-(\d{4,5})/v(\d+)/(.*)', member.name)
                    if (not member.isfile() or not match or path.suffix.lower() not in {'.bib', '.bbl'}
                            or member.size > 64 * 1024 * 1024):
                        continue
                    versions[(match[1] + '.' + match[2], int(match[3]))][match[4]] = tar.extractfile(member).read()
            audits.append(dict(archive=str(archive), sha256=sha(archive.read_bytes())))
        counts = Counter(versions=len(versions))
        for (aid, version), files in sorted(versions.items()):
            files = {p.removeprefix('source_bbl/'): b for p, b in files.items()}
            bibs = {p: b for p, b in files.items() if p.lower().endswith('.bib')}
            bbls = {p: b for p, b in files.items() if p.lower().endswith('.bbl')}
            if not bibs or not bbls:
                continue
            indexed = defaultdict(list)
            for path, data in sorted(bibs.items()):
                try:
                    entries = parse_bibtex(decode(data))
                except Exception:
                    counts['bib_parse_failure'] += 1
                    continue
                for entry in entries:
                    indexed[entry['key']].append((path, data, entry))
            for path, data in sorted(bbls.items()):
                try:
                    text = decode(data)
                    if not re.search(r'\\begin\s*\{thebibliography\}', text) or not re.search(r'\\bibitem\b', text):
                        continue
                    # Kiểm kê khóa độc lập với phép trích trường và khả năng đọc setup.
                    from src.m2.bibliography import _top_level_bibitems, _bbl_comments
                    from src.m2.latex import environment, group
                    cleaned = _bbl_comments(text)
                    start = re.search(r'\\begin\s*\{thebibliography\}', cleaned)
                    _, pos = group(cleaned, start.end())
                    body, _ = environment(cleaned, pos, 'thebibliography')
                    markers = _top_level_bibitems(body)
                except Exception:
                    counts['bbl_inventory_failure'] += 1
                    continue
                keys = [m[2] for m in markers]
                if not keys or len(set(keys)) != len(keys) or any(k not in indexed for k in keys):
                    counts['unpaired_bbl'] += 1
                    continue
                paired = []
                for i, (_, end, key) in enumerate(markers):
                    candidates = indexed[key]
                    signatures = {json.dumps({f: normalized(f, e.get(f)) for f in FIELDS}, sort_keys=True) for _, _, e in candidates}
                    if len(signatures) != 1:
                        break
                    bib_path, bib_data, entry = candidates[0]
                    raw = body[end:markers[i+1][0] if i+1 < len(markers) else len(body)]
                    paired.append(dict(key=key, bib_path=bib_path, bib_sha256=sha(bib_data),
                                       gold={f: entry.get(f) for f in FIELDS}, style=style(raw), raw=raw))
                if len(paired) != len(keys):
                    counts['conflicting_gold'] += 1
                    continue
                records.append(dict(arxiv_id=aid, version=version, archive=str(archive), bbl_path=path,
                                    bbl_sha256=sha(data), bbl_base64=base64.b64encode(data).decode(), entries=paired))
                counts['bbls'] += 1
                counts['entries'] += len(paired)
        audits[-1]['counts'] = dict(counts)
        print(json.dumps(audits[-1]), flush=True)
    papers = sorted({r['arxiv_id'] for r in records})
    random.Random(SEED).shuffle(papers)
    dev = set(papers[:round(len(papers) * .7)])
    with (gold_dir / 'entries.jsonl').open('w') as output, (gold_dir / 'identities.jsonl').open('w') as ids:
        for record in records:
            record['split'] = 'dev' if record['arxiv_id'] in dev else 'holdout'
            output.write(json.dumps(record, ensure_ascii=False) + '\n')
            for entry in record['entries']:
                ids.write(json.dumps({k: record[k] for k in ('arxiv_id', 'version', 'split', 'bbl_path', 'bbl_sha256')} |
                                     {k: entry[k] for k in ('key', 'bib_path', 'bib_sha256')}) + '\n')
    manifest = dict(seed=SEED, split_unit='arxiv_id', archives=audits, papers=len(papers),
                    bbls=len(records), entries=sum(len(r['entries']) for r in records),
                    files={p: sha((gold_dir / p).read_bytes()) for p in ('entries.jsonl', 'identities.jsonl')},
                    pairing='all BBL keys present in source BibTeX; conflicting source fields excluded; no field-based selection',
                    caveat='Source co-presence and matching keys do not prove a historical BibTeX execution; stale BBLs remain possible.')
    (gold_dir / 'manifest.json').write_text(json.dumps(manifest, indent=2) + '\n')


def metrics(counts):
    return {field: dict(c, precision=c['correct']/c['predicted'] if c['predicted'] else None,
                        recall=c['correct']/c['gold'] if c['gold'] else None,
                        coverage=c['predicted']/c['total'] if c['total'] else None)
            for field, c in counts.items()}


def evaluate(gold_dir, output):
    manifest = json.loads((gold_dir / 'manifest.json').read_text())
    for path, digest in manifest['files'].items():
        if sha((gold_dir / path).read_bytes()) != digest:
            raise ValueError('Frozen gold checksum mismatch: ' + path)
    groups = defaultdict(lambda: {f: Counter(total=0, gold=0, predicted=0, correct=0) for f in FIELDS})
    errors, mismatches = [], []
    for line in (gold_dir / 'entries.jsonl').open():
        record = json.loads(line)
        data = base64.b64decode(record['bbl_base64'])
        assert sha(data) == record['bbl_sha256']
        try:
            parsed = {e['key']: e for e in parse_bbl(decode(data), enriched=True)}
        except Exception as exc:
            errors.append({k: record[k] for k in ('arxiv_id', 'version', 'bbl_path', 'split')} | dict(error=str(exc)))
            parsed = {}
        for target in record['entries']:
            prediction = parsed.get(target['key'], {})
            for field in FIELDS:
                expected, actual = normalized(field, target['gold'][field]), normalized(field, prediction.get(field))
                correct = expected is not None and expected == actual
                method = prediction.get('field_evidence', {}).get(field, {}).get('method', 'missing')
                for key in (record['split'], record['split'] + '/' + target['style'], record['split'] + '/method/' + field + '/' + method):
                    c = groups[key][field]
                    c.update(total=1, gold=int(expected is not None), predicted=int(actual is not None), correct=int(correct))
                if actual is not None and not correct:
                    mismatches.append(dict(arxiv_id=record['arxiv_id'], version=record['version'], key=target['key'],
                                           split=record['split'], style=target['style'], field=field, method=method,
                                           expected=target['gold'][field], actual=prediction.get(field), raw=target['raw']))
    for split in ('dev', 'holdout'):
        groups[split]
    implementation = {name: sha((Path(__file__).resolve().parents[1] / name).read_bytes())
                      for name in ('src/m2/bibliography.py', 'src/m2/bbl_formats.py',
                                   'src/m2/biblatex.py', 'src/m2/bbl_static.py',
                                   'scripts/eval_m2_bbl_fields.py')}
    result = dict(implementation_sha256=implementation, gold_manifest_sha256=sha((gold_dir / 'manifest.json').read_bytes()),
                  normalization='TeX presentation/braces, whitespace, casefold, terminal punctuation; author given initials and BibTeX name order; misc abstains',
                  groups={key: metrics(value) for key, value in sorted(groups.items())}, parse_errors=errors,
                  mismatches=mismatches)
    output.write_text(json.dumps(result, ensure_ascii=False, indent=2) + '\n')
    print(json.dumps({s: result['groups'][s] for s in ('dev', 'holdout')}, indent=2))


def recheck_failures(csv_path, sources_path, output):
    """Đối chiếu 130 dòng nguồn với bytes đã lấy từ tar, không chọn BBL mơ hồ."""
    sources = json.loads(sources_path.read_text())
    indexed = {(r['mssv'], r['arxiv_id'], r['version']): r for r in sources}
    rows = []
    for original in csv.DictReader(csv_path.open()):
        source = indexed[(original['mssv'], original['arxiv_id'], original['version'])]
        files, errors, count, integrations = [], [], 0, set()
        for item in source['files']:
            data = base64.b64decode(item['base64'])
            digest = sha(data)
            if digest != item['sha256']:
                raise ValueError('R4 frozen bytes checksum mismatch')
            if original['bbl_sha256'] and item['path'] == original['bbl_path'] and digest != original['bbl_sha256']:
                raise ValueError('R4 CSV/source checksum mismatch')
            files.append(dict(path=item['path'], sha256=digest))
            try:
                entries = parse_bbl(data, enriched=True, allow_missing_global=True)
                count += len(entries)
                for entry in entries:
                    if entry.get('source_provenance', {}).get('encoding') != 'utf-8':
                        integrations.add('byte_decoder_in_Gatherer')
                    metadata = entry.get('biblatex_metadata', {})
                    if metadata.get('refsection_id') not in (None, '0'):
                        integrations.add('non_global_refsection_mapping')
                    if metadata.get('key_aliases'):
                        integrations.add('keyalias_mapping_in_caller')
            except Exception as exc:
                errors.append(item['path'] + ': ' + str(exc))
        if not files:
            errors.append('Missing source bytes')
        outside = original['reason'].startswith(('Ambiguous .bbl files', 'No bibliography request'))
        if original['bbl_sha256'] and not any(f['path'] == original['bbl_path'] for f in files):
            raise ValueError('R4 selected source missing: ' + original['bbl_path'])
        rows.append(dict(original, before_status='not_converted',
                         after_status='out_of_scope' if outside else 'reader_error' if errors else 'reader_ok',
                         after_reason='; '.join(errors), entries=count,
                         integration_required='; '.join(sorted(integrations)),
                         sha256_verified=bool(original['bbl_sha256']),
                         source_files=json.dumps(files, ensure_ascii=False)))
    with output.open('w', newline='') as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    return rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--gold-dir', type=Path)
    parser.add_argument('--corpus-dir', type=Path)
    parser.add_argument('--archive', type=Path, action='append', default=[])
    parser.add_argument('--freeze', action='store_true')
    parser.add_argument('--output', type=Path)
    parser.add_argument('--recheck-csv', type=Path)
    parser.add_argument('--r4-sources', type=Path)
    parser.add_argument('--recheck-output', type=Path)
    args = parser.parse_args()
    if args.recheck_csv:
        if not args.r4_sources or not args.recheck_output:
            parser.error('--recheck-csv requires --r4-sources and --recheck-output')
        recheck_failures(args.recheck_csv, args.r4_sources, args.recheck_output)
    if (args.freeze or args.output) and not args.gold_dir:
        parser.error('freeze/evaluate requires --gold-dir')
    if args.freeze:
        inputs = args.archive + (sorted(args.corpus_dir.glob('cohort_*_corpus.tar.gz')) if args.corpus_dir else [])
        if not inputs:
            parser.error('freeze requires --corpus-dir or --archive')
        freeze(inputs, args.gold_dir)
    if args.output:
        evaluate(args.gold_dir, args.output)


if __name__ == '__main__':
    main()
