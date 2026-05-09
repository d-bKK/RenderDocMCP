"""
MCP server entry point.

Run with::

    renderdoc-mcp                           # after `pip install -e .`
    python -m renderdoc_mcp.server          # equivalent

Transport is **stdio** (the default for local MCP clients like CodeMaker /
Claude Desktop). Critically, this means **stdout belongs to JSON-RPC**:
no print/log may go there or the client will disconnect.
We therefore:

* Configure the root logger to write to ``stderr`` only.
* Forbid ``print()`` in tool implementations (use ``logging`` instead).
"""

from __future__ import annotations

import logging
import os
import sys
from pathlib import Path


def _configure_logging() -> None:
    level_name = os.environ.get("RENDERDOC_MCP_LOG_LEVEL", "INFO").upper()
    level = getattr(logging, level_name, logging.INFO)
    root = logging.getLogger()
    # Remove anything that may have been preconfigured to stdout.
    for h in list(root.handlers):
        root.removeHandler(h)
    handler = logging.StreamHandler(stream=sys.stderr)
    handler.setFormatter(
        logging.Formatter("%(asctime)s [%(levelname)s] %(name)s: %(message)s")
    )
    root.addHandler(handler)
    root.setLevel(level)


def _load_env_file() -> None:
    """Load ``.env`` from the project root (next to pyproject.toml)."""
    try:
        from dotenv import load_dotenv  # noqa: PLC0415
    except ImportError:
        return
    # When installed, __file__ is in site-packages; we still try CWD's .env.
    for candidate in (
        Path.cwd() / ".env",
        Path(__file__).resolve().parent.parent.parent / ".env",
    ):
        if candidate.is_file():
            load_dotenv(candidate)
            logging.getLogger(__name__).info("loaded env file: %s", candidate)
            break


def _build_server():  # noqa: ANN202 -- FastMCP type kept opaque
    from mcp.server.fastmcp import FastMCP  # noqa: PLC0415

    from .rd_loader import setup_renderdoc  # noqa: PLC0415
    from .tools import register_all  # noqa: PLC0415

    rd_dir = setup_renderdoc()
    log = logging.getLogger(__name__)
    log.info("renderdoc loaded from %s", rd_dir)

    # Importing renderdoc here just to log the version (and prove it works
    # at startup, not on first tool call).
    import renderdoc as rd  # noqa: PLC0415

    log.info("renderdoc.pyd version: %s", rd.GetVersionString())

    mcp = FastMCP("renderdoc")
    register_all(mcp)
    return mcp


def main() -> None:
    """Console-script entry point (declared in pyproject.toml)."""
    _configure_logging()
    _load_env_file()
    mcp = _build_server()
    # FastMCP.run() defaults to stdio. Explicit for clarity.
    mcp.run(transport="stdio")


if __name__ == "__main__":
    main()
