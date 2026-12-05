# SPDX-License-Identifier: GPL-3.0-only
import os
import tempfile
import time
import unittest
from pathlib import Path

from oi_status_pc.folder_recommendations import recommend_folders


class FolderRecommendationsTest(unittest.TestCase):
    def test_recent_work_files_rank_above_installers_and_old_files(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            active = root / '공부'
            active.mkdir()
            (active / '오답.md').write_text('내용', encoding='utf-8')
            (active / '정리.pdf').write_bytes(b'example')
            noise = root / '설치'
            noise.mkdir()
            (noise / 'setup.exe').write_bytes(b'example')
            old = root / '과거'
            old.mkdir()
            old_file = old / '메모.txt'
            old_file.write_text('old', encoding='utf-8')
            past = time.time() - 40 * 86400
            os.utime(old_file, (past, past))
            ranked, inspected, limited = recommend_folders(root)
            self.assertEqual([(path.name, count) for path, count, _ in ranked], [('공부', 2)])
            self.assertEqual(inspected, 4)
            self.assertFalse(limited)


if __name__ == '__main__':
    unittest.main()
