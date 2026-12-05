# SPDX-License-Identifier: GPL-3.0-only
"""Small user-initiated actions for manual project work."""
import json
import re
import subprocess
import sys
from pathlib import Path
from urllib.parse import urlsplit
from .core import now, uid
from .managed_workspace import safe_part, digest

ROLES = ('작업', '참고자료', '공유·제출')
REFERENCE_FOLDERS = {'참고자료', '강의자료', '학습자료', '기술자료', '소재', '조사', '레퍼런스'}


def role_folder(pm, pid, role):
    if role not in ROLES: raise ValueError('자료의 용도를 확인하세요.')
    root = pm.project_folder(pid)
    target = root / role
    if target.is_symlink(): raise ValueError('연결된 폴더는 사용하지 않습니다.')
    if not target.exists(): pm.create_folder(pid, root, role)
    return pm._inside(pid, target, directory=True)


def template_role(name):
    if name in REFERENCE_FOLDERS: return '참고자료'
    if name in ('제출물','공유자료','공유용','제출용'): return '공유·제출'
    return '작업'


def document_request(text):
    text = text.strip()
    formats = {'.xlsx': r'엑셀|excel|xlsx|스프레드시트', '.docx': r'워드|word|docx',
               '.pptx': r'파워포인트|powerpoint|pptx?|슬라이드', '.md': r'마크다운|markdown|\.md\b|메모',
               '.txt': r'텍스트|txt'}
    types = [ext for ext, pattern in formats.items() if re.search(pattern,text,re.I)]
    if len(types)!=1: raise ValueError('만들 파일 형식을 한 가지 알려주세요. 예: 엑셀 파일 생성해줘')
    ext=types[0]
    quoted=re.search(r'[“"「]([^”"」]+)[”"」]',text)
    explicit=re.search(r'([^\\/:*?"<>|]+)'+re.escape(ext)+r'\b',text,re.I)
    if quoted: name=quoted.group(1)
    elif explicit: name=explicit.group(1).strip().split()[-1]+ext
    else:
        name=re.sub(formats[ext],'',text,flags=re.I)
        name=re.sub(r'(파일|문서|생성해\s*줘|만들어\s*줘|생성해\s*주세요|만들어\s*주세요|하나|작성할|작성용|정리할|정리용|생성|만들기|좀|으로|을|를)\s*',' ',name).strip()
    return (safe_part(name) if name else {'.xlsx':'새 표','.docx':'새 문서','.pptx':'새 발표자료','.md':'새 메모','.txt':'새 텍스트'}[ext],ext)


def create_requested(pm,pid,request):
    name,ext=document_request(request)
    folder=role_folder(pm,pid,'작업')
    if name.casefold().endswith(ext): name=name[:-len(ext)]
    # Never overwrite a previous work product.
    for i in range(1,1001):
        candidate=name if i==1 else f'{name} ({i})'
        try:return pm.create_document(pid,folder,candidate,ext)
        except FileExistsError:continue
    raise FileExistsError('새 파일 이름을 정해주세요.')


def initial_document(pm,pid,template,name,intent):
    if template=='free': return None
    folder=role_folder(pm,pid,'작업')
    labels={'study':('학습 노트','.md'),'assignment':('과제 초안','.docx'),
            'development':('작업 계획','.md'),'creative':('기획 초안','.md'),'research':('조사 계획','.md')}
    label,ext=labels[template]
    if template=='assignment' and '발표' in (name+' '+intent):label,ext='발표 초안','.pptx'
    if (folder/(label+ext)).exists(): return None
    return pm.create_document(pid,folder,label,ext)


def reference_directory(pm,pid,category=None):
    base=role_folder(pm,pid,'참고자료')
    if not category or category=='참고자료':return base
    if category not in REFERENCE_FOLDERS|{'웹 스크랩','문서','이미지','영상','기타'}: raise ValueError('지원하지 않는 분류입니다.')
    target=base/category
    if target.is_symlink():raise ValueError('연결된 폴더는 사용하지 않습니다.')
    if not target.exists():pm.create_folder(pid,base,category)
    return pm._inside(pid,target,directory=True)


def reference_category(name,template='free'):
    lower=name.casefold()
    if any(x in lower for x in ('강의','lecture','기출','학습','교재')):return '강의자료' if template=='study' else '학습자료'
    if any(x in lower for x in ('시장','설문','인터뷰','조사','research')):return '조사'
    if Path(lower).suffix in ('.png','.jpg','.jpeg','.webp','.gif','.svg'):return '이미지'
    if Path(lower).suffix in ('.mp4','.mov','.mkv','.webm'):return '영상'
    if template=='development':return '기술자료'
    if template=='creative':return '소재'
    return '문서' if Path(lower).suffix in ('.pdf','.docx','.pptx','.txt','.xlsx','.md') else '기타'


def import_reference(pm,pid,source, category=None):
    raw=Path(source)
    if raw.is_symlink() or not raw.is_file():raise ValueError('일반 파일만 추가할 수 있습니다.')
    src=raw.resolve()
    if src.is_relative_to(pm.lib.home.resolve()):raise PermissionError('Library 내부 파일은 직접 가져오지 않습니다.')
    row=pm.db.execute('SELECT template FROM pc_project_profile WHERE project_id=?',(pid,)).fetchone()
    folder=reference_directory(pm,pid,category or reference_category(src.name,row[0] if row else 'free'))
    sha=digest(src)
    reference_root=role_folder(pm,pid,'참고자료')
    for imported in pm.db.execute('SELECT target_path FROM pc_project_import WHERE project_id=? AND sha256=?',(pid,sha)):
        existing=Path(imported[0])
        if not existing.is_symlink() and existing.is_file() and existing.resolve().is_relative_to(reference_root) and digest(existing)==sha:return existing
    for existing in folder.iterdir():
        if existing.is_file() and not existing.is_symlink() and existing.stat().st_size==src.stat().st_size and digest(existing)==sha:return existing
    target=folder/src.name
    for i in range(2,1002):
        if not (target.exists() or target.is_symlink()):break
        target=folder/f'{src.stem} ({i}){src.suffix}'
    else:raise FileExistsError('참고자료 파일 이름 충돌')
    transfer=uid()
    pm.managed._copy_verified(src,target,sha,transfer)
    with pm.db:
        pm.db.execute('INSERT INTO pc_project_import VALUES (?,?,?,?,?,?,?,?)',(transfer,pid,str(src),str(target),'copy',sha,'copied',now()))
        snapshot=pm.db.execute('SELECT record_id FROM pc_snapshot WHERE path=?',(str(src),)).fetchone()
        if snapshot:pm.db.execute('INSERT OR REPLACE INTO pc_setting VALUES (?,?)',('origin:'+str(target),snapshot[0]))
    return target


def validate_url(value):
    value=value.strip()
    if not value or any(c.isspace() for c in value):raise ValueError('웹 주소를 확인하세요.')
    if '://' not in value:value='https://'+value
    url=urlsplit(value)
    if url.scheme not in ('http','https') or not url.hostname or '.' not in url.hostname or url.username or url.password:
        raise ValueError('HTTP/HTTPS 웹페이지 주소만 저장합니다.')
    return value


def save_scrap(pm,pid,url,title=''):
    url=validate_url(url)
    folder=reference_directory(pm,pid,'웹 스크랩')
    title=' '.join(title.split()) or urlsplit(url).hostname
    for path in folder.glob('*.md'):
        if not path.is_symlink() and 'URL: '+url in path.read_text(encoding='utf-8',errors='replace').splitlines():return path
    stem=safe_part(title)
    for i in range(1,1001):
        path=folder/(stem+('' if i==1 else f' ({i})')+'.md')
        try:
            with path.open('x',encoding='utf-8') as f:f.write(f'# {title}\n\nURL: {url}\n스크랩 시각: {now()}\n')
            return path
        except FileExistsError:continue
    raise FileExistsError('스크랩 이름 충돌')


def foreground_handle():
    if sys.platform!='win32':return None
    import ctypes
    user=ctypes.windll.user32
    user.GetForegroundWindow.restype=ctypes.c_void_p
    return user.GetForegroundWindow()

def foreground_window():
    if sys.platform!='win32':return None
    import ctypes
    user=ctypes.windll.user32
    hwnd=foreground_handle()
    if not hwnd:return None
    name=ctypes.create_unicode_buffer(256)
    user.GetClassNameW(ctypes.c_void_p(hwnd),name,len(name))
    if name.value not in ('Chrome_WidgetWin_1','MozillaWindowClass'):return None
    return int(hwnd)


def read_browser_page(hwnd):
    """Only on explicit click. UIA reads the address bar without clipboard mutation."""
    if sys.platform!='win32' or not hwnd:return None
    # Browser class alone is insufficient (Electron uses Chromium too); verify process.
    script=r"""
$ErrorActionPreference='Stop'
Add-Type -AssemblyName UIAutomationClient,UIAutomationTypes
$el=[System.Windows.Automation.AutomationElement]::FromHandle([IntPtr]HANDLE)
$p=Get-Process -Id $el.Current.ProcessId -ErrorAction Stop
if ($p.ProcessName -notin @('chrome','msedge','firefox','brave','vivaldi','opera')) { exit 2 }
$condition=[System.Windows.Automation.PropertyCondition]::new([System.Windows.Automation.AutomationElement]::ControlTypeProperty,[System.Windows.Automation.ControlType]::Edit)
$edits=$el.FindAll([System.Windows.Automation.TreeScope]::Descendants,$condition)
foreach($edit in $edits){
 $n=$edit.Current.Name; $id=$edit.Current.AutomationId
 if($n -match 'address|주소|search or enter|검색 또는|주소 및 검색' -or $id -match 'urlbar|address'){
  $v=$null
  if($edit.TryGetCurrentPattern([System.Windows.Automation.ValuePattern]::Pattern,[ref]$v)){
   $url=$v.Current.Value
   if($url){ [Console]::OutputEncoding=[Text.Encoding]::UTF8; @{url=$url;title=$el.Current.Name}|ConvertTo-Json -Compress; break }
  }
 }
}
""".replace('HANDLE',str(int(hwnd)))
    try:
        result=subprocess.run(['powershell.exe','-NoProfile','-NonInteractive','-Command',script],capture_output=True,timeout=5,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
        if result.returncode:return None
        data=json.loads(result.stdout.decode('utf-8-sig'))
        return validate_url(data['url']),data.get('title','')
    except (OSError,ValueError,KeyError,subprocess.TimeoutExpired):return None


def ai_reference_categories(project, names, template):
    import os
    import tempfile
    from .codex_cli import resolve_codex
    choices=sorted(REFERENCE_FOLDERS|{'문서','이미지','영상','기타'})
    cli=resolve_codex()
    if not cli:return None
    schema={'type':'object','required':['categories'],'additionalProperties':False,'properties':{'categories':{'type':'array','items':{'type':'string','enum':choices}}}}
    payload={'project':project,'template':template,'filenames':names,'categories':choices}
    prompt='프로젝트에서 각 참고 파일 이름만 보고 참고자료 하위 폴더 분류를 제안하세요. 이름이 불명확하면 기타. 반드시 입력 순서와 동일한 개수의 categories를 반환하세요. 실제 파일을 읽지 마세요.\n'+json.dumps(payload,ensure_ascii=False)
    try:
        with tempfile.TemporaryDirectory(prefix='oi-ref-plan-') as tmp:
            root=Path(tmp); (root/'schema.json').write_text(json.dumps(schema,ensure_ascii=False),encoding='utf-8')
            cmd=[cli.executable,'exec','--ignore-user-config','--ephemeral','--skip-git-repo-check','--sandbox','read-only','-C',tmp,'-m',os.environ.get('OI_CODEX_MODEL','gpt-5.6-sol'),'--output-schema',str(root/'schema.json'),'-o',str(root/'answer.json'),'-']
            res=subprocess.run(cmd,input=prompt.encode('utf-8'),capture_output=True,env=cli.env,cwd=tmp,timeout=60,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
            if res.returncode:return None
            categories=json.loads((root/'answer.json').read_text(encoding='utf-8'))['categories']
            if isinstance(categories,list) and len(categories)==len(names) and all(x in choices for x in categories):return categories
    except (OSError,ValueError,KeyError,TypeError,subprocess.TimeoutExpired):pass
    return None
