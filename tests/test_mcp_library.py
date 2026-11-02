import base64
import os
import sys
import tempfile
import unittest
from pathlib import Path

import pypdfium2 as pdfium
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from oi_status_pc.core import Library
from oi_status_pc.mcp_server import CapturedLibrary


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

    async def test_stdio_image_protocol(self):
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
                error = await session.call_tool('get_pdf_page', {'record_id': 'unknown'})
                self.assertTrue(error.isError)
