# SPDX-License-Identifier: GPL-3.0-only
"""Policy must never confuse AI evidence suppression with file placement."""

import tempfile
import unittest
import zipfile
from pathlib import Path

from oi_status_pc.ai_input_policy import plan_inventory, summarize
from tools.preview_ai_input_policy import PREFIX, gitignore_matches


def row(path, number, sha=None):
    parent = path.rsplit('/', 1)[0] if '/' in path else '.'
    return {
        'root_id': 'root', 'relative_path': path, 'parent_folder': parent,
        'record_id': str(number), 'sha256': sha or str(number),
        'size_bytes': 10,
    }


class AiInputPolicyTests(unittest.TestCase):
    def test_generated_and_secret_files_remain_placement_candidates(self):
        rows = [row('Game/ProjectSettings/ProjectVersion.txt', 1),
                row('Game/Library/cache.bin', 2),
                row('Game/Assets/character.png', 3),
                row('Game/Assets/character.png.meta', 4),
                row('Game/.env', 5)]
        decisions = plan_inventory(rows)
        self.assertEqual([item['ai_input_action'] for item in decisions], [
            'content_on_demand', 'summary_only', 'content_on_demand',
            'metadata_only', 'local_only'])
        self.assertEqual(summarize(decisions)['placement_candidates'], 5)

    def test_folder_name_alone_does_not_hide_user_files(self):
        decisions = plan_inventory([row('Personal/Library/notes.md', 1),
                                    row('Sketches/Debug/mesh.obj', 2),
                                    row('Sketches/pyproject.toml', 3),
                                    row('Sketches/build/mesh.obj', 4)])
        self.assertEqual(decisions[0]['ai_input_action'], 'content_on_demand')
        self.assertEqual(decisions[1]['ai_input_action'], 'needs_review')
        self.assertEqual(decisions[3]['ai_input_action'], 'needs_review')

    def test_visual_studio_build_files_and_project_files_differ(self):
        rows = [row('Cpp/lesson.sln', 1), row('Cpp/Debug/main.obj', 2),
                row('Cpp/lesson.vcxproj', 3), row('Cpp/lesson.vcxproj.user', 4)]
        decisions = plan_inventory(rows)
        self.assertEqual([item['ai_input_action'] for item in decisions], [
            'content_on_demand', 'summary_only', 'content_on_demand',
            'local_only'])

    def test_build_folder_preserves_individual_deliverables(self):
        files = {
            'App/game.vcxproj': b'<Project />',
            'App/build/game.obj': b'object',
            'App/build/game.tlog': b'build log',
            'App/build/game-v1.2.zip': None,
            'App/build/release-notes.md': b'release notes',
        }
        with tempfile.TemporaryDirectory(prefix='oi_mixed_build_') as temp:
            root = Path(temp)
            for relative, content in files.items():
                path = root / relative
                path.parent.mkdir(parents=True, exist_ok=True)
                if content is None:
                    with zipfile.ZipFile(path, 'w') as archive:
                        archive.writestr('README.txt', 'release')
                else:
                    path.write_bytes(content)
            rows = [dict(row(path, index), size_bytes=(root / path).stat().st_size)
                    for index, path in enumerate(files)]
            decisions = plan_inventory(rows)

        by_path = {item['relative_path']: item['ai_input_action'] for item in decisions}
        self.assertEqual(by_path['App/build/game.obj'], 'summary_only')
        self.assertEqual(by_path['App/build/game.tlog'], 'summary_only')
        self.assertEqual(by_path['App/build/game-v1.2.zip'], 'metadata_only')
        self.assertEqual(by_path['App/build/release-notes.md'], 'content_on_demand')
        self.assertEqual(summarize(decisions)['placement_candidates'], len(files))

    def test_gitignore_is_evidence_not_a_capture_or_placement_filter(self):
        item = row('Game/Library/cache.bin', 1)
        decisions = plan_inventory([row('Game/ProjectSettings/ProjectVersion.txt', 2),
                                    item], {('root', item['relative_path']): {
                                        'rule_file': 'Game/.gitignore',
                                        'pattern': 'Library/', 'line': '1'}})
        self.assertEqual(decisions[1]['ai_input_action'], 'summary_only')
        self.assertEqual(decisions[1]['gitignore_match']['pattern'], 'Library/')
        self.assertTrue(decisions[1]['placement_candidate'])

    def test_duplicate_evidence_keeps_both_file_paths(self):
        rows = [row('App/one.dart', 1, 'same'), row('App/two.dart', 2, 'same')]
        decisions = plan_inventory(rows)
        self.assertEqual(decisions[1]['representative_record_id'], '1')
        self.assertEqual([item['relative_path'] for item in decisions],
                         ['App/one.dart', 'App/two.dart'])
        self.assertEqual(summarize(decisions)['placement_candidates'], 2)

    def test_gitignore_uses_git_negation_without_removing_files(self):
        rows = [dict(row('App/private.txt', 1), root_path=r'C:\me\workspace'),
                dict(row('App/keep.txt', 2), root_path=r'C:\me\workspace')]
        with tempfile.TemporaryDirectory(prefix='oi_policy_git_') as temp:
            path = Path(temp) / 'rules.zip'
            with zipfile.ZipFile(path, 'w') as archive:
                archive.writestr(PREFIX + 'data/gitignore_snapshots/App/.gitignore',
                                 '*.txt\n!keep.txt\n')
            with zipfile.ZipFile(path) as archive:
                matches, count = gitignore_matches(archive, rows)
        self.assertEqual(count, 1)
        self.assertIn(('root', 'App/private.txt'), matches)
        self.assertNotIn(('root', 'App/keep.txt'), matches)
        self.assertEqual(summarize(plan_inventory(rows, matches))['placement_candidates'], 2)


if __name__ == '__main__':
    unittest.main()
