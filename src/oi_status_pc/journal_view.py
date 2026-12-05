# SPDX-License-Identifier: GPL-3.0-only
"""Project journal shown before the individual evidence records."""
from PySide6.QtCore import Qt,QPointF,QRectF
from PySide6.QtGui import QColor,QPen,QPainter,QPolygonF,QFont
from PySide6.QtWidgets import (QAbstractItemView, QListWidget, QListWidgetItem, QTreeWidget, QTreeWidgetItem, QFrame, QHBoxLayout, QLabel, QPushButton,
                               QScrollArea, QVBoxLayout, QWidget,QComboBox)


def label(text):
    result = QLabel(text)
    result.setTextFormat(Qt.TextFormat.PlainText)
    result.setWordWrap(True)
    return result


CHANGE_CATEGORIES = ('자료 확보','탐색·해석','방향·결정','실행·산출','검토·피드백','재활용')


class ChangeTiles(QWidget):
    def __init__(self, counts):
        super().__init__()
        self.counts=counts
        self.setMinimumHeight(204)
        self.setToolTip('같은 저장 시점·소주제의 파일을 한 작업으로 셉니다. 한 작업이 여러 분류에 포함될 수 있습니다.')

    def paintEvent(self,event):
        painter=QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        gap=8
        width=min(190,(self.width()-gap*4)/3)
        height=92
        left=(self.width()-(width*3+gap*2))/2
        for index,name in enumerate(CHANGE_CATEGORIES):
            total,recent=self.counts.get(name,(0,0))
            x=left+(index%3)*(width+gap)
            y=4+(index//3)*(height+gap)
            polygon=QPolygonF([QPointF(x+14,y),QPointF(x+width-14,y),QPointF(x+width,y+height/2),
                               QPointF(x+width-14,y+height),QPointF(x+14,y+height),QPointF(x,y+height/2)])
            painter.setPen(QPen(QColor('#58a985' if recent else '#d4dfd8'),1.5))
            painter.setBrush(QColor('#e0f3e8' if recent else '#f4f7f5'))
            painter.drawPolygon(polygon)
            painter.setPen(QColor('#174735' if recent else '#6a7770'))
            painter.setFont(QFont('Malgun Gothic',9,QFont.Weight.DemiBold))
            painter.drawText(QRectF(x+9,y+13,width-18,29),Qt.AlignmentFlag.AlignCenter,name)
            painter.setFont(QFont('Malgun Gothic',11,QFont.Weight.Bold))
            painter.drawText(QRectF(x+9,y+43,width-18,25),Qt.AlignmentFlag.AlignCenter,f'+{recent}' if recent else '—')
            painter.setFont(QFont('Malgun Gothic',8))
            painter.drawText(QRectF(x+9,y+69,width-18,17),Qt.AlignmentFlag.AlignCenter,f'누적 {total}')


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
        self.setAlignment(Qt.AlignmentFlag.AlignHCenter)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setStyleSheet("""
            QScrollArea {background:#f2f5f3;border:0}
            QFrame#projectCard {background:#ffffff;border:1px solid #d9e5de;border-radius:14px}
            QPushButton {text-align:left;padding:10px 14px;border:1px solid #cfe2d8;border-radius:8px;background:#f5faf7;color:#174735;font-weight:600} QPushButton:hover {background:#e3f1e9}
            QPushButton#projectName {background:#e2f1ea;color:#174735;border:0;border-radius:4px;font-weight:bold}
        """)

    def render(self, groups, bodies, questions, proposals, times=None, mode=0, limit=4):
        page = QWidget()
        page.setMaximumWidth(850)
        layout = QVBoxLayout(page)
        layout.setContentsMargins(28, 32, 28, 32)
        layout.setSpacing(22)
        title=label('최근 작업')
        title.setStyleSheet('font-size:24px;font-weight:bold')
        layout.addWidget(title)
        variant=QComboBox();variant.addItems(['카테고리','기록 제목','카테고리 + 기록 제목','소주제 + 카테고리'])
        variant.setCurrentIndex(getattr(self,'variant',0));layout.addWidget(variant)
        def change_variant(index):
            self.variant=index;self.render(groups,bodies,questions,proposals,times,mode,limit)
        variant.currentIndexChanged.connect(change_variant)
        waiting=list(questions)
        if waiting:
            layout.addWidget(label(f'내가 보태면 되는 맥락 · {len(waiting)}건'))
            for rid in waiting[:3]:
                card=QFrame();card.setObjectName('projectCard')
                box=QVBoxLayout(card)
                box.addWidget(label(self.file_names.get(rid,'이전 작업')))
                prompt=label(questions[rid]);box.addWidget(prompt)
                self.action(box,'변화를 보며 답하기',[rid],self.open_questions)
                layout.addWidget(card)
            if len(waiting)>3:
                self.action(layout,f'나머지 질문 {len(waiting)-3}건',waiting[3:],self.open_questions)
        section=label('이번에 달라진 일')
        section.setStyleSheet('font-size:16px;font-weight:600;color:#537064')
        layout.addWidget(section)
        rank={rid:i for i,rid in enumerate(bodies)}
        projects=sorted(((name,records) for name,records in groups.items()
                         if records and name!='내 답변 필요'),
                        key=lambda pair:min(rank.get(rid,999999) for rid,_ in pair[1]))
        for name,records in projects[:limit]:
            ids=list(dict.fromkeys(rid for rid,_ in records))
            card=QFrame();card.setObjectName('projectCard')
            box=QVBoxLayout(card);box.setContentsMargins(18,16,18,16);box.setSpacing(10)
            heading=label(name);heading.setStyleSheet('font-size:18px;font-weight:bold')
            box.addWidget(heading)
            total,recent=getattr(self,'work_units',{}).get(name,(0,0))
            if total:
                change=label(f'작업 변화 {total}개  ·  이번 수집 +{recent}개')
                change.setStyleSheet('color:#28765d;font-size:13px;font-weight:600')
                box.addWidget(change)
            box.addWidget(ChangeTiles(getattr(self,'category_units',{}).get(name,{})))
            categories=getattr(self,'categories',{})
            badges=list(dict.fromkeys(categories.get(rid,'') for rid in ids if categories.get(rid,'')))
            style=getattr(self,'variant',0)
            rows=[]
            for rid,title in records:
                category=categories.get(rid,'') or '변화 확인'
                topic=getattr(self,'topics',{}).get(rid,'')
                text=category if style==0 else title if style==1 else category+' · '+title if style==2 else (topic+' · ' if topic else '')+category
                if text not in rows:rows.append(text)
            for text in rows[:5]:box.addWidget(label('• '+text))
            if len(rows)>5:box.addWidget(label(f'외 {len(rows)-5}개 변화'))
            files={self.file_paths.get(rid,rid) for rid in ids}
            button=QPushButton(f'관련 파일 {len(files)}개 · 작업 흐름 보기')
            def open_timeline(checked=False,n=name,items=tuple(ids)):
                scroll=self.verticalScrollBar().value()
                def back():
                    self.show_home()
                    self.verticalScrollBar().setValue(scroll)
                self.project_timeline(n,items,bodies,times,mode,back)
            button.clicked.connect(open_timeline);box.addWidget(button)
            layout.addWidget(card)
        if len(projects)>limit:
            more=QPushButton(f'작업 더 보기 · {len(projects)-limit}개')
            more.clicked.connect(lambda:self.render(groups,bodies,questions,proposals,times,mode,limit+4))
            layout.addWidget(more)
        if not projects:layout.addWidget(label('최근 수집에서 표시할 작업이 없어요. 이전 작업은 작업 이력에서 볼 수 있어요.'))
        layout.addStretch()
        self.setWidget(page)
        self.show_home()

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
        previous=QPushButton('‹ 최근 작업')
        previous.clicked.connect(back or self.show_home)
        layout.addWidget(previous)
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
            child=QTreeWidgetItem(node,[self.file_names.get(rid,'작업'),(description.splitlines()[0][:70]+'…' if len(description.splitlines()[0])>70 else description.splitlines()[0]) if description else '변경'])
            child.setToolTip(1,description)
            child.setData(0,role,rid)
            if mode==2:
                node.setFlags(node.flags() | Qt.ItemFlag.ItemIsAutoTristate | Qt.ItemFlag.ItemIsUserCheckable)
                child.setCheckState(0,Qt.CheckState.Unchecked)
            node.setText(1,f'{node.childCount()}건')
        if batches:next(iter(batches.values())).setExpanded(True)
        tree.itemClicked.connect(lambda item,col:self.open_records([item.data(0,role)]) if item.parent() else None)
        date_button=QPushButton('작업 날짜 입력')
        date_button.setEnabled(False)
        tree.currentItemChanged.connect(lambda item,old:date_button.setEnabled(bool(item and item.parent())))
        date_button.clicked.connect(lambda:self.set_date(tree.currentItem().data(0,role)))
        layout.addWidget(date_button)
        if mode==2:
            layout.addWidget(label('① 함께 남길 작업을 체크하세요.   ② 아래 버튼으로 일지를 작성하세요.'))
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
        self.hide()
        self.timeline_layout.parentWidget().show()

    def action(self, layout, title, ids, callback=None):
        button = QPushButton(title)
        button.clicked.connect(lambda checked=False: (callback or self.open_records)(ids))
        layout.addWidget(button)
