"""M1Config: một nguồn tham số, mặc định production, ghi vào session.json."""
import inspect
import json
from types import SimpleNamespace

import pytest
import unittest

from src import m1_workflow
from src.m1.config import CONFIG_SCHEMA, M1Config, S2Settings
from src.m1.phases.checkpoint import _session_start
from src.m1.storage.layout import DriveLayout
from src.m1.s2 import integration as adapter

SELECTION = {"mssv": "24120260", "fingerprint": "f" * 64, "scope": "full",
             "cohorts": [151], "expected_count": 100}


def test_defaults_are_the_production_configuration():
    config = M1Config()
    assert config.session_budget_seconds == 36000
    assert config.s2.reference_strategy == "batch_m1"
    assert config.auto_resume_429.enabled is True
    assert (config.arxiv.discovery_batch_size, config.arxiv.retry_wait_budget_seconds) == (20, 300.0)
    assert S2Settings().client_defaults() == {
        "timeout": 30.0, "max_attempts": 8, "min_interval": 1.0, "reference_limit": 100,
        "max_pages": 1000, "max_response_bytes": 10_000_000, "max_retry_wait": 600.0,
        "backoff_base": 3.0, "backoff_cap": 60.0,
    }


def test_flat_options_map_to_sections_and_unknown_names_fail():
    config = M1Config.from_options(budget_seconds=60, reference_strategy="paginated",
                                   auto_resume_429=False, auto_resume_429_max_per_session=3,
                                   arxiv_discovery_batch_size=10, s2_max_attempts=4)
    assert config.session_budget_seconds == 60
    assert config.s2.reference_strategy == "paginated" and config.s2.max_attempts == 4
    assert config.auto_resume_429.enabled is False and config.auto_resume_429.max_per_session == 3
    assert config.arxiv.discovery_batch_size == 10
    # Trường không đổi giữ mặc định production.
    assert config.s2.enrichment_batch_size == 100
    with pytest.raises(TypeError, match="s2_typo"):
        M1Config.from_options(s2_typo=1)


@pytest.mark.parametrize("options", [
    {"reference_strategy": "all_at_once"},
    {"budget_seconds": 0},
    {"s2_metadata_batch_size": 2.5},
    {"arxiv_discovery_batch_size": True},
    {"s2_min_interval_seconds": float("nan")},
])
def test_invalid_values_are_rejected(options):
    with pytest.raises(ValueError):
        M1Config.from_options(**options)


def test_record_is_json_and_written_to_session_envelope(tmp_path):
    config = M1Config.from_options(reference_strategy="paginated")
    runner = SimpleNamespace(layout=DriveLayout(tmp_path / "24120260"))
    _session_id, envelope, _started = _session_start(runner, SELECTION, "s2", config)
    stored = json.loads(envelope.read_text(encoding="utf-8"))["configuration"]
    assert stored == json.loads(json.dumps(config.to_record()))
    assert stored["schema"] == CONFIG_SCHEMA and stored["s2"]["reference_strategy"] == "paginated"
    _session_id, envelope, _started = _session_start(runner, SELECTION, "arxiv")
    assert json.loads(envelope.read_text(encoding="utf-8"))["configuration"] == M1Config().to_record()


def test_public_phases_take_config_instead_of_flat_tunables():
    for function in (m1_workflow.run_m1_arxiv_member, m1_workflow.run_m1_s2_member,
                     m1_workflow.run_m1_validation_member, m1_workflow.run_m1_member):
        parameters = inspect.signature(function).parameters
        assert parameters["config"].default is None
        assert not {"budget_seconds", "auto_resume_429", "reference_strategy"} & set(parameters)


class TestS2ClientConfiguration(unittest.TestCase):
    """S2Settings.client_defaults() đi qua s2_integration.configuration(); kiểm phần xác thực."""

    def test_s2_configuration_parameter_validation(self):
        """Verify that max_attempts, min_interval, max_retry_wait, backoff_base, backoff_cap
        are all accepted, validated, and normalized by s2_integration.configuration().
        """
        valid_cfg = {
            "timeout": 30.0,
            "max_attempts": 5,
            "min_interval": 3.5,
            "reference_limit": 100,
            "max_retry_wait": 300.0,
            "backoff_base": 5.0,
            "backoff_cap": 60.0,
        }
        res = adapter.configuration(valid_cfg)
        self.assertEqual(res["max_attempts"], 5)
        self.assertEqual(res["min_interval"], 3.5)
        self.assertEqual(res["max_retry_wait"], 300.0)
        self.assertEqual(res["backoff_base"], 5.0)
        self.assertEqual(res["backoff_cap"], 60.0)

        # max_attempts must be >= 1 integer
        with self.assertRaises(ValueError):
            adapter.configuration(dict(valid_cfg, max_attempts=0))
        with self.assertRaises(ValueError):
            adapter.configuration(dict(valid_cfg, max_attempts="5"))

        # min_interval must be positive finite float/int
        with self.assertRaises(ValueError):
            adapter.configuration(dict(valid_cfg, min_interval=-1.0))
        with self.assertRaises(ValueError):
            adapter.configuration(dict(valid_cfg, min_interval=0.0))

        # max_retry_wait must be positive finite float/int
        with self.assertRaises(ValueError):
            adapter.configuration(dict(valid_cfg, max_retry_wait=-5.0))

        # backoff_base must not exceed backoff_cap
        with self.assertRaises(ValueError):
            adapter.configuration(dict(valid_cfg, backoff_base=70.0, backoff_cap=60.0))
