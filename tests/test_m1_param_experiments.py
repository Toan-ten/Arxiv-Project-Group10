"""Kiểm chứng ngoại tuyến bộ thí nghiệm; transport thật của repo dùng HTTP giả."""
from email.message import Message
import io
import json
from pathlib import Path
from types import SimpleNamespace
import threading
from urllib.error import HTTPError
from urllib.request import Request

import pytest

from scripts import m1_param_experiments as exp
from src import semantic_scholar as s2


class Clock:
    def __init__(self):
        self.now = 0.0

    def monotonic(self):
        return self.now

    def sleep(self, seconds):
        self.now += seconds


class Response(io.BytesIO):
    def __init__(self, body, content_type, clock=None, status=200):
        super().__init__(body)
        self.status = status
        self.headers = Message()
        self.headers["Content-Type"] = content_type
        self.headers["Content-Length"] = str(len(body))
        self.clock = clock

    def read(self, *args):
        body = super().read(*args)
        if body and self.clock:
            self.clock.now += 0.2
        return body


def paper(identifier):
    return dict(paperId="s2-" + identifier, externalIds={"ArXiv": identifier},
                title="Offline paper", authors=[dict(name="Example Author")],
                referenceCount=2, references=[dict(paperId="r1", title="Reference", authors=[],
                externalIds={"ArXiv": "hep-th/9901001"}, year=1999)] * 2)


@pytest.fixture
def offline(monkeypatch):
    clock = Clock()
    calls = []

    def send(request, timeout):
        calls.append(dict(url=request.full_url, start=clock.now, body=request.data))
        if request.data:
            ids = [identifier.removeprefix("ARXIV:") for identifier in json.loads(request.data)["ids"]]
            return Response(json.dumps([paper(identifier) for identifier in ids]).encode(), "application/json", clock)
        return Response(json.dumps(dict(data=[{"citedPaper": paper("hep-th/9901001")["references"][0]}] * 2,
                                        total=2, offset=0)).encode(), "application/json", clock)

    transport = SimpleNamespace(open=send)
    monkeypatch.setattr(s2, "_opener", transport)
    monkeypatch.setattr(exp.time, "monotonic", clock.monotonic)
    monkeypatch.setattr(exp.time, "sleep", clock.sleep)
    monkeypatch.setenv("SEMANTIC_SCHOLAR_API_KEY", "offline-secret-never-record")
    return SimpleNamespace(clock=clock, calls=calls, send=send, transport=transport)


def gates(clock):
    return exp.Gate(1, threading.Event(), 100000, clock=clock.monotonic, sleep=clock.sleep)


def test_fixed_sample_and_e2_estimate():
    assert len(exp.IDS) == len(set(exp.IDS)) == 200
    assert exp.IDS[0] == "2501.02642" and exp.IDS[-1] == "2501.02841"
    assert exp.plan("e2")["s2_primary_requests"] == 72


@pytest.mark.parametrize("status", [403])
def test_provider_stop_blocks_s2_and_logs_once(tmp_path, offline, status):
    headers = Message()
    headers["Retry-After"] = "600"
    def blocked(request, timeout):
        raise HTTPError(request.full_url, status, "offline-secret-never-record", headers, io.BytesIO(b"secret body"))
    setattr(s2, "_opener", SimpleNamespace(open=blocked))
    trial = exp.Trial(tmp_path, 1, "e2", "100")
    token = exp.TRIAL.set(trial)
    s2_gate = gates(offline.clock)
    try:
        with exp.transports(s2_gate), exp.logical_call("blocked"):
            with pytest.raises(exp.SafeStop, match=f"http_{status}"):
                s2.fetch_metadata(list(exp.IDS[:2]), max_attempts=1)
            with pytest.raises(exp.SafeStop, match="provider_stop"):
                s2._opener.open(Request("https://api.semanticscholar.org/graph/v1/paper/batch"))
    finally:
        exp.TRIAL.reset(token)
    assert len(trial.requests) == 1
    assert trial.requests[0]["status"] == status
    assert trial.requests[0]["retry_after"] == 600
    assert trial.requests[0]["bytes"] == 0
    assert "secret" not in (trial.path / "requests.jsonl").read_text()


def test_request_budget_and_time_budget_stop_without_send():
    clock = Clock()
    gate = exp.Gate(3, threading.Event(), 100, limit=1, clock=clock.monotonic, sleep=clock.sleep)
    gate.enter()
    gate.leave()
    with pytest.raises(exp.SafeStop, match="request_budget"):
        gate.enter()
    gate = exp.Gate(3, threading.Event(), 2, clock=clock.monotonic, sleep=clock.sleep)
    gate.enter()
    gate.leave()
    with pytest.raises(exp.SafeStop, match="time_budget"):
        gate.enter()


def test_custom_batches_print_correct_plan_and_keep_baselines(tmp_path, offline, capsys):
    assert exp.main(["e2", "--output", str(tmp_path / "e2"), "--batch-sizes", "50", "100"]) == 0
    assert json.loads(capsys.readouterr().out)["s2_primary_requests"] == 24
    with pytest.raises(SystemExit):
        exp.main(["e2", "--output", str(tmp_path / "bad"), "--batch-sizes", "50", "100", "100"])
    with pytest.raises(SystemExit):
        exp.main(["e2", "--output", str(tmp_path / "bad"), "--batch-sizes", "100"])
    assert not offline.calls


def row(config, wall=100, **kwargs):
    return dict(config=str(config), wall_seconds=wall, stage="confirmation", complete=True,
                content_sha256="same", http_429=0, http_errors=0, data_errors=0, **kwargs)


@pytest.mark.parametrize("wall,selected", [(96, "20"), (95, "100"), (90, "100")])
def test_selection_threshold(wall, selected):
    rows = [row(20), row(20), row(100, wall), row(100, wall)]
    assert exp.choose(rows, "20")["selected"] == selected


@pytest.mark.parametrize("change", [{"complete": False}, {"content_sha256": "different"},
                                    {"http_429": 1}, {"http_errors": 1}, {"data_errors": 1}])
def test_selection_rejects_any_bad_trial_instead_of_dropping_it(change):
    candidate = row(100, 1)
    candidate.update(change)
    assert exp.choose([row(20), row(20), candidate, row(100, 1)], "20")["selected"] == "20"


def test_screening_and_one_confirmation_are_not_evidence():
    screening = row(100, 1)
    screening["stage"] = "screening"
    assert exp.choose([row(20), screening], "20")["status"] == "INCOMPLETE"
    assert exp.choose([row(20), row(20), row(100, 1), screening], "20")["selected"] == "20"
    baseline = row(20)
    baseline["content_sha256"] = "changed"
    assert exp.choose([row(20), baseline], "20")["reason"] == "baseline_content_changed"


def test_reference_multiset_preserves_duplicates_and_ignores_order():
    assert exp.multiset([1, 2, 1]) == exp.multiset([2, 1, 1])
    assert exp.multiset([1, 1]) != exp.multiset([1])
    assert exp.ratio(0, 0, "papers/papers")["value"] is None


def test_mocked_e2_two_rounds_and_effective_200_for_250_500(tmp_path, offline):
    output = tmp_path / "e2"
    assert exp.main(["e2", "--execute", "--output", str(output)]) == 0
    summary = exp.summarize(output)
    assert set(summary["selections"]) == {"e2", "e2_metadata", "e2_enrichment"}
    assert len(summary["rows"]) == 10
    assert len(offline.calls) == 72
    assert all(r["counts"]["references_complete"] == 200 and r["counts"]["references_items"] == 400 for r in summary["rows"])
    assert all(r["complete"] for r in summary["rows"])
    assert all(r["attempt"] == 1 for path in output.rglob("requests.jsonl") for r in map(json.loads, path.read_text().splitlines()))
    assert max(len(json.loads(call["body"])["ids"]) for call in offline.calls) == 200
    assert summary["selections"]["e2_metadata"]["status"] == "EVALUATED"


def test_fallback_truncation_count_and_content_with_duplicates(tmp_path, offline, monkeypatch):
    original = offline.send
    def send(request, timeout):
        if request.data:
            ids = [i.removeprefix("ARXIV:") for i in json.loads(request.data)["ids"]]
            rows = [paper(i) for i in ids]
            for value in rows:
                value["references"] = value["references"][:1]
            return Response(json.dumps(rows).encode(), "application/json", offline.clock)
        return original(request, timeout)
    monkeypatch.setattr(s2, "_opener", SimpleNamespace(open=send))
    trial = exp.Trial(tmp_path, 1, "e2", "20")
    token = exp.TRIAL.set(trial)
    try:
        with exp.transports(gates(offline.clock)):
            trial.scholar(exp.IDS[:1], 20, s2.RateLimiter(max_requests_per_window=None))
    finally:
        exp.TRIAL.reset(token)
    assert trial.counts["fallback_papers"] == trial.counts["truncated_papers"] == 1
    assert trial.counts["references_complete"] == 1
    assert trial.content["references"][exp.IDS[0]]["items"][0][1] == 2
    assert trial.requests[-1]["start_monotonic"] - trial.requests[-2]["end_monotonic"] >= 1


def test_empty_results_cannot_be_complete(tmp_path):
    for index, name in enumerate(("e2",)):
        trial = exp.Trial(tmp_path, index, name, "20")
        assert not trial.finish(1)["complete"]


def test_error_body_bytes_and_pacing_preserve_s2_size_split(tmp_path, offline, monkeypatch):
    first = True
    original = offline.send
    def send(request, timeout):
        nonlocal first
        if first:
            first = False
            payload = json.dumps(dict(message="Response would exceed maximum size")).encode()
            raise HTTPError(request.full_url, 400, "size", Message(), io.BytesIO(payload))
        return original(request, timeout)
    monkeypatch.setattr(s2, "_opener", SimpleNamespace(open=send))
    trial = exp.Trial(tmp_path, 1, "e2", "20")
    token = exp.TRIAL.set(trial)
    try:
        with exp.transports(gates(offline.clock)):
            trial.scholar(exp.IDS[:2], 20, s2.RateLimiter(max_requests_per_window=None), metadata=False)
    finally:
        exp.TRIAL.reset(token)
    assert trial.counts["splits"] == 1 and trial.counts["references_complete"] == 2
    assert trial.requests[0]["status"] == 400 and trial.requests[0]["bytes"] > 0
    assert len(trial.requests) == 3


def test_durable_log_failure_stops_future_requests(tmp_path, offline, monkeypatch):
    trial = exp.Trial(tmp_path, 1, "e2", "20")
    def failed(row):
        raise OSError("offline log write failure")
    monkeypatch.setattr(trial, "event", failed)
    token = exp.TRIAL.set(trial)
    s2_gate = gates(offline.clock)
    try:
        with exp.transports(s2_gate), exp.logical_call("failed"):
            with pytest.raises(exp.SafeStop, match="evidence_write_error"):
                s2.fetch_metadata(list(exp.IDS[:1]), max_attempts=1)
            with pytest.raises(exp.SafeStop, match="provider_stop"):
                s2.fetch_metadata(list(exp.IDS[1:2]), max_attempts=1)
    finally:
        exp.TRIAL.reset(token)
    assert not s2_gate.lock.locked()
    assert len(offline.calls) == 1


def test_summarize_checks_content_and_artifact_hashes(tmp_path, offline):
    output = tmp_path / "e2"
    exp.main(["e2", "--execute", "--output", str(output)])
    content = next(output.rglob("content.json"))
    content.write_text('{}')
    summary = exp.summarize(output)
    assert summary["status"] == "INCOMPLETE"
    assert any(not r["checksums_valid"] for r in summary["rows"])


def test_summarize_empty_and_corrupted_results(tmp_path):
    assert exp.summarize(tmp_path)["status"] == "INCOMPLETE"
    (tmp_path / "result.json").write_text('{broken')
    assert exp.summarize(tmp_path)["invalid_results"] == [str(tmp_path / "result.json")]


def test_offline_e4_nested_events_deduplicates_and_reports_cooldown(tmp_path):
    event = dict(request_started_at_utc="2026-12-02T00:00:00Z", response_received_at_utc="2026-12-02T00:00:02Z",
                 t_end="2026-12-02T00:00:02Z",
                 http_status=429, retry_after="600", attempt=1, endpoint="https://api.semanticscholar.org/graph/v1/paper/batch",
                 header="offline-secret-never-record")
    next_event = dict(event, request_started_at_utc="2026-12-02T00:10:02Z",
                      response_received_at_utc="2026-12-02T00:10:03Z", t_end="2026-12-02T00:10:03Z", http_status=200, retry_after=None)
    source = tmp_path / "session.json"
    exp.write_json(source, dict(s2_http_requests=[event, next_event]))
    copy = tmp_path / "copy.json"
    copy.write_bytes(source.read_bytes())
    aggregate = tmp_path / "aggregate.json"
    exp.write_json(aggregate, dict(http_requests=999, http_errors=333))
    result = exp.analyze_e4([source, copy, aggregate], tmp_path / "e4")
    assert result["request_records"] == 2
    assert result["http_429"] == exp.ratio(1, 2, "HTTP 429/request records")
    assert result["modeled_429_delays"][0]["exceeds_budget"]
    assert result["cooldown_observation"]["600"]["value"] == 1
    assert result["files_without_request_events"] == 1
    assert result["policy"]["no_jitter_total_seconds"] == pytest.approx(sum(result["policy"]["no_jitter_schedule"]))
    assert result["policy"]["no_jitter_total_seconds"] <= 300
    assert result["policy"]["no_jitter_total_seconds"] + 60 > 300
    assert "offline-secret" not in (tmp_path / "e4" / "observed_requests.jsonl").read_text()


def test_e4_without_logs_reports_unknown_not_zero_success(tmp_path):
    result = exp.analyze_e4([], tmp_path / "e4")
    assert result["status"] == "INCOMPLETE"
    assert result["http_429"]["value"] is None
    assert result["cooldown_observation"]["300"]["value"] is None


def test_e4_legacy_header_receipt_is_not_body_completion(tmp_path):
    source = tmp_path / "legacy.json"
    exp.write_json(source, [dict(request_started_at_utc="2026-12-02T00:00:00Z",
                               response_received_at_utc="2026-12-02T00:00:01Z", http_status=429),
                           dict(request_started_at_utc="2026-12-02T00:20:00Z", http_status=200)])
    result = exp.analyze_e4([source, tmp_path / "missing"], tmp_path / "e4")
    assert len(result["observed_429_successor_gaps"]) == 1
    assert result["observed_429_successor_gaps"][0]["timing_basis"] == "headers_received"
    assert result["cooldown_observation"]["300"]["value"] is None
    assert result["missing_inputs"] == [str(tmp_path / "missing")]


def test_dry_run_never_calls_http_or_creates_output(tmp_path, offline):
    for name in ("e2",):
        output = tmp_path / name
        assert exp.main([name, "--output", str(output)]) == 0
        assert not output.exists()
    assert not offline.calls


def test_output_refuses_existing_directory(tmp_path, offline):
    with pytest.raises(FileExistsError):
        exp.main(["e2", "--execute", "--output", str(tmp_path)])
    assert not offline.calls


def test_notebook_has_valid_code_pin_guard_and_no_outputs():
    notebook = json.loads((Path(__file__).resolve().parents[1] / "notebooks/m1_param_experiments.ipynb").read_text())
    code = []
    for cell in notebook["cells"]:
        if cell["cell_type"] == "code":
            source = ''.join(cell["source"])
            compile(source, "notebook-cell", "exec")
            assert cell["outputs"] == [] and cell["execution_count"] is None
            code.append(source)
    combined = '\n'.join(code)
    assert 'PIN = ""' in combined
    assert 'merge-base' in combined and 'actual == PIN' in combined
    assert 'userdata.get("SEMANTIC_SCHOLAR_API_KEY")' in combined
    assert '90 * 60' in combined and 'run_notebook_experiments' in combined
    assert 'MyDrive/M1-param-experiments' in combined


@pytest.mark.parametrize("mode", ["recover", "exhaust", "budget"])
def test_production_retry_policy(tmp_path, offline, monkeypatch, mode):
    attempts = 0
    maximum = exp.S2_DEFAULTS["max_attempts"]

    def send(request, timeout):
        nonlocal attempts
        attempts += 1
        if mode != "recover" or attempts == 1:
            headers = Message()
            if mode == "budget":
                headers["Retry-After"] = "601"
            raise HTTPError(request.full_url, 429, "secret", headers, io.BytesIO())
        return offline.send(request, timeout)

    monkeypatch.setattr(s2, "_opener", SimpleNamespace(open=send))
    monkeypatch.setattr(s2.random, "uniform", lambda *args: 0)
    trial = exp.Trial(tmp_path, 1, "e2", "100")
    token = exp.TRIAL.set(trial)
    began = offline.clock.now
    try:
        with exp.transports(gates(offline.clock)):
            def execute():
                trial.scholar(exp.IDS, 100, s2.RateLimiter(1, max_requests_per_window=None))
            if mode == "recover":
                execute()
            else:
                reason = "auto_resume_429_trial_limit"
                with pytest.raises(exp.SafeStop, match=reason):
                    execute()
                trial.status = reason
    finally:
        exp.TRIAL.reset(token)
    result = trial.finish(offline.clock.now - began)
    if mode == "recover":
        assert result["complete"]
        assert result["http_429"] == 1
        assert result["retry_wait_seconds"] >= 3
        assert result["wall_seconds"] >= result["retry_wait_seconds"]
        events = [json.loads(line) for line in (trial.path / "requests.jsonl").read_text().splitlines()]
        assert sum(row["retry_wait_seconds"] for row in events) == result["retry_wait_seconds"]
    else:
        # S2 tự từ chối Retry-After vượt budget trước khi sleep.
        expected_attempts = 2 if mode == "budget" else 2 * maximum
        assert attempts == expected_attempts
        assert not result["complete"]
        assert result["http_429"] == attempts


def test_request_budgets_allow_trial_wait_over_600(tmp_path, offline, monkeypatch):
    attempts = {}

    def send(request, timeout):
        signature = (request.full_url, request.data)
        attempts[signature] = attempts.get(signature, 0) + 1
        if attempts[signature] == 1:
            headers = Message()
            headers["Retry-After"] = "350"
            raise HTTPError(request.full_url, 429, "offline", headers, io.BytesIO())
        return offline.send(request, timeout)

    monkeypatch.setattr(s2, "_opener", SimpleNamespace(open=send))
    trial = exp.Trial(tmp_path, 1, "e2", "100")
    token = exp.TRIAL.set(trial)
    began = offline.clock.now
    try:
        with exp.transports(gates(offline.clock)):
            trial.scholar(exp.IDS, 100, s2.RateLimiter(1, max_requests_per_window=None))
    finally:
        exp.TRIAL.reset(token)
    result = trial.finish(offline.clock.now - began)
    assert result["status"] == "COMPLETE" and result["complete"]
    assert result["retry_wait_seconds"] >= 1400
    assert all(value == 2 for value in attempts.values())
    assert result["auto_resume_count"] == 0


def terminal_transport(offline, failures):
    """Mỗi phần tử ghi số HTTP 429 trước lần thành công kế tiếp."""
    pending = iter(failures)
    remaining = next(pending, 0)
    sent = []

    def send(request, timeout):
        nonlocal remaining
        sent.append((request.full_url, request.data))
        if remaining:
            remaining -= 1
            raise HTTPError(request.full_url, 429, "offline", Message(), io.BytesIO())
        remaining = next(pending, 0)
        return offline.send(request, timeout)

    return SimpleNamespace(open=send, sent=sent)


@pytest.mark.parametrize("budget_exceeded", [False, True])
def test_terminal_429_resumes_exact_request_and_completes(tmp_path, offline, monkeypatch, budget_exceeded):
    maximum = 1 if budget_exceeded else exp.S2_RETRY["max_attempts"]
    transport = terminal_transport(offline, [maximum, 0])
    original_send = transport.open

    def send(request, timeout):
        try:
            return original_send(request, timeout)
        except HTTPError as exc:
            if budget_exceeded:
                exc.headers["Retry-After"] = "601"
            raise

    transport.open = send
    monkeypatch.setattr(s2, "_opener", transport)
    campaign = exp.ResumeCampaign(seed=42)
    trial = exp.Trial(tmp_path, 1, "e2", "100", resume_campaign=campaign)
    token = exp.TRIAL.set(trial)
    began = offline.clock.now
    try:
        with exp.transports(gates(offline.clock)):
            trial.scholar(exp.IDS, 100, s2.RateLimiter(1, max_requests_per_window=None))
    finally:
        exp.TRIAL.reset(token)
    result = trial.finish(offline.clock.now - began)
    assert result["complete"] and result["status"] == "COMPLETE"
    assert result["auto_resume_count"] == campaign.auto_resume_count == 1
    assert result["auto_resume_seed"] == 42
    expected = 601 if budget_exceeded else exp.random.Random(42).uniform(300, 600)
    assert result["cooldown_seconds"] == pytest.approx(expected)
    assert result["wall_seconds"] >= result["retry_wait_seconds"] + expected
    assert len(set(transport.sent[:maximum + 1])) == 1
    assert [row["attempt"] for row in trial.requests[:maximum + 1]] == list(range(1, maximum + 1)) + [1]


@pytest.mark.parametrize("seed", [0, 14, 42])
def test_second_terminal_429_stops_same_trial(tmp_path, offline, monkeypatch, seed):
    jitter = exp.random.Random(seed)
    monkeypatch.setattr(s2.random, "uniform", jitter.uniform)
    transport = terminal_transport(offline, [8, 8])
    monkeypatch.setattr(s2, "_opener", transport)
    trial = exp.Trial(tmp_path, 1, "e2", "100", resume_campaign=exp.ResumeCampaign(seed))
    token = exp.TRIAL.set(trial)
    try:
        with exp.transports(gates(offline.clock)):
            with pytest.raises(exp.SafeStop, match="auto_resume_429_trial_limit"):
                trial.scholar(exp.IDS, 100, s2.RateLimiter(1, max_requests_per_window=None))
    finally:
        exp.TRIAL.reset(token)
    assert trial.auto_resume_count == 1
    assert len(transport.sent) == 17  # 8 lỗi, thành công, 8 lỗi request kế tiếp.


@pytest.mark.parametrize("delay", [5e-10, 1e-12])
def test_retry_sleep_preserves_subnanosecond_limiter_delay(tmp_path, offline, delay):
    trial = exp.Trial(tmp_path, 1, "e2", "100")
    token = exp.TRIAL.set(trial)
    original_sleep, original_request = exp.time.sleep, s2._request_json
    try:
        with exp.transports(gates(offline.clock)), exp.logical_call("metadata"):
            offline.clock.now = 10.0
            limiter = s2.RateLimiter(1, max_requests_per_window=None)
            limiter._next_request_at = offline.clock.now + delay
            scheduled = limiter._next_request_at
            # Kiểm tra bước tiến trước khi vào vòng lặp client: lỗi cũ phải
            # fail bằng assertion, không làm chính test hồi quy treo vô hạn.
            exp.time.sleep(scheduled - offline.clock.now)
            assert offline.clock.now == scheduled
            with limiter.request_slot():
                assert offline.clock.now == scheduled
    finally:
        exp.TRIAL.reset(token)
    assert exp.time.sleep is original_sleep
    assert s2._request_json is original_request


def test_campaign_allows_only_two_resumes(tmp_path, offline, monkeypatch):
    transport = terminal_transport(offline, [8, 8, 8])
    monkeypatch.setattr(s2, "_opener", transport)
    campaign = exp.ResumeCampaign(seed=7)
    with exp.transports(gates(offline.clock)):
        for number in range(1, 4):
            trial = exp.Trial(tmp_path, number, "e2", "100", resume_campaign=campaign)
            token = exp.TRIAL.set(trial)
            try:
                with exp.logical_call("metadata"):
                    def fetch():
                        return s2.fetch_metadata(list(exp.IDS[:1]), limiter=s2.RateLimiter(
                            1, max_requests_per_window=None), **exp.S2_RETRY)
                    if number < 3:
                        assert fetch()[0]["status"] == "found"
                    else:
                        with pytest.raises(exp.SafeStop, match="auto_resume_429_campaign_limit"):
                            fetch()
                        # logical_call chỉ xét response thành công khi thoát bình thường.
                        exp.CALL.get()["last"] = None
            finally:
                exp.TRIAL.reset(token)
            assert trial.auto_resume_count == (1 if number < 3 else 0)
    assert campaign.auto_resume_count == 2


def test_cooldown_obeys_wall_deadline_and_restores_transport(tmp_path, offline, monkeypatch):
    transport = terminal_transport(offline, [8])
    monkeypatch.setattr(s2, "_opener", transport)
    original = s2._request_json
    trial = exp.Trial(tmp_path, 1, "e2", "100")
    token = exp.TRIAL.set(trial)
    s2_gate = gates(offline.clock)
    s2_gate.deadline = 300
    try:
        with pytest.raises(exp.SafeStop, match="time_budget"):
            with exp.transports(s2_gate):
                trial.scholar(exp.IDS, 100, s2.RateLimiter(1, max_requests_per_window=None))
    finally:
        exp.TRIAL.reset(token)
    assert offline.clock.now == 300
    assert trial.auto_resume_count == 1
    assert 0 < trial.cooldown_seconds < 300
    assert len(transport.sent) == 8
    assert s2._request_json is original and s2._opener is transport


def test_notebook_run_cells_use_shared_runner_and_compile():
    notebook = json.loads((Path(__file__).resolve().parents[1] / "notebooks/m1_param_experiments.ipynb").read_text())
    source = "\n".join("".join(cell["source"]) for cell in notebook["cells"] if cell["cell_type"] == "code")
    assert "run_notebook_experiments(REPO, BATCH_OUTPUT, DEADLINE)" in source
    assert '"campaign-" + uuid.uuid4()' in source
    compile(source, "notebook", "exec")



def test_notebook_runner_only_launches_e2(tmp_path, offline, monkeypatch, capsys):
    commands = []
    def run(command, **kwargs):
        commands.append(command)
        return SimpleNamespace(returncode=0, stdout="child stdout", stderr="child stderr")
    monkeypatch.setattr(exp.subprocess, "run", run)
    output = tmp_path / "campaign"
    statuses = exp.run_notebook_experiments(Path.cwd(), output, 100000)
    assert [command[2] for command in commands] == ["e2"]
    assert statuses == {"e2": dict(status="completed", returncode=0)}
    assert not offline.calls
    assert sorted(path.name for path in output.iterdir()) == ["run_status.json", "summary.json"]
    captured = capsys.readouterr()
    assert "child stdout" in captured.out and "child stderr" in captured.err
    assert json.loads((output / "run_status.json").read_text()) == statuses
