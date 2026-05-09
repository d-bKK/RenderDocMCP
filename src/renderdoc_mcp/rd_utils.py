"""
Shared helpers around the renderdoc Python binding.

The Python bindings expose ``ResourceId`` as an opaque SWIG object that
**cannot** be constructed from a Python int (the ctor requires another
ResourceId). The only supported way to get one is to take it back from a
SDK call. Tools surface ids as plain ints (for JSON friendliness), so
when we want to call back into the SDK we must reverse the mapping by
walking the resource list.
"""

from __future__ import annotations

from typing import Any


def resolve_resource_id(controller: Any, rid_int: int) -> Any:
    """Look up a renderdoc.ResourceId object by its integer value.

    Args:
        controller: A live ``ReplayController``.
        rid_int: Integer cast of the ResourceId (as returned by
            ``int(some_resource_id)``).

    Returns:
        The matching ``renderdoc.ResourceId`` SWIG object. Returns
        ``ResourceId.Null()`` for ``rid_int == 0``.

    Raises:
        RuntimeError: If the id is not present in the capture's
            ``GetResources()`` listing.
    """
    import renderdoc as rd  # noqa: PLC0415

    if rid_int == 0:
        return rd.ResourceId.Null()
    try:
        for res in controller.GetResources() or []:
            try:
                if int(res.resourceId) == rid_int:
                    return res.resourceId
            except Exception:  # noqa: BLE001
                continue
    except Exception as e:  # noqa: BLE001
        raise RuntimeError(f"GetResources failed: {e}") from e
    raise RuntimeError(
        f"resource id {rid_int} not found in capture's resource list"
    )
