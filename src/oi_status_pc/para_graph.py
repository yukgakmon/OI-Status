"""Interactive Library graph. Layout anchors never imply a stored relationship."""
from .document_view import DocumentView
from collections import defaultdict
from functools import lru_cache
from math import cos, sin, tau, ceil, sqrt
from pathlib import Path

from PySide6.QtCore import Qt, QTimer, QUrl
from PySide6.QtGui import QColor, QFont, QPen, QPainter, QDesktopServices, QPixmap
from PySide6.QtWidgets import (QWidget, QHBoxLayout, QVBoxLayout, QLabel, QPushButton,
    QGraphicsScene, QGraphicsView, QGraphicsEllipseItem, QGraphicsItem, QListWidget,
    QListWidgetItem, QSplitter, QMessageBox,QDialog,QTextBrowser,QInputDialog,QMenu)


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

    def mouseReleaseEvent(self,event):
        key=self.node_at(event)
        super().mouseReleaseEvent(event)
        if key and key[0]=='record' and event.button()==Qt.MouseButton.LeftButton:
            self.preview_record(key)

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
        self.selected_key=None
        self.setFont(QFont('Malgun Gothic',10))
        self.setStyleSheet("QLabel {color:#3d394b} QListWidget {background:#f8f7fb;border:1px solid #dedbe6} QPushButton {padding:5px 10px}")
        layout=QVBoxLayout(self)
        bar=QHBoxLayout()
        layout.addLayout(bar)
        bar.addWidget(QLabel('Library   /   PARA 그래프'))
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
        reset=QPushButton('전체 보기')
        reset.clicked.connect(self.reset)
        bar.addWidget(reset)
        split=QSplitter()
        layout.addWidget(split,1)
        self.scene=QGraphicsScene(self)
        self.view=Canvas(self.scene)
        self.view.setMouseTracking(True)
        self.view.hover_node=self.reveal
        self.view.preview_record=self.preview_record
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
        self.local=QPushButton('이 노드 주변만 보기')
        self.local.clicked.connect(self.focus_local)
        box.addWidget(self.local)
        self.links=QListWidget()
        self.links.itemClicked.connect(lambda item:self.select(item.data(256),True))
        box.addWidget(self.links)
        self.open_file=QPushButton('원본 파일 열기')
        self.open_file.clicked.connect(self.open_original)
        box.addWidget(self.open_file)
        split.addWidget(side)
        split.setSizes([850,260])
        layout.addWidget(QLabel('프로젝트에 마우스를 올려 소주제 보기   ·   파일 클릭으로 원본 보기   ·   휠 확대·축소'))
        self.scene.selectionChanged.connect(self.selection_changed)

    def reload(self):
        previous=self.selected_key
        names={}
        colors={}
        edges={}
        children=defaultdict(list)
        def node(key,title,color):
            names[key]=title
            colors[key]=color
        def edge(a,b,reason,proposed=False):
            if a==b:return
            old=edges.get((a,b))
            if not old or old[1]:edges[a,b]=(reason,proposed)
            if b not in children[a]:children[a].append(b)
        palette={'Project':'#a99beb','Area':'#81adca','Recource':'#d4ad7e','Archive':'#9a96a6'}
        roots=[]
        for kind,color in palette.items():
            key=('kind',kind);roots.append(key);node(key,'Resource' if kind=='Recource' else kind,color)
        for sid,kind,name in self.lib.db.execute('SELECT id,kind,name FROM para_space ORDER BY name'):
            key=('space',sid);node(key,name,palette[kind]);edge(('kind',kind),key,'PARA 소속')
        for sid,name in self.lib.db.execute('SELECT project_id,name FROM pc_project_topic'):
            key=('topic',sid,name);node(key,name,'#88b6a6');edge(('space',sid),key,'소주제')
        for rid,title in self.lib.db.execute('SELECT id,title FROM record ORDER BY created_at'):
            node(('record',rid),title,'#b0adb9')
        for sid,rid,state,reason,topic in self.lib.db.execute("""SELECT l.para_space_id,l.record_id,l.state,l.reason,COALESCE(o.name,t.name)
            FROM para_link l LEFT JOIN pc_topic t ON t.record_id=l.record_id
            LEFT JOIN pc_project_record_topic o ON o.project_id=l.para_space_id AND o.record_id=l.record_id
            WHERE l.state IN ('confirmed','proposed')"""):
            parent=('space',sid)
            if topic:
                key=('topic',sid,topic);node(key,topic,'#88b6a6')
                edge(parent,key,'소주제',state=='proposed');parent=key
            edge(parent,('record',rid),reason,state=='proposed')
        hierarchy={k:list(v) for k,v in children.items()}
        self.hierarchy=hierarchy
        for a,b,reason,state in self.lib.db.execute("SELECT from_record_id,to_record_id,reason,state FROM record_relation WHERE state IN ('confirmed','proposed')"):
            edge(('record',a),('record',b),reason or '관련 기록',state=='proposed')
        self.names=names;self.neighbors=defaultdict(dict)
        positions={}
        @lru_cache(None)
        def weight(k):
            return sum(weight(i) for i in hierarchy.get(k,[])) or 1
        radii=[max(140,weight(root)*18) for root in roots]
        for index,root in enumerate(roots):
            radius=radii[index]
            cx=0 if index%2==0 else max(radii[::2])+max(radii[1::2])+160
            cy=0 if index<2 else max(radii[:2])+max(radii[2:])+120
            def place(k,start,end,depth):
                angle=(start+end)/2
                positions.setdefault(k,(cx+cos(angle)*depth*radius/3,cy+sin(angle)*depth*radius/3))
                cursor=start
                for child in hierarchy.get(k,[]):
                    span=(end-start)*weight(child)/weight(k)
                    place(child,cursor,cursor+span,depth+1);cursor+=span
            place(root,-tau/2,tau/2,0)
        missing=[k for k in names if k not in positions]
        
        columns=max(1,ceil(sqrt(len(missing))))
        y=max(y for x,y in positions.values())+120
        for i,k in enumerate(missing):positions[k]=(200+i%columns*175,y+i//columns*75)
        # Relax the initial layout around actual links. Bound pairwise work on large vaults.
        if len(positions)<=180:
            anchors=positions.copy()
            keys=list(positions)
            for _ in range(55):
                motion={k:[0.,0.] for k in keys}
                for index,k in enumerate(keys):
                    x,y=positions[k]
                    for peer in keys[index+1:]:
                        dx=x-positions[peer][0];dy=y-positions[peer][1]
                        dist=max(1.,sqrt(dx*dx+dy*dy))
                        force=min(8.,30000/(dist*dist))/dist
                        for axis,step in enumerate((dx*force,dy*force)):
                            motion[k][axis]+=step;motion[peer][axis]-=step
                for a,b in edges:
                    dx=positions[b][0]-positions[a][0];dy=positions[b][1]-positions[a][1]
                    pull=.06*(1-100/max(1.,sqrt(dx*dx+dy*dy)))
                    for axis,step in enumerate((dx*pull,dy*pull)):
                        motion[a][axis]+=step;motion[b][axis]-=step
                for k,(x,y) in list(positions.items()):
                    positions[k]=(x+motion[k][0]+.025*(anchors[k][0]-x),
                                  y+motion[k][1]+.025*(anchors[k][1]-y))
        old_scene=self.scene
        self.scene=QGraphicsScene(self)
        self.view.setScene(self.scene)
        self.scene.selectionChanged.connect(self.selection_changed)
        old_scene.deleteLater()
        self.scene.blockSignals(True)
        self.nodes={};self.lines={}
        self.label_state=None
        self.pending_label=None
        if missing:
            caption=self.scene.addSimpleText('PARA 연결 대기 · '+str(len(missing))+'건')
            caption.setBrush(QColor('#b6b3c1'));caption.setPos(165,y-46)
            self.pending_label=caption
        for (a,b),(reason,proposed) in edges.items():
            self.neighbors[a][b]=self.neighbors[b][a]=('제안 · ' if proposed else '')+reason
            pen=QPen(QColor('#777484'),1.25)
            if proposed:pen.setStyle(Qt.PenStyle.DashLine)
            self.lines[a,b]=self.scene.addLine(*positions[a],*positions[b],pen)
        for k,title in names.items():
            radius=min(20,7+sqrt(len(self.neighbors[k]))*2)+(4 if k[0]=='kind' else 0)
            dot=self.scene.addEllipse(-radius,-radius,2*radius,2*radius,QPen(Qt.PenStyle.NoPen),QColor(colors[k]))
            dot.setPos(*positions[k]);dot.setZValue(1);dot.setToolTip(title)
            dot.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIsSelectable)
            dot.setData(0,k);self.nodes[k]=dot
            caption=self.scene.addSimpleText(title if len(title)<=19 else title[:18]+'…')
            caption.setFont(QFont('Malgun Gothic',11))
            caption.setBrush(QColor('#e1dee9'));caption.setParentItem(dot);caption.setPos(-caption.boundingRect().width()/2,radius+2)
            caption.setAcceptedMouseButtons(Qt.MouseButton.NoButton)
        self.scene.blockSignals(False)
        self.reset()
        if previous in names:self.select(previous)
        QTimer.singleShot(0,self.fit)

    def fit(self):
        rect=self.scene.itemsBoundingRect().adjusted(-30,-30,30,30)
        self.view.setSceneRect(rect)
        self.view.fitInView(rect,Qt.AspectRatioMode.KeepAspectRatio)

    def reset(self):
        self.label_state=None
        self.scene.clearSelection()
        if self.pending_label:self.pending_label.show()
        for item in [*self.nodes.values(),*self.lines.values()]:
            item.show();item.setOpacity(1)
        self.topic_button.setEnabled(False);self.rename_button.setEnabled(False)
        self.selected_key=None
        self.local_keys=None
        self.branch=set()
        self.reveal(None)
        self.heading.setText('노드를 선택하세요')
        self.local.setEnabled(False);self.links.clear();self.open_file.hide();self.fit()

    def selection_changed(self):
        selected=self.scene.selectedItems()
        if selected:self.select(tuple(selected[0].data(0)))

    def select(self,k,center=False):
        self.label_state=None
        k=tuple(k)
        self.local_keys=None
        if self.pending_label:self.pending_label.show()
        self.selected_key=k
        project=k[0]=='space' and ('kind','Project') in self.neighbors[k]
        area=k[0]=='space' and ('kind','Area') in self.neighbors[k]
        self.topic_button.setEnabled(project);self.rename_button.setEnabled(project or area)
        near=self.neighbors[k]
        for key,item in self.nodes.items():
            item.show();item.setOpacity(1 if key==k or key in near else .28)
        for pair,line in self.lines.items():
            line.show();line.setOpacity(1 if k in pair else .15)
        self.heading.setText(self.names[k])
        self.local.setEnabled(True);self.open_file.setVisible(k[0]=='record')
        self.links.clear()
        for other,reason in near.items():
            row=QListWidgetItem(self.names[other]+'\n'+reason);row.setData(256,other);self.links.addItem(row)
        if center:self.view.centerOn(self.nodes[k])
        self.reveal(k)

    def reveal(self,k):
        k=k or self.selected_key
        branch={k,*self.neighbors[k]} if k else set()
        visible=self.local_keys
        state=(k,frozenset(visible) if visible is not None else None,self.view.transform().m11())
        if self.label_state==state:return
        self.label_state=state
        candidates=[]
        occupied=[]
        if self.pending_label and visible is None:
            occupied.append(self.pending_label.sceneBoundingRect())
        for key,item in self.nodes.items():
            item.setVisible(visible is None or key in visible)
            item.setOpacity(1 if not k or key in branch else .42)
            item.childItems()[0].hide()
            if item.isVisible():
                occupied.append(item.sceneBoundingRect())
                if key[0] in ('kind','space') or key in branch:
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
            line.setVisible(visible is None or all(endpoint in visible for endpoint in pair))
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
        if key[0]=='space' and not any(('kind', kind) in self.neighbors[key] for kind in ('Project','Area')):return
        if key[0]=='topic' and ('kind','Project') not in self.neighbors[('space',key[1])]:return
        menu=QMenu(self)
        rename=menu.addAction('이름 변경')
        if menu.exec(position)==rename:
            self.select(key)
            if key[0]=='space':self.rename_project()
            else:self.rename_topic()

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
        self.select(('record',record_id),True)

    def rename_project(self):
        key=self.selected_key
        if not key or key[0]!='space':return
        kind='Project' if ('kind','Project') in self.neighbors[key] else 'Area'
        name,ok=QInputDialog.getText(self,'공간 이름 변경','새 이름',text=self.names[key])
        if not ok or not name.strip() or name.strip()==self.names[key]:return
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
        if ('kind','Project') not in self.neighbors[('space',key[1])]:return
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
        self.reload()
        self.select(('topic',project_id,name),True)

    def add_topic(self):
        pid=self.selected_key[1]
        name,ok=QInputDialog.getText(self,'소주제 추가',self.names[self.selected_key]+' 안에 만들 소주제')
        if not ok or not name.strip():return
        with self.lib.db:self.lib.db.execute('INSERT OR IGNORE INTO pc_project_topic VALUES (?,?)',(pid,name.strip()))
        self.reload();self.select(('topic',pid,name.strip()),True)

    def preview_record(self,k):
        path=Path(self.lib.source(k[1])['path'])
        if not path.is_file():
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

    def focus_local(self):
        k=self.selected_key
        self.local_keys={k,*self.neighbors[k]}
        self.reveal(k)
        if self.pending_label:self.pending_label.hide()
        rect=self.nodes[k].sceneBoundingRect()
        for key,item in self.nodes.items():
            item.setVisible(key==k or key in self.neighbors[k])
            if item.isVisible():rect=rect.united(item.mapRectToScene(item.childrenBoundingRect().united(item.boundingRect())))
        for pair,line in self.lines.items():line.setVisible(k in pair)
        self.view.fitInView(rect.adjusted(-70,-70,70,70),Qt.AspectRatioMode.KeepAspectRatio)

    def open_original(self):
        path=Path(self.lib.source(self.selected_key[1])['path'])
        if not path.is_file() or not QDesktopServices.openUrl(QUrl.fromLocalFile(str(path))):
            QMessageBox.information(self,'원본 파일','현재 원본 위치에서 파일을 열 수 없어요.')
