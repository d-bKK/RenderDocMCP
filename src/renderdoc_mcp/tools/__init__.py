"""MCP tools, grouped by domain. Each module exposes a ``register(mcp)`` callable."""

from . import action, capture, gui_state, pipeline, render_pass, resource, shader

__all__ = [
    "action",
    "capture",
    "gui_state",
    "pipeline",
    "render_pass",
    "resource",
    "shader",
]


def register_all(mcp) -> None:  # noqa: ANN001 -- FastMCP type, kept loose to avoid import cycle
    """Register every tool group's @mcp.tool() functions on the given server."""
    capture.register(mcp)
    action.register(mcp)
    pipeline.register(mcp)
    resource.register(mcp)
    shader.register(mcp)
    render_pass.register(mcp)
    gui_state.register(mcp)
