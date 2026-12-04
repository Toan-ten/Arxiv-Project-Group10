"""Kiểm cấu hình runtime M1 chốt theo thành viên."""
import json

import pytest

from src.id_ranges import load_config
from src.m1.runtime.final_runtimes import load_final_runtimes

A = "1fb4f6f0b30461a1ce0a95bde2bec0205c1dc1cf"
B = "f08804fbcfeb2850c0306eb8cff173930ed47fe5"


def write(tmp_path, **override):
    data = {"tables_contract": "m1-tables-v3", "member_runtimes": {"1": A, "2": B},
            "accepted_session_runtimes": [A, B], **override}
    path = tmp_path / "runtimes.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


def test_repository_config_covers_every_assigned_member():
    runtimes = load_final_runtimes()
    assert set(runtimes.member_runtimes) == set(load_config())
    assert runtimes.member_runtime("24120035") == B
    assert {runtimes.member_runtime(m) for m in ("24120010", "24120232", "24120260")} == {A}


def test_session_commit_prefix_and_unknown_member(tmp_path):
    runtimes = load_final_runtimes(write(tmp_path))
    assert runtimes.accepts_session_commit(A[:7]) and runtimes.accepts_session_commit(B)
    assert not runtimes.accepts_session_commit(A[:6])
    assert not runtimes.accepts_session_commit("54e13ad")
    with pytest.raises(ValueError):
        runtimes.member_runtime("3")


@pytest.mark.parametrize("override", [
    {"member_runtimes": {"1": A[:7]}},
    {"accepted_session_runtimes": [A]},
    {"tables_contract": ""},
])
def test_invalid_config_is_rejected(tmp_path, override):
    with pytest.raises(ValueError):
        load_final_runtimes(write(tmp_path, **override))
