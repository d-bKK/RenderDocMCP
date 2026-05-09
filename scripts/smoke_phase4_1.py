"""
Phase 4.1 冒烟测试 —— summarize_render_passes()

直接调用 FastMCP 注册的工具，不走 stdio 协议。

跑法:
    .venv\\Scripts\\python.exe scripts\\smoke_phase4_1.py "E:\\path\\to\\frame.rdc"

可选第二个参数控制采样深度 (fast | medium | deep):
    .venv\\Scripts\\python.exe scripts\\smoke_phase4_1.py "...rdc" fast
"""

from __future__ import annotations

import asyncio
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from dotenv import load_dotenv  # noqa: E402

load_dotenv(ROOT / ".env")

from renderdoc_mcp.server import _build_server, _configure_logging  # noqa: E402


def _dump(label: str, obj, max_len: int = 4000) -> None:
    print(f"\n=== {label} ===")
    s = json.dumps(obj, indent=2, default=str, ensure_ascii=False)
    if len(s) > max_len:
        s = s[:max_len] + "\n... (truncated)"
    print(s)


async def _call(mcp, tool_name: str, **kwargs):
    result = await mcp.call_tool(tool_name, kwargs)
    if isinstance(result, tuple) and len(result) == 2:
        content_blocks, structured = result
        if structured is not None:
            if isinstance(structured, dict) and set(structured.keys()) == {"result"}:
                return structured["result"]
            return structured
        return _from_blocks(content_blocks)
    return _from_blocks(result)


def _from_blocks(blocks):
    parsed = []
    for b in blocks if isinstance(blocks, (list, tuple)) else [blocks]:
        text = getattr(b, "text", None)
        if text is None:
            parsed.append(b)
            continue
        try:
            parsed.append(json.loads(text))
        except json.JSONDecodeError:
            parsed.append(text)
    if len(parsed) == 1:
        return parsed[0]
    return parsed


async def amain(rdc_path: str, depth: str = "medium", grouping: str = "flat") -> int:
    _configure_logging()
    mcp = _build_server()

    print(f"Opening capture: {rdc_path}")
    info = await _call(mcp, "open_capture", path=rdc_path)
    print(
        f"  pipeline={info.get('pipeline_type')}  "
        f"roots={info.get('root_action_count')}  "
        f"max_eid={info.get('max_event_id')}"
    )

    # ---- The main attraction ----
    print(
        f"\nRunning summarize_render_passes(depth={depth!r}, marker_depth=2, "
        f"mermaid_grouping={grouping!r})"
    )
    t0 = time.perf_counter()
    summary = await _call(
        mcp,
        "summarize_render_passes",
        marker_depth=2,
        depth=depth,
        include_mermaid=True,
        mermaid_grouping=grouping,
    )
    elapsed_ms = (time.perf_counter() - t0) * 1000.0
    print(f"  -> took {elapsed_ms:,.0f} ms")
    print(f"  -> boundary_source = {summary.get('boundary_source')}")
    print(f"  -> pass_count      = {summary.get('pass_count')}")

    # Print compact one-line per pass.
    print("\nPass list (compact):")
    for p in summary.get("passes", []):
        rt_count = len(p.get("render_targets") or [])
        shader_summary = " ".join(
            f"{stage}={len(items)}"
            for stage, items in (p.get("shaders") or {}).items()
        )
        depth_str = ""
        if p.get("depth_target"):
            depth_str = f" depth={p['depth_target'].get('name') or '#' + str(p['depth_target'].get('rid'))}"
        print(
            f"  [{p['index']:>3}] eid {p['eid_range'][0]:>4}-{p['eid_range'][1]:<4}  "
            f"draws={p['draw_count']:>4}  RT={rt_count}{depth_str}  "
            f"{shader_summary:<24}  {p['name']}"
        )

    # Show the first 2 passes in full detail.
    if summary.get("passes"):
        _dump("FIRST PASS (full detail)", summary["passes"][0])
        if len(summary["passes"]) > 1:
            _dump("SECOND PASS (full detail)", summary["passes"][1])

    # Mermaid output.
    mermaid = summary.get("mermaid")
    if mermaid:
        print("\n=== mermaid (paste into a markdown viewer) ===")
        print(mermaid)
        # also write it to a file for convenience
        out = ROOT / "temp_phase4_1_passes.mmd"
        out.write_text(mermaid, encoding="utf-8")
        print(f"\n  (also written to {out})")

    # ---- Done ----
    await _call(mcp, "close_capture")
    print("\n✅ Phase 4.1 smoke test complete.")
    return 0


if __name__ == "__main__":
    if len(sys.argv) < 2:
        print(
            "usage: smoke_phase4_1.py <path-to-rdc> [fast|medium|deep] "
            "[flat|subgraph]"
        )
        sys.exit(2)
    rdc = sys.argv[1]
    depth_arg = sys.argv[2] if len(sys.argv) > 2 else "medium"
    grouping_arg = sys.argv[3] if len(sys.argv) > 3 else "flat"
    sys.exit(asyncio.run(amain(rdc, depth_arg, grouping_arg)))
