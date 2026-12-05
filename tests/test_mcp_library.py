# SPDX-License-Identifier: GPL-3.0-only
import base64
import io
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from zipfile import ZipFile

import pypdfium2 as pdfium
from PIL import Image as PILImage
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from oi_status_pc.core import Library
from oi_status_pc.mcp_server import CapturedLibrary
from oi_status_pc import codex_drafts
from oi_status_pc.managed_workspace import ManagedWorkspace


class McpLibraryTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.source = self.root / 'input'
        self.source.mkdir()
        self.home = self.root / 'private'
        document = pdfium.PdfDocument.new()
        page = document.new_page(300, 200)
        page.close()
        document.save(self.source / 'sample.pdf')
        document.close()
        self.library = Library(self.home)
        self.library.add_source(self.source, consent=True)
        self.library.capture()
        self.reader = CapturedLibrary(self.home)
        self.rid = self.reader.records()[0]['id']

    def tearDown(self):
        self.library.db.close()
        self.temp.cleanup()

    def test_reads_captured_bytes_and_honors_revocation(self):
        original = self.reader.pdf_page(self.rid)
        (self.source / 'sample.pdf').write_bytes(b'unsaved next version')
        self.assertEqual(original, self.reader.pdf_page(self.rid))
        self.assertTrue(original.startswith(b'\x89PNG'))
        with self.assertRaises(ValueError):
            self.reader.pdf_page(self.rid, 2)
        with self.assertRaises(ValueError):
            self.reader.data('../../outside')
        self.library.db.execute('UPDATE source_root SET enabled=0')
        self.library.db.commit()
        with self.assertRaises(PermissionError):
            self.reader.pdf_page(self.rid)

    def test_image_reads_committed_version(self):
        image_path = self.source / 'diagram.png'
        PILImage.new('RGB', (80, 60), 'red').save(image_path)
        self.library.capture()
        row = self.library.db.execute("SELECT record_id FROM pc_pending WHERE state='pending' ORDER BY rowid DESC LIMIT 1").fetchone()
        image_id = row[0]
        PILImage.new('RGB', (80, 60), 'green').save(image_path)
        with PILImage.open(io.BytesIO(self.reader.image(image_id))) as captured:
            self.assertEqual(captured.getpixel((20, 20)), (255, 0, 0))

    async def test_stdio_image_protocol(self):
        image_path = self.source / 'diagram.png'
        PILImage.new('RGB', (80, 60), 'blue').save(image_path)
        self.library.capture()
        image_id = self.library.db.execute("SELECT record_id FROM pc_pending WHERE state='pending' ORDER BY rowid DESC LIMIT 1").fetchone()[0]
        params = StdioServerParameters(command=sys.executable,
            args=['-m', 'oi_status_pc.mcp_server', '--library', str(self.home)],
            env={**os.environ, 'PYTHONPATH': str(Path(__file__).resolve().parents[1] / 'src')})
        async with stdio_client(params) as (read, write):
            async with ClientSession(read, write) as session:
                await session.initialize()
                tools = await session.list_tools()
                self.assertIn('get_pdf_page', [t.name for t in tools.tools])
                result = await session.call_tool('get_pdf_page', {'record_id': self.rid, 'page': 1})
                self.assertFalse(result.isError)
                image = next(c for c in result.content if c.type == 'image')
                self.assertEqual(image.mimeType, 'image/png')
                self.assertTrue(base64.b64decode(image.data).startswith(b'\x89PNG'))
                visual = await session.call_tool('get_image', {'record_id': image_id})
                self.assertFalse(visual.isError)
                self.assertTrue(any(c.type == 'image' for c in visual.content))
                error = await session.call_tool('get_pdf_page', {'record_id': 'unknown'})
                self.assertTrue(error.isError)

    async def test_first_sort_evidence_limit_is_enforced_by_mcp(self):
        (self.source / 'note.md').write_text('synthetic note', encoding='utf-8')
        self.library.capture()
        note = self.library.db.execute("SELECT record_id FROM pc_pending WHERE state='pending'").fetchone()[0]
        params = StdioServerParameters(
            command=sys.executable,
            args=['-m', 'oi_status_pc.mcp_server', '--library', str(self.home),
                  '--evidence-budget', '1', '--record-id', self.rid, '--record-id', note,
                  '--content-record-id', self.rid, '--content-record-id', note],
            env={**os.environ, 'PYTHONPATH': str(Path(__file__).resolve().parents[1] / 'src')})
        async with stdio_client(params) as (read, write):
            async with ClientSession(read, write) as session:
                await session.initialize()
                info = await session.call_tool('get_pdf_info', {'record_id': self.rid})
                page = await session.call_tool('get_pdf_page', {'record_id': self.rid})
                extra = await session.call_tool('get_file_change', {'record_id': note})
                repeated = await session.call_tool('get_pdf_page', {'record_id': self.rid})
                self.assertFalse(info.isError or page.isError)
                self.assertTrue(extra.isError and repeated.isError)

    async def test_weighted_budget_allows_four_different_text_reads_but_charges_images_more(self):
        for i in range(5):
            (self.source / f'note{i}.md').write_text(str(i), encoding='utf-8')
        self.library.capture()
        notes = [row[0] for row in self.library.db.execute(
            "SELECT record_id FROM pc_pending WHERE state='pending' ORDER BY rowid")]
        trace = self.root / 'trace.jsonl'
        args = ['-m', 'oi_status_pc.mcp_server', '--library', str(self.home), '--read-credits', '7',
                '--trace-file', str(trace)]
        for rid in [*notes, self.rid]:
            args.extend(['--record-id', rid, '--content-record-id', rid])
        params = StdioServerParameters(command=sys.executable, args=args,
            env={**os.environ, 'PYTHONPATH': str(Path(__file__).resolve().parents[1] / 'src')})
        async with stdio_client(params) as (read, write):
            async with ClientSession(read, write) as session:
                await session.initialize()
                for rid in notes[:4]:
                    self.assertFalse((await session.call_tool('get_file_change', {'record_id': rid})).isError)
                duplicate = await session.call_tool('get_file_change', {'record_id': notes[0]})
                self.assertTrue(duplicate.isError)
                self.assertFalse((await session.call_tool('get_pdf_page', {'record_id': self.rid})).isError)
                self.assertTrue((await session.call_tool('get_file_change', {'record_id': notes[4]})).isError)
        from oi_status_pc.first_sort import evidence_diagnostics

        failures = []
        counters = evidence_diagnostics(self.root / 'no-host-events.jsonl', trace,
                                        failures=failures, known_ids=set(notes))
        self.assertEqual(counters['server_denied'], 2)
        self.assertEqual(failures, [
            dict(stage='server_denied', tool='get_file_change', record_id=notes[0], reason='duplicate_read'),
            dict(stage='server_denied', tool='get_file_change', record_id=notes[4], reason='budget_exhausted'),
        ])
        self.assertNotIn('note0.md', trace.read_text(encoding='utf-8'))

    async def test_captured_build_keeps_placement_and_enforces_mcp_input_policy(self):
        build = self.source / 'App' / 'build'
        build.mkdir(parents=True)
        (build.parent / 'game.vcxproj').write_text('<Project />', encoding='utf-8')
        (build / 'game.obj').write_bytes(b'intermediate')
        (build / 'game.tlog').write_text('trace', encoding='utf-8')
        (build / '.env').write_text('TOKEN=synthetic-private-value', encoding='utf-8')
        (build / 'release.md').write_text('release evidence', encoding='utf-8')
        with ZipFile(build / 'game-v1.zip', 'w') as archive:
            archive.writestr('README.txt', 'artifact')
        self.library.capture()
        ids = {Path(row['path']).name: row['record_id'] for row in self.library.db.execute(
            'SELECT path,record_id FROM pc_snapshot')}
        batches = []

        def capture_request(lib, batch, policy):
            batches.append(codex_drafts.prepare_targets(lib, batch, policy))

        with patch.object(codex_drafts, 'generate', side_effect=capture_request), patch(
            'oi_status_pc.project_suggestions.suggest_links'), patch(
            'oi_status_pc.project_suggestions.suggest', return_value=None
        ):
            codex_drafts.process_pending(self.library, generate_fn=codex_drafts.generate)
        targets, summaries = next((targets, summaries) for targets, summaries in batches
                                  if any(item['id'] == ids['game-v1.zip'] for item in targets))
        self.assertEqual({item['file']: item['ai_input_action'] for item in targets},
                         {'game-v1.zip': 'metadata_only', 'release.md': 'content_on_demand'})
        self.assertEqual(summaries, [{'folder': 'App/build', 'file_count': 2}])
        self.assertEqual({row['record_id'] for row in ManagedWorkspace(self.library).candidates()},
                         set(ids.values()))
        self.assertEqual(self.library.db.execute(
            "SELECT COUNT(*) FROM pc_pending WHERE state='policy_skipped'").fetchone()[0], 3)
        params = StdioServerParameters(command=sys.executable,
            args=['-m', 'oi_status_pc.mcp_server', '--library', str(self.home)],
            env={**os.environ, 'PYTHONPATH': str(Path(__file__).resolve().parents[1] / 'src')})
        async with stdio_client(params) as (read, write):
            async with ClientSession(read, write) as session:
                await session.initialize()
                for filename in ('.env', 'game.obj', 'game-v1.zip'):
                    with self.subTest(filename=filename):
                        result = await session.call_tool('get_file_change', {'record_id': ids[filename]})
                        self.assertTrue(result.isError)
                result = await session.call_tool('get_file_change', {'record_id': ids['release.md']})
                self.assertFalse(result.isError)
                result = await session.call_tool('search_context', {'query': 'game-v1.zip'})
                self.assertFalse(result.isError)
                payload = result.structuredContent or json.loads(result.content[0].text)
                item = payload['records'][0]
                self.assertEqual(item['ai_input_action'], 'metadata_only')
                self.assertNotIn('body', item)
                result = await session.call_tool('search_context', {'query': '.env'})
                payload = result.structuredContent or json.loads(result.content[0].text)
                self.assertEqual(payload['total'], 0)
