# SPDX-License-Identifier: GPL-3.0-only
import json
from html import escape
from pathlib import Path
from PySide6.QtCore import Qt,QThread,Signal
from PySide6.QtGui import QColor,QPen,QDesktopServices,QShortcut,QKeySequence,QFont
from PySide6.QtCore import QUrl
from PySide6.QtWidgets import (QWidget,QVBoxLayout,QHBoxLayout,QSplitter,QComboBox,QPushButton,QLineEdit,QTextBrowser,QTreeWidget,QTreeWidgetItem,QAbstractItemView,QGraphicsView,QGraphicsScene,QGraphicsItem,QMenu,QFileDialog,QInputDialog,QMessageBox,QListWidget,QListWidgetItem,QLabel)
from . import retrieval
from .core import uid

class SearchTask(QThread):
    done=Signal(object,str)
    def __init__(self,home,history,parent,share_title=None,share_context=None):
        super().__init__(parent);self.home=home;self.history=history;self.share_title=share_title;self.share_context=share_context
    def run(self):
        try:self.done.emit(retrieval.retrieve(self.home,self.history,share_title=self.share_title,share_context=self.share_context) if self.share_title is not None else retrieval.retrieve(self.home,self.history),'')
        except Exception as exc:self.done.emit(None,str(exc))

class SearchGraph(QGraphicsView):
    opened=Signal(str)
    def mouseDoubleClickEvent(self,event):
        item=self.itemAt(event.position().toPoint())
        while item and not item.data(0):item=item.parentItem()
        if item and item.data(0):self.opened.emit(item.data(0))
        super().mouseDoubleClickEvent(event)
    def wheelEvent(self,event):
        factor=1.15 if event.angleDelta().y()>0 else 1/1.15
        if .15 < self.transform().m11()*factor < 4:self.scale(factor,factor)
        event.accept()

class RetrievalPanel(QWidget):
    def __init__(self,lib):
        super().__init__();self.lib=lib;retrieval.initialize(lib);self.task=None;self.syncing=False
        self.setFont(QFont('Malgun Gothic',10))
        self.sid='';self.state={'turns':[],'basket':[]};self.nodes={}
        outer=QVBoxLayout(self);bar=QHBoxLayout();outer.addLayout(bar)
        self.room_title=QLabel('자료찾기');bar.addWidget(self.room_title)
        split=QSplitter();outer.addWidget(split,1)
        sidebar=QWidget();sl=QVBoxLayout(sidebar);split.addWidget(sidebar)
        self.new_button=QPushButton('＋ 새 채팅');self.new_button.clicked.connect(self.new);sl.addWidget(self.new_button)
        sl.addWidget(QLabel('보관된 자료찾기 대화'))
        self.sessions=QListWidget();sl.addWidget(self.sessions)
        self.sessions.currentRowChanged.connect(self.load)
        left=QWidget();ll=QVBoxLayout(left);split.addWidget(left)
        self.chat=QTextBrowser();ll.addWidget(self.chat)
        self.turns=QComboBox();self.turns.currentIndexChanged.connect(self.render_result);ll.addWidget(self.turns)
        self.input=QLineEdit();self.input.setPlaceholderText('어떤 자료가 필요한가요?');self.input.returnPressed.connect(self.ask);ll.addWidget(self.input)
        self.send=QPushButton('자료 찾아줘');self.send.clicked.connect(self.ask);ll.addWidget(self.send)
        self.context_lookup=QPushButton('내 작업 맥락·Resource 찾기');ll.addWidget(self.context_lookup)
        middle=QSplitter(Qt.Orientation.Vertical);split.addWidget(middle)
        self.scene=QGraphicsScene();self.graph=SearchGraph(self.scene);self.graph.setBackgroundBrush(QColor('#202027'));self.graph.setDragMode(QGraphicsView.DragMode.ScrollHandDrag);middle.addWidget(self.graph)
        self.tree=QTreeWidget();self.tree.setHeaderLabels(['이번 요청의 자료','추천 근거']);self.tree.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection);middle.addWidget(self.tree)
        middle.setSizes([700,300])
        middle.setStretchFactor(0,1)
        middle.setStretchFactor(1,1)
        self.tree.itemSelectionChanged.connect(self.tree_selection);self.scene.selectionChanged.connect(self.graph_selection)
        self.tree.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu);self.tree.customContextMenuRequested.connect(self.tree_menu)
        self.graph.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu);self.graph.customContextMenuRequested.connect(self.graph_menu)
        right=QWidget();rl=QVBoxLayout(right);split.addWidget(right)
        self.content=QTextBrowser();rl.addWidget(self.content,2)
        original=QPushButton('선택한 버전 원본 열기');original.clicked.connect(self.open_original);rl.addWidget(original)
        self.basket=QListWidget();self.basket.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection);rl.addWidget(self.basket,1)
        remove=QPushButton('장바구니에서 제거');remove.clicked.connect(self.remove);rl.addWidget(remove)
        export=QPushButton('자료만 내보내기');export.clicked.connect(self.export);rl.addWidget(export)
        project=QPushButton('새 Project에 활용');project.clicked.connect(self.project);rl.addWidget(project)
        self.mode=QPushButton('이동 모드');self.mode.setCheckable(True);self.mode.toggled.connect(self.set_selection_mode);bar.addWidget(self.mode)
        self.mode.setToolTip('Ctrl+Shift+E · 이동 / 내보내기 선택 모드 전환')
        shortcut=QShortcut(QKeySequence('Ctrl+Shift+E'),self);shortcut.activated.connect(self.mode.toggle)
        for title,panel in [('대화 목록',sidebar),('자료 목록',self.tree),('자료 상세·선택 자료',right)]:
            button=QPushButton(title);button.setCheckable(True);button.toggled.connect(panel.setVisible);bar.addWidget(button);panel.hide()
        self.detail_panel=right
        self.graph.opened.connect(self.show_detail)
        fresh=QPushButton('＋ 새 채팅');fresh.clicked.connect(self.new);bar.addWidget(fresh)
        self.graph.setTransformationAnchor(QGraphicsView.ViewportAnchor.AnchorUnderMouse)
        self.set_selection_mode(False)
        split.setSizes([180,330,800,300]);self.reload_sessions()
        if self.sessions.count():self.sessions.setCurrentRow(0)
        else:self.new()

    def set_selection_mode(self,enabled):
        self.mode.setText('내보내기 선택 모드' if enabled else '이동 모드')
        self.graph.setDragMode(QGraphicsView.DragMode.RubberBandDrag if enabled else QGraphicsView.DragMode.ScrollHandDrag)
        self.graph.setToolTip('드래그로 범위 선택 · Ctrl+클릭으로 추가 선택 · 우클릭으로 담기' if enabled else '드래그로 이동 · 휠로 확대 · 파일을 두 번 눌러 상세 보기')

    def show_detail(self,rid):
        self.preview(rid)
        from PySide6.QtWidgets import QDialog
        dialog=QDialog(self);dialog.setWindowTitle('자료 상세');dialog.resize(850,650)
        layout=QVBoxLayout(dialog);content=QTextBrowser();content.setHtml(self.content.toHtml());layout.addWidget(content)
        original=QPushButton('원본 열기');original.clicked.connect(self.open_original);layout.addWidget(original)
        dialog.exec()

    def reload_sessions(self):
        self.sessions.blockSignals(True);self.sessions.clear()
        for r in self.lib.db.execute('SELECT id,title FROM pc_search_session ORDER BY rowid DESC'):
            item=QListWidgetItem(r['title']);item.setData(Qt.ItemDataRole.UserRole,r['id']);self.sessions.addItem(item)
        self.sessions.blockSignals(False)
    def select_session(self,sid):
        for i in range(self.sessions.count()):
            if self.sessions.item(i).data(Qt.ItemDataRole.UserRole)==sid:self.sessions.setCurrentRow(i);return
    def new(self):
        if self.task and self.task.isRunning():return
        self.sid=uid();self.state={'turns':[],'basket':[]};self.input.clear();self.persist();self.show_state();self.input.setFocus()
    def persist(self):
        title=next((t['text'][:60] for t in self.state['turns'] if t['role']=='user'),'새 대화')
        retrieval.save(self.lib,self.sid,title,self.state)
        self.reload_sessions();self.sessions.blockSignals(True);self.select_session(self.sid);self.sessions.blockSignals(False)
        self.room_title.setText(title)
    def load(self):
        if self.task and self.task.isRunning():return
        item=self.sessions.currentItem()
        if item is None:return
        sid=item.data(Qt.ItemDataRole.UserRole)
        row=self.lib.db.execute('SELECT payload FROM pc_search_session WHERE id=?',(sid,)).fetchone()
        if row:self.sid=sid;self.state=json.loads(row[0]);self.input.clear();self.room_title.setText(item.text());self.show_state()
    def ask(self):
        text=self.input.text().strip()
        if not text or (self.task and self.task.isRunning()):return
        consent=self.lib.db.execute("SELECT value FROM pc_setting WHERE key='codex_auto_consent'").fetchone()
        if not consent or consent[0]!='yes':
            if QMessageBox.question(self,'Codex 자료찾기','Library의 기록과 원본을 Codex로 전달해 찾을까요?')!=QMessageBox.StandardButton.Yes:return
        self.state['turns'].append({'role':'user','text':text});self.persist();self.show_state();self.input.clear();self.send.setEnabled(False);self.sessions.setEnabled(False);self.send.setText('기록과 근거를 확인하고 있어요…')
        self.task=SearchTask(self.lib.home,list(self.state['turns']),self);self.task.done.connect(self.finished);self.task.start()
        self.new_button.setEnabled(False)
    def finished(self,result,error):
        self.send.setEnabled(True);self.sessions.setEnabled(True);self.send.setText('자료 찾아줘')
        self.new_button.setEnabled(True)
        self.state['turns'].append({'role':'assistant','text':error or result['answer'],'result':result or {'results':[]},'failed':bool(error)})
        self.persist();self.show_state()
    def show_state(self):
        self.chat.setHtml(''.join('<p><b>'+('나' if t['role']=='user' else '자료찾기')+'</b><br>'+escape(t['text']).replace('\n','<br>')+'</p>' for t in self.state['turns']))
        self.turns.blockSignals(True);self.turns.clear()
        for i,t in enumerate(self.state['turns']):
            if 'result' in t:self.turns.addItem(f'답변 {i//2+1} · '+t['text'][:25],i)
        self.turns.setCurrentIndex(self.turns.count()-1);self.turns.blockSignals(False);self.render_result();self.render_basket()
    def render_result(self):
        self.current_record=None
        self.syncing=True;self.tree.clear();self.scene.clear();self.nodes={};self.content.clear()
        idx=self.turns.currentData();results=self.state['turns'][idx]['result']['results'] if idx is not None else []
        groups={};self.results={r['record_id']:r for r in results}
        for r in results:groups.setdefault(r['group'],[]).append(r)
        y=0
        for group,rows in groups.items():
            places=set()
            for row in rows:
                places.update(x[0] for x in self.lib.db.execute("SELECT p.name FROM para_link l JOIN para_space p ON p.id=l.para_space_id WHERE l.record_id=? AND l.state!='rejected'",(row['record_id'],)))
            context=self.scene.addText('Library 연결: '+(', '.join(sorted(places)) or '미연결'))
            context.setDefaultTextColor(QColor('#aaaabb'));context.setPos(0,y);y+=35
            parent=QTreeWidgetItem(self.tree,[group,'기존 Library 연결'])
            heading=self.scene.addText(group);heading.setDefaultTextColor(QColor('#b7e9d5'));heading.setPos(0,y)
            for row in rows:
                rid=row['record_id'];record=self.lib.db.execute('SELECT title FROM record WHERE id=?',(rid,)).fetchone()
                if not record:continue
                title=record[0];child=QTreeWidgetItem(parent,[title,row['reason']]);child.setData(0,Qt.ItemDataRole.UserRole,rid)
                dot=self.scene.addEllipse(0,0,14,14,QPen(QColor('#79c5ac')),QColor('#79c5ac'));dot.setPos(220,y+8);dot.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIsSelectable);dot.setData(0,rid);dot.setToolTip(title+'\n'+row['reason']);self.nodes[rid]=dot
                line=self.scene.addLine(140,heading.y()+15,220,y+15,QPen(QColor('#586b65')));line.setToolTip(row['reason'])
                label=self.scene.addText(title[:38]);label.setDefaultTextColor(QColor('white'));label.setPos(245,y);label.setParentItem(dot);label.setPos(25,-8);y+=55
            y+=30
        self.tree.expandAll();self.tree.resizeColumnToContents(0);self.syncing=False
        if self.nodes:self.graph.fitInView(self.scene.itemsBoundingRect().adjusted(-30,-30,30,30),Qt.AspectRatioMode.KeepAspectRatio)
    def selected(self):return [i.data(0,Qt.ItemDataRole.UserRole) for i in self.tree.selectedItems() if i.data(0,Qt.ItemDataRole.UserRole)]
    def tree_selection(self):
        if self.syncing:return
        self.syncing=True;ids=self.selected()
        for rid,node in self.nodes.items():node.setSelected(rid in ids)
        self.syncing=False
        if ids:self.preview(ids[0])
    def graph_selection(self):
        if self.syncing:return
        ids={i.data(0) for i in self.scene.selectedItems()};self.syncing=True
        for p in range(self.tree.topLevelItemCount()):
            parent=self.tree.topLevelItem(p)
            for j in range(parent.childCount()):parent.child(j).setSelected(parent.child(j).data(0,Qt.ItemDataRole.UserRole) in ids)
        self.syncing=False
        if ids:self.preview(next(iter(ids)))
    def tree_menu(self,pos):
        item=self.tree.itemAt(pos)
        if item and not item.isSelected():self.tree.clearSelection();item.setSelected(True)
        self.menu(self.tree.viewport().mapToGlobal(pos))
    def graph_menu(self,pos):
        if not self.mode.isChecked():return
        item=self.graph.itemAt(pos)
        while item and not item.data(0):item=item.parentItem()
        if item and not item.isSelected():self.scene.clearSelection();item.setSelected(True)
        self.menu(self.graph.viewport().mapToGlobal(pos))
    def menu(self,pos):
        if not self.selected():return
        menu=QMenu(self);action=menu.addAction('내보내기에 담기')
        if menu.exec(pos)==action:
            for rid in self.selected():
                if rid not in self.state['basket']:self.state['basket'].append(rid)
            self.persist();self.render_basket()
    def preview(self,rid):
        self.current_record=rid
        from .mcp_server import CapturedLibrary
        try:
            source,data=CapturedLibrary(self.lib.home).data(rid)
            record=self.lib.db.execute('SELECT title,body FROM record WHERE id=?',(rid,)).fetchone()
            links=[x[0] for x in self.lib.db.execute("SELECT p.name FROM para_link l JOIN para_space p ON p.id=l.para_space_id WHERE l.record_id=? AND l.state!='rejected'",(rid,))]
            header=f"# {record['title']}\n\n{record['body']}\n\n연결: {', '.join(links)}\n\n버전: {source['commit']}\n\n추천 근거: {self.results.get(rid,{}).get('reason','')}\n\n---\n"
            suffix=Path(source['path']).suffix.lower()
            self.content.setMarkdown(header+(data.decode('utf-8','replace')[:100000] if suffix in ('.md','.txt','.py','.csv','.json','.html') else '이 형식은 현재 원본 앱에서 확인하세요.'))
        except Exception as exc:self.content.setPlainText(str(exc))
    def open_original(self):
        rid=getattr(self,'current_record',None)
        if not rid:return
        try:
            from .mcp_server import CapturedLibrary
            source,data=CapturedLibrary(self.lib.home).data(rid)
            folder=self.lib.home/'preview'/rid;folder.mkdir(parents=True,exist_ok=True)
            target=folder/Path(source['path']).name;target.write_bytes(data)
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(target)))
        except Exception as exc:QMessageBox.warning(self,'원본 열기 실패',str(exc))
    def render_basket(self):
        self.basket.clear()
        for rid in self.state['basket']:
            s=self.lib.source(rid);self.basket.addItem(Path(s['path']).name+' · '+s['commit'][:8]);self.basket.item(self.basket.count()-1).setData(Qt.ItemDataRole.UserRole,rid)
    def remove(self):
        ids={i.data(Qt.ItemDataRole.UserRole) for i in self.basket.selectedItems()};self.state['basket']=[r for r in self.state['basket'] if r not in ids];self.persist();self.render_basket()
    def export(self):
        if not self.state['basket']:return
        folder=QFileDialog.getExistingDirectory(self,'자료를 내보낼 위치')
        if not folder:return
        try:
            dest=Path(folder)/('OI_자료_'+uid()[:8]);dest.mkdir()
            from .mcp_server import CapturedLibrary
            reader=CapturedLibrary(self.lib.home)
            for rid in self.state['basket']:
                s,data=reader.data(rid);target=dest/rid/Path(s['path']).name;target.parent.mkdir();target.write_bytes(data)
            self.lib.export(self.state['basket'],'자료찾기에서 선택',dest/'출처와맥락.md');QDesktopServices.openUrl(QUrl.fromLocalFile(str(dest)))
        except Exception as exc:QMessageBox.warning(self,'내보내기 실패',str(exc))
    def project(self):
        if not self.state['basket']:return
        name,ok=QInputDialog.getText(self,'새 Project','이 자료로 무엇을 만들까요?')
        if not ok or not name.strip():return
        pid=self.lib.project(name.strip(),name.strip())
        for rid in self.state['basket']:self.lib.link(rid,pid,'자료찾기에서 새 작업에 활용')
        if QMessageBox.question(self,'작업 폴더','선택한 원본을 모은 AI 작업 폴더도 만들까요?')==QMessageBox.StandardButton.Yes:
            try:QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.lib.workspace(pid))))
            except Exception as exc:QMessageBox.warning(self,'폴더 생성 실패',str(exc))
