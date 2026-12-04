"""Bố cục Drive M1: tên thư mục đọc được và README tự sinh."""
import json

from src.m1.storage.layout import (
    DriveLayout,
    render_member_readme,
    selection_label,
    session_folder_name,
)
from src.m1.runtime.sessions import finish_session_envelope, start_session_envelope

SELECTION = {"cohorts": [151, 152, 153], "fingerprint": "0c44ee61c6a1" + "f" * 52}


def test_numbered_directories_follow_pipeline_order(tmp_path):
    layout = DriveLayout(tmp_path / "24120260")
    names = [path.relative_to(layout.root).parts[0] for path in (
        layout.inputs, layout.archives, layout.bbl_artifacts, layout.sessions,
        layout.arxiv_batches, layout.checkpoints, layout.validation, layout.tables)]
    assert names == sorted(names) and names[0] == "00_inputs" and names[-1] == "07_tables"
    assert layout.arxiv_batch_logs.parent == layout.arxiv_experiments.parent == layout.arxiv_batches
    assert layout.corpus_archive(151).name == "cohort_0151_corpus.tar.gz"
    assert layout.lock("phase_writer_24120260").parent == layout.locks
    assert layout.shared_kaggle_snapshot == tmp_path / "shared" / "kaggle_snapshot"


def test_selection_and_session_names_are_readable():
    assert selection_label(SELECTION) == "c0151-0153_0c44ee61c6a1"
    assert (session_folder_name("2026-12-10T09:30:05.123+00:00", "arxiv", "a" * 24 + "1b2c3d4e")
            == "20261210-093005_arxiv_1b2c3d4e")


def test_session_lookup_reads_identity_not_folder_suffix(tmp_path):
    layout = DriveLayout(tmp_path / "24120260")
    first = start_session_envelope(layout.sessions, "a" * 24 + "12345678", "arxiv")
    # Cùng 8 ký tự cuối nhưng khác ID: tra cứu phải đọc session_id trong tệp.
    assert layout.session_dir("b" * 24 + "12345678") is None
    assert layout.session_dir("a" * 24 + "12345678") == first.parent
    assert layout.session_dir("missing") is None


def test_readme_summarizes_archives_sessions_and_tables(tmp_path):
    layout = DriveLayout(tmp_path / "24120260")
    layout.archives.mkdir(parents=True)
    for cohort in (151, 152):
        layout.corpus_archive(cohort).write_bytes(b"x")
    official = layout.tables_dir(SELECTION) / "official"
    official.mkdir(parents=True)
    (official / "manifest.json").write_text(
        json.dumps({"status": "official", "rows": {"papers": 200, "references": 3011}}))
    running = start_session_envelope(layout.sessions, "c" * 32, "s2")
    done = start_session_envelope(layout.sessions, "d" * 32, "arxiv")
    finish_session_envelope(done, started_monotonic=0.0, clock=lambda: 3725.0)
    text = layout.readme.read_text(encoding="utf-8")
    assert text == render_member_readme(layout)
    assert "Số archive corpus: 2" in text and "0151–0152" in text
    assert f"`{done.parent.name}` | arxiv | xong" in text and "1 giờ 02 phút 05 giây" in text
    assert f"`{running.parent.name}` | s2 | đang chạy hoặc bị ngắt" in text
    assert "c0151-0153_0c44ee61c6a1/official` — official, papers: 200, references: 3011" in text
