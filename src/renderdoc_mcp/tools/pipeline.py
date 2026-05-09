"""
Pipeline state introspection MCP tools.

These tools require ``SetFrameEvent``, so they trigger a replay step.
Each call captures the full GPU pipeline state (shaders, constants, SRVs,
UAVs, output merger, rasterizer, and input assembler) at a given action.

Concepts:
* ``get_pipeline_state(eid)`` replays to that event id and reads back
  every graphics/compute pipeline stage the hardware was configured with.

Implementation note (RenderDoc 1.43):
    The previous version of this file called ``state.GetVertexShader()`` /
    ``GetPixelShader()`` / ``GetOutputMerger()`` etc. — those methods do **not
    exist** on ``rd.PipeState`` in 1.43 and any call would raise
    AttributeError. The unified API actually exposed is::

        state.GetShader(stage)              -> ResourceId
        state.GetShaderEntryPoint(stage)    -> str
        state.GetShaderReflection(stage)    -> ShaderReflection
        state.GetConstantBlocks(stage)      -> List[UsedDescriptor]
        state.GetReadOnlyResources(stage)   -> List[UsedDescriptor]
        state.GetReadWriteResources(stage)  -> List[UsedDescriptor]
        state.GetSamplers(stage)            -> List[UsedDescriptor]
        state.GetOutputTargets()            -> List[Descriptor]
        state.GetDepthTarget()              -> Descriptor
        state.GetColorBlends()              -> List[ColorBlend]
        state.GetVBuffers()                 -> List[BoundVBuffer]
        state.GetIBuffer()                  -> BoundVBuffer
        state.GetVertexInputs()             -> List[VertexInputAttribute]
        state.GetViewport(idx)              -> Viewport
        state.GetScissor(idx)               -> Scissor
        state.GetPrimitiveTopology()        -> Topology

    API-specific state (D3D11 fillMode/cullMode, Vulkan dynamic state, etc.)
    is **not** exposed on ``PipeState``. To get those you need
    ``controller.GetD3D11PipelineState()`` / ``GetVulkanPipelineState()`` /
    ``GetD3D12PipelineState()`` / ``GetGLPipelineState()``. We deliberately
    skip those for now to keep this tool API-agnostic.
"""

from __future__ import annotations

import logging
from typing import Any

from ..session import NoCaptureError, session

log = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Stage table — single source of truth, reused across all helpers.
# ---------------------------------------------------------------------------


def _stage_table() -> list[tuple[str, Any]]:
    import renderdoc as rd  # noqa: PLC0415

    return [
        ("VS", rd.ShaderStage.Vertex),
        ("HS", rd.ShaderStage.Hull),
        ("DS", rd.ShaderStage.Domain),
        ("GS", rd.ShaderStage.Geometry),
        ("PS", rd.ShaderStage.Pixel),
        ("CS", rd.ShaderStage.Compute),
    ]


# ---------------------------------------------------------------------------
# Serialisation helpers — all return plain dicts, never leak SWIG objects.
# ---------------------------------------------------------------------------


def _safe_int(v: Any, default: int = 0) -> int:
    try:
        return int(v)
    except (TypeError, ValueError):
        return default


def _decode_descriptor(desc: Any) -> dict[str, Any]:
    """Generic ``Descriptor`` (used for RTs, SRVs, UAVs, CBVs, samplers)."""
    return {
        "resourceId": _safe_int(getattr(desc, "resource", 0)),
        "type": str(getattr(desc, "type", "") or ""),
        "format": _format_name(getattr(desc, "format", None)),
        "firstMip": _safe_int(getattr(desc, "firstMip", 0)),
        "numMips": _safe_int(getattr(desc, "numMips", 0)),
        "firstSlice": _safe_int(getattr(desc, "firstSlice", 0)),
        "numSlices": _safe_int(getattr(desc, "numSlices", 0)),
        "byteOffset": _safe_int(getattr(desc, "byteOffset", 0)),
        "byteSize": _safe_int(getattr(desc, "byteSize", 0)),
        "elementByteSize": _safe_int(getattr(desc, "elementByteSize", 0)),
    }


def _format_name(fmt_obj: Any) -> str:
    if fmt_obj is None:
        return ""
    name_attr = getattr(fmt_obj, "Name", None)
    if callable(name_attr):
        try:
            return str(name_attr())
        except Exception:  # noqa: BLE001
            return ""
    if name_attr:
        return str(name_attr)
    return ""


def _decode_used_descriptor(ud: Any) -> dict[str, Any]:
    """``UsedDescriptor`` wraps either ``descriptor`` (resource) or ``sampler``.

    For uniformity we pull out whichever is non-empty and stamp it with the
    binding location info (``access``).
    """
    out: dict[str, Any] = {}

    desc = getattr(ud, "descriptor", None)
    if desc is not None and _safe_int(getattr(desc, "resource", 0)):
        out.update(_decode_descriptor(desc))
    else:
        # Sampler-only descriptors carry data on .sampler instead.
        sampler = getattr(ud, "sampler", None)
        if sampler is not None:
            out["samplerSlot"] = True
            # Sampler descriptors don't have a resource id, but may carry filter
            # state — keep it as a string blob to avoid pulling another schema.
            out["samplerInfo"] = str(sampler)[:200]

    access = getattr(ud, "access", None)
    if access is not None:
        # ``access`` (DescriptorAccess) gives us slot / space / arrayElement /
        # stage. It's a struct; pull the common fields if present.
        for k in ("type", "stage", "index", "arrayElement", "byteOffset", "byteSize", "descriptorStore"):
            v = getattr(access, k, None)
            if v is not None:
                try:
                    out[f"access_{k}"] = int(v) if isinstance(v, (int, bool)) else str(v)
                except (TypeError, ValueError):
                    out[f"access_{k}"] = str(v)

    return out


def _decode_vertex_buffer(b: Any) -> dict[str, Any]:
    """``BoundVBuffer`` — note this type still uses ``resourceId``, not ``resource``."""
    return {
        "resourceId": _safe_int(getattr(b, "resourceId", 0)),
        "byteStride": _safe_int(getattr(b, "byteStride", 0)),
        "byteOffset": _safe_int(getattr(b, "byteOffset", 0)),
        "byteSize": _safe_int(getattr(b, "byteSize", 0)),
    }


def _decode_index_buffer(b: Any) -> dict[str, Any] | None:
    if b is None:
        return None
    rid = _safe_int(getattr(b, "resourceId", 0))
    if rid == 0:
        return None
    return _decode_vertex_buffer(b)


def _decode_vertex_input(v: Any) -> dict[str, Any]:
    return {
        "name": str(getattr(v, "name", "") or ""),
        "vertexBuffer": _safe_int(getattr(v, "vertexBuffer", 0)),
        "byteOffset": _safe_int(getattr(v, "byteOffset", 0)),
        "format": _format_name(getattr(v, "format", None)),
        "perInstance": bool(getattr(v, "perInstance", False)),
        "instanceRate": _safe_int(getattr(v, "instanceRate", 0)),
        "used": bool(getattr(v, "used", True)),
    }


def _decode_viewport(vp: Any) -> dict[str, Any]:
    return {
        "x": float(getattr(vp, "x", 0.0)),
        "y": float(getattr(vp, "y", 0.0)),
        "width": float(getattr(vp, "width", 0.0)),
        "height": float(getattr(vp, "height", 0.0)),
        "minDepth": float(getattr(vp, "minDepth", 0.0)),
        "maxDepth": float(getattr(vp, "maxDepth", 1.0)),
        "enabled": bool(getattr(vp, "enabled", True)),
    }


def _decode_scissor(sc: Any) -> dict[str, Any]:
    return {
        "x": _safe_int(getattr(sc, "x", 0)),
        "y": _safe_int(getattr(sc, "y", 0)),
        "width": _safe_int(getattr(sc, "width", 0)),
        "height": _safe_int(getattr(sc, "height", 0)),
        "enabled": bool(getattr(sc, "enabled", True)),
    }


def _decode_color_blend(cb: Any) -> dict[str, Any]:
    out: dict[str, Any] = {
        "enabled": bool(getattr(cb, "enabled", False)),
        "writeMask": _safe_int(getattr(cb, "writeMask", 0xFF)),
        "logicOperationEnabled": bool(getattr(cb, "logicOperationEnabled", False)),
    }
    color_blend = getattr(cb, "colorBlend", None)
    if color_blend is not None:
        out["colorBlend"] = {
            "source": str(getattr(color_blend, "source", "")),
            "destination": str(getattr(color_blend, "destination", "")),
            "operation": str(getattr(color_blend, "operation", "")),
        }
    alpha_blend = getattr(cb, "alphaBlend", None)
    if alpha_blend is not None:
        out["alphaBlend"] = {
            "source": str(getattr(alpha_blend, "source", "")),
            "destination": str(getattr(alpha_blend, "destination", "")),
            "operation": str(getattr(alpha_blend, "operation", "")),
        }
    return out


# ---------------------------------------------------------------------------
# Per-stage shader info
# ---------------------------------------------------------------------------


def _decode_stage(state: Any, stage_name: str, stage_enum: Any) -> dict[str, Any] | None:
    """Returns a per-stage dict, or ``None`` if no shader is bound at this stage."""
    try:
        rid = _safe_int(state.GetShader(stage_enum))
    except Exception:  # noqa: BLE001
        return None
    if rid == 0:
        return None  # nothing bound at this stage

    out: dict[str, Any] = {"resourceId": rid}

    try:
        out["entryPoint"] = str(state.GetShaderEntryPoint(stage_enum) or "")
    except Exception:  # noqa: BLE001
        pass

    # Reflection (constants schema, declared resources). May be None for
    # captures without debug info.
    try:
        refl = state.GetShaderReflection(stage_enum)
    except Exception:  # noqa: BLE001
        refl = None
    if refl is not None:
        out["debugInfoAvailable"] = bool(getattr(refl, "debugInfo", None))

    # Constant blocks bound at this stage (cbuffers).
    try:
        constants = state.GetConstantBlocks(stage_enum)
    except Exception:  # noqa: BLE001
        constants = []
    out["constants"] = [_decode_used_descriptor(c) for c in constants or []]

    # SRVs (read-only).
    try:
        srvs = state.GetReadOnlyResources(stage_enum)
    except Exception:  # noqa: BLE001
        srvs = []
    out["srvs"] = [_decode_used_descriptor(s) for s in srvs or []]

    # UAVs (read-write). Usually only PS / CS use them, but request unconditionally
    # — empty list for stages that don't bind any.
    try:
        uavs = state.GetReadWriteResources(stage_enum)
    except Exception:  # noqa: BLE001
        uavs = []
    if uavs:
        out["uavs"] = [_decode_used_descriptor(u) for u in uavs]

    # Samplers.
    try:
        samplers = state.GetSamplers(stage_enum)
    except Exception:  # noqa: BLE001
        samplers = []
    if samplers:
        out["samplers"] = [_decode_used_descriptor(s) for s in samplers]

    return out


# ---------------------------------------------------------------------------
# register()
# ---------------------------------------------------------------------------


def register(mcp) -> None:  # noqa: ANN001
    """Register pipeline-state tools onto a FastMCP instance."""

    @mcp.tool()
    def get_pipeline_state(eid: int) -> dict[str, Any]:
        """
        Get the full GPU pipeline state at a given action event id.

        Internally calls ``SetFrameEvent(eid, force=True)`` to replay the frame
        up to that point, then reads every bound graphics/compute stage plus
        output merger, rasterizer, and input-assembler configuration via the
        unified ``rd.PipeState`` API (works on D3D11 / D3D12 / Vulkan / GL).

        Args:
            eid: Event id of the action to query (from ``list_actions``).

        Returns:
            Dict with keys:
              - ``eid``
              - ``stages`` : {VS/HS/DS/GS/PS/CS: per-stage dict}, omitting
                stages that have no shader bound. Each per-stage dict has
                ``resourceId``, ``entryPoint``, ``constants``, ``srvs``,
                and optionally ``uavs`` / ``samplers``.
              - ``outputMerger`` : ``renderTargets`` (list), ``depthTarget``
                (or None), ``colorBlends`` (per-RT blend state).
              - ``rasterizer`` : ``topology``, ``viewport``, ``scissor``.
              - ``inputAssembler`` : ``vertexBuffers``, ``indexBuffer`` (or
                None), ``vertexInputs`` (per-attribute layout).
        """
        try:
            _, controller, _ = session().require_open()
        except NoCaptureError as e:
            raise RuntimeError(str(e)) from e

        controller.SetFrameEvent(int(eid), True)
        state = controller.GetPipelineState()

        result: dict[str, Any] = {"eid": int(eid), "stages": {}}

        # ---- shader stages (graphics + compute) ----
        for sname, senum in _stage_table():
            stage_dict = _decode_stage(state, sname, senum)
            if stage_dict is not None:
                result["stages"][sname] = stage_dict

        # ---- output merger ----
        try:
            outs = state.GetOutputTargets() or []
        except Exception:  # noqa: BLE001
            outs = []
        try:
            dt = state.GetDepthTarget()
        except Exception:  # noqa: BLE001
            dt = None
        try:
            blends = state.GetColorBlends() or []
        except Exception:  # noqa: BLE001
            blends = []

        om_info: dict[str, Any] = {
            "renderTargets": [_decode_descriptor(d) for d in outs],
            "colorBlends": [_decode_color_blend(b) for b in blends],
        }
        if dt is not None and _safe_int(getattr(dt, "resource", 0)):
            om_info["depthTarget"] = _decode_descriptor(dt)
        else:
            om_info["depthTarget"] = None
        result["outputMerger"] = om_info

        # ---- rasterizer (limited info via PipeState; per-API state omitted) ----
        rs_info: dict[str, Any] = {}
        try:
            topo = state.GetPrimitiveTopology()
            rs_info["topology"] = str(topo)
        except Exception:  # noqa: BLE001
            pass
        try:
            vp = state.GetViewport(0)
            if vp is not None:
                rs_info["viewport"] = _decode_viewport(vp)
        except Exception:  # noqa: BLE001
            pass
        try:
            sc = state.GetScissor(0)
            if sc is not None:
                rs_info["scissor"] = _decode_scissor(sc)
        except Exception:  # noqa: BLE001
            pass
        if rs_info:
            result["rasterizer"] = rs_info

        # ---- input assembler ----
        ia_info: dict[str, Any] = {}
        try:
            vbs = state.GetVBuffers() or []
        except Exception:  # noqa: BLE001
            vbs = []
        ia_info["vertexBuffers"] = [
            _decode_vertex_buffer(vb)
            for vb in vbs
            if _safe_int(getattr(vb, "resourceId", 0))
        ]
        try:
            ib = state.GetIBuffer()
        except Exception:  # noqa: BLE001
            ib = None
        decoded_ib = _decode_index_buffer(ib)
        if decoded_ib is not None:
            ia_info["indexBuffer"] = decoded_ib
        try:
            inputs = state.GetVertexInputs() or []
        except Exception:  # noqa: BLE001
            inputs = []
        if inputs:
            ia_info["vertexInputs"] = [_decode_vertex_input(v) for v in inputs]
        if ia_info:
            result["inputAssembler"] = ia_info

        return result
