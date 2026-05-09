"""
Shader introspection MCP tools.

Provides disassembly (DXBC / DXIL / SPIR-V / ...) and reflection info for
shader resources listed by ``list_resources("shader")``.

Implementation note (RenderDoc 1.43):
    The previous version called ``controller.GetShader(rid)`` with one arg —
    the real signature is ``GetShader(pipeline, shader, entry)`` and it
    returns a ``ShaderReflection`` (not a ``Shader`` object). To get the
    disassembly text you have to take a second hop through
    ``DisassembleShader(pipeline, refl, target)``, where ``target`` comes
    from ``GetDisassemblyTargets(False)``.
"""

from __future__ import annotations

import logging
from typing import Any

from ..rd_utils import resolve_resource_id
from ..session import NoCaptureError, session

log = logging.getLogger(__name__)


def _enum_name(v: Any) -> str:
    if v is None:
        return ""
    return str(getattr(v, "name", None) or v)


def _signature_summary(sigs: Any) -> list[dict[str, Any]]:
    """Compact list of input/output signature elements."""
    out: list[dict[str, Any]] = []
    for s in sigs or []:
        out.append({
            "varName": str(getattr(s, "varName", "") or ""),
            "semanticName": str(getattr(s, "semanticName", "") or ""),
            "semanticIdxName": str(getattr(s, "semanticIdxName", "") or ""),
            "regIndex": int(getattr(s, "regIndex", 0)),
            "compCount": int(getattr(s, "compCount", 0)),
            "compType": _enum_name(getattr(s, "compType", None)),
        })
    return out


def _constant_block_summary(blocks: Any) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for cb in blocks or []:
        out.append({
            "name": str(getattr(cb, "name", "") or ""),
            "byteSize": int(getattr(cb, "byteSize", 0)),
            "bufferBacked": bool(getattr(cb, "bufferBacked", True)),
            "variableCount": len(getattr(cb, "variables", []) or []),
        })
    return out


def _resource_binding_summary(resources: Any) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for r in resources or []:
        out.append({
            "name": str(getattr(r, "name", "") or ""),
            "fixedBindNumber": int(getattr(r, "fixedBindNumber", 0)),
            "fixedBindSetOrSpace": int(getattr(r, "fixedBindSetOrSpace", 0)),
            "textureType": _enum_name(getattr(r, "textureType", None)),
        })
    return out


def register(mcp) -> None:  # noqa: ANN001
    """Register shader tools onto a FastMCP instance."""

    @mcp.tool()
    def get_shader(
        rid: int,
        entry_index: int = 0,
        target: str | None = None,
    ) -> dict[str, Any]:
        """
        Get shader reflection + disassembly for a shader resource.

        Internally:
            1. ``GetShaderEntryPoints(rid)`` to find entry points
               (most APIs only have one).
            2. ``GetShader(Null, rid, entry)`` to get the ``ShaderReflection``.
            3. ``DisassembleShader(Null, refl, target)`` to get assembly text.

        Args:
            rid: Resource id of the shader (from ``list_resources("shader")``).
            entry_index: Which entry point to use when the shader has multiple
                (rare; default 0).
            target: Disassembly target name. Pass an empty string or omit for
                the API-native default (DXBC/DXIL/SPIR-V); use one of the
                ``additionalDisassemblyTargets`` values returned by a previous
                call to switch to a hardware-specific ISA, etc.

        Returns:
            Dict with shader metadata + ``disassembly`` text.
        """
        try:
            _, controller, _ = session().require_open()
        except NoCaptureError as e:
            raise RuntimeError(str(e)) from e

        import renderdoc as rd  # noqa: PLC0415

        rid_int = int(rid)
        null_pipeline = rd.ResourceId.Null()

        # int -> ResourceId object (binding requires the real opaque id)
        try:
            rid_obj = resolve_resource_id(controller, rid_int)
        except Exception as e:  # noqa: BLE001
            raise RuntimeError(str(e)) from e

        # ---- Step 1: entry points ----
        try:
            entries = controller.GetShaderEntryPoints(rid_obj)
        except Exception as e:  # noqa: BLE001
            raise RuntimeError(
                f"GetShaderEntryPoints failed for rid={rid_int}: {e}"
            ) from e
        if not entries:
            raise RuntimeError(
                f"No entry points returned for rid={rid_int} — "
                "is this really a shader resource?"
            )

        entry_index = max(0, int(entry_index))
        if entry_index >= len(entries):
            raise RuntimeError(
                f"entry_index={entry_index} out of range "
                f"(shader has {len(entries)} entry points)"
            )
        entry = entries[entry_index]

        # ---- Step 2: reflection ----
        try:
            refl = controller.GetShader(null_pipeline, rid_obj, entry)
        except Exception as e:  # noqa: BLE001
            raise RuntimeError(f"GetShader failed for rid={rid_int}: {e}") from e
        if refl is None:
            raise RuntimeError(
                f"GetShader returned None for rid={rid_int} (no reflection data)"
            )

        # ---- Step 3: disassembly ----
        try:
            targets = controller.GetDisassemblyTargets(False) or []
        except Exception:  # noqa: BLE001
            targets = []
        target_name = target if target is not None else ""
        if target_name and target_name not in targets:
            raise RuntimeError(
                f"target {target_name!r} is not among available "
                f"disassembly targets: {list(targets)}"
            )

        disasm = ""
        try:
            disasm = str(controller.DisassembleShader(null_pipeline, refl, target_name))
        except Exception as e:  # noqa: BLE001
            log.exception("DisassembleShader failed for rid=%s", rid_int)
            disasm = f"<DisassembleShader failed: {e}>"

        # ---- compose result ----
        raw_bytes = getattr(refl, "rawBytes", None)
        result: dict[str, Any] = {
            "resourceId": rid_int,
            "entryPoint": str(getattr(entry, "name", "") or ""),
            "stage": _enum_name(getattr(entry, "stage", None)),
            "encoding": _enum_name(getattr(refl, "encoding", None)),
            "byteCodeSize": len(raw_bytes) if raw_bytes is not None else 0,
            "debugInfoAvailable": bool(getattr(refl, "debugInfo", None)),
            "disassemblyTarget": target_name or (targets[0] if targets else ""),
            "additionalDisassemblyTargets": list(targets[1:]) if len(targets) > 1 else [],
            "disassembly": disasm,
            "constantBlocks": _constant_block_summary(getattr(refl, "constantBlocks", None)),
            "readOnlyResources": _resource_binding_summary(getattr(refl, "readOnlyResources", None)),
            "readWriteResources": _resource_binding_summary(getattr(refl, "readWriteResources", None)),
            "inputSignature": _signature_summary(getattr(refl, "inputSignature", None)),
            "outputSignature": _signature_summary(getattr(refl, "outputSignature", None)),
        }
        if len(entries) > 1:
            result["totalEntryPoints"] = len(entries)
            result["allEntryPoints"] = [
                {"name": str(getattr(e, "name", "")), "stage": _enum_name(getattr(e, "stage", None))}
                for e in entries
            ]

        return result
