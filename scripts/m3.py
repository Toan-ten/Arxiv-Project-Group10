"""Single offline CLI for group M3 matching, analysis and member releases."""
from __future__ import annotations

import argparse
import csv
import json
from pathlib import Path

from src.m3 import labels, pools
from src.m3.artifacts import read_json, sha256
from src.m3.config import load_run_config
from src.m3.data import load_corpus
from src.m3.pipeline import STAGES, run
from src.m3.release import build_release, verify_release
from src.m3.review import write_review


def build_pools_from_sheets(config, sheets: list[Path], output: Path) -> dict:
    """Lock pools using every publication present in the supplied human sheets."""
    corpus = load_corpus(config)
    ids = set()
    for path in sheets:
        with path.open(encoding='utf-8-sig', newline='') as stream:
            ids.update(row['arxiv_id'] for row in csv.DictReader(stream))
    missing = ids - corpus.publications.keys()
    if missing:
        raise ValueError(f'Manual sheets contain unknown publications: {sorted(missing)}')
    manual = {m: sorted(aid for aid in ids if corpus.publications[aid].member == m)
              for m in corpus.members}
    result = pools.build_pools(corpus, manual, snapshot=config.snapshot)
    pools.write_json(output, result)
    return result


def _release(args, config) -> dict:
    root = args.run
    manifest = read_json(root / 'run_manifest.json')
    quota = read_json(root / 'quota.json')
    if manifest['status'] != 'complete' or not quota['group']['passes']:
        raise ValueError('Release requires a completed run and passing manual quota')
    corpus = load_corpus(config)
    inputs = read_json(root / 'inputs.json')
    from src.m3.data import files_sha256
    if corpus.fingerprint() != manifest['corpus_fingerprint'] or any(
            files_sha256(path) != inputs['members'][m]['tables_sha256'].get(name)
            for m, source in config.members.items() for name, path in source.tables.items()):
        raise ValueError('Release inputs differ from the completed run snapshot')
    evaluation = read_json(root / 'evaluation.json')
    model_config = read_json(root / 'model' / 'model_config.json')
    card = {
        'snapshot': manifest['snapshot'], 'code_commit': manifest['code_commit'],
        'summary': 'Reference matching of extracted BibTeX against same-publication arXiv references.',
        'labels': 'Human matched/no_match/unresolved and fixed auto-v2 rule labels. '
                  'Quota counts matched pairs only. ' + json.dumps(quota['members'][args.member]),
        'features': ', '.join(model_config['features']),
        'model': json.dumps(model_config['spec']) + '\n\nFitted on TRAIN only; selection uses VALID only.',
        'results': json.dumps({p: evaluation[p]['by_member'][args.member] for p in ('valid', 'test')}),
        'limitations': 'Automatic labels favor clear matches and can be wrong. MRR excludes entries '
                       'without matched labels. Metadata may be incomplete; dev inputs remain provisional.',
        'how to reproduce': ('Install requirements-m3.txt. Use the same input hashes in inputs.json, '
                             'pools and sheets, seed ' + str(manifest['seed']) + '.\n\n'
                             '`python -m scripts.m3 run --config cfg.json --mode release`\n\n'
                             'For exact partitions, preserve split_manifest.json and the pre-run '
                             'test_history.json. A later run excludes previously viewed TEST papers.\n\n'
                             'model_config SHA-256: ' + sha256(root / 'model' / 'model_config.json')),
    }
    return build_release(args.member, config.members[args.member], root, args.output, card=card)


def main(argv: list[str] | None = None) -> int:
    """Dispatch one requested stage helper and return a shell exit status."""
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='command', required=True)
    for name in ('pools', 'review', 'check-labels', 'label-drift', 'run', 'release'):
        sub = commands.add_parser(name)
        sub.add_argument('--config', required=True, type=Path)
        if name in ('pools', 'review', 'release'):
            sub.add_argument('--output', required=True, type=Path)
        if name == 'pools':
            sub.add_argument('--manual-from', required=True, nargs='+', type=Path)
        if name == 'review':
            sub.add_argument('--publications', required=True, nargs='+')
        if name == 'run':
            sub.add_argument('--experiment-id')
            sub.add_argument('--mode', choices=('dev', 'release'), default='dev')
            sub.add_argument('--until', choices=STAGES)
        if name == 'release':
            sub.add_argument('--run', required=True, type=Path)
            sub.add_argument('--member', required=True)
    commands.add_parser('analyze').add_argument('--run', required=True, type=Path)
    commands.add_parser('verify-release').add_argument('directory', type=Path)
    args = parser.parse_args(argv)
    try:
        config = load_run_config(args.config) if hasattr(args, 'config') else None
        if args.command == 'pools':
            result = build_pools_from_sheets(config, args.manual_from, args.output)
        elif args.command == 'review':
            corpus = load_corpus(config)
            publications = [corpus.publications[aid] for aid in sorted(set(args.publications))]
            result = {'review': str(write_review(publications, args.output))}
        elif args.command == 'check-labels':
            corpus = load_corpus(config)
            manual = labels.read_manual_sheets(
                [p for s in config.members.values() for p in s.manual_labels], corpus)
            result = labels.quota_report(manual, corpus)
            print(json.dumps(result, ensure_ascii=False, indent=2))
            return 0 if result['group']['passes'] else 1
        elif args.command == 'label-drift':
            report = labels.label_drift(
                [p for s in config.members.values() for p in s.manual_labels], load_corpus(config))
            print(json.dumps(report, ensure_ascii=False, indent=2))
            return 0 if set(report['counts']) <= {'valid'} else 1
        elif args.command == 'run':
            result = run(config, experiment_id=args.experiment_id, mode=args.mode, until=args.until)
        elif args.command == 'analyze':
            from src.m3.analysis import analyze
            result = analyze(args.run)
        elif args.command == 'release':
            result = _release(args, config)
        else:
            result = verify_release(args.directory)
            print(json.dumps(result, ensure_ascii=False, indent=2))
            return 0 if result['passed'] else 1
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0
    except (OSError, ValueError, KeyError, RuntimeError) as error:
        parser.exit(1, f'm3: {error}\n')


if __name__ == '__main__':
    raise SystemExit(main())
