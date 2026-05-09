"""
Phase 2 冒烟测试 —— 不走 stdio 协议，直接调用 tool 函数验证 pipeline / resource / shader 逻辑。

跑法:
    .venv\\Scripts\\python.exe scripts\\smoke_phase2.py "E:\\path\\to\\frame.rdc"
"""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from dotenv import load_dotenv  # noqa: E402

load_dotenv(ROOT / ".env")

from renderdoc_mcp.server import _build_server, _configure_logging  # noqa: E402


def _dump(label: str, obj) -> None:
    print(f"\n=== {label} ===")
    s = json.dumps(obj, indent=2, default=str, ensure_ascii=False)
    if len(s) > 3000:
        s = s[:3000] + "\n... (truncated)"
    print(s)


async def _call(mcp, tool_name: str, **kwargs):
    """直接调用 FastMCP 注册的工具。"""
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


async def amain(rdc_path: str) -> int:
    _configure_logging()
    mcp = _build_server()

    # List registered tools
    tools = await mcp.list_tools()
    print("Registered tools:", [t.name for t in tools])

    # Open capture
    info = await _call(mcp, "open_capture", path=rdc_path)
    _dump("open_capture()", info)

    # ------------------------------------------------------------------
    # 2.1 list_resources — textures
    # ------------------------------------------------------------------
    textures = await _call(mcp, "list_resources", kind="texture", limit=20)
    _dump(f"list_resources('texture', limit=20) — {len(textures)} entries", textures[:3])
    if textures:
        print(f"First texture: resourceId={textures[0]['resourceId']}, name={textures[0]['name']}")

    # ------------------------------------------------------------------
    # 2.2 list_resources — buffers
    # ------------------------------------------------------------------
    buffers = await _call(mcp, "list_resources", kind="buffer", limit=20)
    _dump(f"list_resources('buffer', limit=20) — {len(buffers)} entries", buffers[:3])

    # ------------------------------------------------------------------
    # 2.3 list_resources — shaders
    # ------------------------------------------------------------------
    shaders_list = await _call(mcp, "list_resources", kind="shader", limit=20)
    _dump(f"list_resources('shader', limit=20) — {len(shaders_list)} entries", shaders_list[:3])

    # ------------------------------------------------------------------
    # 2.4 get_resource_info — pick the first texture
    # ------------------------------------------------------------------
    if textures:
        tex_id = textures[0]["resourceId"]
        tex_info = await _call(mcp, "get_resource_info", rid=tex_id)
        _dump(f"get_resource_info(rid={tex_id})", tex_info)

    # ------------------------------------------------------------------
    # 2.5 get_pipeline_state — find a draw call and query it
    # ------------------------------------------------------------------
    roots = await _call(mcp, "list_actions", parent_eid=0, max_depth=2)
    # Find first draw call (flags contain "Drawcall")
    draw_eid = None
    def _find_draw(actions):
        for a in actions:
            if "Drawcall" in a.get("flags", []):
                return a["eid"]
            if a.get("children"):
                found = _find_draw(a["children"])
                if found:
                    return found
        return None
    draw_eid = _find_draw(roots)

    if draw_eid is not None:
        pipeline = await _call(mcp, "get_pipeline_state", eid=draw_eid)
        _dump(f"get_pipeline_state(eid={draw_eid})", pipeline)
        # Quick sanity: at least one stage
        stages = pipeline.get("stages", {})
        print(f"Pipeline has stages: {list(stages.keys())}")
        if stages:
            first_stage = list(stages.values())[0]
            print(f"First stage shader resourceId: {first_stage.get('resourceId')}")
    else:
        print("No draw call found in action tree — skipping pipeline state test.")

    # ------------------------------------------------------------------
    # 2.6 get_shader — if we found a shader
    # ------------------------------------------------------------------
    if shaders_list:
        shader_rid = shaders_list[0]["resourceId"]
        shader_detail = await _call(mcp, "get_shader", rid=shader_rid)
        disasm = shader_detail.get("disassembly") or ""
        _dump(
            f"get_shader(rid={shader_rid}) [disasm={len(disasm)} chars]",
            {k: v for k, v in shader_detail.items() if k != "disassembly"},
        )
        if disasm:
            print(f"Disassembly preview: {disasm[:200]}...")
    else:
        print("No shaders found — skipping get_shader test.")

    # ------------------------------------------------------------------
    # 2.7 dump_texture — if we have a valid draw eid and a texture
    # ------------------------------------------------------------------
    if textures and draw_eid is not None:
        tex_id = textures[0]["resourceId"]
        out_path = ROOT / "temp_phase2_dump.png"
        dump_result = await _call(
            mcp,
            "dump_texture",
            rid=tex_id,
            output_path=str(out_path),
            eid=draw_eid,
        )
        _dump(f"dump_texture(rid={tex_id}, eid={draw_eid})", dump_result)
        if out_path.is_file():
            sz = out_path.stat().st_size
            print(f"✅ Texture saved: {out_path} ({sz:,} bytes)")
            out_path.unlink()  # clean up
        else:
            print(f"⚠️  Output file not found: {out_path}")
    else:
        print("Skipping dump_texture (need both textures and a draw eid).")

    # ------------------------------------------------------------------
    # Close
    # ------------------------------------------------------------------
    closed = await _call(mcp, "close_capture")
    _dump("close_capture()", closed)

    print("\n✅ Phase 2 smoke test complete.")
    return 0


if __name__ == "__main__":
    if len(sys.argv) < 2:
        print("usage: smoke_phase2.py <path-to-rdc>")
        sys.exit(2)
    sys.exit(asyncio.run(amain(sys.argv[1])))
