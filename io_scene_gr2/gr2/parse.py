"""Compatibility exports for older parser helper imports."""

from .fixup import LoadedGR2
from .types import summarize_root_object as _summarize_root_object


def summarize_root_object(loaded: LoadedGR2, max_arrays: int = 16) -> dict:
    """Return root fields keyed by field name for older callers."""

    summary = _summarize_root_object(loaded, max_arrays=max_arrays)
    return {field["name"]: field for field in summary.get("fields", [])}


__all__ = ("summarize_root_object",)
