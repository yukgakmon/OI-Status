# SPDX-License-Identifier: GPL-3.0-only
"""One focused work-resume picker and one persistent share conversation surface."""
import json
from pathlib import Path
from html import escape
from PySide6.QtCore import Qt,QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (QWidget,QDialog,QVBoxLayout,QHBoxLayout,QSplitter,QLabel,QPushButton,QListWidget,QListWidgetItem,QTextBrowser,QLineEdit,QInputDialog,QFileDialog,QMessageBox,QMenu,QTreeWidget,QTreeWidgetItem,QAbstractItemView,QPlainTextEdit)
from .continuation import WorkProducts,ShareRooms,ShareFolderChanged
from .file_history import FileHistory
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
        for text,action in [('작업 파일 열기',self.open_selected),('변화 이력 보기',self.open_history),('작업 폴더 열기',self.open_folder)]:
            b=QPushButton(text);b.clicked.connect(action);row.addWidget(b)
            if text=='작업 파일 열기':b.setObjectName('primary')
        more=QPushButton('···');more.setObjectName('quiet');menu=QMenu(more)
        for text,action in [('현재 작업물로 지정',self.pin),('자동 최신으로',self.unpin),('기존 버전 파일 연결',self.merge),('연결한 버전 파일 분리',self.separate)]:menu.addAction(text,action)
        more.setMenu(menu);row.addWidget(more)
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
            i=QListWidgetItem(g['current']['name']+(f" · {len(g['members'])}개 기존 버전 파일" if len(g['members'])>1 else ''));i.setData(ROLE,g);self.groups.addItem(i)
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
    def open_history(self):
        if not self.versions.currentItem():return
        try:
            path=self.products.open_path(self.pid,self.versions.currentItem().data(ROLE)['path'])
            FileHistoryDialog(self.products.lib,path,self).exec()
        except (OSError,ValueError) as exc:QMessageBox.warning(self,'파일 변화 이력',str(exc))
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

class FileHistoryDialog(QDialog):
    def __init__(self,lib,path,parent=None):
        super().__init__(parent);self.history=FileHistory(lib);self.path=Path(path);self.temporary=[]
        self.setWindowTitle('파일 변화 이력');self.resize(780,540);layout=QVBoxLayout(self)
        title=QLabel(self.path.name);title.setObjectName('section');layout.addWidget(title)
        layout.addWidget(QLabel('원하는 시점을 선택해서 비교하거나 그 시점부터 다시 작업할 수 있어요.'))
        self.tree=QTreeWidget();self.tree.setHeaderLabels(['버전 · 분기','이전 시점','기록 시간']);self.tree.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection);layout.addWidget(self.tree,1)
        self.status=QLabel();self.status.setWordWrap(True);layout.addWidget(self.status)
        row=QHBoxLayout();layout.addLayout(row)
        for label,action in [('버전 비교',self.compare),('이 시점부터 작업하기',self.checkout),('이전 버전 별도 저장',self.export)]:
            b=QPushButton(label);b.clicked.connect(action);row.addWidget(b)
            if label=='이 시점부터 작업하기':b.setObjectName('primary')
        self.refresh()
    def refresh(self):
        self.tree.clear();self.nodes=self.history.nodes(self.path);branches={};by_id={n['record_id']:n for n in self.nodes}
        from datetime import datetime,timezone,timedelta
        for n in self.nodes:
            stamp=datetime.fromisoformat(n['created_at']).astimezone(timezone(timedelta(hours=9))).strftime('%m-%d %H:%M')
            branch=n['label'].partition('-')[2];prior=by_id.get(n['parent_record_id']);prior_label=prior['label'] if prior else ''
            if branch not in branches:
                header=QTreeWidgetItem(['기본 흐름' if not branch else f'{prior_label}에서 갈라진 가지 {branch}','',''])
                header.setFlags(header.flags() & ~Qt.ItemFlag.ItemIsSelectable);self.tree.addTopLevelItem(header);branches[branch]=header
            item=QTreeWidgetItem([n['label']+(' · 현재 작업' if n['current'] else ''),prior_label,stamp]);item.setData(0,ROLE,n['record_id']);branches[branch].addChild(item)
            if n['current']:self.tree.setCurrentItem(item)
        self.tree.expandAll();self.tree.setColumnWidth(0,350);self.tree.setColumnWidth(1,140)
        current=next(n for n in self.nodes if n['current']);message='현재 위치 '+current['label']+' · 새 수정이 기록되면 이 위치에서 이어집니다.'
        from .file_history import tracked_cursor
        from .managed_workspace import digest
        cursor=tracked_cursor(self.history.db,self.path)
        if cursor and digest(self.path)!=cursor[2]:message+=' (현재 파일에는 미기록 수정이 있습니다.)'
        self.status.setText(message)
    def selected_ids(self):return [item.data(0,ROLE) for item in self.tree.selectedItems() if item.data(0,ROLE)]
    def compare(self):
        ids=self.selected_ids();current=next(n['record_id'] for n in self.nodes if n['current'])
        if len(ids)==1 and ids[0]!=current:ids.insert(0,current)
        if len(ids)<2 or len(ids)>3:self.status.setText('비교할 버전을 2~3개 선택하세요. 과거 버전 하나를 선택하면 현재 버전과 비교합니다.');return
        try:
            folder,files=self.history.copies(self.path,ids);self.temporary.append(folder)
            if self.path.suffix.casefold() in ('.txt','.md','.py','.js','.ts','.sql','.json','.csv','.html','.css','.yaml','.yml') and all(f.stat().st_size<=1024*1024 for f in files):
                dialog=QDialog(self);dialog.setWindowTitle('기록된 버전 비교');dialog.resize(1020,620);layout=QVBoxLayout(dialog);split=QSplitter();layout.addWidget(split)
                for f in files:
                    page=QWidget();pane=QVBoxLayout(page);pane.addWidget(QLabel(f.name));editor=QPlainTextEdit(f.read_text(encoding='utf-8',errors='replace'));editor.setReadOnly(True);pane.addWidget(editor);split.addWidget(page)
                dialog.exec()
            else:
                for f in files:QDesktopServices.openUrl(QUrl.fromLocalFile(str(f)))
            self.status.setText('기록된 버전의 읽기 전용 임시 사본으로 비교했습니다. 기존 작업 파일에는 복사본을 만들지 않습니다.')
        except (OSError,ValueError) as exc:QMessageBox.warning(self,'버전 비교',str(exc))
    def checkout(self):
        ids=self.selected_ids()
        if len(ids)!=1:self.status.setText('작업을 계속할 시점을 하나만 선택하세요.');return
        nid=ids[0];node=next(n for n in self.nodes if n['record_id']==nid)
        if node['current']:return
        if QMessageBox.question(self,'작업 시점 전환',node['label']+'의 내용으로 현재 파일을 전환할까요? 다른 가지의 기록은 보존됩니다. 파일을 사용 중인 프로그램은 닫아주세요.')!=QMessageBox.StandardButton.Yes:return
        owner=self.parent()
        while owner is not None:
            worker=getattr(owner,'worker',None)
            if worker and worker.isRunning():self.status.setText('기록 처리가 끝나면 시점을 전환할 수 있습니다.');return
            owner=owner.parent()
        try:self.history.checkout(self.path,nid);self.refresh()
        except (OSError,ValueError) as exc:QMessageBox.warning(self,'작업 시점 전환',str(exc))
    def export(self):
        ids=self.selected_ids()
        if len(ids)!=1:self.status.setText('꺼낼 버전을 하나 선택하세요.');return
        node=next(n for n in self.nodes if n['record_id']==ids[0]);suggested=self.path.with_name(self.path.stem+'_'+node['label']+self.path.suffix)
        path,_=QFileDialog.getSaveFileName(self,'이전 버전 별도 저장',str(suggested))
        if path:
            try:self.history.export(self.path,ids[0],path);self.status.setText('선택한 버전을 새 파일로 저장했습니다.')
            except (OSError,ValueError) as exc:QMessageBox.warning(self,'이전 버전 저장',str(exc))
    def done(self,result):
        for folder in self.temporary:
            try:self.history.cleanup_comparison(folder)
            except OSError:pass  # External app may still hold a temporary file; never leave it in the project.
        super().done(result)

class SharePanel(QWidget):
    def __init__(self,lib,parent=None):
        super().__init__(parent);self.lib=lib;self.store=ShareRooms(lib);self.pid=None;self.sid=None;self.task=None;self.pending_sid=None
        self.pending_previous=[];self.pending_context=None
        layout=QVBoxLayout(self);layout.setContentsMargins(4,12,4,4);layout.setSpacing(12)
        split=QSplitter();layout.addWidget(split,1)
        left=QWidget();ls=QVBoxLayout(left);ls.setContentsMargins(0,0,8,0);split.addWidget(left)
        header=QHBoxLayout();ls.addLayout(header);header.addWidget(QLabel('공유 채팅방'),1)
        self.room_menu=QPushButton('···');self.room_menu.setObjectName('quiet');room_menu=QMenu(self.room_menu)
        room_menu.addAction('기존 공유 폴더 연결',lambda:self.new(existing=True));room_menu.addAction('채팅방 제목 변경',self.rename);room_menu.addSeparator();room_menu.addAction('현재 공유 폴더 열기',self.open_latest);room_menu.addAction('공유 변경 이력 보기',self.open_history);self.room_menu.setMenu(room_menu);header.addWidget(self.room_menu)
        self.new_button=QPushButton('+ 새 채팅방');self.new_button.setObjectName('quiet');self.new_button.clicked.connect(self.new);ls.addWidget(self.new_button)
        self.rooms=QListWidget();ls.addWidget(self.rooms,1);self.rooms.currentItemChanged.connect(self.load)
        center=QWidget();cs=QVBoxLayout(center);cs.setContentsMargins(8,0,8,0);split.addWidget(center)
        self.room_title=QLabel('어떤 자료를 공유할까요?');self.room_title.setObjectName('section');self.room_title.setWordWrap(True);cs.addWidget(self.room_title)
        self.chat=QTextBrowser();cs.addWidget(self.chat,1)
        self.input=QLineEdit();self.input.setPlaceholderText('예: 교수님께 보낼 최신 발표자료와 피드백을 모아줘');self.input.returnPressed.connect(self.ask)
        compose=QHBoxLayout();compose.addWidget(self.input,1);self.send=QPushButton('보내기');self.send.clicked.connect(self.ask);compose.addWidget(self.send);cs.addLayout(compose)
        right=QWidget();rs=QVBoxLayout(right);rs.setContentsMargins(8,0,0,0);split.addWidget(right)
        right_title=QHBoxLayout();rs.addLayout(right_title);self.selection_title=QLabel('공유할 자료');self.selection_title.setObjectName('section');right_title.addWidget(self.selection_title,1)
        self.files_menu=QPushButton('···');self.files_menu.setObjectName('quiet');files_menu=QMenu(self.files_menu);files_menu.addAction('직접 파일 추가',self.add_local);files_menu.addAction('선택 자료 제외',self.remove);files_menu.addAction('최신 작업 버전 확인',self.refresh_selected);self.files_menu.setMenu(files_menu);right_title.addWidget(self.files_menu)
        self.selected=QListWidget();rs.addWidget(self.selected,1)
        self.selected.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu);self.selected.customContextMenuRequested.connect(self.selected_menu)
        info=QHBoxLayout();rs.addLayout(info);self.status=QLabel();self.status.setObjectName('muted');self.status.setWordWrap(True);info.addWidget(self.status,1)
        self.history_button=QPushButton('이력 보기');self.history_button.setObjectName('quiet');self.history_button.clicked.connect(self.open_history);info.addWidget(self.history_button)
        self.create_button=QPushButton('공유용 폴더 만들기');self.create_button.setObjectName('primary');self.create_button.clicked.connect(self.publish);rs.addWidget(self.create_button)
        split.setSizes([180,500,310]);split.setStretchFactor(1,2);split.setStretchFactor(2,1)
    def selected_menu(self,pos):
        if self.selected.itemAt(pos):self.selected.setCurrentItem(self.selected.itemAt(pos))
        menu=QMenu(self.selected);menu.addAction('직접 파일 추가',self.add_local)
        if self.selected.currentItem():menu.addAction('이 자료 제외',self.remove)
        menu.exec(self.selected.viewport().mapToGlobal(pos))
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
        state=self.state();self.chat.clear();self.selected.clear();self.status.clear()
        self.room_title.setText(self.store.room(self.sid)['title'] if self.sid else '어떤 자료를 공유할까요?')
        if not state['turns']:
            self.chat.setHtml('<p>어떤 자료를 모으고 싶은지 이야기해 주세요.</p><p>예: 이번 발표의 최신 PPT와 교수님 피드백을 모아줘.</p>')
        for turn in state['turns']:
            self.chat.append(escape(('나: ' if turn['role']=='user' else 'OI: ')+turn['text']).replace('\n','<br>'))
        for item in state['selected']:
            i=QListWidgetItem(item['name']+(' · 저장 버전' if item['kind']=='captured' else ' · 작업 파일'));i.setData(ROLE,item);i.setToolTip(item.get('path') or item.get('commit',''));self.selected.addItem(i)
        self.selection_title.setText(f"공유할 자료 · {len(state['selected'])}개")
        busy=bool(self.task and self.task.isRunning())
        if self.sid:
            revs=self.store.revisions(self.sid);self.status.setText(f'현재 공유본 v{revs[0]["number"]:03d} · 변경 이력 {len(revs)}개' if revs else '아직 공유본을 만들지 않았어요.')
            self.create_button.setText('공유용 폴더 업데이트' if revs else '공유용 폴더 만들기');self.history_button.setVisible(bool(revs))
        else:self.status.setText('대화하면 자료가 여기에 모입니다.');self.create_button.setText('공유용 폴더 만들기');self.history_button.hide()
        self.send.setEnabled(bool(self.pid) and not busy);self.input.setEnabled(bool(self.pid) and not busy)
        self.new_button.setEnabled(bool(self.pid));self.room_menu.setEnabled(bool(self.pid));self.files_menu.setEnabled(bool(self.sid) and not busy)
        self.create_button.setEnabled(bool(self.sid and state['selected']) and not busy)
    def new(self,checked=False,existing=False):
        if not self.pid:return
        try:
            if existing:
                path=QFileDialog.getExistingDirectory(self,'기존 공유 폴더',str(role_folder(self.store.pm,self.pid,'공유·제출')))
                if not path:return
                title=Path(path).name
            else:
                path=None;title='새 공유 자료'
            sid=self.store.create(self.pid,title,path);self.reload_rooms(sid);self.input.setFocus()
        except (OSError,ValueError) as exc:QMessageBox.warning(self,'공유 채팅방',str(exc))
    def rename(self):
        if not self.sid:return
        title,ok=QInputDialog.getText(self,'제목 변경','채팅방 제목',text=self.store.room(self.sid)['title'])
        if ok and title.strip():
            state=self.state();state['auto_title']=False;self.store.update(self.sid,state,title);self.reload_rooms(self.sid)
    def ask(self):
        if not self.pid or not self.input.text().strip() or (self.task and self.task.isRunning()):return
        setting=self.lib.db.execute("SELECT value FROM pc_setting WHERE key='codex_auto_consent'").fetchone()
        if not setting or setting[0]!='yes':
            if QMessageBox.question(self,'AI 자료 찾기','현재 프로젝트의 파일 목록과 동의 범위의 Library 기록을 Codex에 전달해 공유 목록을 구성할까요?')!=QMessageBox.StandardButton.Yes:return
        text=self.input.text().strip()
        try:
            if not self.sid:
                sid=self.store.create(self.pid,' '.join(text.split())[:60]);self.reload_rooms(sid)
            state=self.state();context=self.store.draft_context(self.pid,state['selected'])
        except (OSError,ValueError) as exc:QMessageBox.warning(self,'공유 자료',str(exc));return
        state['turns'].append({'role':'user','text':text});self.store.update(self.sid,state);self.input.clear();self.pending_sid=self.sid
        self.pending_previous=list(state['selected']);self.pending_context=context
        history=[dict(role=t['role'],text=t['text']) for t in state['turns']]
        self.task=SearchTask(self.lib.home,history,self,share_title=self.store.room(self.sid)['title'],share_context=context)
        self.task.done.connect(self.done);self.task.finished.connect(self.render);self.task.start();self.render();self.status.setText('공유 자료 목록 구성 중…')
    def done(self,result,error):
        sid=self.pending_sid;self.pending_sid=None
        if not sid:return
        row=self.store.room(sid);state=json.loads(row['payload']);title=None
        message=error or (result['answer'] if result else '공유 자료를 확인하지 못했습니다.')
        if result and not error:
            try:
                if state['selected']!=self.pending_previous:raise ValueError('대화 중 선택 목록을 수정했습니다. 기존 목록을 보존합니다.')
                proposed=self.store.resolve_draft(row['project_id'],self.pending_previous,self.pending_context,result)
                state['selected']=proposed
                if state.get('auto_title') and result.get('title','').strip():
                    title=' '.join(result['title'].split())[:80];state['auto_title']=False
                message+=f"\n공유 목록에 {len(proposed)}개 자료를 준비했습니다."
            except (ValueError,OSError,KeyError) as exc:message=str(exc)+' 기존 선택 목록은 유지했습니다.'
        state['turns'].append({'role':'assistant','text':message,'results':result.get('results',[]) if result else []})
        self.store.update(sid,state,title);self.pending_previous=[];self.pending_context=None
        # Thread's result may arrive before its finished signal; UI becomes available there.
        if self.sid==sid:self.reload_rooms(sid)
        else:self.render()
    def add(self,item):
        state=self.state();key=lambda x:(x['kind'],x.get('path'),x.get('record_id'),x.get('commit'))
        if not any(key(x)==key(item) for x in state['selected']):state['selected'].append(item);self.store.update(self.sid,state);self.render()
    def add_local(self):
        if not self.sid or (self.task and self.task.isRunning()):return
        names,_=QFileDialog.getOpenFileNames(self,'프로젝트 파일 선택',str(self.store.pm.project_folder(self.pid)))
        for name in names:
            try:self.add(self.store.local_candidate(self.pid,name))
            except (OSError,ValueError) as exc:QMessageBox.warning(self,'공유 파일',str(exc))
    def remove(self):
        if not self.sid or self.selected.currentRow()<0 or (self.task and self.task.isRunning()):return
        state=self.state();state['selected'].pop(self.selected.currentRow());self.store.update(self.sid,state);self.render()
    def refresh_selected(self):
        if not self.sid or (self.task and self.task.isRunning()):return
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
        if not self.sid or (self.task and self.task.isRunning()):return
        try:
            try:path=self.store.publish(self.sid,self.state()['selected'])
            except ShareFolderChanged as exc:
                if QMessageBox.question(self,'현재 공유 폴더 변경',str(exc)+'\n현재 편집 상태를 이력으로 저장하고 공유 폴더를 갱신할까요?')!=QMessageBox.StandardButton.Yes:return
                path=self.store.publish(self.sid,self.state()['selected'],preserve_manual=True)
            self.render();self.status.setText('현재 공유 폴더에 반영 완료 · 이전 내용은 변경 이력에서 확인할 수 있어요.');QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))
        except (OSError,ValueError,KeyError,RuntimeError) as exc:QMessageBox.warning(self,'공유본 만들기',str(exc))
    def open_room(self):
        if self.sid:QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.store.folder(self.sid))))
    def open_latest(self):
        if not self.sid:return
        try:QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.store.current_location(self.sid))))
        except (OSError,ValueError) as exc:QMessageBox.warning(self,'현재 공유 폴더',str(exc))
    def open_history(self):
        if not self.sid:return
        try:self.store.current_location(self.sid);ShareHistoryDialog(self.store,self.sid,self).exec()
        except (OSError,ValueError) as exc:QMessageBox.warning(self,'공유 변경 이력',str(exc))

class ShareHistoryDialog(QDialog):
    def __init__(self,store,sid,parent=None):
        super().__init__(parent);self.store=store;self.sid=sid
        self.setWindowTitle('공유 변경 이력');self.resize(740,490);layout=QVBoxLayout(self)
        layout.addWidget(QLabel('공유 폴더 하나의 변경 이력입니다. 필요한 과거 버전만 별도로 꺼낼 수 있어요.'))
        split=QSplitter();layout.addWidget(split,1);self.versions=QListWidget();self.details=QListWidget();split.addWidget(self.versions);split.addWidget(self.details)
        self.versions.currentItemChanged.connect(self.show_version);self.export_button=QPushButton('선택한 공유본 내보내기');self.export_button.setObjectName('primary');self.export_button.clicked.connect(self.export);layout.addWidget(self.export_button)
        for r in store.revisions(sid):
            from datetime import datetime,timezone,timedelta
            stamp=datetime.fromisoformat(r['created_at']).astimezone(timezone(timedelta(hours=9))).strftime('%m-%d %H:%M')
            i=QListWidgetItem(f"v{r['number']:03d} · {stamp}"+(' · 직접 수정' if r['revision_type']=='manual' else ''));i.setData(ROLE,r['number']);self.versions.addItem(i)
        if self.versions.count():self.versions.setCurrentRow(0)
        else:self.export_button.setEnabled(False)
    def show_version(self,item,previous=None):
        self.details.clear()
        if not item:return
        changes=self.store.changes(self.sid,item.data(ROLE))
        for key,label in [('added','추가'),('changed','변경'),('removed','제외')]:
            for name in changes[key]:self.details.addItem(f'{label} · {name}')
        if not any(changes[k] for k in ('added','changed','removed')):self.details.addItem('내용 변화 없음')
        self.details.addItem('── 포함된 자료 ──')
        for name in changes['files']:self.details.addItem(name)
    def export(self):
        item=self.versions.currentItem()
        if not item:return
        destination=QFileDialog.getExistingDirectory(self,'이전 공유본을 내보낼 위치')
        if not destination:return
        try:path=self.store.export_revision(self.sid,item.data(ROLE),destination);QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))
        except (OSError,ValueError) as exc:QMessageBox.warning(self,'공유 이력 내보내기',str(exc))
