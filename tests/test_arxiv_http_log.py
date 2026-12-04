"""Kiểm thử ngoại tuyến nhật ký HTTP arXiv và giới hạn khi tiếp tục phiên."""
import copy
from email.utils import formatdate
import json
import unittest
from unittest.mock import patch

import test_arxiv_client as cf
import test_pipeline as fx
from src.m1.arxiv import client
from src.m1.runtime import batch
from src.m1.storage.corpus import CorpusStorage
from src.m1.runtime.paper_pipeline import PipelineStopped

class TransportAuditTests(unittest.TestCase):
    setUp = cf.ArxivClientTests.setUp
    open_response = cf.ArxivClientTests.open_response
    query = cf.ArxivClientTests.query

    def observe(self, **options):
        events = []
        with client.record_requests(events.append):
            result = self.query(**options)
        return result, events

    def test_success_timestamp_endpoint_status_and_identity(self):
        self.outcomes = [cf.FakeResponse()]
        _, events = self.observe()
        self.assertEqual(len(events), 1)
        event = events[0]
        self.assertEqual(event['request_started_at_utc'], client._utc(self.clock.wall_time()))
        self.assertEqual(event['http_status'], 200)
        self.assertEqual(event['endpoint'], client.API_URL)
        self.assertEqual(event['query_identifier'], cf.ARXIV_ID)
        self.assertEqual(event['attempt'], 1)
        self.assertIsNone(event['retry_after'])
        self.assertIsNone(event['cooldown_deadline_utc'])

    def test_numeric_retry_after_uses_response_receipt_not_request_start(self):
        self.outcomes = [cf.http_error(429, '120')]
        original = self.opener.open.side_effect
        def delayed(*args, **kwargs):
            self.clock.now += 2
            return original(*args, **kwargs)
        self.opener.open.side_effect = delayed
        result, events = self.observe(max_attempts=1)
        event = events[0]
        started = client._parse_utc(event['request_started_at_utc']).timestamp()
        received = client._parse_utc(event['response_received_at_utc']).timestamp()
        self.assertEqual(received - started, 2)
        self.assertEqual(client._parse_utc(event['cooldown_deadline_utc']).timestamp() - received, 120)
        self.assertEqual(event['retry_after'], '120')
        self.assertEqual((result['status'], result['attempts']), ('rate_limited', 1))
        self.sleep.assert_not_called()

    def test_http_date_deadline_is_preserved(self):
        raw = formatdate(self.clock.wall_time() + 90, usegmt=True)
        self.outcomes = [cf.http_error(429, raw)]
        _, events = self.observe(max_attempts=1)
        self.assertEqual(events[0]['retry_after'], raw)
        self.assertEqual(events[0]['cooldown_deadline_utc'], client._utc(self.clock.wall_time() + 90))

    def test_missing_invalid_past_and_overflow_headers_do_not_invent_deadlines(self):
        for raw in (None, 'invalid', '-1', '1.5', '9' * 500):
            with self.subTest(raw=raw):
                self.outcomes = [cf.http_error(429, raw)]
                _, events = self.observe(max_attempts=1)
                self.assertEqual(events[0]['retry_after'], raw)
                self.assertIsNone(events[0]['cooldown_deadline_utc'])
        past = formatdate(self.clock.wall_time() - 10, usegmt=True)
        self.assertLess(client._parse_utc(client._retry_deadline(past, client._utc(self.clock.wall_time()))).timestamp(),
                        self.clock.wall_time())

    def test_retry_attempts_are_logged_once_and_pacing_unchanged(self):
        self.outcomes = [cf.http_error(429, '12'), cf.FakeResponse()]
        result, events = self.observe()
        self.assertEqual([e['http_status'] for e in events], [429, 200])
        self.assertEqual([e['attempt'] for e in events], [1, 2])
        self.assertEqual(self.starts, [0, 12])
        self.assertEqual(result['attempts'], 2)
        self.assertEqual(client.MIN_INTERVAL, 3.0)

    def test_timeout_keeps_unknown_http_status(self):
        self.outcomes = [TimeoutError('offline')]
        _, events = self.observe(max_attempts=1)
        self.assertIsNone(events[0]['http_status'])
        self.assertIsNone(events[0]['response_received_at_utc'])
        self.assertIsNone(events[0]['cooldown_deadline_utc'])

    def test_audit_omits_secrets_arbitrary_query_headers_and_error_messages(self):
        marker = 'fixture-secret-do-not-log'
        error = cf.http_error(403)
        error.msg = marker
        error.headers['x-api-key'] = marker
        self.outcomes = [error]
        events = []
        with client.record_requests(events.append):
            client._request_arxiv(client.API_URL + '?id_list=' + cf.ARXIV_ID + '&token=' + marker,
                timeout=15, max_attempts=1, user_agent=marker,
                accept='application/atom+xml', read_response=lambda response: {})
        self.assertNotIn(marker, json.dumps(events))
        self.assertEqual(events[0]['http_status'], 403)


class BatchAuditTests(unittest.TestCase):
    setUp = fx.PipelineTests.setUp
    sleep = fx.PipelineTests.sleep
    open_response = fx.PipelineTests.open_response

    def run_batch(self, **settings):
        options = dict(batch_id='cooldown', max_ids=1, log_root=self.root.parent/'logs',
                       timeout=15, max_attempts=1, revision_history=True)
        options.update(settings)
        return batch.run_batch([fx.PAIR], self.root, **options)

    def seed_stop(self, raw='120'):
        self.outcomes = [fx.xml_response(), fx.http_error(429, raw)]
        return self.run_batch()

    def snapshot(self):
        return {p.relative_to(self.root.parent).as_posix(): p.read_bytes()
                for p in self.root.parent.rglob('*') if p.is_file()}

    def log_path(self):
        return next((self.root.parent/'logs/cooldown/attempts').glob('*.json'))

    def test_attempt_persists_metadata_and_source_events_before_stop(self):
        value = self.seed_stop()
        self.assertEqual(value, json.loads(self.log_path().read_text(encoding='utf-8')))
        events = value['arxiv_http_requests']
        self.assertEqual([e['http_status'] for e in events], [200, 429])
        self.assertEqual(events[1]['endpoint'], 'https://export.arxiv.org/src/'+fx.PAIR[1]+'v1')
        self.assertEqual(events[1]['query_identifier'], fx.PAIR[1]+'v1')
        self.assertEqual(events[1]['retry_after'], '120')
        self.assertEqual(value['http_metrics']['total']['attempts'], 2)
        self.assertEqual(value['http_metrics']['total']['retry_attempts'], 0)
        self.assertEqual(value['status'], 'stopped')
        self.assertEqual(CorpusStorage(self.root).read_manifest(*fx.PAIR)['versions']['v1']['status'], 'rate_limited')

    def test_restart_numeric_cooldown_blocks_before_requests_or_writes(self):
        value = self.seed_stop()
        before, count = self.snapshot(), len(self.requests)
        with patch.object(client, '_next_request_at', 0.0):
            with self.assertRaises(client.ArxivCooldownError) as caught:
                self.run_batch(resume=True)
        self.assertEqual(caught.exception.retry_at_utc, value['arxiv_http_requests'][-1]['cooldown_deadline_utc'])
        self.assertEqual(len(self.requests), count)
        self.assertEqual(before, self.snapshot())

    def test_restart_http_date_and_provider_cooldown_blocks_other_batch(self):
        raw = formatdate(1700000000 + 90, usegmt=True)
        self.seed_stop(raw)
        before = self.snapshot()
        with patch.object(client, '_next_request_at', 0.0):
            with self.assertRaises(client.ArxivCooldownError):
                self.run_batch(batch_id='other-cohort')
        self.assertEqual(before, self.snapshot())
        self.assertEqual(len(self.requests), 2)

    def test_expired_deadline_allows_one_source_request_without_discovery(self):
        self.seed_stop()
        path = self.log_path()
        old = path.read_bytes()
        self.now += 121
        self.outcomes = [fx.Response(fx.TEX)]
        with patch.object(client, '_next_request_at', 0.0):
            value = self.run_batch(resume=True)
        self.assertEqual(len(self.requests), 3)
        self.assertEqual(value['papers'][0]['result']['discovery']['action'], 'cached')
        self.assertEqual(len(value['arxiv_http_requests']), 1)
        self.assertEqual(old, path.read_bytes())
        self.assertTrue(CorpusStorage(self.root).should_skip_version(*fx.PAIR, 'v1'))

    def test_missing_header_has_no_fabricated_cooldown(self):
        self.seed_stop(None)
        batch.check_arxiv_cooldown(self.root.parent/'logs')
        self.assertIsNone(json.loads(self.log_path().read_text())['arxiv_http_requests'][-1]['cooldown_deadline_utc'])

    def test_legacy_log_without_events_is_readable_and_not_rewritten(self):
        self.outcomes = [fx.xml_response(), fx.Response(fx.TEX)]
        self.run_batch()
        path = self.log_path()
        old = json.loads(path.read_text())
        del old['arxiv_http_requests']
        path.write_text(json.dumps(old))
        before = path.read_bytes()
        batch.check_arxiv_cooldown(self.root.parent/'logs')
        result = self.run_batch(resume=True)
        self.assertEqual(result['arxiv_http_requests'], [])
        self.assertEqual(before, path.read_bytes())
        self.assertEqual(len(self.requests), 2)

    def test_invalid_deadline_evidence_fails_closed_and_preserves_bytes(self):
        self.seed_stop()
        path = self.log_path()
        original = json.loads(path.read_text())
        for bad in ({}, [], 'not-a-date', None):
            value = copy.deepcopy(original)
            value['arxiv_http_requests'][-1]['cooldown_deadline_utc'] = bad
            path.write_text(json.dumps(value))
            before = self.snapshot()
            with self.subTest(bad=bad), self.assertRaises(batch.BatchError):
                self.run_batch(resume=True)
            self.assertEqual(before, self.snapshot())
        self.assertEqual(len(self.requests), 2)

    def test_log_with_removed_retry_once_fields_fails_closed_and_preserves_bytes(self):
        """Chế độ retry_once thử nghiệm đã bỏ: log cũ mang trường của nó bị từ chối, không sửa."""
        self.seed_stop()
        path = self.log_path()
        value = json.loads(path.read_text())
        value['arxiv_http_requests'][-1].update(
            retry_wait_source='retry_after', retry_wait_deadline_utc=None,
            retry_wait_seconds=0.0, retry_429_decision='retry_once')
        path.write_text(json.dumps(value))
        before = self.snapshot()
        with self.assertRaises(batch.BatchError):
            self.run_batch(resume=True)
        self.assertEqual(before, self.snapshot())
        self.assertEqual(len(self.requests), 2)
        self.assertFalse(hasattr(client, 'retry_429_policy'))

    def test_http_event_write_failure_stops_without_following_request(self):
        self.outcomes = [fx.xml_response(), fx.Response(fx.TEX)]
        original = batch._save
        def fail_event(path, value):
            if value.get('arxiv_http_requests'):
                raise batch.BatchLogError('offline event write failure')
            return original(path, value)
        with patch.object(batch, '_save', side_effect=fail_event):
            with self.assertRaises(batch.BatchLogError):
                self.run_batch()
        self.assertEqual(len(self.requests), 1)
        self.assertIsNone(client._REQUEST_LOG.get())
        self.assertFalse(client._request_lock.locked())

    def test_deadline_is_durable_even_if_source_checkpoint_save_fails(self):
        self.outcomes = [fx.xml_response(), fx.http_error(429, '60')]
        with patch.object(CorpusStorage, 'record_source_result', side_effect=OSError('offline checkpoint')):
            with self.assertRaises(PipelineStopped):
                self.run_batch()
        before = self.snapshot()
        with patch.object(client, '_next_request_at', 0.0):
            with self.assertRaises(client.ArxivCooldownError):
                self.run_batch(resume=True)
        self.assertEqual(before, self.snapshot())
        self.assertEqual(len(self.requests), 2)


if __name__ == '__main__':
    unittest.main()


def test_request_event_records_version_page_on_export_mirror():
    event = client._request_event("https://export.arxiv.org/abs/2501.02724v2", 1)
    assert event["endpoint"] == "https://export.arxiv.org/abs/2501.02724v2"
    assert event["query_identifier"] == "2501.02724v2"
    main_site = client._request_event("https://arxiv.org/abs/2501.02724v2", 1)
    assert main_site["endpoint"] is None and main_site["query_identifier"] is None
