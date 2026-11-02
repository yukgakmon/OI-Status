import tempfile
import unittest
from pathlib import Path

from oi_status_pc.codex_drafts import process_pending
from oi_status_pc.core import Library


class AutoDraftTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        root = Path(self.temp.name)
        self.source = root / 'source'
        self.source.mkdir()
        self.lib = Library(root / 'vault')
        self.lib.add_source(self.source, consent=True)
        for index in range(4):
            (self.source / f'{index}.md').write_text(f'내용 {index}', encoding='utf-8')
        self.lib.capture('manual')

    def tearDown(self):
        self.lib.db.close()
        self.temp.cleanup()

    def test_processes_all_waiting_records_once_in_batches(self):
        batches = []

        def fake_generate(lib, ids):
            batches.append(ids)
            lib.db.executemany("UPDATE pc_pending SET state='ready' WHERE record_id=?", [(rid,) for rid in ids])
            lib.db.commit()

        self.assertEqual(process_pending(self.lib, 3, fake_generate), '4개 초안 처리 완료')
        self.assertEqual([len(batch) for batch in batches], [3, 1])
        self.assertEqual(process_pending(self.lib, 3, fake_generate), '새로 처리할 기록이 없습니다.')
        self.assertEqual(len(batches), 2)

    def test_failed_batch_stops_and_can_be_retried_manually(self):
        def fail(lib, ids):
            raise RuntimeError('모델에 접근할 수 없음')

        self.assertIn('3개 처리 실패', process_pending(self.lib, 3, fail))
        states = dict(self.lib.db.execute('SELECT state,count(*) FROM pc_pending GROUP BY state'))
        self.assertEqual(states, {'baseline': 1, 'failed': 3})
        failed_id = self.lib.db.execute("SELECT record_id FROM pc_pending WHERE state='failed' LIMIT 1").fetchone()[0]
        self.assertEqual(self.lib.db.execute('SELECT error FROM pc_pending WHERE record_id=?', (failed_id,)).fetchone()[0], '모델에 접근할 수 없음')

        retried = []
        def succeed(lib, ids):
            retried.extend(ids)
            lib.db.executemany("UPDATE pc_pending SET state='ready',error=NULL WHERE record_id=?", [(rid,) for rid in ids])
            lib.db.commit()

        self.assertEqual(process_pending(self.lib, 3, succeed, retry_failed=True), '4개 초안 처리 완료')
        self.assertIn(failed_id, retried)
        self.assertEqual(self.lib.db.execute("SELECT count(*) FROM pc_pending WHERE state='ready'").fetchone()[0], 4)
