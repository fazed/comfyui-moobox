"""Puts the ComfyUI checkout on `sys.path` for the tests that load the pack against the real ComfyUI API.

`COMFYUI_ROOT` wins; otherwise the nearest folder above the pack that holds `folder_paths.py`, which also finds it from a git
worktree under `.claude/worktrees/<name>`.
"""
import os
import sys
import unittest
from pathlib import Path

PACK = Path(__file__).resolve().parents[1]


def comfy_root() -> str | None:
    if os.environ.get("COMFYUI_ROOT"):
        return os.environ["COMFYUI_ROOT"]
    return next((str(folder) for folder in PACK.parents if (folder / "folder_paths.py").is_file()), None)


def add_comfy_to_path() -> None:
    found = comfy_root()
    if found is None:
        raise unittest.SkipTest("ComfyUI not found above the pack (set COMFYUI_ROOT)")
    # In front again on every call: other test modules put the pack itself first, and its nodes.py would be imported as ComfyUI's `nodes`.
    if found in sys.path:
        sys.path.remove(found)
    sys.path.insert(0, found)
