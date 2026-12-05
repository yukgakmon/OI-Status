# SPDX-License-Identifier: GPL-3.0-only
from .document_view import MarkdownEditor, read_document
import sys
from datetime import datetime, timedelta, timezone
from .journal_view import HistoryTree, JournalOverview
from .navigation import ParaGraph, setup_library
import json
import subprocess
import traceback
import ctypes
from ctypes import wintypes
from PySide6.QtWidgets import QLabel, QTabWidget, QTextBrowser, QProgressDialog
from html import escape
from base64 import b64encode
from PySide6.QtWidgets import QDialog, QTreeWidget, QTreeWidgetItem, QSplitter
from .project_suggestions import suggest, candidates, accept, suggest_links, accept_links
from pathlib import Path
from PySide6.QtCore import QThread, Signal, QUrl, QTimer, Qt, QStandardPaths, QEvent
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (QApplication,QMainWindow,QWidget,QVBoxLayout,QHBoxLayout,QPushButton,QLineEdit,QListWidget,QListWidgetItem,QTextEdit,QFileDialog,QMessageBox,QInputDialog,QComboBox,QAbstractItemView)
from .codex_drafts import process_pending
from .core import Library
from .folder_recommendations import recommend_folders

class Task(QThread):
    result=Signal(str)
    progress=Signal(object)
    def __init__(self,home,action):
        super().__init__()
        self.home,self.action=home,action
    def run(self):
        lib=None
        try:
            lib=Library(self.home)
            self.result.emit(str(self.action(lib)))
        except Exception as exc:
            try:
                log_dir=Path(self.home)/'logs'
                log_dir.mkdir(parents=True,exist_ok=True)
                with (log_dir/'capture_errors.log').open('a',encoding='utf-8') as stream:
                    stream.write(f'\n[{datetime.now(timezone.utc).isoformat()}] {type(exc).__name__}\n')
                    stream.write(traceback.format_exc())
            except OSError:
                pass
            self.result.emit('실패: '+str(exc))
        finally:
            if lib:
                lib.db.close()

class BrowserPageTask(QThread):
    result=Signal(object)
    def __init__(self,hwnd,parent=None):super().__init__(parent);self.hwnd=hwnd
    def run(self):
        from .manual_work import read_browser_page
        self.result.emit(read_browser_page(self.hwnd))

class Window(QMainWindow):
    def __init__(self,home,login_capture=False,capture_only=False,idle=False):
        super().__init__()
        self._closed=False
        self.capture_only=capture_only
        self.lib=Library(home)
        self.worker=None
        self.setWindowTitle('OI Status')
        self.resize(1050,720)
        widget=QWidget(); self.setCentralWidget(widget)
        layout=QVBoxLayout(widget)
        self.navigation=QTabWidget()
        for name in ('작업 공간', '자료 찾기', 'PARA 그래프'):
            self.navigation.addTab(QWidget(),name)
        self.navigation.setMaximumHeight(self.navigation.tabBar().sizeHint().height()+6)
        layout.addWidget(self.navigation)
        self.first_use_resume=QPushButton('첫 자료 정리 계속하기')
        self.first_use_resume.clicked.connect(self.resume_first_use)
        self.first_use_resume.hide()
        layout.addWidget(self.first_use_resume)
        self.buttons=[]
        row=QHBoxLayout(); layout.addLayout(row)
        for title,action in [('수집 폴더 동의',self.add_source),('지금 기록하고 정리',self.checkpoint),('시작 시 정리',self.startup),('대기 기록 재처리',self.draft),('자동 처리 설정',self.toggle_auto),('PARA 공간 만들기',self.project)]:
            button=QPushButton(title);button.clicked.connect(action);row.addWidget(button);self.buttons.append(button)
        login=QPushButton('Windows 로그인 수집 설정')
        login.clicked.connect(self.toggle_login)
        layout.addWidget(login)
        settings=self.menuBar().addMenu('설정 및 수집')
        for control in [*self.buttons,login]:
            if control.text()=='대기 기록 재처리':
                review=settings.addAction('지금 AI로 정리',self.draft)
                review.setShortcut('Ctrl+Shift+J')
                self.addAction(review)
                control.setText('지금 AI로 정리  Ctrl+Shift+J')
                control.hide()
                continue
            settings.addAction(control.text(),control.click)
            control.hide()
        settings.addAction('활동 폴더 추천', self.recommend_source)
        settings.addAction('수집 제외 폴더 관리', self.manage_capture_exclusions)
        settings.addAction('첫 자료 정리 다시 보기', self.show_first_use)
        settings.addAction('기존 Library PARA 다시 제안받기', self.resort_library)
        settings.addAction('Project 작업 공간', self.show_project_management)
        settings.addAction('새 작업 빠른 시작  Ctrl+Shift+P', self.show_quick_start)
        settings.addAction('PARA 작업 공간에 자료 배치', self.review_managed_workspace)
        settings.addAction('미완료 자료 배치 다시 시도', self.retry_managed_files)
        settings.addAction('배치한 파일 되돌리기', self.revert_managed_file)
        history=QPushButton('파일 변화 이력')
        history.clicked.connect(self.show_history)
        settings.addAction('파일 변화 이력',history.click)
        history.hide()
        self.period=QListWidget()
        self.period.setMaximumHeight(112)
        self.period.setStyleSheet("QListWidget {border:0;} QListWidget::item {padding:5px 10px;} QListWidget::item:selected {background:#d5eee6;color:#173e36;}")
        self.period.setAccessibleName('수집 기록 선택')
        layout.addWidget(self.period)
        self.period.currentRowChanged.connect(self.refresh)
        self.overview=JournalOverview(self.open_journal_records)
        self.grouping=QComboBox()
        self.grouping.addItems(['시작 시 정리','하루 일지','직접 묶기'])
        saved_mode=self.lib.db.execute("SELECT value FROM pc_setting WHERE key='journal_mode'").fetchone()
        if saved_mode:self.grouping.setCurrentText(saved_mode[0])
        self.grouping.currentTextChanged.connect(self.change_grouping)
        layout.insertWidget(layout.indexOf(self.period),self.grouping)
        self.lib.db.execute("CREATE TABLE IF NOT EXISTS pc_journal_entry(id INTEGER PRIMARY KEY,day TEXT,mode TEXT,title TEXT,body TEXT,records TEXT)")
        self.overview.compose=self.compose_entry
        self.overview.open_questions=self.open_questions
        self.overview.set_date=self.set_activity_date
        self.overview.read_entries=self.read_entries
        settings.addAction('저장한 작업 일지',self.read_entries)
        layout.addWidget(self.overview,1)
        self.back_button=QPushButton('닫기')
        self.back_button.clicked.connect(self.switch_view)
        layout.addWidget(self.back_button)
        self.journal_detail=False
        self.purpose=QComboBox();self.purpose.addItems(['과거 기록 찾기','중단한 일 이어 하기','새 결과물에 활용하기']);layout.addWidget(self.purpose)
        self.query=QLineEdit();self.query.setPlaceholderText('찾을 주제 또는 Project 이름');self.query.textChanged.connect(self.refresh);layout.addWidget(self.query)
        self.spaces=QComboBox()
        self.spaces.currentIndexChanged.connect(self.refresh)
        layout.addWidget(self.spaces)
        self.space_info=QLabel()
        self.space_info.setWordWrap(True)
        layout.addWidget(self.space_info)
        self.intent=QLineEdit();self.intent.setPlaceholderText('활용 목적: 예) 토익 공부 경험으로 유튜브 영상 만들기');layout.addWidget(self.intent)
        self.items=QListWidget();self.items.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection);self.items.itemSelectionChanged.connect(self.detail);layout.addWidget(self.items)
        self.tabs=QSplitter(Qt.Orientation.Horizontal)
        layout.addWidget(self.tabs)
        self.preview=QTextEdit();self.preview.setReadOnly(True)
        summary_panel=QWidget()
        summary_layout=QVBoxLayout(summary_panel)
        summary_layout.addWidget(self.preview)
        formatted=QPushButton('기록 설명 · 서식과 원문 보기')
        formatted.clicked.connect(self.read_description)
        summary_layout.addWidget(formatted)
        self.tabs.addWidget(summary_panel)
        panel=QWidget()
        evidence_layout=QVBoxLayout(panel)
        self.versions=QComboBox()
        self.evidence=QTextBrowser()
        evidence_layout.addWidget(QLabel('파일 변화  ·  비교할 버전'))
        read=QPushButton('선택한 버전 원본 보기')
        read.clicked.connect(self.read_version)
        evidence_layout.addWidget(read)
        evidence_layout.addWidget(self.versions)
        evidence_layout.addWidget(self.evidence)
        self.version_notes=QTextBrowser()
        self.version_notes.setMaximumHeight(74)
        evidence_layout.addWidget(self.version_notes)
        note_row=QHBoxLayout()
        evidence_layout.addLayout(note_row)
        self.version_note=QLineEdit()
        self.version_note.setPlaceholderText('이 버전에 남기고 싶은 생각이나 작업 이유')
        self.version_note.returnPressed.connect(self.save_version_note)
        note_row.addWidget(self.version_note)
        save_note=QPushButton('메모 추가')
        save_note.clicked.connect(self.save_version_note)
        note_row.addWidget(save_note)
        self.tabs.addWidget(panel)
        self.tabs.setSizes([350,580])
        self.versions.currentIndexChanged.connect(self.display_version)
        self.question_label=QLabel()
        self.question_label.setWordWrap(True)
        layout.addWidget(self.question_label)
        self.answer_row=QWidget()
        answer_layout=QHBoxLayout(self.answer_row)
        self.answer_input=QLineEdit()
        self.answer_input.setPlaceholderText('답변을 입력하고 Enter를 누르세요')
        self.answer_input.returnPressed.connect(self.answer)
        answer_layout.addWidget(self.answer_input)
        submit=QPushButton('확인')
        submit.clicked.connect(self.answer)
        answer_layout.addWidget(submit)
        layout.addWidget(self.answer_row)
        self.answer_row.hide()
        row=QHBoxLayout();layout.addLayout(row)
        for title,action in [('현재 원본 열기',self.open_source),('PARA 연결·수정',self.link),('초안 수정·확정',self.confirm),('선택 자료 내보내기',self.export)]:
            button=QPushButton(title);button.clicked.connect(action);row.addWidget(button);self.buttons.append(button)
        self.accept_button=QPushButton('선택한 Project 연결 확정')
        self.accept_button.clicked.connect(self.accept_proposed_links)
        layout.addWidget(self.accept_button)
        self.change_link_button=QPushButton('선택 기록을 다른 공간에 연결')
        self.change_link_button.clicked.connect(self.link)
        layout.addWidget(self.change_link_button)
        self.items.itemSelectionChanged.connect(self.update_accept_button)
        from PySide6.QtCore import QDate
        from PySide6.QtWidgets import QDateEdit
        day=(datetime.now(timezone(timedelta(hours=9)))-timedelta(hours=5)).date()
        self.note_date=QDateEdit(QDate(day.year,day.month,day.day))
        self.note_date.setCalendarPopup(True)
        self.note_date.setDisplayFormat("yyyy-MM-dd '· 내 일지'")
        layout.addWidget(self.note_date)
        self.journal=MarkdownEditor('')
        self.journal.setMaximumHeight(140)
        self.journal.edit.setPlaceholderText('오늘 떠오른 생각이나 메모를 자유롭게 남겨보세요.')
        self.note_key='journal:'+day.isoformat()
        saved=self.lib.db.execute('SELECT value FROM pc_setting WHERE key=?',(self.note_key,)).fetchone()
        self.journal.edit.setPlainText(saved[0] if saved else '')
        self.journal.edit.textChanged.connect(self.save_note)
        self.note_date.dateChanged.connect(self.load_note)
        layout.addWidget(self.journal)
        self.journal_dialog=QDialog(self)
        self.journal_dialog.setWindowTitle('일지')
        self.journal_dialog.resize(800,600)
        journal_layout=QVBoxLayout(self.journal_dialog)
        journal_layout.addWidget(self.note_date)
        journal_layout.addWidget(self.journal,1)
        self.journal.setMaximumHeight(16777215)
        saved_button=QPushButton('저장한 작업 일지')
        saved_button.clicked.connect(self.read_entries)
        journal_layout.addWidget(saved_button)
        compose_button=QPushButton('최근 변화로 일지 만들기')
        compose_button.clicked.connect(lambda:self.compose_entry('작업 일지',list(getattr(self,'journal_bodies',{}))))
        journal_layout.addWidget(compose_button)
        tools_row=QHBoxLayout()
        layout.insertLayout(1,tools_row)
        tools_row.addStretch()
        for title,action in [('Project',self.show_project_management),('자료 배치 검토',self.review_managed_workspace),('작업 이력',self.show_history),('일지',self.show_journal)]:
            button=QPushButton(title)
            button.clicked.connect(action)
            tools_row.addWidget(button)
        self.graph=ParaGraph(self.lib,self)
        layout.addWidget(self.graph,1)
        self.desk=QSplitter(Qt.Orientation.Horizontal)
        layout.insertWidget(layout.indexOf(self.graph),self.desk,1)
        self.desk.addWidget(self.overview)
        self.timeline_panel=QWidget()
        self.overview.timeline_layout=QVBoxLayout(self.timeline_panel)
        self.desk.addWidget(self.timeline_panel)
        self.inspector=QWidget()
        inspection=QVBoxLayout(self.inspector)
        for part in (self.back_button,self.items,self.tabs,self.question_label,self.answer_row,self.accept_button,self.change_link_button):
            inspection.addWidget(part,1 if part is self.tabs else 0)
        self.detail_dialog=QDialog(self)
        self.detail_dialog.setWindowTitle('작업의 변화와 맥락')
        self.detail_dialog.resize(1120,760)
        self.detail_dialog.setWindowModality(Qt.WindowModality.WindowModal)
        QVBoxLayout(self.detail_dialog).addWidget(self.inspector)
        self.overview.show_home=self.show_recent_home
        self.desk.setSizes([280,510,420])
        self.desk.setStretchFactor(1,2)
        self.resize(1280,800)
        self.overview.close_detail=self.close_recent_detail
        self.back_button.setText('파일 상세 닫기')
        self.back_button.clicked.disconnect()
        self.back_button.clicked.connect(self.close_recent_detail)
        self._legacy_recent=False
        from .project_management_view import ProjectManagementDialog
        self.project_dialog=ProjectManagementDialog(self.lib,self,open_record=self.open_journal_records,embedded=True,open_recent=self.show_all_recent)
        layout.addWidget(self.project_dialog,1)
        self.project_dialog.projects.currentItemChanged.connect(self.project_workspace_selected)
        self._make_floating_actions(settings)
        self.navigation.currentChanged.connect(self.navigation_changed)
        self.navigation.tabBarClicked.connect(lambda i:self.navigation_changed() if i==0 and self._legacy_recent else None)
        settings.addAction('전체 변화 기록 보기',self.show_all_recent)
        from .retrieval_view import RetrievalPanel
        self.retrieval=RetrievalPanel(self.lib)
        self.retrieval.context_lookup.clicked.connect(self.show_context_search)
        layout.addWidget(self.retrieval,1)
        self.switch_view()
        self.reuse_button=QPushButton('선택 자료로 Project 시작')
        self.reuse_button.clicked.connect(self.reuse_records)
        layout.addWidget(self.reuse_button)
        self.download_button=QPushButton('선택한 버전 저장')
        self.download_button.clicked.connect(self.download_record)
        layout.addWidget(self.download_button)
        self.folder_button=QPushButton('이 Project의 AI 작업 폴더 열기')
        self.folder_button.clicked.connect(self.workspace)
        layout.addWidget(self.folder_button)
        self.switch_view()
        self.refresh_spaces()
        self.statusBar().showMessage('시험 폴더부터 사용하세요. 수집은 폴더 동의 후 실행됩니다.')
        self.hotkey=False
        self.project_hotkey=False
        if sys.platform=='win32':
            self.hotkey=bool(ctypes.windll.user32.RegisterHotKey(wintypes.HWND(int(self.winId())), 1734, 0x4000|2|4, ord('R')))
            self.project_hotkey=bool(ctypes.windll.user32.RegisterHotKey(wintypes.HWND(int(self.winId())), 1735, 0x4000|2|4, ord('P')))
            self.statusBar().showMessage('기록하고 정리 단축키: Ctrl+Shift+R' if self.hotkey else '단축키 사용 중 · 기록하고 정리 버튼을 이용하세요')
        first=bool(self.lib.db.execute("SELECT 1 FROM pc_setting WHERE key='first_capture'").fetchone())
        review=self.lib.db.execute("SELECT value FROM pc_setting WHERE key='first_use_stage'").fetchone()
        unfinished=bool(self.lib.db.execute("SELECT 1 FROM pc_initial_collection WHERE state='planned' LIMIT 1").fetchone())
        if first or unfinished:
            self.first_use_resume.setText('첫 자료 수집 계속하기')
        from .first_sort_hierarchy import current
        pending_sort=current(self.lib.db)
        self.first_use_resume.setVisible(first or unfinished or bool(review and review[0]=='review') or bool(pending_sort))
        if not idle:
            QTimer.singleShot(0,self.startup if login_capture or first or unfinished else self.resume_pending)
            if review and review[0]=='review' and not (login_capture or first):
                QTimer.singleShot(100,lambda: None if self._closed else self.show_first_use())

    def resume_first_use(self):
        if self._closed:
            return
        first=self.lib.db.execute("SELECT 1 FROM pc_setting WHERE key='first_capture'").fetchone()
        unfinished=self.lib.db.execute("SELECT 1 FROM pc_initial_collection WHERE state='planned' LIMIT 1").fetchone()
        if first or unfinished:
            self.capture('startup')
        else:
            self.show_first_use()

    def show_first_use(self):
        """Keep the first collection's review and next action in one place."""
        if self._closed:
            return
        from .first_sort_hierarchy import current
        pending_sort=current(self.lib.db)
        if pending_sort and pending_sort['state']=='review':
            self.show_sort_review(pending_sort['id'])
            return
        existing=getattr(self,'first_use_dialog',None)
        if existing and existing.isVisible():
            existing.raise_()
            return
        dialog=QDialog(self)
        self.first_use_dialog=dialog
        dialog.setWindowTitle('내 자료로 시작하기')
        dialog.resize(780,560)
        layout=QVBoxLayout(dialog)
        heading=QLabel('모아온 자료가 어떻게 연결됐는지 살펴보세요')
        heading.setStyleSheet('font-size:19px;font-weight:600;')
        layout.addWidget(heading)
        total=self.lib.db.execute('SELECT count(*) FROM record').fetchone()[0]
        processable=self.lib.db.execute(
            "SELECT count(*) FROM pc_pending WHERE state IN ('pending','baseline','failed')"
        ).fetchone()[0]
        question_ids=[row[0] for row in self.lib.db.execute(
            "SELECT DISTINCT q.record_id FROM context_question q WHERE q.state='open'"
        )]
        undecided=self.lib.db.execute(
            "SELECT count(*) FROM pc_snapshot s WHERE NOT EXISTS (SELECT 1 FROM para_link l "
            "WHERE l.record_id=s.record_id AND l.state IN ('proposed','confirmed'))"
        ).fetchone()[0]
        placed=self.lib.db.execute(
            "SELECT count(*) FROM pc_managed_transfer WHERE state='completed'"
        ).fetchone()[0]
        summary=QLabel(f'가져온 기록 {total}개 · AI 정리 대기 {processable}개 · 연결 확인 {undecided}개 · 질문 {len(question_ids)}개 · 배치 {placed}개')
        summary.setWordWrap(True)
        layout.addWidget(summary)
        projects=QTreeWidget()
        projects.setHeaderLabels(['Project','연결된 기록','어떤 작업인가'])
        projects.setRootIsDecorated(False)
        projects.setAlternatingRowColors(True)
        rows=self.lib.db.execute('''
            SELECT p.id,p.name,p.grouping_criterion,count(DISTINCT l.record_id) AS records
            FROM pc_visible_para_space p LEFT JOIN para_link l ON l.para_space_id=p.id
                AND l.state IN ('proposed','confirmed')
            WHERE p.kind='Project' AND p.state<>'closed'
            GROUP BY p.id ORDER BY records DESC,p.name
        ''').fetchall()
        for row in rows:
            item=QTreeWidgetItem(projects)
            item.setText(0,row['name'])
            item.setText(1,str(row['records']))
            item.setText(2,row['grouping_criterion'] or '묶는 기준 확인 필요')
            item.setData(0,Qt.ItemDataRole.UserRole,row['id'])
        projects.resizeColumnToContents(0)
        projects.resizeColumnToContents(1)
        layout.addWidget(projects,1)
        detail=QLabel('Project를 선택하면 연결된 자료를 간단히 볼 수 있습니다.')
        detail.setWordWrap(True)
        layout.addWidget(detail)
        def describe_project(item):
            if item is None:return
            project_id=item.data(0,Qt.ItemDataRole.UserRole)
            records=self.lib.db.execute('''
                SELECT DISTINCT r.title FROM para_link l JOIN record r ON r.id=l.record_id
                WHERE l.para_space_id=? AND l.state IN ('proposed','confirmed')
                ORDER BY r.title LIMIT 4
            ''',(project_id,)).fetchall()
            titles=' · '.join(row[0] for row in records)
            detail.setText(item.text(2)+(('\n관련 기록: '+titles) if titles else '\n연결된 기록은 아직 없습니다.'))
        projects.currentItemChanged.connect(lambda item,_previous:describe_project(item))
        if projects.topLevelItemCount():projects.setCurrentItem(projects.topLevelItem(0))
        if not rows:
            note=QLabel('아직 Project가 없습니다. 기록을 AI로 정리하거나 그래프에서 직접 연결할 수 있습니다.')
            note.setWordWrap(True)
            layout.addWidget(note)
        actions=QHBoxLayout()
        ai=QPushButton('PARA 연결 정리하기')
        ai.setEnabled(bool(processable) or bool(pending_sort))
        if pending_sort:ai.setText('전체 구조 분석 계속하기')
        ai.clicked.connect(lambda:(dialog.close(),self.first_use_ai()))
        actions.addWidget(ai)
        questions=QPushButton('부족한 맥락 답하기')
        questions.setEnabled(bool(question_ids))
        questions.clicked.connect(lambda:(dialog.close(),self.open_questions(question_ids)))
        actions.addWidget(questions)
        graph=QPushButton('그래프에서 연결 확인·수정')
        def open_review_graph():
            selected=projects.currentItem()
            dialog.close()
            self.navigation.setCurrentIndex(2)
            self.graph.show_graph()
            if selected:
                self.graph.select(('space',selected.data(0,Qt.ItemDataRole.UserRole)),True)
        graph.clicked.connect(open_review_graph)
        actions.addWidget(graph)
        layout.addLayout(actions)
        actions=QHBoxLayout()
        placement=QPushButton('파일 위치 검토·배치')
        placement.setEnabled(bool(total) and not pending_sort)
        placement.clicked.connect(lambda:(dialog.close(),self.review_managed_workspace()))
        actions.addWidget(placement)
        start=QPushButton('Project 이어가기 또는 새로 시작')
        start.clicked.connect(lambda:(dialog.close(),self.show_project_management()))
        actions.addWidget(start)
        layout.addLayout(actions)
        later=QPushButton('나중에 계속하기')
        later.clicked.connect(dialog.close)
        layout.addWidget(later)
        dialog.show()

    def show_project_management(self, selected_project=None):
        self._legacy_recent=False
        self.navigation.setCurrentIndex(0)
        if selected_project:
            state=self.lib.db.execute("SELECT p.state,l.status FROM para_space p LEFT JOIN pc_project_lifecycle l ON l.project_id=p.id WHERE p.id=?",(selected_project,)).fetchone()
            if state and (state[0]=='closed' or state[1]=='paused'): self.project_dialog.archive_toggle.setChecked(True)
            self.project_dialog.reload_projects(selected_project)
        else:self.project_dialog.reload_projects(self.project_dialog.project_id)
        self.switch_view()

    def project_workspace_selected(self,*args):
        from .first_sort_hierarchy import current
        if self.project_dialog.project_id and not self.project_dialog.archived:
            self._last_project=self.project_dialog.project_id
        if self.project_dialog.project_id and not current(self.lib.db) and self.lib.db.execute("SELECT 1 FROM pc_setting WHERE key='first_use_stage' AND value='review'").fetchone():
            with self.lib.db:self.lib.db.execute("UPDATE pc_setting SET value='complete' WHERE key='first_use_stage'")
            self.first_use_resume.hide()

    def show_quick_start(self):
        self.show_project_management()
        QTimer.singleShot(0,self.project_dialog.create_project)

    def navigation_changed(self,*args):
        self._legacy_recent=False
        self.switch_view()

    def open_para_space(self,space_id):
        row=self.lib.db.execute('SELECT kind,name FROM para_space WHERE id=?',(space_id,)).fetchone()
        if not row:return
        if row['kind']=='Project':self.show_project_management(space_id)
        elif row['kind']=='Recource':
            self.show_project_management()
            self.project_dialog.reload_projects()
            self.project_dialog.open_resources(initial_query=row['name'])

    def show_context_search(self):
        prompt=self.retrieval.input.text().strip()
        if not prompt:
            prompt,ok=QInputDialog.getText(self,'작업 맥락 찾기','찾으려는 내용이나 프로젝트 이름')
            if not ok or not prompt.strip():return
        hits=self.project_dialog.workspace.search_context(prompt)
        dialog=QDialog(self); dialog.setWindowTitle('내 작업 맥락·Resource'); dialog.resize(800,550)
        box=QVBoxLayout(dialog); listing=QListWidget(); box.addWidget(listing,2)
        content=QTextEdit(); content.setReadOnly(True); box.addWidget(content,1)
        for hit in hits:
            item=QListWidgetItem(f"{hit['category']} · {hit['name']} · {hit['body'][:80]}"); item.setData(Qt.ItemDataRole.UserRole,hit); listing.addItem(item)
        def inspect(item,_old=None):
            if item:
                h=item.data(Qt.ItemDataRole.UserRole); content.setPlainText(f"{h['author']} · {h['kind']}\n{h['body']}")
        def open_hit():
            item=listing.currentItem()
            if not item:return
            h=item.data(Qt.ItemDataRole.UserRole); dialog.accept()
            if h['category']=='Resource':
                self.show_project_management(); self.project_dialog.open_resources(initial_query=h['name'])
            else:
                self.show_project_management(h['project_id']); self.project_dialog.tabs.setCurrentIndex(2); self.project_dialog.change_tabs.setCurrentIndex(0)
                for i in range(self.project_dialog.units.count()):
                    if self.project_dialog.units.item(i).data(Qt.ItemDataRole.UserRole)==h['unit_id']:self.project_dialog.units.setCurrentRow(i);break
        listing.currentItemChanged.connect(inspect)
        button=QPushButton('해당 작업·Resource 열기'); button.clicked.connect(open_hit); box.addWidget(button)
        if hits:listing.setCurrentRow(0)
        else:content.setPlainText('일치하는 작업 맥락이나 Resource가 없습니다.')
        dialog.exec()

    def show_all_recent(self):
        self.navigation.setCurrentIndex(0)
        self._legacy_recent=True
        self.switch_view()

    def show_sort_review(self,run_id):
        from .first_sort_review import FirstSortReview
        old=getattr(self,'hierarchy_review_dialog',None)
        if old and old.isVisible():old.raise_();return
        dialog=FirstSortReview(self.lib,run_id,self)
        self.hierarchy_review_dialog=dialog
        self.first_use_resume.show()
        def finished(_code):
            self.refresh_spaces()
            self.project_dialog.reload_projects(self.project_dialog.project_id)
            if dialog.published:
                with self.lib.db:self.lib.db.execute("INSERT OR REPLACE INTO pc_setting VALUES ('first_use_stage','review')")
                QTimer.singleShot(0,lambda:None if self._closed else self.show_first_use())
        dialog.finished.connect(finished);dialog.show()

    def resort_library(self):
        if self.capture_only:return
        from .first_sort_hierarchy import current,captured
        active=current(self.lib.db)
        if active:
            if active['state']=='review':self.show_sort_review(active['id'])
            else:self.first_use_ai()
            return
        if not captured(self.lib.db):
            QMessageBox.information(self,'다시 정리','먼저 자료를 수집하세요.');return
        if QMessageBox.question(self,'기존 Library 다시 분석','이미 수집해 둔 전체 자료와 허용된 내용을 Codex로 다시 분류합니다. 원본은 이동하지 않고 확정 연결도 그대로 둡니다. 진행할까요?')!=QMessageBox.StandardButton.Yes:return
        self.start_hierarchy_resort()

    def start_hierarchy_resort(self):
        def action(lib):
            from .first_sort_hierarchy import run,captured
            message,_complete=run(lib,captured(lib.db),mode='resort',progress=lambda done,total,stage:self.worker.progress.emit({'phase':'analyzing','done':done,'total':total,'stage':stage}))
            return message
        self.run_task(action,self.show_collection_progress,task_tag='first_use_ai')

    def first_use_ai(self):
        if self.capture_only:
            self.statusBar().showMessage('수집 전용 실행에서는 AI 정리를 시작하지 않습니다.')
            return
        if not self.auto_consent() and QMessageBox.question(
                self,'기록 정리 동의',
                '캡처한 파일 내용과 이미지를 Codex에 전달해 기록과 PARA 연결을 제안할까요?'
        )!=QMessageBox.StandardButton.Yes:
            return
        from .first_sort_hierarchy import current
        active=current(self.lib.db)
        if active:
            if active['state']=='review':self.show_sort_review(active['id']);return
            if active['mode']=='resort':self.start_hierarchy_resort();return
        self.run_task(lambda lib:process_pending(
            lib,retry_failed=True,progress=lambda done,total,stage:
                self.worker.progress.emit({'phase':'analyzing','done':done,'total':total,'stage':stage})
        ),self.show_collection_progress,task_tag='first_use_ai')

    def start_managed_project(self):
        """Open the actual PARA working folder, including for a new Project."""
        from .managed_workspace import ManagedWorkspace
        projects=self.lib.db.execute(
            "SELECT id,name FROM para_space WHERE kind='Project' AND state<>'closed' ORDER BY name"
        ).fetchall()
        labels=[row['name'] for row in projects]+['새 Project 시작']
        choice,ok=QInputDialog.getItem(self,'다음 작업','이어갈 Project를 선택하거나 새로 시작하세요.',labels,0,False)
        if not ok:return
        if choice=='새 Project 시작':
            name,ok=QInputDialog.getText(self,'새 Project','Project 이름')
            if not ok or not name.strip():return
            criterion,ok=QInputDialog.getText(self,'새 Project','이 작업에서 남기려는 결과물은 무엇인가요?')
            if not ok or not criterion.strip():return
            if any(row['name']==name.strip() for row in projects):
                QMessageBox.information(self,'Project 이름','같은 이름의 Project가 있습니다. 기존 Project를 이어서 열어 주세요.')
                return
        else:
            project_id=projects[labels.index(choice)]['id']
        saved=self.lib.db.execute("SELECT value FROM pc_setting WHERE key='managed_workspace_root'").fetchone()
        default=Path(QStandardPaths.writableLocation(QStandardPaths.StandardLocation.DocumentsLocation))/'workspace'/'PARA'
        manager=ManagedWorkspace(self.lib)
        try:
            root=manager._workspace_root(saved[0] if saved else default)
            manager._target_root(root)
            if choice=='새 Project 시작':
                from .managed_workspace import safe_part
                import re
                for part in re.split(r'[/\\]+',name.strip()):safe_part(part)
                project_id=self.lib.project(name.strip(),criterion.strip())
            folder=root/manager._space_path(project_id)
            folder.mkdir(parents=True,exist_ok=True)
        except (OSError,ValueError) as exc:
            QMessageBox.warning(self,'작업 폴더 준비',str(exc))
            return
        self.refresh_spaces()
        if not QDesktopServices.openUrl(QUrl.fromLocalFile(str(folder))):
            QMessageBox.warning(self,'작업 폴더 열기',str(folder)+'\n폴더는 준비됐지만 기본 파일 앱에서 열지 못했습니다.')
            return
        with self.lib.db:
            self.lib.db.execute("INSERT OR REPLACE INTO pc_setting VALUES ('first_use_stage','complete')")
        self.first_use_resume.hide()

    def show_journal(self):
        self.note_date.show()
        self.journal.show()
        self.journal_dialog.show()
        self.journal_dialog.raise_()
        self.journal_dialog.activateWindow()

    def load_note(self, day):
        self.note_key='journal:'+day.toString('yyyy-MM-dd')
        row=self.lib.db.execute('SELECT value FROM pc_setting WHERE key=?',(self.note_key,)).fetchone()
        self.journal.edit.blockSignals(True)
        self.journal.edit.setPlainText(row[0] if row else '')
        self.journal.edit.blockSignals(False)
        self.journal.update_preview()

    def save_note(self):
        with self.lib.db:
            self.lib.db.execute('INSERT OR REPLACE INTO pc_setting VALUES (?,?)',(self.note_key,self.journal.edit.toPlainText()))

    def nativeEvent(self,event_type,message):
        if sys.platform=='win32':
            msg=wintypes.MSG.from_address(int(message))
            if msg.message==0x0312 and msg.wParam==1734:
                if not (self.worker and self.worker.isRunning()):
                    QTimer.singleShot(0,self.checkpoint)
                return True,0
            if msg.message==0x0312 and msg.wParam==1735:
                QTimer.singleShot(0, self.show_quick_start)
                return True,0
        return super().nativeEvent(event_type,message)

    def _make_floating_actions(self,settings):
        self._last_project=None;self._last_browser=None;self._scrap_project=None
        self.floating=QWidget(None,Qt.WindowType.Tool|Qt.WindowType.WindowStaysOnTopHint|Qt.WindowType.WindowDoesNotAcceptFocus)
        self.floating.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.floating.setWindowTitle('OI Status')
        layout=QHBoxLayout(self.floating); layout.setContentsMargins(6,6,6,6)
        self.float_record=QPushButton('기록하고 정리');self.float_record.clicked.connect(self.checkpoint); layout.addWidget(self.float_record)
        self.float_scrap=QPushButton('현재 페이지 스크랩');self.float_scrap.clicked.connect(self.scrap_current_page); layout.addWidget(self.float_scrap)
        self.float_toggle=settings.addAction('최소화 중 기록 버튼 표시');self.float_toggle.setCheckable(True)
        saved=self.lib.db.execute("SELECT value FROM pc_setting WHERE key='floating_actions'").fetchone()
        self.float_toggle.setChecked(not saved or saved[0]=='yes')
        def toggle(enabled):
            with self.lib.db:self.lib.db.execute("INSERT OR REPLACE INTO pc_setting VALUES ('floating_actions',?)",('yes' if enabled else 'no',))
            self._update_floating_actions()
        self.float_toggle.toggled.connect(toggle)
        settings.addAction('현재 페이지 스크랩',self.scrap_current_page)
        settings.addAction('Codex 프로젝트 연동 켜기·끄기', self.toggle_project_agent)
        self.agent_timer=QTimer(self);self.agent_timer.setInterval(2500);self.agent_timer.timeout.connect(self.poll_project_agent)
        self._agent_capture_attempted=False;self._agent_capture_inflight=False
        if not self.capture_only:self.agent_timer.start()
        self.foreground_timer=QTimer(self);self.foreground_timer.setInterval(200);self.foreground_timer.timeout.connect(self._track_browser_focus)
        self._update_floating_actions()

    def toggle_project_agent(self):
        from .project_agent import consent,install_project_agent
        enabled=not consent(self.lib.db)
        text='현재 Project에 한해 Codex MCP에서 기록·할 일·Supporter·Resource를 조회하고 요청을 등록할까요?' if enabled else '프로젝트 MCP 조회와 요청 처리를 중지할까요? 이미 작성된 기록은 보존합니다.'
        if QMessageBox.question(self,'Codex 프로젝트 연동',text)!=QMessageBox.StandardButton.Yes:return
        with self.lib.db:self.lib.db.execute("INSERT OR REPLACE INTO pc_setting VALUES ('codex_project_consent',?)",('yes' if enabled else 'no',))
        if enabled and self.project_dialog.project_id:
            try:install_project_agent(self.lib,self.project_dialog.project_id)
            except (OSError,RuntimeError,ValueError) as exc:self.statusBar().showMessage(str(exc));return
        self.statusBar().showMessage('Codex 프로젝트 연동 '+('켜짐' if enabled else '꺼짐'))

    def poll_project_agent(self):
        if self._closed or self.capture_only or (self.worker and self.worker.isRunning()):return
        if getattr(self.project_dialog,'reference_worker',None) and self.project_dialog.reference_worker.isRunning():return
        from .project_agent import consent,drain_requests
        if not consent(self.lib.db):return
        count=drain_requests(self.lib)
        if count:
            self.statusBar().showMessage(f'Codex 연결 요청 {count}개 처리')
            if self.project_dialog.project_id:self.project_dialog.reload_progress();self.project_dialog.reload_units()
            else:self.project_dialog.reload_aggregate()
            self._agent_capture_attempted=False
        if not self._agent_capture_attempted and self.lib.db.execute("SELECT 1 FROM pc_setting WHERE key='agent_checkpoint_pending'").fetchone():
            self._agent_capture_attempted=True;self._agent_capture_inflight=True;self.capture('manual')

    def changeEvent(self,event):
        super().changeEvent(event)
        if event.type()==QEvent.Type.WindowStateChange and hasattr(self,'floating'):
            QTimer.singleShot(0,self._update_floating_actions)

    def _update_floating_actions(self):
        if self._closed or not self.isMinimized() or not self.float_toggle.isChecked() or self.capture_only:
            self.floating.hide(); self.foreground_timer.stop();self._last_browser=None;return
        self.floating.adjustSize()
        screen=QApplication.primaryScreen()
        if screen:
            area=screen.availableGeometry();self.floating.move(area.right()-self.floating.width()-16,area.bottom()-self.floating.height()-16)
        self.floating.show();self.foreground_timer.start();self._track_browser_focus()

    def _track_browser_focus(self):
        from .manual_work import foreground_window, foreground_handle
        browser=foreground_window()
        if browser:self._last_browser=browser
        elif foreground_handle()!=int(self.floating.winId()):self._last_browser=None

    def checkpoint(self):
        if self.worker and self.worker.isRunning():
            self.statusBar().showMessage('이미 기록을 처리하고 있습니다. 완료 뒤 다시 시도하세요.')
            return
        if getattr(self.project_dialog,'reference_worker',None) and self.project_dialog.reference_worker.isRunning():
            self.statusBar().showMessage('참고 파일 분류가 끝난 뒤 기록하세요.')
            return
        explicit=False
        if not self.auto_consent() and not self.capture_only:
            explicit=QMessageBox.question(self.floating if self.isMinimized() else self,'기록하고 정리','이번에만 대기 중인 작업 기록의 파일 내용과 이미지를 Codex에서 정리할까요? 아니요를 선택해도 로컬 기록은 남습니다.')==QMessageBox.StandardButton.Yes
        self.capture('manual',force_ai=explicit)
        if self.isMinimized():self.float_record.setText('정리 중…'); self.float_record.setEnabled(False)

    def scrap_current_page(self):
        from .manual_work import foreground_window, foreground_handle
        if self.capture_only:return
        if getattr(self,'browser_page_task',None) and self.browser_page_task.isRunning():return
        # Read the current foreground browser before opening any chooser.
        self._scrap_project=self.project_dialog.project_id
        hwnd=foreground_window()
        if not hwnd and foreground_handle()==int(self.floating.winId()):hwnd=self._last_browser
        if not hwnd:self.finish_scrap_page(None);return
        self.float_scrap.setText('페이지 확인 중…');self.float_scrap.setEnabled(False)
        self.browser_page_task=BrowserPageTask(hwnd,self);self.browser_page_task.result.connect(self.finish_scrap_page);self.browser_page_task.start()

    def finish_scrap_page(self,page):
        from .manual_work import save_scrap
        from .project_management import ProjectManagement
        self.float_scrap.setText('현재 페이지 스크랩');self.float_scrap.setEnabled(True)
        if self._closed:return
        if page is None:
            url,ok=QInputDialog.getText(self.floating if self.isMinimized() else self,'현재 페이지 스크랩','브라우저 주소를 가져오지 못했습니다. URL을 붙여넣으세요.')
            if not ok:return
            page=(url,'')
        pm=ProjectManagement(self.lib)
        projects=[r for r in pm.projects() if pm.structure.lifecycle(r['id'])['status']=='active']
        ids={r['id'] for r in projects}
        selected=self._scrap_project or self.project_dialog.project_id
        pid=selected if selected in ids else None
        self._scrap_project=None
        if not pid:
            if not projects:
                QMessageBox.information(self,'스크랩','먼저 프로젝트를 만들어 주세요.');return
            labels=[f"{r['name']} · {r['id'][:8]}" for r in projects]
            suggested=next((i for i,r in enumerate(projects) if r['id']==self._last_project),0)
            label,ok=QInputDialog.getItem(self.floating if self.isMinimized() else self,'스크랩','어떤 프로젝트에 저장할까요?',labels,suggested,False)
            if not ok:return
            pid=projects[labels.index(label)]['id']
        try:
            path=save_scrap(pm,pid,*page)
            self.statusBar().showMessage('스크랩 저장: '+path.name,5000)
            self.float_scrap.setText('저장 완료'); QTimer.singleShot(1600,lambda:self.float_scrap.setText('현재 페이지 스크랩'))
        except (OSError,ValueError) as exc:QMessageBox.warning(self,'스크랩',str(exc))

    @staticmethod
    def snapshot_only(lib):
        result,errors=lib.capture('manual')
        return result+(f' · 접근 오류 {len(errors)}개' if errors else '')

    def toggle_login(self):
        import winreg
        name='OI Status'
        try:
            with winreg.CreateKey(winreg.HKEY_CURRENT_USER,r'Software\Microsoft\Windows\CurrentVersion\Run') as key:
                try:
                    winreg.QueryValueEx(key,name)
                    enabled=True
                except FileNotFoundError:
                    enabled=False
                prompt='로그인 시 자동 수집을 끌까요?' if enabled else 'Windows 로그인 시 이 보관함을 열고 동의한 폴더의 변화를 수집할까요?'
                if QMessageBox.question(self,name,prompt)!=QMessageBox.StandardButton.Yes:return
                if enabled:
                    winreg.DeleteValue(key,name)
                else:
                    exe=Path(sys.executable).with_name('pythonw.exe')
                    command=subprocess.list2cmdline([str(exe),str(Path(__file__).resolve().parents[1]/'oi_status_login.pyw'),'--home',str(self.lib.home),'--login-capture'])
                    winreg.SetValueEx(key,name,0,winreg.REG_SZ,command)
            self.statusBar().showMessage('로그인 수집 꺼짐' if enabled else '로그인 수집 켜짐')
        except OSError as exc:
            QMessageBox.warning(self,name,str(exc))

    def show_recent_home(self):
        self.timeline_panel.hide()
        self.overview.show()

    def close_recent_detail(self):
        self.detail_dialog.close()
        self.journal_detail=False

    def open_journal_records(self, ids):
        self.journal_detail=True
        self.items.clearSelection()
        present={self.items.item(i).data(256) for i in range(self.items.count())}
        for rid in ids:
            if rid not in present:
                row=self.lib.db.execute('SELECT title FROM record WHERE id=?',(rid,)).fetchone()
                if row:
                    item=QListWidgetItem(row[0]);item.setData(256,rid);self.items.addItem(item)
        first=None
        for index in range(self.items.count()):
            item=self.items.item(index);match=item.data(256) in ids
            item.setHidden(not match)
            if match and first is None:first=item
        if first:
            self.items.setCurrentItem(first);self.detail()
        self.inspector.show();self.back_button.show()
        self.items.setVisible(len(ids)>1)
        self.tabs.setOrientation(Qt.Orientation.Horizontal)
        self.tabs.show();self.tabs.setSizes([300,760])
        self.change_link_button.show();self.accept_button.show()
        self.detail_dialog.show();self.detail_dialog.raise_();self.detail_dialog.activateWindow()

    def switch_view(self,*args):
        self.journal_detail=False
        mode=self.navigation.currentIndex()
        self.desk.setVisible(mode==0 and self._legacy_recent)
        self.project_dialog.setVisible(mode==0 and not self._legacy_recent)
        self.timeline_panel.hide()
        self.detail_dialog.close()
        self.tabs.setOrientation(Qt.Orientation.Vertical if mode==0 else Qt.Orientation.Horizontal)
        for widget in (self.purpose,self.query,self.intent,self.spaces,self.space_info):
            widget.setVisible(mode==1)
        if hasattr(self,'reuse_button'):
            self.reuse_button.setVisible(mode==1)
            self.download_button.setVisible(mode==1)
            self.folder_button.setVisible(mode==1)
        self.accept_button.setVisible(mode==0)
        self.change_link_button.setVisible(mode==0)
        self.update_accept_button()
        if mode!=2:self.graph.hide()
        self.items.setVisible(mode!=2)
        self.tabs.setVisible(mode!=2)
        for button in self.buttons[-4:]:
            button.setVisible(mode==1)
        self.refresh()
        self.search_visibility()
        if mode==1:self.retrieval.input.setFocus()

    def search_visibility(self):
        if not hasattr(self,'retrieval'):return
        active=self.navigation.currentIndex()==1
        self.retrieval.setVisible(active)
        if active:
            for widget in (self.desk,self.purpose,self.query,self.intent,self.spaces,self.space_info,self.project_card,self.link_card):widget.hide()
            for name in ('reuse_button','download_button','folder_button'):
                if hasattr(self,name):getattr(self,name).hide()
            for button in self.buttons[-4:]:button.hide()

    def update_accept_button(self):
        if not hasattr(self,'accept_button'):
            return
        ids=self.selected()
        count=0
        if ids:
            marks=','.join('?' for _ in ids)
            count=self.lib.db.execute(
                f"SELECT count(*) FROM para_link WHERE state='proposed' AND record_id IN ({marks})",
                ids
            ).fetchone()[0]
        self.change_link_button.setEnabled(bool(ids))
        self.accept_button.setEnabled(count>0)
        self.accept_button.setText(f'선택한 연결 제안 {count}건 확정' if count else '연결 제안 기록을 선택하세요')

    def accept_proposed_links(self):
        ids=self.selected()
        if not ids:
            return
        marks=','.join('?' for _ in ids)
        with self.lib.db:
            count=self.lib.db.execute(
                f"UPDATE para_link SET state='confirmed',created_by='user' "
                f"WHERE state='proposed' AND record_id IN ({marks})",ids
            ).rowcount
        self.refresh_spaces()
        self.statusBar().showMessage(f'Project 연결 {count}건을 확정했습니다.')

    def selected(self):
        return [item.data(256) for item in self.items.selectedItems()]
    def show_history(self):
        from datetime import datetime
        from .mcp_server import CapturedLibrary
        reader = CapturedLibrary(self.lib.home)
        dialog = QDialog(self)
        dialog.setWindowTitle('파일 변화 이력 · 전체 Library')
        dialog.resize(960,650)
        layout = QVBoxLayout(dialog)
        split = QSplitter(Qt.Orientation.Vertical)
        layout.addWidget(split)
        tree = HistoryTree()
        tree.setAlternatingRowColors(True)
        tree.setColumnWidth(0,320)
        tree.setHeaderLabels(['캡처 시점 / 파일', '변화 요약'])
        split.addWidget(tree)
        details = QTextEdit()
        details.setReadOnly(True)
        split.addWidget(details)
        groups = {}
        rows = self.lib.db.execute("""
            SELECT c.commit_oid,c.started_at,g.repo_path,e.kind,r.id,r.title,r.body
            FROM git_capture c JOIN git_capture_event g ON g.git_capture_id=c.id
            JOIN activity_event e ON e.id=g.activity_event_id
            JOIN record_evidence v ON v.activity_event_id=e.id
            JOIN record r ON r.id=v.record_id
            ORDER BY c.started_at DESC,g.repo_path
        """)
        for commit,stamp,path,kind,rid,title,body in rows:
            if commit not in groups:
                when = datetime.fromisoformat(stamp).astimezone().strftime('%m-%d %H:%M:%S')
                groups[commit] = QTreeWidgetItem(tree,['● '+when,commit[:8]])
            label = {'manual':'최초 관찰','created':'새 파일','changed':'수정'}.get(kind,kind)
            item = QTreeWidgetItem(groups[commit],[Path(path).name,label+' · '+title])
            item.setToolTip(0,path)
            item.setData(0,Qt.ItemDataRole.UserRole,(rid,body,label))
        def display(current,previous):
            data = current.data(0,Qt.ItemDataRole.UserRole) if current else None
            if not data:
                details.setPlainText('파일을 선택하면 해당 버전의 변경 내용을 볼 수 있어요.')
                return
            rid,body,label = data
            try:
                change = reader.change(rid)
                lines = [line for line in change['diff'].splitlines() if line.startswith(('+','-')) and not line.startswith(('+++','---'))]
                excerpt = '\n'.join(lines[:60]) or '줄 단위 비교를 제공하지 않는 파일입니다.'
                if len(lines)>60 or change['truncated']:
                    excerpt += '\n… 일부만 표시'
                details.setPlainText(label+' · '+change['file_name']+'\n'+body+'\n\n저장된 버전의 변경 줄 (+ 추가 / − 삭제)\n'+excerpt)
            except Exception as exc:
                details.setPlainText('변경 내용을 불러올 수 없습니다. '+str(exc))
        tree.currentItemChanged.connect(display)
        tree.expandAll()
        tree.resizeColumnToContents(0)
        if tree.topLevelItemCount():
            tree.setCurrentItem(tree.topLevelItem(0).child(0))
        else:
            details.setPlainText('아직 캡처한 파일이 없습니다.')
        dialog.exec()
    def run_task(self,action,on_progress=None,task_tag=None):
        if self.worker and self.worker.isRunning():return
        self.task_tag=task_tag
        for b in self.buttons:b.setEnabled(False)
        self.answer_row.setEnabled(False)
        self.worker=Task(self.lib.home,action)
        self.worker.result.connect(self.finished)
        if on_progress:
            self.worker.progress.connect(on_progress)
        self.worker.start()
        self.statusBar().showMessage('처리 중…')
    def finished(self,message):
        if self._closed: return
        task_tag=getattr(self,'task_tag',None)
        self.task_tag=None
        if getattr(self,'_agent_capture_inflight',False) and task_tag=='capture':
            self._agent_capture_inflight=False
            if not message.startswith('실패:'):
                with self.lib.db:self.lib.db.execute("DELETE FROM pc_setting WHERE key='agent_checkpoint_pending'")
        if getattr(self,'collection_progress',None):
            self.collection_progress.close()
            self.collection_progress=None
        for b in self.buttons:b.setEnabled(True)
        self.answer_row.setEnabled(True)
        self.statusBar().showMessage(message)
        if hasattr(self,'float_record'):
            self.float_record.setText('기록하고 정리');self.float_record.setEnabled(True)
        self.refresh_spaces()
        if self.project_dialog.project_id:
            self.project_dialog.reload_progress(); self.project_dialog.reload_units()
        else:self.project_dialog.reload_projects()
        if task_tag=='capture':
            pending=self.lib.db.execute("SELECT 1 FROM pc_initial_collection WHERE state='planned' LIMIT 1").fetchone()
            first=self.lib.db.execute("SELECT 1 FROM pc_setting WHERE key='first_capture'").fetchone()
            if pending or first:
                self.first_use_resume.setText('첫 자료 수집 계속하기')
                self.first_use_resume.show()
            roots=self.lib.db.execute("SELECT id FROM source_root WHERE enabled=1").fetchall()
            complete=all(self.lib.db.execute("SELECT 1 FROM pc_setting WHERE key=?",
                        ('baseline:'+row['id'],)).fetchone() for row in roots)
            if not message.startswith('실패:') and first and not pending and complete:
                with self.lib.db:
                    self.lib.db.execute("DELETE FROM pc_setting WHERE key='first_capture'")
                    self.lib.db.execute("INSERT OR REPLACE INTO pc_setting VALUES ('first_use_stage','review')")
                self.first_use_resume.setText('첫 자료 정리 계속하기')
                self.first_use_resume.show()
                QTimer.singleShot(200,lambda: None if self._closed else self.show_first_use())
            if message.startswith('실패:'):
                QMessageBox.warning(self,'자료 수집 실패',
                    message+'\n\n완료한 묶음은 유지됩니다. 문제를 해결한 뒤 첫 자료 수집 계속하기를 누르세요. '
                    '자세한 오류는 Library의 logs/capture_errors.log에 저장했습니다.')
        from .first_sort_hierarchy import current
        staged=current(self.lib.db)
        if staged:
            self.first_use_resume.setText('첫 자료 정리 계속하기');self.first_use_resume.show()
        if task_tag in ('first_use_ai','first_use_placement'):
            QTimer.singleShot(200,lambda: None if self._closed else self.show_first_use())
    def startup(self):
        if self._closed:
            return
        self.capture('startup')
    def auto_consent(self):
        row=self.lib.db.execute("SELECT value FROM pc_setting WHERE key='codex_auto_consent'").fetchone()
        return bool(row and row[0]=='yes')
    def toggle_auto(self):
        if self.capture_only:
            self.statusBar().showMessage('수집 전용 실행에서는 자동 AI 설정을 바꾸지 않습니다.')
            return
        row=self.lib.db.execute("SELECT value FROM pc_setting WHERE key='codex_auto_consent'").fetchone()
        if row and row[0]=='yes':
            if QMessageBox.question(self,'자동 처리 끄기','앞으로 새 기록을 Codex로 자동 처리하지 않을까요?')!=QMessageBox.StandardButton.Yes:return
            enabled=False
        else:
            if QMessageBox.question(self,'자동 처리 켜기','동의한 폴더에서 캡처한 기록의 파일 내용과 이미지를 Codex로 전달하여 초안·PARA 연결을 자동 제안할까요?')!=QMessageBox.StandardButton.Yes:return
            enabled=True
        self.lib.db.execute("INSERT INTO pc_setting(key,value) VALUES ('codex_auto_consent',?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",('yes' if enabled else 'no',))
        self.lib.db.commit()
        self.statusBar().showMessage('Codex 자동 처리 켜짐' if enabled else 'Codex 자동 처리 꺼짐')
        if enabled:self.resume_pending()
    def resume_pending(self):
        if self._closed or self.capture_only:
            return
        if not self.auto_consent():
            return
        from .first_sort import waiting
        from .first_sort_hierarchy import current
        pending_sort=current(self.lib.db)
        if pending_sort and pending_sort['state']=='review':
            self.first_use_resume.show()
            return
        if pending_sort and pending_sort['mode']=='resort':return
        if (self.lib.db.execute("SELECT 1 FROM pc_pending WHERE state='pending' LIMIT 1").fetchone()
                or waiting(self.lib.db).fetchone() or candidates(self.lib)):
            self.run_task(process_pending)
    def capture(self,trigger,force_ai=False):
        auto=(force_ai or self.auto_consent()) and not self.capture_only
        def task(lib):
            result,errors=lib.capture(trigger,progress=self.worker.progress.emit)
            if errors:
                result+=f' · 접근 오류 {len(errors)}개'
            unfinished=lib.db.execute("SELECT 1 FROM pc_initial_collection WHERE state='planned' LIMIT 1").fetchone()
            if unfinished:
                result+=' · 첫 수집은 다음 실행에서 이어집니다'
            elif auto:
                result+=' · '+process_pending(
                    lib,progress=lambda done,total,stage:self.worker.progress.emit(
                        {'phase':'analyzing','done':done,'total':total,'stage':stage}))
            return result
        self.run_task(task,self.show_collection_progress,task_tag='capture')

    def show_collection_progress(self,state):
        if self.isMinimized():return
        phase=state['phase']
        if phase=='analyzing':
            total=state.get('total',0)
            done=state.get('done',0)
            dialog=getattr(self,'collection_progress',None)
            if dialog and dialog.windowTitle()!='AI 자료 정리':
                dialog.close()
                dialog=None
            if not dialog:
                dialog=QProgressDialog('', '', 0, max(1,total), self)
                dialog.setCancelButton(None)
                dialog.setAutoClose(False)
                dialog.setAutoReset(False)
                dialog.setWindowTitle('AI 자료 정리')
                dialog.setMinimumDuration(0)
                self.collection_progress=dialog
            if state.get('stage')=='first_candidates':
                dialog.setRange(0,max(1,total));dialog.setValue(done)
                dialog.setLabelText(f'전체 작업의 상위 목표 후보를 찾고 있습니다 · {done}/{total}개 목록')
            elif state.get('stage')=='first_reconcile':
                dialog.setRange(0,0);dialog.setLabelText('여러 묶음에서 발견한 상위 목표를 비교하고 있습니다…')
            elif state.get('stage')=='first_para':
                dialog.setRange(0,max(1,total))
                dialog.setValue(done)
                dialog.setLabelText(f'첫 자료의 PARA 연결을 정리하고 있습니다 · {done}/{total}개 검토')
            elif state.get('stage')=='links':
                dialog.setRange(0,0)
                dialog.setLabelText('기록 사이의 관계와 Project 연결을 정리하고 있습니다…')
            else:
                dialog.setRange(0,max(1,total))
                dialog.setLabelText(f'자료의 맥락을 읽고 있습니다 · {done}/{total}개')
                dialog.setValue(done)
            self.collection_progress.show()
            return
        if phase=='planning':
            self.statusBar().showMessage(
                f"첫 수집 대상 확인 중 · {state.get('scanned_folders',0)}개 폴더 / "
                f"{state['total_files']}개 파일")
            return
        if phase=='planning_problem':
            self.statusBar().showMessage(
                f"폴더를 읽지 못했습니다: {state['relative_dir']} · 다른 폴더는 계속 처리합니다")
            return
        if phase=='planned':
            if getattr(self,'collection_progress',None):
                self.collection_progress.close()
            total=state['total_files']
            self.collection_progress=QProgressDialog('', '', 0, max(1,total), self)
            self.collection_progress.setCancelButton(None)
            self.collection_progress.setWindowTitle('첫 자료 수집')
            self.collection_progress.setMinimumDuration(0)
            mib=lambda value: f'{value/(1024*1024):.1f}MB'
            self.collection_progress.setLabelText(
                f"{state['root']}\n{total}개 파일 · 원본 {mib(state['planned_bytes'])}\n"
                f"필요 공간 추정 {mib(state['estimated_library_bytes'])} · 현재 여유 {mib(state['free_bytes'])}")
            self.collection_progress.setValue(state['done_files'])
            self.collection_progress.show()
            return
        if phase in ('collecting','retry_needed','blocked'):
            dialog=getattr(self,'collection_progress',None)
            if dialog:
                dialog.setValue(state['done_files'])
                if phase=='collecting':
                    dialog.setLabelText(
                        f"{state['root']}\n{state['done_files']}/{state['total_files']}개 파일 · "
                        f"{state['completed_chunks']}/{state['total_chunks']}개 묶음 완료")
                else:
                    dialog.setLabelText(f"{state['root']}\n{state['reason']} · 다음 실행에서 이어집니다")
            return
        if phase=='completed' and getattr(self,'collection_progress',None):
            self.collection_progress.close()
            self.collection_progress=None
    def draft(self):
        if self.capture_only:
            self.statusBar().showMessage('수집 전용 실행에서는 AI 정리를 시작하지 않습니다.')
            return
        if self.auto_consent() or QMessageBox.question(self,'Codex 기록 처리','모든 대기·실패 기록의 내용과 이미지를 Codex에 전달할까요?')==QMessageBox.StandardButton.Yes:
            self.run_task(lambda lib:process_pending(lib,retry_failed=True))
    def confirm(self):
        ids=self.selected()
        if len(ids)!=1:return
        rid=ids[0]
        row=self.lib.db.execute("SELECT r.body FROM record r JOIN pc_pending p ON p.record_id=r.id WHERE r.id=? AND r.state='draft' AND p.state='ready'",(rid,)).fetchone()
        if not row:
            self.statusBar().showMessage('처리된 초안 한 개를 선택하세요.');return
        body,ok=QInputDialog.getMultiLineText(self,'기록 검토','확정할 기록 내용',row[0])
        if not ok or not body.strip():return
        proposal=self.lib.db.execute("SELECT p.id,p.name,l.reason FROM para_link l JOIN para_space p ON p.id=l.para_space_id WHERE l.record_id=? AND l.state='proposed'",(rid,)).fetchone()
        chosen=None
        if proposal:
            spaces=self.lib.db.execute("SELECT id,name FROM para_space ORDER BY name").fetchall()
            labels=[r['name']+' / '+r['id'][:8] for r in spaces]+['연결 없이 확정']
            default=next(i for i,r in enumerate(spaces) if r['id']==proposal['id'])
            choice,ok=QInputDialog.getItem(self,'PARA 연결 검토',proposal['reason'],labels,default,False)
            if not ok:return
            index=labels.index(choice)
            if index<len(spaces):chosen=spaces[index]['id']
        with self.lib.db:
            if proposal:
                self.lib.db.execute("UPDATE para_link SET state='rejected' WHERE record_id=? AND state='proposed'",(rid,))
                if chosen:
                    from .core import uid
                    reason=proposal['reason'] if chosen==proposal['id'] else '사용자가 검토 후 선택'
                    self.lib.db.execute("INSERT INTO para_link(id,record_id,para_space_id,reason,state,created_by) VALUES (?,?,?,?,'confirmed','user') ON CONFLICT(record_id,para_space_id) DO UPDATE SET state='confirmed',reason=excluded.reason",(uid(),rid,chosen,reason))
            self.lib.db.execute("UPDATE record SET body=?,state='confirmed',updated_at=CURRENT_TIMESTAMP WHERE id=?",(body.strip(),rid))
        self.refresh()
    def add_source(self):
        folder=QFileDialog.getExistingDirectory(self,'수집할 폴더 선택')
        if folder and QMessageBox.question(self,'폴더 접근 동의',folder+'\n하위 폴더의 파일을 읽고 개인 저장소에 복사합니다.\n설치·임시 파일, .git, node_modules는 제외합니다.\nCodex 자동 처리를 켜면 캡처한 파일 내용과 이미지가 Codex로 전달됩니다.\n동의하시겠습니까?')==QMessageBox.StandardButton.Yes:
            try:self.lib.add_source(folder,True)
            except Exception as exc:QMessageBox.warning(self,'등록 실패',str(exc))
    def manage_capture_exclusions(self):
        if self.worker and self.worker.isRunning():
            QMessageBox.information(self, '수집 중', '현재 수집이 끝나거나 앱을 다시 연 뒤 제외 폴더를 변경하세요.')
            return
        while True:
            excluded = self.lib.capture_exclusions()
            labels = ['새 제외 폴더 추가'] + [str(path) for path in excluded]
            choice, ok = QInputDialog.getItem(self, '수집 제외 폴더',
                '제외할 하위 폴더를 추가하거나 기존 항목을 골라 해제하세요.\n'
                '이미 가져온 파일은 이 설정으로 삭제되지 않습니다.', labels, 0, False)
            if not ok:
                return
            try:
                if choice == labels[0]:
                    folder = QFileDialog.getExistingDirectory(self, '수집에서 제외할 하위 폴더 선택')
                    if not folder:
                        return
                    self.lib.set_capture_exclusions([*excluded, Path(folder)])
                else:
                    self.lib.set_capture_exclusions([path for path in excluded if str(path) != choice])
            except (OSError, ValueError) as exc:
                QMessageBox.warning(self, '제외 폴더 설정', str(exc))
    def recommend_source(self):
        parent=QFileDialog.getExistingDirectory(self,'활동이 많은 폴더를 살펴볼 범위 선택')
        if not parent:return
        if QMessageBox.question(self,'폴더 살펴보기',
            parent+'\n이 범위의 파일 이름·수정 시각·크기만 확인해 최근 활동이 많은 하위 폴더를 추천합니다. 파일 내용은 읽지 않습니다. 진행할까요?') != QMessageBox.StandardButton.Yes:
            return
        try:
            found, inspected, limited=recommend_folders(parent)
        except (OSError,ValueError) as exc:
            QMessageBox.warning(self,'폴더 추천',str(exc));return
        if not found:
            QMessageBox.information(self,'폴더 추천','최근 수정된 일반 파일이 있는 하위 폴더를 찾지 못했습니다.');return
        labels=[f'{path.name} · 최근 파일 {count}개 · 활동일 {days}일' for path,count,days in found]
        choice,ok=QInputDialog.getItem(self,'활동 폴더 추천',
            f'최근 30일 수정 시각을 기준으로 {inspected}개 파일을 살펴봤습니다.'+
            (' 탐색 한도에 도달해 일부만 확인했습니다.' if limited else '')+
            '\n추천 폴더를 선택하세요. 실제 변화 이력은 수집 후에 확인됩니다.',labels,0,False)
        if not ok:return
        path=found[labels.index(choice)][0]
        covered=any(path.is_relative_to(Path(row[0]).resolve()) for row in
                    self.lib.db.execute('SELECT location FROM source_root WHERE enabled=1'))
        if covered:
            QMessageBox.information(self,'이미 수집 중',str(path)+'\n이 폴더는 이미 동의한 상위 폴더에 포함돼 있습니다.');return
        if QMessageBox.question(self,'수집 폴더 동의',str(path)+
            '\n하위 파일의 내용을 읽고 개인 Library에 보관합니다. Codex 자동 처리를 켜면 캡처 내용이 Codex로 전달됩니다. 등록할까요?') != QMessageBox.StandardButton.Yes:
            return
        try:
            self.lib.add_source(path,consent=True)
            QMessageBox.information(self,'폴더 등록',str(path)+'\n다음 수집부터 확인합니다.')
        except (OSError,ValueError) as exc:
            QMessageBox.warning(self,'등록 실패',str(exc))
    def change_grouping(self,mode):
        with self.lib.db:
            self.lib.db.execute("INSERT OR REPLACE INTO pc_setting VALUES ('journal_mode',?)",(mode,))
        self.period.setCurrentRow(0)
        self.refresh()

    def compose_entry(self,title,ids):
        if not ids:return
        draft='\n'.join('• '+self.journal_bodies[rid] for rid in ids)
        dialog=QDialog(self)
        dialog.setWindowTitle('작업 일지 작성')
        dialog.resize(940,590)
        layout=QVBoxLayout(dialog)
        layout.addWidget(QLabel('선택한 작업을 보며 제목과 본문을 다듬어 주세요.'))
        split=QSplitter()
        layout.addWidget(split,1)
        sources=QTextBrowser()
        sources.setHtml(f'<h3>포함할 기록 {len(ids)}건</h3>'+''.join(
            '<h4>'+escape(self.overview.file_names.get(rid,'기록'))+'</h4><p>'+
            escape(self.journal_bodies[rid])+'</p>' for rid in ids))
        split.addWidget(sources)
        editor=QWidget()
        fields=QVBoxLayout(editor)
        fields.addWidget(QLabel('일지 제목'))
        name_field=QLineEdit(title)
        fields.addWidget(name_field)
        fields.addWidget(QLabel('일지 본문'))
        body_field=MarkdownEditor(draft)
        fields.addWidget(body_field)
        split.addWidget(editor)
        split.setSizes([330,600])
        save=self.dialog_actions(dialog,layout,'일지 저장')
        name_field.textChanged.connect(lambda value:save.setEnabled(bool(value.strip())))
        if not dialog.exec():return
        name=name_field.text().strip()
        body=body_field.edit.toPlainText()
        day=self.note_date.date().toString('yyyy-MM-dd')
        with self.lib.db:
            self.lib.db.execute('INSERT INTO pc_journal_entry(day,mode,title,body,records) VALUES (?,?,?,?,?)',(day,'최근 변화',name,body,json.dumps(ids)))
        self.refresh()
        self.statusBar().showMessage('작업 일지를 저장했어요.')

    def read_entries(self):
        rows=self.lib.db.execute('SELECT day,title,body FROM pc_journal_entry ORDER BY id DESC').fetchall()
        if not rows:
            QMessageBox.information(self,'저장한 작업 일지','아직 저장한 일지가 없어요.');return
        choices=[f"{i+1}. {r['day']} · {r['title']}" for i,r in enumerate(rows)]
        choice,ok=QInputDialog.getItem(self,'저장한 작업 일지','읽을 일지',choices,0,False)
        if ok:
            row=rows[choices.index(choice)]
            read_document(self,row['title'],row['body'])

    def set_activity_date(self,rid):
        from datetime import date
        key='activity_day:'+rid
        saved=self.lib.db.execute('SELECT value FROM pc_setting WHERE key=?',(key,)).fetchone()
        value,ok=QInputDialog.getText(self,'활동 날짜','활동한 날짜 (YYYY-MM-DD, 비워 두어도 됩니다)',text=saved[0] if saved else '')
        if not ok:return
        try: value=date.fromisoformat(value.strip()).isoformat() if value.strip() else ''
        except ValueError:
            QMessageBox.information(self,'날짜 확인','YYYY-MM-DD 형식으로 입력하세요.');return
        with self.lib.db:self.lib.db.execute('INSERT OR REPLACE INTO pc_setting VALUES (?,?)',(key,value))
        self.refresh()

    def capture_period(self):
        captures=self.lib.db.execute("SELECT id,started_at,trigger_kind FROM git_capture WHERE state='committed' ORDER BY started_at DESC,rowid DESC").fetchall()
        selected=captures[:1]
        self.journal_times={}
        self.overview.file_names={}
        self.overview.file_paths={}
        for capture in selected:
            stamp=datetime.fromisoformat(capture['started_at']).astimezone(timezone(timedelta(hours=9)))
            rows=self.lib.db.execute("""SELECT re.record_id,ge.repo_path FROM record_evidence re
                JOIN git_capture_event ge ON ge.activity_event_id=re.activity_event_id WHERE ge.git_capture_id=?""",(capture['id'],))
            for row in rows:
                self.overview.file_names[row[0]]=Path(row[1]).name
                self.overview.file_paths[row[0]]=row[1]
                caption=stamp.strftime('%m/%d %H:%M')
                self.journal_times[row[0]]=(capture['id'],caption)
        return set(self.journal_times)

    def refresh(self):
        if not hasattr(self,'project_card'):
            self.project_card=QWidget()
            box=QVBoxLayout(self.project_card)
            self.project_reason=QLabel()
            self.project_reason.setWordWrap(True)
            self.project_name=QLineEdit()
            self.project_rule=QLineEdit()
            self.project_name.setAccessibleName('추천 Project 이름')
            self.project_rule.setAccessibleName('묶는 기준')
            create=QPushButton('Project 만들고 기록 연결')
            create.clicked.connect(self.create_suggestion)
            for widget in (self.project_reason,self.project_name,self.project_rule,create):
                box.addWidget(widget)
            self.centralWidget().layout().insertWidget(1,self.project_card)
        cached=self.lib.db.execute("SELECT value FROM pc_setting WHERE key='project_suggestion'").fetchone()
        self.proposal=json.loads(cached[0])['proposal'] if cached else {}
        ids=self.proposal.get('ids',[])
        titles={r['id']:r['title'] for r in candidates(self.lib)} if ids else {}
        visible=bool(ids) and set(ids).issubset(titles)
        self.project_card.setVisible(visible)
        if visible:
            self.project_reason.setText('추천 Project · '+self.proposal['reason']+'\n연결할 기록 · '+', '.join(titles[rid] for rid in ids))
            self.project_name.setText(self.proposal['name'])
            self.project_rule.setText(self.proposal['criterion'])
        if not hasattr(self,'link_card'):
            self.link_card=QWidget()
            box=QVBoxLayout(self.link_card)
            self.link_reason=QLabel()
            self.link_reason.setWordWrap(True)
            button=QPushButton('추천 기록을 Project에 연결')
            button.clicked.connect(self.create_links)
            box.addWidget(self.link_reason)
            box.addWidget(button)
            self.centralWidget().layout().insertWidget(2,self.link_card)
        cached_links=self.lib.db.execute("SELECT value FROM pc_setting WHERE key='project_link_suggestion'").fetchone()
        self.matches=json.loads(cached_links[0])['matches'] if cached_links else []
        self.link_card.setVisible(bool(self.matches))
        if self.matches:
            names={r['id']:r['title'] for r in candidates(self.lib)}
            self.link_reason.setText('기존 Project에 연결할 후보\n'+'\n'.join(names.get(m['record_id'],'기록 변경됨')+' · '+m['reason'] for m in self.matches))
        self.items.clear()
        mode=self.navigation.currentIndex()
        if mode==2:
            self.graph.hide()
            self.graph.setUpdatesEnabled(False)
            try:self.graph.reload()
            finally:
                self.graph.setUpdatesEnabled(True)
                self.graph.show()
        self.project_card.setVisible(visible and mode==0)
        self.link_card.setVisible(bool(self.matches) and mode==0)
        space_id=self.spaces.currentData() if mode==1 else None
        if space_id:
            space=self.lib.db.execute('SELECT grouping_criterion FROM para_space WHERE id=?',(space_id,)).fetchone()
            linked={row[0] for row in self.lib.db.execute('SELECT record_id FROM para_link WHERE para_space_id=? AND state IN (\'confirmed\',\'proposed\')',(space_id,))}
            self.space_info.setText('묶는 기준 · '+space[0]+'  |  연결된 기록 '+str(len(linked))+'건' if space else '')
        else:
            linked=None
            self.space_info.clear()
        groups = {label: [] for label in ('내 답변 필요', '초안 검토 가능', '처리 대기', '처리 실패', '확정됨')}
        states = dict(self.lib.db.execute('SELECT record_id,state FROM pc_pending'))
        questions = dict(self.lib.db.execute("SELECT record_id,question FROM context_question WHERE state='open' ORDER BY rowid"))
        contexts = {}
        if mode == 0:
            for rid, name, state in self.lib.db.execute("""
                SELECT l.record_id, p.name, l.state FROM para_link l
                JOIN para_space p ON p.id=l.para_space_id
                WHERE l.state IN ('confirmed','proposed') ORDER BY p.name
            """):
                contexts.setdefault(rid, []).append((name, state))
        topics=dict(self.lib.db.execute('SELECT record_id,name FROM pc_topic'))
        self.overview.topics=topics
        period_ids=self.capture_period() if mode==0 else set()
        work_units={}
        category_units={}
        categories=dict(self.lib.db.execute('SELECT record_id,category FROM pc_record_category')) if self.lib.db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='pc_record_category'").fetchone() else {}
        for rid,project_name in self.lib.db.execute("""SELECT l.record_id,p.name FROM para_link l
            JOIN para_space p ON p.id=l.para_space_id WHERE p.kind='Project' AND l.state IN ('confirmed','proposed')"""):
            try:commit=self.lib.source(rid)['commit']
            except (KeyError,TypeError):continue
            key=(commit,topics.get(rid) or rid)
            all_units,recent_units=work_units.setdefault(project_name,(set(),set()))
            all_units.add(key)
            if rid in period_ids:recent_units.add(key)
            category=categories.get(rid)
            if category:
                category_total,category_recent=category_units.setdefault(project_name,{}).setdefault(category,(set(),set()))
                category_total.add(key)
                if rid in period_ids:category_recent.add(key)
        self.overview.work_units={name:(len(total),len(recent)) for name,(total,recent) in work_units.items()}
        self.overview.category_units={name:{category:(len(total),len(recent)) for category,(total,recent) in values.items()} for name,values in category_units.items()}
        self.overview.categories=categories

        self.period.hide()
        self.grouping.hide()
        self.overview.record_titles={r['id']:r['title'] for r in self.lib.search('')}
        for rid in questions:
            if rid not in self.overview.file_names:
                try:self.overview.file_names[rid]=Path(self.lib.source(rid)['path']).name
                except (KeyError,TypeError):self.overview.file_names[rid]='이전 작업'
        bodies={}
        for record in self.lib.search(self.query.text() if mode==1 else ""):
            if mode==0 and record['id'] not in period_ids:
                continue
            if linked is not None and record['id'] not in linked:
                continue
            rid = record['id']
            bodies[rid]=record['body']
            label = {'awaiting_context': '내 답변 필요', 'ready': '초안 검토 가능',
                     'failed': '처리 실패'}.get(states.get(rid), '처리 대기')
            if record['state'] == 'confirmed':
                label = '확정됨'
            title = record['title']
            if rid in questions and mode==0:
                label='내 답변 필요'
            if label == '내 답변 필요' and rid in questions:
                title += '\n    ' + questions[rid]
            if mode == 0 and rid not in questions:
                for name, state in contexts.get(rid, []):
                    badge = '연결됨' if state == 'confirmed' else '연결 제안'
                    topic = topics.get(rid)
                    line = f'    [{badge}] {title}'
                    if topic:
                        line += f'\n        소주제 · {topic}'
                    groups.setdefault(name, []).append((rid, line))
                if rid in contexts:
                    continue
                label = '아직 연결되지 않은 변화'
            groups.setdefault(label,[]).append((rid, title))
        for label, records in groups.items():
            if not records:
                continue
            header = QListWidgetItem(f'{label} · {len(records)}건')
            header.setFlags(Qt.ItemFlag.ItemIsEnabled)
            font = header.font()
            font.setBold(True)
            header.setFont(font)
            self.items.addItem(header)
            for rid, title in records:
                item = QListWidgetItem(title)
                item.setData(256, rid)
                self.items.addItem(item)
        self.journal_detail=False
        self.back_button.hide()
        self.detail_dialog.close()
        self.overview.setVisible(mode==0 and self._legacy_recent)
        self.items.setVisible(mode==1)
        self.tabs.setVisible(mode==1)
        self.change_link_button.hide()
        self.accept_button.hide()
        if mode==0 and self._legacy_recent:
            proposed={(rid,name) for rid,links in contexts.items() for name,state in links if state=='proposed'}
            self.journal_bodies=bodies
            self.overview.render(groups,bodies,questions,proposed,self.journal_times,0)
        self.project_card.setVisible(visible and mode==1)
        self.link_card.setVisible(bool(self.matches) and mode==1)
        self.update_accept_button()
        self.search_visibility()
    def refresh_spaces(self):
        selected=self.spaces.currentData()
        self.spaces.blockSignals(True)
        self.spaces.clear()
        self.spaces.addItem('전체 기록',None)
        for space in self.lib.db.execute('SELECT id,kind,name FROM para_space ORDER BY kind,name'):
            self.spaces.addItem(space['kind']+' · '+space['name'],space['id'])
        index=self.spaces.findData(selected)
        self.spaces.setCurrentIndex(max(index,0))
        self.spaces.blockSignals(False)
        self.refresh()
    def detail(self):
        ids=self.selected()
        self.answer_input.clear()
        self.answer_row.hide()
        self.question_label.clear()
        self.versions.clear()
        self.evidence.clear()
        if not ids:
            self.preview.clear();return
        rid=ids[0]
        r=self.lib.db.execute('SELECT * FROM record WHERE id=?',(rid,)).fetchone()
        s=self.lib.source(rid)
        links=self.lib.db.execute('SELECT p.name,l.reason,l.state FROM para_link l JOIN para_space p ON p.id=l.para_space_id WHERE l.record_id=?',(rid,)).fetchall()
        questions=self.lib.db.execute('SELECT question,state FROM context_question WHERE record_id=?',(rid,)).fetchall()
        self.versions.blockSignals(True)
        for version in self.lib.db.execute("""
            SELECT r.id,r.title,c.started_at FROM record r
            JOIN record_evidence v ON v.record_id=r.id
            JOIN activity_event e ON e.id=v.activity_event_id
            JOIN git_capture_event g ON g.activity_event_id=e.id
            JOIN git_capture c ON c.id=g.git_capture_id
            WHERE g.repo_path=? ORDER BY c.started_at
        """,(s['repo_path'],)):
            self.versions.addItem(f"{self.versions.count()+1}차 · {Path(s['path']).name} · {version['title']}",version['id'])
        self.versions.setCurrentIndex(self.versions.findData(rid))
        self.versions.blockSignals(False)
        question=next((q['question'] for q in questions if q['state']=='open'),'')
        self.question_label.setText(question if len(ids)==1 else '')
        self.display_version()
        self.answer_row.setVisible(len(ids)==1 and any(q['state']=='open' for q in questions))
        error=self.lib.db.execute('SELECT state,error FROM pc_pending WHERE record_id=?',(rid,)).fetchone()
        version_label='파일 기준 버전 · 처음 관찰' if s['file_baseline'] else '수정 버전'
        spaces='<br>'.join(escape(x['name'])+' · '+('연결 제안' if x['state']=='proposed' else '연결됨')+
            (' — '+escape(x['reason']) if x['reason'] else '') for x in links if x['state']!='rejected')
        version_label+=' · '+('사용자 확정' if r['state']=='confirmed' else '초안')
        if error and error['state']=='policy_skipped':
            version_label+=' · AI 개별 분석 제외'
        if error and error['state']=='initial_review':
            version_label+=' · PARA 연결 확인 필요'
        self.preview.setHtml('<small>선택한 기록 · '+version_label+'</small><h3>'+escape(r['title'])+'</h3><p>'+
            escape(r['body']).replace('\n','<br>')+'</p><p>'+spaces+'</p><hr><small>원래 위치<br>'+
            escape(s['path'])+'<br>현재 파일<br>'+escape(s['current_path'])+
            '<br>근거 커밋<br>'+escape(s.get('commit','대기'))+'</small>'+
            ('<p>'+escape(error['error'])+'</p>' if error and error['error'] else ''))
    def save_version_note(self):
        rid=self.versions.currentData()
        body=self.version_note.text().strip()
        if rid and body:
            with self.lib.db:
                self.lib.db.execute('INSERT INTO pc_record_note VALUES (?,?)',(rid,body))
            self.display_version()
            self.statusBar().showMessage('선택한 버전에 메모를 남겼어요.')

    def read_description(self):
        ids=self.selected()
        if not ids:return
        row=self.lib.db.execute('SELECT title,body FROM record WHERE id=?',(ids[0],)).fetchone()
        html=row['body'].lstrip().lower().startswith(('<!doctype html','<html','<p>','<h1','<h2','<div'))
        read_document(self,row['title'],row['body'],html)

    def read_version(self):
        rid=self.versions.currentData()
        if not rid:return
        source=self.lib.source(rid)
        path=Path(source['path'])
        if path.suffix.lower() in ('.md','.markdown','.html','.htm','.txt','.py','.csv','.json','.js','.ts','.css','.sql'):
            data=self.lib.version_bytes(source).decode('utf-8-sig',errors='replace')
            if path.suffix.lower() not in ('.md','.markdown','.html','.htm'):
                dialog=QDialog(self);dialog.setWindowTitle('저장한 원본 · '+path.name);dialog.resize(860,600)
                text=QTextBrowser();text.setPlainText(data);QVBoxLayout(dialog).addWidget(text);dialog.exec()
            else:read_document(self,'저장한 원본 · '+path.name,data,path.suffix.lower() in ('.html','.htm'))
        else:
            target,_=QFileDialog.getSaveFileName(self,'이 버전의 원본 저장',path.name)
            if target:Path(target).write_bytes(self.lib.version_bytes(source))

    def display_version(self,*args):
        rid=self.versions.currentData()
        self.version_note.clear()
        self.version_note.setEnabled(bool(rid))
        notes=self.lib.db.execute('SELECT body FROM pc_record_note WHERE record_id=? ORDER BY rowid',(rid,)).fetchall()
        self.version_notes.setPlainText('\n'.join('내 메모 · '+n[0] for n in notes))
        self.version_notes.setVisible(bool(notes))
        if not rid:
            return
        from .mcp_server import CapturedLibrary
        reader=CapturedLibrary(self.lib.home)
        try:
            source=reader.source(rid)
            suffix=Path(source['path']).suffix.lower()
            if suffix in {'.png','.jpg','.jpeg','.pdf'}:
                frames=[]
                index=self.versions.currentIndex()
                for i in range(max(0,index-1),index+1):
                    key=self.versions.itemData(i)
                    data=reader.pdf_page(key,1) if suffix=='.pdf' else reader.image(key)
                    label='이전 버전' if i<index else '선택한 버전'
                    frames.append(f'<td>{label} · {i+1}차<br><img width="320" src="data:image/png;base64,{b64encode(data).decode()}"></td>')
                caption='PDF 첫 페이지' if suffix=='.pdf' else '저장된 이미지'
                self.evidence.setHtml(caption+'<table><tr>'+''.join(frames)+'</tr></table>')
            else:
                change=reader.change(rid)
                diff=change['diff']
                if 'Binary files ' in diff:
                    self.evidence.setPlainText('파일 변경이 감지됐습니다. 이 형식의 내용 미리보기는 아직 지원하지 않습니다.')
                else:
                    rendered=[]
                    in_hunk=False
                    for line in diff.splitlines():
                        if line.startswith('@@'):
                            in_hunk=True
                            location=line.split('@@')[1].strip().split()[-1].lstrip('+').split(',')[0]
                            rendered.append('<b style="color:#536d67">변경 구간 · 새 버전 '+escape(location)+'행 부근</b>')
                            continue
                        if line.startswith('\\ No newline'):
                            continue
                        if in_hunk:
                            style='color:#165337;background-color:#dcf4e4' if line.startswith('+') else 'color:#87392f;background-color:#fce7e2' if line.startswith('-') else 'color:#53615c'
                            rendered.append(f'<span style="{style}">{escape(line)}</span>')
                    self.evidence.setHtml('변경 줄 (+ 추가 / − 삭제)<pre>'+'\n'.join(rendered)+'</pre>'+('긴 변경 내역의 일부를 표시합니다.' if change['truncated'] else ''))
        except Exception as exc:
            self.evidence.setPlainText('저장된 버전을 표시할 수 없습니다. '+str(exc))
    def project(self):
        kind,ok=QInputDialog.getItem(self,'PARA 공간','공간',['Project','Area','Recource','Archive'],0,False)
        if not ok:return
        name,ok=QInputDialog.getText(self,'공간 이름','이름')
        if not ok:return
        criterion,ok=QInputDialog.getText(self,'묶는 기준','목표 또는 이 자료를 함께 묶는 이유')
        if ok:
            try:
                self.lib.project(name,criterion,kind)
                self.refresh_spaces()
            except ValueError as exc:QMessageBox.warning(self,'입력 확인',str(exc))
    def create_suggestion(self):
        try:
            accept(self.lib,self.proposal,self.project_name.text(),self.project_rule.text())
        except ValueError as exc:
            QMessageBox.warning(self,'추천 확인',str(exc))
            return
        self.refresh_spaces()
        self.statusBar().showMessage('Project를 만들고 근거 기록을 연결했습니다.')
        if self.auto_consent():
            self.run_task(suggest_links)
    def create_links(self):
        try:
            accept_links(self.lib,self.matches)
        except Exception as exc:
            QMessageBox.warning(self,'연결 확인',str(exc))
            return
        self.refresh_spaces()
        self.statusBar().showMessage('추천 기록을 Project에 연결했습니다.')
    def link(self):
        ids=self.selected()
        if not ids:return
        spaces=self.lib.db.execute('SELECT * FROM para_space ORDER BY kind,name').fetchall()
        labels=[r['kind']+' / '+r['name'] for r in spaces]+['+ 새 Project 만들기']
        choice,ok=QInputDialog.getItem(self,'PARA 연결 변경','연결할 공간',labels,0,False)
        if not ok:return
        if choice==labels[-1]:
            name,ok=QInputDialog.getText(self,'새 Project','Project 이름')
            if not ok or not name.strip():return
            criterion,ok=QInputDialog.getText(self,'새 Project','이 자료를 함께 묶는 기준',text=name.strip())
            if not ok or not criterion.strip():return
            pid=self.lib.project(name.strip(),criterion.strip())
        else:
            pid=spaces[labels.index(choice)]['id']
        from .core import uid
        marks=','.join('?' for _ in ids)
        with self.lib.db:
            self.lib.db.execute(
                f"UPDATE para_link SET state='rejected' WHERE state='proposed' AND record_id IN ({marks})",
                ids
            )
            for rid in ids:
                self.lib.db.execute(
                    """INSERT INTO para_link(id,record_id,para_space_id,reason,state,created_by)
                    VALUES (?,?,?,?,'confirmed','user')
                    ON CONFLICT(record_id,para_space_id)
                    DO UPDATE SET state='confirmed',reason=excluded.reason,created_by='user'""",
                    (uid(),rid,pid,'사용자가 선택한 공간')
                )
        self.refresh_spaces()
        self.statusBar().showMessage(f'선택한 기록 {len(ids)}건을 원하는 공간에 연결했습니다.')

    @staticmethod
    def dialog_actions(dialog,layout,caption):
        row=QHBoxLayout()
        layout.addLayout(row)
        row.addStretch()
        cancel=QPushButton('취소')
        cancel.clicked.connect(dialog.reject)
        row.addWidget(cancel)
        save=QPushButton(caption)
        save.setStyleSheet('background:#205e4d;color:white;padding:7px 18px;border-radius:4px')
        save.clicked.connect(dialog.accept)
        row.addWidget(save)
        return save

    def open_questions(self,ids):
        if len(ids)>1:
            labels=[f'{i+1}. '+self.overview.file_names.get(rid,'기록') for i,rid in enumerate(ids)]
            choice,ok=QInputDialog.getItem(self,'맥락 질문','답할 파일',labels,0,False)
            if not ok:return
            ids=[ids[labels.index(choice)]]
        rid=ids[0]
        q=self.lib.db.execute("SELECT * FROM context_question WHERE record_id=? AND state='open' ORDER BY rowid DESC LIMIT 1",(rid,)).fetchone()
        if not q:return
        self.open_journal_records(ids)
        self.answer_input.setFocus()

    def answer(self):
        if not self.selected():return
        q=self.lib.db.execute("SELECT * FROM context_question WHERE record_id=? AND state='open' LIMIT 1",(self.selected()[0],)).fetchone()
        if not q:return
        answer=self.answer_input.text().strip()
        if answer and self.answer_row.isEnabled() and len(self.selected())==1:
            self.save_context_answer(q,answer)

    def save_context_answer(self,q,answer):
        from .work_records import WorkRecords
        if not WorkRecords(self.lib).answer(q['id'],answer): return
        with self.lib.db:
            self.lib.db.execute("UPDATE pc_pending SET state='ready' WHERE record_id=? AND state='awaiting_context'",(q['record_id'],))
        self.refresh()  # human context is useful immediately; no extra AI request required
    def open_source(self):
        if self.selected():
            path=Path(self.lib.source(self.selected()[0])['current_path'])
            if path.exists():QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))
            else:QMessageBox.information(self,'원본 위치 변경','원래 위치에 파일이 없습니다. 저장된 커밋의 파일은 보관되어 있습니다.')

    def review_managed_workspace(self):
        from .first_sort_hierarchy import current
        staged=current(self.lib.db)
        if staged:
            self.show_first_use();return
        from .managed_workspace import ManagedWorkspace

        manager=ManagedWorkspace(self.lib)
        candidates=manager.candidates()
        if not candidates:
            QMessageBox.information(self,'PARA 자료 배치','검토할 새 수집 파일이 없습니다.')
            return
        spaces=list(self.lib.db.execute("SELECT id,kind,name FROM para_space WHERE state<>'closed' ORDER BY kind,name"))
        dialog=QDialog(self)
        dialog.setWindowTitle('자료의 실제 위치 검토')
        dialog.resize(1080,700)
        layout=QVBoxLayout(dialog)
        layout.addWidget(QLabel('제안된 위치와 원본 처리 방식을 확인하세요. 보류한 파일은 다음에도 검토할 수 있습니다.'))
        saved=self.lib.db.execute("SELECT value FROM pc_setting WHERE key='managed_workspace_root'").fetchone()
        default=Path(QStandardPaths.writableLocation(QStandardPaths.StandardLocation.DocumentsLocation))/'workspace'/'PARA'
        destination=QPushButton(saved[0] if saved else str(default))
        def choose_workspace():
            chosen=QFileDialog.getExistingDirectory(dialog,'PARA 작업 공간 선택',str(destination.text()))
            if chosen:destination.setText(chosen)
        destination.clicked.connect(choose_workspace)
        layout.addWidget(QLabel('작업 공간 위치'))
        layout.addWidget(destination)
        tree=QTreeWidget()
        tree.setHeaderLabels(['기존 파일','PARA 제안','원본 처리','검토'])
        tree.setRootIsDecorated(False)
        tree.setAlternatingRowColors(True)
        layout.addWidget(tree,1)
        decisions={}
        for candidate in candidates:
            path=candidate['path']
            proposed=candidate['para_id']
            mode=candidate['suggested_mode']
            decisions[path]=[proposed,mode]
            item=QTreeWidgetItem(tree)
            item.setText(0,Path(path).name)
            item.setToolTip(0,path)
            item.setText(1,(candidate['para_kind']+' · '+candidate['para_name']) if proposed else '분류 보류')
            item.setText(2,'원본 이동' if mode=='move' else '원본 유지 · 복사')
            item.setText(3,'연결 확인 필요' if candidate['link_state']=='proposed' else
                         '위치 선택 필요' if not proposed else '검토 가능')
            item.setData(0,Qt.ItemDataRole.UserRole,path)
        tree.resizeColumnToContents(0)
        choice=QComboBox()
        choice.addItem('보류',None)
        for space in spaces:
            choice.addItem(space['kind']+' · '+space['name'],space['id'])
        mode_choice=QComboBox()
        mode_choice.addItem('원본 이동','move')
        mode_choice.addItem('원본 유지 · 복사','copy')
        controls=QHBoxLayout()
        controls.addWidget(QLabel('선택 파일의 PARA 위치'))
        controls.addWidget(choice,2)
        controls.addWidget(QLabel('처리'))
        controls.addWidget(mode_choice)
        layout.addLayout(controls)
        def selected_changed():
            item=tree.currentItem()
            if not item:return
            para_id,mode=decisions[item.data(0,Qt.ItemDataRole.UserRole)]
            choice.blockSignals(True)
            mode_choice.blockSignals(True)
            choice.setCurrentIndex(max(0,choice.findData(para_id)))
            mode_choice.setCurrentIndex(max(0,mode_choice.findData(mode)))
            choice.blockSignals(False)
            mode_choice.blockSignals(False)
        def decision_changed():
            item=tree.currentItem()
            if not item:return
            path=item.data(0,Qt.ItemDataRole.UserRole)
            decisions[path]=[choice.currentData(),mode_choice.currentData()]
            item.setText(1,choice.currentText() if choice.currentData() else '분류 보류')
            item.setText(2,mode_choice.currentText())
            item.setText(3,'검토 가능' if choice.currentData() else '보류')
        tree.currentItemChanged.connect(selected_changed)
        choice.currentIndexChanged.connect(decision_changed)
        mode_choice.currentIndexChanged.connect(decision_changed)
        if tree.topLevelItemCount():tree.setCurrentItem(tree.topLevelItem(0))
        buttons=QHBoxLayout()
        graph=QPushButton('PARA 그래프 확인')
        graph.clicked.connect(lambda:(dialog.reject(),self.navigation.setCurrentIndex(2)))
        buttons.addWidget(graph)
        buttons.addStretch()
        apply_button=QPushButton('검토한 자료 배치')
        apply_button.clicked.connect(dialog.accept)
        buttons.addWidget(apply_button)
        cancel=QPushButton('닫기')
        cancel.clicked.connect(dialog.reject)
        buttons.addWidget(cancel)
        layout.addLayout(buttons)
        if dialog.exec()!=QDialog.DialogCode.Accepted:return
        selected=[(path,space_id,mode) for path,(space_id,mode) in decisions.items() if space_id]
        if not selected:
            self.statusBar().showMessage('모든 파일이 보류됐습니다. 다음에 다시 검토할 수 있습니다.')
            return
        moves=sum(mode=='move' for _,_,mode in selected)
        copies=len(selected)-moves
        if QMessageBox.question(self,'실제 파일 배치',
            f'{len(selected)}개 파일을 {destination.text()} 아래의 PARA 폴더에 배치합니다.\n'
            f'원본 이동 {moves}개 · 원본 유지 복사 {copies}개\n'
            '이동하면 이전 경로를 쓰는 다른 프로그램은 파일을 찾지 못할 수 있습니다. 계속할까요?')!=QMessageBox.StandardButton.Yes:
            return
        try:
            planned=manager.plan(destination.text(),selected)
        except (OSError,ValueError) as exc:
            QMessageBox.warning(self,'배치안 확인',str(exc))
            return
        stage=self.lib.db.execute("SELECT value FROM pc_setting WHERE key='first_use_stage'").fetchone()
        tag='first_use_placement' if stage and stage[0]=='review' else None
        self.run_task(lambda lib:self.apply_managed_transfers(lib,planned),task_tag=tag)

    @staticmethod
    def apply_managed_transfers(lib,ids):
        from .managed_workspace import ManagedWorkspace
        completed,errors=ManagedWorkspace(lib).apply(ids)
        return f'{completed}개 파일 배치 완료'+(f' · 확인 필요 {len(errors)}건: {errors[0]}' if errors else '')

    def revert_managed_file(self):
        rows=self.lib.db.execute("SELECT id,source_path,target_path,mode FROM pc_managed_transfer "
                                 "WHERE state='completed' ORDER BY completed_at DESC").fetchall()
        if not rows:
            QMessageBox.information(self,'파일 배치 되돌리기','되돌릴 배치가 없습니다.')
            return
        labels=[f"{Path(row['target_path']).name} · {row['mode']} · {row['target_path']}" for row in rows]
        label,ok=QInputDialog.getItem(self,'파일 배치 되돌리기','파일을 선택하세요',labels,0,False)
        if not ok:return
        row=rows[labels.index(label)]
        if QMessageBox.question(self,'파일 배치 되돌리기',
            f"배치 후 수정되지 않은 파일만 되돌릴 수 있습니다.\n{row['target_path']}\n계속할까요?")!=QMessageBox.StandardButton.Yes:return
        try:
            from .managed_workspace import ManagedWorkspace
            ManagedWorkspace(self.lib).revert(row['id'])
            self.statusBar().showMessage('파일 배치를 되돌렸습니다.')
            self.refresh_spaces()
        except (OSError,ValueError) as exc:
            QMessageBox.warning(self,'되돌리기 확인',str(exc))

    def retry_managed_files(self):
        rows=self.lib.db.execute("SELECT state,error FROM pc_managed_transfer "
                                 "WHERE state IN ('ready','copying','failed')").fetchall()
        if not rows:
            QMessageBox.information(self,'자료 배치 다시 시도','이어갈 배치가 없습니다.')
            return
        problem=next((row['error'] for row in rows if row['error']),None)
        message=f'{len(rows)}개 파일의 미완료 배치를 다시 확인합니다.'
        if problem:message+='\n이전 오류: '+problem
        if QMessageBox.question(self,'자료 배치 다시 시도',message)!=QMessageBox.StandardButton.Yes:return
        self.run_task(lambda lib:self.apply_managed_transfers(lib,None))
    def download_record(self):
        ids=self.selected()
        if len(ids)!=1:
            self.statusBar().showMessage('저장할 기록 하나를 선택하세요.')
            return
        source=self.lib.source(ids[0])
        path,_=QFileDialog.getSaveFileName(self,'선택한 버전 저장',Path(source['path']).name)
        if path:
            from PySide6.QtCore import QSaveFile,QIODevice
            try:
                data=self.lib.version_bytes(source)
                target=QSaveFile(path)
                if not target.open(QIODevice.OpenModeFlag.WriteOnly) or target.write(data)!=len(data) or not target.commit():
                    raise OSError(target.errorString())
            except Exception as exc:
                QMessageBox.warning(self,'저장 실패',str(exc))

    def reuse_records(self):
        ids=self.selected()
        if not ids:return
        name,ok=QInputDialog.getText(self,'새 Project','이 자료로 무엇을 할까요?',text=self.intent.text())
        if not ok or not name.strip():return
        from .core import uid
        pid=self.lib.project(name.strip(),name.strip())
        with self.lib.db:
            for rid in ids:
                self.lib.db.execute("INSERT INTO para_link(id,record_id,para_space_id,reason,state,created_by) VALUES (?,?,?,?,'confirmed','user')",(uid(),rid,pid,'이 작업에 활용할 자료로 선택'))
        self.query.clear()
        self.refresh_spaces()
        self.spaces.setCurrentIndex(self.spaces.findData(pid))

    def workspace(self):
        pid=self.spaces.currentData()
        if not pid:
            QMessageBox.information(self,'작업 폴더','자료를 모을 Project를 선택하세요.')
            return
        try:
            folder=self.lib.workspace(pid)
        except Exception as exc:
            QMessageBox.warning(self,'작업 폴더',str(exc))
            return
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(folder)))

    def export(self):
        if not self.selected():return
        path,_=QFileDialog.getSaveFileName(self,'선택한 맥락 저장','OI_context.md','Markdown (*.md)')
        if path:
            try:self.lib.export(self.selected(),self.purpose.currentText()+' / '+self.intent.text(),path)
            except Exception as exc:QMessageBox.warning(self,'내보내기 실패',str(exc))
    def closeEvent(self,event):
        if hasattr(self,'retrieval') and self.retrieval.task and self.retrieval.task.isRunning():
            QMessageBox.information(self,'자료찾기 진행 중','검색이 끝난 뒤 닫아주세요.');event.ignore();return
        if self.worker and self.worker.isRunning():
            QMessageBox.information(self,'처리 중','현재 작업이 끝난 뒤 닫아주세요.');event.ignore();return
        if self.project_dialog.share_panel.task and self.project_dialog.share_panel.task.isRunning():
            QMessageBox.information(self,'공유 자료 찾는 중','완료 뒤 닫아주세요.');event.ignore();return
        if getattr(self,'browser_page_task',None) and self.browser_page_task.isRunning():
            QMessageBox.information(self,'페이지 확인 중','완료 뒤 닫아주세요.');event.ignore();return
        if getattr(self.project_dialog,'reference_worker',None) and self.project_dialog.reference_worker.isRunning():
            QMessageBox.information(self,'참고 파일 분류 중','완료 뒤 닫아주세요.');event.ignore();return
        self._closed=True
        if hasattr(self,'floating'):self.foreground_timer.stop();self.agent_timer.stop();self.floating.close()
        if sys.platform=='win32':
            if self.hotkey:
                ctypes.windll.user32.UnregisterHotKey(wintypes.HWND(int(self.winId())), 1734)
            if self.project_hotkey:
                ctypes.windll.user32.UnregisterHotKey(wintypes.HWND(int(self.winId())), 1735)
        self.lib.db.close();event.accept()

def main():
    app=QApplication(sys.argv)
    home=(sys.argv[sys.argv.index('--home')+1] if '--home' in sys.argv and
          sys.argv.index('--home')+1 < len(sys.argv) else setup_library(fresh_test='--fresh-test' in sys.argv))
    if not home:return
    window=Window(home,login_capture='--login-capture' in sys.argv,
                  capture_only='--capture-only' in sys.argv,
                  idle='--idle' in sys.argv)
    window.show();sys.exit(app.exec())

if __name__=='__main__':main()
