# SPDX-License-Identifier: GPL-3.0-only
"""Preview AI evidence levels for a captured inventory without changing files.

Example:
  python tools/preview_ai_input_policy.py --zip notebook-results.zip \
      --output .private/ai-input-preview
"""

import argparse
import json
import subprocess
import sys
import tempfile
import time
import zipfile
from collections import Counter
from pathlib import Path, PurePosixPath, PureWindowsPath

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from oi_status_pc.ai_input_policy import plan_inventory, summarize  # noqa: E402


PREFIX = 'experiments/folder_batch_2026-11-21/'


def read_inventory(archive):
    with archive.open(PREFIX + 'data/inventory.jsonl') as source:
        return [json.loads(line) for line in source]


def gitignore_matches(archive, rows):
    """Ask Git to apply all bundled .gitignore files with real Git semantics."""
    snapshots = [info for info in archive.infolist() if info.filename.startswith(
        PREFIX + 'data/gitignore_snapshots/') and info.filename.endswith('/.gitignore')]
    workspace_roots = {row['root_id'] for row in rows if
                       PureWindowsPath(row['root_path']).name.casefold() == 'workspace'}
    if not snapshots or not workspace_roots:
        return {}, len(snapshots)
    if len(workspace_roots) != 1:
        raise ValueError('여러 workspace 루트가 있어 .gitignore 적용 대상을 특정할 수 없습니다.')
    root_id = next(iter(workspace_roots))
    paths = [row['relative_path'].replace('\\', '/') for row in rows
             if row['root_id'] == root_id]
    with tempfile.TemporaryDirectory(prefix='oi_ai_ignore_') as temp:
        root = Path(temp)
        subprocess.run(['git', 'init', '-q', str(root)], check=True,
                       capture_output=True)
        for info in snapshots:
            relative = info.filename[len(PREFIX + 'data/gitignore_snapshots/'):]
            parts = PurePosixPath(relative).parts
            if not parts or '..' in parts or parts[0] == '/':
                raise ValueError('잘못된 .gitignore 스냅샷 경로입니다.')
            target = root.joinpath(*parts)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(archive.read(info))
        command = ['git', '-C', str(root), '-c', 'core.quotepath=false',
                   'check-ignore', '--no-index', '-v', '-z', '--stdin']
        proc = subprocess.run(command, input=b''.join(
            path.encode('utf-8') + b'\0' for path in paths), capture_output=True)
        if proc.returncode not in (0, 1):
            raise RuntimeError(proc.stderr.decode('utf-8', errors='replace'))
        fields = proc.stdout.split(b'\0')
        if fields and not fields[-1]:
            fields.pop()
        if len(fields) % 4:
            raise RuntimeError('git check-ignore 결과를 해석할 수 없습니다.')
        found = {}
        for offset in range(0, len(fields), 4):
            source, line, pattern, path = (
                value.decode('utf-8', errors='replace') for value in fields[offset:offset + 4])
            # In verbose mode Git also reports the negation rule that un-ignores
            # a path. Such a path is not an ignore match for our preview.
            if pattern.startswith('!'):
                continue
            found[(root_id, path)] = {'rule_file': source, 'line': line,
                                      'pattern': pattern}
        return found, len(snapshots)


def render_markdown(summary, roots, ignore_count):
    lines = [
        '# AI 입력 정책 전체 미리보기', '',
        '이 결과는 수집된 목록의 **읽기 전용 정책 계산**이다. AI 호출, 원본 이동,',
        '운영 DB·Git 수정은 수행하지 않았다.', '',
        f"- 수집 파일: {summary['total_files']:,}개",
        f"- 실제 배치 후보: {summary['placement_candidates']:,}개",
        f"- 프로젝트 `.gitignore` 규칙 파일: {ignore_count}개",
        f"- Git 규칙과 일치한 파일: {summary['ignore_matched_files']:,}개",
        f"- 같은 폴더 안의 동일 내용 추가 경로: {summary['same_folder_duplicate_paths']:,}개",
        f"- 실행 시간: {summary['elapsed_seconds']:.2f}초",
        f"- Python CPU 시간: {summary['cpu_seconds']:.2f}초",
        f"- Python 프로세스 최대 작업 집합: {summary['peak_process_bytes']:,}바이트"
        if summary['peak_process_bytes'] is not None else
        '- Python 프로세스 최대 작업 집합: 이 환경에서 측정 불가',
        '', '| AI 입력 수준 | 파일 수 | 원본 바이트 |', '|---|---:|---:|',
    ]
    for action in ('content_on_demand', 'metadata_only', 'summary_only',
                   'local_only', 'needs_review'):
        lines.append(f"| `{action}` | {summary['action_counts'].get(action, 0):,} | "
                     f"{summary['action_bytes'].get(action, 0):,} |")
    lines += ['', '## 분류 근거별 수', '']
    for reason, count in sorted(summary['reason_counts'].items(),
                                key=lambda item: (-item[1], item[0])):
        lines.append(f'- `{reason}`: {count:,}개')
    lines += ['', '## 원래 수집 루트별', '']
    for root_id, name in roots.items():
        count = sum(summary['by_root_id'].get(root_id, {}).values())
        lines.append(f'- {name}: {count:,}개')
    lines += ['', '## 판정 범위', '',
              '- `summary_only`와 `local_only`도 실제 파일 배치 후보로 남는다.',
              '- `.gitignore` 일치는 AI 입력 판단의 근거이며 수집·배치 제외 지시가 아니다.',
              '- `content_on_demand`는 본문을 즉시 전송한다는 뜻이 아니다.',
              '- 확장자와 폴더명으로 정한 후보이므로 `needs_review` 및 예외는 후속 검토가 필요하다.',
              '- 토큰·분류 품질·실제 파일 이동 결과는 이 미리보기로 측정하지 않았다.',
              '- 이 목록은 이미 수집된 파일만 포함한다. 기존 수집 필터로 빠진 파일의 수는 알 수 없다.',
              '- 최대 메모리는 Python 프로세스만 포함하며 Git 자식 프로세스는 제외한다.',
              '- 상대 경로와 규칙 일치 내용은 같은 비공개 폴더의 `decisions.jsonl`을 확인한다.',
              '']
    return '\n'.join(lines)


def main():
    started = time.perf_counter()
    cpu_started = time.process_time()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--zip', required=True, type=Path,
                        help='노트북 폴더 단위 실험 전달 ZIP')
    parser.add_argument('--output', type=Path,
                        default=Path('.private/ai-input-preview'))
    args = parser.parse_args()
    with zipfile.ZipFile(args.zip) as archive:
        rows = read_inventory(archive)
        matches, ignore_count = gitignore_matches(archive, rows)
    decisions = plan_inventory(rows, matches)
    summary = summarize(decisions)
    summary['elapsed_seconds'] = time.perf_counter() - started
    summary['cpu_seconds'] = time.process_time() - cpu_started
    summary['peak_process_bytes'] = peak_process_bytes()
    roots = {row['root_id']: PureWindowsPath(row['root_path']).name for row in rows}
    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=True)
    with (output / 'decisions.jsonl').open('w', encoding='utf-8') as stream:
        for decision in decisions:
            stream.write(json.dumps(decision, ensure_ascii=False) + '\n')
    (output / 'summary.json').write_text(json.dumps({
        **summary, 'root_names': roots, 'gitignore_snapshots': ignore_count,
        'ai_calls': 0, 'operating_data_modified': False,
    }, ensure_ascii=False, indent=2), encoding='utf-8')
    (output / 'summary.md').write_text(
        render_markdown(summary, roots, ignore_count), encoding='utf-8')
    print(f"정책 미리보기 완료: {summary['total_files']:,}개, "
          f"배치 후보 {summary['placement_candidates']:,}개, AI 호출 0회")
    print(output / 'summary.md')


def peak_process_bytes():
    if sys.platform != 'win32':
        try:
            import resource
            return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * 1024
        except ImportError:
            return None
    import ctypes
    from ctypes import wintypes

    class MemoryCounters(ctypes.Structure):
        _fields_ = [('cb', wintypes.DWORD),
                    ('PageFaultCount', wintypes.DWORD),
                    ('PeakWorkingSetSize', ctypes.c_size_t),
                    ('WorkingSetSize', ctypes.c_size_t),
                    ('QuotaPeakPagedPoolUsage', ctypes.c_size_t),
                    ('QuotaPagedPoolUsage', ctypes.c_size_t),
                    ('QuotaPeakNonPagedPoolUsage', ctypes.c_size_t),
                    ('QuotaNonPagedPoolUsage', ctypes.c_size_t),
                    ('PagefileUsage', ctypes.c_size_t),
                    ('PeakPagefileUsage', ctypes.c_size_t)]

    counters = MemoryCounters()
    counters.cb = ctypes.sizeof(counters)
    kernel32 = ctypes.WinDLL('kernel32', use_last_error=True)
    psapi = ctypes.WinDLL('psapi', use_last_error=True)
    kernel32.GetCurrentProcess.restype = wintypes.HANDLE
    psapi.GetProcessMemoryInfo.argtypes = [wintypes.HANDLE,
                                           ctypes.POINTER(MemoryCounters),
                                           wintypes.DWORD]
    psapi.GetProcessMemoryInfo.restype = wintypes.BOOL
    handle = kernel32.GetCurrentProcess()
    if psapi.GetProcessMemoryInfo(handle, ctypes.byref(counters), counters.cb):
        return counters.PeakWorkingSetSize
    return None


if __name__ == '__main__':
    main()
