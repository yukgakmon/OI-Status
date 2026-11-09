from pathlib import Path
import subprocess
import sys
from PySide6.QtCore import QSettings, QStandardPaths, Qt
from PySide6.QtGui import QColor, QPen
from PySide6.QtWidgets import (QCheckBox, QDialog, QDialogButtonBox, QFileDialog,
    QGraphicsScene, QGraphicsView, QLabel, QPushButton, QVBoxLayout, QMessageBox)
from .core import Library


def setup_library():
    settings = QSettings('OI', 'OI Status')
    saved = settings.value('library')
    if saved and (Path(saved) / 'library.sqlite3').is_file():
        return saved
    dialog = QDialog()
    dialog.setWindowTitle('내 Library 시작하기')
    layout = QVBoxLayout(dialog)
    folder = QPushButton(str(Path.home() / 'OI Library'))
    def choose():
        value = QFileDialog.getExistingDirectory(dialog, '보관함 선택')
        if value:
            folder.setText(value)
    folder.clicked.connect(choose)
    layout.addWidget(QLabel('자료를 보관할 위치'))
    layout.addWidget(folder)
    layout.addWidget(QLabel('하위 폴더까지 수집을 허용할 위치를 확인하세요.'))
    sources = []
    for key in ('DownloadLocation', 'DocumentsLocation', 'DesktopLocation'):
        path = QStandardPaths.writableLocation(getattr(QStandardPaths.StandardLocation, key))
        if path and Path(path).is_dir():
            check = QCheckBox(path)
            check.setChecked(True)
            layout.addWidget(check)
            sources.append(check)
    ai_auto = QCheckBox('선택한 폴더의 새 기록을 Codex에 보내 자동으로 정리')
    ai_auto.setChecked(True)
    layout.addWidget(ai_auto)
    login_auto = QCheckBox('Windows 로그인 때 앱을 열어 수집·정리')
    login_auto.setChecked(True)
    layout.addWidget(login_auto)
    buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
    layout.addWidget(buttons)
    buttons.accepted.connect(dialog.accept)
    buttons.rejected.connect(dialog.reject)
    while dialog.exec():
        location = Path(folder.text()).resolve()
        paths = [Path(c.text()).resolve() for c in sources if c.isChecked()]
        if any(location.is_relative_to(p) or p.is_relative_to(location) for p in paths):
            QMessageBox.warning(dialog,'위치 확인','보관함과 수집 폴더가 겹칩니다. 위치를 변경하세요.')
            continue
        lib = Library(location)
        try:
            existing = {Path(r[0]) for r in lib.db.execute('SELECT location FROM source_root WHERE enabled=1')}
            for path in paths:
                if path not in existing:
                    lib.add_source(path, consent=True)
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
            db.commit()
        if sys.platform == 'win32' and login_auto.isChecked():
            import winreg
            exe = Path(sys.executable).with_name('pythonw.exe')
            launcher = Path(__file__).resolve().parents[1] / 'oi_status_login.pyw'
            command = subprocess.list2cmdline([str(exe),str(launcher),'--home',str(location),'--login-capture'])
            try:
                with winreg.CreateKey(winreg.HKEY_CURRENT_USER,r'Software\Microsoft\Windows\CurrentVersion\Run') as key:
                    winreg.SetValueEx(key,'OI Status',0,winreg.REG_SZ,command)
            except OSError as exc:
                QMessageBox.warning(dialog,'자동 시작 설정',f'Library는 준비됐지만 Windows 로그인 자동 시작을 등록하지 못했어요: {exc}')
        settings.setValue('library',str(location))
        return str(location)


from .para_graph import ParaGraph
