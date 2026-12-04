"""Sinh inventory import M1 của consumer M2/M3 từ các ref Git cục bộ.

Chạy trực tiếp từ repo; không fetch, checkout hay import implementation M2/M3.
"""
from __future__ import annotations

import ast
import importlib.util
import json
from pathlib import Path, PurePosixPath
import re
import subprocess

ROOT = Path(__file__).resolve().parents[1]
OUTPUT = ROOT / 'tests/golden/m1_import_inventory.json'


def git(*arguments):
    return subprocess.check_output(['git', *arguments], cwd=ROOT, text=True)


def consumer(path):
    return bool(re.search(r'(^|[/_])m[23]([/_.]|$)', path))


def parse_cell(source):
    # Bỏ magic/shell dòng đơn, vẫn AST-parse để giữ import nhiều dòng.
    cleaned = '\n'.join('' if line.lstrip().startswith(('%', '!')) else line
                        for line in source.lstrip('\ufeff').splitlines())
    return ast.parse(cleaned)


def build_inventory():
    refs = [ref for ref in git('for-each-ref', '--format=%(refname:short)').splitlines()
            if re.match(r'origin/(feat/m[23]|fix/m2|integration/)', ref)
            or ref == 'feat/m3-group-pipeline']
    modules = {'src.' + '.'.join(path.relative_to(ROOT / 'src').with_suffix('').parts)
               for path in (ROOT / 'src').rglob('*.py')}
    records = []
    scanned = []
    for ref in refs:
        # grep chỉ tìm ứng viên; AST mới xác định module/symbol và import tương đối.
        matched = subprocess.run(
            ['git', 'grep', '-l', '-E',
             r'(from[[:space:]]+(src|[.])|import[[:space:]]+src)',
             ref, '--', '*.py', '*.ipynb'],
            cwd=ROOT, capture_output=True, text=True, check=False)
        if matched.returncode not in (0, 1):
            raise RuntimeError(matched.stderr)
        for entry in matched.stdout.splitlines():
            _, path = entry.split(':', 1)
            if not consumer(path):
                continue
            scanned.append({'ref': ref, 'path': path})
            content = git('show', entry)
            chunks = [content]
            if path.endswith('.ipynb'):
                chunks = [''.join(cell['source']) for cell in json.loads(content)['cells']
                          if cell['cell_type'] == 'code']
            for cell_index, chunk in enumerate(chunks):
                tree = parse_cell(chunk)
                for node in ast.walk(tree):
                    imports = []
                    if isinstance(node, ast.ImportFrom):
                        module = node.module or ''
                        if node.level:
                            package = '.'.join(PurePosixPath(path).parent.parts)
                            module = importlib.util.resolve_name('.' * node.level + module, package)
                        for alias in node.names:
                            name, symbol = module, alias.name
                            if name == 'src' and 'src.' + symbol in modules:
                                name, symbol = 'src.' + symbol, None
                            if name in modules:
                                imports.append((name, symbol))
                    elif isinstance(node, ast.Import):
                        imports = [(alias.name, None) for alias in node.names
                                   if alias.name in modules]
                    for module, symbol in imports:
                        record = dict(ref=ref, path=path, line=node.lineno,
                                      module=module, symbol=symbol)
                        if path.endswith('.ipynb'):
                            record['code_cell_index'] = cell_index
                        records.append(record)
    return {
        'scope': 'Consumer có m2/m3 trong đường dẫn; Python và cell code notebook; import tuyệt đối/tương đối.',
        'refs': {ref: git('rev-parse', ref).strip() for ref in refs},
        'scanned_consumers': scanned,
        'consumers': records,
        'imports': sorted({(row['module'], row['symbol'] or '') for row in records}),
    }


if __name__ == '__main__':
    result = build_inventory()
    OUTPUT.write_text(json.dumps(result, ensure_ascii=False, indent=2) + '\n')
    print(f"{len(result['refs'])} ref; {len(result['consumers'])} vị trí; "
          f"{len(result['imports'])} import M1.")
