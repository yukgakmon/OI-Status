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

    def render(self, groups, bodies, questions, proposals, times=None, mode=0):
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(18, 10, 18, 10)
        layout.setSpacing(12)
        layout.addWidget(label('최근 작업  /  프로젝트별 변화'))
        archive=QPushButton('저장한 일지 읽기')
        archive.clicked.connect(self.read_entries)
        layout.addWidget(archive)
        if mode==1 and bodies:
            write=QPushButton('모인 작업으로 하루 일지 쓰기')
            write.clicked.connect(lambda:self.compose('하루 일지',list(bodies)))
            layout.addWidget(write)
        for name, records in groups.items():
            if not records or name == '내 답변 필요':
                continue
            card = QFrame()
            card.setFrameShape(QFrame.Shape.StyledPanel)
            box = QVBoxLayout(card)
            heading = QPushButton(name+'  ▾')
            heading.setCheckable(True)
            font = heading.font()
            font.setPointSize(14)
            font.setBold(True)
            heading.setFont(font)
            box.addWidget(heading)
            ids = list(dict.fromkeys(rid for rid, _ in records))
            sentences = []
            for rid in ids:
                body = bodies[rid].strip()
                sentence = re.split(r'(?<=[.!?。])\s+|\n', body, maxsplit=1)[0]
                if sentence and sentence not in sentences:
                    sentences.append(sentence)
            if len(sentences)>1:
                box.addWidget(label('이전에  ·  '+sentences[-1]))
            box.addWidget(label('최근  ·  '+sentences[0] if sentences else '수집한 기록의 내용을 확인할 수 있어요.'))
            heading.setText(name+'   ›')
            heading.setCheckable(False)
            heading.clicked.connect(lambda checked=False,n=name,items=tuple(ids):
                self.project_timeline(n,items,bodies,times,mode,
                    lambda:self.render(groups,bodies,questions,proposals,times,mode)))
            row = QHBoxLayout()
            box.addLayout(row)
            self.action(row, f'변화 {len(ids)}건 보기', ids)
            suggested = [rid for rid in ids if (rid,name) in proposals]
            if suggested:
                self.action(row, f'연결 제안 {len(suggested)}건 검토', suggested)
            row.addStretch()
            layout.addWidget(card)
        for rid, title in groups.get('내 답변 필요', []):
            box = QVBoxLayout()
            layout.addLayout(box)
            box.addWidget(label('Supporter · '+title.split('\n')[0]))
            box.addWidget(label(questions[rid]))
            self.action(box, '변화를 보고 답하기', [rid])
        if not any(groups.values()):
            layout.addWidget(label('아직 표시할 변화가 없어요. 동의한 폴더에 자료가 쌓이면 이곳에서 볼 수 있어요.'))
        layout.addStretch()
        self.setWidget(page)

    def project_timeline(self,name,ids,bodies,times,mode,back):
        page=QWidget()
        layout=QVBoxLayout(page)
        previous=QPushButton('‹ 최근 작업 · 프로젝트 목록')
        previous.clicked.connect(back)
        layout.addWidget(previous)
        layout.addWidget(label(name+'  /  작업 타임라인'))
        tree=HistoryTree()
        tree.setHeaderLabels(['저장 시점과 작업','변화'])
        tree.setColumnWidth(0,300)
        tree.setAlternatingRowColors(True)
        tree.setUniformRowHeights(True)
        tree.setIndentation(22)
        tree.setStyleSheet("QTreeWidget::item {height:28px;} QTreeWidget::item:selected {background:#d4ece5;color:#183f35;}")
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
        tree.itemDoubleClicked.connect(lambda item,col:self.open_records([item.data(0,role)]) if item.parent() else None)
        layout.addWidget(label('저장 시점을 펼치고 작업을 두 번 누르면 파일 변화를 볼 수 있어요.'))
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
        self.setWidget(page)

    def action(self, layout, title, ids):
        button = QPushButton(title)
        button.clicked.connect(lambda checked=False: self.open_records(ids))
        layout.addWidget(button)
