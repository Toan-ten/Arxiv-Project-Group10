"""Opt-in partial M2 export. Native strict parser, schemas and gates stay intact.

Consumes verified paired strict evidence and lossless recovery sidecars. Never
calls runner.run/parse_versions or mutates native checkpoints. NOT dataset_ready.
"""
from __future__ import annotations

import argparse
from collections import Counter
import copy
import csv
import gzip
import json
from pathlib import Path
import re
import time

from src.m2 import runner
from src.m2.latex import ParseError, command, group, sentences, skip_space
from scripts.m2_best_effort import CITE, PROFILE as RECOVERY_PROFILE, load_evidence, sha, validate_recovery
from scripts.m2_b2_audit import arrow_schemas

MODE = 'coverage_first'
PROFILE = 'coverage-first-partial-v1'
KINDS = {'document', 'heading', 'component', 'sentence', 'block_formula',
         'figure', 'item', 'enumerate', 'itemize', 'description'}
REFERENCES = re.compile(r'(?:references|bibliography|references and notes)\Z', re.I)


def balanced_groups(text):
    """Do not export malformed braces or literals as an interpreted region."""
    pos, depth = 0, 0
    while pos < len(text):
        if text[pos] == '\\':
            name, after = command(text, pos)
            if name == 'verb':
                after += text[after:after+1] == '*'
                delim = text[after:after+1]
                stop = text.find(delim, after+1) if delim else -1
                if stop < 0:
                    return False
                pos = stop+1
            else:
                pos = after
            continue
        if text[pos] == '{': depth += 1
        if text[pos] == '}':
            depth -= 1
            if depth < 0: return False
        pos += 1
    return depth == 0


def map_citations(content, record, bibkeys):
    """Only explicit own-version aliases may be rewritten to existing union keys.

    Unknown/missing citations remain literal and receive a separate diagnostic;
    a partial dataset never claims that they are verified bibliography evidence.
    """
    own = {e['key'] for e in record.get('bibliography_evidence') or []}
    aliases = record.get('citation_aliases') or {}
    diagnostics, output, pos = [], [], 0
    while pos < len(content):
        if content[pos] != '\\':
            output.append(content[pos]); pos += 1; continue
        start = pos
        name, after = command(content, pos)
        if name == 'verb':
            cursor = after + int(content[after:after+1] == '*')
            delim = content[cursor:cursor+1]
            stop = content.find(delim, cursor+1) if delim else -1
            pos = len(content) if stop < 0 else stop+1
            output.append(content[start:pos]); continue
        if not CITE.fullmatch(name):
            output.append(content[start:after]); pos = after; continue
        cursor = after + int(content[after:after+1] == '*')
        try:
            while content[skip_space(content,cursor):][:1] == '[':
                _, cursor = group(content, cursor, '[', ']')
            opening = skip_space(content,cursor)
            value, pos = group(content,opening)
        except ParseError:
            diagnostics.append(dict(raw=content[start:after], source_key=None, canonical_key=None,
                                    status='UNVERIFIED_SYNTAX', start=start, end=after))
            output.append(content[start:after]); pos=after; continue
        mapped = []
        for original in value.split(','):
            key = original.strip()
            if key == '*' and name == 'nocite':
                target, status = key, 'WILDCARD_RETAINED_NOT_EXPANDED'
            elif key in own and key in aliases and aliases[key] in bibkeys:
                target, status = aliases[key], 'VERIFIED_OWN_VERSION'
            elif key in bibkeys and any(k in own and v == key for k,v in aliases.items()):
                target, status = key, 'VERIFIED_OWN_VERSION'
            else:
                target, status = key, 'UNVERIFIED_OWN_VERSION'
            diagnostics.append(dict(raw=content[start:pos], source_key=key, canonical_key=target if status=='VERIFIED_OWN_VERSION' else None,
                                    status=status, start=start, end=pos))
            mapped.append(target)
        output.append(content[start:opening+1]+','.join(mapped)+'}')
    return ''.join(output), diagnostics


def adapt_version(recovery, record, bibkeys):
    raw = recovery['source_body']
    if recovery.get('profile') != RECOVERY_PROFILE or sha(raw.encode()) != recovery['source_body_sha256']:
        raise ValueError('Recovery identity/body hash differs')
    validate_recovery(raw,recovery['nodes'],recovery['spans'])
    aid, version = record['arxiv_id'],record['version']
    source_nodes=recovery['nodes']
    for node in source_nodes:
        if not node['id'].startswith(f'{aid}:v{version}:recovery:'):
            raise ValueError('Recovery node publication/version ownership differs')
        if node['kind'] in {'opaque','literal','prose_fragment','citation','math','figure','item'}:
            if node['content'] != raw[node['start']:node['end']]:
                raise ValueError('Recovery literal leaf differs from source span')
        elif node['kind']=='heading':
            _,cursor=command(raw,node['start'])
            cursor+=raw[cursor:cursor+1]=='*'
            probe=skip_space(raw,cursor)
            if raw[probe:probe+1]=='[':_,probe=group(raw,probe,'[',']')
            title,_=group(raw,probe)
            if node['content']!=title:raise ValueError('Recovery heading differs from literal source')
    if (not source_nodes or source_nodes[0]['kind']!='document' or source_nodes[0]['parent'] is not None
            or len([n for n in source_nodes if n['kind']=='document'])!=1):
        raise ValueError('Recovery needs one document root')
    elements, edges, links, citations, excluded = [], [], [], [], []
    mapped, occurrences, excluded_ids = {}, Counter(), set()
    root = f'{aid.replace(".","-")}#cf1-root-v{version}'
    buffer=[];buffer_parent=None

    def add(kind,content,parent,start,end,original=None):
        if kind not in KINDS: raise ValueError('Unsupported native element kind')
        if not balanced_groups(content):
            excluded.append(dict(reason='unbalanced_export_region',start=start,end=end,source_node=original))
            return None
        content, notes=map_citations(content,record,bibkeys)
        occurrences[kind,content]+=1
        eid=(root if kind=='document' else f'{aid.replace(".","-")}#cf1-'+sha(
            (kind+'\0'+content+'\0'+str(occurrences[kind,content])).encode()))
        elements.append(dict(element_id=eid,arxiv_id=aid,kind=kind,content=content))
        if parent is not None:
            edges.append(dict(arxiv_id=aid,version=version,element_id=eid,parent_id=parent))
        links.append(dict(element_id=eid,version=version,start=start,end=end,source_node=original,
                          content_is_literal=False,interpretation='partial_unverified'))
        citations.extend(dict(note,element_id=eid,version=version,arxiv_id=aid) for note in notes)
        return eid

    def flush():
        nonlocal buffer,buffer_parent
        if not buffer: return
        content='';previous=None
        for node in buffer:
            if previous is not None:
                gap=raw[previous['end']:node['start']]
                # Only recognized syntax/comments/space can lie between queued leaves;
                # opaque/literal/structural nodes always flush the queue first.
                content+=''.join(re.findall(r'\s+',gap))
            content+=node['content'];previous=node
        start,end=buffer[0]['start'],buffer[-1]['end']
        try:
            pieces=list(sentences(content))
        except ParseError:
            excluded.append(dict(reason='unbalanced_sentence_region',start=start,end=end))
        else:
            for piece in pieces:
                if piece.strip(): add('sentence',piece.strip(),buffer_parent,start,end)
        buffer=[];buffer_parent=None

    add('document',f'Version {version} root (coverage_first partial)',None,0,len(raw),source_nodes[0]['id'])
    mapped[source_nodes[0]['id']]=root
    for node in source_nodes[1:]:
        original_parent=node['parent']
        if original_parent in excluded_ids or (node['kind']=='heading' and REFERENCES.fullmatch(node['content'].strip())):
            flush();excluded_ids.add(node['id']);excluded.append(dict(reason='reference_or_excluded_subtree',start=node['start'],end=node['end'],source_node=node['id']));continue
        parent=mapped.get(original_parent)
        if parent is None:
            flush();excluded_ids.add(node['id']);excluded.append(dict(reason='unexportable_parent',start=node['start'],end=node['end'],source_node=node['id']));continue
        kind=node['kind']
        inline_math=kind=='math' and (node['content'].startswith(r'\(') or
                     (node['content'].startswith('$') and not node['content'].startswith('$$')))
        if kind in {'prose_fragment','citation'} or inline_math:
            if buffer and (buffer_parent!=parent or re.search(r'\n\s*\n',raw[buffer[-1]['end']:node['start']])):flush()
            buffer_parent=parent;buffer.append(node);continue
        flush()
        if kind in {'opaque','literal'}:
            excluded_ids.add(node['id']);excluded.append(dict(reason=kind+'_sidecar',start=node['start'],end=node['end'],source_node=node['id']));continue
        target_kind={'heading':'heading','component':'component','item':'item','math':'block_formula','figure':'figure'}.get(kind)
        if kind=='list': target_kind=node['content'] if node['content'] in {'itemize','enumerate','description'} else None
        if target_kind is None:
            excluded_ids.add(node['id']);excluded.append(dict(reason='no_native_kind',start=node['start'],end=node['end'],source_node=node['id']));continue
        new=add(target_kind,node['content'],parent,node['start'],node['end'],node['id'])
        if new is None:excluded_ids.add(node['id'])
        else:mapped[node['id']]=new
    flush()
    # A modest non-metadata body region; no fraction-of-opaque cutoff in this
    # explicitly partial contract. Raw-only/heading-only/reference-only fail.
    words=sum(len(re.findall(r'\b[^\W\d_]{2,}\b',n['content'])) for n in elements if n['kind']=='sentence')
    region=any(n['kind'] in {'block_formula','figure'} and len(n['content'].strip())>=12 for n in elements)
    useful=words>=20 or (words>=5 and region)
    if not useful:
        return dict(status='diagnostic_only',elements=[],hierarchy=[],links=links,citations=citations,
                    excluded=excluded,prose_words=words,reason='No substantive non-bibliography body region')
    tables=dict(elements=elements,hierarchy=edges,bibtex=[])
    runner.validate_tables(tables)
    # Validate the exact Arrow fields/types, without applying the strict semantic gate.
    import pyarrow as pa
    for name,schema in arrow_schemas().items(): pa.Table.from_pylist(tables[name],schema=schema)
    if [link['start'] for link in links] != sorted(link['start'] for link in links):
        raise ValueError('Coverage-first source order differs')
    return dict(status='partial_success',elements=elements,hierarchy=edges,links=links,
                citations=citations,excluded=excluded,prose_words=words,reason=None)


def adapt_publication(strict,recovery_envelope):
    payload=strict['payload']
    result={name:copy.deepcopy(payload[name]) for name in runner.TABLE_COLUMNS}
    bibkeys={r['citation_key'] for r in result['bibtex']}
    index={n['element_id']:n for n in result['elements']}
    versions,details=[],{}
    source_rows={row['version']:row for row in recovery_envelope['records']}
    if set(source_rows)!={r['version'] for r in payload['versions']}:
        raise ValueError('Recovery/strict version set differs')
    for record in payload['versions']:
        version=record['version']
        row=dict(arxiv_id=record['arxiv_id'],mssv=record['mssv'],version=version,
                 original_status=record['status'],status='strict_success' if record['status']=='success' else 'failed',
                 error=record.get('error'),partial=False,quality=strict['quality']['status'])
        recovery=recovery_envelope['recoveries'].get(str(version))
        if record['status']!='success' and recovery:
            provenance=recovery.get('provenance') or {}
            if (provenance.get('source_fingerprint')!=strict['source_fingerprint'] or
                    provenance.get('strict_payload_sha256')!=strict['audit']['json_sha256'] or
                    provenance.get('strict_parser_fingerprint')!=strict['parser_fingerprint']):
                raise ValueError('Recovery has different strict/source provenance')
            partial=adapt_version(recovery,record,bibkeys);details[str(version)]=partial
            row.update(status=partial['status'],partial=partial['status']=='partial_success',
                       gate_reason=partial['reason'],prose_words=partial['prose_words'],
                       opaque_fraction=recovery['metrics']['opaque_chars']/max(1,len(recovery['source_body'])),
                       previous_recovery_status=recovery['status'],warnings=len(recovery['warnings']),
                       unverified_citations=sum(d['status'].startswith('UNVERIFIED') for d in partial['citations']),
                       m3_accuracy_risk=True)
            if partial['status']=='partial_success':
                for node in partial['elements']:
                    if node['element_id'] in index:
                        if index[node['element_id']]!=node: raise ValueError('Coverage-first ID collision')
                    else:index[node['element_id']]=node;result['elements'].append(node)
                result['hierarchy'].extend(partial['hierarchy'])
        versions.append(row)
    runner.validate_tables(result)
    for name in runner.TABLE_COLUMNS:
        if result[name][:len(payload[name])]!=payload[name]:
            raise ValueError('Strict rows changed during coverage export')
    return result,versions,details


def verify_export(root, *, require_complete=True):
    """Read-only bounded-memory verification, one publication row group at a time."""
    import pyarrow.parquet as pq
    root=Path(root);manifest=json.loads((root/'manifest.json').read_bytes())
    if manifest['mode']!=MODE or manifest['profile']!=PROFILE or manifest['dataset_ready'] is not False:
        raise ValueError('Not an explicitly partial coverage-first export')
    if require_complete:
        marker=json.loads((root/'COMPLETE.json').read_bytes())
        if not marker.get('verified') or marker['manifest_sha256']!=sha((root/'manifest.json').read_bytes()):
            raise ValueError('Incomplete or changed coverage manifest')
    for relative,digest in manifest['checksums'].items():
        target=(root/relative).resolve()
        if not target.is_relative_to(root.resolve()) or not target.is_file() or sha(target.read_bytes())!=digest:
            raise ValueError('Coverage export checksum/path differs: '+relative)
    versions=json.loads((root/'version_results.json').read_bytes())
    ownership={(r['arxiv_id'],r['version']):r for r in versions}
    if len(ownership)!=len(versions):raise ValueError('Duplicate publication/version')
    files={name:pq.ParquetFile(root/(name+'.parquet')) for name in runner.TABLE_COLUMNS}
    for name,schema in arrow_schemas().items():
        if files[name].schema_arrow!=schema:raise ValueError('Coverage export schema differs')
        if files[name].num_row_groups!=len(manifest['provenance']):raise ValueError('Publication row group count differs')
    totals=Counter();seen=set()
    for index,proof in enumerate(manifest['provenance']):
        tables={name:file.read_row_group(index).to_pylist() for name,file in files.items()}
        runner.validate_tables(tables)
        if sha(runner.encoded(tables))!=proof['output_tables_sha256']:raise ValueError('Publication table receipt differs')
        for name,rows in tables.items():
            totals[name]+=len(rows)
            if any(row['arxiv_id']!=proof['arxiv_id'] for row in rows):raise ValueError('Cross-publication row group')
        for node in tables['elements']:
            if node['element_id'] in seen:raise ValueError('Cross-publication ID collision')
            seen.add(node['element_id'])
        for edge in tables['hierarchy']:
            owner=ownership.get((edge['arxiv_id'],edge['version']))
            if not owner or owner['status'] not in {'strict_success','partial_success'}:
                raise ValueError('Unaccepted version has hierarchy rows')
    if dict(totals)!=manifest['rows']:raise ValueError('Coverage export row counts differ')
    return dict(verified=True,mode=MODE,dataset_ready=False,rows=manifest['rows'],statuses=dict(Counter(r['status'] for r in versions)))


def main():
    import pyarrow as pa
    import pyarrow.parquet as pq
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--mode',choices=[MODE],default=MODE)
    cli.add_argument('--evidence',type=Path,help='Prior selective A/D evidence')
    cli.add_argument('--recovery',type=Path,help='Prior full best-effort directory')
    cli.add_argument('--output',type=Path)
    cli.add_argument('--plan',type=Path,help='Optional plan with remapped same-source paths')
    cli.add_argument('--verify',type=Path,help='Read-only verify an existing coverage-first export')
    args=cli.parse_args()
    if args.verify:
        print(json.dumps(verify_export(args.verify)));return
    if any(p is None for p in (args.evidence,args.recovery,args.output)):cli.error('Need --evidence --recovery --output')
    begin=time.perf_counter()
    plans=json.loads((args.plan or args.evidence/'plan.json').read_bytes())
    if len({p['key'] for p in plans})!=len(plans) or len({p['arxiv_id'] for p in plans})!=len(plans):raise ValueError('Duplicate selected publication')
    out=args.output.resolve()
    inputs=[args.evidence.resolve(),args.recovery.resolve(),Path(__file__).resolve().parents[1]]+[Path(p['source']).resolve() for p in plans]
    if any(out.is_relative_to(p) or p.is_relative_to(out) for p in inputs):raise ValueError('Output overlaps code/input/evidence')
    out.mkdir(parents=True,exist_ok=False)
    schemas=arrow_schemas();writers={};versions=[];counts=Counter();proofs=[];citation_count=0
    try:
        writers={name:pq.ParquetWriter(out/(name+'.parquet'),schema,compression='zstd') for name,schema in schemas.items()}
        (out/'raw').mkdir();(out/'audit').mkdir()
        for number,plan in enumerate(plans,1):
            key=plan['key'];path=args.recovery/(key+'.json.gz');raw_data=path.read_bytes();recovery=json.loads(gzip.decompress(raw_data))
            strict=load_evidence(args.evidence/'D-results'/(key+'.json.gz'),runner.parser_fingerprint())
            base=load_evidence(args.evidence/'A-results'/(key+'.json.gz'))
            if (recovery['helper_sha256']!=sha(Path(__file__).with_name('m2_best_effort.py').read_bytes()) or
                    recovery['key']!=key or recovery['source_fingerprint']!=strict['source_fingerprint'] or
                    base['source_fingerprint']!=strict['source_fingerprint']):raise ValueError('Mixed recovery/helper/input identity')
            before=runner.source_fingerprint(Path(plan['source']))[0]
            if before!=strict['source_fingerprint']:raise ValueError('Source differs from frozen A/B')
            tables,records,details=adapt_publication(strict,recovery)
            (out/'raw'/path.name).write_bytes(raw_data)
            (out/'audit'/(key+'.json.gz')).write_bytes(gzip.compress(runner.encoded(dict(key=key,versions=records,details=details,
                 raw_source_file='raw/'+path.name,raw_source_sha256=sha(raw_data))),mtime=0))
            for name in schemas:
                table=pa.Table.from_pylist(tables[name],schema=schemas[name])
                if any(not field.nullable and table.column(field.name).null_count for field in schemas[name]):raise ValueError('Null native required field')
                writers[name].write_table(table,row_group_size=max(1,len(table)));counts[name]+=len(tables[name])
            versions.extend(records)
            citation_count+=sum(d['status'].startswith('UNVERIFIED') for detail in details.values() for d in detail['citations'])
            if runner.source_fingerprint(Path(plan['source']))[0]!=before:raise ValueError('Input changed during export')
            proofs.append(dict(key=key,arxiv_id=plan['arxiv_id'],output_tables_sha256=sha(runner.encoded(tables)),source_fingerprint=before,strict_payload_sha256=strict['audit']['json_sha256'],baseline_payload_sha256=base['audit']['json_sha256'],recovery_sha256=sha(raw_data),strict_rows_unchanged=True))
            if number%25==0 or number==len(plans):print(json.dumps(dict(publications=number,total=len(plans),statuses=Counter(r['status'] for r in versions),wall_seconds=round(time.perf_counter()-begin,2))),flush=True)
    finally:
        for writer in writers.values():writer.close()
    (out/'version_results.json').write_bytes(runner.encoded(versions))
    with (out/'version_results.csv').open('w',encoding='utf-8',newline='') as stream:
        columns=sorted(set().union(*(row.keys() for row in versions)));writer=csv.DictWriter(stream,fieldnames=columns);writer.writeheader();writer.writerows(versions)
    manifest=dict(mode=MODE,profile=PROFILE,dataset_ready=False,output_label='PARTIAL_COVERAGE_FIRST',
        parser_fingerprint=runner.parser_fingerprint(),helper_sha256=sha(Path(__file__).read_bytes()),recovery_helper_sha256=sha(Path(__file__).with_name('m2_best_effort.py').read_bytes()),
        rows=dict(counts),versions=len(versions),statuses=dict(Counter(r['status'] for r in versions)),
        strict_success_rate=sum(r['status']=='strict_success' for r in versions)/len(versions),
        body_export_coverage_rate=sum(r['status'] in {'strict_success','partial_success'} for r in versions)/len(versions),
        unverified_citation_occurrences=citation_count,partial_versions_above_20pct_opaque=sum(r.get('partial') and r.get('opaque_fraction',0)>.2 for r in versions),
        m3_accuracy_risk_versions=sum(r.get('partial',False) for r in versions),
        wall_seconds_export=time.perf_counter()-begin,timing_scope='Verified strict/recovery evidence reuse, source hash, adapt, Parquet, sidecars; no fresh strict/body parse',
        provenance=proofs,checksums={p.relative_to(out).as_posix():sha(p.read_bytes()) for p in out.rglob('*') if p.is_file()})
    (out/'manifest.json').write_bytes(runner.encoded(manifest))
    verification=verify_export(out,require_complete=False)
    (out/'verification.json').write_bytes(runner.encoded(verification))
    (out/'COMPLETE.json').write_bytes(runner.encoded(dict(mode=MODE,dataset_ready=False,manifest_sha256=sha((out/'manifest.json').read_bytes()),verified=True)))
    print(json.dumps(dict(manifest={k:v for k,v in manifest.items() if k not in {'provenance','checksums'}},verification=verification)),flush=True)


if __name__=='__main__':main()
