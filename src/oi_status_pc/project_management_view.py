# SPDX-License-Identifier: GPL-3.0-only
"""One Project at a time: connected records, working files, tasks, and journal."""

import json
from pathlib import Path

from PySide6.QtCore import QDate, Qt, QUrl, QStandardPaths, QThread, Signal, QSize, QRect
from PySide6.QtGui import QDesktopServices, QFont, QColor, QPen, QBrush
from PySide6.QtWidgets import (
    QAbstractItemView, QCheckBox, QComboBox, QDateEdit, QDialog, QFileDialog, QFileSystemModel, QHBoxLayout, QInputDialog,
    QLabel, QLineEdit, QListWidget, QListWidgetItem, QMessageBox, QPushButton,
    QSplitter, QStackedWidget, QTabWidget, QTextEdit, QTreeView, QVBoxLayout, QWidget,
    QStyledItemDelegate, QStyle, QMenu, QScrollArea,
)

from .project_management import ProjectManagement, work_day
from .project_workspace import ProjectWorkspace, TEMPLATES
from .manual_work import create_requested, import_reference, ai_reference_categories, role_folder
from .continuation_view import WorkProductDialog, SharePanel, FileHistoryDialog


ROW_SUBTITLE = int(Qt.ItemDataRole.UserRole) + 1


class WorkspaceRowDelegate(QStyledItemDelegate):
    def __init__(self, parent, kind):
        super().__init__(parent)
        self.kind = kind

    def sizeHint(self, option, index):
        return QSize(option.rect.width(), 68 if index.data(ROW_SUBTITLE) else 44)

    def paint(self, painter, option, index):
        painter.save()
        area = option.rect.adjusted(3, 2, -3, -2)
        selected = bool(option.state & QStyle.StateFlag.State_Selected)
        hover = bool(option.state & QStyle.StateFlag.State_MouseOver)
        painter.setRenderHint(painter.RenderHint.Antialiasing)
        painter.setPen(QPen(QColor('#bccfc8' if selected else '#e6e6df')))
        painter.setBrush(QBrush(QColor('#e6f0ec' if selected else '#f6f8f5' if hover else '#ffffff')))
        painter.drawRoundedRect(area, 8, 8)
        is_entry = index.data(Qt.ItemDataRole.UserRole) is not None
        x = area.left() + 16
        if self.kind == 'project' and is_entry:
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QBrush(QColor('#426c61')))
            painter.drawRoundedRect(QRect(x, area.center().y()-15, 4, 30), 2, 2)
            x += 13
        width=max(1,area.right()-x-33)
        title=str(index.data(Qt.ItemDataRole.DisplayRole) or '')
        subtitle=str(index.data(ROW_SUBTITLE) or '')
        font=QFont(option.font); font.setPointSizeF(11); font.setWeight(QFont.Weight.DemiBold if is_entry else QFont.Weight.Normal)
        painter.setFont(font); painter.setPen(QColor('#263c35' if is_entry else '#626e67'))
        align=Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft
        title_rect=QRect(x,area.top()+7,width,27) if subtitle else QRect(x,area.top(),width,area.height())
        painter.drawText(title_rect,align,painter.fontMetrics().elidedText(title,Qt.TextElideMode.ElideRight,width))
        if subtitle:
            font.setPointSizeF(9); font.setWeight(QFont.Weight.Normal); painter.setFont(font); painter.setPen(QColor('#65736c'))
            painter.drawText(QRect(x,area.top()+34,width,19),align,painter.fontMetrics().elidedText(subtitle,Qt.TextElideMode.ElideRight,width))
        if is_entry:
            painter.setPen(QColor('#7d8b84'))
            painter.drawText(QRect(area.right()-25,area.top(),20,area.height()),Qt.AlignmentFlag.AlignCenter,'›')
        painter.restore()


class WorkspaceFileModel(QFileSystemModel):
    def headerData(self, section, orientation, role=Qt.ItemDataRole.DisplayRole):
        if orientation==Qt.Orientation.Horizontal and role==Qt.ItemDataRole.DisplayRole and 0<=section<4:
            return ('이름','크기','종류','수정 날짜')[section]
        return super().headerData(section,orientation,role)


class ProjectStartDialog(QDialog):
    """Two short prompts, with the internal template decided on the next screen."""
    def __init__(self,parent=None):
        super().__init__(parent)
        self.setWindowTitle('새 프로젝트'); self.resize(560,350)
        layout=QVBoxLayout(self); layout.setContentsMargins(24,22,24,22); layout.setSpacing(14)
        self.step_label=QLabel(); self.step_label.setObjectName('muted'); layout.addWidget(self.step_label)
        self.steps=QStackedWidget(); layout.addWidget(self.steps,1)
        first=QWidget(); page=QVBoxLayout(first); page.setContentsMargins(0,0,0,0)
        title=QLabel('어떤 일을 시작할까요?'); title.setStyleSheet('font-size:24px;font-weight:600;'); page.addWidget(title)
        note=QLabel('하고 싶은 일을 편하게 알려주세요.'); note.setObjectName('muted'); page.addWidget(note)
        self.project_input=QLineEdit(); self.project_input.setMinimumHeight(44); self.project_input.setPlaceholderText('예: 유튜브 영상 제작, 데이터베이스 시험 준비')
        page.addWidget(self.project_input); page.addStretch(1); self.steps.addWidget(first)
        second=QWidget(); page=QVBoxLayout(second); page.setContentsMargins(0,0,0,0)
        title=QLabel('왜 이 일을 하려고 하나요?'); title.setStyleSheet('font-size:24px;font-weight:600;'); page.addWidget(title)
        note=QLabel('이유를 알면 지금의 목표에 알맞은 작업 환경을 준비할 수 있어요.'); note.setWordWrap(True); note.setObjectName('muted'); page.addWidget(note)
        self.intent_input=QTextEdit(); self.intent_input.setPlaceholderText('짧게 이야기해도 괜찮아요.'); page.addWidget(self.intent_input,1); self.steps.addWidget(second)
        actions=QHBoxLayout()
        self.back_button=QPushButton('이전'); self.back_button.setObjectName('quiet'); self.back_button.clicked.connect(lambda:self.steps.setCurrentIndex(0)); actions.addWidget(self.back_button)
        actions.addStretch(1)
        cancel=QPushButton('취소'); cancel.setObjectName('quiet'); cancel.clicked.connect(self.reject); actions.addWidget(cancel)
        self.next_button=QPushButton('다음'); self.next_button.setObjectName('primary'); self.next_button.clicked.connect(self.advance); actions.addWidget(self.next_button)
        layout.addLayout(actions)
        self.project_input.textChanged.connect(self.refresh)
        self.project_input.returnPressed.connect(self.advance)
        self.intent_input.textChanged.connect(self.refresh)
        self.steps.currentChanged.connect(self.refresh)
        self.refresh(); self.project_input.setFocus()

    def refresh(self):
        first=self.steps.currentIndex()==0
        self.step_label.setText('프로젝트 시작  ·  '+('1 / 2' if first else '2 / 2'))
        self.back_button.setVisible(not first)
        self.next_button.setText('다음' if first else '작업 환경 준비')
        text=self.project_input.text() if first else self.intent_input.toPlainText()
        self.next_button.setEnabled(bool(text.strip()))

    def advance(self):
        if not self.next_button.isEnabled():return
        if self.steps.currentIndex()==0:
            self.steps.setCurrentIndex(1); self.intent_input.setFocus()
        elif self.project_input.text().strip() and self.intent_input.toPlainText().strip():
            self.accept()


class ProjectPlanWorker(QThread):
    result=Signal(object)
    def __init__(self,payload,parent=None):
        super().__init__(parent); self.payload=payload
    def run(self):
        try:self.result.emit(ProjectWorkspace.ai_plan(self.payload))
        except Exception as e:self.result.emit(e)


class ReferenceImportWorker(QThread):
    result=Signal(str)
    def __init__(self,home,pid,project,template,names,use_ai,parent=None):
        super().__init__(parent); self.home,self.pid,self.project,self.template,self.names,self.use_ai=home,pid,project,template,names,use_ai
    def run(self):
        from .core import Library
        lib=None
        try:
            lib=Library(self.home); pm=ProjectManagement(lib)
            categories=ai_reference_categories(self.project,[Path(n).name for n in self.names],self.template) if self.use_ai else None
            done=[]; errors=[]
            for i,name in enumerate(self.names):
                try:done.append(import_reference(pm,self.pid,name,categories[i] if categories else None))
                except (OSError,ValueError) as exc:errors.append(Path(name).name+': '+str(exc))
            text=f'{len(done)}개 참고 파일 추가 완료 · '+('AI 분류' if categories else '기본 분류')+' · 원본 유지'
            if errors:text+='\n'+'\n'.join(errors[:5])
            self.result.emit(text)
        except Exception as exc:self.result.emit('참고 파일 추가 실패: '+str(exc))
        finally:
            if lib:lib.db.close()


class ProjectManagementDialog(QDialog):
    def __init__(self, library, parent=None, selected_project=None, open_record=None, embedded=False, open_recent=None):
        super().__init__(parent)
        self.service = ProjectManagement(library)
        self.workspace = ProjectWorkspace(library)
        if embedded:self.workspace.structure.pause_inactive()
        self.embedded = embedded
        self.open_recent = open_recent
        if embedded: self.setWindowFlags(Qt.WindowType.Widget)
        self.open_record = open_record
        self.project_id = None
        self.journal_id = None
        self.active_question = None
        self.journal_record_ids = []
        self.setWindowTitle('작업 공간')
        self.setFont(QFont('Malgun Gothic',10))
        self.setStyleSheet('''
            QDialog, QWidget#workspaceRoot {background:#f5f6f2;color:#253831;}
            QLabel {color:#253831;}
            QListWidget, QTextEdit, QTreeView, QLineEdit {background:#ffffff;border:1px solid #dddeda;border-radius:7px;color:#253831;}
            QListWidget::item {padding:9px 10px;}
            QListWidget::item:selected {background:#e3efea;color:#263e36;}
            QListWidget#homeList {background:transparent;border:none;}
            QPushButton {padding:8px 12px;background:#fff;color:#30443b;border:1px solid #d8ddd5;border-radius:6px;}
            QPushButton:hover {background:#edf2ec;border-color:#a0b7ac;}
            QPushButton:disabled {color:#a0a6a0;background:#e8eae7;}
            QPushButton#primary {background:#386457;color:white;border:1px solid #386457;font-weight:600;}
            QPushButton#primary:hover {background:#49796a;}
            QPushButton#primary:disabled {background:#929d99;border-color:#929d99;}
            QPushButton#quiet {background:transparent;border:1px solid transparent;color:#53685e;}
            QPushButton#quiet:hover {background:#e8eee8;}
            QTabWidget::pane {border:0;background:#f5f6f2;}
            QTabBar::tab {padding:12px 20px;color:#68786f;background:transparent;border-bottom:2px solid transparent;}
            QTabBar::tab:selected {color:#2e5948;border-bottom:3px solid #386457;font-weight:600;}
            QTabBar::tab:disabled {color:#a7afa9;}
            QLabel#section {font-size:16px;font-weight:600;}
            QLabel#muted {color:#65736b;}
            QWidget#summary {background:#e9f0eb;border-radius:9px;}
            QWidget#paper {background:#ffffff;border:1px solid #e3e7df;border-radius:9px;}
            QTreeView::item {padding:6px;}
            QHeaderView::section {background:#f2f4ef;color:#59695f;padding:7px;border:0;border-bottom:1px solid #dce2da;}
            QScrollArea {border:none;background:transparent;}
        ''')
        self.resize(1130, 760)
        self.setWindowModality(Qt.WindowModality.NonModal if embedded else Qt.WindowModality.WindowModal)
        outer = QVBoxLayout(self); outer.setContentsMargins(20,16,20,16)
        split = QSplitter(Qt.Orientation.Horizontal)
        outer.addWidget(split, 1)
        self.sidebar = QWidget()
        left = QVBoxLayout(self.sidebar); left.setSpacing(12)
        title = QLabel('진행 중인 프로젝트')
        title.setStyleSheet('font-size:21px;font-weight:600;')
        left.addWidget(title)
        self.projects = QListWidget()
        self.projects.setObjectName('homeList'); self.projects.setMouseTracking(True); self.projects.setSpacing(4)
        self.projects.setItemDelegate(WorkspaceRowDelegate(self.projects,'project'))
        self.projects.currentItemChanged.connect(self.select_project)
        new_project = QPushButton('+ 새 프로젝트'); new_project.setObjectName('primary')
        new_project.clicked.connect(self.create_project)
        left.addWidget(new_project)
        left.addWidget(self.projects, 1)
        self.archive_toggle=QPushButton('▸ 보류·종료한 프로젝트');self.archive_toggle.setCheckable(True);self.archive_toggle.setObjectName('quiet')
        self.archive_toggle.toggled.connect(lambda:self.reload_projects(self.project_id))
        left.addWidget(self.archive_toggle)
        journal_link=QPushButton('전체 일지 보기'); journal_link.setObjectName('quiet')
        journal_link.clicked.connect(self.show_all_journals)
        left.addWidget(journal_link)
        split.addWidget(self.sidebar)
        right_side = QWidget(); right_side.setObjectName('workspaceRoot')
        right = QVBoxLayout(right_side)
        self.pages = QStackedWidget()
        right.addWidget(self.pages, 1)
        self._make_home()
        detail = QWidget(); detail.setObjectName('workspaceRoot')
        detail_layout = QVBoxLayout(detail)
        self.project_name = QLabel('Project를 선택하세요')
        self.project_name.setStyleSheet('font-size:22px;font-weight:600;')
        top = QHBoxLayout()
        back = QPushButton('‹ 작업 공간'); back.setObjectName('quiet'); back.clicked.connect(lambda:self.projects.setCurrentRow(0))
        top.addWidget(back)
        top.addWidget(self.project_name,1)
        self.project_menu=QPushButton('프로젝트 관리'); self.project_menu.setObjectName('quiet')
        menu=QMenu(self.project_menu)
        self.confirm_start=menu.addAction('목표 수정',self.confirm_existing)
        self.new_child=menu.addAction('소프로젝트 시작',lambda:self.create_project(parent_id=self.project_id))
        menu.addSeparator()
        self.finish_button=menu.addAction('종료·보류',self.finish_project)
        self.project_menu.setMenu(menu); top.addWidget(self.project_menu)
        detail_layout.addLayout(top)
        self.project_goal = QLabel()
        self.project_goal.setWordWrap(True); self.project_goal.setObjectName('muted')
        detail_layout.addWidget(self.project_goal)
        self.tabs = QTabWidget()
        detail_layout.addWidget(self.tabs, 1)
        self.pages.addWidget(detail)
        split.addWidget(right_side)
        split.setSizes([410, 680])
        self._make_overview()
        self._make_files()
        self._make_tasks_and_journal()
        self._make_changes()
        self._make_supporter()
        self.share_panel=SharePanel(library,self);self.tabs.addTab(self.share_panel,'공유용 자료 만들기')
        self.reload_projects(selected_project)

    def closeEvent(self,event):
        if hasattr(self,'share_panel') and self.share_panel.task and self.share_panel.task.isRunning():
            QMessageBox.information(self,'공유 자료 찾는 중','완료 뒤 닫아주세요.');event.ignore();return
        if getattr(self,'reference_worker',None) and self.reference_worker.isRunning():
            QMessageBox.information(self,'참고 파일 분류 중','완료 뒤 닫아주세요.');event.ignore();return
        super().closeEvent(event)

    def _make_home(self):
        home = QWidget()
        layout = QVBoxLayout(home)
        title = QLabel('전체 할 일')
        title.setStyleSheet('font-size:21px;font-weight:600;')
        layout.addWidget(title)
        note = QLabel('할 일을 선택하면 해당 작업 공간으로 이동합니다.')
        layout.addWidget(note)
        self.all_task_list = QListWidget()
        self.all_task_list.setObjectName('homeList'); self.all_task_list.setMouseTracking(True); self.all_task_list.setSpacing(4)
        self.all_task_list.setItemDelegate(WorkspaceRowDelegate(self.all_task_list,'task'))
        self.all_task_list.itemClicked.connect(self.open_aggregate_task)
        layout.addWidget(self.all_task_list, 1)
        quick = QPushButton('+ 일상 할 일 추가'); quick.setObjectName('quiet')
        quick.clicked.connect(self.add_daily_task)
        layout.addWidget(quick)
        # Aggregate journals are available on request, not competing with today's work.
        self.all_journal_list = QListWidget(self)
        self.all_journal_list.hide()
        self.all_journal_list.itemClicked.connect(self.open_aggregate_journal)
        self.pages.addWidget(home)

    def show_all_journals(self):
        self.reload_aggregate()
        dialog=QDialog(self); dialog.setWindowTitle('전체 일지'); dialog.resize(620,470)
        layout=QVBoxLayout(dialog)
        layout.addWidget(self.all_journal_list)
        self.all_journal_list.show()
        def open_entry(item):
            if item.data(Qt.ItemDataRole.UserRole): dialog.accept()
        self.all_journal_list.itemClicked.connect(open_entry)
        write=QPushButton('일상 일지 쓰기')
        def new_entry():
            dialog.accept(); self.add_daily_journal()
        write.clicked.connect(new_entry); layout.addWidget(write)
        try: dialog.exec()
        finally:
            self.all_journal_list.itemClicked.disconnect(open_entry)
            self.all_journal_list.setParent(self); self.all_journal_list.hide()

    def reload_aggregate(self):
        self.all_task_list.clear()
        for row in self.service.all_tasks():
            if row['state']!='open': continue
            if row['space_kind']=='Project' and self.workspace.structure.lifecycle(row['project_id'])['status'] in ('completed','abandoned','paused'):continue
            item = QListWidgetItem(row['title'])
            item.setData(ROW_SUBTITLE,row['space_name'])
            item.setToolTip(row['space_name']+' · '+row['title'])
            item.setData(Qt.ItemDataRole.UserRole, (row['project_id'], row['id']))
            self.all_task_list.addItem(item)
        if not self.all_task_list.count():
            self.all_task_list.addItem('아직 할 일이 없어요. 필요한 때만 추가하세요.')
        # The card counts update when returning from a completed task.
        counts={}
        for row in self.service.all_tasks():
            if row['state']=='open': counts[row['project_id']]=counts.get(row['project_id'],0)+1
        for i in range(1,self.projects.count()):
            item=self.projects.item(i); pid=item.data(Qt.ItemDataRole.UserRole)
            item.setData(ROW_SUBTITLE, f"남은 할 일 {counts.get(pid,0)}개")
        self.all_journal_list.clear()
        for row in self.service.all_journals()[:100]:
            item = QListWidgetItem(f"{row['day']} · {row['space_name']} · {row['title']}")
            item.setData(Qt.ItemDataRole.UserRole, (row['project_id'], row['id']))
            self.all_journal_list.addItem(item)
        if not self.all_journal_list.count():
            self.all_journal_list.addItem('아직 일지가 없어요. 기록이 쌓인 뒤에도 작성할 수 있어요.')

    def _go_to_space(self, space_id, journal=True):
        for index in range(self.projects.count()):
            item = self.projects.item(index)
            if item.data(Qt.ItemDataRole.UserRole) == space_id:
                self.projects.setCurrentRow(index)
                self.tabs.setCurrentIndex(2 if journal else 0)
                if journal: self.change_tabs.setCurrentIndex(1)
                return True
        if space_id and not self.archive_toggle.isChecked():
            self.archive_toggle.setChecked(True)
            return self._go_to_space(space_id,journal)
        return False

    def open_aggregate_task(self, item):
        target = item.data(Qt.ItemDataRole.UserRole)
        if not target or not self._go_to_space(target[0],journal=False):
            return
        for index in range(self.progress_tasks.count()):
            if self.progress_tasks.item(index).data(Qt.ItemDataRole.UserRole) == target[1]:
                self.progress_tasks.setCurrentRow(index)
                break

    def open_aggregate_journal(self, item):
        target = item.data(Qt.ItemDataRole.UserRole)
        if not target or not self._go_to_space(target[0]):
            return
        for index in range(self.journal_list.count()):
            if self.journal_list.item(index).data(Qt.ItemDataRole.UserRole) == target[1]:
                self.journal_list.setCurrentRow(index)
                break

    def add_daily_task(self):
        name, ok = QInputDialog.getText(self, '일상 할 일', '해야 할 일')
        if not ok or not name.strip():
            return
        try:
            self.service.add_task(self.service.daily_area_id(), name)
            self.reload_aggregate()
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, '일상 할 일', str(exc))

    def add_daily_journal(self):
        if self._go_to_space(self.service.daily_area_id()):
            self.new_journal()

    def _make_overview(self):
        page=QWidget(); layout=QVBoxLayout(page)
        layout.setContentsMargins(4,14,4,4); layout.setSpacing(12)
        self.progress_prompt=QWidget(); prompt=QHBoxLayout(self.progress_prompt); prompt.setContentsMargins(0,0,0,0)
        self.progress_hint=QLabel(); self.progress_hint.setWordWrap(True); prompt.addWidget(self.progress_hint,1)
        confirm=QPushButton('목표 확인'); confirm.clicked.connect(self.confirm_existing); prompt.addWidget(confirm)
        layout.addWidget(self.progress_prompt)
        actions=QHBoxLayout()
        work=QPushButton('작업 이어가기'); work.clicked.connect(self.open_work_folder); actions.addWidget(work)
        codex=QPushButton('Codex 바로가기');codex.clicked.connect(self.open_codex);actions.addWidget(codex)
        create=QPushButton('파일 생성'); create.clicked.connect(self.new_file); actions.addWidget(create)
        ref=QPushButton('참고 파일 추가하기'); ref.clicked.connect(self.add_reference_files); actions.addWidget(ref)
        actions.addStretch(1); layout.addLayout(actions)
        self.reference_status=QLabel();self.reference_status.setWordWrap(True);self.reference_status.setObjectName('muted');self.reference_status.hide();layout.addWidget(self.reference_status)
        self.child_list=QListWidget(); self.child_list.setMaximumHeight(100)
        self.child_list.itemDoubleClicked.connect(lambda i:self._go_to_space(i.data(Qt.ItemDataRole.UserRole),journal=False))
        layout.addWidget(self.child_list)
        title=QLabel('다음에 할 일'); title.setObjectName('section'); layout.addWidget(title)
        self.progress_tasks=QListWidget(); self.progress_tasks.setMaximumHeight(260); self.progress_tasks.itemChanged.connect(self.progress_task_changed); layout.addWidget(self.progress_tasks,1)
        task_row=QHBoxLayout(); self.quick_task=QLineEdit(); self.quick_task.setPlaceholderText('해야 할 일 추가'); self.quick_task.returnPressed.connect(self.add_progress_task); task_row.addWidget(self.quick_task)
        button=QPushButton('추가'); button.clicked.connect(self.add_progress_task); task_row.addWidget(button); layout.addLayout(task_row)
        self.progress_summary=QWidget(); self.progress_summary.setObjectName('summary')
        summary=QVBoxLayout(self.progress_summary); summary.setContentsMargins(14,12,14,12)
        self.progress_modules=QLabel('최근 진행'); self.progress_modules.setObjectName('section'); summary.addWidget(self.progress_modules)
        self.latest_change=QLabel(); self.latest_change.setWordWrap(True); summary.addWidget(self.latest_change)
        self.recent_feedback=QLabel(); self.recent_feedback.setWordWrap(True); summary.addWidget(self.recent_feedback)
        self.metrics=QListWidget(); self.metrics.setMaximumHeight(120); self.metrics.itemDoubleClicked.connect(self.open_metric_evidence); summary.addWidget(self.metrics)
        self.measure_button=QPushButton('결과 추가'); self.measure_button.clicked.connect(self.add_measurement)
        self.measure_button.setToolTip('실제 시험 점수, 성과 등 확인된 결과만 추가합니다.')
        summary.addWidget(self.measure_button,0,Qt.AlignmentFlag.AlignLeft)
        layout.addWidget(self.progress_summary,0); layout.addStretch(1)
        self.tabs.addTab(page,'진행 상황')

    def _make_supporter(self):
        page=QWidget(); outer=QVBoxLayout(page); outer.setContentsMargins(0,8,0,0)
        scroll=QScrollArea(); scroll.setWidgetResizable(True); outer.addWidget(scroll)
        surface=QWidget(); surface.setObjectName('workspaceRoot'); scroll.setWidget(surface)
        center=QHBoxLayout(surface); center.setContentsMargins(16,14,16,16)
        content=QWidget(); content.setMaximumWidth(780); center.addStretch(1); center.addWidget(content,4); center.addStretch(1)
        layout=QVBoxLayout(content); layout.setSpacing(14)
        title=QLabel('다음 작업을 더 잘 진행하기'); title.setStyleSheet('font-size:24px;font-weight:600;'); layout.addWidget(title)
        note=QLabel('지금까지의 작업과 피드백을 살펴보고 다음 행동을 정리해 보세요.'); note.setWordWrap(True); note.setObjectName('muted'); layout.addWidget(note)
        overview_card=QWidget(); overview_card.setObjectName('summary')
        overview=QVBoxLayout(overview_card); overview.setContentsMargins(18,15,18,15)
        label=QLabel('지금까지 확인한 내용'); label.setObjectName('section'); overview.addWidget(label)
        self.support_overview=QLabel(); self.support_overview.setWordWrap(True); overview.addWidget(self.support_overview)
        layout.addWidget(overview_card)
        self.supporter=QWidget(); self.supporter.setObjectName('paper')
        support=QVBoxLayout(self.supporter); support.setContentsMargins(20,18,20,18); support.setSpacing(12)
        label=QLabel('지금 확인할 한 가지'); label.setObjectName('section'); support.addWidget(label)
        evidence=QHBoxLayout()
        self.question_context=QLabel(); self.question_context.setWordWrap(True); self.question_context.setObjectName('muted'); evidence.addWidget(self.question_context,1)
        self.support_evidence=QPushButton('관련 작업 보기 ›'); self.support_evidence.setObjectName('quiet'); self.support_evidence.clicked.connect(self.open_support_evidence); evidence.addWidget(self.support_evidence)
        support.addLayout(evidence)
        self.question=QLabel(); self.question.setWordWrap(True); self.question.setStyleSheet('font-size:18px;font-weight:600;'); support.addWidget(self.question)
        self.question_benefit=QLabel(); self.question_benefit.setWordWrap(True); self.question_benefit.setObjectName('muted'); support.addWidget(self.question_benefit)
        self.response=QLineEdit(); self.response.setMinimumHeight(42); self.response.setPlaceholderText('이번 작업에서 생각한 점이나 결정이 있다면'); self.response.returnPressed.connect(self.answer_supporter); support.addWidget(self.response)
        self.support_followup=QCheckBox(); self.support_followup.hide(); support.addWidget(self.support_followup)
        row=QHBoxLayout()
        button=QPushButton('건너뛰기'); button.setObjectName('quiet'); button.clicked.connect(self.skip_supporter); row.addWidget(button)
        row.addStretch(1)
        button=QPushButton('답변하고 계속'); button.setObjectName('primary'); button.clicked.connect(self.answer_supporter); row.addWidget(button)
        support.addLayout(row)
        layout.addWidget(self.supporter); self.supporter.hide()
        self.support_empty=QLabel('지금 추가로 확인할 질문은 없어요. 필요할 때 작업을 돌아보거나 다음 행동을 정리할 수 있습니다.')
        self.support_empty.setWordWrap(True); layout.addWidget(self.support_empty)
        row=QHBoxLayout()
        self.feedback_button=QPushButton('피드백·다음 행동 정리'); self.feedback_button.clicked.connect(lambda:self.add_context()); row.addWidget(self.feedback_button)
        self.review_button=QPushButton('오늘 작업 돌아보기'); self.review_button.clicked.connect(self.review_work); row.addWidget(self.review_button)
        layout.addLayout(row); layout.addStretch(1)
        self.tabs.addTab(page,'Supporter')

    def _make_changes(self):
        self.change_tabs=QTabWidget()
        page=QWidget(); layout=QVBoxLayout(page); layout.setContentsMargins(4,12,4,4)
        split=QSplitter(Qt.Orientation.Horizontal)
        left=QWidget(); column=QVBoxLayout(left); column.setContentsMargins(0,0,8,0)
        title=QLabel('작업 타임라인'); title.setObjectName('section'); column.addWidget(title)
        note=QLabel('작업을 선택해 당시 변화와 맥락을 살펴보세요.'); note.setWordWrap(True); note.setObjectName('muted'); column.addWidget(note)
        self.units=QListWidget(); self.units.setObjectName('homeList'); self.units.setSpacing(3)
        self.units.setMouseTracking(True); self.units.setItemDelegate(WorkspaceRowDelegate(self.units,'timeline'))
        self.units.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.units.currentItemChanged.connect(self.show_unit); column.addWidget(self.units,1)
        split.addWidget(left)
        right=QWidget(); column=QVBoxLayout(right); column.setContentsMargins(8,0,0,0)
        title=QLabel('선택한 작업'); title.setObjectName('section'); column.addWidget(title)
        self.unit_detail=QTextEdit(); self.unit_detail.setReadOnly(True); column.addWidget(self.unit_detail,1)
        row=QHBoxLayout()
        self.unit_open_button=QPushButton('원본·버전 비교'); self.unit_open_button.setObjectName('primary'); self.unit_open_button.clicked.connect(self.open_unit_records); row.addWidget(self.unit_open_button)
        self.context_button=QPushButton('맥락 보완'); self.context_button.clicked.connect(lambda:self.add_context(self.selected_unit())); row.addWidget(self.context_button)
        resource=QPushButton('배운 점을 Resource로'); resource.clicked.connect(self.save_unit_learning); row.addWidget(resource)
        column.addLayout(row); split.addWidget(right); split.setSizes([330,650])
        layout.addWidget(split,1)
        self.change_tabs.addTab(page,'작업 타임라인')
        self.change_tabs.addTab(self.journal_page,'일지 · 할 일')
        source_page=QWidget(); source_layout=QVBoxLayout(source_page)
        note=QLabel('프로젝트와 연결된 원본 자료입니다. 최초 수집 시점의 자료도 포함됩니다.'); note.setWordWrap(True); source_layout.addWidget(note)
        self.records=QListWidget(); self.records.itemDoubleClicked.connect(self.show_record); source_layout.addWidget(self.records,1)
        button=QPushButton('선택한 원본 열기'); button.clicked.connect(self.show_record); source_layout.addWidget(button,0,Qt.AlignmentFlag.AlignLeft)
        self.change_tabs.addTab(source_page,'연결 자료')
        self.tabs.addTab(self.change_tabs,'변화 기록')

    def _make_files(self):
        page=QWidget(); layout=QVBoxLayout(page); layout.setContentsMargins(4,12,4,4)
        path=QHBoxLayout(); self.path_label=QLabel(); self.path_label.setWordWrap(True); self.path_label.setObjectName('section'); path.addWidget(self.path_label,1)
        explorer=QPushButton('탐색기에서 열기'); explorer.setObjectName('quiet'); explorer.clicked.connect(self.open_folder); path.addWidget(explorer)
        layout.addLayout(path)
        toolbar=QHBoxLayout()
        create=QPushButton('파일 생성'); create.clicked.connect(self.new_file); toolbar.addWidget(create)
        folder=QPushButton('새 폴더'); folder.clicked.connect(self.new_folder); toolbar.addWidget(folder)
        bring=QPushButton('파일 가져오기'); bring.setObjectName('primary'); menu=QMenu(bring)
        menu.addAction('파일 선택',lambda:self.import_files(False)); menu.addAction('다운로드 폴더에서',lambda:self.import_files(True)); bring.setMenu(menu); toolbar.addWidget(bring)
        ref=QPushButton('참고 파일 추가하기'); ref.clicked.connect(self.add_reference_files); toolbar.addWidget(ref)
        toolbar.addStretch(1)
        self.resource_button=QPushButton('참고 자료 · Resource'); self.resource_button.clicked.connect(self.open_resources); toolbar.addWidget(self.resource_button)
        layout.addLayout(toolbar)
        self.file_model=WorkspaceFileModel(self); self.file_model.setReadOnly(True)
        self.file_tree=QTreeView(); self.file_tree.setModel(self.file_model)
        self.file_tree.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.file_tree.doubleClicked.connect(self.open_selected)
        self.file_tree.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.file_tree.customContextMenuRequested.connect(self.file_context_menu)
        layout.addWidget(self.file_tree,1)
        note=QLabel('파일을 두 번 누르면 열립니다. 이름 변경·이동은 파일의 오른쪽 클릭 메뉴에서 할 수 있습니다.')
        note.setObjectName('muted'); note.setWordWrap(True); layout.addWidget(note)
        self.tabs.addTab(page,'작업 자료')

    def file_context_menu(self,pos):
        index=self.file_tree.indexAt(pos)
        if not index.isValid():return
        self.file_tree.setCurrentIndex(index.siblingAtColumn(0))
        menu=QMenu(self.file_tree)
        menu.addAction('파일·폴더 열기',lambda:self.open_selected())
        if self._selected_path() and self._selected_path().is_file():menu.addAction('파일 변화 이력 보기',self.open_file_history)
        menu.addSeparator()
        menu.addAction('이름 변경',self.rename_selected)
        menu.addAction('폴더로 이동',self.move_selected)
        menu.exec(self.file_tree.viewport().mapToGlobal(pos))

    def _make_tasks_and_journal(self):
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.addWidget(QLabel('할 일 · 필요한 것만 추가하세요'))
        self.tasks = QListWidget()
        self.tasks.setMaximumHeight(150)
        self.tasks.itemChanged.connect(self.task_changed)
        layout.addWidget(self.tasks)
        task_row = QHBoxLayout()
        self.task_input = QLineEdit()
        self.task_input.setPlaceholderText('다음에 할 일')
        self.task_input.returnPressed.connect(self.add_task)
        task_row.addWidget(self.task_input, 1)
        add_task = QPushButton('추가')
        add_task.clicked.connect(self.add_task)
        task_row.addWidget(add_task)
        layout.addLayout(task_row)
        layout.addWidget(QLabel('일지 · 연결된 기록으로 틀을 채우고 생각은 자유롭게 적을 수 있어요'))
        journal_row = QHBoxLayout()
        self.journal_list = QListWidget()
        self.journal_list.setMaximumWidth(230)
        self.journal_list.currentItemChanged.connect(self.load_journal)
        journal_row.addWidget(self.journal_list)
        editor = QWidget()
        editor_layout = QVBoxLayout(editor)
        self.day = QDateEdit()
        self.day.setDisplayFormat('yyyy-MM-dd')
        self.day.setCalendarPopup(True)
        editor_layout.addWidget(self.day)
        self.journal_title = QLineEdit()
        self.journal_title.setPlaceholderText('일지 제목')
        editor_layout.addWidget(self.journal_title)
        self.journal_body = QTextEdit()
        self.journal_body.setPlaceholderText('오늘 한 일, 생각, 다음에 할 일을 자유롭게 남겨보세요.')
        editor_layout.addWidget(self.journal_body, 1)
        actions = QHBoxLayout()
        for title, action in (('연결된 기록으로 새 일지', self.new_journal), ('일지 저장', self.save_journal)):
            button = QPushButton(title)
            button.clicked.connect(action)
            actions.addWidget(button)
        editor_layout.addLayout(actions)
        journal_row.addWidget(editor, 1)
        layout.addLayout(journal_row, 1)
        self.journal_page=page

    def reload_projects(self, selected=None):
        self.projects.blockSignals(True)
        self.projects.clear()
        overall = QListWidgetItem('작업 공간 홈')
        overall.setData(Qt.ItemDataRole.UserRole, None)
        self.projects.addItem(overall)
        overall.setHidden(True)
        spaces=list(self.service.spaces())
        closed=self.service.db.execute("SELECT id,name,kind,grouping_criterion FROM para_space WHERE kind='Project' AND state='closed' ORDER BY name").fetchall()
        areas=[r for r in spaces if r['kind']=='Area']
        rows={r['id']:r for r in [*spaces,*closed] if r['kind']=='Project'}
        status={pid:self.workspace.structure.lifecycle(pid)['status'] for pid in rows}
        parents={pid:next((r['id'] for r in self.workspace.structure.parents(pid) if r['id'] in rows),None) for pid in rows}
        inactive={pid for pid,state in status.items() if state in ('paused','completed','abandoned')}
        self.archive_toggle.setText(('▾' if self.archive_toggle.isChecked() else '▸')+f' 보류·종료한 프로젝트 ({len(inactive)})')
        def breadcrumb(pid):
            chain=[]; seen={pid}; parent=parents.get(pid)
            while parent and parent not in seen:
                seen.add(parent); chain.append(rows[parent]['name']);parent=parents.get(parent)
            return list(reversed(chain))
        def add_project(pid):
            row=rows[pid];chain=breadcrumb(pid)
            label=('  ↳ '*min(len(chain),3) if chain else '')+row['name']+{'paused':' · 보류','completed':' · 완료','abandoned':' · 중단'}.get(status[pid],'')
            if parents[pid] in inactive and pid not in inactive:label=' / '.join([*chain,row['name']])
            item=QListWidgetItem(label);item.setData(Qt.ItemDataRole.UserRole,pid)
            item.setToolTip(' / '.join([*chain,row['name']]))
            self.projects.addItem(item)
        for row in areas:
            item=QListWidgetItem(row['name']+' · Area');item.setData(Qt.ItemDataRole.UserRole,row['id']);self.projects.addItem(item)
        # Sort parent before descendants and keep inactive projects in the visibly collapsible region.
        order=sorted(rows,key=lambda pid:tuple(x.casefold() for x in [*breadcrumb(pid),rows[pid]['name']]))
        for pid in order:
            if pid not in inactive:add_project(pid)
        if self.archive_toggle.isChecked():
            for pid in order:
                if pid in inactive:add_project(pid)
        self.projects.blockSignals(False)
        choice = 0
        if selected:
            for index in range(1, self.projects.count()):
                if self.projects.item(index).data(Qt.ItemDataRole.UserRole) == selected:
                    choice = index
                    break
        self.projects.setCurrentRow(choice)
        if self.project_id != (self.projects.currentItem().data(Qt.ItemDataRole.UserRole) if self.projects.currentItem() else None): self.select_project(self.projects.currentItem())
        self.reload_aggregate()

    def select_project(self, item, previous=None):
        self.project_id = item.data(Qt.ItemDataRole.UserRole) if item else None
        self.project_name.setText(item.text().strip() if item else '프로젝트')
        self.records.clear()
        self.tasks.blockSignals(True)
        self.tasks.clear()
        self.tasks.blockSignals(False)
        self.journal_list.blockSignals(True)
        self.journal_list.clear()
        self.journal_list.blockSignals(False)
        self.journal_id = None
        self.journal_record_ids=[]
        self.journal_title.clear()
        self.journal_body.clear()
        self.day.setDate(QDate.fromString(work_day(), 'yyyy-MM-dd'))
        if not self.project_id:
            self.project_goal.clear()
            self.path_label.clear()
            self.sidebar.show()
            self.pages.setCurrentIndex(0)
            self.reload_aggregate()
            return
        self.sidebar.hide()
        self.pages.setCurrentIndex(1)
        row = self.service.db.execute('SELECT grouping_criterion FROM para_space WHERE id=?',
                                      (self.project_id,)).fetchone()
        profile=self.workspace.profile(self.project_id)
        self.project_goal.setText('시작 이유: '+profile['intent'] if profile else '기존 자료에서 파악한 목표·묶는 기준: ' + (row[0] or '아직 정하지 않았어요.'))
        kind=self.service.db.execute('SELECT kind,state FROM para_space WHERE id=?',(self.project_id,)).fetchone()
        self.archived=kind['state']=='closed'
        self.is_project=kind['kind']=='Project'
        self.tabs.setTabEnabled(1,not self.archived)
        self.tabs.setTabEnabled(3,not self.archived)
        self.tabs.setTabEnabled(4,not self.archived and self.is_project)
        self.share_panel.set_project(self.project_id if self.is_project and not self.archived else None)
        self.project_menu.setVisible(self.is_project)
        self.confirm_start.setVisible(self.is_project and not self.archived)
        self.confirm_start.setText('목표 수정' if profile else '기존 목표 확인')
        self.new_child.setVisible(self.is_project and not self.archived)
        self.finish_button.setVisible(self.is_project)
        self.finish_button.setText('다시 시작' if self.archived or (self.is_project and self.workspace.structure.lifecycle(self.project_id)['status']=='paused') else '종료·보류')
        self.task_input.setEnabled(not self.archived); self.quick_task.setEnabled(not self.archived)
        self.journal_title.setReadOnly(self.archived); self.journal_body.setReadOnly(self.archived)
        self.feedback_button.setEnabled(not self.archived); self.review_button.setEnabled(not self.archived)
        self.context_button.setEnabled(not self.archived); self.measure_button.setEnabled(not self.archived)
        self.tabs.setCurrentIndex(0)
        try:
            folder = self.service.project_folder(self.project_id) if not self.archived else None
            if folder is None: raise ValueError('종료된 프로젝트는 다시 시작한 뒤 작업하세요.')
            if self.is_project:
                from .project_agent import install_project_agent
                try:install_project_agent(self.service.lib,self.project_id)
                except (OSError,ValueError,RuntimeError):pass  # Retry explicitly from Codex shortcut.
            self.path_label.setText('작업 폴더 · '+folder.name); self.path_label.setToolTip(str(folder))
            self.file_model.setRootPath(str(folder))
            self.file_tree.setRootIndex(self.file_model.index(str(folder)))
            self.file_tree.setColumnWidth(0, 350)
        except (OSError, ValueError) as exc:
            self.path_label.setText('작업 폴더 확인 필요: ' + str(exc)); self.path_label.setToolTip('')
        for record in self.service.linked_records(self.project_id, 50):
            label = record['title'] or '제목 없는 기록'
            item = QListWidgetItem(label)
            item.setToolTip(record['body'])
            item.setData(Qt.ItemDataRole.UserRole, record['id'])
            self.records.addItem(item)
        self.reload_tasks()
        self.reload_journals()
        self.reload_progress()
        self.reload_units()

    def create_project(self, checked=False, parent_id=None):
        dialog=ProjectStartDialog(self)
        if dialog.exec()!=QDialog.DialogCode.Accepted:return
        self.prepare_start(dialog.project_input.text().strip(),dialog.intent_input.toPlainText().strip(),parent_id=parent_id)

    def prepare_start(self,name,intent,parent_id=None,existing=None):
        proposal=self.workspace.proposal(name,intent,parent_id)
        dialog=QDialog(self); dialog.setWindowTitle('작업 환경 준비'); dialog.resize(560,420); form=QVBoxLayout(dialog); form.setContentsMargins(22,20,22,20); form.setSpacing(12)
        title=QLabel(name); title.setStyleSheet('font-size:23px;font-weight:600;'); title.setWordWrap(True); form.addWidget(title)
        form.addWidget(QLabel('준비할 작업 환경을 확인해 주세요. 필요한 경우만 수정하면 됩니다.'))
        reason=QLineEdit(intent); form.addWidget(reason)
        template=QComboBox(dialog)
        for key,val in TEMPLATES.items(): template.addItem(val[0],key)
        template.setCurrentIndex(template.findData(self.workspace.profile(existing)['template'] if existing and self.workspace.profile(existing) else proposal['template']))
        template.hide()
        prior=self.workspace.profile(existing) if existing else None
        folders=QLineEdit(', '.join(json.loads(prior['folder_plan_json']) if prior else proposal['folders'] if not existing else []))
        folders.setPlaceholderText('필요한 폴더 · 쉼표로 구분, 비워도 됩니다')
        form.addWidget(QLabel('준비할 작업 환경'+(' · 이전 작업 방식 활용' if proposal['previous'] else '')))
        folders.setReadOnly(True); form.addWidget(folders)
        edit=QCheckBox('작업 환경 직접 수정'); form.addWidget(edit)
        edit.toggled.connect(lambda checked:folders.setReadOnly(not checked))
        template.currentIndexChanged.connect(lambda:folders.setText(', '.join(TEMPLATES[template.currentData()][1])))
        resources=[]; resource_layout=QVBoxLayout(); form.addLayout(resource_layout)
        def set_resources(rows):
            for check,_ in resources:resource_layout.removeWidget(check); check.deleteLater()
            resources.clear()
            for r in rows:
                check=QCheckBox(r['name']); check.setChecked(True); resource_layout.addWidget(check); resources.append((check,r['id']))
        set_resources(proposal['resources'])
        resource_note=QLabel('이전 활동의 관련 참고 자료를 연결합니다. 실제 파일은 필요한 순간에 가져올 수 있어요.')
        resource_note.setWordWrap(True); resource_note.setObjectName('muted'); form.addWidget(resource_note)
        ai_button=QPushButton('AI로 작업 환경 제안 받기')
        ai_status=QLabel(); ai_status.setWordWrap(True); form.addWidget(ai_status); form.addWidget(ai_button)
        def request_plan():
            payload=self.workspace.ai_input(name,reason.text(),parent_id,existing)
            if QMessageBox.question(dialog,'AI 제안','프로젝트 이름·시작 이유·기존 작업 폴더 이름·Resource 주제 이름을 Codex CLI에 전달할까요? 실제 파일은 읽지 않습니다.')!=QMessageBox.StandardButton.Yes:return
            ai_button.setEnabled(False); form_confirm.setEnabled(False); cancel.setEnabled(False)
            ai_status.setText('AI가 작업 환경을 제안하고 있어요…')
            worker=ProjectPlanWorker(payload,dialog)
            def plan_result(result):
                ai_button.setEnabled(True); form_confirm.setEnabled(True); cancel.setEnabled(True)
                if isinstance(result,Exception):ai_status.setText('AI 제안 실패 · 기본 제안을 사용할 수 있습니다. '+str(result))
                else:
                    template.setCurrentIndex(template.findData(result['template'])); folders.setText(', '.join(result['folders']))
                    set_resources(result['resources']); ai_status.setText('AI 제안을 확인하고 필요한 것만 선택하세요.')
            worker.result.connect(plan_result); worker.start()
            dialog.finished.connect(lambda _:worker.wait() if worker.isRunning() else None)
        ai_button.clicked.connect(request_plan)
        form_confirm=QPushButton('확인하고 시작'); form_confirm.setObjectName('primary'); form_confirm.clicked.connect(dialog.accept); form.addWidget(form_confirm)
        cancel=QPushButton('취소'); cancel.clicked.connect(dialog.reject); form.addWidget(cancel)
        if dialog.exec()!=QDialog.DialogCode.Accepted:return
        try:
            selected=[rid for check,rid in resources if check.isChecked()]
            plan=[x.strip() for x in folders.text().split(',') if x.strip()]
            if existing:
                self.workspace.confirm(existing,reason.text(),template.currentData(),plan,selected); pid=existing
            else: pid=self.workspace.create(name,reason.text(),template.currentData(),plan,selected,parent_id)
            self.reload_projects(pid); self.select_project(self.projects.currentItem())
        except (OSError,ValueError) as exc: QMessageBox.warning(self,'Project 시작',str(exc))

    def confirm_existing(self):
        if not self.project_id or not self.is_project:return
        r=self.service.db.execute('SELECT name,grouping_criterion FROM para_space WHERE id=?',(self.project_id,)).fetchone()
        profile=self.workspace.profile(self.project_id)
        intent=profile['intent'] if profile else r['grouping_criterion']
        if intent and not profile:
            answer=QMessageBox.question(self,'기존 Project 확인','기존 자료에서 파악한 목표: '+intent+'\n이 내용이 맞나요?')
            if answer==QMessageBox.StandardButton.Yes:
                try:
                    p=self.workspace.proposal(r['name'],intent)
                    folder=self.service.project_folder(self.project_id)
                    actual=[d.name for d in folder.iterdir() if d.is_dir() and not d.is_symlink() and not d.name.startswith('.')]
                    self.workspace.confirm(self.project_id,intent,p['template'],actual,[v['id'] for v in p['resources']]); self.select_project(self.projects.currentItem())
                except (OSError,ValueError) as e:QMessageBox.warning(self,'기존 Project 확인',str(e))
                return
        self.prepare_start(r['name'],intent,existing=self.project_id)

    def show_record(self, item=None):
        item = item if isinstance(item, QListWidgetItem) else self.records.currentItem()
        if not item or not self.open_record:
            return
        record_id = item.data(Qt.ItemDataRole.UserRole)
        if not self.embedded: self.close()
        self.open_record([record_id])

    def _selected_path(self):
        if not self.project_id:
            return None
        index = self.file_tree.currentIndex()
        if index.isValid():
            return Path(self.file_model.filePath(index))
        return self.service.project_folder(self.project_id)

    def _selected_directory(self):
        path = self._selected_path()
        return path if path and path.is_dir() else path.parent if path else None

    def open_file_history(self):
        if not self.project_id or getattr(self,'archived',False):return
        try:
            path=self.service._inside(self.project_id,self._selected_path())
            FileHistoryDialog(self.service.lib,path,self).exec()
        except (OSError,ValueError) as exc:QMessageBox.warning(self,'파일 변화 이력',str(exc))

    def open_selected(self, index=None):
        path = self._selected_path()
        if not path:
            return
        try:
            path = self.service._inside(self.project_id, path)
            # Double-clicking a folder is handled by the tree's native expand/collapse.
            if index is not None and hasattr(index,'isValid') and index.isValid() and path.is_dir():
                return
            if not QDesktopServices.openUrl(QUrl.fromLocalFile(str(path))):
                raise OSError('이 파일을 열 기본 프로그램을 찾지 못했습니다.')
        except (OSError, ValueError, PermissionError) as exc:
            QMessageBox.warning(self, '파일 열기', str(exc))

    def open_codex(self):
        if not self.project_id or getattr(self,'archived',False):return
        import subprocess
        from .codex_cli import resolve_codex
        try:
            cli=resolve_codex()
            if not cli:raise ValueError('설정에서 Codex CLI를 설치·로그인한 뒤 이용하세요.')
            root=self.service.project_folder(self.project_id)
            from .project_agent import consent,install_project_agent,inline_config
            enabled=consent(self.service.db)
            if not enabled:
                enabled=QMessageBox.question(self,'프로젝트 AI 연결','Codex에서 현재 프로젝트 기록·할 일·Supporter·연결 Resource를 사용할 수 있게 프로젝트 전용 스킬과 MCP를 자동 설정할까요? 원본과 전역 설정은 바꾸지 않습니다.')==QMessageBox.StandardButton.Yes
                if enabled:
                    with self.service.db:self.service.db.execute("INSERT OR REPLACE INTO pc_setting VALUES ('codex_project_consent','yes')")
            args=[cli.executable,'-C',str(root)]
            if enabled and install_project_agent(self.service.lib,self.project_id):args+=['-c',inline_config(self.service.lib,self.project_id)]
            subprocess.Popen(args,cwd=str(root),env=cli.env,creationflags=getattr(subprocess,'CREATE_NEW_CONSOLE',0))
        except (OSError,ValueError,RuntimeError) as exc:QMessageBox.warning(self,'Codex 바로가기',str(exc))

    def open_work_folder(self):
        if not self.project_id or getattr(self,'archived',False):return
        try:WorkProductDialog(self.service.lib,self.project_id,self).exec()
        except (OSError,ValueError) as exc:QMessageBox.warning(self,'작업 이어가기',str(exc))

    def open_folder(self):
        if not self.project_id:
            return
        path = self.service.project_folder(self.project_id)
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))

    def new_folder(self):
        if not self.project_id:
            return
        name, ok = QInputDialog.getText(self, '새 폴더', '폴더 이름')
        if not ok or not name.strip():
            return
        try:
            self.service.create_folder(self.project_id, self._selected_directory(), name)
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, '새 폴더', str(exc))

    def new_file(self):
        if not self.project_id or getattr(self,'archived',False):return
        request,ok=QInputDialog.getText(self,'파일 생성','어떤 파일을 만들까요? 예: 시장조사 엑셀 파일 생성해줘')
        if not ok or not request.strip():return
        try:
            target=create_requested(self.service,self.project_id,request)
            if not QDesktopServices.openUrl(QUrl.fromLocalFile(str(target))):
                QMessageBox.information(self,'파일 생성',str(target))
        except (OSError,ValueError,ImportError) as exc:QMessageBox.warning(self,'파일 생성',str(exc))

    def add_reference_files(self):
        if not self.project_id or getattr(self,'archived',False):return
        if getattr(self,'reference_worker',None) and self.reference_worker.isRunning():return
        initial=QStandardPaths.writableLocation(QStandardPaths.StandardLocation.DownloadLocation)
        names,_=QFileDialog.getOpenFileNames(self,'참고 파일 추가하기 · 원본 유지',initial)
        if not names:return
        row=self.service.db.execute("SELECT value FROM pc_setting WHERE key='codex_auto_consent'").fetchone()
        use_ai=bool(row and row[0]=='yes')
        profile=self.workspace.profile(self.project_id)
        self.reference_worker=ReferenceImportWorker(self.service.lib.home,self.project_id,self.project_name.text(),profile['template'] if profile else 'free',names,use_ai,self)
        self.reference_status.setText('참고 자료 분류 중…');self.reference_status.show()
        self.reference_worker.result.connect(self.reference_import_finished)
        self.reference_worker.start()

    def reference_import_finished(self,message):
        self.reference_status.setText(message); self.reference_status.show()
        if '실패' in message or '\n' in message:QMessageBox.warning(self,'참고 파일 추가하기',message)

    def rename_selected(self):
        path = self._selected_path()
        if not path:
            return
        name, ok = QInputDialog.getText(self, '이름 바꾸기', '새 이름', text=path.name)
        if not ok or name == path.name:
            return
        try:
            self.service.rename_entry(self.project_id, path, name)
        except (OSError, ValueError, PermissionError) as exc:
            QMessageBox.warning(self, '이름 바꾸기', str(exc))

    def move_selected(self):
        path = self._selected_path()
        if not path:
            return
        root = self.service.project_folder(self.project_id)
        destination = QFileDialog.getExistingDirectory(self, '이 Project 안에서 옮길 폴더 선택', str(root))
        if not destination:
            return
        try:
            self.service.move_entry(self.project_id, path, destination)
        except (OSError, ValueError, PermissionError) as exc:
            QMessageBox.warning(self, '폴더로 이동', str(exc))

    def import_files(self, downloads=False):
        if not self.project_id:
            return
        initial=QStandardPaths.writableLocation(QStandardPaths.StandardLocation.DownloadLocation) if downloads else ''
        names, _ = QFileDialog.getOpenFileNames(self, '이 Project로 가져올 파일 선택',initial)
        if not names:
            return
        options = ('Project로 이동', '원본 유지 · 복사')
        from .managed_workspace import suggested_mode
        initial = 1 if any(suggested_mode(name) == 'copy' for name in names) else 0
        chosen, ok = QInputDialog.getItem(self, '파일 가져오기',
                                          f'{len(names)}개 파일을 가져옵니다. 원본을 어떻게 할까요?',
                                          options, initial, False)
        if not ok:
            return
        mode = 'move' if chosen == options[0] else 'copy'
        if mode == 'move' and QMessageBox.question(
                self, '원본 이동 확인',
                f'선택한 {len(names)}개 파일을 Project로 옮깁니다. 원래 위치에서 파일이 사라집니다. 계속할까요?'
        ) != QMessageBox.StandardButton.Yes:
            return
        done, errors = [], []
        for name in names:
            try:
                done.append(self.service.import_file(self.project_id, name, mode))
            except (OSError, ValueError, PermissionError) as exc:
                errors.append(f'{Path(name).name}: {exc}')
        summary = f'{len(done)}개 파일을 가져왔습니다. 다음 수집에서 변화를 기록합니다.'
        if errors:
            summary += '\n확인 필요:\n' + '\n'.join(errors[:5])
        QMessageBox.information(self, '파일 가져오기', summary)

    def reload_tasks(self):
        self.tasks.blockSignals(True)
        self.tasks.clear()
        if self.project_id:
            for row in self.service.tasks(self.project_id):
                item = QListWidgetItem(row['title'])
                item.setData(Qt.ItemDataRole.UserRole, row['id'])
                item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable if not getattr(self,'archived',False) else item.flags() & ~Qt.ItemFlag.ItemIsUserCheckable)
                item.setCheckState(Qt.CheckState.Checked if row['state'] == 'done' else Qt.CheckState.Unchecked)
                self.tasks.addItem(item)
        self.tasks.blockSignals(False)

    def add_task(self):
        if not self.project_id or self.archived:
            return
        try:
            self.service.add_task(self.project_id, self.task_input.text())
            self.task_input.clear()
            self.reload_tasks()
            self.reload_progress(); self.reload_units()
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, '할 일', str(exc))

    def task_changed(self, item):
        if not item:
            return
        try:
            self.service.set_task_done(item.data(Qt.ItemDataRole.UserRole),
                                       item.checkState() == Qt.CheckState.Checked)
            self.reload_tasks()
            self.reload_progress(); self.reload_units()
        except ValueError as exc:
            QMessageBox.warning(self, '할 일', str(exc))

    def reload_journals(self):
        self.journal_list.blockSignals(True)
        self.journal_list.clear()
        if self.project_id:
            for row in self.service.journals(self.project_id):
                item = QListWidgetItem(row['day'] + ' · ' + row['title'])
                item.setData(Qt.ItemDataRole.UserRole, row['id'])
                self.journal_list.addItem(item)
        self.journal_list.blockSignals(False)

    def new_journal(self):
        if not self.project_id or self.archived:
            return
        self.journal_list.blockSignals(True)
        self.journal_list.setCurrentRow(-1)
        self.journal_list.blockSignals(False)
        self.journal_id = None
        self.day.setDate(QDate.fromString(work_day(), 'yyyy-MM-dd'))
        title, body, ids = self.service.journal_template(self.project_id)
        self.journal_title.setText(title)
        self.journal_body.setPlainText(body)
        self.journal_record_ids = ids

    def load_journal(self, item, previous=None):
        if not item or not self.project_id:
            return
        journal_id = item.data(Qt.ItemDataRole.UserRole)
        row = self.service.journal(self.project_id, journal_id)
        if not row:
            return
        self.journal_id = journal_id
        self.day.setDate(QDate.fromString(row['day'], 'yyyy-MM-dd'))
        self.journal_title.setText(row['title'])
        self.journal_body.setPlainText(row['body'])
        self.journal_record_ids = json.loads(row['record_ids_json'])

    def save_journal(self):
        if not self.project_id or self.archived:
            return
        try:
            self.journal_id = self.service.save_journal(
                self.project_id, self.day.date().toString('yyyy-MM-dd'),
                self.journal_title.text(), self.journal_body.toPlainText(),
                self.journal_record_ids, self.journal_id,
            )
            self.reload_journals()
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, '일지 저장', str(exc))

    def reload_progress(self):
        if not self.project_id: return
        self.child_list.clear()
        children=self.workspace.structure.children(self.project_id)
        for c in children:
            item=QListWidgetItem(c['name']+' · '+self.workspace.structure.lifecycle(c['id'])['status'])
            item.setData(Qt.ItemDataRole.UserRole,c['id']); self.child_list.addItem(item)
        self.child_list.setVisible(bool(children))
        self.progress_tasks.blockSignals(True); self.progress_tasks.clear()
        ids=self.workspace.structure.descendants(self.project_id) if self.is_project else [self.project_id]
        for pid in ids:
            if pid!=self.project_id and self.workspace.structure.lifecycle(pid)['status'] in ('completed','abandoned'):continue
            for task in self.service.tasks(pid):
                if task['state']!='open': continue
                label=task['title'] if pid==self.project_id else self.service.db.execute('SELECT name FROM para_space WHERE id=?',(pid,)).fetchone()[0]+' · '+task['title']
                item=QListWidgetItem(label); item.setData(Qt.ItemDataRole.UserRole,task['id'])
                if not self.archived:
                    item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable); item.setCheckState(Qt.CheckState.Unchecked)
                self.progress_tasks.addItem(item)
        if not self.progress_tasks.count():
            placeholder=QListWidgetItem('지금 남은 할 일이 없어요. 필요할 때만 추가하세요.'); placeholder.setFlags(Qt.ItemFlag.ItemIsEnabled); self.progress_tasks.addItem(placeholder)
        self.progress_tasks.blockSignals(False)
        profile=self.workspace.profile(self.project_id)
        latest=self.workspace.work.list_units(self.project_id)
        change=next((u for u in latest if u['kind'] in ('capture','agent')),None)
        self.latest_change.setText('최근 변화 · '+change['title'] if change else '')
        self.latest_change.setVisible(bool(change))
        c=self.service.db.execute('''SELECT c.* FROM pc_work_context c JOIN pc_work_unit u ON u.id=c.unit_id
            WHERE u.project_id=? AND c.kind IN ('feedback','result','decision','next_action','reason','learning','intent') AND NOT (u.kind='planning' AND c.kind='intent') ORDER BY c.recorded_at DESC LIMIT 1''',(self.project_id,)).fetchone()
        author={'user':'내 기록','ai_agent':'AI 작성','ai_suggestion':'AI 제안'}
        context_label={'feedback':'피드백','result':'결과','decision':'결정','next_action':'다음 행동','reason':'이유','learning':'배운 점','intent':'의도'}
        self.recent_feedback.setText(f"{context_label[c['kind']]} · {author[c['author']]} · {c['body'][:260]}" if c else '')
        self.recent_feedback.setVisible(bool(c))
        self.progress_hint.setText('기존 프로젝트의 목표를 한 번 확인하면 이후 반복해서 묻지 않습니다.' if self.is_project and not profile and not self.archived else '')
        self.progress_prompt.setVisible(bool(self.progress_hint.text()))
        self.metrics.clear()
        for m in self.workspace.measurements(self.project_id)[:8]:
            i=QListWidgetItem(f"{m['measured_on']} · {m['label']}: {m['value']} {m['unit']}")
            i.setData(Qt.ItemDataRole.UserRole,(m['evidence_record_id'],m['evidence_path'],m['evidence_sha'])); self.metrics.addItem(i)
        self.metrics.setVisible(bool(self.metrics.count()))
        self.measure_button.setVisible(not self.archived)
        if not change and not c and not self.metrics.count():
            self.latest_change.setText('아직 진행 정보가 없어요. 평소처럼 작업하면 변화가 여기에 표시됩니다.')
            self.latest_change.show()
        self.reload_supporter(change,c)

    def reload_supporter(self, change, context):
        questions=self.workspace.work.questions(self.project_id) if not self.archived else []
        question=questions[0] if questions else None
        origin=None
        if question and question['unit_id']:
            origin=self.service.db.execute('SELECT id,title FROM pc_work_unit WHERE id=?',(question['unit_id'],)).fetchone()
        lines=[]
        relevant=origin if origin else change
        if relevant:
            lines.append(('이번 작업 · ' if origin else '최근 작업 · ')+relevant['title'])
            summary=self.service.db.execute('SELECT known_summary FROM pc_work_review WHERE unit_id=?',(relevant['id'],)).fetchone()
            if summary:lines.append('AI 작업 정리 · '+summary['known_summary'][:500])
        if origin:
            # Do not display a newer, unrelated activity when answering an older question.
            known=self.service.db.execute("""SELECT body FROM pc_work_context WHERE unit_id=? AND author='user'
                ORDER BY recorded_at DESC LIMIT 1""",(origin['id'],)).fetchone()
            if known:lines.append('사용자가 보완한 맥락 · '+known['body'][:260])
        else:
            if context: lines.append('최근에 남긴 맥락 · '+context['body'][:260])
            task=next((t for t in self.service.tasks(self.project_id) if t['state']=='open'),None)
            if task: lines.append('아직 할 일 · '+task['title'])
            result=self.workspace.measurements(self.project_id)
            if result:
                m=result[0]; lines.append(f"최근 결과 · {m['label']}: {m['value']} {m['unit']}".rstrip())
        self.support_overview.setText('\n'.join(lines) if lines else '아직 확인할 작업 기록이 없습니다. 진행하면서 필요한 정보를 모아갈게요.')
        new_id=question['id'] if question else None
        if self.active_question!=new_id:
            self.response.clear(); self.support_followup.setChecked(False)
        self.active_question=new_id
        self.question.setText(question['question'] if question else '')
        benefit=question['benefit'] if question else ''
        self.question_benefit.setText(benefit); self.question_benefit.setVisible(bool(benefit))
        kind=question['target_kind'] if question else ''
        topic=question['resource_topic'] if question else ''
        followup='다음 할 일로 추가하기' if kind=='next_action' else ('배운 점을 '+topic+' Resource에 남기기' if kind=='learning' and topic else '')
        self.support_followup.setText(followup); self.support_followup.setVisible(bool(followup))
        self.question_context.setText('관련 작업 · '+origin['title'] if origin else '')
        self.question_context.setVisible(bool(origin))
        self.support_unit=question['unit_id'] if question and origin else None
        self.support_evidence.setVisible(bool(self.support_unit))
        self.supporter.setVisible(bool(question)); self.support_empty.setVisible(not question)

    def open_support_evidence(self):
        if not getattr(self,'support_unit',None):return
        self.tabs.setCurrentIndex(2); self.change_tabs.setCurrentIndex(0)
        for row in range(self.units.count()):
            if self.units.item(row).data(Qt.ItemDataRole.UserRole)==self.support_unit:
                self.units.setCurrentRow(row); break

    def open_metric_evidence(self,item):
        rid,path,expected=item.data(Qt.ItemDataRole.UserRole)
        if rid and self.open_record:
            if not self.embedded:self.close()
            self.open_record([rid])
        elif path and Path(path).is_file():
            from .managed_workspace import digest
            if digest(Path(path))==expected:QDesktopServices.openUrl(QUrl.fromLocalFile(path))
            else:QMessageBox.information(self,'결과 근거','기존 자료가 바뀌었습니다. 정확한 원본 버전을 아직 확보하지 못했습니다.')

    def add_progress_task(self):
        if not self.project_id or self.archived or not self.quick_task.text().strip(): return
        try:
            self.service.add_task(self.project_id,self.quick_task.text()); self.quick_task.clear()
            self.reload_progress(); self.reload_tasks(); self.reload_units()
        except (OSError,ValueError) as e: QMessageBox.warning(self,'할 일',str(e))

    def progress_task_changed(self,item):
        if self.archived: return
        if item.data(Qt.ItemDataRole.UserRole) and item.checkState()==Qt.CheckState.Checked:
            self.service.set_task_done(item.data(Qt.ItemDataRole.UserRole),True)
            self.reload_progress(); self.reload_tasks(); self.reload_units()

    def reload_units(self):
        previous=self.selected_unit()
        self.units.clear(); self.unit_detail.clear(); self.unit_open_button.setEnabled(False)
        labels={'capture':'파일 변화','agent':'AI 작업','manual':'사용자 기록','planning':'계획'}
        selected=0
        for u in self.workspace.work.list_units(self.project_id):
            item=QListWidgetItem(u['title'])
            item.setData(ROW_SUBTITLE,u['observed_at'][:16].replace('T',' ')+'  ·  '+labels.get(u['kind'],u['kind']))
            item.setToolTip(u['title']); item.setData(Qt.ItemDataRole.UserRole,u['id']); self.units.addItem(item)
            if u['id']==previous:selected=self.units.count()-1
        if self.units.count(): self.units.setCurrentRow(selected)

    def selected_unit(self):
        item=self.units.currentItem()
        return item.data(Qt.ItemDataRole.UserRole) if item else None

    def show_unit(self,item,previous=None):
        unit=self.selected_unit()
        if not unit:
            self.unit_detail.clear()
            if hasattr(self,'unit_open_button'):self.unit_open_button.setEnabled(False)
            return
        current=self.units.currentItem()
        lines=[current.text(),current.data(ROW_SUBTITLE),'']
        contexts=self.workspace.work.contexts(unit)
        labels={'user':'나','ai_agent':'AI 작성','ai_suggestion':'AI 제안'}
        context_labels={'feedback':'피드백','result':'결과','decision':'결정','reason':'이유','intent':'의도','next_action':'다음 행동','learning':'배운 점','observation':'관찰·메모','task_state':'할 일 상태'}
        human=[c for c in contexts if c['author']=='user']
        if human:
            lines.append('사용자가 보완한 맥락')
            lines.extend(f"[{context_labels.get(c['kind'],c['kind'])}] {c['body']}" for c in human)
            lines.append('')
        review=self.service.db.execute('SELECT known_summary FROM pc_work_review WHERE unit_id=?',(unit,)).fetchone()
        if review:lines.extend(['사용자 보완 전 AI 요약' if human else 'AI가 정리한 작업 내용',review['known_summary'],''])
        evidence=self.workspace.work.evidence(unit)
        if evidence:
            lines.append('실제 파일 변화'); lines.extend('  • '+r['title'] for r in evidence); lines.append('')
        other=[c for c in contexts if c['author']!='user']
        if other:
            lines.append('AI 작성·제안 맥락')
            for c in other:lines.append(f"[{labels.get(c['author'],c['author'])} · {context_labels.get(c['kind'],c['kind'])}] {c['body']}")
        for task in self.workspace.work.tasks_for_unit(unit): lines.append('연결된 할 일: '+task['title'])
        artifacts=self.workspace.context_artifacts(unit)
        for artifact in artifacts:
            lines.append('첨부 근거: '+Path(artifact['path']).name+(' · 원본 버전 확보됨' if artifact['record_id'] else ' · 다음 수집에서 버전 확인'))
        if len(lines)==3:lines.append('이 작업에 연결된 추가 기록이 아직 없습니다.')
        self.unit_detail.setPlainText('\n'.join(lines))
        self.unit_open_button.setEnabled(bool(self.open_record and (evidence or any(a['record_id'] for a in artifacts))))

    def save_unit_learning(self):
        unit=self.selected_unit()
        if not unit:return
        rows=[c for c in self.workspace.work.contexts(unit) if c['kind'] in ('learning','decision','reason','result','feedback')]
        if not rows:
            QMessageBox.information(self,'Resource','먼저 이 작업에 배운 점이나 판단 근거를 남겨주세요.');return
        options=[f"{i+1}. [{c['author']}] {c['body'][:100]}" for i,c in enumerate(rows)]
        value,ok=QInputDialog.getItem(self,'Resource에 남기기','다시 활용할 내용',options,0,False)
        if not ok:return
        name,ok=QInputDialog.getText(self,'Resource에 남기기','지식 주제 이름')
        if not ok or not name.strip():return
        key,ok=QInputDialog.getText(self,'Resource에 남기기','짧은 항목 이름',text=rows[options.index(value)]['body'][:60])
        if not ok or not key.strip():return
        try:
            rid=self.workspace.wiki.topic(name)
            self.workspace.wiki.from_context(rid,rows[options.index(value)]['id'],key)
            self.workspace.wiki.render(rid)
            QMessageBox.information(self,'Resource','선택한 기록과 출처를 개인 위키에 연결했습니다.')
        except (OSError,ValueError) as e:QMessageBox.warning(self,'Resource',str(e))

    def open_unit_records(self):
        unit=self.selected_unit()
        if not unit or not self.open_record:return
        ids=list(dict.fromkeys([r['id'] for r in self.workspace.work.evidence(unit)]+[r['record_id'] for r in self.workspace.context_artifacts(unit) if r['record_id']]))
        if ids:
            if not self.embedded:self.close()
            self.open_record(ids)

    def answer_supporter(self):
        if not self.active_question:return
        q=next((x for x in self.workspace.work.questions(self.project_id) if x['id']==self.active_question),None)
        if not q:return
        body=self.response.text().strip(); followup=self.support_followup.isVisible() and self.support_followup.isChecked()
        if self.workspace.work.answer(q['id'],body):
            try:
                if followup and q['unit_id'] and q['target_kind']=='next_action':
                    task=self.service.add_task(self.project_id,body)
                    self.workspace.work.attach_task(q['unit_id'],task)
                elif followup and q['unit_id'] and q['target_kind']=='learning' and q['resource_topic']:
                    ctx=self.service.db.execute('''SELECT c.id FROM pc_work_context c JOIN context_answer a ON a.id=c.source_id
                        WHERE a.question_id=? AND c.unit_id=? AND c.author='user' AND c.kind='learning' ''',(q['id'],q['unit_id'])).fetchone()
                    if ctx:
                        topic=self.workspace.wiki.topic(q['resource_topic'])
                        self.workspace.wiki.from_context(topic,ctx[0],body[:80])
                        self.workspace.wiki.render(topic)
            except (OSError,ValueError) as exc:
                QMessageBox.warning(self,'추가 연결','답변은 저장했습니다. 추가 연결만 실패했습니다: '+str(exc))
            self.reload_tasks(); self.reload_progress(); self.reload_units()

    def skip_supporter(self):
        if self.active_question:
            self.workspace.work.dismiss(self.active_question); self.reload_progress(); self.reload_units()

    def add_context(self,unit=None):
        if not self.project_id or self.archived:return
        kinds={'피드백':'feedback','이렇게 결정한 이유':'reason','결정':'decision','결과':'result','배운 점':'learning','다음 행동':'next_action','메모·관찰':'observation'}
        dialog=QDialog(self); dialog.setWindowTitle('기록 보완'); dialog.resize(490,330); form=QVBoxLayout(dialog)
        form.addWidget(QLabel('지금 필요한 맥락만 남기세요.'))
        choice=QComboBox()
        for label,kind in kinds.items():choice.addItem(label,kind)
        form.addWidget(choice)
        body=QTextEdit(); body.setPlaceholderText('내가 내린 결정, 받은 피드백, 다음 행동 등'); form.addWidget(body,1)
        evidence=QLineEdit(); evidence.setReadOnly(True); evidence.setPlaceholderText('관련 문서·이미지·기존 녹음 파일 (선택)'); form.addWidget(evidence)
        browse=QPushButton('근거 파일 선택'); browse.clicked.connect(lambda:evidence.setText(QFileDialog.getOpenFileName(dialog,'관련 자료')[0])); form.addWidget(browse)
        create_task=QCheckBox('다음 할 일로도 연결'); create_task.hide(); form.addWidget(create_task)
        choice.currentIndexChanged.connect(lambda:create_task.setVisible(choice.currentData()=='next_action'))
        row=QHBoxLayout(); save=QPushButton('저장'); save.clicked.connect(dialog.accept); row.addWidget(save)
        cancel=QPushButton('건너뛰기'); cancel.clicked.connect(dialog.reject); row.addWidget(cancel); form.addLayout(row)
        if dialog.exec()!=QDialog.DialogCode.Accepted or not body.toPlainText().strip():return
        try:
            text=body.toPlainText().strip(); kind=choice.currentData()
            task=self.service.add_task(self.project_id,text) if kind=='next_action' and create_task.isChecked() else None
            self.workspace.record_context(self.project_id,kind,text,unit,task,evidence.text() or None)
            self.reload_tasks(); self.reload_units(); self.reload_progress()
        except (OSError,ValueError) as e: QMessageBox.warning(self,'기록 보완',str(e))

    def review_work(self):
        if not self.project_id or self.archived:return
        self.tabs.setCurrentIndex(2); self.change_tabs.setCurrentIndex(1); self.new_journal()

    def add_measurement(self):
        if not self.project_id or self.archived:return
        dialog=QDialog(self); dialog.setWindowTitle('실제 결과 기록'); form=QVBoxLayout(dialog)
        label=QLineEdit(); label.setPlaceholderText('예: 모의시험 점수'); form.addWidget(label)
        value=QLineEdit(); value.setPlaceholderText('실제 측정값'); form.addWidget(value)
        unit=QLineEdit(); unit.setPlaceholderText('단위 (선택)'); form.addWidget(unit)
        day=QDateEdit(QDate.currentDate()); day.setCalendarPopup(True); form.addWidget(day)
        source=QLineEdit(); source.setReadOnly(True); source.setPlaceholderText('결과 자료 (선택)'); form.addWidget(source)
        choose=QPushButton('결과 자료 선택'); choose.clicked.connect(lambda:source.setText(QFileDialog.getOpenFileName(dialog,'결과 자료')[0])); form.addWidget(choose)
        button=QPushButton('저장'); button.clicked.connect(dialog.accept); form.addWidget(button)
        if dialog.exec()==QDialog.DialogCode.Accepted:
            try:
                self.workspace.measurement(self.project_id,label.text(),value.text(),unit.text(),day.date().toString('yyyy-MM-dd'),source.text() or None)
                self.reload_units(); self.reload_progress()
            except (ValueError,OSError) as e: QMessageBox.warning(self,'실제 결과',str(e))

    def open_resources(self,checked=False,initial_query=''):
        dialog=QDialog(self); dialog.setWindowTitle('개인 위키 · 참고 자료'); dialog.resize(860,570)
        layout=QVBoxLayout(dialog); search=QLineEdit(); search.setPlaceholderText('Resource 검색 · 비워두면 프로젝트 관련 자료'); layout.addWidget(search)
        split=QSplitter(Qt.Orientation.Horizontal)
        left=QWidget(); column=QVBoxLayout(left); column.setContentsMargins(0,0,8,0)
        title=QLabel('주제'); title.setObjectName('section'); column.addWidget(title)
        topics=QListWidget(); column.addWidget(topics,2)
        title=QLabel('관련 지식과 자료'); title.setObjectName('section'); column.addWidget(title)
        entries=QListWidget(); column.addWidget(entries,2); split.addWidget(left)
        right=QWidget(); column=QVBoxLayout(right); column.setContentsMargins(8,0,0,0)
        title=QLabel('내용과 출처'); title.setObjectName('section'); column.addWidget(title)
        detail=QTextEdit(); detail.setReadOnly(True); column.addWidget(detail,1); split.addWidget(right); split.setSizes([260,570])
        layout.addWidget(split,1)
        def load():
            topics.clear()
            rows=self.workspace.wiki.find(search.text()) if search.text().strip() or not self.project_id else self.workspace.related(self.project_id)
            for r in rows:
                i=QListWidgetItem(r['name']); i.setData(Qt.ItemDataRole.UserRole,r['id']); topics.addItem(i)
        def select(item,_old=None):
            entries.clear(); detail.clear()
            if item:
                for e in self.workspace.wiki.entries(item.data(Qt.ItemDataRole.UserRole)):
                    i=QListWidgetItem(e['entry_key']); i.setData(Qt.ItemDataRole.UserRole,e['id']); entries.addItem(i)
                if entries.count(): entries.setCurrentRow(0)
        def describe(item,_old=None):
            detail.clear()
            if not item:return
            eid=item.data(Qt.ItemDataRole.UserRole)
            e=self.service.db.execute('SELECT * FROM pc_resource_entry WHERE id=?',(eid,)).fetchone()
            sources=self.workspace.wiki.evidence(eid)
            detail.setPlainText(e['body']+'\n\n출처:\n'+'\n'.join((r['project_name'] or '독립 자료')+' · '+(r['record_title'] or r['work_title'] or '') for r in sources))
        def copy():
            i=entries.currentItem(); t=topics.currentItem()
            if not i or not t or not self.project_id or self.archived:return
            evidence=self.workspace.wiki.evidence(i.data(Qt.ItemDataRole.UserRole))
            sources=[r for r in evidence if r['record_id']]
            if not sources:return
            names=[f"{n+1}. {r['project_name'] or '자료'} · {r['record_title'] or r['record_id']}" for n,r in enumerate(sources)]
            name,ok=QInputDialog.getItem(dialog,'참고 자료 가져오기','사용할 원본 버전',names,0,False)
            if not ok:return
            try:
                path=self.workspace.wiki.copy_to_project(t.data(Qt.ItemDataRole.UserRole),self.project_id,sources[names.index(name)]['record_id'])
                QMessageBox.information(dialog,'참고 자료',str(path))
            except (ValueError,OSError) as e: QMessageBox.warning(dialog,'참고 자료',str(e))
        def link():
            t=topics.currentItem()
            if not t or not self.project_id or not self.is_project or self.archived:return
            self.workspace.structure.connect(self.project_id,t.data(Qt.ItemDataRole.UserRole),'resource_reference','사용자가 선택한 참고 자료')
            search.clear(); load()
        search.textChanged.connect(load); topics.currentItemChanged.connect(select); entries.currentItemChanged.connect(describe)
        row=QHBoxLayout()
        if self.project_id and not self.archived:
            button=QPushButton('프로젝트에 연결'); button.clicked.connect(link); row.addWidget(button)
            button=QPushButton('선택 원본의 작업용 사본 만들기'); button.clicked.connect(copy); row.addWidget(button)
        def worklog():
            t=topics.currentItem()
            if not t:return
            log=self.workspace.wiki.log(t.data(Qt.ItemDataRole.UserRole))
            info=QDialog(dialog); info.setWindowTitle('Resource 변화 이력'); info.resize(650,430); box=QVBoxLayout(info)
            body=QTextEdit(); body.setReadOnly(True); body.setPlainText('\n\n'.join(f"{r['occurred_at']} · v{r['revision']} · {r['action']}\n이전: {r['old_body'] or '-'}\n현재: {r['new_body']}" for r in log) or '아직 변화 이력이 없습니다.')
            box.addWidget(body); info.exec()
        button=QPushButton('Worklog'); button.clicked.connect(worklog); row.addWidget(button)
        layout.addLayout(row); search.setText(initial_query); load()
        if topics.count():topics.setCurrentRow(0)
        dialog.exec()

    def finish_project(self):
        if not self.project_id or not self.is_project:return
        pid=self.project_id; status=self.workspace.structure.lifecycle(pid)['status']
        if status in ('completed','abandoned','paused'):
            self.workspace.resume(pid); self.reload_projects(pid); self.select_project(self.projects.currentItem()); return
        dialog=QDialog(self); dialog.setWindowTitle('프로젝트 정리'); dialog.resize(500,440); form=QVBoxLayout(dialog)
        form.addWidget(QLabel('지금까지의 변화와 남은 일을 확인하세요. 답변은 선택입니다.'))
        snapshot=QTextEdit(); snapshot.setReadOnly(True)
        snapshot.setPlainText('\n'.join([u['title'] for u in self.workspace.work.list_units(pid)[:6]]+['남은 할 일: '+t['title'] for t in self.service.tasks(pid) if t['state']=='open']))
        form.addWidget(snapshot)
        choice=QComboBox()
        for label,value in [('완료','completed'),('중단','abandoned'),('잠시 보류','paused')]: choice.addItem(label,value)
        form.addWidget(choice)
        result=QLineEdit(); result.setPlaceholderText('결과 · 선택'); form.addWidget(result)
        learning=QLineEdit(); learning.setPlaceholderText('배운 점 · 선택'); form.addWidget(learning)
        resource=QLineEdit(); resource.setPlaceholderText('재사용할 Resource 주제 · 선택'); form.addWidget(resource)
        button=QPushButton('정리하고 닫기'); button.clicked.connect(dialog.accept); form.addWidget(button)
        if dialog.exec()!=QDialog.DialogCode.Accepted:return
        try:
            self.workspace.finish(pid,choice.currentData(),result.text(),learning.text(),resource.text())
            self.archive_toggle.setChecked(True); self.reload_projects(pid); self.select_project(self.projects.currentItem())
        except (OSError,ValueError) as e: QMessageBox.warning(self,'프로젝트 정리',str(e))
