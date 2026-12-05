# SPDX-License-Identifier: GPL-3.0-only
"""Resolve the same Codex CLI from a terminal or a Windows desktop startup."""
import os
import platform
import shutil
import sys
from dataclasses import dataclass, field
from pathlib import Path


@dataclass(frozen=True)
class CodexCommand:
    executable: str
    env: dict = field(repr=False)


def _registered_environment():
    import winreg

    paths = []
    codex_home = None
    for hive, key in (
        (winreg.HKEY_LOCAL_MACHINE, r'SYSTEM\CurrentControlSet\Control\Session Manager\Environment'),
        (winreg.HKEY_CURRENT_USER, 'Environment'),
    ):
        try:
            with winreg.OpenKey(hive, key) as registry:
                paths.append(_registry_string(winreg, registry, 'Path'))
                codex_home = _registry_string(winreg, registry, 'CODEX_HOME') or codex_home
        except OSError:
            continue
    return paths, codex_home


def _registry_string(winreg, registry, name):
    try:
        value, _ = winreg.QueryValueEx(registry, name)
    except OSError:
        return ''
    return os.path.expandvars(value) if isinstance(value, str) else ''


def _windows_path_entries(paths):
    seen = set()
    for path_list in paths:
        for raw in path_list.split(';'):
            entry = Path(os.path.expandvars(raw.strip().strip('"')))
            if not entry.is_absolute():
                continue
            key = os.path.normcase(str(entry))
            if key not in seen:
                seen.add(key)
                yield entry


def _npm_codex(directory):
    packages = directory / 'node_modules' / '@openai'
    package = packages / 'codex'
    arch = platform.machine().casefold()
    variants = ('arm64', 'x64') if arch in ('arm64', 'aarch64') else ('x64',)
    for variant in variants:
        name = f'codex-win32-{variant}'
        triple = 'aarch64-pc-windows-msvc' if variant == 'arm64' else 'x86_64-pc-windows-msvc'
        for root in (package / 'node_modules' / '@openai' / name, packages / name):
            for leaf in ('bin/codex.exe', 'codex/codex.exe'):
                path = root / 'vendor' / triple / leaf
                if _is_file(path):
                    return path
    return None


def _is_file(path):
    try:
        return path.is_file()
    except OSError:
        return False


def resolve_codex():
    env = os.environ.copy()
    override = env.get('OI_CODEX_EXE')
    if sys.platform != 'win32':
        path = shutil.which(override or 'codex')
        return CodexCommand(path, env) if path else None

    registered_paths, registered_home = _registered_environment()
    directories = list(_windows_path_entries([env.get('PATH', ''), *registered_paths]))
    env['PATH'] = ';'.join(map(str, directories))
    if registered_home and not env.get('CODEX_HOME'):
        env['CODEX_HOME'] = registered_home
    if override:
        path = Path(os.path.expandvars(override.strip().strip('"'))).expanduser()
        if path.is_absolute() and path.suffix.casefold() == '.exe' and _is_file(path):
            return CodexCommand(str(path), env)
        return None

    appdata = env.get('APPDATA')
    local = env.get('LOCALAPPDATA')
    profile = env.get('USERPROFILE')
    fallback = [Path(profile) / '.local' / 'bin'] if profile else []
    if appdata:
        fallback.append(Path(appdata) / 'npm')
    if local:
        fallback.extend([Path(local) / 'Microsoft' / 'WinGet' / 'Links',
                         Path(local) / 'Microsoft' / 'WindowsApps'])
    desktop = []
    for directory in dict.fromkeys([*directories, *fallback]):
        native = directory / 'codex.exe'
        if _is_file(native):
            if any(part.casefold() == 'windowsapps' for part in directory.parts):
                desktop.append(native)
            else:
                return CodexCommand(str(native), env)
        # npm exposes a cmd/PowerShell shim. Resolve its native binary so arguments
        # containing paths or MCP configuration never go through cmd.exe.
        npm = _npm_codex(directory)
        if npm:
            return CodexCommand(str(npm), env)
    return CodexCommand(str(desktop[0]), env) if desktop else None


def login_required(output):
    """Recognize a missing CLI session without returning private CLI output."""
    text = output.lower()
    return any(marker in text for marker in (
        b'not logged in', b'not authenticated', b'please log in',
        b'please run `codex login`', b'run codex login',
    ))
