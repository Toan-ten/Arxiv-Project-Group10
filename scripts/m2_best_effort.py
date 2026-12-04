"""Experimental lossless lexical body recovery, never a production parser fallback.

Strict successes are reused unchanged. Recovery nodes are hypotheses with source
spans, NOT native elements, and cannot be exported through the native runner.
Unknown constructs remain opaque; no unknown arguments are treated as prose.
"""
from __future__ import annotations

import argparse
from collections import Counter
from concurrent.futures import ProcessPoolExecutor, as_completed
import csv
import gzip
import hashlib
import json
from pathlib import Path
import re
import time

from src.m2 import runner
from src.m2.latex import Gatherer, ParseError, command, group, sentences, skip_space
from src.m2._parser_specs import LEVELS, MATH_ENVS, FIGURE_ENVS, CONTAINERS

PROFILE = 'experimental-lossless-body-v1'
WRAPPERS = {'textbf', 'textit', 'textrm', 'textsf', 'texttt', 'textsc',
            'textnormal', 'textup', 'textsl', 'emph', 'underline', 'mbox'}
LAYOUT = {'noindent', 'centering', 'raggedright', 'raggedleft', 'small',
          'footnotesize', 'normalsize', 'large', 'Large', 'bfseries', 'itshape',
          'rmfamily', 'selectfont', 'newpage', 'clearpage', 'medskip', 'bigskip'}
CITE = re.compile(r'(?:[cC]ite[a-zA-Z]*|[tT]extcite|[pP]arencite|[aA]utocite|nocite|shortcite)\Z')
LISTS = {'enumerate', 'itemize', 'description'}
LITERALS = {'verbatim', 'verbatim*', 'lstlisting', 'minted', 'comment'}


def sha(data):
    return hashlib.sha256(data).hexdigest()


class Recovery:
    """One version, no shared macro execution state, bounded recursive scanner."""

    def __init__(self, text, aid='test', version=1, overrides=(), environment_overrides=(), evidence=None):
        self.text, self.aid, self.version = text, aid, version
        self.overrides, self.env_overrides = set(overrides), set(environment_overrides)
        self.nodes, self.spans, self.warnings = [], [], []
        self.evidence = evidence or {}
        self.root = self.add('document', '', 0, len(text), None)

    def add(self, kind, content, start, end, parent):
        ident = f'{self.aid}:v{self.version}:recovery:{len(self.nodes)}:' + sha(
            f'{kind}:{start}:{end}:{content}'.encode())[:12]
        self.nodes.append(dict(id=ident, parent=parent, kind=kind, content=content,
                               start=start, end=end, interpretation='lexical_unverified'))
        return ident

    def span(self, kind, start, end, parent, reason=None, content=None):
        if end <= start:
            return
        self.spans.append(dict(start=start, end=end, kind=kind))
        if kind in {'opaque', 'math', 'figure', 'literal', 'citation'}:
            node = self.add(kind, self.text[start:end] if content is None else content, start, end, parent)
            if reason:
                self.warnings.append(dict(code=reason, start=start, end=end, node=node))
        if kind == 'prose':
            value = self.text[start:end]
            try:
                pieces = list(sentences(value))
            except ParseError:
                pieces = [value.strip()]
                self.warnings.append(dict(code='unsegmented_prose', start=start, end=end))
            cursor = 0
            for piece in pieces:
                if not piece:
                    continue
                offset = value.find(piece, cursor)
                assert offset >= 0
                cursor = offset + len(piece)
                self.add('prose_fragment', piece, start + offset, start + cursor, parent)

    def arguments_end(self, pos, end):
        """Capture adjacent braced/optional arguments; never guess their meaning."""
        cursor = pos
        if self.text[cursor:cursor + 1] == '*':
            cursor += 1
        while True:
            probe = skip_space(self.text, cursor)
            if probe >= end or self.text[probe] not in '{[':
                return cursor
            opening = self.text[probe]
            _, after = group(self.text, probe, opening, '}' if opening == '{' else ']')
            if after > end:
                raise ParseError('Argument leaves enclosing region')
            cursor = after

    def environment_end(self, pos, end, name):
        """Balance ALL nested tags, masking comments and literal regions.

        A mismatched tag is not repaired. The uncertain remainder is retained.
        """
        stack, cursor = [name], pos
        while cursor < end:
            if self.text[cursor] == '%':
                line = self.text.find('\n', cursor)
                cursor = end if line < 0 else line + 1
                continue
            if self.text[cursor] != '\\':
                cursor += 1
                continue
            token, after = command(self.text, cursor)
            if token == 'verb':
                after += self.text[after:after + 1] == '*'
                delim = self.text[after:after + 1]
                stop = self.text.find(delim, after + 1) if delim else -1
                if stop < 0:
                    raise ParseError('Unclosed literal')
                cursor = stop + 1
                continue
            if token not in {'begin', 'end'}:
                cursor = after
                continue
            child, after = group(self.text, after)
            if token == 'begin' and child in LITERALS:
                closing = re.search(r'\\end\s*\{' + re.escape(child) + r'\}', self.text[after:end])
                if not closing:
                    raise ParseError('Unclosed literal environment')
                cursor = after + closing.end()
                continue
            if token == 'begin':
                stack.append(child)
            elif not stack or child != stack[-1]:
                raise ParseError('Mismatched environment end: ' + child)
            else:
                stack.pop()
                if not stack:
                    return cursor, after
            cursor = after
        raise ParseError('Unclosed environment: ' + name)

    def scan(self, start, end, parent, depth=0, list_parent=None):
        if depth > 60:
            self.span('opaque', start, end, parent, 'depth_limit')
            return
        headings, pos = [], start
        current = lambda: headings[-1][1] if headings else parent
        while pos < end:
            begin = pos
            char = self.text[pos]
            if char == '%':
                stop = self.text.find('\n', pos)
                pos = end if stop < 0 else min(end, stop + 1)
                self.span('comment', begin, pos, current())
                continue
            if char not in '\\${}':
                match = re.search(r'[\\${}%]', self.text[pos:end])
                pos = pos + match.start() if match else end
                self.span('prose', begin, pos, current())
                continue
            try:
                if char == '{':
                    _, pos = group(self.text, pos)
                    if pos > end:
                        raise ParseError('Group leaves region')
                    self.span('syntax', begin, begin + 1, current())
                    self.scan(begin + 1, pos - 1, current(), depth + 1)
                    self.span('syntax', pos - 1, pos, current())
                    continue
                if char == '}':
                    raise ParseError('Unmatched closing brace')
                if char == '$':
                    delim = '$$' if self.text.startswith('$$', pos) else '$'
                    stop = re.search(r'(?<!\\)' + re.escape(delim), self.text[pos + len(delim):end])
                    if not stop:
                        raise ParseError('Unclosed math')
                    pos = pos + len(delim) + stop.end()
                    self.span('math', begin, pos, current())
                    continue
                name, after = command(self.text, pos)
                if name in {'(', '['}:
                    closing = r'\)' if name == '(' else r'\]'
                    stop = self.text.find(closing, after, end)
                    if stop < 0:
                        raise ParseError('Unclosed math')
                    pos = stop + 2
                    self.span('math', begin, pos, current())
                    continue
                if name == 'verb':
                    after += self.text[after:after + 1] == '*'
                    delim = self.text[after:after + 1]
                    stop = self.text.find(delim, after + 1, end) if delim else -1
                    if stop < 0:
                        raise ParseError('Unclosed literal')
                    pos = stop + 1
                    self.span('literal', begin, pos, current(), 'literal_source_only')
                    continue
                if name.startswith('if') and name not in {'ifthenelse', 'iftoggle', 'ifboolexpr', 'ifstrequal'}:
                    cursor, nesting = after, 1
                    while cursor < end:
                        if self.text[cursor] == '{':
                            _, cursor = group(self.text, cursor)
                            continue
                        if self.text[cursor] == '%':
                            stop = self.text.find('\n', cursor)
                            cursor = end if stop < 0 else stop + 1
                            continue
                        if self.text[cursor] != '\\':
                            cursor += 1
                            continue
                        token, cursor = command(self.text, cursor)
                        if token.startswith('if') and token not in {'ifthenelse', 'iftoggle', 'ifboolexpr', 'ifstrequal'}:
                            nesting += 1
                        elif token == 'fi':
                            nesting -= 1
                            if not nesting:
                                break
                    if nesting:
                        raise ParseError('Unclosed unknown conditional')
                    pos = cursor
                    self.span('opaque', begin, pos, current(), 'unknown_conditional:' + name)
                    continue
                if name in {'def', 'gdef', 'edef', 'xdef'}:
                    target = skip_space(self.text, after)
                    macro, cursor = command(self.text, target)
                    opening = self.text.find('{', cursor, end)
                    if opening < 0:
                        raise ParseError('Unclosed primitive definition')
                    _, pos = group(self.text, opening)
                    if pos > end:
                        raise ParseError('Definition leaves region')
                    self.overrides.add(macro)
                    self.span('opaque', begin, pos, current(), 'unexecuted_definition:' + macro)
                    continue
                if name == 'begin':
                    env, body_start = group(self.text, after)
                    if env in LITERALS:
                        closing = re.search(r'\\end\s*\{' + re.escape(env) + r'\}', self.text[body_start:end])
                        if not closing:
                            raise ParseError('Unclosed literal environment')
                        pos = body_start + closing.end()
                        self.span('literal', begin, pos, current(), 'literal_environment')
                        continue
                    close_start, pos = self.environment_end(body_start, end, env)
                    if env in self.env_overrides:
                        self.span('opaque', begin, pos, current(), 'local_environment_override:' + env)
                    elif env in MATH_ENVS or env in {'subequations', 'math'}:
                        self.span('math', begin, pos, current())
                    elif env in FIGURE_ENVS:
                        self.span('figure', begin, pos, current(), 'figure_raw_caption_unverified')
                    elif env in CONTAINERS or env in LISTS:
                        node = self.add('list' if env in LISTS else 'component', env, begin, pos, current())
                        self.span('syntax', begin, body_start, node)
                        self.scan(body_start, close_start, node, depth + 1, node if env in LISTS else None)
                        self.span('syntax', close_start, pos, node)
                    else:
                        self.span('opaque', begin, pos, current(), 'unknown_environment:' + env)
                    continue
                if name in LEVELS and name not in self.overrides:
                    after += self.text[after:after + 1] == '*'
                    probe = skip_space(self.text, after)
                    if self.text[probe:probe + 1] == '[':
                        _, probe = group(self.text, probe, '[', ']')
                    title, pos = group(self.text, probe)
                    while headings and headings[-1][0] >= LEVELS[name]:
                        headings.pop()
                    node = self.add('heading', title, begin, pos, current())
                    headings.append((LEVELS[name], node))
                    self.span('syntax', begin, pos, node)
                    if '\\' in title:
                        self.warnings.append(dict(code='heading_title_unverified', start=begin, end=pos))
                    continue
                if name == 'item' and list_parent and name not in self.overrides:
                    probe = skip_space(self.text, after)
                    pos = group(self.text, probe, '[', ']')[1] if self.text[probe:probe + 1] == '[' else after
                    parent = self.add('item', self.text[begin:pos], begin, pos, list_parent)
                    headings.clear()
                    self.span('syntax', begin, pos, parent)
                    continue
                if name in WRAPPERS and name not in self.overrides:
                    content_start = skip_space(self.text, after)
                    _, pos = group(self.text, content_start)
                    if pos > end:
                        raise ParseError('Wrapper leaves region')
                    self.span('syntax', begin, content_start + 1, current())
                    self.scan(content_start + 1, pos - 1, current(), depth + 1)
                    self.span('syntax', pos - 1, pos, current())
                    continue
                if name in LAYOUT and name not in self.overrides:
                    pos = after
                    self.span('syntax', begin, pos, current())
                    continue
                pos = self.arguments_end(after, end)
                if CITE.fullmatch(name) and name not in self.overrides:
                    self.span('citation', begin, pos, current(), 'citation_requires_own_version_evidence')
                else:
                    # Primitive definitions/dynamic commands are retained literally.
                    # If the signature is unbraced, no argument consumption is guessed.
                    self.span('opaque', begin, pos, current(), 'unknown_command:' + name)
            except ParseError as exc:
                # Never invent balancing, consume a guessed next branch, or lose tail.
                self.span('opaque', begin, end, current(), 'unbalanced_region:' + str(exc))
                pos = end

    def result(self):
        self.scan(0, len(self.text), self.root)
        validate_recovery(self.text, self.nodes, self.spans)
        counts = Counter(n['kind'] for n in self.nodes)
        words = sum(len(re.findall(r'\b[^\W\d_]{2,}\b', n['content']))
                    for n in self.nodes if n['kind'] == 'prose_fragment')
        opaque = sum(s['end'] - s['start'] for s in self.spans if s['kind'] == 'opaque')
        useful = (words >= 80 and counts['prose_fragment'] >= 2 and
                  (counts['heading'] + counts['math'] + counts['figure'] + counts['list'] >= 2 or words >= 200)
                  and opaque <= len(self.text) * .5)
        return dict(status='recovered_body' if useful else 'failed', strict_success=False,
                    production_export_allowed=False, profile=PROFILE, source_body=self.text,
                    source_body_sha256=sha(self.text.encode()), nodes=self.nodes, spans=self.spans,
                    warnings=self.warnings, bibliography_evidence=self.evidence,
                    metrics=dict(counts=counts, prose_words=words, opaque_chars=opaque,
                                 source_chars=len(self.text), exact_source_partition=True,
                                 complete_sentence_candidates=sum(bool(re.search(r'[.!?][\"\')]*$', n['content'].strip())) for n in self.nodes if n['kind'] == 'prose_fragment'),
                                 useful_hierarchy=useful),
                    caveat='Lexical structure only; macro execution, captions, citations and global state are not certified.')


def validate_recovery(text, nodes, spans):
    cursor, ids = 0, {}
    for span in spans:
        if span['start'] != cursor or not cursor < span['end'] <= len(text):
            raise ValueError('Recovery source partition has a gap/overlap')
        cursor = span['end']
    if cursor != len(text):
        raise ValueError('Recovery source partition truncated')
    for node in nodes:
        if node['id'] in ids or (node['parent'] is not None and node['parent'] not in ids):
            raise ValueError('Recovery graph is cyclic, orphaned or has duplicate IDs')
        if not 0 <= node['start'] <= node['end'] <= len(text):
            raise ValueError('Recovery node leaves source')
        if node['parent'] is not None:
            parent = ids[node['parent']]
            # Heading/item spans describe their label, not the entire logical section.
            if parent['kind'] in {'document', 'component', 'list'} and not (
                    parent['start'] <= node['start'] <= node['end'] <= parent['end']):
                raise ValueError('Recovery child leaves container')
        ids[node['id']] = node


def recover_body(text, **kwargs):
    return Recovery(text, **kwargs).result()


def load_evidence(path, fingerprint=None):
    envelope = json.loads(gzip.decompress(Path(path).read_bytes()))
    if fingerprint and envelope['parser_fingerprint'] != fingerprint:
        raise ValueError('Strict cache fingerprint differs')
    proof = envelope['audit']
    if not proof.get('verified') or sha(runner.encoded(envelope['payload'])) != proof['json_sha256']:
        raise ValueError('Strict payload audit checksum differs')
    return envelope


def replay_publication(job):
    plan, evidence_root, output = job
    source = Path(plan['source'])
    before = runner.source_fingerprint(source)[0]
    root = Path(evidence_root)
    base = load_evidence(root / 'A-results' / (plan['key'] + '.json.gz'))
    strict = load_evidence(root / 'D-results' / (plan['key'] + '.json.gz'), runner.parser_fingerprint())
    if base['source_fingerprint'] != before or strict['source_fingerprint'] != before:
        raise ValueError('Source differs from frozen A/B input')
    old = {v['version']: v for v in base['payload']['versions']}
    records, artifacts = [], {}
    start = time.perf_counter()
    for rec in strict['payload']['versions']:
        version = rec['version']
        row = dict(arxiv_id=plan['arxiv_id'], version=version, cohort=plan['cohort'],
                   baseline_status=old[version]['status'], strict_status=rec['status'],
                   baseline_error=old[version].get('error'), strict_error=rec.get('error'),
                   outcome='strict_success' if rec['status'] == 'success' else 'failed',
                   quality=strict['quality']['status'], recovery_error=None)
        if rec['status'] != 'success' and rec['status'] not in {'source_unavailable', 'empty_no_tex', 'input_error'}:
            try:
                gatherer = Gatherer(source / f'v{version}', arxiv_id=plan['arxiv_id'], version=version)
                selected, body = gatherer.gather()
                result = recover_body(body, aid=plan['arxiv_id'], version=version,
                    overrides=gatherer.macros, environment_overrides=gatherer.local_environments,
                    evidence={k: rec.get(k) for k in ('bibliography_evidence', 'citation_aliases', 'bibliography_sources')})
                result['provenance'] = dict(root=selected, included_files=gatherer.visited,
                    source_fingerprint=before, strict_payload_sha256=strict['audit']['json_sha256'],
                    strict_parser_fingerprint=strict['parser_fingerprint'])
                artifacts[str(version)] = result
                row.update(outcome=result['status'], **result['metrics'],
                           warning_count=len(result['warnings']),
                           risk_codes=sorted({w['code'].split(':')[0] for w in result['warnings']}))
            except (ParseError, OSError, UnicodeError) as exc:
                row['recovery_error'] = str(exc)
        records.append(row)
    if runner.source_fingerprint(source)[0] != before:
        raise ValueError('Read-only source changed during experiment')
    result = dict(key=plan['key'], records=records, recoveries=artifacts,
                  source_fingerprint=before, seconds=time.perf_counter() - start,
                  strict_payload_unchanged=True, helper_sha256=sha(Path(__file__).read_bytes()))
    path = Path(output) / (plan['key'] + '.json.gz')
    # No overwriting results or sharing a native checkpoint namespace.
    with path.open('xb') as stream:
        stream.write(gzip.compress(runner.encoded(result), mtime=0))
    return result['records']


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--evidence', type=Path, required=True, help='Frozen 890-version A/D evidence directory')
    cli.add_argument('--output', type=Path, required=True, help='NEW experiment output directory; never native campaign')
    cli.add_argument('--plan', type=Path, help='Optional frozen subset of publication plan')
    cli.add_argument('--workers', type=int, default=4)
    args = cli.parse_args()
    plans = json.loads((args.plan or args.evidence / 'plan.json').read_bytes())
    args.output.mkdir(parents=True, exist_ok=False)
    begin = time.perf_counter()
    records = []
    with ProcessPoolExecutor(max_workers=args.workers) as pool:
        futures = {pool.submit(replay_publication, (p, str(args.evidence), str(args.output))): p for p in plans}
        for index, future in enumerate(as_completed(futures), 1):
            records.extend(future.result())
            if index % 10 == 0 or index == len(plans):
                print(json.dumps(dict(publications=index, total=len(plans),
                    outcomes=Counter(r['outcome'] for r in records), wall_seconds=round(time.perf_counter()-begin, 2))), flush=True)
    assert len({(r['arxiv_id'], r['version']) for r in records}) == len(records)
    summary = dict(profile=PROFILE, publications=len(plans), versions=len(records),
                   outcomes=Counter(r['outcome'] for r in records),
                   baseline=Counter(r['baseline_status'] for r in records),
                   strict=Counter(r['strict_status'] for r in records),
                   wall_seconds=time.perf_counter() - begin,
                   parser_fingerprint=runner.parser_fingerprint(), helper_sha256=sha(Path(__file__).read_bytes()),
                   no_native_parquet_export=True, timing_scope='Verified A/D reuse + source hash + gather + lexical recovery; not a fresh strict end-to-end benchmark')
    (args.output / 'summary.json').write_bytes(runner.encoded(summary))
    fields = sorted(set().union(*(r.keys() for r in records)))
    with (args.output / 'version_results.csv').open('x', encoding='utf-8', newline='') as stream:
        writer = csv.DictWriter(stream, fieldnames=fields); writer.writeheader()
        writer.writerows({k: json.dumps(v, ensure_ascii=False) if isinstance(v, (dict, list)) else v for k, v in row.items()} for row in sorted(records, key=lambda r:(r['cohort'], r['arxiv_id'], r['version'])))
    print(json.dumps(summary), flush=True)


if __name__ == '__main__':
    main()
