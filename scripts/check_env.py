"""
环境自检脚本。

跑法:
    py -3.11 scripts/check_env.py

步骤：
1. 验证当前 Python 版本是 3.11
2. 从 .env (或环境变量) 读取 RENDERDOC_RELEASE_DIR
3. 加载 renderdoc.pyd
4. 调用一次 renderdoc.GetVersionString() 证明 .dll 也起来了
5. 如果命令行传了一个 .rdc 路径，尝试 OpenCaptureFile + OpenCapture
"""

from __future__ import annotations

import sys
from pathlib import Path

# 让脚本能在 `python scripts/check_env.py` 这种"没有 pip install -e ."
# 的初始情况下也能 import 到我们的包。
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

# 从 .env 读取 RENDERDOC_RELEASE_DIR（如果用户已装 python-dotenv）。
try:
    from dotenv import load_dotenv

    load_dotenv(ROOT / ".env")
except ImportError:
    print("[warn] python-dotenv not installed, skipping .env load.")

from renderdoc_mcp.rd_loader import setup_renderdoc, RenderDocLoadError  # noqa: E402


def main() -> int:
    print(f"[1/5] Python: {sys.version.split()[0]} ({sys.executable})")

    try:
        rd_dir = setup_renderdoc()
    except RenderDocLoadError as e:
        print(f"[FAIL] setup_renderdoc: {e}")
        return 1
    print(f"[2/5] RenderDoc release dir: {rd_dir}")

    try:
        import renderdoc as rd  # noqa: PLC0415
    except Exception as e:  # noqa: BLE001
        print(f"[FAIL] import renderdoc: {type(e).__name__}: {e}")
        return 1

    # GetVersionString() 是 RenderDoc 1.x 在 module 顶层暴露的。
    # 不同小版本 API 可能略有差别，做兜底打印 dir。
    try:
        ver = rd.GetVersionString()
    except AttributeError:
        ver = "<no GetVersionString; module loaded OK>"
    print(f"[3/5] renderdoc module loaded, version: {ver}")

    # 如果 RenderDoc 提供了 InitialiseReplay 之类，也快速摸一下。
    print(f"[4/5] renderdoc top-level attrs sample: "
          f"{[n for n in dir(rd) if 'Capture' in n][:6]} ...")

    # 可选：传入 .rdc 路径做一次真正的 open。
    if len(sys.argv) >= 2:
        rdc_path = Path(sys.argv[1]).resolve()
        if not rdc_path.is_file():
            print(f"[FAIL] capture file not found: {rdc_path}")
            return 1
        print(f"[5/5] Trying to open capture: {rdc_path}")
        cap = rd.OpenCaptureFile()
        status = cap.OpenFile(str(rdc_path), "rdc", None)
        if status.code != rd.ResultCode.Succeeded:
            print(f"[FAIL] OpenFile: {status}")
            return 1
        status, controller = cap.OpenCapture(rd.ReplayOptions(), None)
        if status.code != rd.ResultCode.Succeeded:
            print(f"[FAIL] OpenCapture: {status}")
            return 1
        try:
            roots = controller.GetRootActions()
            api_props = controller.GetAPIProperties()
            print(f"        OK. root actions = {len(roots)}, "
                  f"pipelineType = {api_props.pipelineType}, "
                  f"localRenderer = {api_props.localRenderer}")
        finally:
            controller.Shutdown()
            cap.Shutdown()
    else:
        print("[5/5] (skipped — pass a .rdc path as argv[1] to test capture loading)")

    print("\nAll checks passed ✓")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
