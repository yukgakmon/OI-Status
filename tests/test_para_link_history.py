# SPDX-License-Identifier: GPL-3.0-only
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from oi_status_pc.core import Library


class ParaLinkHistoryTest(unittest.TestCase):
    def test_upgrade_backfills_single_baseline_and_logs_real_changes_once(self):
        schema = Path(__file__).resolve().parents[1] / 'schema'
        with tempfile.TemporaryDirectory() as temp:
            home = Path(temp)
            with closing(sqlite3.connect(home / 'library.sqlite3')) as old:
                for path in sorted(schema.glob('*.sql')):
                    if path.name.startswith('0009'):
                        break
                    old.executescript(path.read_text(encoding='utf-8'))
                old.executescript("""
                    INSERT INTO para_space(id,kind,name,created_by) VALUES
                        ('p1','Project','One','user'), ('p2','Project','Two','user');
                    INSERT INTO record(id,title,created_by,created_at,updated_at) VALUES
                        ('r1','Old','user','2026-01-01','2026-01-01'),
                        ('r2','Newer','user','2026-06-01','2026-06-01');
                    INSERT INTO para_link(id,record_id,para_space_id,state,created_by) VALUES
                        ('l1','r1','p1','proposed','ai'), ('l2','r2','p1','confirmed','user');
                """)
            with closing(Library(home).db) as db:
                occurred_at, complete = db.execute(
                    'SELECT occurred_at,first_sort_complete FROM pc_para_history_baseline').fetchone()
                self.assertEqual(complete, 1)
                self.assertRegex(occurred_at, r'^\d{4}-\d\d-\d\dT.*Z$')
                self.assertEqual([tuple(row) for row in db.execute("""
                    SELECT occurred_at,kind,state FROM pc_para_link_event ORDER BY link_id
                """)], [(occurred_at,'baseline','proposed'), (occurred_at,'baseline','confirmed')])
                with db:
                    db.execute("UPDATE para_link SET state='confirmed' WHERE id='l1'")
                    db.execute("UPDATE para_link SET state='confirmed',reason='new reason' WHERE id='l1'")
                    db.execute("UPDATE para_link SET state='rejected' WHERE id='l1'")
                    db.execute("""INSERT INTO para_link(id,record_id,para_space_id,state,created_by)
                        VALUES ('l3','r1','p2','confirmed','user')""")
                    db.execute("DELETE FROM para_link WHERE id='l3'")
                with self.assertRaises(RuntimeError), db:
                    db.execute("DELETE FROM para_link WHERE id='l2'")
                    raise RuntimeError('rollback')

            with closing(Library(home).db) as db:
                events = [tuple(row) for row in db.execute("""
                    SELECT link_id,kind,state FROM pc_para_link_event ORDER BY occurred_at,id
                """)]
                self.assertCountEqual(events[:2], [('l1','baseline','proposed'), ('l2','baseline','confirmed')])
                self.assertEqual(events[2:], [
                    ('l1','state_changed','confirmed'), ('l1','state_changed','rejected'),
                    ('l3','added','confirmed'), ('l3','removed','confirmed'),
                ])
