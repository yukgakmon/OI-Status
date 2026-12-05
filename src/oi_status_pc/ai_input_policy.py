# SPDX-License-Identifier: GPL-3.0-only
"""Read-only AI input planning, independent of capture and physical placement.

The policy describes *how much evidence to send to AI*. Every captured file
remains a placement candidate regardless of its AI input action.
"""

from collections import Counter, defaultdict
from pathlib import PurePosixPath


ACTIONS = ('content_on_demand', 'metadata_only', 'summary_only',
           'local_only', 'needs_review')
SECRET_NAMES = {'.env', 'id_rsa', 'id_ed25519', 'credentials.json',
                'service-account.json', 'service_account.json'}
SECRET_SUFFIXES = {'.pem', '.key', '.p12', '.pfx', '.jks', '.keystore'}
MEDIA_SUFFIXES = {'.wav', '.mp3', '.m4a', '.flac', '.ogg', '.mp4', '.mov',
                  '.avi', '.mkv', '.webm'}
CONTAINER_SUFFIXES = {'.zip', '.7z', '.rar', '.tar', '.gz', '.db', '.sqlite',
                      '.sqlite3'}
READABLE_SUFFIXES = {'.txt', '.md', '.py', '.js', '.ts', '.tsx', '.jsx', '.java',
                     '.kt', '.dart', '.cs', '.c', '.cpp', '.h', '.hpp', '.html',
                     '.css', '.json', '.xml', '.yaml', '.yml', '.toml', '.ini',
                     '.csv', '.sql', '.sh', '.ps1', '.gitignore', '.gitattributes',
                     '.pdf', '.hwp', '.hwpx', '.docx', '.pptx', '.xlsx', '.png',
                     '.jpg', '.jpeg', '.webp', '.svg', '.ppt', '.sln',
                     '.vcxproj', '.filters', '.asset', '.config', '.plist',
                     '.aspx', '.iml'}
GENERATED_DIRS = {'.vs', '.dart_tool', '.gradle', 'node_modules', '__pycache__',
                  '.venv', 'venv'}
UNITY_GENERATED_DIRS = {'temp', 'obj', 'logs', 'usersettings'}
VS_GENERATED_SUFFIXES = {'.tlog', '.obj', '.ilk', '.idb', '.recipe',
                         '.lastbuildstate', '.ipch', '.vsidx', '.rsp'}
UNSUPPORTED_DOCUMENTS = {'.hwp', '.hwpx', '.docx', '.pptx', '.xlsx', '.ppt'}


def _parts(row):
    return tuple(part.casefold() for part in
                 PurePosixPath(row['relative_path'].replace('\\', '/')).parts)


def _prefixes(parts):
    return [tuple(parts[:index]) for index in range(len(parts))]


def build_context(rows):
    """Identify Unity and Visual Studio project roots from the inventory."""
    unity_roots = set()
    visual_studio_roots = set()
    for row in rows:
        parts = _parts(row)
        if parts[-2:] == ('projectsettings', 'projectversion.txt'):
            unity_roots.add((row['root_id'], parts[:-2]))
        elif parts[-1].endswith(('.sln', '.vcxproj')):
            visual_studio_roots.add((row['root_id'], parts[:-1]))
    return {'unity_roots': unity_roots, 'visual_studio_roots': visual_studio_roots}


def classify(row, context, ignored=None):
    """Return a conservative AI action without changing placement eligibility."""
    parts = _parts(row)
    name = parts[-1]
    suffix = PurePosixPath(name).suffix.casefold()
    parents = parts[:-1]
    root = row['root_id']
    unity_prefix = any((root, prefix) in context['unity_roots']
                       for prefix in _prefixes(parts))
    visual_studio_prefix = any((root, prefix) in context['visual_studio_roots']
                               for prefix in _prefixes(parts))
    action, reason = 'needs_review', 'unknown_file_type'

    if (name in SECRET_NAMES or (name.startswith('.env.') and
                                 name != '.env.example') or
            suffix in SECRET_SUFFIXES):
        action, reason = 'local_only', 'secret_or_credential_candidate'
    elif (name=='config.toml' and '.codex' in parents) or ('oi-status-project' in parents and '.agents' in parents):
        action, reason = 'local_only', 'project_agent_configuration'
    elif '공유·제출' in parents and any(part.startswith('공유본 v') or part=='현재 공유본' for part in parents):
        action, reason = 'local_only', 'generated_share_copy'
    elif suffix == '.user' or name.endswith('.filelistabsolute.txt') or ('.idea' in parents and name in {
            'workspace.xml', 'tasks.xml', 'shelf.xml', 'usage.statistics.xml'}):
        action, reason = 'local_only', 'personal_ide_state_candidate'
    elif (unity_prefix and any(part in {'library', *UNITY_GENERATED_DIRS}
                               for part in parents)) or any(
            part in GENERATED_DIRS for part in parents):
        action, reason = 'summary_only', 'generated_or_ide_folder'
    elif suffix in VS_GENERATED_SUFFIXES and visual_studio_prefix and any(
            part in {'debug', 'release', 'x64', 'x86'} or part.endswith('.tlog')
            for part in parents):
        action, reason = 'summary_only', 'visual_studio_generated_file'
    elif suffix in VS_GENERATED_SUFFIXES and any(
            parts[depth] == 'build' and (root, parts[:depth]) in context['visual_studio_roots']
            for depth in range(len(parents))):
        action, reason = 'summary_only', 'visual_studio_generated_file'
    elif '.idea' in parents:
        action, reason = 'metadata_only', 'ide_configuration_review'
    elif unity_prefix and 'assets' in parents and suffix == '.meta':
        action, reason = 'metadata_only', 'unity_asset_meta_keep_with_asset'
    elif 'dist' in parents:
        action, reason = 'needs_review', 'distribution_output_may_be_deliverable'
    elif suffix in MEDIA_SUFFIXES or suffix in CONTAINER_SUFFIXES:
        action, reason = 'metadata_only', 'media_or_container_inspect_locally_first'
    elif suffix in UNSUPPORTED_DOCUMENTS:
        action, reason = 'needs_review', 'document_content_reader_missing'
    elif suffix in READABLE_SUFFIXES or name in {'.gitignore', '.gitattributes'}:
        action, reason = 'content_on_demand', 'read_if_project_evidence_needed'

    result = {
        'record_id': row['record_id'],
        'root_id': root,
        'relative_path': row['relative_path'],
        'size_bytes': row['size_bytes'],
        'ai_input_action': action,
        'reason': reason,
        'placement_candidate': True,
        'gitignore_match': ignored,
        'representative_record_id': None,
    }
    return result


class CapturedInputPolicy:
    """Apply the preview rules to captured paths, including historical versions."""

    def __init__(self, db):
        self.enabled_roots = {row[0] for row in db.execute(
            'SELECT id FROM source_root WHERE enabled=1')}
        snapshots = [self._row(row['repo_path'], row['record_id']) for row in db.execute(
            'SELECT s.repo_path,s.record_id FROM pc_snapshot s '
            'JOIN source_root r ON r.id=s.root_id WHERE r.enabled=1')]
        self.context = build_context(snapshots)
        self.summaries = defaultdict(Counter)
        for row in snapshots:
            decision = classify(row, self.context)
            if decision['ai_input_action'] != 'summary_only':
                continue
            parts = PurePosixPath(row['relative_path']).parts
            for depth, part in enumerate(parts[:-1]):
                if part.casefold() in GENERATED_DIRS | UNITY_GENERATED_DIRS | {'library', 'build'}:
                    break
            else:
                depth = len(parts) - 2
            folder = PurePosixPath(*parts[:depth + 1]).as_posix()
            self.summaries[self.scope(row)][folder] += 1

    @staticmethod
    def _row(repo_path, record_id):
        root_id, relative_path = repo_path.split('/', 1)
        return dict(root_id=root_id, relative_path=relative_path,
                    record_id=record_id, size_bytes=0)

    def scope(self, row):
        parts = _parts(row)
        roots = self.context['unity_roots'] | self.context['visual_studio_roots']
        for prefix in reversed(_prefixes(parts)):
            if (row['root_id'], prefix) in roots:
                return row['root_id'], prefix
        return row['root_id'], parts[:1] if len(parts) > 1 else ()

    def decision(self, record_id, source):
        row = self._row(source['repo_path'], record_id)
        decision = classify(row, self.context)
        if row['root_id'] not in self.enabled_roots:
            decision.update(ai_input_action='local_only', reason='source_not_enabled')
        return decision

    def folder_summaries(self, records, limit=20):
        scopes = {self.scope(self._row(source['repo_path'], rid)) for rid, source in records}
        entries = ((folder, count) for scope in scopes
                   for folder, count in self.summaries.get(scope, {}).items())
        return [dict(folder=folder, file_count=count) for folder, count in
                sorted(entries, key=lambda item: (-item[1], item[0]))[:limit]]


def plan_inventory(rows, ignore_matches=None):
    """Plan all rows; identical content stays linked to each original path."""
    context = build_context(rows)
    ignore_matches = ignore_matches or {}
    output = []
    seen = {}
    for row in rows:
        key = (row['root_id'], row['parent_folder'].casefold(), row['sha256'])
        decision = classify(row, context, ignore_matches.get(
            (row['root_id'], row['relative_path'])))
        if row['sha256'] and key in seen:
            decision['representative_record_id'] = seen[key]
        else:
            seen[key] = row['record_id']
        output.append(decision)
    return output


def summarize(decisions):
    by_action = Counter()
    bytes_by_action = Counter()
    by_reason = Counter()
    by_root = defaultdict(Counter)
    for item in decisions:
        action = item['ai_input_action']
        by_action[action] += 1
        bytes_by_action[action] += item['size_bytes']
        by_reason[item['reason']] += 1
        by_root[item['root_id']][action] += 1
    return {
        'total_files': len(decisions),
        'placement_candidates': sum(item['placement_candidate'] for item in decisions),
        'action_counts': dict(by_action),
        'action_bytes': dict(bytes_by_action),
        'reason_counts': dict(by_reason),
        'ignore_matched_files': sum(bool(item['gitignore_match']) for item in decisions),
        'same_folder_duplicate_paths': sum(bool(item['representative_record_id'])
                                           for item in decisions),
        'by_root_id': {root: dict(counts) for root, counts in by_root.items()},
    }
