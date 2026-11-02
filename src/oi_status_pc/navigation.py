from pathlib import Path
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
            db.commit()
        settings.setValue('library',str(location))
        return str(location)


class ParaGraph(QGraphicsView):
    def __init__(self, lib, parent):
        super().__init__(parent)
        self.lib = lib
        self.setScene(QGraphicsScene(self))
        self.setDragMode(QGraphicsView.DragMode.ScrollHandDrag)

    def reload(self):
        scene = self.scene()
        scene.clear()
        y = 0
        for kind in ('Project','Area','Recource','Archive'):
            scene.addText('Resource' if kind=='Recource' else kind).setPos(0,y)
            y += 34
            for space in self.lib.db.execute('SELECT id,name FROM para_space WHERE kind=? ORDER BY name',(kind,)):
                start = y
                scene.addText(space['name']).setPos(30,start)
                rows = self.lib.db.execute("""SELECT r.title,l.reason,l.state,t.name AS topic FROM para_link l JOIN record r
                    ON r.id=l.record_id LEFT JOIN pc_topic t ON t.record_id=r.id WHERE l.para_space_id=? AND l.state!='rejected' ORDER BY t.name,r.title""",(space['id'],))
                topics = {}
                for row in rows:
                    pen = QPen(QColor('#708090'))
                    if row['state']=='proposed':
                        pen.setStyle(Qt.PenStyle.DashLine)
                    topic=row['topic']
                    if topic and topic not in topics:
                        topics[topic]=y+14
                        scene.addText(topic).setPos(285,y)
                        scene.addLine(235,start+14,280,y+14,pen)
                    scene.addLine(510 if topic else 235, topics.get(topic,start+14),565,y+14,pen)
                    node = scene.addText(row['title'])
                    node.setPos(565,y)
                    node.setToolTip(row['reason'])
                    y += 32
                y = max(y,start+32)+12
        self.setSceneRect(scene.itemsBoundingRect())
