"""Small deterministic artifact writers shared by M3 stages."""
from __future__ import annotations

import csv
import hashlib
import json
import subprocess
from pathlib import Path
from typing import Any, Iterable


def sha256(path: str | Path) -> str:
    """Hash a file without loading it all into memory."""
    digest = hashlib.sha256()
    with Path(path).open('rb') as stream:
        for block in iter(lambda: stream.read(1 << 20), b''):
            digest.update(block)
    return digest.hexdigest()


def read_json(path: str | Path) -> Any:
    """Read a UTF-8 JSON artifact."""
    return json.loads(Path(path).read_text(encoding='utf-8'))


def write_json(path: str | Path, value: Any) -> None:
    """Atomically replace a generated JSON artifact."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + '.tmp')
    temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2,
                                    sort_keys=True) + '\n', encoding='utf-8')
    temporary.replace(path)


def write_csv(path: Path, rows: Iterable[dict], fields: Iterable[str]) -> None:
    """Write a table, including headers when it is empty."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('w', encoding='utf-8', newline='') as stream:
        writer = csv.DictWriter(stream, fieldnames=list(fields))
        writer.writeheader()
        for row in rows:
            writer.writerow({k: json.dumps(v, sort_keys=True) if isinstance(v, (dict, list))
                             else v for k, v in row.items()})


def code_commit() -> str | None:
    """Read the checkout revision without changing Git state."""
    try:
        result = subprocess.run(['git', 'rev-parse', 'HEAD'], capture_output=True,
                                text=True, check=True,
                                cwd=Path(__file__).resolve().parents[2])
        return result.stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return None


def component(value: str) -> str:
    """Require one portable directory name."""
    if not value or value in ('.', '..') or any(c in value for c in '/\\\x00'):
        raise ValueError(f'Invalid directory name: {value!r}')
    return value
