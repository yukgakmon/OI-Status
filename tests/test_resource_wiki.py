# SPDX-License-Identifier: GPL-3.0-only
from pathlib import Path
import tempfile
import unittest
from oi_status_pc.core import Library
from oi_status_pc.project_management import ProjectManagement
from oi_status_pc.resource_wiki import ResourceWiki
from oi_status_pc.work_records import WorkRecords


class ResourceWikiTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(prefix='oi_resource_')
        self.root=Path(self.tmp.name)
        self.lib=Library(self.root/'library')
        with self.lib.db:
            self.lib.db.execute("INSERT INTO pc_setting VALUES ('managed_workspace_root',?)",(str(self.root/'workspace'),))
        self.pm=ProjectManagement(self.lib)
        self.project=self.pm.create_project('A','Learn SQLite')
        self.other=self.pm.create_project('B','Build a demo')
        self.wiki=ResourceWiki(self.lib)

    def tearDown(self):
        self.lib.db.close()
        self.tmp.cleanup()

    def capture(self):
        result,errors=self.lib.capture('manual')
        self.assertFalse(errors,errors)
        return result

    def file(self,project,name,content):
        path=self.pm.project_folder(project)/name
        path.write_bytes(content)
        self.capture()
        rid=self.lib.db.execute('SELECT record_id FROM pc_snapshot WHERE path=?',(str(path),)).fetchone()[0]
        return path,rid

    def test_topic_multi_parent_without_duplicates(self):
        p=self.wiki.topic('Programming')
        q=self.wiki.topic('Database')
        r=self.wiki.topic('SQLite',parents=(p,q))
        self.assertEqual(r,self.wiki.topic('  SQLITE  ',parents=(p,)))
        self.assertEqual(2,self.lib.db.execute("SELECT COUNT(*) FROM pc_para_edge WHERE child_id=? AND relation='resource_parent'",(r,)).fetchone()[0])

    def test_evidence_from_independent_projects_and_replay(self):
        _,a=self.file(self.project,'note.md',b'one')
        _,b=self.file(self.other,'note.md',b'two')
        r=self.wiki.topic('SQLite')
        eid=self.wiki.contribute(r,'transaction','learning','Atomic commit',record_id=a)
        self.assertEqual(eid,self.wiki.contribute(r,'transaction','learning','Atomic commit',record_id=b))
        self.wiki.contribute(r,'transaction','learning','Atomic commit',record_id=b)
        self.assertEqual({self.project,self.other},{e['project_id'] for e in self.wiki.evidence(eid)})
        self.assertEqual(2,len(self.wiki.log(r)))
        self.assertEqual(1,len(self.wiki.entries(r)))
        self.assertEqual(2,self.lib.db.execute("SELECT COUNT(*) FROM pc_para_edge WHERE child_id=? AND relation='resource_reference'",(r,)).fetchone()[0])
        self.assertFalse(self.lib.db.execute('PRAGMA foreign_key_check').fetchall())

    def test_human_learning_revision_and_ai_conflict(self):
        work=WorkRecords(self.lib)
        r=self.wiki.topic('Design')
        a=work.manual_context(self.project,'learning','First interpretation')
        b=work.manual_context(self.project,'learning','Revised interpretation')
        c1=work.contexts(a)[0]['id']
        c2=work.contexts(b)[0]['id']
        e=self.wiki.from_context(r,c1,'finding')
        self.assertEqual(e,self.wiki.from_context(r,c2,'finding',replace=True))
        self.assertEqual(e,self.wiki.from_context(r,c1,'finding'))
        self.assertEqual(2,self.wiki.entries(r)[0]['revision'])
        self.assertEqual('First interpretation',self.wiki.log(r)[1]['old_body'])
        _,rid=self.file(self.other,'finding.md',b'alternative')
        other=self.wiki.contribute(r,'finding','learning','AI alternative',record_id=rid,author='ai_suggestion',replace=True)
        self.assertNotEqual(e,other)
        self.assertEqual('Revised interpretation',next(v['body'] for v in self.wiki.entries(r) if v['id']==e))

    def test_render_does_not_collect_generated_or_overwrite_manual(self):
        _,rid=self.file(self.project,'note.md',b'original')
        r=self.wiki.topic('SQLite')
        self.wiki.contribute(r,'reference','reference','Useful notes',record_id=rid)
        wiki,log=self.wiki.render(r)
        self.assertTrue(wiki.is_file() and log.is_file())
        self.assertIn('Useful notes',wiki.read_text(encoding='utf-8'))
        self.assertIn('0',self.capture())
        self.assertIsNone(self.lib.db.execute('SELECT record_id FROM pc_snapshot WHERE path=?',(str(wiki),)).fetchone())
        wiki.write_text('My own edited wiki',encoding='utf-8')
        newer,_=self.wiki.render(r)
        self.assertNotEqual(newer,wiki)
        self.assertEqual('My own edited wiki',wiki.read_text(encoding='utf-8'))
        self.capture()
        self.assertIsNotNone(self.lib.db.execute('SELECT record_id FROM pc_snapshot WHERE path=?',(str(wiki),)).fetchone())

    def test_asset_and_project_copy_are_original_versions(self):
        path,rid=self.file(self.project,'note.md',b'original\r\n')
        path.write_bytes(b'new bytes')
        self.capture()
        r=self.wiki.topic('SQLite')
        self.wiki.contribute(r,'file','asset','Reusable file',record_id=rid)
        asset=self.wiki.materialize_asset(r,rid)
        copy=self.wiki.copy_to_project(r,self.other,rid)
        self.assertEqual(b'original\r\n',asset.read_bytes())
        self.assertEqual(asset.read_bytes(),copy.read_bytes())
        self.assertEqual(asset,self.wiki.materialize_asset(r,rid))
        copy.write_bytes(b'edited independently')
        self.capture()
        self.assertEqual(copy,self.wiki.copy_to_project(r,self.other,rid))
        self.assertEqual(b'edited independently',copy.read_bytes())
        derived=self.lib.db.execute('SELECT record_id FROM pc_snapshot WHERE path=?',(str(copy),)).fetchone()[0]
        self.assertTrue(self.lib.db.execute("SELECT 1 FROM record_relation WHERE from_record_id=? AND to_record_id=? AND relation_type='derived_from'",(derived,rid)).fetchone())
        self.assertFalse(self.lib.db.execute('SELECT 1 FROM pc_snapshot WHERE path=?',(str(asset),)).fetchone())
        self.assertEqual(b'new bytes',path.read_bytes())
        self.assertEqual(b'original\r\n',asset.read_bytes())

    def test_ai_selective_proposals_require_actual_reads(self):
        _,rid=self.file(self.project,'note.md',b'atomic commit')
        base=dict(record_id=rid,topic='SQLite',entry_key='transactions',kind='learning',body='Atomic commit',basis='content')
        targets=[dict(id=rid,ai_input_action='content_on_demand',relative_path='note.md')]
        result=self.wiki.apply_proposals([base],targets,[])
        self.assertEqual(1,result['rejected'])
        self.assertEqual([],self.wiki.find('SQLite'))
        result=self.wiki.apply_proposals([base,dict(base,record_id='fake'),dict(base,entry_key='file',kind='reference',basis='metadata')],targets,[('get_file_change',rid)])
        self.assertEqual(2,result['accepted'])
        self.assertEqual(1,result['rejected'])
        r=self.wiki.find('SQLite')[0]['id']
        self.assertEqual(2,len(self.wiki.entries(r)))
        self.assertTrue(all(e['author']=='ai_suggestion' for e in self.wiki.entries(r)))

if __name__=='__main__': unittest.main()
