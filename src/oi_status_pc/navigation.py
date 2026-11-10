from pathlib import Path
from datetime import datetime
import subprocess
import sys
from PySide6.QtCore import QSettings, QStandardPaths, Qt
from PySide6.QtGui import QColor, QPen
from PySide6.QtWidgets import (QCheckBox, QDialog, QDialogButtonBox, QFileDialog, QInputDialog,
    QGraphicsScene, QGraphicsView, QLabel, QPushButton, QVBoxLayout, QMessageBox)
from .core import Library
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
    if fresh_test:
        info = QLabel('기존 Library는 그대로 둡니다. 이번 시험만 사용할 빈 Library와 작업 공간을 만듭니다.\n자료 폴더는 직접 선택해 주세요.')
        info.setWordWrap(True)
        layout.addWidget(info)
    documents = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.DocumentsLocation)
    default_library, default_para = default_storage_paths(documents, test_root)
    folder = QPushButton(str(default_library))
    def choose():
        value = QFileDialog.getExistingDirectory(dialog, '보관함 선택')
        if value:
            folder.setText(value)
    folder.clicked.connect(choose)
    layout.addWidget(QLabel('자료를 보관할 위치'))
    layout.addWidget(folder)
    workspace = QPushButton(str(default_para))
    def choose_workspace():
        value = QFileDialog.getExistingDirectory(dialog, '작업 공간 선택', str(Path(documents)))
        if value:
            workspace.setText(value)
    workspace.clicked.connect(choose_workspace)
    layout.addWidget(QLabel('앞으로 작업할 PARA 공간 · 나중에 바꿀 수 있습니다'))
    layout.addWidget(workspace)
    location_hint = QLabel('같은 폴더를 골라도 Library와 작업 공간은 그 안에 별도 하위 폴더로 만듭니다.')
    location_hint.setWordWrap(True)
    layout.addWidget(location_hint)
    layout.addWidget(QLabel('처음 살펴볼 폴더를 고르세요. 선택한 폴더의 하위 파일도 포함됩니다.'))
    sources = []
    seen = set()
    for key in ('DownloadLocation', 'DocumentsLocation', 'DesktopLocation'):
        path = QStandardPaths.writableLocation(getattr(QStandardPaths.StandardLocation, key))
        if path and Path(path).is_dir() and str(Path(path).resolve()).casefold() not in seen:
            seen.add(str(Path(path).resolve()).casefold())
            check = QCheckBox(path)
            check.setChecked(not fresh_test)
            layout.addWidget(check)
            sources.append(check)
    extra = QPushButton('다른 폴더 추가')
    def add_path(value):
        if not value or str(Path(value).resolve()).casefold() in seen:
            return
        seen.add(str(Path(value).resolve()).casefold())
        check = QCheckBox(str(value))
        check.setChecked(True)
        layout.insertWidget(layout.indexOf(extra), check)
        sources.append(check)
    def add_folder():
        add_path(QFileDialog.getExistingDirectory(dialog, '처음 살펴볼 폴더 추가'))
    extra.clicked.connect(add_folder)
    layout.addWidget(extra)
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
    layout.addWidget(recommend)
    exclusions = []
    exclude_button = QPushButton('수집에서 제외할 하위 폴더 추가')
    def add_exclusion():
        value = QFileDialog.getExistingDirectory(dialog, '가져오지 않을 폴더 선택')
        if value and Path(value).resolve() not in [Path(c.text()).resolve() for c in exclusions]:
            check = QCheckBox(str(Path(value).resolve()))
            check.setChecked(True)
            layout.insertWidget(layout.indexOf(exclude_button) + 1 + len(exclusions), check)
            exclusions.append(check)
    exclude_button.clicked.connect(add_exclusion)
    layout.addWidget(exclude_button)
    exclude_hint = QLabel('프로그램·게임·개인 폴더는 여기서 빼세요. 체크를 풀면 제외 목록에서 빠집니다.')
    exclude_hint.setWordWrap(True)
    layout.addWidget(exclude_hint)
    explanation = QLabel('선택한 폴더의 파일을 처음에 읽고 개인 Library에 보관합니다. 원래 파일은 검토 전에는 옮기지 않습니다. 이후 PARA 위치를 살펴보고 이동하거나 원본을 유지한 채 복사할 수 있습니다.')
    explanation.setWordWrap(True)
    layout.addWidget(explanation)
    ai_auto = QCheckBox('선택한 폴더의 새 기록을 Codex에 보내 자동으로 정리')
    ai_auto.setChecked(not fresh_test)
    layout.addWidget(ai_auto)
    login_auto = QCheckBox('Windows 로그인 때 앱을 열어 수집·정리')
    login_auto.setChecked(not fresh_test)
    layout.addWidget(login_auto)
    buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
    layout.addWidget(buttons)
    buttons.accepted.connect(dialog.accept)
    buttons.rejected.connect(dialog.reject)
    while dialog.exec():
        selected_location = Path(folder.text()).resolve()
        selected_managed = Path(workspace.text()).resolve()
        try:
            location, managed = storage_paths(selected_location, selected_managed)
        except ValueError as exc:
            QMessageBox.warning(dialog,'위치 확인',str(exc))
            continue
        chosen = sorted((Path(c.text()).resolve() for c in sources if c.isChecked()),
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
