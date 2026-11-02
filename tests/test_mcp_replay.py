import sys, tempfile, unittest
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'tools'),str(ROOT/'src')]
from run_mcp_replay import apply
from oi_status_pc.core import Library
class ProposalTests(unittest.TestCase):
    def test_invalid_batch_is_atomic_and_retry_is_idempotent(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);source=root/'input';source.mkdir()
            (source/'one.txt').write_text('test evidence')
            lib=Library(root/'vault');lib.add_source(source,True);lib.capture()
            rid=lib.search()[0]['id'];pid=lib.project('Test','Test result')
            proposal=dict(record_id=rid,title='Draft',body='Evidence',project_id=pid,reason='Relevant',question='',decision='grounded')
            for bad in [[dict(proposal,decision='ask_user',question='Why?')],[dict(proposal,decision='ask_user',project_id='',reason='')],[proposal,proposal],[dict(proposal,project_id='missing')],[dict(proposal,record_id='missing')]]:
                with self.assertRaises(ValueError):apply(lib,bad,[rid])
                self.assertEqual(lib.db.execute('SELECT count(*) FROM para_link').fetchone()[0],0)
            proposal.update(decision='ask_user',question='Why?',project_id='',reason='')
            apply(lib,[proposal],[rid]);apply(lib,[proposal],[rid])
            self.assertEqual(lib.db.execute('SELECT count(*) FROM context_question').fetchone()[0],1)
            self.assertEqual(lib.db.execute('SELECT state FROM record').fetchone()[0],'draft')
            self.assertEqual(lib.db.execute('SELECT count(*) FROM para_link').fetchone()[0],0)
            self.assertEqual(lib.db.execute('SELECT state FROM pc_pending').fetchone()[0],'awaiting_context')
            lib.db.close()
if __name__=='__main__':unittest.main()