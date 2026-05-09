"""
RenderDoc GUI 状态读取 —— 通过 Windows UIA 读取当前选中的 eid、像素坐标等。

速度：~500ms/次（UIA 跨进程 COM 调用的物理限制）。
"""

from __future__ import annotations

import logging
import re
from typing import Any

log = logging.getLogger(__name__)

# 窗口缓存：找一次就缓存，下次直接用
# RenderDoc 窗口句柄在程序运行期间不会变
_CACHED_WINDOW = None
_CACHED_HWND = 0


def _find_renderdoc_window():
    """查找 RenderDoc 主窗口（带缓存）。"""
    import uiautomation as uia  # noqa: PLC0415
    global _CACHED_WINDOW, _CACHED_HWND

    # 验证缓存是否仍有效（窗口句柄是否还存在）
    if _CACHED_WINDOW is not None:
        try:
            # 访问 NativeWindowHandle 不会触发 COM 跨进程调用
            hwnd = _CACHED_WINDOW.NativeWindowHandle
            if hwnd == _CACHED_HWND and _CACHED_WINDOW.Exists(0, 0):
                return _CACHED_WINDOW
        except Exception:
            pass
        _CACHED_WINDOW = None
        _CACHED_HWND = 0

    # 缓存失效，重新查找
    for window in uia.GetRootControl().GetChildren():
        try:
            name = window.Name or ""
            cls = window.ClassName or ""
            if (".rdc" in name and "RenderDoc" in name) or (
                name == "qrenderdoc" and cls == "MainWindow"
            ) or ("RenderDoc" in name and cls == "MainWindow"):
                _CACHED_WINDOW = window
                _CACHED_HWND = window.NativeWindowHandle
                return window
        except Exception:
            pass
    return None


def _parse_hover_text(name: str) -> dict[str, Any]:
    """解析 "Hover -     0,  639 (0.0000, 0.7831)  - " """
    result: dict[str, Any] = {}
    # 像素坐标
    m = re.search(r"Hover\s*-\s*(\d+)\s*,\s*(\d+)", name)
    if m:
        result["pixel"] = (int(m.group(1)), int(m.group(2)))
    # UV
    m = re.search(r"\(([\d.]+)\s*,\s*([\d.]+)\)", name)
    if m:
        result["uv"] = (float(m.group(1)), float(m.group(2)))
    return result


def _parse_right_click_text(name: str) -> dict[str, Any]:
    """解析 "Right click -  652,  431: 0.23529, 0.2902, 0.33333, 1.00 "
    或 "Right click -  652,  431: 0.13086, 0.16992, 0.20703"（无 alpha）"""
    result: dict[str, Any] = {}
    # 像素坐标
    m = re.search(r"Right click\s*-\s*(\d+)\s*,\s*(\d+)", name)
    if m:
        result["pixel"] = (int(m.group(1)), int(m.group(2)))
    # 颜色：拿 ":" 后面所有逗号分隔的浮点数
    if ":" in name:
        color_part = name.split(":", 1)[1].strip()
        nums = re.findall(r"-?\d+\.?\d*", color_part)
        if nums:
            try:
                result["color"] = tuple(float(n) for n in nums)
            except ValueError:
                pass
    return result


def read_renderdoc_gui_state() -> dict[str, Any]:
    """
    读取 RenderDoc GUI 当前状态。

    Returns:
        dict 包含 eid, action_name, hover, right_click, rt 等信息。
        如果 RenderDoc 未运行则返回 {"error": "..."}。
    """
    import uiautomation as uia  # noqa: PLC0415

    window = _find_renderdoc_window()
    if window is None:
        return {"error": "RenderDoc window not found. Is qrenderdoc.exe running with a .rdc open?"}

    result: dict[str, Any] = {
        "eid": None,
        "action_name": None,
        "hover": None,
        "right_click": None,
        "rt_name": None,
        "rt_resolution": None,
        "rt_format": None,
    }

    def _scan(control, depth=0):
        if depth > 16:
            return
        try:
            ctype = control.ControlTypeName
            name = control.Name or ""

            # TreeItem: 找有焦点的
            if ctype == "TreeItemControl" and name and result["eid"] is None:
                try:
                    if control.HasKeyboardFocus:
                        result["action_name"] = name
                        parent = control.GetParentControl()
                        if parent:
                            siblings = list(parent.GetChildren())
                            found = False
                            for sib in siblings:
                                if found:
                                    sib_name = sib.Name or ""
                                    try:
                                        result["eid"] = int(sib_name)
                                    except ValueError:
                                        pass
                                    break
                                if sib.Name == name:
                                    found = True
                except Exception:
                    pass

            # TextControl: 解析状态文本
            if ctype == "TextControl" and name:
                if name.startswith("Hover -"):
                    result["hover"] = _parse_hover_text(name)
                elif name.startswith("Right click -"):
                    result["right_click"] = _parse_right_click_text(name)
                elif "mips" in name and "x" in name:
                    result["rt_resolution"] = name.split("-")[0].strip()
                elif any(k in name for k in ("_UNORM", "_UINT", "_FLOAT", "_TYPELESS")):
                    result["rt_format"] = name.strip()
                elif any(k in name for k in ("Swapchain", "RenderTarget", "RTPool")):
                    result["rt_name"] = name.split("-")[0].strip()

            for child in control.GetChildren():
                _scan(child, depth + 1)
        except Exception:
            pass

    _scan(window)

    # 清理 None 值
    return {k: v for k, v in result.items() if v is not None}


def read_gui_eid() -> dict[str, Any]:
    """只读 eid + action_name，比 read_renderdoc_gui_state 快。"""
    window = _find_renderdoc_window()
    if window is None:
        return {"error": "RenderDoc window not found."}

    result: dict[str, Any] = {"eid": None, "action_name": None}

    def _scan(c, d=0):
        if d > 16 or result["eid"] is not None:
            return
        try:
            if c.ControlTypeName == "TreeItemControl":
                name = c.Name or ""
                if name and c.HasKeyboardFocus:
                    result["action_name"] = name
                    parent = c.GetParentControl()
                    if parent:
                        sibs = list(parent.GetChildren())
                        found = False
                        for s in sibs:
                            if found:
                                try:
                                    result["eid"] = int(s.Name or "")
                                except ValueError:
                                    pass
                                return
                            if s.Name == name:
                                found = True
            for child in c.GetChildren():
                _scan(child, d + 1)
        except Exception:
            pass

    _scan(window)
    return {k: v for k, v in result.items() if v is not None}


def read_gui_pixel() -> dict[str, Any]:
    """只读 hover/right-click 像素信息，比完整读取快。"""
    window = _find_renderdoc_window()
    if window is None:
        return {"error": "RenderDoc window not found."}

    result: dict[str, Any] = {"hover": None, "right_click": None}

    def _scan(c, d=0):
        if d > 16 or (result["hover"] is not None and result["right_click"] is not None):
            return
        try:
            if c.ControlTypeName == "TextControl":
                name = c.Name or ""
                if name.startswith("Hover -") and result["hover"] is None:
                    result["hover"] = _parse_hover_text(name)
                elif name.startswith("Right click -") and result["right_click"] is None:
                    result["right_click"] = _parse_right_click_text(name)
            for child in c.GetChildren():
                _scan(child, d + 1)
        except Exception:
            pass

    _scan(window)
    return {k: v for k, v in result.items() if v is not None}


# ---------------------------------------------------------------------------
# MCP tool registration
# ---------------------------------------------------------------------------


def register(mcp) -> None:  # noqa: ANN001
    """Register GUI-state tools onto a FastMCP instance."""

    @mcp.tool()
    def get_renderdoc_gui_state() -> dict[str, Any]:
        """
        Read the FULL state of the RenderDoc GUI (eid + pixel + RT info).

        Reads everything via Windows UI Automation: the currently selected
        action's event id, the pixel under the mouse, the last right-clicked
        pixel's RGBA, the current render target. Slower than the focused
        helpers below (~500-1000ms). Use the focused helpers when you only
        need one piece of info.

        Requires qrenderdoc.exe to be running with a capture open.
        """
        return read_renderdoc_gui_state()

    @mcp.tool()
    def get_renderdoc_selected_eid() -> dict[str, Any]:
        """
        Read ONLY the currently selected action's eid from RenderDoc's
        Event Browser. Faster than ``get_renderdoc_gui_state`` (~300-700ms).

        Returns ``{"eid": int, "action_name": str}`` or ``{"error": "..."}``.
        """
        return read_gui_eid()

    @mcp.tool()
    def get_renderdoc_pixel() -> dict[str, Any]:
        """
        Read ONLY the Texture Viewer's hover/right-click pixel info.
        Faster than ``get_renderdoc_gui_state`` (~200-400ms).

        Returns ``{"hover": {pixel, uv}, "right_click": {pixel, rgba}}``.
        Either field may be missing if user hasn't hovered/right-clicked.
        """
        return read_gui_pixel()
