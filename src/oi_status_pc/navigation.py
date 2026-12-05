# SPDX-License-Identifier: GPL-3.0-only
from pathlib import Path
from datetime import datetime
import subprocess
import sys
from PySide6.QtCore import QProcess, QProcessEnvironment, QSettings, QStandardPaths, Qt, QTimer, QUrl
from PySide6.QtGui import QColor, QDesktopServices, QPen
from PySide6.QtWidgets import (QCheckBox, QDialog, QFileDialog, QHBoxLayout, QInputDialog,
    QGraphicsScene, QGraphicsView, QLabel, QPushButton, QScrollArea, QStackedWidget,
    QVBoxLayout, QWidget, QMessageBox)
from .core import Library
from .codex_cli import login_required, resolve_codex
from .folder_recommendations import recommend_folders


def _new_child(parent, name, other=None):
    """Choose a new child without reusing an unrelated existing folder."""
    for number in range(1, 1000):
        candidate = parent / (name if number == 1 else f'{name} {number}')
        if not candidate.exists() and (other is None or not
                (candidate == other or candidate.is_relative_to(other) or other.is_relative_to(candidate))):
            return candidate
    raise ValueError('새 보관 폴더 이름을 정할 수 없습니다.')


def storage_paths(library_choice, workspace_choice):
    """Split overlapping selections into distinct physical storage folders."""
    library = Path(library_choice).resolve()
    workspace = Path(workspace_choice).resolve()
    if library == workspace:
        container = _new_child(library, 'OI Status')
        return container / 'Library', container / 'workspace'
    if workspace.is_relative_to(library):
        return _new_child(library, 'OI Status Library', workspace), workspace
    if library.is_relative_to(workspace):
        return library, _new_child(workspace, 'OI Status workspace', library)
    return library, workspace


def default_storage_paths(documents, test_root=None):
    base = Path(test_root) / 'workspace' if test_root else Path(documents) / 'workspace'
    return base / 'Library', base / 'PARA'


def setup_library(fresh_test=False):
    settings = QSettings('OI', 'OI Status')
    saved = None if fresh_test else settings.value('library')
    if saved and (Path(saved) / 'library.sqlite3').is_file():
        return saved
    test_root = Path.home() / 'OI Status Test' / datetime.now().strftime('%Y%m%d_%H%M%S_%f') if fresh_test else None
    dialog = QDialog()
    dialog.setWindowTitle('빈 시험용 Library 시작하기' if fresh_test else '내 Library 시작하기')
    layout = QVBoxLayout(dialog)
    dialog.resize(640, 540)
    step_label = QLabel()
    layout.addWidget(step_label)
    pages = QStackedWidget()
    layout.addWidget(pages, 1)
    location_page = QWidget()
    location_layout = QVBoxLayout(location_page)
    pages.addWidget(location_page)
    sources_page = QWidget()
    sources_layout = QVBoxLayout(sources_page)
    sources_scroll = QScrollArea()
    sources_scroll.setWidgetResizable(True)
    sources_scroll.setWidget(sources_page)
    pages.addWidget(sources_scroll)
    ai_page = QWidget()
    ai_layout = QVBoxLayout(ai_page)
    pages.addWidget(ai_page)
    review_page = QWidget()
    review_layout = QVBoxLayout(review_page)
    pages.addWidget(review_page)
    if fresh_test:
        info = QLabel('기존 Library는 그대로 둡니다. 이번 시험만 사용할 빈 Library와 작업 공간을 만듭니다.\n자료 폴더는 직접 선택해 주세요.')
        info.setWordWrap(True)
        location_layout.addWidget(info)
    documents = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.DocumentsLocation)
    default_library, default_para = default_storage_paths(documents, test_root)
    documents_path = Path(documents).resolve() if documents else None

    def set_storage_path(button, value):
        path = Path(value).resolve()
        button.setProperty('storage_path', str(path))
        button.setToolTip(str(path))
        if documents_path is not None and path.is_relative_to(documents_path):
            button.setText(str(Path('문서') / path.relative_to(documents_path)))
        else:
            button.setText(str(path))

    folder = QPushButton()
    set_storage_path(folder, default_library)
    def choose():
        value = QFileDialog.getExistingDirectory(dialog, '보관함 선택')
        if value:
            set_storage_path(folder, value)
    folder.clicked.connect(choose)
    location_layout.addWidget(QLabel('자료를 보관할 위치'))
    location_layout.addWidget(folder)
    workspace = QPushButton()
    set_storage_path(workspace, default_para)
    def choose_workspace():
        value = QFileDialog.getExistingDirectory(dialog, '작업 공간 선택', str(Path(documents)))
        if value:
            set_storage_path(workspace, value)
    workspace.clicked.connect(choose_workspace)
    location_layout.addWidget(QLabel('앞으로 작업할 PARA 공간 · 나중에 바꿀 수 있습니다'))
    location_layout.addWidget(workspace)
    location_hint = QLabel('같은 폴더를 골라도 Library와 작업 공간은 그 안에 별도 하위 폴더로 만듭니다.')
    location_hint.setWordWrap(True)
    location_layout.addWidget(location_hint)
    location_layout.addStretch()
    sources_layout.addWidget(QLabel('처음 살펴볼 폴더를 고르세요. 선택한 폴더의 하위 파일도 포함됩니다.'))
    sources = []
    seen = set()
    for key, label in (('DownloadLocation', '다운로드'), ('DocumentsLocation', '문서'),
                       ('DesktopLocation', '바탕화면')):
        path = QStandardPaths.writableLocation(getattr(QStandardPaths.StandardLocation, key))
        if path and Path(path).is_dir() and str(Path(path).resolve()).casefold() not in seen:
            seen.add(str(Path(path).resolve()).casefold())
            check = QCheckBox(label)
            check.setToolTip(str(path))
            check.setChecked(not fresh_test)
            sources_layout.addWidget(check)
            sources.append((check, Path(path).resolve()))
    extra = QPushButton('다른 폴더 추가')
    def add_path(value):
        if not value or str(Path(value).resolve()).casefold() in seen:
            return
        seen.add(str(Path(value).resolve()).casefold())
        check = QCheckBox(str(value))
        check.setChecked(True)
        sources_layout.insertWidget(sources_layout.indexOf(extra), check)
        sources.append((check, Path(value).resolve()))
    def add_folder():
        add_path(QFileDialog.getExistingDirectory(dialog, '처음 살펴볼 폴더 추가'))
    extra.clicked.connect(add_folder)
    sources_layout.addWidget(extra)
    recommend = QPushButton('활동 폴더 추천받기')
    def suggest_folder():
        parent = QFileDialog.getExistingDirectory(dialog, '폴더 후보를 살펴볼 위치 선택')
        if not parent:return
        if QMessageBox.question(dialog,'폴더 후보 확인',
            parent+'\n파일 이름·수정 시각·크기만 확인해 최근 활동이 있는 하위 폴더를 찾습니다. 내용은 읽지 않습니다. 계속할까요?') != QMessageBox.StandardButton.Yes:
            return
        try:
            found,inspected,limited = recommend_folders(parent)
        except (OSError,ValueError) as exc:
            QMessageBox.warning(dialog,'폴더 추천',str(exc))
            return
        if not found:
            QMessageBox.information(dialog,'폴더 추천','최근 일반 파일이 있는 하위 폴더를 찾지 못했습니다.')
            return
        names=[f'{path.name} · 최근 파일 {count}개' for path,count,_days in found]
        choice,ok=QInputDialog.getItem(dialog,'활동 폴더 추천',
            f'{inspected}개 파일의 위치·시각을 확인했습니다.'+
            (' 일부만 확인했습니다.' if limited else '')+'\n추가할 폴더를 고르세요.',names,0,False)
        if ok:add_path(found[names.index(choice)][0])
    recommend.clicked.connect(suggest_folder)
    sources_layout.addWidget(recommend)
    exclusions = []
    exclude_button = QPushButton('수집에서 제외할 하위 폴더 추가')
    def add_exclusion():
        value = QFileDialog.getExistingDirectory(dialog, '가져오지 않을 폴더 선택')
        if value and Path(value).resolve() not in [Path(c.text()).resolve() for c in exclusions]:
            check = QCheckBox(str(Path(value).resolve()))
            check.setChecked(True)
            sources_layout.insertWidget(sources_layout.indexOf(exclude_button) + 1 + len(exclusions), check)
            exclusions.append(check)
    exclude_button.clicked.connect(add_exclusion)
    sources_layout.addWidget(exclude_button)
    exclude_hint = QLabel('프로그램·게임·개인 폴더는 여기서 빼세요. 체크를 풀면 제외 목록에서 빠집니다.')
    exclude_hint.setWordWrap(True)
    sources_layout.addWidget(exclude_hint)
    sources_layout.addStretch()
    explanation = QLabel('선택한 폴더의 파일을 처음에 읽고 개인 Library에 보관합니다. 원래 파일은 검토 전에는 옮기지 않습니다. 이후 PARA 위치를 살펴보고 이동하거나 원본을 유지한 채 복사할 수 있습니다.')
    explanation.setWordWrap(True)
    review_layout.addWidget(explanation)
    ai_auto = QCheckBox('선택한 폴더의 새 기록을 Codex에 보내 자동으로 정리')
    ai_auto.setChecked(not fresh_test)
    ai_status = QLabel()
    ai_status.setWordWrap(True)
    ai_layout.addWidget(ai_status)
    ai_layout.addWidget(ai_auto)
    ai_project=QCheckBox('Codex 작업 중 Project 기록·할 일·Supporter 연동 자동 설정')
    ai_project.setChecked(not fresh_test);ai_layout.addWidget(ai_project)
    ai_help = QPushButton('Codex 설치 안내 열기')
    ai_help.clicked.connect(lambda: QDesktopServices.openUrl(QUrl('https://developers.openai.com/codex/cli/')))
    ai_layout.addWidget(ai_help)
    ai_check = QPushButton('Codex 상태 다시 확인')
    login_probe = QProcess(dialog)
    login_probe.setProcessChannelMode(QProcess.ProcessChannelMode.MergedChannels)
    probe_timeout = QTimer(dialog)
    probe_timeout.setSingleShot(True)
    probe_timeout.setInterval(5000)
    probe_timeout.timeout.connect(login_probe.kill)

    def show_ai_status(message, available):
        probe_timeout.stop()
        ai_check.setEnabled(True)
        ai_status.setText(message)
        if not available:
            ai_auto.setChecked(False);ai_project.setChecked(False)
        ai_auto.setEnabled(available);ai_project.setEnabled(available)

    def login_checked(code, exit_status):
        output = bytes(login_probe.readAllStandardOutput())
        if code == 0 and exit_status == QProcess.ExitStatus.NormalExit:
            show_ai_status('Codex CLI 로그인 확인됨. 자동 정리를 사용할 수 있어요.', True)
        elif login_required(output):
            show_ai_status('Codex CLI가 설치되어 있어요. 터미널에서 codex login을 한 뒤 다시 확인하세요.', False)
        else:
            show_ai_status('Codex CLI는 찾았지만 로그인 상태를 확인하지 못했어요. 다시 확인하거나 자료를 먼저 모을 수 있어요.', True)

    def probe_failed(error):
        if error == QProcess.ProcessError.FailedToStart:
            show_ai_status('Codex CLI 경로는 찾았지만 실행하지 못했어요.', False)

    def check_ai():
        if login_probe.state() != QProcess.ProcessState.NotRunning:
            return
        cli = resolve_codex()
        if cli is None:
            show_ai_status('Codex CLI 실행 파일을 찾지 못했어요. AI 없이 자료를 먼저 모을 수 있어요.', False)
            return
        environment = QProcessEnvironment()
        for name, value in cli.env.items():
            environment.insert(name, value)
        login_probe.setProcessEnvironment(environment)
        ai_status.setText('Codex CLI 로그인 상태를 확인하고 있어요.')
        ai_check.setEnabled(False)
        probe_timeout.start()
        login_probe.start(cli.executable, ['login', 'status'])

    def cancel_login_check(_result):
        probe_timeout.stop()
        if login_probe.state() != QProcess.ProcessState.NotRunning:
            login_probe.kill()
            login_probe.waitForFinished(1000)

    login_probe.finished.connect(login_checked)
    login_probe.errorOccurred.connect(probe_failed)
    dialog.finished.connect(cancel_login_check)
    ai_check.clicked.connect(check_ai)
    ai_layout.addWidget(ai_check)
    login_auto = QCheckBox('Windows 로그인 때 앱을 열어 수집·정리')
    login_auto.setChecked(not fresh_test)
    review_layout.addWidget(login_auto)
    review_summary = QLabel()
    review_summary.setWordWrap(True)
    review_layout.insertWidget(0, review_summary)
    ai_layout.addStretch()
    review_layout.addStretch()
    previous = QPushButton('이전')
    cancel = QPushButton('취소')
    next_step = QPushButton('다음')
    navigation = QHBoxLayout()
    navigation.addWidget(previous)
    navigation.addStretch()
    navigation.addWidget(cancel)
    navigation.addWidget(next_step)
    layout.addLayout(navigation)
    step_names = ('1/4 · 작업 공간', '2/4 · 자료 폴더', '3/4 · AI 정리', '4/4 · 확인하고 시작')
    def update_step():
        index = pages.currentIndex()
        step_label.setText(step_names[index])
        previous.setEnabled(index > 0)
        next_step.setText('첫 자료 수집 시작' if index == 3 else '다음')
        if index == 3:
            chosen = [item.text() for item, _path in sources if item.isChecked()]
            excluded = sum(item.isChecked() for item in exclusions)
            review_summary.setText(
                f'Library: {folder.text()}\nPARA 작업 공간: {workspace.text()}\n'
                f'살펴볼 폴더: {", ".join(chosen) if chosen else "선택 안 함"}\n'
                f'제외할 폴더: {excluded}개\n'
                f'AI 자동 정리: {"Codex 사용" if ai_auto.isChecked() else "사용 안 함"}\n'
                f'프로젝트 Codex 연동: {"자동 연결" if ai_project.isChecked() else "사용 안 함"}')
    def go_next():
        if pages.currentIndex() == 3:
            dialog.accept()
        else:
            pages.setCurrentIndex(pages.currentIndex() + 1)
            if pages.currentIndex() == 2:
                check_ai()
            update_step()
    def go_previous():
        pages.setCurrentIndex(pages.currentIndex() - 1)
        update_step()
    previous.clicked.connect(go_previous)
    next_step.clicked.connect(go_next)
    cancel.clicked.connect(dialog.reject)
    update_step()
    while dialog.exec():
        selected_location = Path(folder.property('storage_path'))
        selected_managed = Path(workspace.property('storage_path'))
        try:
            location, managed = storage_paths(selected_location, selected_managed)
        except ValueError as exc:
            QMessageBox.warning(dialog,'위치 확인',str(exc))
            continue
        chosen = sorted((path for check, path in sources if check.isChecked()),
                        key=lambda path: len(path.parts))
        paths = []
        for path in chosen:
            if not any(path.is_relative_to(parent) for parent in paths):
                paths.append(path)
        if fresh_test and any(path.exists() and (not path.is_dir() or any(path.iterdir())) for path in (location, managed)):
            QMessageBox.warning(dialog,'시험 공간 확인','빈 시험용 Library와 작업 공간 폴더를 선택하세요. 기존 데이터가 있는 폴더는 사용하지 않습니다.')
            continue
        if any(p.is_relative_to(location) for p in paths):
            QMessageBox.warning(dialog,'위치 확인','Library 저장소 내부는 수집 폴더로 지정할 수 없습니다.')
            continue
        if any(not path.is_dir() for path in paths):
            QMessageBox.warning(dialog,'폴더 확인','선택한 자료 폴더 중 접근할 수 없는 위치가 있습니다.')
            continue
        excluded_paths = [Path(c.text()).resolve() for c in exclusions if c.isChecked()]
        if any(not any(excluded != source and excluded.is_relative_to(source) for source in paths)
               for excluded in excluded_paths):
            QMessageBox.warning(dialog,'제외 폴더 확인','수집 대상으로 선택한 폴더의 하위 폴더만 제외할 수 있습니다.')
            continue
        if (location, managed) != (selected_location, selected_managed):
            QMessageBox.information(dialog,'폴더 자동 분리',
                f'Library 저장소: {location}\nPARA 작업 공간: {managed}\n'
                '수집 대상 안의 Library 저장소는 자동으로 제외합니다.')
        lib = Library(location)
        try:
            managed.mkdir(parents=True, exist_ok=True)
            existing = {Path(r[0]) for r in lib.db.execute('SELECT location FROM source_root WHERE enabled=1')}
            for path in paths:
                if path not in existing:
                    lib.add_source(path, consent=True)
            lib.set_capture_exclusions(excluded_paths)
        except (OSError, ValueError) as exc:
            QMessageBox.warning(dialog,'설정 확인',str(exc))
            continue
        finally:
            lib.db.close()
        import sqlite3
        from contextlib import closing
        with closing(sqlite3.connect(location/'library.sqlite3')) as db:
            db.execute("INSERT OR REPLACE INTO pc_setting VALUES ('first_capture','yes')")
            db.execute("INSERT OR REPLACE INTO pc_setting VALUES ('codex_auto_consent',?)",('yes' if ai_auto.isChecked() else 'no',))
            db.execute("INSERT OR REPLACE INTO pc_setting VALUES ('codex_project_consent',?)",('yes' if ai_project.isChecked() else 'no',))
            db.execute("INSERT OR REPLACE INTO pc_setting VALUES ('managed_workspace_root',?)",(str(managed),))
            db.commit()
        if not fresh_test and sys.platform == 'win32' and login_auto.isChecked():
            import winreg
            exe = Path(sys.executable).with_name('pythonw.exe')
            launcher = Path(__file__).resolve().parents[1] / 'oi_status_login.pyw'
            command = subprocess.list2cmdline([str(exe),str(launcher),'--home',str(location),'--login-capture'])
            try:
                with winreg.CreateKey(winreg.HKEY_CURRENT_USER,r'Software\Microsoft\Windows\CurrentVersion\Run') as key:
                    winreg.SetValueEx(key,'OI Status',0,winreg.REG_SZ,command)
            except OSError as exc:
                QMessageBox.warning(dialog,'자동 시작 설정',f'Library는 준비됐지만 Windows 로그인 자동 시작을 등록하지 못했어요: {exc}')
        if not fresh_test:
            settings.setValue('library',str(location))
        return str(location)


from .para_graph import ParaGraph
