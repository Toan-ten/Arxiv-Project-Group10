"""Fixture ngoại tuyến cho Pipeline/Storage/Batch thật với transport arXiv giả.

Pha arXiv không gọi Semantic Scholar; fixture chặn mọi kết nối mạng thật.
"""
from pathlib import Path
import socket
import unittest
from unittest.mock import patch

import test_pipeline as fx
from src.m1.runtime import batch
from src.m1.runtime import measured_run as benchmark_runner
from src.m1.runtime import paper_pipeline as pipeline

PAIR, OTHER, THIRD = fx.PAIR, fx.OTHER, fx.THIRD


class PipelineFixture(unittest.TestCase):
    sleep = fx.PipelineTests.sleep
    open_response = fx.PipelineTests.open_response
    store = fx.PipelineTests.store
    manifest = fx.PipelineTests.manifest
    paper_path = fx.PipelineTests.paper_path
    snapshot = fx.PipelineTests.snapshot
    seed = fx.PipelineTests.seed

    def setUp(self):
        fx.PipelineTests.setUp(self)
        for item in (
            patch.object(socket, "create_connection", side_effect=AssertionError("Real network forbidden")),
            patch.object(socket.socket, "connect", side_effect=AssertionError("Real network forbidden")),
        ):
            item.start()
            self.addCleanup(item.stop)
        self.addCleanup(self.close_remaining)

    def close_remaining(self):
        for outcome in self.outcomes:
            if hasattr(outcome, "close"):
                outcome.close()

    def run_on(self, pairs=None, **changes):
        options = dict(timeout=15, max_attempts=1, versions=("v1",),
                       run_id="offline-fixture", revision_history=False)
        options.update(changes)
        return pipeline.run_selected([PAIR] if pairs is None else pairs, self.root, **options)

    def arxiv_success(self, pairs=(PAIR,), versions=1):
        self.outcomes.extend(r for pair in pairs for r in (
            fx.xml_response(pair[1], versions), fx.Response(fx.TEX)))

    def settings(self, **changes):
        result = dict(batch_id="arxiv-offline", max_ids=3, versions=("v1",),
                      timeout=15, max_attempts=1, revision_history=False,
                      log_root=Path(self.temp.name) / "logs")
        result.update(changes)
        return result

    def run_batch(self, pairs=None, **changes):
        return batch.run_batch([PAIR] if pairs is None else pairs, self.root,
                               **self.settings(**changes))

    def aggregate(self):
        return benchmark_runner.aggregate_batch(
            self.root, batch_id="arxiv-offline", log_root=Path(self.temp.name) / "logs")
