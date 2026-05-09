"""Unit-style sanity check for the subgraph Mermaid renderer.

The G67 editor.rdc capture has only 1-level markers (verified empirically),
so the subgraph code path can't be exercised end-to-end on it. This script
feeds a hand-built pass list with realistic 2- and 3-level marker_path values
into the renderer and prints both flat and subgraph outputs for visual diff.
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from renderdoc_mcp.tools.render_pass import _make_mermaid  # noqa: E402


def _pass(idx, name, path, eids, rt_name, vs=1, ps=1):
    return {
        "index": idx,
        "name": "/".join(path),
        "marker_path": list(path),
        "eid_range": list(eids),
        "draw_count": 1,
        "render_targets": [{"rid": 1000 + idx, "name": rt_name}],
        "shaders": {"VS": [{}] * vs, "PS": [{}] * ps},
    }


passes = [
    _pass(0, "Init",        ["<unmarked>"],                       (1, 4),    "Backbuffer"),
    _pass(1, "Detonator",   ["MainView", "Detonator"],            (10, 21),  "GBuffer"),
    _pass(2, "TScenePass",  ["MainView", "TScenePass"],           (30, 34),  "GBuffer"),
    _pass(3, "ShadowMap",   ["MainView", "Lighting", "ShadowMap"],(40, 50),  "Shadow"),
    _pass(4, "DirLight",    ["MainView", "Lighting", "DirLight"], (60, 64),  "GBuffer"),
    _pass(5, "BloomDown",   ["PostFX", "Bloom", "Down"],          (100, 130),"BloomDS"),
    _pass(6, "BloomUp",     ["PostFX", "Bloom", "Up"],            (140, 170),"BloomUS"),
    _pass(7, "Tonemap",     ["PostFX", "Tonemap"],                (180, 185),"Backbuffer"),
    _pass(8, "UI",          ["UI"],                                (200, 220),"Backbuffer"),
    _pass(9, "Final",       ["<unmarked>"],                        (230, 230),"Backbuffer"),
]

print("=" * 60)
print("FLAT")
print("=" * 60)
print(_make_mermaid(passes, "marker", grouping="flat"))
print()
print("=" * 60)
print("SUBGRAPH")
print("=" * 60)
print(_make_mermaid(passes, "marker", grouping="subgraph"))
