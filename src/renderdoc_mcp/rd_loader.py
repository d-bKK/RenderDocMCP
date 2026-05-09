"""
RenderDoc Python module loader.

加载顺序（自上而下，先命中先用）：

1. **调用方显式传入** ``release_dir=`` 参数。
2. **环境变量** ``RENDERDOC_RELEASE_DIR``（开发态覆盖用，例如指向你本地新编译的版本）。
3. **vendored 目录** ``src/renderdoc_mcp/_vendor/``，仓库自带，**默认走这里**。

vendored 目录的布局是"扁平"的（不再有 ``pymodules`` 子目录）：

    src/renderdoc_mcp/_vendor/
        renderdoc.pyd          # Python C 扩展
        renderdoc.dll          # 主库
        dbghelp.dll            # symbol 解析
        d3dcompiler_47.dll     # DXBC 反汇编 / shader 编译

外部 ``RENDERDOC_RELEASE_DIR`` 仍按 RenderDoc 原始 Release 目录的布局来读
（``renderdoc.dll`` 在根，``renderdoc.pyd`` 在 ``pymodules/`` 子目录），
方便指向自编译输出 ``x64\\Release``。

关键约束：

* ``renderdoc.pyd`` 是 C 扩展，**强绑定 CPython 3.11 ABI**。当前进程必须是
  64-bit Python 3.11.x，否则 ``import`` 时会抛 ``ImportError`` / ``OSError``。
* ``renderdoc.dll`` 必须能被 Windows 加载器找到。Python 3.8+ 默认不再使用
  ``PATH`` 解析 DLL，所以我们用 :func:`os.add_dll_directory` 显式加。
"""

from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import Final

_LOADED: bool = False
_RESOLVED_DLL_DIR: Path | None = None
_RESOLVED_PYD_DIR: Path | None = None

#: 当前 RenderDoc 1.43 / pymodules 绑定的 CPython 版本（major, minor）。
REQUIRED_PYTHON: Final[tuple[int, int]] = (3, 11)

#: 仓库自带的 vendored 二进制目录（与本文件同级的 _vendor 目录）。
_VENDOR_DIR: Final[Path] = Path(__file__).resolve().parent / "_vendor"


class RenderDocLoadError(RuntimeError):
    """``import renderdoc`` 失败时抛出，附带可操作的诊断信息。"""


def _check_python_version() -> None:
    if sys.version_info[:2] != REQUIRED_PYTHON:
        raise RenderDocLoadError(
            f"renderdoc.pyd requires CPython {REQUIRED_PYTHON[0]}.{REQUIRED_PYTHON[1]}.x, "
            f"current interpreter is {sys.version.split()[0]} at {sys.executable}. "
            f"Create a venv with Python {REQUIRED_PYTHON[0]}.{REQUIRED_PYTHON[1]} "
            f"(e.g. `py -3.11 -m venv .venv`)."
        )


def _resolve_paths(
    release_dir: str | os.PathLike[str] | None,
) -> tuple[Path, Path]:
    """
    根据 vendored / env var / 显式参数，返回 (dll 所在目录, pyd 所在目录)。

    两个目录可能相同（vendored 扁平布局）也可能不同（外部 Release 布局：
    pyd 在 ``pymodules/`` 子目录里）。
    """
    # 优先级 1：调用方显式传入
    if release_dir is not None:
        return _resolve_external_release(Path(release_dir).expanduser().resolve())

    # 优先级 2：环境变量（开发态覆盖）
    env = os.environ.get("RENDERDOC_RELEASE_DIR", "").strip()
    if env:
        return _resolve_external_release(Path(env).expanduser().resolve())

    # 优先级 3：仓库自带 vendored
    pyd = _VENDOR_DIR / "renderdoc.pyd"
    dll = _VENDOR_DIR / "renderdoc.dll"
    if pyd.is_file() and dll.is_file():
        return _VENDOR_DIR, _VENDOR_DIR

    raise RenderDocLoadError(
        "Cannot locate renderdoc binaries. Tried (in order):\n"
        f"  1. release_dir argument: <not provided>\n"
        f"  2. RENDERDOC_RELEASE_DIR env var: <not set>\n"
        f"  3. vendored dir: {_VENDOR_DIR} (missing renderdoc.pyd / .dll)\n"
        "Either drop the binaries into the vendored dir, or set "
        "RENDERDOC_RELEASE_DIR to a valid Release build."
    )


def _resolve_external_release(rd_dir: Path) -> tuple[Path, Path]:
    """处理外部 Release 目录（pyd 在 pymodules/ 子目录里）。"""
    if not rd_dir.is_dir():
        raise RenderDocLoadError(f"RenderDoc release dir does not exist: {rd_dir}")

    pyd = rd_dir / "pymodules" / "renderdoc.pyd"
    dll = rd_dir / "renderdoc.dll"
    if not pyd.is_file():
        raise RenderDocLoadError(f"renderdoc.pyd not found at {pyd}")
    if not dll.is_file():
        raise RenderDocLoadError(f"renderdoc.dll not found at {dll}")
    return rd_dir, pyd.parent


def setup_renderdoc(release_dir: str | os.PathLike[str] | None = None) -> Path:
    """
    Make ``renderdoc`` importable.

    Parameters
    ----------
    release_dir:
        可选。如果提供，按 RenderDoc Release 目录布局解析（``renderdoc.dll``
        在根，``pymodules/renderdoc.pyd``）。如果为 ``None``，按
        env var → vendored 的顺序自动定位。

    Returns
    -------
    Path
        实际用于加载 DLL 的目录（用于日志展示）。

    Raises
    ------
    RenderDocLoadError
        加载失败，消息会列出所有尝试过的路径。
    """
    global _LOADED, _RESOLVED_DLL_DIR, _RESOLVED_PYD_DIR

    if _LOADED:
        assert _RESOLVED_DLL_DIR is not None
        return _RESOLVED_DLL_DIR

    _check_python_version()

    dll_dir, pyd_dir = _resolve_paths(release_dir)

    # 1) DLL 搜索目录：保证 renderdoc.pyd -> renderdoc.dll 等链接成功。
    #    Python 3.8+ 必须显式声明，PATH 不再被 LoadLibrary 信任。
    os.add_dll_directory(str(dll_dir))

    # 2) sys.path：让 `import renderdoc` 能找到 .pyd。
    if str(pyd_dir) not in sys.path:
        sys.path.insert(0, str(pyd_dir))

    _RESOLVED_DLL_DIR = dll_dir
    _RESOLVED_PYD_DIR = pyd_dir
    _LOADED = True
    return dll_dir


def get_release_dir() -> Path:
    """返回最近一次 ``setup_renderdoc()`` 实际用到的 DLL 目录。"""
    if _RESOLVED_DLL_DIR is None:
        raise RenderDocLoadError("setup_renderdoc() has not been called yet.")
    return _RESOLVED_DLL_DIR
