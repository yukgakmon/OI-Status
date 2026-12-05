# SPDX-License-Identifier: GPL-3.0-only
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from oi_status_pc import codex_cli


@unittest.skipUnless(os.name == 'nt', 'Windows CLI discovery')
class CodexCliTest(unittest.TestCase):
    def test_gui_without_npm_path_uses_native_npm_and_registered_login_home(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            npm = root / 'prefix with spaces'
            binary = (
                npm / 'node_modules/@openai/codex/node_modules/@openai/codex-win32-x64'
                / 'vendor/x86_64-pc-windows-msvc/bin/codex.exe'
            )
            binary.parent.mkdir(parents=True)
            binary.touch()
            (npm / 'codex.cmd').touch()
            codex_home = str(root / 'existing login')
            with patch.object(os, 'environ', {'PATH': str(root / 'old path')}), patch.object(
                codex_cli, '_registered_environment', return_value=([str(npm)], codex_home)
            ), patch.object(codex_cli.platform, 'machine', return_value='AMD64'):
                cli = codex_cli.resolve_codex()
                self.assertEqual(Path(cli.executable), binary)
                self.assertEqual(cli.env['CODEX_HOME'], codex_home)
                self.assertIn(str(npm), cli.env['PATH'].split(';'))
                self.assertNotIn('CODEX_HOME', os.environ)

    def test_default_npm_arm64_works_without_registry_and_keeps_explicit_login_home(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            desktop = root / 'WindowsApps'
            desktop.mkdir()
            (desktop / 'codex.exe').touch()
            binary = (
                root / 'npm/node_modules/@openai/codex-win32-arm64'
                / 'vendor/aarch64-pc-windows-msvc/codex/codex.exe'
            )
            binary.parent.mkdir(parents=True)
            binary.touch()
            env = {'PATH': str(desktop), 'APPDATA': str(root), 'CODEX_HOME': str(root / 'profile')}
            with patch.object(os, 'environ', env), patch.object(
                codex_cli, '_registered_environment', return_value=([], str(root / 'other profile'))
            ), patch.object(codex_cli.platform, 'machine', return_value='ARM64'):
                cli = codex_cli.resolve_codex()
                self.assertEqual(Path(cli.executable), binary)
                self.assertEqual(cli.env['CODEX_HOME'], env['CODEX_HOME'])

    def test_explicit_override_does_not_fall_back_to_a_different_installation(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            exe = root / 'codex.exe'
            exe.touch()
            with patch.object(os, 'environ', {'PATH': str(root)}), patch.object(
                codex_cli, '_registered_environment', return_value=([], None)
            ):
                self.assertEqual(Path(codex_cli.resolve_codex().executable), exe)
                with patch.dict(os.environ, {'OI_CODEX_EXE': str(root / 'missing.exe')}):
                    self.assertIsNone(codex_cli.resolve_codex())


class CodexLoginTest(unittest.TestCase):
    def test_missing_login_is_distinct_from_command_error(self):
        self.assertTrue(codex_cli.login_required(b'Not logged in'))
        self.assertFalse(codex_cli.login_required(b'Logged in using ChatGPT'))
        self.assertFalse(codex_cli.login_required(b'Connection timed out'))
