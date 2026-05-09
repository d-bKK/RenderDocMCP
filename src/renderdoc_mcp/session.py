"""
Capture session lifecycle.

设计决策（与用户确认）：
* 同一时间只持有一个 capture（单例），打开新文件会先关旧文件。
* 关闭时严格 ``controller.Shutdown()`` 后再 ``cap.Shutdown()``，
  顺序反了 RenderDoc 内部会断言。
* 状态查询/操作都通过 :func:`require_open` 拿 (cap, controller)，
  没有 capture 时直接抛 :class:`NoCaptureError`，
  让上层 MCP tool 反馈给 AI 客户端友好的错误。

线程模型：
* RenderDoc 内部有自己的 replay thread，但 Python 绑定层把所有
  ``IReplayController`` 调用都做成了同步阻塞，调用者侧不需要关心线程。
* 我们 MCP 这一侧也按同步逻辑写——FastMCP 在每个 tool 调用前后会
  自己 schedule 到 event loop 的 default executor，避免阻塞协程。
"""

from __future__ import annotations

import logging
import threading
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    # 只有类型检查时假装 import，避免在 setup_renderdoc() 之前
    # 触发真正的 ``import renderdoc``。
    import renderdoc as rd  # type: ignore[import-not-found]

log = logging.getLogger(__name__)


class NoCaptureError(RuntimeError):
    """No capture is currently open."""


class CaptureOpenError(RuntimeError):
    """Failed to open a capture file (delegate the renderdoc status)."""


class _Session:
    """Module-private singleton state."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._cap: Any = None              # rd.ICaptureFile
        self._controller: Any = None       # rd.IReplayController
        self._path: Path | None = None

    # ---- mutators ----------------------------------------------------------

    def open(self, path: str | Path) -> tuple[Any, Any, Path]:
        """Open ``path``. Closes any currently open capture first."""
        import renderdoc as rd  # noqa: PLC0415  -- lazy, after setup_renderdoc()

        path = Path(path).expanduser().resolve()
        if not path.is_file():
            raise CaptureOpenError(f"capture file not found: {path}")

        with self._lock:
            self.close()  # idempotent

            cap = rd.OpenCaptureFile()
            status = cap.OpenFile(str(path), "rdc", None)
            if not _result_ok(status):
                cap.Shutdown()
                raise CaptureOpenError(f"OpenFile failed: {_result_str(status)}")

            status, controller = cap.OpenCapture(rd.ReplayOptions(), None)
            if not _result_ok(status):
                cap.Shutdown()
                raise CaptureOpenError(f"OpenCapture failed: {_result_str(status)}")

            self._cap = cap
            self._controller = controller
            self._path = path
            log.info("capture opened: %s", path)
            return cap, controller, path

    def close(self) -> None:
        """Tear down current capture if any. Safe to call when nothing open."""
        with self._lock:
            if self._controller is not None:
                try:
                    self._controller.Shutdown()
                except Exception:  # noqa: BLE001
                    log.exception("controller.Shutdown raised; continuing")
                self._controller = None
            if self._cap is not None:
                try:
                    self._cap.Shutdown()
                except Exception:  # noqa: BLE001
                    log.exception("cap.Shutdown raised; continuing")
                self._cap = None
            if self._path is not None:
                log.info("capture closed: %s", self._path)
                self._path = None

    # ---- accessors ---------------------------------------------------------

    @property
    def is_open(self) -> bool:
        return self._controller is not None

    @property
    def path(self) -> Path | None:
        return self._path

    def require_open(self) -> tuple[Any, Any, Path]:
        """Return (cap, controller, path) or raise :class:`NoCaptureError`."""
        with self._lock:
            if self._controller is None or self._cap is None or self._path is None:
                raise NoCaptureError(
                    "No capture is open. Call `open_capture(path)` first."
                )
            return self._cap, self._controller, self._path


# ---------------------------------------------------------------------------
# Helpers around renderdoc.ResultDetails / ResultCode (their shape varies a
# little between minor versions; we centralise the compatibility here).
# ---------------------------------------------------------------------------


def _result_ok(status: Any) -> bool:
    import renderdoc as rd  # noqa: PLC0415

    code = getattr(status, "code", status)
    return code == rd.ResultCode.Succeeded


def _result_str(status: Any) -> str:
    code = getattr(status, "code", status)
    msg = getattr(status, "message", "")
    return f"{code}{f' — {msg}' if msg else ''}"


# Module-level singleton accessor.
_SESSION = _Session()


def session() -> _Session:
    """Get the global single-capture session."""
    return _SESSION
