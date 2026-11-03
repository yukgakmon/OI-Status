"""Project journal shown before the individual evidence records."""
import re
from PySide6.QtCore import Qt
from PySide6.QtGui import QColor,QPen
from PySide6.QtWidgets import (QAbstractItemView, QListWidget, QListWidgetItem, QTreeWidget, QTreeWidgetItem, QFrame, QHBoxLayout, QLabel, QPushButton,
                               QScrollArea, QVBoxLayout, QWidget)


def label(text):
    result = QLabel(text)
    result.setTextFormat(Qt.TextFormat.PlainText)
    result.setWordWrap(True)
    return result


class HistoryTree(QTreeWidget):
    def drawRow(self,painter,option,index):
        super().drawRow(painter,option,index)
        painter.save()
        rect=option.rect
        painter.setPen(QPen(QColor('#73a99a'),2))
        painter.drawLine(4,rect.top(),4,rect.bottom()+1)
        if not index.parent().isValid():
            painter.setBrush(QColor('#226953'))
            painter.drawEllipse(1,rect.center().y()-3,6,6)
        painter.restore()


class JournalOverview(QScrollArea):
    def __init__(self, open_records):
        super().__init__()
        self.open_records = open_records
        self.setWidgetResizable(True)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setStyleSheet("""
            QScrollArea {background:#f2f5f3;border:0}
            QFrame#projectCard {background:#ffffff;border:1px solid #d9e5de;border-radius:8px}
            QPushButton {text-align:left;padding:5px 7px}
            QPushButton#projectName {background:#e2f1ea;color:#174735;border:0;border-radius:4px;font-weight:bold}
        """)

    def render(self, groups, bodies, questions, proposals, times=None, mode=0, limit=4):
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(18, 10, 18, 10)
        layout.setSpacing(12)
        layout.addWidget(label('최근 작업  /  프로젝트별 변화'))
        waiting=groups.get('내 답변 필요', [])
        if waiting:
            rid,title=waiting[0]
            layout.addWidget(label(f'Supporter 질문 {len(waiting)}건 · '+title.split('\n')[0]))
            layout.addWidget(label(questions[rid]))
            self.action(layout,'변화를 보고 답하기',[rid])
            if len(waiting)>1:
                self.action(layout,f'질문 전체 {len(waiting)}건 보기',[key for key,_ in waiting])
        priority=QVBoxLayout()
        layout.addLayout(priority)
        archive=QPushButton('저장한 일지 읽기')
        archive.clicked.connect(self.read_entries)
        layout.addWidget(archive)
        if mode==1 and bodies:
            write=QPushButton('모인 작업으로 하루 일지 쓰기')
            write.clicked.connect(lambda:self.compose('하루 일지',list(bodies)))
            layout.addWidget(write)
        rank={rid:i for i,rid in enumerate(bodies)}
        unlinked='아직 연결되지 않은 변화'
        projects=sorted(((name,records) for name,records in groups.items() if records and name not in ('내 답변 필요',unlinked)),
                        key=lambda pair:min(rank[rid] for rid,_ in pair[1]))
        cards=[(unlinked,groups[unlinked])] if groups.get(unlinked) else []
        initial=None
        for name, records in cards+projects[:limit]:
            card = QFrame()
            card.setObjectName('projectCard')
            card.setFrameShape(QFrame.Shape.StyledPanel)
            box = QVBoxLayout(card)
            heading = QPushButton(name+'  ▾')
            heading.setObjectName('projectName')
            heading.setCheckable(True)
            font = heading.font()
            font.setPointSize(14)
            font.setBold(True)
            heading.setFont(font)
            box.addWidget(heading)
            ids = list(dict.fromkeys(rid for rid, _ in records))
            if initial is None:initial=(name,ids)
            by_topic={}
            for rid in ids:
                key=('topic',self.topics[rid]) if self.topics.get(rid) else ('file',self.file_paths[rid])
                by_topic.setdefault(key,[]).append(rid)
            for (kind,key),evidence in list(by_topic.items())[:2]:
                latest=evidence[0]
                sentence=re.split(r'(?<=[.!?。])\s+|\n',bodies[latest].strip(),maxsplit=1)[0]
                title=key if kind=='topic' else self.file_names[latest]
                summary=QPushButton(title+'  ·  '+(sentence[:100]+'…' if len(sentence)>100 else sentence))
                summary.setToolTip(sentence+'\n관련 변화 보기')
                summary.clicked.connect(lambda checked=False,items=tuple(evidence):self.open_records(items))
                box.addWidget(summary)
            if len(by_topic)>2:
                box.addWidget(label(f'프로젝트 타임라인에 다른 변화 {len(by_topic)-2}개'))
            heading.setText(name+'   ›')
            heading.setCheckable(False)
            heading.clicked.connect(lambda checked=False,n=name,items=tuple(ids):
                self.project_timeline(n,items,bodies,times,mode,
                    lambda:self.render(groups,bodies,questions,proposals,times,mode,limit)))
            row = QHBoxLayout()
            box.addLayout(row)
            self.action(row, f'변화 {len(ids)}건 보기', ids)
            suggested = [rid for rid in ids if (rid,name) in proposals]
            if suggested:
                self.action(row, f'연결 제안 {len(suggested)}건 검토', suggested)
            row.addStretch()
            (priority if name==unlinked else layout).addWidget(card)
        if len(projects)>limit:
            more=QPushButton(f'이전 작업 더 보기 · 남은 묶음 {len(projects)-limit}개')
            more.clicked.connect(lambda:self.render(groups,bodies,questions,proposals,times,mode,limit+4))
            layout.addWidget(more)
        if not any(groups.values()):
            layout.addWidget(label('아직 표시할 변화가 없어요. 동의한 폴더에 자료가 쌓이면 이곳에서 볼 수 있어요.'))
        layout.addStretch()
        self.setWidget(page)
        if initial:
            self.project_timeline(*initial,bodies,times,mode,None)
        else:
            self.show_timeline(label('프로젝트에 연결된 변화가 여기에 표시돼요.'))

    def show_timeline(self,page):
        while self.timeline_layout.count():
            old=self.timeline_layout.takeAt(0).widget()
            old.hide()
            old.deleteLater()
        self.timeline_layout.addWidget(page)

    def project_timeline(self,name,ids,bodies,times,mode,back):
        page=QWidget()
        layout=QVBoxLayout(page)
        self.close_detail()
        layout.addWidget(label('작업 타임라인'))
        title=label(name)
        title.setStyleSheet('font-size:21px;font-weight:bold;color:#215341;padding:4px 0')
        layout.addWidget(title)
        tree=HistoryTree()
        tree.setHeaderLabels(['저장 시점과 작업','변화'])
        tree.setColumnWidth(0,206)
        tree.setAlternatingRowColors(True)
        tree.setUniformRowHeights(True)
        tree.setIndentation(22)
        tree.setStyleSheet("QTreeWidget {background:white;alternate-background-color:#f5f8f6;border:1px solid #d9e5de} QHeaderView::section {background:#eaf0ed;border:0;padding:6px;color:#325446} QTreeWidget::item {height:34px;} QTreeWidget::item:selected {background:#d4ece5;color:#183f35;}")
        layout.addWidget(tree,1)
        batches={}
        role=Qt.ItemDataRole.UserRole
        for rid in ids:
            capture,stamp=times[rid]
            if capture not in batches:
                node=QTreeWidgetItem(tree,['●  '+stamp,''])
                node.setForeground(0,Qt.GlobalColor.darkCyan)
                batches[capture]=node
            node=batches[capture]
            description=bodies[rid].strip()
            child=QTreeWidgetItem(node,[self.file_names.get(rid,'작업'),description.splitlines()[0] if description else '수집한 변화'])
            child.setToolTip(1,description)
            child.setData(0,role,rid)
            if mode==2:
                node.setFlags(node.flags() | Qt.ItemFlag.ItemIsAutoTristate | Qt.ItemFlag.ItemIsUserCheckable)
                child.setCheckState(0,Qt.CheckState.Unchecked)
            node.setText(1,f'{node.childCount()}건 · '+node.child(0).text(1))
        if batches:next(iter(batches.values())).setExpanded(True)
        tree.itemClicked.connect(lambda item,col:self.open_records([item.data(0,role)]) if item.parent() else None)
        layout.addWidget(label('파일을 선택하면 오른쪽에 변경 내용이 열려요.'))
        date_button=QPushButton('작업 날짜 입력')
        date_button.setEnabled(False)
        tree.currentItemChanged.connect(lambda item,old:date_button.setEnabled(bool(item and item.parent())))
        date_button.clicked.connect(lambda:self.set_date(tree.currentItem().data(0,role)))
        layout.addWidget(date_button)
        if mode==2:
            save=QPushButton()
            def selected():
                return [node.child(i).data(0,role) for node in batches.values()
                        for i in range(node.childCount()) if node.child(i).checkState(0)==Qt.CheckState.Checked]
            def update():
                count=len(selected())
                save.setText(f'선택한 작업 {count}건으로 일지 쓰기')
                save.setEnabled(bool(count))
            tree.itemChanged.connect(update)
            save.clicked.connect(lambda:self.compose(name,selected()))
            update()
            layout.addWidget(save)
        self.show_timeline(page)

    def action(self, layout, title, ids):
        button = QPushButton(title)
        button.clicked.connect(lambda checked=False: self.open_records(ids))
        layout.addWidget(button)
