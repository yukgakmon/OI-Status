# SPDX-License-Identifier: GPL-3.0-only
"""Review first-sort structure in bulk before publishing proposals."""
import sqlite3
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QDialog,QVBoxLayout,QHBoxLayout,QLabel,QTreeWidget,QTreeWidgetItem,QPushButton,
    QInputDialog,QMessageBox,QListWidget,QListWidgetItem,QAbstractItemView,QCheckBox,QLineEdit)
from .first_sort_hierarchy import review_plan,edit_plan,publish,discard

class FirstSortReview(QDialog):
    def __init__(self,library,run_id,parent=None):
        super().__init__(parent);self.lib=library;self.run_id=run_id;self.published=False
        self.setWindowTitle('첫 자료 정리 · 상위 목표와 하위 작업 검토');self.resize(980,670)
        layout=QVBoxLayout(self)
        note=QLabel('전체 프로젝트 구조를 먼저 확인하세요. 아직 원본 파일을 옮기거나 기존 연결을 변경하지 않았습니다.')
        note.setWordWrap(True);layout.addWidget(note)
        self.summary=QLabel();layout.addWidget(self.summary)
        self.tree=QTreeWidget();self.tree.setHeaderLabels(['목표·작업·Resource','자료 수','판단 근거']);self.tree.setAlternatingRowColors(True);layout.addWidget(self.tree,1)
        self.tree.currentItemChanged.connect(self.describe)
        self.details=QLabel('선택한 묶음의 자료 몇 개를 확인할 수 있어요.');self.details.setWordWrap(True);layout.addWidget(self.details)
        actions=QHBoxLayout()
        for label,action in [('이름 수정',self.rename),('상위 후보 합치기',self.merge),('하위 작업으로 옮기기',self.reparent),('선택 자료 분리',self.split),('선택 묶음 보류',self.hold)]:
            b=QPushButton(label);b.clicked.connect(action);actions.addWidget(b)
        layout.addLayout(actions)
        self.replace=QCheckBox('이전에 AI가 제안한 미확정 연결만 새 결과로 교체 (확정 연결 유지)')
        mode=self.lib.db.execute('SELECT mode FROM pc_first_sort_run WHERE id=?',(run_id,)).fetchone()[0]
        self.replace.setChecked(mode=='resort');layout.addWidget(self.replace)
        row=QHBoxLayout();approve=QPushButton('이 구조로 연결 제안 반영');approve.clicked.connect(self.approve);row.addWidget(approve)
        later=QPushButton('나중에 계속');later.clicked.connect(self.reject);row.addWidget(later)
        cancel=QPushButton('이번 제안 폐기');cancel.clicked.connect(self.cancel_plan);row.addWidget(cancel);layout.addLayout(row)
        self.reload()

    def item(self,parent,label,count,reason,key):
        item=QTreeWidgetItem(parent);item.setText(0,label);item.setText(1,str(count));item.setText(2,reason);item.setData(0,Qt.ItemDataRole.UserRole,key)
        return item

    def reload(self):
        self.plan=review_plan(self.lib.db,self.run_id);self.tree.clear()
        groups=self.plan['groups'];parents={}
        self.summary.setText(f"상위 목표 {len(self.plan['parents'])}개 · 묶음 {len(groups)}개 · Resource 초안 {len(self.plan['resources'])}개 · 확인 대기 {len(self.plan['held'])}개")
        for p in self.plan['parents']:
            count=sum(len(g['records']) for g in groups if g['parent_id']==p['id'])
            parents[p['id']]=self.item(self.tree,p['name']+(' · 기존' if p['existing_id'] else ''),count,p['goal'],('parent',p['id']))
        for g in groups:
            parent=parents.get(g['parent_id'],self.tree)
            self.item(parent,('소프로젝트 · '+g['name'] if g['child'] else '직접 자료' if g['parent_id'] else g['kind']+' · '+g['name']),len(g['records']),g['reason']+(' · 원본 수정일 '+g['latest_modified'] if g.get('latest_modified') else '')+' · '+g.get('status_hint','활동 여부 확인 필요'),('group',g['id']))
        if self.plan['resources']:
            parent=self.item(self.tree,'개인 위키 초안',len(self.plan['resources']),'재사용할 자료·지식 선별',('resources',None))
            for n,p in enumerate(self.plan['resources']):
                self.item(parent,p['topic']+' · '+p['entry_key'],1,p['body']+(' · 상위 주제: '+', '.join(p.get('parent_topics',[])) if p.get('parent_topics') else ''),('resource',n))
        self.item(self.tree,'연결 확인 대기',len(self.plan['held']),'확실하지 않은 파일은 자동 배정하지 않음',('held',None))
        self.tree.expandAll()
        self.tree.setColumnWidth(0,300);self.tree.setColumnWidth(1,75)
        self.details.setText('묶음을 선택하면 자료 예시를 확인할 수 있습니다.')

    def selected(self):
        item=self.tree.currentItem()
        return item.data(0,Qt.ItemDataRole.UserRole) if item else (None,None)

    def group(self,gid):
        return next(g for g in self.plan['groups'] if g['id']==gid)

    def titles(self,ids,limit=None,query=''):
        result=[]
        for start in range(0,len(ids),400):
            chunk=ids[start:start+400]
            if not chunk:break
            marks=','.join('?' for _ in chunk)
            sql=f"SELECT id,title FROM record WHERE id IN ({marks}) AND title LIKE ? ORDER BY title"
            result.extend((r['id'],r['title']) for r in self.lib.db.execute(sql,(*chunk,'%'+query+'%')))
            if limit is not None and len(result)>=limit:break
        return result[:limit]

    def describe(self,item,_previous=None):
        if not item:return
        kind,key=self.selected()
        ids=self.group(key)['records'] if kind=='group' else self.plan['held'] if kind=='held' else []
        self.details.setText('자료 예시: '+' · '.join(t for _,t in self.titles(ids,5)) if ids else item.text(2))

    def change(self,action,**args):
        try:edit_plan(self.lib.db,self.run_id,action,**args);self.reload()
        except (ValueError,KeyError) as e:QMessageBox.warning(self,'구조 검토',str(e))

    def rename(self):
        kind,key=self.selected()
        if kind not in ('parent','group'):return
        name,ok=QInputDialog.getText(self,'이름 수정','새 이름')
        if ok:self.change('rename_parent' if kind=='parent' else 'rename',**({'parent_id':key} if kind=='parent' else {'group_id':key}),name=name)

    def choose_parent(self,exclude=None):
        parents=[p for p in self.plan['parents'] if p['id']!=exclude]
        if not parents:return None
        choices=[f"{i+1}. {p['name']}" for i,p in enumerate(parents)]
        choice,ok=QInputDialog.getItem(self,'상위 목표 선택','연결할 목표',choices,0,False)
        return parents[choices.index(choice)]['id'] if ok else None

    def merge(self):
        kind,key=self.selected()
        if kind!='parent':return
        target=self.choose_parent(key)
        if target:self.change('merge',source=key,target=target)

    def reparent(self):
        kind,key=self.selected()
        if kind!='group':return
        target=self.choose_parent(self.group(key)['parent_id'])
        if target:self.change('reparent',group_id=key,parent_id=target)

    def split(self):
        kind,key=self.selected()
        if kind!='group':return
        group=self.group(key)
        dialog=QDialog(self);dialog.setWindowTitle('분리할 자료 선택');dialog.resize(540,520);box=QVBoxLayout(dialog)
        search=QLineEdit();search.setPlaceholderText('파일 이름 검색 · 처음 200개만 표시');box.addWidget(search)
        items=QListWidget();items.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection);box.addWidget(items)
        def populate():
            items.clear()
            for rid,title in self.titles(group['records'],200,search.text().strip()):
                item=QListWidgetItem(title);item.setData(Qt.ItemDataRole.UserRole,rid);items.addItem(item)
        search.textChanged.connect(populate);populate()
        button=QPushButton('선택 자료를 별도 Project로');button.clicked.connect(dialog.accept);box.addWidget(button)
        if dialog.exec()!=QDialog.DialogCode.Accepted or not items.selectedItems():return
        name,ok=QInputDialog.getText(self,'새 Project','이름')
        if not ok:return
        goal,ok=QInputDialog.getText(self,'새 Project','다른 목표 또는 결과물')
        if ok:self.change('split',group_id=key,record_ids=[i.data(Qt.ItemDataRole.UserRole) for i in items.selectedItems()],name=name,goal=goal)

    def hold(self):
        kind,key=self.selected()
        if kind=='group':self.change('hold',group_id=key)
        elif kind=='resource':self.change('hold_resource',index=key)

    def approve(self):
        try:
            result=publish(self.lib,self.run_id,self.replace.isChecked());self.published=True
            QMessageBox.information(self,'구조 반영',f"{result['linked']}개 연결 · {result['held']}개 확인 대기 · 변경된 원본 {result['stale']}개 보류. 상위 Resource 관계 보류 {result['resource_edges_held']}개. 실제 파일은 아직 이동하지 않았습니다.")
            self.accept()
        except (OSError,ValueError,sqlite3.Error) as e:QMessageBox.warning(self,'구조 반영',str(e))

    def cancel_plan(self):
        if QMessageBox.question(self,'이번 제안 폐기','검토 중인 제안만 폐기합니다. 기존 연결과 원본은 보존됩니다.')==QMessageBox.StandardButton.Yes:
            discard(self.lib.db,self.run_id);self.reject()
