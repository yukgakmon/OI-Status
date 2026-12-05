import os
os.environ.setdefault('QT_QPA_PLATFORM','offscreen')
import tempfile
import unittest
import json
import tomllib
from pathlib import Path
from oi_status_pc.core import Library
from oi_status_pc.project_workspace import ProjectWorkspace
from oi_status_pc.continuation import WorkProducts,ShareRooms
from oi_status_pc.project_agent import AgentProject,install_project_agent,drain_requests
from PySide6.QtWidgets import QApplication
from oi_status_pc.continuation_view import SharePanel,WorkProductDialog

class ContinuationTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.root=Path(self.tmp.name);self.lib=Library(self.root/'library')
        with self.lib.db:self.lib.db.execute("INSERT INTO pc_setting VALUES ('managed_workspace_root',?)",(str(self.root/'workspace'),))
        self.ws=ProjectWorkspace(self.lib);self.pid=self.ws.create('발표','자료 제작','free');self.pm=self.ws.pm
        self.work=self.pm.project_folder(self.pid)/'작업';self.app=QApplication.instance() or QApplication([])
    def tearDown(self):self.lib.db.close();self.tmp.cleanup()
    def test_version_group_and_pinned_choice(self):
        a=self.work/'발표_v1.txt';b=self.work/'발표_v10.txt';c=self.work/'다른.txt';a.write_text('old');b.write_text('new');c.write_text('other')
        child=self.ws.create('하위','하위 활동','free',parent=self.pid);(self.pm.project_folder(child)/'작업'/'secret.txt').write_text('other project')
        (self.pm.project_folder(self.pid)/'참고자료'/'reference.txt').write_text('reference')
        prods=WorkProducts(self.lib);products=prods.list(self.pid);self.assertEqual(2,len(products))
        group=next(g for g in products if len(g['members'])==2);self.assertEqual(b.name,group['current']['name'])
        prods.pin(self.pid,group['key'],'작업/'+a.name);self.assertEqual(a.name,next(g for g in prods.list(self.pid) if g['key']==group['key'])['current']['name'])
        self.assertEqual(a,prods.open_path(self.pid,'작업/'+a.name));prods.unpin(self.pid,group['key']);self.assertEqual(b.name,next(g for g in prods.list(self.pid) if g['key']==group['key'])['current']['name'])
        other_group=next(g for g in prods.list(self.pid) if g['key']!=group['key']);prods.merge(self.pid,other_group['key'],group['key']);merged=prods.list(self.pid);self.assertEqual(1,len(merged));self.assertEqual(3,len(merged[0]['members']));prods.separate(self.pid,other_group['key']);self.assertEqual(2,len(prods.list(self.pid)))
    def test_share_room_persistent_file_versions(self):
        store=ShareRooms(self.lib);sid=store.create(self.pid,'교수님 전달');a=self.work/'draft.txt';a.write_text('v1',encoding='utf-8')
        item=store.local_candidate(self.pid,a);state={'turns':[{'role':'user','text':'자료 공유'}],'selected':[item]};store.update(sid,state)
        rev1=store.publish(sid,[item]);a.write_text('v2',encoding='utf-8')
        with self.assertRaises(ValueError):store.publish(sid,[item])
        new=store.local_candidate(self.pid,a);state['selected']=[new];store.update(sid,state,'새 제목');rev2=store.publish(sid,[new])
        self.assertEqual('v1',(rev1/'draft.txt').read_text());self.assertEqual('v2',(rev2/'draft.txt').read_text());self.assertEqual(rev1.parent,rev2.parent)
        self.assertEqual('새 제목',store.room(sid)['title']);self.assertEqual(2,len(store.revisions(sid)));self.assertEqual(state,json.loads(store.room(sid)['payload']))
        panel=SharePanel(self.lib);panel.set_project(self.pid);self.assertEqual(1,panel.rooms.count());self.assertEqual(1,panel.selected.count());panel.deleteLater()
        dialog=WorkProductDialog(self.lib,self.pid);self.assertGreater(dialog.groups.count(),0);dialog.deleteLater()
    def test_chat_composes_and_revises_single_share_list(self):
        store=ShareRooms(self.lib);sid=store.create(self.pid,'발표 제출');old=self.work/'발표_v1.txt';latest=self.work/'발표_v2.txt';feedback=self.work/'피드백.txt'
        old.write_text('old');latest.write_text('latest');feedback.write_text('feedback')
        secret=self.work/'credentials.json';secret.write_text('secret')
        previous=[store.local_candidate(self.pid,old),store.local_candidate(self.pid,feedback)]
        state={'turns':[],'selected':previous,'auto_title':True};store.update(sid,state)
        context=store.draft_context(self.pid,previous)
        self.assertNotIn('credentials.json',[r['name'] for r in context['local']]);latest_id=next(r['id'] for r in context['local'] if r['name']==latest.name)
        self.assertTrue(next(r for r in context['local'] if r['id']==latest_id)['is_latest'])
        panel=SharePanel(self.lib);panel.set_project(self.pid);self.assertFalse(hasattr(panel,'candidates'));self.assertEqual('공유용 폴더 만들기',panel.create_button.text())
        panel.pending_sid=sid;panel.pending_previous=previous;panel.pending_context=context
        panel.done({'answer':'최신 발표자료로 교체하고 피드백은 제외했어요.','title':'최신 발표 자료','selection':[latest_id],'results':[]},'')
        state=json.loads(store.room(sid)['payload']);self.assertEqual([latest.name],[r['name'] for r in state['selected']]);self.assertEqual(1,panel.selected.count());self.assertTrue(panel.create_button.isEnabled());self.assertEqual('최신 발표 자료',store.room(sid)['title'])
        panel.pending_sid=sid;panel.pending_previous=state['selected'];panel.pending_context=store.draft_context(self.pid,state['selected'])
        panel.done({'answer':'bad','title':'bad','selection':['local:9999'],'results':[]},'')
        self.assertEqual(state['selected'],json.loads(store.room(sid)['payload'])['selected']);self.assertEqual([],store.revisions(sid))
        panel.deleteLater()
    def test_share_existing_folder_and_captured_exact_version(self):
        store=ShareRooms(self.lib);folder=self.pm.project_folder(self.pid)/'공유·제출'/'기존';folder.mkdir();(folder/'manual.txt').write_text('manual')
        sid=store.create(self.pid,'기존 공유',folder);self.assertEqual(folder,store.folder(sid))
        file=self.work/'history.txt';file.write_text('old');_,errors=self.lib.capture('manual');self.assertFalse(errors)
        rid=self.lib.db.execute('SELECT record_id FROM pc_snapshot WHERE path=?',(str(file),)).fetchone()[0];source=self.lib.source(rid)
        file.write_text('new');_,errors=self.lib.capture('manual');self.assertFalse(errors)
        rev=store.publish(sid,[store.captured_candidate(rid,source['commit'])]);self.assertEqual('old',(rev/'history.txt').read_text());self.assertEqual('manual',(folder/'manual.txt').read_text())
    def test_project_agent_config_and_scoped_queue(self):
        self.assertFalse(install_project_agent(self.lib,self.pid));other=self.ws.create('Other','Other', 'free')
        with self.lib.db:self.lib.db.execute("INSERT INTO pc_setting VALUES ('codex_project_consent','yes')")
        root=self.pm.project_folder(self.pid);(root/'.codex').mkdir();conf=root/'.codex'/'config.toml';conf.write_text('model = "example"\n',encoding='utf-8')
        self.assertTrue(install_project_agent(self.lib,self.pid));self.assertTrue(install_project_agent(self.lib,self.pid));parsed=tomllib.loads(conf.read_text());self.assertEqual('example',parsed['model']);self.assertIn('oi_status_project',parsed['mcp_servers']);self.assertTrue((root/'.agents'/'skills'/'oi-status-project'/'SKILL.md').is_file())
        self.assertTrue((self.pm.project_folder(self.ws.create('New','New','free'))/'.codex'/'config.toml').exists())
        agent=AgentProject(self.lib.home,self.pid);self.assertEqual(self.pid,agent.status()['project']['id']);r=agent.submit('record',{'kind':'decision','title':'Decision','body':'Choose version 2'})
        task=agent.submit('add_task',{'title':'Review'});other_task=self.pm.add_task(other,'Private')
        rejected=agent.submit('task_done',{'task_id':other_task,'done':True})
        self.assertEqual('pending_or_unknown',agent.result(r['request_id'])['status']);self.assertEqual(3,drain_requests(self.lib));self.assertEqual(0,drain_requests(self.lib));self.assertEqual('applied',agent.result(r['request_id'])['status']);self.assertEqual('failed',agent.result(rejected['request_id'])['status']);self.assertEqual('Review',self.pm.tasks(self.pid)[0]['title']);self.assertEqual('open',self.pm.tasks(other)[0]['state']);self.assertEqual('ai_agent',next(c for unit in self.ws.work.list_units(self.pid) for c in self.ws.work.contexts(unit['id']) if c['body']=='Choose version 2')['author']);self.assertEqual('applied',agent.result(task['request_id'])['status'])
        with self.lib.db:self.lib.db.execute("UPDATE pc_setting SET value='no' WHERE key='codex_project_consent'")
        with self.assertRaises(PermissionError):agent.status()

class ProjectAgentProtocolTests(unittest.IsolatedAsyncioTestCase):
    async def test_stdio_protocol_applies_record_only_after_app_drain(self):
        import sys
        from mcp import ClientSession,StdioServerParameters
        from mcp.client.stdio import stdio_client
        with tempfile.TemporaryDirectory() as td:
            root=Path(td);lib=Library(root/'library')
            try:
                with lib.db:
                    lib.db.execute("INSERT INTO pc_setting VALUES ('managed_workspace_root',?)",(str(root/'workspace'),))
                    lib.db.execute("INSERT INTO pc_setting VALUES ('codex_project_consent','yes')")
                workspace=ProjectWorkspace(lib);topic=workspace.wiki.topic('SQL');pid=workspace.create('SQL','Learn SQL','free',resources=[topic])
                params=StdioServerParameters(command=sys.executable,args=['-m','oi_status_pc.project_agent','--library',str(lib.home),'--project',pid],env={**os.environ,'PYTHONPATH':str(Path(__file__).resolve().parents[1]/'src')})
                async with stdio_client(params) as (read,write):
                    async with ClientSession(read,write) as session:
                        await session.initialize();names=[t.name for t in (await session.list_tools()).tools];self.assertIn('record_work',names);self.assertIn('request_checkpoint',names)
                        result=await session.call_tool('project_status',{});self.assertFalse(result.isError);self.assertIn('SQL',str(result.content))
                        result=await session.call_tool('record_work',{'title':'Review','kind':'decision','body':'Use a join'});self.assertFalse(result.isError)
                        result=await session.call_tool('add_resource_learning',{'resource_id':topic,'body':'NULL needs explicit handling'});self.assertFalse(result.isError)
                        self.assertEqual([],workspace.wiki.entries(topic));self.assertEqual(2,drain_requests(lib));self.assertEqual('NULL needs explicit handling',workspace.wiki.entries(topic)[0]['body'])
                        result=await session.call_tool('linked_resource',{'resource_id':topic});self.assertFalse(result.isError);self.assertIn('NULL',str(result.content))
                        result=await session.call_tool('linked_resource',{'resource_id':'unknown'});self.assertTrue(result.isError)
            finally:lib.db.close()
