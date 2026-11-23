"""Interactive Library graph. Layout anchors never imply a stored relationship."""
from .document_view import DocumentView
from collections import defaultdict
from math import ceil, sqrt
from pathlib import Path

from .para_browser import KINDS, ParaBrowser
from PySide6.QtCore import Qt, QTimer, QUrl
from PySide6.QtGui import QColor, QFont, QPen, QPainter, QDesktopServices, QPixmap
from PySide6.QtWidgets import (QApplication, QWidget, QHBoxLayout, QVBoxLayout, QLabel, QPushButton,
    QGraphicsScene, QGraphicsView, QGraphicsItem, QListWidget,
    QListWidgetItem, QSplitter, QMessageBox,QDialog,QTextBrowser,QInputDialog,QMenu,
    QStackedWidget, QTreeWidget, QTreeWidgetItem)


PAGE_SIZE = 100
GRAPH_SPACES = 12
GRAPH_TOPICS = 24
GRAPH_FILES = 24


class Canvas(QGraphicsView):
    def node_at(self,event):
        position=event.position().toPoint() if hasattr(event,'position') else event.pos()
        item=self.itemAt(position)
        while item and item.data(0) is None:item=item.parentItem()
        return tuple(item.data(0)) if item else None

    def mouseMoveEvent(self,event):
        key=self.node_at(event)
        if not event.buttons():self.hover_node(key)
        super().mouseMoveEvent(event)

    def mousePressEvent(self,event):
        self.press_position=event.position().toPoint()
        self.press_node=self.node_at(event)
        super().mousePressEvent(event)

    def mouseReleaseEvent(self,event):
        key=self.node_at(event)
        super().mouseReleaseEvent(event)
        if (key and key==self.press_node and event.button()==Qt.MouseButton.LeftButton
                and (event.position().toPoint()-self.press_position).manhattanLength()
                < QApplication.startDragDistance()):
            self.activate_node(key)

    def contextMenuEvent(self,event):
        key=self.node_at(event)
        if key and key[0] in ('space','topic','record'):
            self.node_menu(key,event.globalPos())
            event.accept()
        else:
            super().contextMenuEvent(event)

    def wheelEvent(self,event):
        factor=1.2 if event.angleDelta().y()>0 else 1/1.2
        if .035 < self.transform().m11()*factor < 5:
            self.scale(factor,factor)
            self.hover_node(self.node_at(event))
        event.accept()


class ParaGraph(QWidget):
    def __init__(self,lib,parent):
        super().__init__(parent)
        self.lib=lib
        self.browser=ParaBrowser(lib.db)
        self.scope=None
        self.selected_key=None
        self.setFont(QFont('Malgun Gothic',10))
        self.setStyleSheet("QLabel {color:#3d394b} QListWidget {background:#f8f7fb;border:1px solid #dedbe6} QPushButton {padding:5px 10px}")
        layout=QVBoxLayout(self)
        bar=QHBoxLayout()
        layout.addLayout(bar)
        bar.addWidget(QLabel('Library   /   PARA'))
        graph_button=QPushButton('그래프')
        graph_button.clicked.connect(self.show_graph)
        bar.addWidget(graph_button)
        tree_button=QPushButton('프로젝트 트리')
        tree_button.clicked.connect(self.show_tree)
        bar.addWidget(tree_button)
        bar.addStretch()
        create=QPushButton('＋ 프로젝트')
        create.clicked.connect(self.create_project)
        bar.addWidget(create)
        self.topic_button=QPushButton('＋ 소주제')
        self.topic_button.clicked.connect(self.add_topic)
        bar.addWidget(self.topic_button)
        self.rename_button=QPushButton('공간 이름 변경')
        self.rename_button.clicked.connect(self.rename_project)
        bar.addWidget(self.rename_button)
        self.up=QPushButton('상위로')
        self.up.clicked.connect(self.go_up)
        bar.addWidget(self.up)
        reset=QPushButton('전체 보기')
        reset.clicked.connect(self.reset)
        bar.addWidget(reset)
        self.location=QLabel()
        self.location.setTextFormat(Qt.TextFormat.PlainText)
        layout.addWidget(self.location)
        self.stack=QStackedWidget()
        layout.addWidget(self.stack,1)
        split=QSplitter()
        self.stack.addWidget(split)
        self.scene=QGraphicsScene(self)
        self.view=Canvas(self.scene)
        self.view.setMouseTracking(True)
        self.view.hover_node=self.reveal
        self.view.activate_node=self.activate_node
        self.view.node_menu=self.node_menu
        self.view.setRenderHint(QPainter.RenderHint.Antialiasing)
        self.view.setDragMode(QGraphicsView.DragMode.ScrollHandDrag)
        self.view.setTransformationAnchor(QGraphicsView.ViewportAnchor.AnchorUnderMouse)
        self.view.setBackgroundBrush(QColor('#202027'))
        split.addWidget(self.view)
        side=QWidget()
        box=QVBoxLayout(side)
        self.heading=QLabel()
        self.heading.setTextFormat(Qt.TextFormat.PlainText)
        self.heading.setWordWrap(True)
        self.heading.setStyleSheet('font-size:17px;font-weight:bold;padding:8px')
        box.addWidget(self.heading)
        self.local=QPushButton('이 위치를 트리에서 보기')
        self.local.clicked.connect(self.show_tree)
        box.addWidget(self.local)
        self.links=QListWidget()
        self.links.itemClicked.connect(lambda item:self.select(item.data(256),True))
        box.addWidget(self.links)
        self.open_file=QPushButton('원본 파일 열기')
        self.open_file.clicked.connect(self.open_original)
        box.addWidget(self.open_file)
        split.addWidget(side)
        split.setSizes([850,260])
        self.tree=QTreeWidget()
        self.tree.setColumnCount(3)
        self.tree.setHeaderLabels(['프로젝트 및 파일','기록 수','수집한 폴더'])
        self.tree.setColumnWidth(0,450)
        self.tree.setUniformRowHeights(True)
        self.tree.itemExpanded.connect(self.populate_tree)
        self.tree.itemActivated.connect(self.activate_tree_item)
        self.tree.currentItemChanged.connect(self.tree_selection)
        self.tree.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.tree.customContextMenuRequested.connect(self.tree_menu)
        self.stack.addWidget(self.tree)
        self.scene.selectionChanged.connect(self.selection_changed)

    def reload(self):
        self.browser.context=None
        self.tree.clear()
        for kind in KINDS:
            self.tree_row(self.tree,('kind',kind),self.kind_name(kind),branch=True)
        pending=self.browser.pending_count()
        if pending:
            self.tree_row(self.tree,('pending',),'연결 대기',pending,branch=True)
        if self.scope and self.scope[0] in ('space','topic') and not self.browser.kind(self.scope[1]):
            self.scope=None
        if self.stack.currentWidget()==self.tree:
            self.sync_tree()
        else:
            self.render_graph()
        self.update_location()

    @staticmethod
    def kind_name(kind):
        return 'Resource' if kind=='Recource' else kind

    def space_name(self,space_id):
        row=self.lib.db.execute('SELECT name FROM para_space WHERE id=?',(space_id,)).fetchone()
        return row[0] if row else ''

    def trail(self,scope):
        if scope is None:return []
        if scope[0] in ('kind','pending'):return [scope]
        kind=self.browser.kind(scope[1])
        return [('kind',kind),('space',scope[1])] + ([scope] if scope[0]=='topic' else [])

    def scope_name(self,key):
        if key[0]=='kind':return self.kind_name(key[1])
        if key[0]=='space':return self.space_name(key[1])
        if key[0]=='topic':return key[2]
        return '연결 대기'

    def update_location(self):
        self.location.setText('PARA' + ''.join('  /  '+self.scope_name(k) for k in self.trail(self.scope)))
        self.up.setEnabled(self.scope is not None)
        kind=self.browser.kind(self.selected_key[1]) if self.selected_key and self.selected_key[0]=='space' else None
        self.topic_button.setEnabled(kind=='Project')
        self.rename_button.setEnabled(kind in ('Project','Area'))

    def reset(self):
        if self.stack.currentWidget()==self.tree:self.tree.collapseAll()
        self.open_scope(None)

    def go_up(self):
        trail=self.trail(self.scope)
        self.open_scope(trail[-2] if len(trail)>1 else None)

    def open_scope(self,key):
        self.scope=self.selected_key=key
        if self.stack.currentWidget()==self.tree:
            self.sync_tree()
        else:
            self.render_graph()
        self.update_location()

    def show_graph(self):
        if self.stack.currentWidget()!=self.tree:return
        self.stack.setCurrentIndex(0)
        self.render_graph()
        self.update_location()

    def show_tree(self):
        if self.stack.currentWidget()==self.tree:return
        self.stack.setCurrentWidget(self.tree)
        self.sync_tree()
        self.update_location()

    def render_graph(self):
        names={}
        colors={}
        neighbors=defaultdict(dict)
        edges={}
        groups=[]
        overflow=False

        def add(key,title,color,parent=None,reason='',proposed=False):
            names[key]=title
            colors[key]=color
            if parent is not None:
                edges[parent,key]=proposed
                neighbors[parent][key]=neighbors[key][parent]=('제안 · ' if proposed else '')+reason

        scope=self.scope
        if scope is None or scope[0]=='kind':
            kinds=[scope[1]] if scope else KINDS
            for kind in kinds:
                key=('kind',kind)
                add(key,self.kind_name(kind),KINDS[kind])
                rows=self.browser.spaces(kind,GRAPH_SPACES+1)
                overflow |= len(rows)>GRAPH_SPACES
                children=[]
                for row in rows[:GRAPH_SPACES]:
                    child=('space',row['id'])
                    add(child,f"{row['name']} · {row['total']:,}",KINDS[kind],key,'PARA 소속')
                    children.append(child)
                groups.append((key,children))
            if scope is None and (pending:=self.browser.pending_count()):
                key=('pending',)
                add(key,f'연결 대기 · {pending:,}','#c5a389')
                groups.append((key,[]))
        else:
            add(scope,self.scope_name(scope),'#88b6a6')
            children=[]
            if scope[0]=='space':
                rows=self.browser.topics(scope[1],GRAPH_TOPICS+1)
                overflow |= len(rows)>GRAPH_TOPICS
                for row in rows[:GRAPH_TOPICS]:
                    key=('topic',scope[1],row['name'])
                    add(key,f"{row['name']} · {row['total']:,}",'#88b6a6',scope,'소프로젝트')
                    children.append(key)
            visible_files=0
            for row in self.browser.records(scope):
                if not self.browser.graph_visible(row):
                    overflow=True
                    continue
                if visible_files==GRAPH_FILES:
                    overflow=True
                    break
                key=('record',row['id'])
                add(key,row['title'],'#b0adb9',scope,row['reason'],row['state']=='proposed')
                children.append(key)
                visible_files+=1
            groups.append((scope,children))
            for a,b,reason,state in self.browser.visible_relations(
                    [key[1] for key in children if key[0]=='record']):
                left,right=('record',a),('record',b)
                edges[left,right]=state=='proposed'
                neighbors[left][right]=neighbors[right][left]=reason or '관련 기록'

        self.names,self.neighbors=names,neighbors
        positions={}
        for group_index,(root,children) in enumerate(groups):
            columns=min(4,max(1,ceil(sqrt(len(children)))))
            left=group_index%2*900 if scope is None else 0
            top=group_index//2*340 if scope is None else 0
            positions[root]=(left+(columns-1)*105,top)
            for index,child in enumerate(children):
                positions[child]=(left+index%columns*210,top+80+index//columns*70)

        old_scene=self.scene
        self.scene=QGraphicsScene(self)
        self.view.setScene(self.scene)
        self.scene.selectionChanged.connect(self.selection_changed)
        old_scene.deleteLater()
        self.nodes={}
        self.lines={}
        self.label_state=None
        for (a,b),proposed in edges.items():
            pen=QPen(QColor('#777484'),1.25)
            if proposed:pen.setStyle(Qt.PenStyle.DashLine)
            self.lines[a,b]=self.scene.addLine(*positions[a],*positions[b],pen)
        for key,title in names.items():
            radius=14 if key[0]!='record' else 7
            dot=self.scene.addEllipse(-radius,-radius,2*radius,2*radius,QPen(Qt.PenStyle.NoPen),QColor(colors[key]))
            dot.setPos(*positions[key]);dot.setZValue(1);dot.setToolTip(title)
            dot.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIsSelectable)
            dot.setData(0,key);self.nodes[key]=dot
            caption=self.scene.addSimpleText(title if len(title)<=23 else title[:22]+'…')
            caption.setFont(QFont('Malgun Gothic',11))
            caption.setBrush(QColor('#e1dee9'));caption.setParentItem(dot)
            caption.setAcceptedMouseButtons(Qt.MouseButton.NoButton)
        self.local.setText('트리에서 전체 항목 보기' if overflow else '이 위치를 트리에서 보기')
        self.selected_key=self.selected_key if self.selected_key in names else scope
        self.describe(self.selected_key)
        self.fit()
        self.reveal(self.selected_key)
        QTimer.singleShot(0,self.fit)

    def fit(self):
        rect=self.scene.itemsBoundingRect().adjusted(-35,-35,35,35)
        self.view.setSceneRect(rect)
        self.view.fitInView(rect,Qt.AspectRatioMode.KeepAspectRatio)
        scale=self.view.transform().m11()
        if scale>1.5:self.view.scale(1.5/scale,1.5/scale)

    def selection_changed(self):
        items=self.scene.selectedItems()
        if not items:return
        key=tuple(items[0].data(0))
        self.selected_key=key
        self.describe(key)
        self.update_location()

    def describe(self,key):
        self.heading.setText(self.names.get(key,'프로젝트를 선택하세요'))
        self.open_file.setVisible(bool(key and key[0]=='record'))
        self.links.clear()
        if not key:return
        for other,reason in self.neighbors[key].items():
            self.link_row(other,self.names[other],reason)
        if key[0]=='record':
            for row in self.browser.record_scopes(key[1]):
                destination=('topic',row['id'],row['topic']) if row['topic'] else ('space',row['id'])
                if destination!=self.scope:
                    title=row['name']+(' / '+row['topic'] if row['topic'] else '')
                    self.link_row(destination,title,'함께 연결된 공간')

    def link_row(self,key,title,reason):
        row=QListWidgetItem(title+'\n'+reason)
        row.setData(256,key)
        self.links.addItem(row)

    def select(self,key,center=False):
        key=tuple(key)
        if key[0]!='record':
            self.open_scope(key)
            return
        if key not in getattr(self,'nodes',{}):
            rows=self.browser.record_scopes(key[1])
            if rows:
                row=rows[0]
                self.open_scope(('topic',row['id'],row['topic']) if row['topic'] else ('space',row['id']))
            else:
                self.open_scope(('pending',))
        if self.stack.currentWidget()!=self.tree and key in self.nodes:
            self.nodes[key].setSelected(True)
            if center:self.view.centerOn(self.nodes[key])
            self.reveal(key)

    def activate_node(self,key):
        if key[0]=='record':
            self.preview_record(key)
        elif key!=self.scope:
            self.open_scope(key)

    def tree_row(self,parent,key,title,count=None,branch=False):
        item=QTreeWidgetItem(parent,[title,'' if count is None else f'{count:,}'])
        item.setData(0,Qt.ItemDataRole.UserRole,key)
        if branch:item.setChildIndicatorPolicy(QTreeWidgetItem.ChildIndicatorPolicy.ShowIndicator)
        return item

    @staticmethod
    def tree_key(item):
        return tuple(item.data(0,Qt.ItemDataRole.UserRole)) if item else None

    def populate_tree(self,item):
        if item.data(0,Qt.ItemDataRole.UserRole+1):return
        key=self.tree_key(item)
        item.setData(0,Qt.ItemDataRole.UserRole+1,True)
        if key[0]=='kind':
            self.tree_page(item,key,'spaces')
        else:
            if key[0]=='space':self.tree_page(item,key,'topics')
            self.tree_page(item,key,'records')

    def tree_page(self,item,key,section,offset=0):
        if section=='spaces':
            rows=self.browser.spaces(key[1],PAGE_SIZE+1,offset)
            for row in rows[:PAGE_SIZE]:
                self.tree_row(item,('space',row['id']),row['name'],row['total'],branch=True)
        elif section=='topics':
            rows=self.browser.topics(key[1],PAGE_SIZE+1,offset)
            for row in rows[:PAGE_SIZE]:
                self.tree_row(item,('topic',key[1],row['name']),row['name'],row['total'],branch=True)
        else:
            rows=self.browser.records(key,PAGE_SIZE+1,offset).fetchall()
            for row in rows[:PAGE_SIZE]:
                path=row['repo_path']
                relative=path.split('/',1)[-1] if isinstance(path,str) and path else ''
                title=Path(relative).name or row['title']
                child=self.tree_row(item,('record',row['id']),title)
                if relative:
                    child.setToolTip(0,row['title']+'\n'+relative)
                    if '/' in relative:child.setText(2,relative.rsplit('/',1)[0])
        if not rows and not item.childCount():
            self.tree_row(item,('empty',),'표시할 항목 없음')
        if len(rows)>PAGE_SIZE:
            label={'spaces':'프로젝트 더 보기','topics':'소프로젝트 더 보기','records':'파일 더 보기'}[section]
            self.tree_row(item,('more',section,offset+PAGE_SIZE),label)

    def activate_tree_item(self,item,column):
        key=self.tree_key(item)
        if key[0]=='record':
            self.preview_record(key)
        elif key[0]=='more':
            parent=item.parent()
            parent.removeChild(item)
            self.tree_page(parent,self.tree_key(parent),key[1],key[2])

    def tree_selection(self,item,previous):
        key=self.tree_key(item)
        if key and key[0]=='record':
            self.scope=self.tree_key(item.parent())
            self.selected_key=key
        elif key and key[0] in ('kind','space','topic','pending'):
            self.scope=self.selected_key=key
        self.update_location()

    def sync_tree(self):
        parent=self.tree.invisibleRootItem()
        branch=None
        for key in self.trail(self.scope):
            section={'kind':None,'space':'spaces','topic':'topics','pending':None}[key[0]]
            while True:
                children=[parent.child(i) for i in range(parent.childCount())]
                branch=next((child for child in children if self.tree_key(child)==key),None)
                if branch:break
                more=next((child for child in children if self.tree_key(child)[:2]==('more',section)),None)
                if not more:break
                self.activate_tree_item(more,0)
            if not branch:break
            branch.setExpanded(True)
            self.populate_tree(branch)
            parent=branch
        if branch:
            for index in range(branch.childCount()):
                child=branch.child(index)
                if self.tree_key(child)==self.selected_key:
                    branch=child
                    break
        self.tree.setCurrentItem(branch)
        if branch:self.tree.scrollToItem(branch)

    def tree_menu(self,position):
        item=self.tree.itemAt(position)
        key=self.tree_key(item)
        if key and key[0] in ('space','topic','record'):
            self.node_menu(key,self.tree.viewport().mapToGlobal(position))

    def reveal(self,k):
        k=k or self.selected_key
        branch={k,*self.neighbors[k]} if k else set()
        state=(k,self.view.transform().m11())
        if self.label_state==state:return
        self.label_state=state
        candidates=[]
        occupied=[]
        for key,item in self.nodes.items():
            item.setOpacity(1 if not k or key in branch else .42)
            item.childItems()[0].hide()
            occupied.append(item.sceneBoundingRect())
            if key[0]!='record' or key in branch:
                candidates.append(key)
        gap=max(3,3/self.view.transform().m11())
        for key in sorted(candidates,key=lambda key:(key!=k,key not in branch,key[0]!='space')):
            dot=self.nodes[key]
            caption=dot.childItems()[0]
            bounds=caption.boundingRect()
            w,h=bounds.width(),bounds.height()
            r=dot.rect().width()/2+gap+1
            for x,y in ((-w/2,r),(-w/2,-r-h),(r,-h/2),(-r-w,-h/2),(r,r),(-r-w,r),(r,-r-h),(-r-w,-r-h)):
                rect=bounds.translated(dot.x()+x,dot.y()+y).adjusted(-gap,-gap,gap,gap)
                if any(rect.intersects(other) for other in occupied):continue
                caption.setPos(x,y)
                caption.show()
                occupied.append(rect)
                break
        for pair,line in self.lines.items():
            active=k in pair
            pen=line.pen()
            pen.setColor(QColor('#c3b1ff' if active else '#777484'))
            pen.setWidthF(2.2 if active else 1.25)
            line.setPen(pen)
            line.setOpacity(1 if active else .48 if k else .75)

    def create_project(self):
        name,ok=QInputDialog.getText(self,'프로젝트 추가','프로젝트 이름')
        if not ok or not name.strip():return
        criterion,ok=QInputDialog.getText(self,'프로젝트 추가','어떤 결과물을 위해 기록을 모으나요?')
        if not ok or not criterion.strip():return
        if self.name_exists(name):return
        pid=self.lib.project(name.strip(),criterion.strip())
        self.reload();self.select(('space',pid),True)

    def name_exists(self,name):
        if self.lib.db.execute("SELECT 1 FROM para_space WHERE name=? AND kind='Project'",(name.strip(),)).fetchone():
            QMessageBox.information(self,'이름 확인','이미 사용 중인 프로젝트 이름이에요.');return True
        return False

    def node_menu(self,key,position):
        if key[0]=='record':
            self.record_menu(key[1],position)
            return
        kind=self.browser.kind(key[1])
        if key[0]=='space' and kind not in ('Project','Area'):return
        if key[0]=='topic' and kind!='Project':return
        menu=QMenu(self)
        rename=menu.addAction('이름 변경')
        folder=self.lib.project_folder(key[1]) if key[0]=='space' and kind=='Project' else None
        open_folder=menu.addAction('작업 폴더 열기') if folder and folder.is_dir() else None
        action=menu.exec(position)
        if action==rename:
            self.select(key)
            if key[0]=='space':self.rename_project()
            else:self.rename_topic()
        elif open_folder and action==open_folder:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(folder)))

    def record_menu(self,record_id,position):
        links=self.lib.db.execute('''
            SELECT l.id,p.kind,p.name FROM para_link l JOIN para_space p ON p.id=l.para_space_id
            WHERE l.record_id=? AND l.state IN ('proposed','confirmed') ORDER BY p.kind,p.name
        ''',(record_id,)).fetchall()
        menu=QMenu(self)
        change=menu.addAction('이 기록의 PARA 연결 바꾸기')
        hold=menu.addAction('현재 연결을 보류')
        hold.setEnabled(bool(links))
        action=menu.exec(position)
        if action not in (change,hold):return
        if self.lib.db.execute("SELECT 1 FROM pc_managed_transfer WHERE record_id=? AND state='completed'",
                               (record_id,)).fetchone():
            QMessageBox.information(self,'이미 배치한 파일',
                '이 기록의 파일은 작업 공간에 배치됐습니다. 현재 위치와 그래프 연결을 함께 바꾸는 기능은 아직 준비 중입니다.')
            return
        old_id=None
        if len(links)==1:
            old_id=links[0]['id']
        elif len(links)>1:
            names=[row['kind']+' · '+row['name'] for row in links]
            old,ok=QInputDialog.getItem(self,'변경할 연결','어느 연결을 바꾸거나 보류할까요?',names,0,False)
            if not ok:return
            old_id=links[names.index(old)]['id']
        if action==hold:
            if old_id is None:return
            self.hold_record_link(record_id,old_id)
            return
        spaces=self.lib.db.execute("SELECT id,kind,name FROM para_space WHERE state<>'closed' ORDER BY kind,name").fetchall()
        names=[row['kind']+' · '+row['name'] for row in spaces]
        if not names:
            QMessageBox.information(self,'PARA 연결','먼저 Project 또는 다른 PARA 공간을 만들어 주세요.')
            return
        target,ok=QInputDialog.getItem(self,'연결할 공간','이 기록을 어디에 연결할까요?',names,0,False)
        if not ok:return
        self.change_record_link(record_id,old_id,spaces[names.index(target)]['id'])

    def hold_record_link(self,record_id,link_id):
        """Keep a questionable link in history while removing it from the graph."""
        with self.lib.db:
            self.lib.db.execute("UPDATE para_link SET state='rejected' WHERE id=? AND record_id=?",
                                (link_id,record_id))
        self.reload()

    def change_record_link(self,record_id,old_link_id,target_space_id):
        """Replace one active relation without disturbing other uses of this record."""
        from .core import uid
        with self.lib.db:
            if old_link_id:
                self.lib.db.execute("UPDATE para_link SET state='rejected' WHERE id=? AND record_id=?",
                                    (old_link_id,record_id))
            self.lib.db.execute('''
                INSERT INTO para_link(id,record_id,para_space_id,reason,state,created_by)
                VALUES (?,?,?,'사용자가 그래프에서 선택','confirmed','user')
                ON CONFLICT(record_id,para_space_id) DO UPDATE SET
                    reason=excluded.reason,state='confirmed',created_by='user'
            ''',(uid(),record_id,target_space_id))
        self.reload()
        row=next((row for row in self.browser.record_scopes(record_id) if row['id']==target_space_id),None)
        if row:
            scope=('topic',target_space_id,row['topic']) if row['topic'] else ('space',target_space_id)
            self.open_scope(scope)
        self.select(('record',record_id),True)

    def rename_project(self):
        key=self.selected_key
        if not key or key[0]!='space':return
        kind=self.browser.kind(key[1])
        current_name=self.space_name(key[1])
        name,ok=QInputDialog.getText(self,'공간 이름 변경','새 이름',text=current_name)
        if not ok or not name.strip() or name.strip()==current_name:return
        if self.lib.db.execute("SELECT 1 FROM para_space WHERE kind=? AND name=? AND id<>?",
                               (kind,name.strip(),key[1])).fetchone():
            QMessageBox.information(self,'이름 확인','이미 사용 중인 공간 이름이에요.');return
        folder=self.lib.project_folder(key[1]) if kind=='Project' else None
        with self.lib.db:
            if folder is not None and folder.exists():
                self.lib.db.execute("INSERT OR IGNORE INTO pc_setting VALUES (?,?)",('folder-name:'+key[1],folder.name))
            self.lib.db.execute('UPDATE para_space SET name=? WHERE id=?',(name.strip(),key[1]))
        self.reload()

    def rename_topic(self):
        key=self.selected_key
        if not key or key[0]!='topic':return
        if self.browser.kind(key[1])!='Project':return
        project_id,old_name=key[1],key[2]
        name,ok=QInputDialog.getText(self,'소프로젝트 이름 변경','새 이름',text=old_name)
        if not ok or not name.strip():return
        name=name.strip()
        if name==old_name:return
        if (self.lib.db.execute('SELECT 1 FROM pc_project_topic WHERE project_id=? AND name=?',(project_id,name)).fetchone()
                or self.lib.db.execute("""SELECT 1 FROM para_link l
                    LEFT JOIN pc_topic t ON t.record_id=l.record_id
                    LEFT JOIN pc_project_record_topic o ON o.project_id=l.para_space_id AND o.record_id=l.record_id
                    WHERE l.para_space_id=? AND COALESCE(o.name,t.name)=? LIMIT 1""",(project_id,name)).fetchone()):
            QMessageBox.information(self,'이름 확인','이 프로젝트에 이미 같은 이름의 소프로젝트가 있어요.')
            return
        with self.lib.db:
            self.lib.db.execute('INSERT INTO pc_project_topic(project_id,name) VALUES (?,?)',(project_id,name))
            self.lib.db.execute('DELETE FROM pc_project_topic WHERE project_id=? AND name=?',(project_id,old_name))
            self.lib.db.execute("""INSERT INTO pc_project_record_topic(project_id,record_id,name)
                SELECT l.para_space_id,l.record_id,? FROM para_link l
                LEFT JOIN pc_topic t ON t.record_id=l.record_id
                LEFT JOIN pc_project_record_topic o ON o.project_id=l.para_space_id AND o.record_id=l.record_id
                WHERE l.para_space_id=? AND l.state IN ('confirmed','proposed') AND COALESCE(o.name,t.name)=?
                ON CONFLICT(project_id,record_id) DO UPDATE SET name=excluded.name""",
                (name,project_id,old_name))
        self.scope=self.selected_key=('topic',project_id,name)
        self.reload()

    def add_topic(self):
        pid=self.selected_key[1]
        name,ok=QInputDialog.getText(self,'소주제 추가',self.space_name(pid)+' 안에 만들 소주제')
        if not ok or not name.strip():return
        with self.lib.db:self.lib.db.execute('INSERT OR IGNORE INTO pc_project_topic VALUES (?,?)',(pid,name.strip()))
        self.reload();self.select(('topic',pid,name.strip()),True)

    def preview_record(self,k):
        path=self.original_path(k[1])
        if path is None or not path.is_file():
            QMessageBox.information(self,'원본 파일','현재 원본 위치에서 파일을 찾을 수 없어요.');return
        dialog=QDialog(self)
        dialog.setWindowTitle('현재 원본 · '+path.name)
        dialog.resize(850,620)
        layout=QVBoxLayout(dialog)
        if path.suffix.lower() in ('.png','.jpg','.jpeg','.webp','.bmp'):
            picture=QLabel()
            picture.setPixmap(QPixmap(str(path)).scaled(810,540,Qt.AspectRatioMode.KeepAspectRatio,Qt.TransformationMode.SmoothTransformation))
            layout.addWidget(picture)
        elif path.suffix.lower() in ('.md','.txt','.py','.js','.json','.csv','.html','.htm','.markdown','.css','.ts','.sql'):
            text=QTextBrowser()
            try:
                with path.open(encoding='utf-8-sig',errors='replace') as stream:content=stream.read(200001)
                if path.suffix.lower() in ('.md','.markdown','.html','.htm'):
                    text=DocumentView(content[:200000]+('\n… 미리보기 일부' if len(content)>200000 else ''),path.suffix.lower() in ('.html','.htm'))
                else:text.setPlainText(content[:200000]+('\n… 미리보기 일부' if len(content)>200000 else ''))
            except OSError as exc:text.setPlainText(str(exc))
            layout.addWidget(text)
        else:
            layout.addWidget(QLabel('기본 프로그램에서 확인할 수 있는 파일입니다.'))
        open_button=QPushButton('기본 프로그램에서 원본 열기')
        open_button.clicked.connect(lambda:QDesktopServices.openUrl(QUrl.fromLocalFile(str(path))))
        layout.addWidget(open_button)
        dialog.exec()

    def original_path(self,record_id):
        if self.lib.db.execute('SELECT 1 FROM pc_setting WHERE key=?',('source:'+record_id,)).fetchone():
            source=self.lib.source(record_id)
            if source.get('path'):return Path(source['path'])
        return None

    def open_original(self):
        path=self.original_path(self.selected_key[1])
        if path is None or not path.is_file() or not QDesktopServices.openUrl(QUrl.fromLocalFile(str(path))):
            QMessageBox.information(self,'원본 파일','현재 원본 위치에서 파일을 열 수 없어요.')
