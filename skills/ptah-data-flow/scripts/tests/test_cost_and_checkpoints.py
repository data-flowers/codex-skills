"""Offline release checks for accounting, checkpoint assembly and repair scope."""
from contextlib import redirect_stdout, redirect_stderr
from decimal import Decimal
import io
import json
from pathlib import Path
import sys
from types import SimpleNamespace
from unittest.mock import patch

from test_ptah import OfflineTest, DESCRIPTION, descriptions, common
from attachment_media import sha256
import attachment_prepare
import attachment_sync as sync
import optimize_airtable_attachments as attachments
from gemini_cost import estimate
from ptah_cost_report import aggregate, read_inputs
from rewrite_accounting import RunLog

MODEL = 'gemini-3.8-flash'
DAY = '2026-12-05'
USAGE = dict(promptTokenCount=100, cachedContentTokenCount=40, candidatesTokenCount=8,
             thoughtsTokenCount=12, totalTokenCount=120)


class CostTests(OfflineTest):
    def test_disjoint_text_components_and_dated_rates(self):
        value, reason = estimate(MODEL, DAY, USAGE)
        counts, cost = value
        self.assertIsNone(reason)
        self.assertEqual(list(counts.values()), [60, 40, 8, 12])
        self.assertEqual(sum(cost.values()), Decimal('.000123'))
        later, _ = estimate(MODEL, '2027-01-01', USAGE)
        self.assertEqual(sum(later[1].values()), sum(cost.values()) * 2)

    def test_unpriced_reasons(self):
        for model, day, usage, reason in [
            (MODEL, DAY, {}, 'missing_usage'), (MODEL, None, USAGE, 'unknown_date'),
            ('other', DAY, USAGE, 'unknown_model'), (MODEL, '2026-08-31', USAGE, 'unknown_rate_period'),
            (MODEL, DAY, {**USAGE, 'serviceTier': 'flex'}, 'unsupported_tier'),
            (MODEL, DAY, {**USAGE, 'cachedContentTokenCount': 120}, 'unreconciled_usage'),
            (MODEL, DAY, {**USAGE, 'totalTokenCount': True}, 'incomplete_usage'),
            (MODEL, DAY, {**USAGE, 'toolUsePromptTokenCount': 1}, 'tool_usage'),
            (MODEL, DAY, {**USAGE, 'promptTokensDetails': [{'modality': 'AUDIO'}]}, 'unsupported_modality')]:
            with self.subTest(reason=reason):
                self.assertEqual(estimate(model, day, usage), (None, reason))

    def test_receipt_replay_and_privacy(self):
        latest = self.root/'usage.json'
        log = RunLog(latest, MODEL, 'p1', 'AI Context')
        for attempt, status in [(1, 'validation-error'), (2, 'accepted')]:
            key = log.start_attempt(attempt)
            log.record(type='api', timestamp=DAY, attempt=attempt, status=status,
                       attempt_id=key, usage=USAGE, prompt='private-prompt', ids=['private-id'])
        log.finish(status='complete', rows=4, accepted=4)
        second = RunLog(latest, MODEL, 'p1', 'AI Context')
        second.record(type='cache', id='private-id')
        second.finish(status='complete', rows=1, accepted=0)
        rolled = aggregate(read_inputs([self.root, log.journal, log.receipt, latest, second.journal]))
        self.assertEqual(rolled['runs'], 2)
        stage, = rolled['stages']
        self.assertEqual((stage['attempts'], stage['retries'], stage['cache_hits']), (2, 1, 1))
        self.assertEqual(Decimal(rolled['known_usd']), Decimal('.000246'))
        self.assertEqual(Decimal(stage['priced_retry_usd']), Decimal('.000123'))
        self.assertNotIn('private-', json.dumps(rolled) + log.receipt.read_text())

    def test_unfinished_submission_and_torn_tail(self):
        log = RunLog(self.root/'latest.json', MODEL, 'p1', 'Description')
        log.start_attempt(1)
        with log.journal.open('a') as handle:
            handle.write('{"run_id":')
        report = aggregate(read_inputs([self.root]))
        self.assertEqual(report['run_statuses'], {'incomplete': 1})
        self.assertIsNone(report['known_usd'])
        self.assertEqual(report['stages'][0]['outcomes'], {'unconfirmed': 1})

    def test_legacy_replay_missing_date_and_credits(self):
        path = self.root/'taxonomy.json'
        path.write_text(json.dumps({'model': MODEL, 'usageEvents': [{'ids': ['secret'], 'usage': USAGE}]}))
        self.assertIsNone(aggregate(read_inputs([path]))['known_usd'])
        receipt = self.root/'exa.json'
        receipt.write_text(json.dumps({'receipt_version': 1, 'status': 'complete', 'run_id': 'external',
            'stages': [{'stage': 'research', 'provider': 'exa', 'operation': 'search', 'attempts': 1,
                        'retries': 0, 'priced_attempts': 1, 'cache_hits': 0, 'unpriced': {},
                        'reported_usd': '.01', 'estimated_usd': '.02', 'units': {'credits': 2}}]}))
        report = aggregate(read_inputs([path, path, receipt], DAY))
        self.assertEqual(Decimal(report['known_usd']), Decimal('.010123'))
        self.assertEqual(report['stages'][0]['units'], {'credits': 2})


class CheckpointTests(OfflineTest):
    def setUp(self):
        super().setUp()
        self.source = self.csv([dict(Id=key, Name='Example', Website='https://example.test') for key in ['001', 'Z', '42', '1', 'a', 'b']])
        self.output = self.root/'out.csv'
        self.cache = self.root/'cache'
        self.args = ['--input-csv', str(self.source), '--output-csv', str(self.output), '--cache-dir',
                     str(self.cache), '--context-columns', 'Website', '--request-delay-seconds', '0']

    def invoke(self, *extra, side_effect=None):
        with patch.object(common, 'require_api_key', return_value='FAKE'), patch.object(
            common, 'call_gemini_json', return_value={'description': DESCRIPTION}, side_effect=side_effect) as api, \
            redirect_stdout(io.StringIO()) as out, redirect_stderr(io.StringIO()):
            descriptions.main(self.args + list(extra))
        return json.loads(out.getvalue()), api.call_count

    def test_preflight_resume_and_interval_boundaries(self):
        plan, calls = self.invoke('--preflight')
        self.assertEqual((plan['planned_requests'], calls, self.output.exists()), (6, 0, False))
        results = iter([{'description': DESCRIPTION}, common.GeminiGenerationError('denied', status=403)])
        with self.assertRaises(common.GeminiGenerationError):
            self.invoke(side_effect=results)
        self.assertEqual(common.load_csv(self.output)[1][0]['Description'], DESCRIPTION)
        report, calls = self.invoke()
        self.assertEqual((report['csv_writes'], calls, report['cache_hits']), (1, 5, 1))
        report, calls = self.invoke('--force', '--flush-every', '2')
        self.assertEqual((report['csv_writes'], calls), (3, 6))

    def test_shards_assemble_in_original_order_and_reject_stale_cache(self):
        for index in range(2):
            self.invoke('--shard-count', '2', '--shard-index', str(index))
            self.assertTrue((self.root/f'out.shard-{index}-of-2.csv').exists())
        self.assertFalse(self.output.exists())
        report, calls = self.invoke('--assemble-from-cache')
        self.assertEqual((calls, report['cache_hits']), (0, 6))
        rows = common.load_csv(self.output)[1]
        self.assertEqual([r['Id'] for r in rows], ['001', 'Z', '42', '1', 'a', 'b'])
        self.assertTrue(all(r['Description'] == DESCRIPTION for r in rows))
        snapshot = self.output.read_bytes()
        with self.assertRaisesRegex(ValueError, 'lack valid cache'):
            self.invoke('--assemble-from-cache', '--context-columns', 'Name', '--link-columns', 'Website')
        self.assertEqual(self.output.read_bytes(), snapshot)

    def test_preflight_pilot_range_includes_rejected_attempt(self):
        rejected = {"description": "", "_usage_metadata": USAGE}
        valid = {"description": DESCRIPTION, "_usage_metadata": USAGE}
        first, _ = self.invoke("--limit", "2", side_effect=iter([rejected, valid, valid]))
        plan, calls = self.invoke("--preflight", "--pilot-receipt", first["receipt_file"])
        self.assertEqual(calls, 0)
        self.assertEqual(plan["forecast"]["sample_groups"], 2)
        amount = Decimal(first["stages"][0]["priced_retry_usd"])
        self.assertEqual(Decimal(plan["forecast"]["low_usd"]), amount * 4)
        self.assertEqual(Decimal(plan["forecast"]["high_usd"]), amount * 8)
        altered, _ = self.invoke("--preflight", "--pilot-receipt", first["receipt_file"], "--context-columns", "Name")
        self.assertIsNone(altered["forecast"])

    def test_roles_in_cache_key_and_identity_targets(self):
        self.invoke('--context-columns', 'Name,Website')
        _, calls = self.invoke('--context-columns', 'Name', '--link-columns', 'Website')
        self.assertEqual(calls, 6)
        for column in ('Id', 'Name'):
            with self.assertRaises(ValueError):
                self.invoke('--target-column', column)


class AttachmentAndGateTests(OfflineTest):
    def test_publication_requires_explicit_controls_for_full_snapshot(self):
        rows = [{**self.full_row(), 'Published': True}, {**self.full_row(), 'id': '2'}]
        for control in ({}, {'Published': ''}, {'Published': None}):
            rows[1].update(control)
            _, report = self.gate(rows, ['--require-gate', 'publication', '--taxonomy', self.taxonomy()])
            self.assertFalse(report['gates']['publicationReady'])
        rows[1]['Published'] = False
        code, _ = self.gate(rows, ['--require-gate', 'publication', '--taxonomy', self.taxonomy()])
        self.assertEqual(code, 0)
        _, report = self.gate([{**self.full_row(), 'taxonomyConfidence': 'high'}], ['--taxonomy', self.taxonomy()])
        self.assertFalse(report['gates']['taxonomyReady'])

    def test_signed_url_failure_is_redacted_in_persisted_manifest(self):
        source = 'https://user:secret@example.test/image?token=CANARY'
        path = self.csv([{'Id': '001', 'Name': 'One', 'Logo': source}])
        manifest = self.root/'manifest.json'
        args = ['optimize', '--input', str(path), '--manifest', str(manifest), '--output-dir', str(self.root), '--magick', 'mock']
        with patch.object(sys, 'argv', args), patch.object(attachment_prepare, 'source_bytes', side_effect=ValueError(source)), \
             patch.object(attachment_prepare.subprocess, 'run', return_value=SimpleNamespace(stdout='Mock')), redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            self.assertEqual(attachments.main(), 1)
        self.assertNotIn('secret', manifest.read_text())
        self.assertNotIn('CANARY', manifest.read_text())
        self.assertEqual(json.loads(manifest.read_text())['errors'][0]['source'], 'https://example.test')

    def test_exact_target_before_fetch_and_full_manifest_preserved(self):
        source = self.csv([{'Id': i, 'Name': 'Same', 'Logo': 'source'} for i in [' 1', '1']])
        manifest = self.root/'manifest.json'
        manifest.write_text('prior')
        args = ['optimize', '--input', str(source), '--manifest', str(manifest), '--output-dir', str(self.root),
                '--magick', 'mock', '--only-id', ' 1']
        fake = dict.fromkeys(('sourceCount', 'processedCount', 'errorCount', 'originalBytes', 'optimizedBytes',
                              'savedBytes', 'compressionPercent', 'reusedCount'), 0)
        with patch.object(sys, 'argv', args), patch.object(attachments, 'prepare', return_value=fake) as prep, redirect_stdout(io.StringIO()):
            self.assertEqual(attachments.main(), 0)
        scoped, rows = prep.call_args.args
        self.assertEqual([row['Id'] for row in rows], [' 1'])
        self.assertNotEqual(scoped.manifest, manifest)
        self.assertEqual(manifest.read_text(), 'prior')

    def test_secret_source_and_duplicate_remote(self):
        url = 'https://user:password@example.test/private?key=secret'
        identity = attachment_prepare.source_identity(url)
        self.assertEqual(identity['source'], 'https://example.test')
        self.assertNotIn('secret', json.dumps(identity))
        self.assertNotEqual(identity, attachment_prepare.source_identity(url + '2'))
        for records in ([{'id': 'A', 'fields': {'Id': '001'}}, {'id': 'B', 'fields': {'Id': '001'}}],
                        [{'id': 'B', 'fields': {'Id': 1}}]):
            with self.assertRaises(ValueError):
                sync.unique_targets(records, {'001', '1'}, 'Id')

    def test_small_thumbnail_failure_preserves_original(self):
        output = self.root/'reviewed.webp'
        output.write_bytes(b'local')
        args = SimpleNamespace(attachment_field='Logo', ignore_field=[], base='app', table='tbl', magick='mock', require_opaque=True)
        old = {'id': 'old'}
        image = {'id': '001', 'optimized': {'filename': output.name, 'path': str(output), 'sha256': sha256(b'local')}}
        candidate = {'id': 'candidate', 'filename': output.name, 'url': 'full',
                     'thumbnails': {key: {'url': key} for key in ('large', 'small')}}
        before = {'id': 'record', 'fields': {'Logo': [old]}}
        appended = {'id': 'record', 'fields': {'Logo': [old, candidate]}}
        with patch.object(sync, 'request_json') as write, patch.object(sync, 'fetch_record', return_value=appended), \
             patch.object(sync, 'request_bytes', return_value=(b'local', 'image/webp')) as read, \
             patch.object(sync, 'identify', side_effect=[{'opaque': True}, {'opaque': False}]):
            with self.assertRaisesRegex(RuntimeError, 'Pending candidate candidate'):
                sync.replace_one(args, 'mock', before, image)
        self.assertEqual([call.args[0] for call in read.call_args_list], ['full', 'large', 'small'])
        self.assertEqual([call.kwargs['method'] for call in write.call_args_list], ['POST'])
