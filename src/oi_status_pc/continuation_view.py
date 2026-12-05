"""One focused work-resume picker and one persistent share conversation surface."""
import json
from pathlib import Path
from html import escape
from PySide6.QtCore import Qt,QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (QWidget,QDialog,QVBoxLayout,QHBoxLayout,QSplitter,QLabel,QPushButton,QListWidget,QListWidgetItem,QTextBrowser,QLineEdit,QInputDialog,QFileDialog,QMessageBox)
from .continuation import WorkProducts,ShareRooms
from .manual_work import role_folder
from .retrieval_view import SearchTask

ROLE=Qt.ItemDataRole.UserRole

class WorkProductDialog(QDialog):
    def __init__(self,lib,pid,parent=None):
        super().__init__(parent);self.products=WorkProducts(lib);self.pid=pid
        self.setWindowTitle('작업 이어가기');self.resize(760,490)
        layout=QVBoxLayout(self);layout.addWidget(QLabel('작업물별로 묶어 보았습니다. 이전 버전을 열어도 현재 작업 버전은 바뀌지 않습니다.'))
        self.filter=QLineEdit();self.filter.setPlaceholderText('작업물 이름·경로 검색');layout.addWidget(self.filter);self.filter.textChanged.connect(lambda _:self.render_groups())
        self._groups=[]
        split=QSplitter();layout.addWidget(split,1);self.groups=QListWidget();self.versions=QListWidget();split.addWidget(self.groups);split.addWidget(self.versions)
        self.groups.currentItemChanged.connect(self.show_versions);self.versions.itemDoubleClicked.connect(lambda _:self.open_selected())
        row=QHBoxLayout();layout.addLayout(row)
        for text,action in [('선택 버전 열기',self.open_selected),('현재 작업물로 지정',self.pin),('자동 최신으로',self.unpin),('작업 폴더 열기',self.open_folder)]:
            b=QPushButton(text);b.clicked.connect(action);row.addWidget(b)
        extra=QHBoxLayout();layout.addLayout(extra)
        for text,action in [('같은 작업물의 버전 연결',self.merge),('연결한 버전 분리',self.separate)]:
            b=QPushButton(text);b.clicked.connect(action);extra.addWidget(b)
        self.reload()
    def reload(self,key=None):
        self._groups=self.products.list(self.pid);self.render_groups(key)
    def render_groups(self,key=None):
        self.groups.clear()
        query=self.filter.text().strip().casefold()
        matches=[g for g in self._groups if not query or any(query in m['path'].casefold() for m in g['members'])]
        visible=matches[:80]
        if key and not any(g['key']==key for g in visible):
            visible+= [g for g in matches if g['key']==key]
        for g in visible:
            i=QListWidgetItem(f"{g['current']['name']} · {len(g['members'])}개 버전");i.setData(ROLE,g);self.groups.addItem(i)
            if g['key']==key:self.groups.setCurrentItem(i)
        if self.groups.currentRow()<0 and self.groups.count():self.groups.setCurrentRow(0)
    def show_versions(self,item,previous=None):
        self.versions.clear()
        if not item:return
        g=item.data(ROLE)
        for m in g['members']:
            i=QListWidgetItem(m['path']+('  · 현재 작업' if m['path']==g['current']['path'] else '')+('  · 최신' if m['path']==g['latest']['path'] else ''));i.setData(ROLE,m);self.versions.addItem(i)
            if m['path']==g['current']['path']:self.versions.setCurrentItem(i)
    def open_selected(self):
        if not self.versions.currentItem():return
        try:QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.products.open_path(self.pid,self.versions.currentItem().data(ROLE)['path']))))
        except (OSError,ValueError) as exc:QMessageBox.warning(self,'작업 이어가기',str(exc))
    def pin(self):
        if not self.groups.currentItem() or not self.versions.currentItem():return
        key=self.groups.currentItem().data(ROLE)['key']
        try:self.products.pin(self.pid,key,self.versions.currentItem().data(ROLE)['path']);self.reload(key)
        except (OSError,ValueError) as exc:QMessageBox.warning(self,'작업 이어가기',str(exc))
    def merge(self):
        item=self.groups.currentItem()
        if not item:return
        current=item.data(ROLE);groups=[g for g in self.products.list(self.pid) if g['key']!=current['key']]
        if not groups:return
        labels=[f"{g['current']['path']} · {len(g['members'])}개" for g in groups]
        label,ok=QInputDialog.getItem(self,'작업물 연결','같은 작업물의 다른 버전 묶음',labels,0,False)
        if ok:
            try:self.products.merge(self.pid,groups[labels.index(label)]['key'],current['key']);self.reload(current['key'])
            except (OSError,ValueError) as exc:QMessageBox.warning(self,'작업물 연결',str(exc))
    def separate(self):
        if not self.groups.currentItem() or not self.versions.currentItem():return
        g=self.groups.currentItem().data(ROLE);m=self.versions.currentItem().data(ROLE)
        if m['original_key']==g['key']:return
        self.products.separate(self.pid,m['original_key']);self.reload(g['key'])
    def unpin(self):
        if not self.groups.currentItem():return
        key=self.groups.currentItem().data(ROLE)['key'];self.products.unpin(self.pid,key);self.reload(key)
    def open_folder(self):QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.products.pm.project_folder(self.pid))))

class SharePanel(QWidget):
    def __init__(self,lib,parent=None):
        super().__init__(parent);self.lib=lib;self.store=ShareRooms(lib);self.pid=None;self.sid=None;self.task=None;self.pending_sid=None
        layout=QVBoxLayout(self);layout.addWidget(QLabel('공유 목적마다 하나의 채팅방과 하나의 폴더를 사용합니다. 이전 공유본은 그대로 보존됩니다.'))
        split=QSplitter();layout.addWidget(split,1)
        left=QWidget();ls=QVBoxLayout(left);split.addWidget(left)
        for text,action in [('＋ 새 공유 채팅방',self.new),('기존 공유 폴더 연결',lambda:self.new(existing=True)),('채팅방 제목 변경',self.rename)]:
            b=QPushButton(text);b.clicked.connect(action);ls.addWidget(b)
        self.rooms=QListWidget();ls.addWidget(self.rooms);self.rooms.currentItemChanged.connect(self.load)
        center=QWidget();cs=QVBoxLayout(center);split.addWidget(center)
        self.chat=QTextBrowser();cs.addWidget(self.chat,1);self.input=QLineEdit();self.input.setPlaceholderText('예: 교수님에게 보낼 발표자료와 피드백만 모아줘');self.input.returnPressed.connect(self.ask);cs.addWidget(self.input)
        self.send=QPushButton('자료 찾아줘');self.send.clicked.connect(self.ask);cs.addWidget(self.send)
        cs.addWidget(QLabel('AI가 찾은 자료 · 선택하여 추가'));self.candidates=QListWidget();cs.addWidget(self.candidates,1);self.candidates.itemDoubleClicked.connect(lambda _:self.add_ai())
        b=QPushButton('선택 자료 추가');b.clicked.connect(self.add_ai);cs.addWidget(b)
        right=QWidget();rs=QVBoxLayout(right);split.addWidget(right);rs.addWidget(QLabel('공유본에 담을 자료'))
        self.selected=QListWidget();rs.addWidget(self.selected,1)
        for text,action in [('직접 파일 추가',self.add_local),('선택 자료 제외',self.remove),('최신 작업 버전 확인',self.refresh_selected),('새 공유본 만들기',self.publish),('최근 공유본 폴더 열기',self.open_latest),('채팅방 폴더 열기',self.open_room)]:
            b=QPushButton(text);b.clicked.connect(action);rs.addWidget(b)
        self.status=QLabel();self.status.setWordWrap(True);rs.addWidget(self.status);split.setSizes([215,450,260])
    def set_project(self,pid):
        self.pid=pid;self.sid=None;self.reload_rooms()
    def reload_rooms(self,selected=None):
        self.rooms.blockSignals(True);self.rooms.clear();self.sid=None
        if self.pid:
            for row in self.store.rooms(self.pid):
                item=QListWidgetItem(row['title']);item.setData(ROLE,row['id']);self.rooms.addItem(item)
                if row['id']==selected:self.rooms.setCurrentItem(item)
            if self.rooms.currentRow()<0 and self.rooms.count():self.rooms.setCurrentRow(0)
        self.rooms.blockSignals(False);self.load(self.rooms.currentItem())
    def load(self,item,previous=None):
        self.sid=item.data(ROLE) if item else None;self.render()
    def state(self):return json.loads(self.store.room(self.sid)['payload']) if self.sid else {'turns':[],'selected':[]}
    def render(self):
        state=self.state();self.chat.clear();self.candidates.clear();self.selected.clear();self.status.clear()
        for turn in state['turns']:
            self.chat.append(escape(('나: ' if turn['role']=='user' else '자료 찾아주기: ')+turn['text']).replace('\n','<br>'))
        for raw in next((t.get('results',[]) for t in reversed(state['turns']) if t['role']=='assistant'),[]):
            try:
                item=self.store.captured_candidate(raw['record_id'],raw['commit']);i=QListWidgetItem(item['name']+' · '+raw.get('reason',''));i.setData(ROLE,item);self.candidates.addItem(i)
            except (ValueError,OSError):continue
        for item in state['selected']:
            i=QListWidgetItem(item['name']+(' · 저장 버전' if item['kind']=='captured' else ' · 작업 파일'));i.setData(ROLE,item);self.selected.addItem(i)
        if self.sid:
            revs=self.store.revisions(self.sid);self.status.setText(f'공유본 {len(revs)}개 생성됨 · 이전 공유본은 보존됩니다.')
        self.send.setEnabled(bool(self.sid) and not (self.task and self.task.isRunning()))
    def new(self,checked=False,existing=False):
        if not self.pid:return
        title,ok=QInputDialog.getText(self,'공유 채팅방','어떤 자료를 공유하나요?')
        if not ok or not title.strip():return
        try:
            path=QFileDialog.getExistingDirectory(self,'기존 공유 폴더',str(role_folder(self.store.pm,self.pid,'공유·제출'))) if existing else None
            if existing and not path:return
            sid=self.store.create(self.pid,title,path);self.reload_rooms(sid)
        except (OSError,ValueError) as exc:QMessageBox.warning(self,'공유 채팅방',str(exc))
    def rename(self):
        if not self.sid:return
        title,ok=QInputDialog.getText(self,'제목 변경','채팅방 제목',text=self.store.room(self.sid)['title'])
        if ok and title.strip():
            state=self.state();state['auto_title']=False;self.store.update(self.sid,state,title);self.reload_rooms(self.sid)
    def ask(self):
        if not self.sid or not self.input.text().strip() or (self.task and self.task.isRunning()):return
        setting=self.lib.db.execute("SELECT value FROM pc_setting WHERE key='codex_auto_consent'").fetchone()
        if not setting or setting[0]!='yes':
            if QMessageBox.question(self,'AI 자료 찾기','동의 범위의 Library 자료를 Codex로 찾아 공유용 후보를 만들까요?')!=QMessageBox.StandardButton.Yes:return
        state=self.state();state['turns'].append({'role':'user','text':self.input.text().strip()});self.store.update(self.sid,state);self.input.clear();self.pending_sid=self.sid
        history=[dict(role=t['role'],text=t['text']) for t in state['turns']]
        self.task=SearchTask(self.lib.home,history,self,share_title=self.store.room(self.sid)['title']);self.task.done.connect(self.done);self.task.start();self.render();self.status.setText('공유 목적에 맞는 자료 찾는 중…')
    def done(self,result,error):
        sid=self.pending_sid;self.pending_sid=None
        if not sid:return
        row=self.store.room(sid);state=json.loads(row['payload']);state['turns'].append({'role':'assistant','text':error or result['answer'],'results':result['results'] if result else []})
        title=None
        if result and state.get('auto_title') and result.get('title','').strip():
            title=' '.join(result['title'].split())[:80];state['auto_title']=False
        self.store.update(sid,state,title)
        if self.sid==sid:self.reload_rooms(sid)
        else:self.send.setEnabled(bool(self.sid))
    def add_ai(self):
        item=self.candidates.currentItem()
        if not item or not self.sid:return
        self.add(item.data(ROLE))
    def add(self,item):
        state=self.state();key=lambda x:(x['kind'],x.get('path'),x.get('record_id'),x.get('commit'))
        if not any(key(x)==key(item) for x in state['selected']):state['selected'].append(item);self.store.update(self.sid,state);self.render()
    def add_local(self):
        if not self.sid:return
        names,_=QFileDialog.getOpenFileNames(self,'프로젝트 파일 선택',str(self.store.pm.project_folder(self.pid)))
        for name in names:
            try:self.add(self.store.local_candidate(self.pid,name))
            except (OSError,ValueError) as exc:QMessageBox.warning(self,'공유 파일',str(exc))
    def remove(self):
        if not self.sid or self.selected.currentRow()<0:return
        state=self.state();state['selected'].pop(self.selected.currentRow());self.store.update(self.sid,state);self.render()
    def refresh_selected(self):
        if not self.sid:return
        state=self.state();prods=WorkProducts(self.lib).list(self.pid);changed=[]
        for i,item in enumerate(state['selected']):
            if item['kind']!='local':continue
            group=next((g for g in prods if any(m['path']==item['path'] for m in g['members'])),None)
            path=group['latest']['path'] if group else item['path']
            try:new=self.store.local_candidate(self.pid,self.store.pm.project_folder(self.pid)/path)
            except (OSError,ValueError):continue
            if item!=new:changed.append((i,new,item['name']))
        if not changed:self.status.setText('선택한 작업 파일의 변경된 최신 버전을 찾지 못했습니다.');return
        detail='\n'.join(old+' → '+new['name'] for _,new,old in changed)
        if QMessageBox.question(self,'최신 버전 확인',detail+'\n선택 목록만 업데이트할까요? 이전 공유본은 변경하지 않습니다.')==QMessageBox.StandardButton.Yes:
            for index,new,_ in changed:state['selected'][index]=new
            self.store.update(self.sid,state);self.render()
    def publish(self):
        if not self.sid:return
        try:path=self.store.publish(self.sid,self.state()['selected']);self.render();self.status.setText('새 공유본 생성: '+path.name);QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))
        except (OSError,ValueError,KeyError,RuntimeError) as exc:QMessageBox.warning(self,'공유본 만들기',str(exc))
    def open_room(self):
        if self.sid:QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.store.folder(self.sid))))
    def open_latest(self):
        if not self.sid:return
        revisions=self.store.revisions(self.sid)
        if revisions:QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.store.folder(self.sid)/revisions[0]['relative_folder'])))
        else:self.open_room()
