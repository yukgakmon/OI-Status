"""Project journal shown before the individual evidence records."""
import re
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QFrame, QHBoxLayout, QLabel, QPushButton,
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

    def render(self, groups, bodies, questions, proposals, times=None):
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(18, 10, 18, 10)
        layout.setSpacing(12)
        layout.addWidget(label('최근 작업 일지 · 프로젝트별 흐름' if times is not None else '이 저장 시점에 확인한 변화'))
        for name, records in groups.items():
            if not records or name == '내 답변 필요':
                continue
            card = QFrame()
            card.setFrameShape(QFrame.Shape.StyledPanel)
            box = QVBoxLayout(card)
            heading = label(name)
            font = heading.font()
            font.setPointSize(14)
            font.setBold(True)
            heading.setFont(font)
            box.addWidget(heading)
            ids = list(dict.fromkeys(rid for rid, _ in records))
            sentences = []
            entries = {}
            for rid in ids:
                body = bodies[rid].strip()
                sentence = re.split(r'(?<=[.!?。])\s+|\n', body, maxsplit=1)[0]
                if sentence and sentence not in sentences:
                    sentences.append(sentence)
                if times is not None and sentence:
                    entries.setdefault(times[rid], []).append(sentence)
            if entries:
                for (_,stamp), lines in entries.items():
                    box.addWidget(label(stamp+'  ·  '+' '.join(dict.fromkeys(lines))))
            else:
                box.addWidget(label(' '.join(sentences[:2]) or '수집한 기록의 내용을 확인할 수 있어요.'))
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
