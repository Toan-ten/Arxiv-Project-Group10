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
    """Chuẩn hóa văn bản TeX; giữ nguyên lệnh và nhóm mang nghĩa trong math."""
    if value is None:
        return None
    value = str(value)
    maths = []
    def protect(match):
        content = match[0]
        if content.startswith(r'\('):
            content = '$' + content[2:-2] + '$'
        token = 'BBLEVALMATHPLACEHOLDER' + str(len(maths)) + 'END'
        maths.append(content)
        return token
    # Không đưa math qua title_plain: nhóm/lệnh/font/case toán giữ nguyên.
    value = re.sub(r'(?<!\\)\$(?:\\.|[^$])*\$|\\\((?:\\.|[^\\])*?\\\)', protect, value)
    try:
        value = title_plain(value) or ''
    except ValueError:
        pass
    for index, content in enumerate(maths):
        value = value.replace('BBLEVALMATHPLACEHOLDER' + str(index) + 'END', content)
    value = unicodedata.normalize('NFC', value).strip()
    for left, right in (("``", "''"), ('“', '”')):
        unpunctuated = value.rstrip('.,;:!?')
        if unpunctuated.startswith(left) and unpunctuated.endswith(right):
            value = unpunctuated[len(left):-len(right)]
            break
    value = re.sub(r'\s+', ' ', value).strip().rstrip('.,;:!?').strip()
    pieces = re.split(r'(\$(?:\\.|[^$])*\$)', value)
    return ''.join(piece if index % 2 else piece.casefold() for index, piece in enumerate(pieces)) or None


def norm_name(value):
    try:
        display = unicodedata.normalize('NFC', title_plain(str(value)) or '')
    except ValueError:
        display = str(value)
    if (norm_text(display) or '').replace('.', '') in {'et al', 'others'}:
        return ('others', '')
    chunks = [v.strip() for v in display.split(',')]
    if len(chunks) >= 2:
        family, given = chunks[0], chunks[-1]
    else:
        words = display.split()
        if len(words) < 2:
            return (norm_text(display) or '', '')
        split = len(words) - 1
        while split > 0 and words[split - 1].casefold() in {'de', 'van', 'von', 'der', 'den', 'del', 'da', 'di', 'la', 'le'}:
            split -= 1
        family, given = ' '.join(words[split:]), ' '.join(words[:split])
    # JW là hai chữ viết tắt; Ng là một tên riêng. Giữ case đến bước này.
    initials = ''.join(word if word.isupper() and len(word) <= 4 and not re.search(r'[AEIOU]', word)
                       else word[0] for word in re.findall(r'[^\W\d_]+', given))
    return ((norm_text(family) or '').strip(' .'), initials.casefold())


def normalized(field, value):
    if field == 'entry_type' and value in (None, 'misc'):
        return None
    if field == 'authors':
        return [norm_name(v) for v in value] if value else None
    text = norm_text(value)
    if field == 'doi' and text:
        text = re.sub(r'^(?:https?://(?:dx\.)?doi\.org/+|doi:\s*|/+(?=10\.))', '', text)
    return text


def compare(field, expected, actual, *, truncated=False):
    """So họ theo thứ tự và chữ đầu tên; báo riêng danh sách khớp tiền tố."""
    if field == 'authors':
        def expand(values):
            expanded = []
            for value in values or []:
                display = norm_text(value) or ''
                marker = re.search(r'(?i)(?:,?\s+)?\bet\s+al\.?\s*$', display)
                if marker:
                    if display[:marker.start()].strip(' ,'):
                        expanded.append(display[:marker.start()].strip(' ,'))
                    expanded.append('others')
                else:
                    expanded.append(value)
            return expanded or None
        expected, actual = expand(expected), expand(actual)
    raw_actual = actual
    expected, actual = normalized(field, expected), normalized(field, actual)
    if expected is None or actual is None:
        return False, False
    if field != 'authors':
        return expected == actual, False
    sentinel = lambda name: name[0].replace('.', '').strip() in {'others', 'et al'}
    exp_cut, act_cut = any(map(sentinel, expected)), any(map(sentinel, actual))
    expected = [name for name in expected if not sentinel(name)]
    actual_displays = [norm_text(value) or '' for value, name in zip(raw_actual, actual) if not sentinel(name)]
    actual = [name for name in actual if not sentinel(name)]
    prefix = exp_cut or act_cut or truncated
    length_ok = bool(expected and actual) and (len(expected) == len(actual)
        or len(actual) < len(expected) and (act_cut or truncated)
        or len(expected) < len(actual) and exp_cut)
    def person_matches(exp, act, display):
        ef, ei = exp
        af, ai = act
        if af != ef and ',' not in display and display.endswith(' ' + ef):
            af, ai = norm_name(ef + ', ' + display[:-len(ef)].strip())
        initials = lambda v: ''.join(c for c in unicodedata.normalize('NFD', v) if not unicodedata.combining(c)).translate(str.maketrans({'ł': 'l', 'ø': 'o'}))
        ei, ai = initials(ei), initials(ai)
        return ef == af and (not ei or not ai or ei.startswith(ai) or ai.startswith(ei))
    same = length_ok and all(person_matches(exp, act, display) for exp, act, display in zip(expected, actual, actual_displays))
    return same, same and (prefix or len(expected) != len(actual))


def source_gold(entry):
    """Đọc giá trị .bib trước phép chuẩn hóa legacy làm mất accent/math."""
    from src.m2.latex import group, command
    result = {field: entry.get(field) for field in FIELDS}
    fields = entry.get('fields', {})
    if fields.get('title'):
        result['title'] = fields['title']
    if fields.get('author'):
        text, names, start, cursor = fields['author'], [], 0, 0
        while cursor < len(text):
            if text[cursor] == '{':
                _, cursor = group(text, cursor)
            elif text[cursor] == "\\":
                _, cursor = command(text, cursor)
            elif (match := re.match(r'\s+and\s+', text[cursor:], re.I)):
                names.append(text[start:cursor].strip())
                cursor += match.end()
                start = cursor
            else:
                cursor += 1
        names.append(text[start:].strip())
        result['authors'] = names
    return result


def freeze(inputs, gold_dir, *, retain=None, workers=1, scratch_dir=None):
    if (gold_dir / 'manifest.json').exists():
        raise ValueError('Gold already frozen; use evaluate, never overwrite it')
    gold_dir.mkdir(parents=True, exist_ok=True)
    if workers > 1:
        return freeze_parallel(inputs, gold_dir, retain=retain, workers=workers, scratch_dir=scratch_dir)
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
                                       gold=source_gold(entry), style=style(raw), raw=raw))
                if len(paired) != len(keys):
                    counts['conflicting_gold'] += 1
                    continue
                records.append(dict(arxiv_id=aid, version=version, archive=str(archive), bbl_path=path,
                                    bbl_sha256=sha(data), bbl_base64=base64.b64encode(data).decode(), entries=paired))
                counts['bbls'] += 1
                counts['entries'] += len(paired)
        audits[-1]['counts'] = dict(counts)
        print(json.dumps(audits[-1]), flush=True)
    _write_gold(records, audits, gold_dir, retain=retain)


def _write_gold(records, audits, gold_dir, *, retain=None):
    if retain:
        old = [json.loads(line) for line in (retain / 'entries.jsonl').open()]
        identities = {(r['arxiv_id'], r['version'], r['bbl_sha256'], r['bbl_path']) for r in records}
        records.extend(r for r in old if (r['arxiv_id'], r['version'], r['bbl_sha256'], r['bbl_path']) not in identities)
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


def freeze_parallel(inputs, gold_dir, *, retain=None, workers=3, scratch_dir=None):
    """Đọc các cohort độc lập song song; dọn bộ tạm sau khi ghép manifest."""
    from concurrent.futures import ThreadPoolExecutor
    import tempfile
    bundles = defaultdict(list)
    for path in inputs:
        bundles[(str(path.parent), path.name.split('_corpus')[0].split('_bbl_artifacts')[0])].append(path)
    with tempfile.TemporaryDirectory(prefix='gold-r5-', dir=scratch_dir) as temporary:
        jobs = [(bundle, Path(temporary) / str(index)) for index, bundle in enumerate(bundles.values())]
        def collect(job):
            bundle, target = job
            freeze(bundle, target)
            return target
        with ThreadPoolExecutor(max_workers=workers) as pool:
            targets = list(pool.map(collect, jobs))
        records, audits = [], []
        for target in targets:
            records.extend(json.loads(line) for line in (target / 'entries.jsonl').open())
            audits.extend(json.loads((target / 'manifest.json').read_text())['archives'])
        _write_gold(records, audits, gold_dir, retain=retain)


def metrics(counts):
    return {field: dict(c, precision=c['correct']/c['predicted'] if c['predicted'] else None,
                        recall=c['correct']/c['gold'] if c['gold'] else None,
                        coverage=c['predicted']/c['total'] if c['total'] else None)
            for field, c in counts.items()}


def stale_evidence(target):
    """Chỉ loại khi ít nhất hai nhãn nguồn độc lập mâu thuẫn với .bib.

    Không dùng kết quả parser để loại mẫu: lỗi trích nhiều trường vẫn là lỗi.
    """
    from src.m2.latex import group, skip_space
    raw, gold, conflicts = target['raw'], target['gold'], []
    labelled = {}
    for match in re.finditer(r'\\bibinfo\s*\{(title|year|doi)\}', raw):
        try:
            value, _ = group(raw, skip_space(raw, match.end()))
            labelled.setdefault(match[1], []).append(value)
        except ValueError:
            pass
    quotes = re.search(r'\\enquote\s*\{', raw)
    if quotes:
        try:
            value, _ = group(raw, quotes.end() - 1)
            labelled.setdefault('title', []).append(value)
        except ValueError:
            pass
    # DOI là định danh tường minh; năm chỉ dùng khi toàn entry có duy nhất
    # một năm ngoài URL/DOI. Không suy stale từ venue viết tắt.
    dois = re.findall(r'10\.\d{4,9}/[-._;()/:A-Za-z0-9]+', raw)
    if dois:
        labelled.setdefault('doi', []).extend(v.rstrip('.,') for v in dois)
    years = set(re.findall(r'(?<![\d.])(?:18|19|20)\d{2}(?![\d.])',
                           re.sub(r'https?://\S+|10\.\d{4,9}/\S+', '', raw)))
    if len(years) == 1:
        labelled.setdefault('year', []).extend(years)
    for field, values in labelled.items():
        expected = normalized(field, gold.get(field))
        actual = {normalized(field, v) for v in values} - {None}
        if expected and len(actual) == 1 and expected not in actual:
            conflicts.append(field)
    return conflicts if len(conflicts) >= 2 else []


def evaluate(gold_dir, output, *, reader=None, mismatch_csv=None):
    manifest = json.loads((gold_dir / 'manifest.json').read_text())
    for path, digest in manifest['files'].items():
        if sha((gold_dir / path).read_bytes()) != digest:
            raise ValueError('Frozen gold checksum mismatch: ' + path)
    reader = reader or parse_bbl
    factory = lambda: {f: Counter(total=0, gold=0, predicted=0, correct=0, prefix_match=0) for f in FIELDS}
    groups, unfiltered = defaultdict(factory), defaultdict(factory)
    errors, mismatches, classifications, stale = [], [], defaultdict(Counter), Counter()
    for line in (gold_dir / 'entries.jsonl').open():
        record = json.loads(line)
        data = base64.b64decode(record['bbl_base64'])
        assert sha(data) == record['bbl_sha256']
        try:
            parsed = {e['key']: e for e in reader(decode(data), enriched=True)}
        except Exception as exc:
            errors.append({k: record[k] for k in ('arxiv_id', 'version', 'bbl_path', 'split')} | dict(error=str(exc)))
            parsed = {}
        for target in record['entries']:
            prediction = parsed.get(target['key'], {})
            stale_fields = stale_evidence(target)
            if stale_fields:
                stale[record['split']] += 1
            for field in FIELDS:
                actual_value, expected_value = prediction.get(field), target['gold'][field]
                expected, actual = normalized(field, expected_value), normalized(field, actual_value)
                correct, prefix = compare(field, expected_value, actual_value,
                                          truncated=prediction.get('authors_truncated', False))
                evidence = prediction.get('field_evidence', {}).get(field, {})
                method = evidence.get('method', 'missing')
                keys = (record['split'], record['split'] + '/' + target['style'],
                        record['split'] + '/method/' + field + '/' + method)
                values = dict(total=1, gold=int(expected is not None), predicted=int(actual is not None),
                              correct=int(correct), prefix_match=int(prefix))
                unfiltered[record['split']][field].update(values)
                if not stale_fields:
                    for key in keys:
                        groups[key][field].update(values)
                category = None
                if stale_fields:
                    category = 'stale_bbl'
                elif actual is not None and not correct:
                    category = 'extraction_error'
                    # Mất accent/khoảng trắng do chuẩn hóa legacy vẫn tính sai
                    # trong precision; phân loại chỉ giúp tìm nguyên nhân.
                    if field != 'authors' and expected:
                        loose = lambda s: ''.join(c for c in unicodedata.normalize('NFKD', s)
                                                  if c.isalnum()).casefold()
                        if loose(expected) == loose(actual):
                            category = 'normalization'
                elif correct and (expected != actual or prefix or expected_value != actual_value):
                    category = 'normalization'
                elif expected is not None and actual is None:
                    category = 'extraction_error'
                if category:
                    classifications[record['split'] + '/' + field + '/' + method][category] += 1
                    mismatches.append(dict(arxiv_id=record['arxiv_id'], version=record['version'],
                        key=target['key'], split=record['split'], style=target['style'], field=field,
                        method=method, classification=category, scored_correct=correct,
                        prefix_match=prefix, stale_fields=stale_fields, expected=expected_value,
                        actual=actual_value, raw=target['raw']))
    for split in ('dev', 'holdout'):
        groups[split]
    implementation_root = getattr(reader, '_implementation_root', Path(__file__).resolve().parents[1])
    implementation = {name: sha((implementation_root / name).read_bytes()) if (implementation_root / name).is_file() else None
                      for name in ('src/m2/bibliography.py', 'src/m2/bbl_formats.py',
                                   'src/m2/biblatex.py', 'src/m2/bbl_static.py',
                                   'scripts/eval_m2_bbl_fields.py')}
    # Mẫu phân tầng theo split/field/method/category; thống kê luôn dùng toàn bộ.
    buckets = defaultdict(list)
    for row in mismatches:
        buckets[(row['split'], row['field'], row['method'], row['classification'])].append(row)
    sample = []
    rng = random.Random(SEED)
    for rows in buckets.values():
        rng.shuffle(rows)
    while buckets and len(sample) < 300:
        for key in sorted(list(buckets)):
            sample.append(buckets[key].pop())
            if not buckets[key]:
                del buckets[key]
            if len(sample) == 300:
                break
    result = dict(evaluator_sha256=sha(Path(__file__).read_bytes()), implementation_sha256=implementation, gold_manifest_sha256=sha((gold_dir / 'manifest.json').read_bytes()),
                  normalization='R5: ordered family + given initial prefix; explicit truncation reported; TeX accents/wrappers, math retained including case, casefold prose, terminal punctuation',
                  stale_policy='two independent explicit BBL fields contradict source BibTeX, independent of parser output',
                  stale_bbl=dict(stale), classifications=dict(classifications),
                  groups={key: metrics(value) for key, value in sorted(groups.items())},
                  unfiltered={key: metrics(value) for key, value in sorted(unfiltered.items())},
                  parse_errors=errors, mismatch_count=len(mismatches), mismatches=sample)
    output.write_text(json.dumps(result, ensure_ascii=False, indent=2) + '\n')
    if mismatch_csv and sample:
        with mismatch_csv.open('w', newline='') as stream:
            writer = csv.DictWriter(stream, fieldnames=list(sample[0]))
            writer.writeheader()
            writer.writerows({key: (json.dumps(value, ensure_ascii=False) if isinstance(value, (list, dict))
                                     else value.replace('\n', r'\n').replace('\r', r'\r') if isinstance(value, str) else value)
                              for key, value in row.items()} for row in sample)
    print(json.dumps({s: result['groups'][s] for s in ('dev', 'holdout')}, indent=2))
    return result


def candidate_reader(reader):
    """Đo riêng ứng viên, trường không kích hoạt ứng viên được tính abstention."""
    from src.m2.bbl_formats import _r6_repaired_fields
    def read(text, **kwargs):
        entries = reader(text, **kwargs)
        for entry in entries:
            candidates = _r6_repaired_fields(entry)
            for field in ('title', 'authors', 'entry_type'):
                entry[field] = 'misc' if field == 'entry_type' else None
                entry.setdefault('field_evidence', {})[field] = {'method': 'missing'}
            for field, (value, method, source) in candidates.items():
                entry[field] = value
                entry['field_evidence'][field] = dict(method=method, source=source)
        return entries
    return read


def reference_reader(root):
    """Nạp bản lịch sử dưới namespace riêng; cùng một evaluator cho mọi mốc."""
    import importlib
    import sys
    import types
    name = '_bbl_eval_' + sha(str(root.resolve()).encode())[:12]
    package = types.ModuleType(name)
    package.__path__ = [str(root / 'src' / 'm2')]
    sys.modules[name] = package
    reader = importlib.import_module(name + '.bibliography').parse_bbl
    reader._implementation_root = root
    return reader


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
    parser.add_argument('--retain-gold', type=Path)
    parser.add_argument('--implementation-root', type=Path)
    parser.add_argument('--mismatch-csv', type=Path)
    parser.add_argument('--candidates', action='store_true')
    parser.add_argument('--corpus-dir', type=Path)
    parser.add_argument('--archive', type=Path, action='append', default=[])
    parser.add_argument('--freeze', action='store_true')
    parser.add_argument('--workers', type=int, default=1)
    parser.add_argument('--scratch-dir', type=Path)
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
        freeze(inputs, args.gold_dir, retain=args.retain_gold, workers=args.workers, scratch_dir=args.scratch_dir)
    if args.output:
        reader = reference_reader(args.implementation_root) if args.implementation_root else parse_bbl
        evaluate(args.gold_dir, args.output, reader=candidate_reader(reader) if args.candidates else reader, mismatch_csv=args.mismatch_csv)


if __name__ == '__main__':
    main()
