# SPDX-License-Identifier: GPL-3.0-only
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from oi_status_pc.core import Library
from oi_status_pc import first_sort as fs
from oi_status_pc import first_sort_hierarchy as h
from oi_status_pc.managed_workspace import ManagedWorkspace
from oi_status_pc.resource_wiki import ResourceWiki

def candidate(name,goal,scopes,existing=''):
    return dict(name=name,goal=goal,outputs=goal,include=goal,exclude='Different outputs',existing_id=existing,scope_ids=scopes)

def group(name,ids,cid='',child='',goal='',kind='Project',space_id='',content=()):
    return dict(space_id=space_id,kind=kind,name=name,topic='',reason='Goal and output evidence',
        folder_ids=[],file_ids=list(ids),except_ids=[],content_ids=list(content),candidate_id=cid,
        child_name=child,child_goal=goal if child else '',independent_goal=goal if not cid else '')

def clusters(data):
    return {'clusters':[dict(members=[c['id']],keep_id=c['id'],name=c['name'],goal=c['goal'],reason='Different goals') for c in data['candidates']]}

class HierarchySortTest(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(prefix='oi_hierarchy_')
        self.root=Path(self.temp.name); self.source=self.root/'source'; self.source.mkdir()
        self.lib=Library(self.root/'library'); self.lib.add_source(self.source,consent=True)

    def tearDown(self):
        self.lib.db.close(); self.temp.cleanup()

    def write(self,path,body='synthetic'):
        path=self.source/path; path.parent.mkdir(parents=True,exist_ok=True); path.write_text(body,encoding='utf8')

    def capture(self):
        _,errors=self.lib.capture(); self.assertFalse(errors,errors)

    def metadata(self,lib,stage,data,schema,instructions):
        if stage=='first_reconcile':return clusters(data)
        scopes=[r['id'] for r in data['folders']]
        return {'candidates':[candidate('OI','Product development',scopes),
                              candidate('Independent game','Game release',scopes)]}

    def test_global_parent_children_mixed_folder_and_selective_resource(self):
        for path in ('OI-app/repair.md','OI-ui/screen.md','website/site.md','mixed/OI-game.md','mixed/SQLite.md','mixed/ignore.txt','Game/ProjectSettings/ProjectVersion.txt','Game/Assets/game.md','Game/Library/cache.bin','mixed/.env'):
            self.write(path)
        self.capture(); calls=[]
        def request(lib,batch,data):
            calls.append(data)
            self.assertNotIn('cache.bin',json.dumps(data));self.assertNotIn('.env',json.dumps(data))
            candidates={r['name']:r['id'] for r in data['upper_candidates']}
            groups=[];resources=[]
            for e in batch.entries:
                if e.file in ('repair.md','screen.md'):
                    groups.append(group('OI',[e.id],candidates['OI'],'OI Status','Desktop app'))
                elif e.file=='site.md':
                    groups.append(group('OI',[e.id],candidates['OI'],'LandingPage','Web site'))
                elif e.file=='SQLite.md':
                    groups.append(group('OI',[e.id],candidates['OI'],'OI Status','Desktop app'))
                    resources.append(dict(record_id=e.id,topic='SQLite',entry_key='reference',kind='reference',body='unverified',basis='metadata',parent_topics=['Programming','Database']))
                    resources.append(dict(record_id=e.id,topic='Fake',entry_key='fake',kind='learning',body='invented',basis='metadata'))
                elif e.file in ('OI-game.md','ProjectVersion.txt','game.md'):
                    groups.append(group('Independent game',[e.id],candidates['Independent game']))
            # Merge same batch groups for Unity generated-cache inheritance.
            combined={}
            for g in groups:
                k=(g['candidate_id'],g['child_name'])
                if k in combined:combined[k]['file_ids']+=g['file_ids']
                else:combined[k]=g
            return {'groups':list(combined.values()),'resources':resources}
        with patch.object(fs,'MAX_RECORDS',3):
            msg,ok=h.run(self.lib,fs.waiting(self.lib.db).fetchall(),request_fn=request,metadata_fn=self.metadata)
        self.assertTrue(ok,msg); self.assertGreater(len(calls),1)
        self.assertEqual(0,self.lib.db.execute('SELECT count(*) FROM para_link').fetchone()[0])
        run=h.current(self.lib.db); plan=h.review_plan(self.lib.db,run['id'])
        self.assertEqual({'OI','Independent game'},{p['name'] for p in plan['parents']})
        self.assertEqual(1,len(plan['resources']))
        self.assertEqual({'OI Status','LandingPage'},{g['name'] for g in plan['groups'] if g['child']})
        self.assertTrue((self.source/'mixed'/'SQLite.md').exists())
        with self.assertRaisesRegex(ValueError,'구조 검토'):
            ManagedWorkspace(self.lib).plan(self.root/'workspace',[])
        published=h.publish(self.lib,run['id'])
        self.assertGreater(published['linked'],0)
        db=self.lib.db
        rows=db.execute("SELECT c.name,p.name FROM pc_para_edge e JOIN para_space p ON p.id=e.parent_id JOIN para_space c ON c.id=e.child_id WHERE e.relation='project_child'").fetchall()
        self.assertEqual({('OI Status','OI'),('LandingPage','OI')},{tuple(r) for r in rows})
        self.assertEqual(1,db.execute("SELECT count(*) FROM para_space WHERE name='OI Status'").fetchone()[0])
        self.assertEqual('Independent game',db.execute("SELECT p.name FROM para_link l JOIN para_space p ON p.id=l.para_space_id JOIN record r ON r.id=l.record_id WHERE r.title='cache.bin'").fetchone()[0])
        wiki=ResourceWiki(self.lib);topic=wiki.find('SQLite')[0]['id']
        entry=wiki.entries(topic)[0]; self.assertEqual('reference',entry['kind'])
        self.assertIn('본문 미확인',entry['body'])
        self.assertEqual('OI Status',wiki.evidence(entry['id'])[0]['project_name'])
        self.assertEqual({'Programming','Database'},{r[0] for r in db.execute("SELECT p.name FROM pc_para_edge e JOIN para_space p ON p.id=e.parent_id WHERE e.child_id=? AND e.relation='resource_parent'",(topic,))})
        self.assertEqual({'proposed'},{r[0] for r in db.execute('SELECT state FROM para_link')})
        self.assertEqual(1,db.execute('SELECT count(DISTINCT occurred_at) FROM pc_para_link_event').fetchone()[0])
        self.assertFalse(db.execute('PRAGMA foreign_key_check').fetchall())
        self.assertGreaterEqual(len(ManagedWorkspace(self.lib).candidates()),9)

    def test_interruption_resumes_without_repeating_candidate_or_batch(self):
        self.write('a/first.md'); self.write('b/second.md'); self.capture()
        attempts=[];metadata_calls=[]
        def meta(*args):
            metadata_calls.append(args[1]);return self.metadata(*args)
        def request(lib,batch,data):
            attempts.append(batch.entries[0].file)
            if len(attempts)==2:raise RuntimeError('synthetic interruption')
            cid=next(c['id'] for c in data['upper_candidates'] if c['name']=='OI')
            return {'groups':[group('OI',[e.id for e in batch.entries],cid)],'resources':[]}
        with patch.object(fs,'MAX_RECORDS',1):
            msg,ok=h.run(self.lib,fs.waiting(self.lib.db).fetchall(),request_fn=request,metadata_fn=meta)
        self.assertFalse(ok); self.assertEqual(1,len(metadata_calls))
        self.assertEqual(0,self.lib.db.execute('SELECT count(*) FROM para_link').fetchone()[0])
        rid=h.current(self.lib.db)['id']
        self.lib.db.close();self.lib=Library(self.root/'library')
        msg,ok=h.run(self.lib,fs.waiting(self.lib.db).fetchall(),request_fn=request,metadata_fn=meta)
        self.assertTrue(ok,msg)
        self.assertEqual(['first.md','second.md','second.md'],attempts)
        self.assertEqual(['first_candidates'],metadata_calls)
        self.assertEqual(rid,h.current(self.lib.db)['id'])
        self.assertEqual(2,h.publish(self.lib,rid)['linked'])

    def test_resort_preserves_confirmed_rejected_and_originals(self):
        for name in ('a.md','b.md','c.md'):self.write(name)
        self.capture()
        db=self.lib.db; old=self.lib.project('Existing','Confirmed goal')
        ids={Path(r['path']).name:r['record_id'] for r in db.execute('SELECT path,record_id FROM pc_snapshot')}
        self.lib.link(ids['a.md'],old,'User decision')
        self.lib.link(ids['b.md'],old,'Old AI proposal')
        orphan=self.lib.project('Old fragmented proposal','Same goal')
        self.lib.link(ids['b.md'],orphan,'Old separate proposal')
        with db:db.execute("UPDATE para_space SET state='proposed',created_by='ai' WHERE id=?",(orphan,))
        with db:db.execute("UPDATE para_link SET state='proposed',created_by='ai' WHERE record_id=?",(ids['b.md'],))
        self.lib.link(ids['c.md'],old,'User rejection')
        with db:db.execute("UPDATE para_link SET state='rejected' WHERE record_id=?",(ids['c.md'],))
        with db:db.execute("UPDATE pc_pending SET state='initial_linked'")
        def meta(lib,stage,data,schema,instructions):
            return {'candidates':[candidate('Existing','Confirmed goal',[r['id'] for r in data['folders']],old)]}
        def request(lib,batch,data):
            cid=next(c['id'] for c in data['upper_candidates'] if c['existing_id']==old)
            return {'groups':[group('Existing',[e.id for e in batch.entries],cid)],'resources':[]}
        msg,ok=h.run(self.lib,h.captured(db),mode='resort',request_fn=request,metadata_fn=meta)
        self.assertTrue(ok,msg);self.assertEqual(4,db.execute('SELECT count(*) FROM para_link').fetchone()[0])
        self.assertEqual('confirmed',db.execute('SELECT state FROM para_link WHERE record_id=?',(ids['a.md'],)).fetchone()[0])
        result=h.publish(self.lib,h.current(db)['id'],True)
        self.assertEqual(2,result['linked'])
        state=dict(db.execute('SELECT record_id,state FROM para_link WHERE para_space_id=?',(old,)))
        self.assertEqual('confirmed',state[ids['a.md']]); self.assertEqual('proposed',state[ids['b.md']]); self.assertEqual('rejected',state[ids['c.md']])
        self.assertTrue(all((self.source/name).exists() for name in ids))
        self.assertTrue(db.execute('SELECT 1 FROM para_space WHERE id=?',(orphan,)).fetchone())
        self.assertIsNone(db.execute('SELECT 1 FROM pc_visible_para_space WHERE id=?',(orphan,)).fetchone())

    def test_reconcile_merges_independent_proposals_after_all_batches(self):
        self.write('a/app.md');self.write('b/ui.md');self.capture()
        def meta(lib,stage,data,schema,instructions):
            if stage=='first_candidates':return {'candidates':[]}
            ids=[c['id'] for c in data['candidates']]
            return {'clusters':[dict(members=ids,keep_id=ids[0],name='App',goal='One app',reason='Same product')]}
        def request(lib,batch,data):
            e=batch.entries[0]
            return {'groups':[group(e.file,[e.id],goal='Development '+e.file)],'resources':[]}
        with patch.object(fs,'MAX_RECORDS',1):
            msg,ok=h.run(self.lib,fs.waiting(self.lib.db).fetchall(),request_fn=request,metadata_fn=meta)
        self.assertTrue(ok,msg)
        plan=h.review_plan(self.lib.db,h.current(self.lib.db)['id'])
        self.assertEqual(1,len(plan['parents']));self.assertEqual(2,len(plan['groups'][0]['records']))

    def test_edit_merge_split_hold_and_publish_only_after_review(self):
        self.write('a/x.md');self.write('b/y.md');self.capture()
        def request(lib,batch,data):
            ids=[e.id for e in batch.entries]; cs=data['upper_candidates']
            return {'groups':[group('OI',[ids[0]],cs[0]['id']),group('Game',[ids[1]],cs[1]['id'])],'resources':[]}
        msg,ok=h.run(self.lib,fs.waiting(self.lib.db).fetchall(),request_fn=request,metadata_fn=self.metadata)
        self.assertTrue(ok,msg);run=h.current(self.lib.db)['id']
        p=h.review_plan(self.lib.db,run)
        a,b=p['parents']
        p=h.edit_plan(self.lib.db,run,'merge',source=b['id'],target=a['id'])
        self.assertEqual(1,len(p['parents']))
        g=p['groups'][0]
        p=h.edit_plan(self.lib.db,run,'split',group_id=g['id'],record_ids=g['records'],name='Separate',goal='Other output')
        self.assertEqual(2,len(p['parents']))
        p=h.edit_plan(self.lib.db,run,'hold',group_id=p['groups'][0]['id'])
        self.assertEqual(1,len(p['held']))
        self.assertEqual(0,self.lib.db.execute('SELECT count(*) FROM para_link').fetchone()[0])
        self.assertEqual(1,h.publish(self.lib,run)['linked'])

    def test_invalid_body_claim_and_global_ids(self):
        self.write('x.md');self.capture();batch=fs.plan(self.lib,fs.waiting(self.lib.db).fetchall())[0][0]
        inv=h.inventory(self.lib,[batch]);data=h.batch_payload(self.lib,batch,inv,[])
        rid=batch.entries[0].id
        with self.assertRaises(ValueError):h.validate_batch(batch,data,{'groups':[group('X',[rid],cid='fake')],'resources':[]})
        with self.assertRaises(ValueError):h.validate_batch(batch,data,{'groups':[group('X',[rid],goal='X',content=[rid])],'resources':[]})


    def test_25000_file_inventory_is_compact_and_private(self):
        from collections import Counter
        import time
        visible=[fs.Entry(f'r{i}',('root',f'project-{i//20}'),f'document-{i}.md','content_on_demand','2026-11-23') for i in range(2000)]
        local=[fs.Entry(f'l{i}',('root','cache'),'PRIVATE-CACHE-'+str(i),'summary_only','') for i in range(23000)]
        batches=[fs.Batch(visible[i:i+80],[],Counter(e.folder for e in visible),[],{}) for i in range(0,len(visible),80)]
        batches[0].local_entries=local
        tick=time.perf_counter(); inv=h.inventory(self.lib,batches); parts=list(h.chunks(inv['items']))
        size=sum(h.encoded(p) for p in parts)
        self.assertEqual(2000,sum(x['count'] for x in inv['items']))
        self.assertEqual(100,len(inv['items']))
        self.assertNotIn('PRIVATE-CACHE',h.dumps(parts))
        self.assertTrue(all(h.encoded(p)<=h.META_BYTES+2 for p in parts))
        self.assertLess(size,h.encoded(visible))
        print(f'25,000-list synthetic metadata: {size:,} bytes vs {h.encoded(visible):,} bytes visible full list; {time.perf_counter()-tick:.3f}s')

    def test_stale_snapshot_and_transaction_rollback(self):
        self.write('a.md');self.write('b.md');self.capture()
        def request(lib,batch,data):
            cid=data['upper_candidates'][0]['id']
            rid=batch.entries[0].id
            return {'groups':[group('OI',[e.id for e in batch.entries],cid)],
                    'resources':[dict(record_id=rid,topic='Duplicate',entry_key='reference',kind='reference',body='reference',basis='metadata')]}
        msg,ok=h.run(self.lib,fs.waiting(self.lib.db).fetchall(),request_fn=request,metadata_fn=self.metadata)
        self.assertTrue(ok,msg);run=h.current(self.lib.db)['id']
        # Ambiguous pre-existing wiki identity must fail the complete publication transaction.
        self.lib.project('Duplicate','a','Recource');self.lib.project('Duplicate','b','Recource')
        with self.assertRaises(ValueError):h.publish(self.lib,run)
        self.assertEqual(0,self.lib.db.execute('SELECT count(*) FROM para_link').fetchone()[0])
        self.assertEqual('review',h.current(self.lib.db)['state'])
        h.edit_plan(self.lib.db,run,'hold_resource',index=0)
        self.write('a.md','new bytes');self.capture()
        result=h.publish(self.lib,run)
        self.assertEqual(1,result['stale']);self.assertEqual(1,result['linked'])
        self.assertEqual('new bytes',(self.source/'a.md').read_text())

    def test_review_ui_uses_saved_plan_and_explicit_publish(self):
        import os
        os.environ.setdefault('QT_QPA_PLATFORM','offscreen')
        from PySide6.QtWidgets import QApplication,QMessageBox
        from oi_status_pc.__main__ import Window
        self.write('x.md');self.capture()
        def request(lib,batch,data):
            return {'groups':[group('OI',[e.id for e in batch.entries],data['upper_candidates'][0]['id'])],'resources':[]}
        msg,ok=h.run(self.lib,fs.waiting(self.lib.db).fetchall(),request_fn=request,metadata_fn=self.metadata)
        self.assertTrue(ok,msg)
        app=QApplication.instance() or QApplication([])
        w=Window(self.root/'library',idle=True);w.show();app.processEvents()
        try:
            w.show_first_use();app.processEvents()
            dlg=w.hierarchy_review_dialog
            self.assertTrue(dlg.isVisible());self.assertGreaterEqual(dlg.tree.topLevelItemCount(),2)
            self.assertEqual(0,self.lib.db.execute('SELECT count(*) FROM para_link').fetchone()[0])
            with patch.object(QMessageBox,'information',return_value=QMessageBox.StandardButton.Ok):
                dlg.approve()
            self.assertTrue(dlg.published)
            self.assertEqual(1,self.lib.db.execute('SELECT count(*) FROM para_link').fetchone()[0])
        finally:
            w.close();w.lib.db.close();w.deleteLater();app.processEvents()

if __name__=='__main__':unittest.main()
