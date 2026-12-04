"""M1 archive extraction guards (scripts/m2_archives.py)."""
import tarfile
from unittest.mock import Mock

import pytest

from scripts import m2_archives as archives
from src.m2 import runner
from tests.m2_fixtures import fixture_archive


@pytest.mark.parametrize("path", ["../outside.tex", "C:/outside.tex", "a\\evil.tex", "/outside.tex",
                                  "2508-07872/../../evil"])
def test_unsafe_archive_never_reaches_parser(tmp_path, path, monkeypatch):
    _, archive = fixture_archive(tmp_path, 1, unsafe=path)
    monkeypatch.setattr(runner, "run", Mock(side_effect=AssertionError("must not parse unsafe input")))
    with pytest.raises(ValueError):
        archives.extract_archive(archive, tmp_path / "stage")
    assert not (tmp_path / "outside.tex").exists()


def test_tar_symlink_and_duplicate_are_rejected(tmp_path):
    for kind in ["symlink", "duplicate"]:
        archive = tmp_path / (kind + ".tar.gz")
        with tarfile.open(archive, "w:gz") as stream:
            member = tarfile.TarInfo("2508-07872")
            if kind == "symlink":
                member.type = tarfile.SYMTYPE
                member.linkname = "../../outside"
                stream.addfile(member)
            else:
                member.type = tarfile.DIRTYPE
                stream.addfile(member)
                stream.addfile(member)
        with pytest.raises(ValueError, match="Link/special/duplicate"):
            archives.extract_archive(archive, tmp_path / (kind + "-stage"))


def test_expected_ids_follow_the_group_ranges():
    owner, ids = archives.expected_ids(1)
    assert owner == "24120010" and len(ids) == 100 and ids[0] == "2508.07872"
    with pytest.raises(ValueError):
        archives.expected_ids(201)
