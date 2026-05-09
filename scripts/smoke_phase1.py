"""
Phase 1 冒烟测试 —— 不走 stdio 协议，直接调用 tool 函数验证逻辑。

跑法:
    .venv\\Scripts\\python.exe scripts\\smoke_phase1.py "E:\\path\\to\\frame.rdc"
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
    print(json.dumps(obj, indent=2, default=str, ensure_ascii=False)[:2000])


async def _call(mcp, tool_name: str, **kwargs):
    """直接调用 FastMCP 注册的工具。

    MCP SDK 1.27 的 ``call_tool`` 返回 ``(content_blocks, structured_dict)``。
    我们优先用 structured（已经是 dict / list），不行再回落去拼 TextContent。
    """
    result = await mcp.call_tool(tool_name, kwargs)

    if isinstance(result, tuple) and len(result) == 2:
        content_blocks, structured = result
        if structured is not None:
            # FastMCP 把 "返回非 dict" 的工具结果统一包成 {"result": <value>}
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

    # 列一下我们注册了哪些 tool
    tools = await mcp.list_tools()
    print("Registered tools:", [t.name for t in tools])

    info = await _call(mcp, "open_capture", path=rdc_path)
    _dump("open_capture()", info)

    info2 = await _call(mcp, "get_capture_info")
    _dump("get_capture_info()", info2)

    roots = await _call(mcp, "list_actions", parent_eid=0, max_depth=1)
    _dump("list_actions(roots, depth=1) [first 3]", roots[:3])
    print(f"... total roots returned: {len(roots)}")

    # 选第一个有 children 的 root 钻进去
    drill_into = next((r for r in roots if r.get("children") or r.get("children_count")), None)
    if drill_into is not None:
        children = await _call(mcp, "list_actions",
                               parent_eid=drill_into["eid"], max_depth=1)
        _dump(f"list_actions(parent_eid={drill_into['eid']}) [first 3]", children[:3])

    # 取最后一个 root 的详情
    if roots:
        last_eid = roots[-1]["eid"]
        detail = await _call(mcp, "get_action_detail", eid=last_eid)
        _dump(f"get_action_detail(eid={last_eid})", detail)

    closed = await _call(mcp, "close_capture")
    _dump("close_capture()", closed)
    return 0


if __name__ == "__main__":
    if len(sys.argv) < 2:
        print("usage: smoke_phase1.py <path-to-rdc>")
        sys.exit(2)
    sys.exit(asyncio.run(amain(sys.argv[1])))
