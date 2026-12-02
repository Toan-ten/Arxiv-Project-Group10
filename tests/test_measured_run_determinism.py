"""Báo cáo đo phải tất định theo byte, không phụ thuộc PYTHONHASHSEED."""
import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SNIPPET = r'''
import json
from src.m1.runtime.measured_run import _valid_resources
empty = {"status": "not_collected", "unit": "bytes", "sample_count": 0, "failed_sample_count": 0,
         "sum_sample_bytes": None, "initial_bytes": None, "final_bytes": None,
         "sampled_peak_bytes": None}
root = {"latest_status": "collected", "latest_bytes": 1, "latest_error_type": None,
        "final_status": "collected", "final_bytes": 1, "final_error_type": None}
value = {"schema_version": 2, "wall_seconds": 1.0, "sampling": {},
         "ram": dict(empty, average_bytes=None, source="fixture", scope="process"),
         "disk": dict(empty, roots=["/a", "/b"], corpus_root="/a", final_corpus_bytes=1,
                      root_samples={"/a": root, "/b": dict(root)})}
print(json.dumps(_valid_resources(value)))
'''


def test_root_samples_key_order_is_independent_of_hash_seed():
    outputs = set()
    for seed in ("1", "2", "3", "4", "5"):
        env = dict(os.environ, PYTHONHASHSEED=seed, PYTHONPATH=str(ROOT))
        outputs.add(subprocess.check_output([sys.executable, "-c", SNIPPET], cwd=ROOT, env=env, text=True))
    assert len(outputs) == 1
    samples = json.loads(outputs.pop())["disk"]["root_samples"]["/a"]
    assert list(samples) == ["latest_status", "latest_bytes", "latest_error_type",
                             "final_status", "final_bytes", "final_error_type"]
