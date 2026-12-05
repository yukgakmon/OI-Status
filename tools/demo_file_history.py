# SPDX-License-Identifier: GPL-3.0-only
"""Launch a deterministic, isolated file-history demo without any personal data or AI calls."""
from pathlib import Path
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from PySide6.QtWidgets import QApplication
from oi_status_pc.core import Library
from oi_status_pc.project_workspace import ProjectWorkspace
from oi_status_pc.file_history import FileHistory
from oi_status_pc.__main__ import Window
from oi_status_pc.continuation_view import FileHistoryDialog

app = QApplication(sys.argv)
root = Path(tempfile.mkdtemp(prefix='oi_status_demo_'))
print('Isolated demo:', root, flush=True)
lib = Library(root / 'Library')
with lib.db:
    lib.db.execute("INSERT INTO pc_setting VALUES ('managed_workspace_root',?)", (str(root / 'workspace'),))
ws = ProjectWorkspace(lib)
pid = ws.create('발표 준비 시연', '파일 변화와 분기 경험 확인', 'free')
path = ws.pm.project_folder(pid) / '작업' / '발표_기획.md'

def capture(text):
    path.write_text(text, encoding='utf-8')
    _, errors = lib.capture('manual')
    if errors:
        raise RuntimeError(str(errors))
    return lib.db.execute('SELECT record_id FROM pc_snapshot WHERE path=?', (str(path),)).fetchone()[0]

capture('# 발표 기획\n\n문제 상황 설명\n서비스 소개\n')
v2 = capture('# 발표 기획\n\n사용자 경험에서 문제 제기\n서비스 소개\n기능 시연\n')
capture('# 발표 기획\n\n사용자 경험에서 문제 제기\n기능별 설명\n비즈니스 모델\n')
capture('# 발표 기획\n\n사용자 경험에서 문제 제기\n기능별 설명\n검증 결과\n비즈니스 모델\n')
history = FileHistory(lib)
history.nodes(path)
history.checkout(path, v2)
capture('# 발표 기획\n\n사용자 경험에서 문제 제기\n실제 프로젝트 진행 시연\n기록과 성장의 연결\n')
capture('# 발표 기획\n\n사용자 경험에서 문제 제기\n실제 프로젝트 진행 시연\n과거 버전 활용\n기록과 성장의 연결\n')
lib.db.close()
window = Window(root / 'Library', idle=True)
window.show()
window.project_dialog.reload_projects(pid)
dialog = FileHistoryDialog(window.lib, path, window)
dialog.show()
if '--check' in sys.argv:
    from PySide6.QtCore import QTimer
    def check():
        assert len(dialog.nodes) == 6
        assert any(n['label'] == 'v4-1' and n['current'] for n in dialog.nodes)
        print('Demo verified: 6 versions and current v4-1', flush=True)
        dialog.close()
        window.close()
        app.quit()
    QTimer.singleShot(100, check)
sys.exit(app.exec())
