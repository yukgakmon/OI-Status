"""Local rich-text previews and a compact Markdown editor."""
from PySide6.QtCore import Qt
from PySide6.QtGui import QFont,QTextCursor,QTextListFormat,QImage
from PySide6.QtWidgets import QWidget,QVBoxLayout,QHBoxLayout,QPushButton,QTextEdit,QTextBrowser,QTabWidget,QDialog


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
        self.edit=QTextEdit()
        self.edit.setAcceptRichText(False)
        self.edit.setMarkdown(source)
        self.edit.setAutoFormatting(QTextEdit.AutoFormattingFlag.AutoBulletList)
        layout.addWidget(self.edit)
        for text,key,callback in [('굵게','Ctrl+B',self.bold),('소제목','Ctrl+Alt+2',self.heading),('목록','Ctrl+Shift+L',self.bullet)]:
            button=QPushButton(text)
            button.setShortcut(key)
            button.setToolTip(key)
            button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            button.clicked.connect(callback)
            bar.addWidget(button)
        bar.addStretch()

    def bold(self):
        self.edit.setFontWeight(QFont.Weight.Normal if self.edit.fontWeight()>=QFont.Weight.Bold else QFont.Weight.Bold)
        self.edit.setFocus()

    def heading(self):
        cursor=self.edit.textCursor()
        block=cursor.blockFormat()
        level=0 if block.headingLevel()==2 else 2
        block.setHeadingLevel(level)
        cursor.setBlockFormat(block)
        cursor.select(QTextCursor.SelectionType.BlockUnderCursor)
        fmt=cursor.charFormat()
        fmt.setFontPointSize(16 if level else 10)
        fmt.setFontWeight(QFont.Weight.Bold if level else QFont.Weight.Normal)
        cursor.mergeCharFormat(fmt)
        self.edit.setFocus()

    def bullet(self):
        self.edit.textCursor().createList(QTextListFormat.Style.ListDisc)
        self.edit.setFocus()
