"""
Capture-level MCP tools:

* :func:`open_capture`
* :func:`close_capture`
* :func:`get_capture_info`
"""

from __future__ import annotations

import logging
from typing import Any

from ..session import NoCaptureError, session

log = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Enum decoding
# ---------------------------------------------------------------------------
# RenderDoc 的 ``GraphicsAPI`` enum (renderdoc.GraphicsAPI):
#   D3D11=0, D3D12=1, OpenGL=2, Vulkan=3
# 我们手动映射 + 兜底用 str(value)，这样以后版本加了新 API 也不会崩。
_PIPELINE_TYPE_NAMES = {0: "D3D11", 1: "D3D12", 2: "OpenGL", 3: "Vulkan"}


def _decode_pipeline_type(value: Any) -> str:
    try:
        return _PIPELINE_TYPE_NAMES.get(int(value), str(value))
    except (TypeError, ValueError):
        return str(value)


# ---------------------------------------------------------------------------
# Tool implementations (plain functions; FastMCP wraps them in register()).
# ---------------------------------------------------------------------------


def _build_capture_info() -> dict[str, Any]:
    """Snapshot of current capture. Caller must ensure a capture is open."""
    cap, controller, path = session().require_open()

    api_props = controller.GetAPIProperties()
    roots = controller.GetRootActions()

    # 数总 event 数：一棵树深度遍历最大 eid。RenderDoc 提供了
    # controller.GetActions() 但只在新版有；用迭代法保证兼容。
    max_eid = _max_eid(roots)

    info: dict[str, Any] = {
        "rdc_path": str(path),
        "pipeline_type": _decode_pipeline_type(api_props.pipelineType),
        "local_renderer": _decode_pipeline_type(api_props.localRenderer),
        "vendor": str(getattr(api_props, "vendor", "")),
        "renderdoc_version": _safe_call(lambda: __import__("renderdoc").GetVersionString()),
        "root_action_count": len(roots),
        "max_event_id": max_eid,
    }
    return info


def _max_eid(actions: Any) -> int:
    best = 0
    for a in actions:
        if a.eventId > best:
            best = a.eventId
        if a.children:
            child_best = _max_eid(a.children)
            if child_best > best:
                best = child_best
    return best


def _safe_call(fn):  # noqa: ANN001
    try:
        return fn()
    except Exception:  # noqa: BLE001
        return None


# ---------------------------------------------------------------------------
# register()
# ---------------------------------------------------------------------------


def register(mcp) -> None:  # noqa: ANN001
    """Register capture tools onto a FastMCP instance."""

    @mcp.tool()
    def open_capture(path: str) -> dict[str, Any]:
        """
        Open a RenderDoc ``.rdc`` capture file.

        Closes any previously opened capture first (single-capture session).

        Args:
            path: Absolute path to the ``.rdc`` file.

        Returns:
            Same shape as :func:`get_capture_info` after the open succeeds.
        """
        session().open(path)
        return _build_capture_info()

    @mcp.tool()
    def close_capture() -> dict[str, Any]:
        """
        Close the currently open capture (if any). Idempotent.
        """
        was_open = session().is_open
        session().close()
        return {"closed": was_open}

    @mcp.tool()
    def get_capture_info() -> dict[str, Any]:
        """
        Return basic info about the currently open capture: API, vendor,
        action count, etc.

        Raises an error if no capture is open.
        """
        try:
            return _build_capture_info()
        except NoCaptureError as e:
            raise RuntimeError(str(e)) from e
