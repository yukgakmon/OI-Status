"""Project journal shown before the individual evidence records."""
import re
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QAbstractItemView, QListWidget, QListWidgetItem, QFrame, QHBoxLayout, QLabel, QPushButton,
                               QScrollArea, QVBoxLayout, QWidget)


def label(text):
    result = QLabel(text)
    result.setTextFormat(Qt.TextFormat.PlainText)
    result.setWordWrap(True)
    return result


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
            timeline=QListWidget()
            timeline.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
            timeline.setWordWrap(True)
            for rid in ids:
                item=QListWidgetItem(times[rid][1]+'   '+bodies[rid] if times else bodies[rid])
                item.setData(Qt.ItemDataRole.UserRole,rid)
                timeline.addItem(item)
            timeline.itemDoubleClicked.connect(lambda item:self.open_records([item.data(Qt.ItemDataRole.UserRole)]))
            section=QWidget()
            detail=QVBoxLayout(section)
            detail.addWidget(label('작업을 두 번 누르면 파일 변화를 볼 수 있어요.'))
            detail.addWidget(timeline)
            when=QPushButton('선택한 작업의 활동 날짜 입력')
            when.clicked.connect(lambda checked=False,t=timeline:self.set_date(t.currentItem().data(Qt.ItemDataRole.UserRole)) if t.currentItem() else None)
            detail.addWidget(when)
            if mode==2:
                save=QPushButton('선택한 작업으로 일지 쓰기')
                save.setEnabled(False)
                timeline.itemSelectionChanged.connect(lambda t=timeline,b=save:b.setEnabled(bool(t.selectedItems())))
                save.clicked.connect(lambda checked=False,t=timeline,n=name:self.compose(n,[i.data(Qt.ItemDataRole.UserRole) for i in t.selectedItems()]))
                detail.addWidget(save)
            box.addWidget(section)
            section.hide()
            heading.toggled.connect(section.setVisible)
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

    def action(self, layout, title, ids):
        button = QPushButton(title)
        button.clicked.connect(lambda checked=False: self.open_records(ids))
        layout.addWidget(button)
