# SPDX-License-Identifier: GPL-3.0-only
"""Local rich-text previews and a compact Markdown editor."""
from PySide6.QtCore import Qt
from PySide6.QtGui import QTextCursor,QImage,QShortcut,QKeySequence
from PySide6.QtWidgets import QLabel,QWidget,QVBoxLayout,QHBoxLayout,QPushButton,QTextEdit,QTextBrowser,QTabWidget,QDialog


class LocalBrowser(QTextBrowser):
    def loadResource(self,kind,url):
        return QImage()


class DocumentView(QTabWidget):
    def __init__(self,source,html=False):
        super().__init__()
        view=LocalBrowser()
        view.setOpenLinks(False)
        view.setOpenExternalLinks(False)
        if html:view.setHtml(source)
        else:view.setMarkdown(source)
        raw=QTextEdit()
        raw.setReadOnly(True)
        raw.setPlainText(source)
        self.addTab(view,'서식 보기')
        self.addTab(raw,'원문 보기')


def read_document(parent,title,source,html=False):
    dialog=QDialog(parent)
    dialog.setWindowTitle(title)
    dialog.resize(860,600)
    QVBoxLayout(dialog).addWidget(DocumentView(source,html))
    dialog.exec()


class MarkdownEditor(QWidget):
    def __init__(self,source):
        super().__init__()
        layout=QVBoxLayout(self)
        bar=QHBoxLayout()
        layout.addLayout(bar)
        panes=QHBoxLayout()
        layout.addLayout(panes,1)
        self.edit=QTextEdit()
        self.edit.setAcceptRichText(False)
        self.edit.setPlaceholderText('마크다운 입력')
        self.edit.setAccessibleName('마크다운 원문')
        self.preview=LocalBrowser()
        self.preview.setAccessibleName('실시간 미리보기')
        self.preview.setOpenLinks(False)
        self._syncing_scroll=False
        panes.addWidget(self.edit,1)
        panes.addWidget(self.preview,1)
        self.edit.textChanged.connect(self.update_preview)
        self.edit.verticalScrollBar().valueChanged.connect(
            lambda value:self.sync_scroll(self.edit,self.preview,value))
        self.preview.verticalScrollBar().valueChanged.connect(
            lambda value:self.sync_scroll(self.preview,self.edit,value))
        self.edit.setPlainText(source)
        for text,key,callback in [('굵게','Ctrl+B',self.bold),('소제목','Ctrl+Alt+2',lambda:self.prefix('## ')),('목록','Ctrl+Shift+L',lambda:self.prefix('- '))]:
            button=QPushButton(text)
            shortcut=QShortcut(QKeySequence(key),self)
            shortcut.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
            shortcut.activated.connect(callback)
            button.setToolTip(key)
            button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            button.clicked.connect(callback)
            bar.addWidget(button)
        bar.addStretch()
        bar.addWidget(QLabel('실시간 미리보기'))

    def update_preview(self):
        self._syncing_scroll=True
        try:
            self.preview.setMarkdown(self.edit.toPlainText())
        finally:
            self._syncing_scroll=False
        self.sync_scroll(self.edit,self.preview,self.edit.verticalScrollBar().value())

    def sync_scroll(self,source,target,value):
        if self._syncing_scroll:return
        from_bar=source.verticalScrollBar()
        to_bar=target.verticalScrollBar()
        span=from_bar.maximum()-from_bar.minimum()
        fraction=(value-from_bar.minimum())/span if span>0 else 0
        next_value=to_bar.minimum()+round(fraction*(to_bar.maximum()-to_bar.minimum()))
        if to_bar.value()==next_value:return
        self._syncing_scroll=True
        try:to_bar.setValue(next_value)
        finally:self._syncing_scroll=False

    def bold(self):
        c=self.edit.textCursor()
        selected=c.selectedText().replace('\u2029','\n')
        c.insertText('**'+selected+'**')
        if not selected:c.movePosition(QTextCursor.MoveOperation.Left,n=2)
        self.edit.setTextCursor(c)
        self.edit.setFocus()

    def prefix(self,marker):
        c=self.edit.textCursor()
        c.movePosition(QTextCursor.MoveOperation.StartOfBlock)
        if c.block().text().startswith(marker):
            c.movePosition(QTextCursor.MoveOperation.Right,QTextCursor.MoveMode.KeepAnchor,len(marker))
            c.removeSelectedText()
        else:c.insertText(marker)
        self.edit.setTextCursor(c)
        self.edit.setFocus()
