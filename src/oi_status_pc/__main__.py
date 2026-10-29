import sys
import subprocess
from pathlib import Path
from PySide6.QtCore import QThread, Signal, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (QApplication,QMainWindow,QWidget,QVBoxLayout,QHBoxLayout,QPushButton,QLineEdit,QListWidget,QListWidgetItem,QTextEdit,QFileDialog,QMessageBox,QInputDialog,QComboBox,QAbstractItemView)
from .core import Library

class Task(QThread):
    result=Signal(str)
    def __init__(self,home,action):
        super().__init__()
        self.home,self.action=home,action
    def run(self):
        lib=None
        try:
            lib=Library(self.home)
            self.result.emit(str(self.action(lib)))
        except Exception as exc:
            self.result.emit('실패: '+str(exc))
        finally:
            if lib:
                lib.db.close()

class Window(QMainWindow):
    def __init__(self,home):
        super().__init__()
        self.lib=Library(home)
        self.worker=None
        self.server=None
        self.setWindowTitle('OI Status · Library / Supporter — 개발 프로토타입')
        self.resize(1050,720)
        widget=QWidget(); self.setCentralWidget(widget)
        layout=QVBoxLayout(widget)
        self.buttons=[]
        row=QHBoxLayout(); layout.addLayout(row)
        for title,action in [('수집 폴더 동의',self.add_source),('지금 기록',lambda:self.run_task(lambda lib:lib.capture('manual'))),('시작 시 정리',self.startup),('로컬 모델 실행',self.start_model),('AI 초안 생성',lambda:self.run_task(lambda lib:f'{lib.analyze()}개 초안 생성')),('PARA 공간 만들기',self.project)]:
            button=QPushButton(title);button.clicked.connect(action);row.addWidget(button);self.buttons.append(button)
        self.purpose=QComboBox();self.purpose.addItems(['과거 기록 찾기','중단한 일 이어 하기','새 결과물에 활용하기']);layout.addWidget(self.purpose)
        self.query=QLineEdit();self.query.setPlaceholderText('찾을 주제 또는 Project 이름');self.query.textChanged.connect(self.refresh);layout.addWidget(self.query)
        self.intent=QLineEdit();self.intent.setPlaceholderText('활용 목적: 예) 토익 공부 경험으로 유튜브 영상 만들기');layout.addWidget(self.intent)
        self.items=QListWidget();self.items.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection);self.items.itemSelectionChanged.connect(self.detail);layout.addWidget(self.items)
        self.preview=QTextEdit();self.preview.setReadOnly(True);layout.addWidget(self.preview)
        row=QHBoxLayout();layout.addLayout(row)
        for title,action in [('현재 원본 열기',self.open_source),('PARA 연결·수정',self.link),('맥락 답변',self.answer),('선택 자료 내보내기',self.export)]:
            button=QPushButton(title);button.clicked.connect(action);row.addWidget(button);self.buttons.append(button)
        self.refresh()
        self.statusBar().showMessage('시험 폴더부터 사용하세요. 수집은 폴더 동의 후 실행됩니다.')

    def selected(self):
        return [item.data(256) for item in self.items.selectedItems()]
    def run_task(self,action):
        if self.worker and self.worker.isRunning():return
        for b in self.buttons:b.setEnabled(False)
        self.worker=Task(self.lib.home,action)
        self.worker.result.connect(self.finished)
        self.worker.start()
        self.statusBar().showMessage('처리 중…')
    def finished(self,message):
        for b in self.buttons:b.setEnabled(True)
        self.statusBar().showMessage(message)
        self.refresh()
    def startup(self):
        def action(lib):
            result=lib.capture('startup')
            return f'{result}; AI 초안 {lib.analyze()}개'
        self.run_task(action)
    def add_source(self):
        folder=QFileDialog.getExistingDirectory(self,'수집할 폴더 선택')
        if folder and QMessageBox.question(self,'폴더 접근 동의',folder+'\n하위 폴더의 파일을 읽고 개인 저장소에 복사합니다.\n설치·임시 파일, .git, node_modules는 제외합니다.\n동의하시겠습니까?')==QMessageBox.StandardButton.Yes:
            try:self.lib.add_source(folder,True)
            except Exception as exc:QMessageBox.warning(self,'등록 실패',str(exc))
    def refresh(self):
        self.items.clear()
        for r in self.lib.search(self.query.text()):
            item=QListWidgetItem(r['title']+' — '+r['state']);item.setData(256,r['id']);self.items.addItem(item)
    def detail(self):
        ids=self.selected()
        if not ids:return
        rid=ids[0]
        r=self.lib.db.execute('SELECT * FROM record WHERE id=?',(rid,)).fetchone()
        s=self.lib.source(rid)
        links=self.lib.db.execute('SELECT p.name,l.reason,l.state FROM para_link l JOIN para_space p ON p.id=l.para_space_id WHERE l.record_id=?',(rid,)).fetchall()
        questions=self.lib.db.execute('SELECT question,state FROM context_question WHERE record_id=?',(rid,)).fetchall()
        error=self.lib.db.execute('SELECT state,error FROM pc_pending WHERE record_id=?',(rid,)).fetchone()
        self.preview.setPlainText(r['body']+'\n\nAI 초안 · 확인 필요\n원래 위치: '+s['path']+'\n근거 커밋: '+s.get('commit','대기')+'\n'+ '\n'.join(' / '.join(x) for x in links)+'\n'+ '\n'.join(' / '.join(x) for x in questions)+'\n처리 상태: '+str(tuple(error)))
    def project(self):
        kind,ok=QInputDialog.getItem(self,'PARA 공간','공간',['Project','Area','Recource','Archive'],0,False)
        if not ok:return
        name,ok=QInputDialog.getText(self,'공간 이름','이름')
        if not ok:return
        criterion,ok=QInputDialog.getText(self,'묶는 기준','목표 또는 이 자료를 함께 묶는 이유')
        if ok:
            try:self.lib.project(name,criterion,kind)
            except ValueError as exc:QMessageBox.warning(self,'입력 확인',str(exc))
    def link(self):
        if not self.selected():return
        spaces=self.lib.db.execute('SELECT * FROM para_space').fetchall()
        if not spaces:return
        labels=[r['kind']+' / '+r['name']+' / '+r['id'][:8] for r in spaces]
        choice,ok=QInputDialog.getItem(self,'PARA 연결','연결할 공간',labels,0,False)
        if ok:
            reason,ok=QInputDialog.getText(self,'연결 이유','이 기록이 필요한 이유')
            if ok:
                for rid in self.selected():self.lib.link(rid,spaces[labels.index(choice)]['id'],reason)
                self.detail()
    def answer(self):
        if not self.selected():return
        q=self.lib.db.execute("SELECT * FROM context_question WHERE record_id=? AND state='open' LIMIT 1",(self.selected()[0],)).fetchone()
        if not q:return
        answer,ok=QInputDialog.getText(self,'맥락 보완',q['question'])
        if ok and answer.strip():
            from .core import uid,now
            self.lib.db.execute('INSERT INTO context_answer(id,question_id,body,answered_at) VALUES (?,?,?,?)',(uid(),q['id'],answer,now()))
            self.lib.db.execute("UPDATE context_question SET state='answered' WHERE id=?",(q['id'],));self.lib.db.commit();self.detail()
    def open_source(self):
        if self.selected():
            path=Path(self.lib.source(self.selected()[0])['path'])
            if path.exists():QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))
            else:QMessageBox.information(self,'원본 위치 변경','원래 위치에 파일이 없습니다. 저장된 커밋의 파일은 보관되어 있습니다.')
    def export(self):
        if not self.selected():return
        path,_=QFileDialog.getSaveFileName(self,'선택한 맥락 저장','OI_context.md','Markdown (*.md)')
        if path:
            try:self.lib.export(self.selected(),self.purpose.currentText()+' / '+self.intent.text(),path)
            except Exception as exc:QMessageBox.warning(self,'내보내기 실패',str(exc))
    def start_model(self):
        if self.server and self.server.poll() is None:return
        exe,_=QFileDialog.getOpenFileName(self,'llama-server.exe 선택','','Executable (*.exe)')
        if not exe:return
        model,_=QFileDialog.getOpenFileName(self,'Gemma GGUF 모델 선택','','GGUF (*.gguf)')
        if not model:return
        try:
            self.server=subprocess.Popen([exe,'-m',model,'--host','127.0.0.1','--port','8080','-c','8192','-ngl','99'],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
            self.statusBar().showMessage('모델을 불러오는 중입니다. 잠시 후 AI 초안 생성을 누르세요.')
        except OSError as exc:QMessageBox.warning(self,'모델 실행 실패',str(exc))
    def closeEvent(self,event):
        if self.worker and self.worker.isRunning():
            QMessageBox.information(self,'처리 중','현재 작업이 끝난 뒤 닫아주세요.');event.ignore();return
        if self.server and self.server.poll() is None:self.server.terminate()
        self.lib.db.close();event.accept()

def main():
    app=QApplication(sys.argv)
    home=QFileDialog.getExistingDirectory(None,'OI Status 개인 데이터 저장 폴더 선택')
    if not home:return
    window=Window(home);window.show();sys.exit(app.exec())

if __name__=='__main__':main()
