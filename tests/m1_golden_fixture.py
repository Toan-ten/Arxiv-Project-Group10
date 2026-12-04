"""Fixture notebook ngoại tuyến; chỉ thay HTTP và đầu vào môi trường đo."""
from __future__ import annotations

import datetime as dt
import gzip
import hashlib
import importlib
import io
import itertools
import json
import os
import platform
import shutil
import subprocess
from pathlib import Path
import random
import socket
import sys
import tarfile
import tempfile
import time
from types import SimpleNamespace
import uuid
from contextlib import ExitStack, redirect_stdout
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from test_pipeline import Response, atom, archive, TEX, BIB
from test_semantic_scholar import Response as S2Response
from test_s2_batch_optimization import batch_paper
from m1_fixture_clock import FrozenDateTime, EPOCH

MEMBER = '24120260'
# Hai cohort thật; tám bài tồn tại, 192 ID còn lại có Atom rỗng.
FOUND = ['2501.02642', '2501.02643', '2501.02644', '2501.02645',
         '2501.02646', '2501.02742', '2501.02743', '2501.02744']
RUNTIME = '462c691fa9e593b7a57f3c5a338e6c999e2f0079'


def run():
    from src import m1_workflow as workflow
    from src.m1.arxiv import client as arxiv_client
    from src.m1.arxiv import source as arxiv_source
    from src.m1.s2 import client as s2
    from src.m1.runtime import sessions as session_evidence
    from src.m1.runtime.resources import ResourceSampler
    from src.m1.config import M1Config
    from src.m1.storage.corpus import _atomic_json

    # Nạp trước các binding datetime/ResourceSampler được thay trong môi trường test.
    for path in sorted((Path(__file__).resolve().parents[1] / 'src').rglob('*.py')):
        if path.name != '__init__.py':
            importlib.import_module('src.' + '.'.join(
                path.relative_to(Path(__file__).resolve().parents[1] / 'src').with_suffix('').parts))
    original_uuid4 = uuid.uuid4
    counter, names = itertools.count(1), itertools.count()
    elapsed = [1000.0]
    calls, writes, results = [], [], []
    stdout = io.StringIO()
    real_tarinfo = tarfile.TarFile.gettarinfo

    def sleep(seconds):
        elapsed[0] += seconds

    def tarinfo(self, *args, **kwargs):
        info = real_tarinfo(self, *args, **kwargs)
        info.mtime, info.uid, info.gid = EPOCH, 0, 0
        info.uname = info.gname = 'fixture'
        return info

    class Sampler:
        def __init__(self, root, **kwargs):
            self.inner = ResourceSampler(root, ram_reader=lambda: 1024,
                                         system_ram_reader=lambda: 4096,
                                         disk_reader=lambda _: 2048, **kwargs)
        def start(self):
            self.inner.sample_disk()
            self.inner.sample_ram()
        def stop(self):
            self.inner.sample_ram()
            self.inner.sample_disk(final=True)
        def report(self):
            return self.inner.report()

    def forbidden(*args, **kwargs):
        raise AssertionError('Fixture S0 cấm mạng thật')

    with ExitStack() as stack:
        stack.enter_context(patch.object(tempfile._RandomNameSequence, '__next__',
                                         lambda _: f'{next(names):08d}'))
        # Tên cố định giúp cả checksum JSON có đường dẫn bên trong cũng tất định.
        # TemporaryDirectory tạo độc quyền, không ghi đè thư mục đã tồn tại.
        root = Path(stack.enter_context(tempfile.TemporaryDirectory(prefix='m1-s0-', dir='/tmp')))
        stack.enter_context(patch.object(tempfile, 'tempdir', str(root)))
        stack.enter_context(patch.object(os, 'getcwd', lambda: str(root)))
        stack.enter_context(patch.object(time, 'time', lambda: float(EPOCH)))
        stack.enter_context(patch.object(time, 'monotonic', lambda: elapsed[0]))
        stack.enter_context(patch.object(time, 'perf_counter', lambda: elapsed[0]))
        stack.enter_context(patch.object(time, 'sleep', sleep))
        stack.enter_context(patch.object(random, 'uniform', lambda lo, hi: lo))
        stack.enter_context(patch.object(uuid, 'uuid4', lambda: uuid.UUID(int=next(counter))))
        stack.enter_context(patch.object(os, 'getpid', lambda: 424242))
        stack.enter_context(patch.object(os, 'cpu_count', lambda: 2))
        stack.enter_context(patch.object(platform, 'platform', lambda: 'fixture-linux'))
        stack.enter_context(patch.object(platform, 'python_version', lambda: '3.11.0'))
        stack.enter_context(patch.object(shutil, 'disk_usage', lambda _: SimpleNamespace(
            total=8192, used=2048, free=6144)))
        from src.m1.runtime import benchmark
        stack.enter_context(patch.object(benchmark, '_total_ram_bytes', lambda: 4096))
        stack.enter_context(patch.object(benchmark, '_git_commit', lambda: RUNTIME))

        def git_metadata(command, **kwargs):
            if command == ['git', 'rev-parse', 'HEAD']:
                value = RUNTIME + '\n'
            elif command == ['git', 'status', '--porcelain', '--untracked-files=normal']:
                value = ''
            else:
                raise AssertionError(f'Subprocess ngoài fixture: {command}')
            return value if kwargs.get('text') else value.encode()
        stack.enter_context(patch.object(subprocess, 'check_output', git_metadata))
        stack.enter_context(patch.object(socket.socket, 'connect', forbidden))
        stack.enter_context(patch.object(socket.socket, 'connect_ex', forbidden))
        stack.enter_context(patch.object(socket, 'getaddrinfo', forbidden))
        stack.enter_context(patch.object(subprocess, 'Popen', forbidden))
        stack.enter_context(patch.object(tarfile.TarFile, 'gettarinfo', tarinfo))
        stack.enter_context(patch.object(dt, 'datetime', FrozenDateTime))
        stack.enter_context(patch.dict(session_evidence.SessionBudget.__init__.__kwdefaults__, clock=lambda: elapsed[0]))
        stack.enter_context(patch.dict(session_evidence.finish_session_envelope.__kwdefaults__, clock=lambda: elapsed[0]))
        stack.enter_context(patch.dict(os.environ, {'M1_RUNTIME_COMMIT': RUNTIME}))

        def atomic(path, payload):
            _atomic_json(path, payload)
            writes.append(str(Path(path).relative_to(root)))

        for module in list(sys.modules.values()):
            if not getattr(module, '__name__', '').startswith('src.'):
                continue
            if getattr(module, 'datetime', None) is dt.datetime or getattr(module, 'datetime', None) is FrozenDateTime.__base__:
                stack.enter_context(patch.object(module, 'datetime', FrozenDateTime))
            if getattr(module, 'uuid4', None) is original_uuid4:
                stack.enter_context(patch.object(module, 'uuid4', uuid.uuid4))
            if getattr(module, 'ResourceSampler', None) is ResourceSampler:
                stack.enter_context(patch.object(module, 'ResourceSampler', Sampler))
            if getattr(module, '_atomic_json', None) is _atomic_json:
                stack.enter_context(patch.object(module, '_atomic_json', atomic))
        stack.enter_context(patch.object(arxiv_client, '_next_request_at', 0.0))
        stack.enter_context(patch.object(s2, 'DEFAULT_LIMITER', s2.RateLimiter()))
        drive, local = root / 'drive' / MEMBER, root / 'local' / MEMBER
        cache = drive.parent / 'shared' / 'kaggle_snapshot'
        cache.mkdir(parents=True)
        rows = [{'id': aid, 'authors_parsed': [['Author', 'Fixture', '']],
                 'journal-ref': 'Journal & Test 1 (2025)',
                 'versions': [{'version': 'v1', 'created': '2025-02-12'},
                              *([{'version': 'v2', 'created': '2025-02-12'}] if aid == FOUND[0] else [])]}
                for aid in FOUND]
        snapshot = cache / 'arxiv-metadata-oai-snapshot.json'
        snapshot.write_text(''.join(json.dumps(row) + '\n' for row in rows))
        (cache / 'snapshot.manifest.json').write_text(json.dumps({
            'sha256': hashlib.sha256(snapshot.read_bytes()).hexdigest(),
            'downloaded_at': '2026-11-12T00:00:00Z', 'provider_updated_at': None}))

        def arxiv_open(request, timeout):
            url = request.full_url
            calls.append({'provider': 'arxiv', 'url': url})
            parsed = urlsplit(url)
            if '/api/query' in parsed.path:
                ids = parse_qs(parsed.query)['id_list'][0].split(',')
                entries = []
                for identifier in ids:
                    aid = identifier.split('v')[0]
                    if aid in FOUND:
                        version = int(identifier.split('v')[1]) if 'v' in identifier else (2 if aid == FOUND[0] else 1)
                        raw = atom(aid, version).decode()
                        entries.append(raw[raw.index('<entry>'):raw.index('</entry>') + 8])
                return Response(('<feed xmlns="http://www.w3.org/2005/Atom" xmlns:arxiv="http://arxiv.org/schemas/atom" xmlns:opensearch="http://a9.com/-/spec/opensearch/1.1/">'
                                 + f'<opensearch:totalResults>{len(entries)}</opensearch:totalResults>' + ''.join(entries) + '</feed>').encode(), 'application/atom+xml')
            target = parsed.path.rsplit('/', 1)[-1]
            aid = target.split('v')[0]
            if '/abs/' in parsed.path:
                return Response(f'<html>{target} This version has been withdrawn by the author</html>'.encode(), 'text/html')
            assert '/src/' in parsed.path and aid in FOUND, url
            if aid == FOUND[1]:
                raise HTTPError(url, 404, 'fixture withdrawn', {}, io.BytesIO())
            if aid == FOUND[2]:
                return Response(gzip.compress(b'<html><body>HTML submission</body></html>', mtime=0))
            if aid == FOUND[3]:
                return Response(archive({'../escape.tex': TEX}))
            if aid == FOUND[4]:
                response = Response(b'')
                response.headers.replace_header('Content-Length', str(arxiv_source.MAX_DOWNLOAD_BYTES + 1))
                return response
            entries = {'main.tex': TEX, 'refs.bib': BIB, 'image.png': b'PNG',
                       'paper.bbl': b'\\begin{thebibliography}{1}\\bibitem{x} X.\\end{thebibliography}'}
            return Response(archive(entries))

        first_s2 = [8]
        def s2_open(request, timeout):
            url = request.full_url
            if request.data:
                ids = [aid.removeprefix('ARXIV:') for aid in json.loads(request.data)['ids']]
                calls.append({'provider': 's2', 'url': url, 'ids': ids})
                if first_s2[0]:
                    first_s2[0] -= 1
                    raise HTTPError(url, 429, 'fixture rate limit', {'Retry-After': '1'}, io.BytesIO())
                rows = []
                for aid in ids:
                    if aid not in FOUND or aid == FOUND[5]:
                        rows.append(None)
                        continue
                    row = batch_paper(aid)
                    if aid == FOUND[6]:
                        row.update(externalIds={'ArXiv': '2401.99999'}, title='Completely unrelated quantum mechanics research')
                    if aid == FOUND[7]:
                        row.update(externalIds={'ArXiv': '2401.99999'}, title='Offline fixture')
                    rows.append(row)
                return S2Response(rows)
            calls.append({'provider': 's2', 'url': url})
            raise HTTPError(url, 404, 'fixture not found', {}, io.BytesIO())

        stack.enter_context(patch.object(arxiv_client, '_opener', SimpleNamespace(open=arxiv_open)))
        stack.enter_context(patch.object(s2, '_opener', SimpleNamespace(open=s2_open)))
        settings = dict(drive_root=drive, local_root=local, cohort_limit=2)
        # arXiv dùng đúng cấu hình production như notebook. S2 tắt tự tiếp tục để
        # kiểm nhánh dừng ở HTTP 429 rồi chạy lại thủ công từ checkpoint.
        s2_stop_on_429 = M1Config.from_options(auto_resume_429=False)
        with redirect_stdout(stdout):
            results.append(workflow.run_m1_arxiv_member(MEMBER, kaggle_token='offline-fixture', **settings))
            first = workflow.run_m1_s2_member(MEMBER, semantic_scholar_api_key='offline-fixture',
                                             config=s2_stop_on_429, **settings)
            assert first['stopped'] and first['stop_reason']['http_status'] == 429, first.get('stop_reason')
            results.append(first)
            results.append(workflow.run_m1_s2_member(MEMBER, semantic_scholar_api_key='offline-fixture',
                                                     config=s2_stop_on_429, **settings))
            results.append(workflow.run_m1_validation_member(MEMBER, **settings))
            results.append(workflow.run_m1_normalization_member(MEMBER, **settings))
            official = workflow.run_m1_official_export_member(MEMBER, **settings)
            results.append(official)
            assert official['status'] == 'exported'
            assert official['manifest']['rows'] == {'papers': 8, 'references': 5}
            # Giữ cả loại/thông báo ngoại lệ và hành vi không ghi đè evidence hỏng.
            evidence = next(drive.glob('05_checkpoints/*/s2/cohort_0151/papers/2501-02642/metadata.json'))
            original = evidence.read_bytes()
            evidence.write_bytes(b'{}\n')
            from src.m1_phases import M1PhaseError
            try:
                workflow.run_m1_s2_member(
                    MEMBER, semantic_scholar_api_key='offline-fixture',
                    config=s2_stop_on_429, **settings)
            except M1PhaseError as exc:
                assert 'Checksum' in str(exc)
                results.append({'api': 's2_corrupt_checkpoint',
                                'raised': type(exc).__name__, 'message': str(exc)})
            else:
                raise AssertionError('S2 đã nhận evidence sai checksum')
            assert evidence.read_bytes() == b'{}\n'
            evidence.write_bytes(original)
        files = {}
        for path in sorted(root.rglob('*')):
            if not path.is_file():
                continue
            raw = path.read_bytes()
            item = {'sha256': hashlib.sha256(raw).hexdigest(), 'bytes': len(raw)}
            if path.suffix == '.json':
                item['json'] = ([json.loads(line) for line in raw.splitlines()]
                                if path.name == 'arxiv-metadata-oai-snapshot.json' else json.loads(raw))
            elif path.suffix == '.parquet':
                import pyarrow.parquet as pq
                item['rows'] = pq.read_table(path).to_pylist()
                item['schema'] = str(pq.read_schema(path))
            files[str(path.relative_to(root))] = item
        payload = {'files': files, 'stdout': stdout.getvalue(), 'write_order': writes,
                   'http_calls': calls, 'results': results}
        # Chỉ đổi đường dẫn trong phần dễ đọc; sha256 luôn tính trên bytes thật.
        return json.loads(json.dumps(payload, ensure_ascii=False)
                          .replace(str(root), '<WORKSPACE>')
                          .replace(str(Path(__file__).resolve().parents[1]), '<REPO>'))


if __name__ == '__main__':
    # Tar members carry file permission bits. The golden was recorded with umask 002;
    # CI runners use 022, which changes every archive checksum. Pin it here.
    os.umask(0o002)
    Path(sys.argv[1]).write_text(json.dumps(run(), ensure_ascii=False, sort_keys=True, indent=2) + '\n')
