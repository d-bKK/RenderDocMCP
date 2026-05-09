"""
Action (draw/dispatch/marker) traversal MCP tools.

Concepts:
* In modern RenderDoc, "actions" replaced the older "drawcalls". An action is
  any GPU-visible op: draws, dispatches, copies, and also markers/passes.
* Every action has a unique ``eventId`` (eid). Markers form a hierarchy
  via ``children``.
* Tools defined here intentionally stay *read-only* and *cheap*:
  walking the action tree does not require ``SetFrameEvent``, so we never
  trigger a replay step from these calls.
"""

from __future__ import annotations

import logging
from typing import Any

from ..session import NoCaptureError, session

log = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# ActionFlags decoding
# ---------------------------------------------------------------------------
# renderdoc.ActionFlags 是位掩码。常见位的名字与 1.43 的枚举一致：
# 名字以位的"值"做 fallback，比如未来加位时不至于崩。
_ACTION_FLAG_NAMES: list[tuple[int, str]] = [
    (1 << 0, "Clear"),
    (1 << 1, "Drawcall"),
    (1 << 2, "Dispatch"),
    (1 << 3, "CmdList"),
    (1 << 4, "SetMarker"),
    (1 << 5, "PushMarker"),
    (1 << 6, "PopMarker"),
    (1 << 7, "Present"),
    (1 << 8, "MultiAction"),
    (1 << 9, "Copy"),
    (1 << 10, "Resolve"),
    (1 << 11, "GenMips"),
    (1 << 12, "PassBoundary"),
    (1 << 13, "Indexed"),
    (1 << 14, "Instanced"),
    (1 << 15, "Auxiliary"),
    (1 << 16, "Indirect"),
    (1 << 17, "ClearColor"),
    (1 << 18, "ClearDepthStencil"),
    (1 << 19, "BeginPass"),
    (1 << 20, "EndPass"),
    (1 << 21, "CommandBufferBoundary"),
    (1 << 22, "MeshDispatch"),
]


def _decode_action_flags(flags: Any) -> list[str]:
    try:
        bits = int(flags)
    except (TypeError, ValueError):
        return [str(flags)]
    out: list[str] = []
    for bit, name in _ACTION_FLAG_NAMES:
        if bits & bit:
            out.append(name)
    return out


# ---------------------------------------------------------------------------
# Action -> dict serialization
# ---------------------------------------------------------------------------


def _action_summary(action: Any) -> dict[str, Any]:
    """Cheap dict representation of an ActionDescription (no children)."""
    d: dict[str, Any] = {
        "eid": int(action.eventId),
        "drawIndex": int(getattr(action, "drawIndex", 0)),
        "name": str(getattr(action, "customName", "")) or _derive_name(action),
        "flags": _decode_action_flags(getattr(action, "flags", 0)),
    }
    # Only include numeric draw fields when the action actually draws/dispatches.
    flags = int(getattr(action, "flags", 0))
    if flags & ((1 << 1) | (1 << 8)):  # Drawcall | MultiAction
        d["numIndices"] = int(getattr(action, "numIndices", 0))
        d["numInstances"] = int(getattr(action, "numInstances", 0))
        d["indexOffset"] = int(getattr(action, "indexOffset", 0))
        d["baseVertex"] = int(getattr(action, "baseVertex", 0))
        d["instanceOffset"] = int(getattr(action, "instanceOffset", 0))
    if flags & (1 << 2):  # Dispatch
        dim = getattr(action, "dispatchDimension", None)
        if dim is not None:
            d["dispatchDimension"] = [int(dim[0]), int(dim[1]), int(dim[2])]
    return d


def _derive_name(action: Any) -> str:
    """Best-effort name when ``customName`` is empty (1.43 stores in customName)."""
    # Some versions/SWIG layouts also expose .GetName()/.eventName etc.
    for attr in ("GetName", "name", "eventName"):
        v = getattr(action, attr, None)
        if v is None:
            continue
        if callable(v):
            try:
                v = v()
            except Exception:  # noqa: BLE001
                continue
        if v:
            return str(v)
    return f"<action eid={int(action.eventId)}>"


def _walk(actions: Any, depth: int) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for a in actions:
        node = _action_summary(a)
        if depth > 0 and a.children:
            node["children"] = _walk(a.children, depth - 1)
        elif a.children:
            node["children_count"] = len(a.children)  # hint for further drilling
        out.append(node)
    return out


def _find_action(actions: Any, eid: int) -> Any | None:
    for a in actions:
        if int(a.eventId) == eid:
            return a
        if a.children:
            found = _find_action(a.children, eid)
            if found is not None:
                return found
    return None


# ---------------------------------------------------------------------------
# register()
# ---------------------------------------------------------------------------


def register(mcp) -> None:  # noqa: ANN001
    """Register action tools onto a FastMCP instance."""

    @mcp.tool()
    def list_actions(parent_eid: int = 0, max_depth: int = 1) -> list[dict[str, Any]]:
        """
        List actions (draw/dispatch/marker) in the open capture.

        Args:
            parent_eid: If 0, list root actions. Otherwise list the children of
                the action with that eventId. Useful for stepping into markers.
            max_depth: How many additional levels of children to inline. Each
                node will carry ``children`` (when expanded) or ``children_count``
                (when truncated). Default 1 means "include immediate children".

        Returns:
            A list of action summary dicts.
        """
        try:
            _, controller, _ = session().require_open()
        except NoCaptureError as e:
            raise RuntimeError(str(e)) from e

        roots = controller.GetRootActions()
        if parent_eid == 0:
            target = roots
        else:
            parent = _find_action(roots, parent_eid)
            if parent is None:
                raise RuntimeError(f"action with eid={parent_eid} not found")
            target = parent.children

        return _walk(target, max(0, int(max_depth) - 1))

    @mcp.tool()
    def get_action_detail(eid: int) -> dict[str, Any]:
        """
        Return the full description of a single action by its event id, plus
        its immediate children (just summaries, not recursive).
        """
        try:
            _, controller, _ = session().require_open()
        except NoCaptureError as e:
            raise RuntimeError(str(e)) from e

        roots = controller.GetRootActions()
        action = _find_action(roots, int(eid))
        if action is None:
            raise RuntimeError(f"action with eid={eid} not found")

        d = _action_summary(action)
        if action.children:
            d["children"] = [_action_summary(c) for c in action.children]
        else:
            d["children"] = []

        # Linked-list-ish neighbours, when the binding exposes them.
        for attr in ("previous", "next", "parent"):
            neighbour = getattr(action, attr, None)
            if neighbour is None:
                continue
            try:
                d[f"{attr}_eid"] = int(neighbour.eventId)
            except Exception:  # noqa: BLE001
                pass

        return d
