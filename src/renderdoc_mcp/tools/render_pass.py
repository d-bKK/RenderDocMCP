"""
Render-pass summarisation MCP tool (Phase 4.1).

High-level idea:
    Walk the action tree once, decide a *boundary strategy* for the whole
    capture (marker > BeginPass/EndPass flag > RT/depth switch), group leaf
    draws into passes, then *sample* a few draws per pass to discover what
    RTs / shaders that pass actually used.

Why a single tool instead of three:
    Users / AIs do not really care which strategy was picked, they want one
    list of passes. We expose ``boundary_source`` so the caller can tell
    "ah this came from marker nesting" vs "this is RT-switch heuristic".

Concepts:
    * ``boundary_source = "marker"``: engine's SCOPED_DRAW_EVENT / debug
      groups. Closest to source-code semantics, almost always present in
      modern engines.
    * ``boundary_source = "flag"``: API-level RenderPass (Vulkan / D3D12).
      Coarser than markers but authoritative when no markers exist.
    * ``boundary_source = "rt"``: pure GPU-state heuristic — split when
      the bound colour-RT / depth-target set changes between consecutive
      draws. Most expensive (one ``SetFrameEvent`` per draw).

Sampling depth (per pass, only affects RT/shader collection, not boundary):
    * ``fast``   : look at the first leaf draw only.
    * ``medium`` : first + last leaf draws, union the results (default).
    * ``deep``   : every leaf draw — accurate but slow.
"""

from __future__ import annotations

import logging
from typing import Any

from ..session import NoCaptureError, session

log = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# ActionFlags bits we care about (kept in-sync with tools/action.py)
# ---------------------------------------------------------------------------
_F_CLEAR = 1 << 0
_F_DRAWCALL = 1 << 1
_F_DISPATCH = 1 << 2
_F_PUSH_MARKER = 1 << 5
_F_POP_MARKER = 1 << 6
_F_PRESENT = 1 << 7
_F_COPY = 1 << 9
_F_RESOLVE = 1 << 10
_F_GEN_MIPS = 1 << 11
_F_BEGIN_PASS = 1 << 19
_F_END_PASS = 1 << 20

# In RenderDoc 1.43 a marker is collapsed into ONE action carrying just the
# PopMarker flag whose children are the marker's contents (verified on G67
# editor.rdc: PushMarker count = 0, PopMarker count ~ root count). Older
# captures may use either one — accept both for safety.
_F_ANY_MARKER = _F_PUSH_MARKER | _F_POP_MARKER

# What counts as a "GPU-visible op" inside a pass. Clear / Copy / Resolve /
# GenMips are not strictly drawcalls but absolutely belong to a pass — without
# them a "ShadowMapClearPass" looks empty (~half of all ops in test capture).
_F_GPU_OP = (
    _F_DRAWCALL
    | _F_DISPATCH
    | _F_CLEAR
    | _F_COPY
    | _F_RESOLVE
    | _F_GEN_MIPS
    | _F_PRESENT
)


def _flags(action: Any) -> int:
    try:
        return int(getattr(action, "flags", 0))
    except (TypeError, ValueError):
        return 0


def _is_gpu_op(a: Any) -> bool:
    return bool(_flags(a) & _F_GPU_OP)


def _is_marker(a: Any) -> bool:
    return bool(_flags(a) & _F_ANY_MARKER)


def _action_name(a: Any) -> str:
    n = str(getattr(a, "customName", "") or "")
    if n:
        return n
    return f"<action eid={int(a.eventId)}>"


# ---------------------------------------------------------------------------
# Strategy detection: scan once, decide for the whole capture.
# ---------------------------------------------------------------------------


def _detect_strategy(roots: Any) -> str:
    has_marker = False
    has_flag = False

    def walk(actions: Any) -> None:
        nonlocal has_marker, has_flag
        for a in actions:
            f = _flags(a)
            if f & _F_ANY_MARKER:
                has_marker = True
            if f & (_F_BEGIN_PASS | _F_END_PASS):
                has_flag = True
            if has_marker and has_flag:
                return  # short-circuit
            if a.children:
                walk(a.children)

    walk(roots)

    if has_marker:
        return "marker"
    if has_flag:
        return "flag"
    return "rt"


# ---------------------------------------------------------------------------
# Leaf-draw collection (used by every strategy).
# ---------------------------------------------------------------------------


def _collect_leaf_draws(actions: Any) -> list[Any]:
    """All GPU-visible ops (drawcall/dispatch/clear/copy/...) reachable through
    any markers."""
    out: list[Any] = []
    for a in actions:
        if _is_gpu_op(a):
            out.append(a)
        if a.children:
            out.extend(_collect_leaf_draws(a.children))
    return out


def _filter_eid_range(
    draws: list[Any], eid_range: tuple[int, int] | None
) -> list[Any]:
    if eid_range is None:
        return draws
    lo, hi = eid_range
    return [d for d in draws if lo <= int(d.eventId) <= hi]


# ---------------------------------------------------------------------------
# Strategy 1: marker-based splitting.
# ---------------------------------------------------------------------------


def _has_child_marker(actions: Any) -> bool:
    for c in actions:
        if _is_marker(c):
            return True
    return False


def _split_by_marker(
    roots: Any,
    marker_depth: int,
    eid_range: tuple[int, int] | None,
) -> list[dict[str, Any]]:
    """
    Each leaf marker (within ``marker_depth`` levels) becomes one pass.

    Bare draws not under any marker are bucketed into a synthetic
    ``"<unmarked>"`` pass at their level so we never silently drop draws.

    Each emitted pass dict has:
        name        -- joined display string ("MainView/Detonator")
        marker_path -- list of ancestor marker names, leaf last. Used by the
                       Mermaid subgraph renderer to draw nested groups.
        draws       -- list of GPU-op actions
    """
    passes: list[dict[str, Any]] = []

    def walk_marker(node: Any, path: list[str], level: int) -> None:
        path = path + [_action_name(node)]
        children = list(node.children) if node.children else []
        child_markers = [c for c in children if _is_marker(c)]

        # Stop expanding when we've hit max depth or there's no nested marker.
        if level >= marker_depth or not child_markers:
            draws = _filter_eid_range(_collect_leaf_draws(children), eid_range)
            if draws:
                passes.append(
                    {
                        "name": "/".join(path),
                        "marker_path": list(path),
                        "draws": draws,
                    }
                )
            return

        # Otherwise recurse into nested markers and bucket bare draws.
        unmarked: list[Any] = []
        for c in children:
            if _is_marker(c):
                # Flush any buffered unmarked draws *before* the nested marker
                # so eid order is preserved in the pass list.
                if unmarked:
                    filt = _filter_eid_range(unmarked, eid_range)
                    if filt:
                        passes.append(
                            {
                                "name": "/".join(path) + "/<unmarked>",
                                "marker_path": list(path) + ["<unmarked>"],
                                "draws": filt,
                            }
                        )
                    unmarked = []
                walk_marker(c, path, level + 1)
            else:
                if _is_gpu_op(c):
                    unmarked.append(c)
                if c.children:
                    unmarked.extend(_collect_leaf_draws(c.children))
        if unmarked:
            filt = _filter_eid_range(unmarked, eid_range)
            if filt:
                passes.append(
                    {
                        "name": "/".join(path) + "/<unmarked>",
                        "marker_path": list(path) + ["<unmarked>"],
                        "draws": filt,
                    }
                )

    # Top level: each root is either a marker or a bare draw.
    top_unmarked: list[Any] = []
    for r in roots:
        if _is_marker(r):
            if top_unmarked:
                filt = _filter_eid_range(top_unmarked, eid_range)
                if filt:
                    passes.append(
                        {
                            "name": "<unmarked>",
                            "marker_path": ["<unmarked>"],
                            "draws": filt,
                        }
                    )
                top_unmarked = []
            walk_marker(r, [], 1)
        else:
            if _is_gpu_op(r):
                top_unmarked.append(r)
            if r.children:
                top_unmarked.extend(_collect_leaf_draws(r.children))
    if top_unmarked:
        filt = _filter_eid_range(top_unmarked, eid_range)
        if filt:
            passes.append(
                {
                    "name": "<unmarked>",
                    "marker_path": ["<unmarked>"],
                    "draws": filt,
                }
            )

    return passes


# ---------------------------------------------------------------------------
# Strategy 2: API BeginPass / EndPass flag splitting.
# ---------------------------------------------------------------------------


def _flatten_in_eid_order(roots: Any) -> list[Any]:
    """All actions (markers + draws) flattened, sorted by eventId."""
    flat: list[Any] = []

    def walk(actions: Any) -> None:
        for a in actions:
            flat.append(a)
            if a.children:
                walk(a.children)

    walk(roots)
    flat.sort(key=lambda a: int(a.eventId))
    return flat


def _split_by_flag(
    roots: Any, eid_range: tuple[int, int] | None
) -> list[dict[str, Any]]:
    passes: list[dict[str, Any]] = []
    current: dict[str, Any] | None = None

    for a in _flatten_in_eid_order(roots):
        f = _flags(a)
        if f & _F_BEGIN_PASS:
            current = {
                "name": _action_name(a),
                "marker_path": [_action_name(a)],
                "draws": [],
            }
        elif f & _F_END_PASS:
            if current is not None:
                draws = _filter_eid_range(current["draws"], eid_range)
                if draws:
                    current["draws"] = draws
                    passes.append(current)
                current = None
        elif _is_gpu_op(a):
            if current is not None:
                current["draws"].append(a)

    # Stranded BeginPass without matching EndPass: still emit it.
    if current is not None and current["draws"]:
        draws = _filter_eid_range(current["draws"], eid_range)
        if draws:
            current["draws"] = draws
            passes.append(current)

    return passes


# ---------------------------------------------------------------------------
# Strategy 3: RT-switch heuristic.
# ---------------------------------------------------------------------------


def _rt_key_for_eid(controller: Any, eid: int) -> tuple:
    """Tuple key uniquely identifying the (RTs, depth) bound at ``eid``.

    Uses the unified ``PipeState`` API (``GetOutputTargets`` / ``GetDepthTarget``)
    so it works on D3D11 / D3D12 / Vulkan alike.
    """
    controller.SetFrameEvent(eid, True)
    state = controller.GetPipelineState()
    try:
        outs = state.GetOutputTargets() or []
        rts = tuple(int(getattr(d, "resource", 0)) for d in outs)
    except Exception:  # noqa: BLE001
        rts = ()
    depth_id = 0
    try:
        dt = state.GetDepthTarget()
        if dt is not None:
            depth_id = int(getattr(dt, "resource", 0))
    except Exception:  # noqa: BLE001
        pass
    return (rts, depth_id)


def _split_by_rt(
    roots: Any, controller: Any, eid_range: tuple[int, int] | None
) -> list[dict[str, Any]]:
    leaf = _filter_eid_range(_collect_leaf_draws(roots), eid_range)
    passes: list[dict[str, Any]] = []
    cur_key: tuple | None = None
    cur: dict[str, Any] | None = None
    for d in leaf:
        key = _rt_key_for_eid(controller, int(d.eventId))
        if key != cur_key:
            if cur is not None and cur["draws"]:
                passes.append(cur)
            cur = {
                "name": f"<RT group {len(passes)}>",
                "marker_path": [f"<RT group {len(passes)}>"],
                "draws": [d],
            }
            cur_key = key
        else:
            assert cur is not None
            cur["draws"].append(d)
    if cur is not None and cur["draws"]:
        passes.append(cur)
    return passes


# ---------------------------------------------------------------------------
# Per-pass enrichment: sample a few draws and union RT/shader info.
# ---------------------------------------------------------------------------


def _sample_indices(n: int, depth: str) -> list[int]:
    if n <= 0:
        return []
    if depth == "fast" or n == 1:
        return [0]
    if depth == "deep":
        return list(range(n))
    # medium
    return [0, n - 1]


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


def _texture_brief(rid: int, tex_cache: dict[str, Any]) -> dict[str, Any]:
    """Look ``rid`` up in the GetTextures() cache and return a small dict."""
    if rid in tex_cache:
        return tex_cache[rid]  # type: ignore[return-value]

    tex = tex_cache.get("_by_id", {}).get(rid)
    out: dict[str, Any] = {"rid": rid}
    if tex is not None:
        name = str(getattr(tex, "name", "") or "")
        if name:
            out["name"] = name
        fmt = _format_name(getattr(tex, "format", None))
        if fmt:
            out["format"] = fmt
        for k in ("width", "height", "depth", "mips", "arraysize"):
            v = getattr(tex, k, None)
            if v is not None:
                try:
                    out[k] = int(v)
                except (TypeError, ValueError):
                    pass
    tex_cache[rid] = out
    return out


def _enrich_pass(
    controller: Any,
    pass_info: dict[str, Any],
    depth: str,
    tex_cache: dict[str, Any],
) -> None:
    """Mutates ``pass_info`` in-place, adding render_targets / depth_target / shaders.

    Uses the unified ``PipeState`` API so this works on every graphics API:
        GetOutputTargets()         -> List[Descriptor]   (RTs)
        GetDepthTarget()           -> Descriptor or None (depth)
        GetShader(stage)           -> ResourceId
        GetShaderEntryPoint(stage) -> str
    """
    import renderdoc as rd  # noqa: PLC0415

    draws: list[Any] = pass_info["draws"]
    if not draws:
        return

    rts: dict[int, dict[str, Any]] = {}
    depth_targets: dict[int, dict[str, Any]] = {}
    shaders: dict[str, dict[tuple[int, str], dict[str, Any]]] = {}

    stage_table = (
        ("VS", rd.ShaderStage.Vertex),
        ("HS", rd.ShaderStage.Hull),
        ("DS", rd.ShaderStage.Domain),
        ("GS", rd.ShaderStage.Geometry),
        ("PS", rd.ShaderStage.Pixel),
        ("CS", rd.ShaderStage.Compute),
    )

    for idx in _sample_indices(len(draws), depth):
        d = draws[idx]
        try:
            controller.SetFrameEvent(int(d.eventId), True)
        except Exception:  # noqa: BLE001
            log.exception("SetFrameEvent failed for eid=%s", int(d.eventId))
            continue
        state = controller.GetPipelineState()

        # ---- color RTs ----
        try:
            outs = state.GetOutputTargets() or []
        except Exception:  # noqa: BLE001
            outs = []
        for desc in outs:
            try:
                rid = int(getattr(desc, "resource", 0))
            except (TypeError, ValueError):
                continue
            if rid:
                rts.setdefault(rid, _texture_brief(rid, tex_cache))

        # ---- depth target ----
        try:
            dt = state.GetDepthTarget()
        except Exception:  # noqa: BLE001
            dt = None
        if dt is not None:
            try:
                rid = int(getattr(dt, "resource", 0))
            except (TypeError, ValueError):
                rid = 0
            if rid:
                depth_targets.setdefault(rid, _texture_brief(rid, tex_cache))

        # ---- shaders per stage ----
        for sname, stage in stage_table:
            try:
                rid = int(state.GetShader(stage))
            except Exception:  # noqa: BLE001
                continue
            if not rid:
                continue
            try:
                entry = state.GetShaderEntryPoint(stage)
            except Exception:  # noqa: BLE001
                entry = ""
            entry = str(entry or "")
            shaders.setdefault(sname, {})[(rid, entry)] = {
                "resourceId": rid,
                "entryPoint": entry,
            }

    pass_info["render_targets"] = list(rts.values())
    if depth_targets:
        depth_list = list(depth_targets.values())
        pass_info["depth_target"] = depth_list[0]
        if len(depth_list) > 1:
            pass_info["depth_targets_extra"] = depth_list[1:]
    pass_info["shaders"] = {k: list(v.values()) for k, v in shaders.items()}


# ---------------------------------------------------------------------------
# Mermaid output.
# ---------------------------------------------------------------------------


def _mermaid_label(p: dict[str, Any], short_name: bool = False) -> str:
    eid_lo, eid_hi = p["eid_range"]
    rts = p.get("render_targets") or []
    rt_names = ", ".join(
        (rt.get("name") or f"#{rt.get('rid')}") for rt in rts[:3]
    )
    if len(rts) > 3:
        rt_names += f", +{len(rts) - 3}"
    shader_summary = " ".join(
        f"{stage}={len(items)}" for stage, items in (p.get("shaders") or {}).items()
    )
    # In subgraph mode the parent group already shows the upper marker name,
    # so use the leaf marker name to avoid duplicating "MainView/Detonator".
    if short_name:
        path = p.get("marker_path") or []
        name = path[-1] if path else p["name"]
    else:
        name = p["name"]
    parts = [
        name,
        f"eid {eid_lo}-{eid_hi} ({p['draw_count']} draws)",
    ]
    if rt_names:
        parts.append(f"RT: {rt_names}")
    if shader_summary:
        parts.append(shader_summary)
    return "<br/>".join(parts)


def _mermaid_escape(s: str) -> str:
    # Mermaid label-in-quotes: replace double-quote with single, strip backticks.
    return s.replace('"', "'").replace("`", "'")


_SAFE_ID_TBL = str.maketrans(
    {c: "_" for c in " /\\<>\"'`(){}[]|#&@!?,.+-*=^%$~:;\t\n"}
)


def _safe_subgraph_id(prefix: tuple[str, ...]) -> str:
    """Mermaid subgraph IDs must be alphanumerics/underscore — sanitise."""
    raw = "G_" + "_".join(prefix)
    s = raw.translate(_SAFE_ID_TBL)
    # Avoid empty / leading-digit ids.
    if not s or s[0].isdigit():
        s = "G_" + s
    return s


def _make_mermaid_flat(
    passes: list[dict[str, Any]], boundary_source: str
) -> str:
    lines = ["flowchart TD", f"    %% boundary_source: {boundary_source}"]
    for i, p in enumerate(passes):
        label = _mermaid_escape(_mermaid_label(p))
        lines.append(f'    P{i}["{label}"]')
        if i > 0:
            lines.append(f"    P{i - 1} --> P{i}")
    return "\n".join(lines)


def _make_mermaid_subgraph(
    passes: list[dict[str, Any]], boundary_source: str
) -> str:
    """Render passes grouped by their ancestor marker chain.

    Algorithm (single forward pass over the pass list):
        * Each pass has a ``marker_path`` ending in its leaf name.
        * The *prefix* ``marker_path[:-1]`` is its group chain. We open a new
          ``subgraph`` whenever the prefix grows or diverges, and close as
          many as needed when it shrinks. This works because passes are
          emitted in eid order and siblings share a prefix.
        * Edges are written *after* all subgraphs so they can cross group
          boundaries cleanly (Mermaid renders cross-subgraph edges fine).
    """
    lines = [
        "flowchart TD",
        f"    %% boundary_source: {boundary_source}",
        "    %% grouping: subgraph",
    ]

    open_stack: list[tuple[str, ...]] = []  # stack of currently open prefixes

    def indent_for(level: int) -> str:
        return "    " * (level + 1)

    for i, p in enumerate(passes):
        path = list(p.get("marker_path") or [p["name"]])
        prefix = tuple(path[:-1])

        # 1) Close groups that are no longer a prefix of `prefix`.
        while open_stack:
            top = open_stack[-1]
            if len(top) <= len(prefix) and top == prefix[: len(top)]:
                break  # `top` is still an ancestor of the new pass.
            closing = open_stack.pop()
            lines.append(
                f"{indent_for(len(open_stack))}end  %% {'/'.join(closing)}"
            )

        # 2) Open new groups for any prefix segments not yet open.
        for depth in range(len(open_stack), len(prefix)):
            new_prefix = tuple(prefix[: depth + 1])
            sg_id = _safe_subgraph_id(new_prefix)
            sg_label = _mermaid_escape(new_prefix[-1])
            lines.append(
                f'{indent_for(depth)}subgraph {sg_id}["{sg_label}"]'
            )
            open_stack.append(new_prefix)

        # 3) Emit the pass node inside the now-current group.
        label = _mermaid_escape(_mermaid_label(p, short_name=True))
        lines.append(f'{indent_for(len(open_stack))}P{i}["{label}"]')

    # Close any remaining open subgraphs.
    while open_stack:
        closing = open_stack.pop()
        lines.append(f"{indent_for(len(open_stack))}end  %% {'/'.join(closing)}")

    # Edges (after subgraphs so they can cross group boundaries).
    for i in range(1, len(passes)):
        lines.append(f"    P{i - 1} --> P{i}")

    return "\n".join(lines)


def _make_mermaid(
    passes: list[dict[str, Any]],
    boundary_source: str,
    grouping: str = "flat",
) -> str:
    if grouping == "subgraph":
        return _make_mermaid_subgraph(passes, boundary_source)
    return _make_mermaid_flat(passes, boundary_source)


# ---------------------------------------------------------------------------
# register()
# ---------------------------------------------------------------------------


def register(mcp) -> None:  # noqa: ANN001
    """Register the render-pass summarisation tool on a FastMCP instance."""

    @mcp.tool()
    def summarize_render_passes(
        eid_range: list[int] | None = None,
        marker_depth: int = 2,
        depth: str = "medium",
        include_mermaid: bool = True,
        mermaid_grouping: str = "flat",
    ) -> dict[str, Any]:
        """
        Summarise the open capture as a list of render passes.

        Strategy selection (auto, whole-frame):
            marker  : engine debug-group nesting (preferred, most semantic)
            flag    : Vulkan/D3D12 BeginPass/EndPass flags (API-level)
            rt      : RT/depth-target switch heuristic (fallback, slowest)

        Args:
            eid_range: Optional ``[lo, hi]`` to only consider draws in this
                event-id range. None = whole frame.
            marker_depth: When boundary_source == 'marker', how many marker
                levels to expand. 2 is usually the sweet spot.
            depth: Per-pass sampling — 'fast' (1 draw), 'medium' (first+last,
                default), 'deep' (every draw, slow).
            include_mermaid: If True, attach a 'mermaid' string ready to embed
                in markdown. Set False to save tokens when you only need the
                structured data.
            mermaid_grouping: 'flat' (default, single linear chain) or
                'subgraph' (nest passes inside their ancestor markers, much
                more readable for marker-rich captures).

        Returns:
            Dict with 'boundary_source', 'pass_count', 'passes' (list of
            per-pass dicts, each with a 'marker_path' field), and optionally
            'mermaid'.
        """
        try:
            _, controller, _ = session().require_open()
        except NoCaptureError as e:
            raise RuntimeError(str(e)) from e

        if depth not in ("fast", "medium", "deep"):
            raise ValueError(f"depth must be fast|medium|deep, got {depth!r}")
        if marker_depth < 1:
            raise ValueError(f"marker_depth must be >= 1, got {marker_depth}")
        if mermaid_grouping not in ("flat", "subgraph"):
            raise ValueError(
                f"mermaid_grouping must be flat|subgraph, got {mermaid_grouping!r}"
            )

        eid_tuple: tuple[int, int] | None = None
        if eid_range is not None:
            if len(eid_range) != 2:
                raise ValueError("eid_range must be [lo, hi]")
            eid_tuple = (int(eid_range[0]), int(eid_range[1]))
            if eid_tuple[0] > eid_tuple[1]:
                raise ValueError("eid_range lo must be <= hi")

        roots = controller.GetRootActions()
        strategy = _detect_strategy(roots)
        log.info("render-pass strategy: %s", strategy)

        if strategy == "marker":
            raw_passes = _split_by_marker(roots, marker_depth, eid_tuple)
        elif strategy == "flag":
            raw_passes = _split_by_flag(roots, eid_tuple)
        else:
            raw_passes = _split_by_rt(roots, controller, eid_tuple)

        # Build a one-shot texture catalogue used by enrichment to map rid -> name/format.
        tex_cache: dict[str, Any] = {}
        try:
            tex_cache["_by_id"] = {
                int(t.resourceId): t for t in controller.GetTextures()
            }
        except Exception:  # noqa: BLE001
            tex_cache["_by_id"] = {}

        out_passes: list[dict[str, Any]] = []
        for i, p in enumerate(raw_passes):
            draws = p["draws"]
            eids = [int(d.eventId) for d in draws]
            entry: dict[str, Any] = {
                "index": i,
                "name": p["name"],
                "marker_path": list(p.get("marker_path") or [p["name"]]),
                "eid_range": [min(eids), max(eids)],
                "draw_count": len(draws),
            }
            _enrich_pass(controller, entry_helper := {"draws": draws}, depth, tex_cache)
            entry["render_targets"] = entry_helper.get("render_targets", [])
            if "depth_target" in entry_helper:
                entry["depth_target"] = entry_helper["depth_target"]
            if "depth_targets_extra" in entry_helper:
                entry["depth_targets_extra"] = entry_helper["depth_targets_extra"]
            entry["shaders"] = entry_helper.get("shaders", {})
            out_passes.append(entry)

        result: dict[str, Any] = {
            "boundary_source": strategy,
            "marker_depth": marker_depth,
            "depth": depth,
            "mermaid_grouping": mermaid_grouping,
            "pass_count": len(out_passes),
            "passes": out_passes,
        }
        if include_mermaid:
            result["mermaid"] = _make_mermaid(
                out_passes, strategy, mermaid_grouping
            )

        return result
