"""One Project at a time: connected records, working files, tasks, and journal."""

import json
from pathlib import Path

from PySide6.QtCore import QDate, Qt, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QAbstractItemView, QComboBox, QDateEdit, QDialog, QFileDialog, QFileSystemModel, QHBoxLayout, QInputDialog,
    QLabel, QLineEdit, QListWidget, QListWidgetItem, QMessageBox, QPushButton,
    QSplitter, QStackedWidget, QTabWidget, QTextEdit, QTreeView, QVBoxLayout, QWidget,
)

from .project_management import ProjectManagement, work_day


class ProjectManagementDialog(QDialog):
    def __init__(self, library, parent=None, selected_project=None, open_record=None):
        super().__init__(parent)
        self.service = ProjectManagement(library)
        self.open_record = open_record
        self.project_id = None
        self.journal_id = None
        self.journal_record_ids = []
        self.setWindowTitle('작업 공간 · 일지와 할 일')
        self.resize(1130, 760)
        self.setWindowModality(Qt.WindowModality.WindowModal)
        outer = QVBoxLayout(self)
        heading = QLabel('전체 흐름을 보거나, 하나의 Project와 일상 Area로 들어가세요.')
        heading.setStyleSheet('font-size:17px;font-weight:600;')
        outer.addWidget(heading)
        split = QSplitter(Qt.Orientation.Horizontal)
        outer.addWidget(split, 1)
        sidebar = QWidget()
        left = QVBoxLayout(sidebar)
        self.projects = QListWidget()
        self.projects.currentItemChanged.connect(self.select_project)
        left.addWidget(self.projects, 1)
        new_project = QPushButton('새 Project')
        new_project.clicked.connect(self.create_project)
        left.addWidget(new_project)
        split.addWidget(sidebar)
        right_side = QWidget()
        right = QVBoxLayout(right_side)
        self.pages = QStackedWidget()
        right.addWidget(self.pages, 1)
        self._make_home()
        detail = QWidget()
        detail_layout = QVBoxLayout(detail)
        self.project_name = QLabel('Project를 선택하세요')
        self.project_name.setStyleSheet('font-size:22px;font-weight:600;')
        detail_layout.addWidget(self.project_name)
        self.project_goal = QLabel()
        self.project_goal.setWordWrap(True)
        detail_layout.addWidget(self.project_goal)
        self.tabs = QTabWidget()
        detail_layout.addWidget(self.tabs, 1)
        self.pages.addWidget(detail)
        split.addWidget(right_side)
        split.setSizes([245, 850])
        self._make_overview()
        self._make_files()
        self._make_tasks_and_journal()
        self.reload_projects(selected_project)

    def _make_home(self):
        home = QWidget()
        layout = QVBoxLayout(home)
        title = QLabel('모든 공간의 일지와 할 일')
        title.setStyleSheet('font-size:21px;font-weight:600;')
        layout.addWidget(title)
        note = QLabel('항목을 누르면 연결된 Project 또는 일상 Area로 이동합니다.')
        note.setWordWrap(True)
        layout.addWidget(note)
        layout.addWidget(QLabel('남은 할 일 · 완료한 항목은 아래에 표시'))
        self.all_task_list = QListWidget()
        self.all_task_list.itemClicked.connect(self.open_aggregate_task)
        layout.addWidget(self.all_task_list, 1)
        quick = QPushButton('Project에 속하지 않는 일상 할 일 추가')
        quick.clicked.connect(self.add_daily_task)
        layout.addWidget(quick)
        layout.addWidget(QLabel('일지 · 최근 순서'))
        self.all_journal_list = QListWidget()
        self.all_journal_list.itemClicked.connect(self.open_aggregate_journal)
        layout.addWidget(self.all_journal_list, 1)
        write_daily = QPushButton('일상 일지 쓰기')
        write_daily.clicked.connect(self.add_daily_journal)
        layout.addWidget(write_daily)
        self.pages.addWidget(home)

    def reload_aggregate(self):
        self.all_task_list.clear()
        for row in self.service.all_tasks()[:100]:
            state = '✓ ' if row['state'] == 'done' else '○ '
            item = QListWidgetItem(f"{state}{row['space_name']} · {row['title']}")
            item.setData(Qt.ItemDataRole.UserRole, (row['project_id'], row['id']))
            self.all_task_list.addItem(item)
        if not self.all_task_list.count():
            self.all_task_list.addItem('아직 할 일이 없어요. 필요한 때만 추가하세요.')
        self.all_journal_list.clear()
        for row in self.service.all_journals()[:100]:
            item = QListWidgetItem(f"{row['day']} · {row['space_name']} · {row['title']}")
            item.setData(Qt.ItemDataRole.UserRole, (row['project_id'], row['id']))
            self.all_journal_list.addItem(item)
        if not self.all_journal_list.count():
            self.all_journal_list.addItem('아직 일지가 없어요. 기록이 쌓인 뒤에도 작성할 수 있어요.')

    def _go_to_space(self, space_id):
        for index in range(self.projects.count()):
            item = self.projects.item(index)
            if item.data(Qt.ItemDataRole.UserRole) == space_id:
                self.projects.setCurrentRow(index)
                self.tabs.setCurrentIndex(2)
                return True
        return False

    def open_aggregate_task(self, item):
        target = item.data(Qt.ItemDataRole.UserRole)
        if not target or not self._go_to_space(target[0]):
            return
        for index in range(self.tasks.count()):
            if self.tasks.item(index).data(Qt.ItemDataRole.UserRole) == target[1]:
                self.tasks.setCurrentRow(index)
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
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.addWidget(QLabel('이 Project에 연결된 기록 · 최근 순서'))
        self.records = QListWidget()
        self.records.itemDoubleClicked.connect(self.show_record)
        layout.addWidget(self.records, 1)
        open_button = QPushButton('선택한 기록 보기')
        open_button.clicked.connect(self.show_record)
        layout.addWidget(open_button)
        self.tabs.addTab(page, '연결된 기록')

    def _make_files(self):
        page = QWidget()
        layout = QVBoxLayout(page)
        self.path_label = QLabel()
        self.path_label.setWordWrap(True)
        layout.addWidget(self.path_label)
        self.file_model = QFileSystemModel(self)
        self.file_model.setReadOnly(True)
        self.file_tree = QTreeView()
        self.file_tree.setModel(self.file_model)
        self.file_tree.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.file_tree.doubleClicked.connect(self.open_selected)
        layout.addWidget(self.file_tree, 1)
        row = QHBoxLayout()
        for title, action in (
            ('파일 열기', self.open_selected), ('새 폴더', self.new_folder),
            ('새 파일', self.new_file), ('이름 바꾸기', self.rename_selected),
            ('폴더로 이동', self.move_selected),
            ('파일 가져오기', self.import_files),
            ('탐색기에서 열기', self.open_folder),
        ):
            button = QPushButton(title)
            button.clicked.connect(action)
            row.addWidget(button)
        layout.addLayout(row)
        self.tabs.addTab(page, '파일')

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
        self.tabs.addTab(page, '일지 · 할 일')

    def reload_projects(self, selected=None):
        self.projects.blockSignals(True)
        self.projects.clear()
        overall = QListWidgetItem('전체 · 일지와 할 일')
        overall.setData(Qt.ItemDataRole.UserRole, None)
        self.projects.addItem(overall)
        for row in self.service.spaces():
            item = QListWidgetItem((row['name'] + ' · Area' if row['kind'] == 'Area' else row['name']))
            item.setData(Qt.ItemDataRole.UserRole, row['id'])
            self.projects.addItem(item)
        self.projects.blockSignals(False)
        choice = 0
        if selected:
            for index in range(1, self.projects.count()):
                if self.projects.item(index).data(Qt.ItemDataRole.UserRole) == selected:
                    choice = index
                    break
        self.projects.setCurrentRow(choice)

    def select_project(self, item, previous=None):
        self.project_id = item.data(Qt.ItemDataRole.UserRole) if item else None
        self.project_name.setText(item.text() if item else 'Project를 선택하세요')
        self.records.clear()
        self.tasks.blockSignals(True)
        self.tasks.clear()
        self.tasks.blockSignals(False)
        self.journal_list.blockSignals(True)
        self.journal_list.clear()
        self.journal_list.blockSignals(False)
        self.journal_id = None
        self.journal_title.clear()
        self.journal_body.clear()
        self.day.setDate(QDate.fromString(work_day(), 'yyyy-MM-dd'))
        if not self.project_id:
            self.project_goal.clear()
            self.path_label.clear()
            self.pages.setCurrentIndex(0)
            self.reload_aggregate()
            return
        self.pages.setCurrentIndex(1)
        row = self.service.db.execute('SELECT grouping_criterion FROM para_space WHERE id=?',
                                      (self.project_id,)).fetchone()
        self.project_goal.setText('목표·묶는 기준: ' + (row[0] or '아직 정하지 않았어요.'))
        try:
            folder = self.service.project_folder(self.project_id)
            self.path_label.setText(str(folder))
            self.file_model.setRootPath(str(folder))
            self.file_tree.setRootIndex(self.file_model.index(str(folder)))
            self.file_tree.setColumnWidth(0, 350)
        except (OSError, ValueError) as exc:
            self.path_label.setText('작업 폴더 확인 필요: ' + str(exc))
        for record in self.service.linked_records(self.project_id, 50):
            label = record['title'] or '제목 없는 기록'
            item = QListWidgetItem(label)
            item.setToolTip(record['body'])
            item.setData(Qt.ItemDataRole.UserRole, record['id'])
            self.records.addItem(item)
        self.reload_tasks()
        self.reload_journals()

    def create_project(self):
        dialog = QDialog(self)
        dialog.setWindowTitle('새 Project 시작')
        form = QVBoxLayout(dialog)
        form.addWidget(QLabel('어떤 일을 시작할까요?'))
        name = QLineEdit()
        name.setPlaceholderText('예: OI/Status 발표 준비')
        form.addWidget(name)
        form.addWidget(QLabel('목표나 결과물 · 비워두면 Project 이름을 사용합니다'))
        goal = QLineEdit()
        goal.setPlaceholderText('예: 5분 발표 자료 완성')
        form.addWidget(goal)
        form.addWidget(QLabel('첫 파일 · 필요한 경우만 선택'))
        kind = QComboBox()
        kind.addItem('작업 폴더만 준비', None)
        for label, extension in (('발표 · PowerPoint', '.pptx'),
                                 ('문서 · Word', '.docx'), ('표 · Excel', '.xlsx'),
                                 ('메모 · Markdown', '.md')):
            kind.addItem(label, extension)
        form.addWidget(kind)
        file_name = QLineEdit()
        file_name.setPlaceholderText('첫 파일 이름 · 비워두면 Project 이름을 사용합니다')
        form.addWidget(file_name)
        row = QHBoxLayout()
        cancel = QPushButton('취소')
        cancel.clicked.connect(dialog.reject)
        confirm = QPushButton('작업 시작')
        confirm.clicked.connect(dialog.accept)
        row.addWidget(cancel)
        row.addWidget(confirm)
        form.addLayout(row)
        if dialog.exec() != QDialog.DialogCode.Accepted or not name.text().strip():
            return
        try:
            project_id = self.service.create_project(name.text(), goal.text() or name.text())
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, 'Project 준비', str(exc))
            return
        self.reload_projects(project_id)
        self.tabs.setCurrentIndex(1)
        if kind.currentData():
            try:
                from .managed_workspace import safe_part
                fallback = safe_part(name.text().replace('/', '_').replace('\\', '_'))
                first_file = self.service.create_document(
                    project_id, self.service.project_folder(project_id),
                    file_name.text() or fallback, kind.currentData(),
                )
                QDesktopServices.openUrl(QUrl.fromLocalFile(str(first_file)))
            except (OSError, ValueError, ImportError) as exc:
                QMessageBox.warning(self, '첫 파일 만들기',
                                    'Project 폴더는 만들어졌지만 첫 파일을 준비하지 못했습니다.\n' + str(exc))

    def show_record(self, item=None):
        item = item if isinstance(item, QListWidgetItem) else self.records.currentItem()
        if not item or not self.open_record:
            return
        record_id = item.data(Qt.ItemDataRole.UserRole)
        self.close()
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

    def open_selected(self, index=None):
        path = self._selected_path()
        if not path:
            return
        try:
            path = self.service._inside(self.project_id, path)
            if not QDesktopServices.openUrl(QUrl.fromLocalFile(str(path))):
                raise OSError('이 파일을 열 기본 프로그램을 찾지 못했습니다.')
        except (OSError, ValueError, PermissionError) as exc:
            QMessageBox.warning(self, '파일 열기', str(exc))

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
        if not self.project_id:
            return
        choices = {'메모 · Markdown': '.md', '텍스트': '.txt',
                   '발표 · PowerPoint': '.pptx', '문서 · Word': '.docx',
                   '표 · Excel': '.xlsx'}
        choice, ok = QInputDialog.getItem(self, '새 파일', '만들 파일 형식', list(choices), 0, False)
        if not ok:
            return
        name, ok = QInputDialog.getText(self, '새 파일', '파일 이름')
        if not ok or not name.strip():
            return
        try:
            target = self.service.create_document(self.project_id, self._selected_directory(),
                                                  name, choices[choice])
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(target)))
        except (OSError, ValueError, ImportError) as exc:
            QMessageBox.warning(self, '새 파일', str(exc))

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

    def import_files(self):
        if not self.project_id:
            return
        names, _ = QFileDialog.getOpenFileNames(self, '이 Project로 가져올 파일 선택')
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
                item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
                item.setCheckState(Qt.CheckState.Checked if row['state'] == 'done' else Qt.CheckState.Unchecked)
                self.tasks.addItem(item)
        self.tasks.blockSignals(False)

    def add_task(self):
        if not self.project_id:
            return
        try:
            self.service.add_task(self.project_id, self.task_input.text())
            self.task_input.clear()
            self.reload_tasks()
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, '할 일', str(exc))

    def task_changed(self, item):
        if not item:
            return
        try:
            self.service.set_task_done(item.data(Qt.ItemDataRole.UserRole),
                                       item.checkState() == Qt.CheckState.Checked)
            self.reload_tasks()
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
        if not self.project_id:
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
        if not self.project_id:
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
