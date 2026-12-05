# SPDX-License-Identifier: GPL-3.0-only
from pathlib import Path

def load_prompt(name):
    root = Path(__file__).resolve().parents[2] / "docs/prompts/v1"
    return (root / "01_공통원칙.md").read_text(encoding="utf-8") + "\n" + (root / name).read_text(encoding="utf-8")
