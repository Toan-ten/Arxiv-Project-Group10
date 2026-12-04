"""Version dates and arXiv-first enrichment: fake HTTP, TEMP only."""
import copy
import json
from urllib.parse import parse_qs, urlsplit
import unittest
from unittest.mock import patch

import test_pipeline as fx
from pipeline_fixture import PipelineFixture as _Fixtures
from src.m1.arxiv import history
from src.m1.runtime import batch
from src.m1.s2 import integration as s2_integration
from src.m1.storage.corpus import StorageError

PAIR, DATE = fx.PAIR, fx.DATE
DATES = [DATE, "2025-02-13T10:00:00Z", "2025-02-14T11:00:00Z"]


def entry(version="v1", identifier=PAIR[1], date=None, published=DATE):
    date = DATES[int(version[1:]) - 1] if date is None else date
    return (
        '<feed xmlns="http://www.w3.org/2005/Atom"><entry>'
        f'<id>https://arxiv.org/abs/{identifier}{version}</id>'
        f'<published>{published}</published><updated>{date}</updated>'
        '</entry></feed>'
    ).encode()


class HistoryTests(unittest.TestCase):
    setUp = fx.PipelineTests.setUp
    sleep = fx.PipelineTests.sleep
    open_response = fx.PipelineTests.open_response
    store = fx.PipelineTests.store
    seed = fx.PipelineTests.seed
    snapshot = fx.PipelineTests.snapshot
    paper_path = fx.PipelineTests.paper_path

    def fetch(self, **options):
        return history.enrich_version_history(self.store(), *PAIR, timeout=15, **options)

    def queue_history(self, n=3):
        self.outcomes = [fx.Response(entry(f"v{i}"), "application/atom+xml")
                         for i in range(1, n + 1)]

    def test_all_dates_and_provenance_saved_without_touching_sources(self):
        self.seed(versions=3, completed=True)
        source = (self.paper_path() / "v1/main.tex").read_bytes()
        self.queue_history()
        value = self.fetch()
        metadata = self.store().read_metadata(*PAIR)
        self.assertEqual(value["status"], "complete")
        self.assertEqual(metadata["revised_dates"], DATES[1:])
        self.assertEqual([v["date"] for v in metadata["versions"]], DATES)
        self.assertTrue(all(v["date_status"] == "verified" for v in metadata["versions"]))
        self.assertEqual(metadata["mssv"], PAIR[0])
        self.assertEqual(metadata["provenance"]["version_history"]["snapshot"], value["records"])
        self.assertEqual((self.paper_path() / "v1/main.tex").read_bytes(), source)
        self.assertTrue(self.store().should_skip_version(*PAIR, "v1"))
        self.assertFalse((self.paper_path() / "v2").exists())
        self.assertEqual(self.starts, [0, 3, 6])
        queries = [parse_qs(urlsplit(u).query) for u in self.requests]
        self.assertEqual([q["id_list"] for q in queries], [[PAIR[1] + v] for v in ("v1", "v2", "v3")])
        self.assertEqual(metadata["status"], "partial")
        self.assertEqual(self.store().read_references(*PAIR)["status"], "not_attempted")

    def test_valid_history_cached_without_requests_or_json_writes(self):
        self.seed(versions=3)
        self.queue_history()
        self.fetch()
        before, count = self.snapshot(), len(self.requests)
        self.assertEqual(self.fetch()["action"], "cached")
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(len(self.requests), count)

    def test_final_papers_projection_has_exact_schema(self):
        self.seed(versions=3)
        self.queue_history()
        self.fetch()
        row = history.paper_row(self.store(), *PAIR)
        self.assertEqual(set(row), {"arxiv_id", "title", "authors", "submission_date", "revised_dates", "venue"})
        self.assertEqual(row["revised_dates"], DATES[1:])
        self.assertIsNone(row["venue"])

    def test_unknown_revisions_do_not_export_as_empty(self):
        self.seed(versions=3)
        with self.assertRaises(StorageError):
            history.paper_row(self.store(), *PAIR)

    def test_one_confirmed_version_can_export_empty_revisions(self):
        self.seed(versions=1)
        self.assertEqual(history.paper_row(self.store(), *PAIR)["revised_dates"], [])

    def test_parser_accepts_old_style_exact_id(self):
        identifier = "hep-th/9901001"
        result = history.parse_version_response(entry("v2", identifier), identifier + "v2")
        self.assertEqual(result["versioned_id"], identifier + "v2")
        self.assertEqual(result["date"], DATES[1])

    def test_parser_rejects_missing_wrong_or_ambiguous_evidence(self):
        valid = entry("v2").decode()
        samples = [
            entry("v3"), valid.replace(PAIR[1], fx.OTHER[1]),
            valid.replace('<updated>', '<wrong>').replace('</updated>', '</wrong>'),
            valid.replace(DATES[1], "2025"), valid.replace(DATES[1], "2025-02-13T10:00:00"),
            valid.replace(DATES[1], "2025-02-11T10:00:00Z"),
            valid.replace('<entry>', '<entry><id>https://arxiv.org/abs/' + PAIR[1] + 'v2</id>'),
            valid.replace('https://arxiv.org/abs/', 'https://example.com/abs/'),
            valid.replace('</entry>', '<updated>' + DATES[1] + '</updated></entry>'),
            '<feed/>', '<broken', bytes([255]),
            '<!DOCTYPE feed [<!ENTITY e "x">]>' + valid,
            valid.replace('</entry>', '<link rel="alternate" href="https://arxiv.org/abs/' + PAIR[1] + 'v3"/></entry>'),
            valid.replace('<entry>', '<link rel="self" href="https://export.arxiv.org/api/query?id_list=' + PAIR[1] + 'v3"/><entry>'),
            b'x' * (history.MAX_XML_BYTES + 1), None,
        ]
        for xml in samples:
            with self.subTest(xml=str(xml)[:100]), self.assertRaises(StorageError):
                history.parse_version_response(xml, PAIR[1] + "v2")

    def test_parser_preserves_exact_timezone_instant(self):
        result = history.parse_version_response(entry("v2", date="2025-02-13T12:00:00+02:00"), PAIR[1] + "v2")
        self.assertEqual(result["date"], DATES[1])

    def test_v1_published_updated_disagreement_rejected(self):
        with self.assertRaises(StorageError):
            history.parse_version_response(entry("v1", date=DATES[1]), PAIR[1] + "v1")

    def test_http_policy_errors_stop_without_checkpoint_writes(self):
        self.seed(versions=3)
        for status in (403, 429):
            with self.subTest(status=status):
                before, count = self.snapshot(), len(self.requests)
                self.outcomes = [fx.Response(entry(), "application/atom+xml"), fx.http_error(status)]
                value = self.fetch()
                self.assertTrue(value["stopped"])
                self.assertEqual(value["http_status"], status)
                self.assertEqual(value["status"], "partial")
                self.assertEqual(len(value["records"]), 1)
                self.assertEqual(len(self.requests) - count, 2)
                self.assertEqual(self.snapshot(), before)

    def test_timeout_or_http404_never_becomes_empty_history(self):
        self.seed(versions=3)
        for outcome in (TimeoutError(), fx.http_error(404)):
            with self.subTest(outcome=type(outcome).__name__):
                before = self.snapshot()
                self.outcomes = [outcome]
                result = self.fetch()
                self.assertEqual(result["status"], "failed")
                self.assertFalse(result["stopped"])
                self.assertEqual(self.snapshot(), before)

    def test_latest_fallback_or_invalid_mime_does_not_save(self):
        self.seed(versions=3)
        for response in (fx.Response(entry("v3"), "application/atom+xml"), fx.Response(b'<html/>', "text/html")):
            with self.subTest(response=response):
                before = self.snapshot()
                self.outcomes = [response]
                self.assertEqual(self.fetch()["error"]["type"], "invalid_response")
                self.assertEqual(self.snapshot(), before)

    def test_conflicting_published_date_preserves_all_checkpoint_bytes(self):
        self.seed(versions=3)
        before = self.snapshot()
        self.queue_history()
        self.outcomes[1] = fx.Response(entry("v2", published="2025-02-11T09:00:00Z"), "application/atom+xml")
        with self.assertRaisesRegex(StorageError, "conflicting submission"):
            self.fetch()
        self.assertEqual(self.snapshot(), before)

    def test_conflicting_existing_date_preserves_checkpoint(self):
        self.seed(versions=3)
        metadata = self.store().read_metadata(*PAIR)
        metadata["versions"][1].update(date="2025-02-13T10:00:01Z", date_status="verified")
        self.store().save_metadata(*PAIR, metadata)
        before = self.snapshot()
        self.queue_history()
        with self.assertRaisesRegex(StorageError, "known version date"):
            self.fetch()
        self.assertEqual(self.snapshot(), before)

    def test_revision_dates_must_be_in_version_order(self):
        self.seed(versions=3)
        self.queue_history()
        self.outcomes[2] = fx.Response(entry("v3", date="2025-02-12T10:00:00Z"), "application/atom+xml")
        before = self.snapshot()
        with self.assertRaisesRegex(StorageError, "revision order"):
            self.fetch()
        self.assertEqual(self.snapshot(), before)

    def test_inconsistent_checkpoint_rejected_before_requests_and_writes(self):
        self.seed(versions=3)
        path = self.paper_path() / 'manifest.json'
        manifest = json.loads(path.read_text())
        del manifest['versions']['v2']
        path.write_text(json.dumps(manifest), encoding='utf-8')
        before = self.snapshot()
        with self.assertRaises(StorageError):
            self.fetch()
        self.assertEqual(self.requests, [])
        self.assertEqual(self.snapshot(), before)

    def test_damaged_source_rejected_before_history_fetch(self):
        self.seed(versions=3, completed=True)
        (self.paper_path() / 'v1/main.tex').write_bytes(b'corrupt fixture')
        before = self.snapshot()
        with self.assertRaises(StorageError):
            self.fetch()
        self.assertEqual(self.requests, [])
        self.assertEqual(self.snapshot(), before)

    def test_damaged_history_cache_is_not_silently_refetched(self):
        self.seed(versions=3)
        self.queue_history()
        self.fetch()
        path = self.paper_path() / 'metadata.json'
        metadata = json.loads(path.read_text())
        metadata['provenance']['version_history']['snapshot'][1]['date'] = DATES[0]
        path.write_text(json.dumps(metadata), encoding='utf-8')
        before, count = self.snapshot(), len(self.requests)
        with self.assertRaises(StorageError):
            self.fetch()
        self.assertEqual(len(self.requests), count)
        self.assertEqual(self.snapshot(), before)

    def test_unknown_provenance_requires_audit_instead_of_overwrite(self):
        self.seed(versions=3)
        metadata = self.store().read_metadata(*PAIR)
        metadata['provenance']['version_history'] = {'provider': 'some-other-source'}
        self.store().save_metadata(*PAIR, metadata)
        before = self.snapshot()
        with self.assertRaises(StorageError):
            self.fetch()
        self.assertEqual(self.requests, [])
        self.assertEqual(self.snapshot(), before)

    def test_bad_options_and_ownership_fail_before_requests(self):
        self.seed(versions=3)
        before = self.snapshot()
        for option in ({'timeout': 0}, {'max_attempts': 0}, {'user_agent': chr(10)}, {'max_attempts': True}):
            with self.subTest(option=option), self.assertRaises(ValueError):
                history.enrich_version_history(self.store(), *PAIR, **option)
        with self.assertRaises(StorageError):
            history.enrich_version_history(self.store(), fx.OTHER[0], PAIR[1])
        self.assertEqual(self.requests, [])
        self.assertEqual(self.snapshot(), before)


    def test_finite_retry_uses_shared_transport_and_closes_http_error(self):
        self.seed(versions=2)
        error = fx.http_error(503)
        self.outcomes = [error, fx.Response(entry(), "application/atom+xml"),
                         fx.Response(entry("v2"), "application/atom+xml")]
        result = self.fetch(max_attempts=2)
        self.assertEqual(result["status"], "complete")
        self.assertEqual(result["records"][0]["attempts"], 2)
        self.assertEqual(len(self.requests), 3)
        self.assertEqual(self.starts, [0, 3, 6])
        self.assertTrue(error.closed)

    def test_atomic_metadata_failure_keeps_all_original_checkpoint_bytes(self):
        self.seed(versions=3)
        before = self.snapshot()
        self.queue_history()
        from src.m1.storage import corpus as storage
        with patch.object(storage.os, 'replace', side_effect=OSError('fixture write failure')):
            with self.assertRaises(OSError):
                self.fetch()
        self.assertEqual(self.snapshot(), before)

    def test_history_for_v1_only_and_cached_reads(self):
        self.seed(versions=1)
        self.assertEqual(self.fetch()['status'], 'complete')
        self.assertEqual(self.store().read_metadata(*PAIR)['revised_dates'], [])
        before = self.snapshot()
        self.assertEqual(self.fetch()['action'], 'cached')
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(len(self.requests), 0)



class EnrichmentTests(unittest.TestCase):
    # Reuse fixtures without inheriting/re-running other test classes.
    setUp = _Fixtures.setUp
    sleep = _Fixtures.sleep
    open_response = _Fixtures.open_response
    store = _Fixtures.store
    manifest = _Fixtures.manifest
    paper_path = _Fixtures.paper_path
    snapshot = _Fixtures.snapshot
    seed = _Fixtures.seed
    close_remaining = _Fixtures.close_remaining

    def cache_metadata(self):
        """Ghi sẵn metadata S2 vào checkpoint (trạng thái corpus cũ) mà không gọi mạng."""
        from test_semantic_scholar import paper as s2_paper
        store = self.store()
        found = dict(arxiv_id=PAIR[1], status="found", http_status=200, attempts=1,
                     paper=s2_paper(PAIR[1]), error=None)
        store.save_metadata(*PAIR, s2_integration.metadata_snapshot(store.read_metadata(*PAIR), found))

    def test_history_completes_metadata_without_requerying_or_retimestamping_s2(self):
        self.seed(versions=3, completed=True)
        self.cache_metadata()
        before = copy.deepcopy(self.store().read_metadata(*PAIR)['provenance']['semantic_scholar'])
        self.outcomes = [fx.Response(entry(f'v{i}'), 'application/atom+xml') for i in range(1, 4)]
        history.enrich_version_history(self.store(), *PAIR, timeout=15)
        metadata = self.store().read_metadata(*PAIR)
        self.assertEqual(metadata['status'], 'complete')
        self.assertEqual(metadata['missing_fields'], [])
        self.assertEqual(metadata['provenance']['semantic_scholar'], before)
        self.assertEqual(self.manifest()['status'], 'partial')
        self.assertEqual(self.manifest()['versions']['v2']['status'], 'pending')

    def test_complete_v1_reused_without_forcing_history_refresh(self):
        self.seed(versions=1, completed=True)
        self.cache_metadata()
        self.assertEqual(self.store().read_metadata(*PAIR)['status'], 'complete')
        before = self.snapshot()
        result = history.enrich_version_history(self.store(), *PAIR, timeout=15)
        self.assertEqual(result['action'], 'cached')
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(len(self.requests), 0)

    def test_history_completes_dates_and_resume_sends_no_requests(self):
        self.outcomes = [fx.xml_response(PAIR[1], 3)] + [fx.Response(fx.TEX) for _ in range(3)]
        options = dict(max_ids=1, log_root=self.root.parent / 'logs', versions=None,
                       timeout=15, max_attempts=1, revision_history=False)
        batch.run_batch([PAIR], self.root, batch_id='arxiv-stages', **options)
        self.assertEqual(self.manifest()['references_status'], 'not_attempted')
        self.outcomes = [fx.Response(entry(f'v{i}'), 'application/atom+xml') for i in range(1, 4)]
        history.enrich_version_history(self.store(), *PAIR, timeout=15)
        self.assertEqual(len(history.paper_row(self.store(), *PAIR)['revised_dates']), 2)
        count = len(self.requests)
        resumed = batch.run_batch([PAIR], self.root, batch_id='arxiv-stages', resume=True, **options)
        self.assertEqual(len(self.requests), count)
        result = resumed['papers'][0]['result']
        self.assertEqual(set(result['skipped']), {'v1', 'v2', 'v3'})
        self.assertNotIn('s2_metadata', result)


# unittest discovers imported TestCase classes too; fixtures are not new tests.
del _Fixtures


if __name__ == '__main__':
    unittest.main()
