"""Deterministic figures from persisted TRAIN pairs, VALID searches and TEST results."""
from __future__ import annotations

import csv
import math
from pathlib import Path

import numpy as np
import pyarrow.parquet as pq

from src.m3.artifacts import read_json, write_json
from src.m3.features import FEATURES


def _csv(path: Path) -> list[dict]:
    with path.open(encoding='utf-8', newline='') as stream:
        return list(csv.DictReader(stream))


def analysis_numbers(directory: str | Path) -> dict:
    """Read the exact data behind plots; feature summaries use TRAIN only."""
    root = Path(directory)
    pairs = pq.read_table(root / 'model' / 'train_pairs.parquet')
    targets = pairs['target'].to_numpy()
    distributions = {}
    for name in FEATURES:
        values = pairs[name].to_numpy()
        distributions[name] = {}
        for target, label in ((1, 'positive'), (0, 'negative')):
            group = values[targets == target]
            distributions[name][label] = {'count': len(group), 'mean': float(group.mean()) if len(group) else None,
                'quantiles': np.quantile(group, [0, .25, .5, .75, 1]).tolist() if len(group) else None}
    evaluation = read_json(root / 'evaluation.json')
    return {'feature_distributions': distributions,
            'valid_model_comparison': [{**r, 'valid_mrr_at_5': float(r['valid_mrr_at_5'])}
                                       for r in _csv(root / 'model' / 'valid_search.csv')],
            'ablation': [{**r, 'valid_mrr_at_5': float(r['valid_mrr_at_5']), 'delta': float(r['delta'])}
                         for r in _csv(root / 'model' / 'ablation.csv')],
            'test_mrr_by_member_source': evaluation['test']['by_member_source'],
            'hits_at': evaluation['test']['official']['hits_at'],
            'test_official': evaluation['test']['official'],
            'error_categories': read_json(root / 'errors.json')['counts']}


def analyze(directory: str | Path) -> dict:
    """Write six PNG figures and their numerical summary into analysis/."""
    root = Path(directory)
    summary = analysis_numbers(root)
    out = root / 'analysis'
    out.mkdir(exist_ok=True)
    write_json(out / 'analysis_summary.json', summary)
    try:
        import matplotlib
        matplotlib.use('Agg')
        import matplotlib.pyplot as plt
    except ImportError as error:
        raise RuntimeError('Figure rendering requires matplotlib==3.10.8; numerical summary was saved') from error
    with plt.rc_context({'font.family': 'DejaVu Sans', 'font.size': 9, 'figure.dpi': 120}):
        ncols = 4
        nrows = math.ceil(len(FEATURES) / ncols)
        fig, axes = plt.subplots(nrows, ncols, figsize=(15, 3 * nrows))
        for ax, name in zip(axes.flat, FEATURES):
            stats = []
            for label in ('positive', 'negative'):
                group = summary['feature_distributions'][name][label]
                quantiles = group['quantiles']
                if quantiles is not None:
                    low, q1, med, q3, high = quantiles
                    stats.append({'label': f'{label}\nn={group["count"]}', 'whislo': low,
                                  'q1': q1, 'med': med, 'q3': q3, 'whishi': high, 'fliers': []})
            if stats:
                ax.bxp(stats, showfliers=False)
            ax.set_title(name)
        for ax in axes.flat[len(FEATURES):]:
            ax.set_visible(False)
        fig.suptitle('TRAIN candidate pairs: positive versus negative')
        fig.tight_layout()
        fig.savefig(out / 'feature_distributions.png', metadata={'Software': 'M3'})
        plt.close(fig)

        def bars(filename: str, names: list[str], values: list[float], title: str) -> None:
            fig, ax = plt.subplots(figsize=(max(7, len(names) * .7), 4))
            ax.bar(names, values, color='#356c91')
            ax.set_title(title)
            ax.tick_params(axis='x', labelrotation=35)
            fig.tight_layout()
            fig.savefig(out / filename, metadata={'Software': 'M3'})
            plt.close(fig)

        comparison = summary['valid_model_comparison']
        bars('valid_model_comparison.png', [r['name'] for r in comparison],
             [r['valid_mrr_at_5'] for r in comparison], 'VALID MRR@5: model comparison')
        ablation = summary['ablation']
        bars('ablation.png', [r['group'] for r in ablation],
             [r['delta'] for r in ablation], 'VALID MRR@5 change after dropping feature group')
        slices = [(f'{m} / {s}\nn={v["denominator"]}', v['mrr_at_5'])
                  for m, sources in sorted(summary['test_mrr_by_member_source'].items())
                  for s, v in sorted(sources.items())]
        bars('test_mrr_by_member_source.png', [n for n, _ in slices], [v for _, v in slices],
             'TEST MRR@5 by member and label source')
        errors = summary['error_categories']
        bars('error_categories.png', list(errors), list(errors.values()), 'TEST error categories (rank != 1)')
        fig, ax = plt.subplots(figsize=(7, 4))
        hits = summary['hits_at']
        ax.plot(range(1, 6), [hits[str(k)] for k in range(1, 6)], marker='o')
        ax.set(xlabel='k', ylabel='Hit rate', ylim=(0, 1.05), xticks=range(1, 6), title='TEST hits@k')
        fig.tight_layout()
        fig.savefig(out / 'hits_at_k.png', metadata={'Software': 'M3'})
        plt.close(fig)
    return summary
