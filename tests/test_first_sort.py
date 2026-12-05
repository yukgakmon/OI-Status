# SPDX-License-Identifier: GPL-3.0-only
import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from oi_status_pc import first_sort
from oi_status_pc.codex_cli import CodexCommand
from oi_status_pc.codex_drafts import process_pending
from oi_status_pc.core import Library
from oi_status_pc.managed_workspace import ManagedWorkspace


def proposal(name, folders=(), files=(), except_ids=()):
    return dict(space_id='', kind='Project', name=name, topic='준비 자료',
                reason='파일명과 폴더 구조에서 동일 작업 확인',
                folder_ids=list(folders), file_ids=list(files), except_ids=list(except_ids))


class FirstSortTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.source = self.root / 'source'
        self.source.mkdir()
        self.lib = Library(self.root / 'library')
        self.lib.add_source(self.source, consent=True)
        self.addCleanup(self.temp.cleanup)
        self.addCleanup(self.lib.db.close)

    def write(self, relative, content='synthetic'):
        path = self.source / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding='utf-8')

    def test_first_run_splits_mixed_folder_and_links_unread_cache_with_project(self):
        for path in ('Game/ProjectSettings/ProjectVersion.txt', 'Game/Assets/setup.md',
                     'Game/Library/cache.bin', 'Downloads/db-erd.md', 'Downloads/toeic.md',
                     'Downloads/final.pdf', 'Downloads/.env', 'Desktop/db-report.md'):
            self.write(path)
        self.lib.capture()

        def fake_request(lib, batch, data):
            self.assertEqual(data['generated_folder_summaries'], [{'folder': 'Game/Library', 'file_count': 1}])
            serialized = json.dumps(data)
            self.assertNotIn('cache.bin', serialized)
            self.assertNotIn('.env', serialized)
            eligible = {entry.file: entry.id for entry in batch.entries}
            game = [folder['id'] for folder in data['folders'] if folder['relative_folder'].startswith('Game/')]
            return {'groups': [
                proposal('Game', folders=game),
                proposal('DB 과제', files=[eligible['db-erd.md'], eligible['db-report.md']]),
                proposal('TOEIC', files=[eligible['toeic.md']]),
            ]}

        real_process = first_sort.process
        requests = []

        def intercepted_request(*args):
            requests.append(True)
            return fake_request(*args)

        def process(lib, records, progress=None):
            return real_process(lib, records, progress=progress, request_fn=intercepted_request)

        with patch.object(first_sort, 'process', side_effect=process), patch(
                'oi_status_pc.codex_drafts.generate', side_effect=AssertionError('File drafts ran')):
            result = process_pending(self.lib)
        self.assertIn('첫 PARA 연결 6개 제안', result)
        self.assertEqual(len(requests), 1)
        links = dict(self.lib.db.execute("""
            SELECT r.title,p.name FROM para_link l JOIN para_space p ON p.id=l.para_space_id
            JOIN record r ON r.id=l.record_id WHERE l.state='proposed'
        """))
        self.assertEqual(links['cache.bin'], 'Game')
        self.assertEqual(links['db-erd.md'], links['db-report.md'])
        self.assertNotIn('final.pdf', links)
        self.assertNotIn('.env', links)
        self.assertEqual(len(ManagedWorkspace(self.lib).candidates()), 8)
        self.assertEqual(first_sort.waiting(self.lib.db).fetchall(), [])

    def test_invalid_later_batch_leaves_it_waiting_without_repeating_completed_work(self):
        self.write('A/first.md')
        self.write('B/second.md')
        self.lib.capture()
        attempted = []

        def fail_second(lib, batch, data):
            attempted.append(batch.entries[0].file)
            if len(attempted) == 2:
                return {'groups': [proposal('Invalid', files=['outside-the-batch'])]}
            return {'groups': [proposal('A', folders=[data['folders'][0]['id']])]}

        with patch.object(first_sort, 'MAX_RECORDS', 1):
            _message, complete = first_sort.process(
                self.lib, first_sort.waiting(self.lib.db).fetchall(), request_fn=fail_second)
        self.assertFalse(complete)
        self.assertEqual(len(first_sort.waiting(self.lib.db).fetchall()), 1)
        self.assertEqual(self.lib.db.execute('SELECT COUNT(*) FROM para_link').fetchone()[0], 1)
        initial_at, completed = self.lib.db.execute(
            'SELECT occurred_at,first_sort_complete FROM pc_para_history_baseline').fetchone()
        self.assertEqual(completed, 0)

        def retry(lib, batch, data):
            self.assertEqual(batch.entries[0].file, 'second.md')
            return {'groups': [proposal('B', folders=[data['folders'][0]['id']])]}

        _message, complete = first_sort.process(
            self.lib, first_sort.waiting(self.lib.db).fetchall(), request_fn=retry)
        self.assertTrue(complete)
        self.assertEqual(first_sort.waiting(self.lib.db).fetchall(), [])
        events = [tuple(row) for row in self.lib.db.execute(
            'SELECT occurred_at,kind FROM pc_para_link_event ORDER BY id')]
        self.assertEqual(events, [(initial_at, 'baseline'), (initial_at, 'baseline')])
        self.assertEqual(self.lib.db.execute(
            'SELECT first_sort_complete FROM pc_para_history_baseline').fetchone()[0], 1)

        later = self.root / 'later-source'
        later.mkdir()
        (later / 'later.md').write_text('New source after onboarding', encoding='utf-8')
        self.lib.add_source(later, consent=True)
        self.lib.capture()
        pending = first_sort.waiting(self.lib.db).fetchall()
        self.assertEqual(len(pending), 1)
        _message, complete = first_sort.process(self.lib, pending, request_fn=lambda lib,batch,data:
            {'groups': [proposal('Later project', folders=[data['folders'][0]['id']])]})
        self.assertTrue(complete)
        self.assertEqual(self.lib.db.execute(
            'SELECT kind FROM pc_para_link_event ORDER BY id DESC LIMIT 1').fetchone()[0], 'added')

    def test_conflicting_title_can_be_excluded_and_reassigned_using_verified_content(self):
        from oi_status_pc.mcp_server import CapturedLibrary

        self.write('DB과제/erd.md')
        self.write('DB과제/DB과제_최종.md', 'TOEIC 오답 기록')
        self.lib.capture()
        batches, _ = first_sort.plan(self.lib, first_sort.waiting(self.lib.db).fetchall())
        batch = batches[0]
        data = first_sort.payload(self.lib, batch)
        misleading = next(entry.id for entry in batch.entries if entry.file == 'DB과제_최종.md')
        result = {'groups': [
            dict(proposal('DB 과제', folders=['f1'], except_ids=[misleading]), content_ids=[]),
            dict(proposal('TOEIC', files=[misleading]), content_ids=[misleading]),
        ]}
        with self.assertRaisesRegex(ValueError, 'MCP 조회'):
            first_sort.validate_content_evidence(result, batch, [])
        change = CapturedLibrary(self.lib.home).change(misleading)
        self.assertIn('TOEIC 오답 기록', change['diff'])
        first_sort.validate_content_evidence(result, batch, [('get_file_change', misleading)])
        self.assertEqual(first_sort.apply_proposals(self.lib, batch, data, result), 2)
        names = dict(self.lib.db.execute("""
            SELECT r.title,p.name FROM para_link l JOIN para_space p ON p.id=l.para_space_id
            JOIN record r ON r.id=l.record_id
        """))
        self.assertEqual(names, {'erd.md': 'DB 과제', 'DB과제_최종.md': 'TOEIC'})

    def test_unread_required_file_is_held_without_losing_other_links(self):
        self.write('work/clear.md')
        self.write('work/final.md')
        self.lib.capture()
        batches, _ = first_sort.plan(self.lib, first_sort.waiting(self.lib.db).fetchall())
        batch = batches[0]
        data = first_sort.payload(self.lib, batch)
        unread = next(entry.id for entry in batch.entries if entry.file == 'final.md')
        result = {'groups': [dict(proposal('과제', folders=['f1']), content_ids=[unread])]}
        first_sort.hold_unread_evidence(result, data, {unread})
        first_sort.validate_content_evidence(result, batch, [])
        self.assertEqual(first_sort.apply_proposals(self.lib, batch, data, result), 1)
        self.assertEqual(self.lib.db.execute('SELECT record_id FROM para_link').fetchone()[0],
                         next(entry.id for entry in batch.entries if entry.file == 'clear.md'))
        self.assertEqual(self.lib.db.execute('SELECT state FROM pc_pending WHERE record_id=?',
                                             (unread,)).fetchone()[0], 'initial_review')

    def test_failed_cli_persists_sanitized_diagnostics(self):
        self.write('work/clear.md')
        self.lib.capture()
        batches, _ = first_sort.plan(self.lib, first_sort.waiting(self.lib.db).fetchall())
        batch = batches[0]
        data = first_sort.payload(self.lib, batch)
        log = self.lib.home / 'logs' / 'ai-input-usage.jsonl'

        def failing_cli(command, **kwargs):
            stderr = b'MCP handshake failed at private path'
            return subprocess.CompletedProcess(command, 7, stderr=stderr)

        with patch.object(first_sort, 'resolve_codex', return_value=CodexCommand('codex.exe', {})), patch.object(
                first_sort.subprocess, 'run', side_effect=failing_cli):
            with self.assertRaises(RuntimeError):
                first_sort.request(self.lib, batch, data)
        raw = log.read_text(encoding='utf-8')
        metrics = json.loads(raw)
        self.assertEqual(metrics['outcome'], 'cli_failed')
        self.assertEqual(metrics['exit_code'], 7)
        self.assertEqual(metrics['evidence_diagnostics'], {'host_startup_signal': 1})
        self.assertNotIn('private path', raw)
        self.assertNotIn('clear.md', raw)

        report = self.root / 'timeout.json'
        with patch.object(first_sort, 'resolve_codex', return_value=CodexCommand('codex.exe', {})), patch.object(
                first_sort.subprocess, 'run', side_effect=subprocess.TimeoutExpired('codex', 900)):
            with self.assertRaises(RuntimeError):
                first_sort.request(self.lib, batch, data, report_path=report)
        self.assertEqual(json.loads(report.read_text(encoding='utf-8'))['metrics']['outcome'],
                         'cli_timeout')
