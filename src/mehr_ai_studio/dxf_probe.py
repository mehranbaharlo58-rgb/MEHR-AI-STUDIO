"""Read-only DXF structural probe using the MIT-licensed ezdxf library.

This is an independent DXF QA path. It inventories modelspace entity types,
layers, block names, source hash, and declared DXF metadata. It does not
normalize coordinates, expand INSERT geometry, or calculate quantities.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from collections import Counter
from pathlib import Path
from typing import Any

MAX_DXF_BYTES = 100 * 1024 * 1024


class DXFProbeError(ValueError):
    """Raised when a DXF cannot be safely inspected."""


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def probe_dxf_file(
    file_path: str | Path,
    *,
    preview_limit: int = 100,
    max_bytes: int = MAX_DXF_BYTES,
) -> dict[str, Any]:
    """Return a bounded, read-only structural inventory for an ASCII/binary DXF."""
    path = Path(file_path)
    if path.suffix.lower() != ".dxf":
        raise DXFProbeError("Only .dxf files are accepted by this probe.")
    if (
        isinstance(preview_limit, bool)
        or not isinstance(preview_limit, int)
        or preview_limit < 0
    ):
        raise ValueError("preview_limit must be a non-negative integer")
    if isinstance(max_bytes, bool) or not isinstance(max_bytes, int) or max_bytes <= 0:
        raise ValueError("max_bytes must be a positive integer")
    try:
        stat = path.stat()
    except OSError as exc:
        raise DXFProbeError("The DXF file could not be accessed.") from exc
    if not path.is_file() or stat.st_size <= 0:
        raise DXFProbeError("The DXF file is empty or is not a regular file.")
    if stat.st_size > max_bytes:
        raise DXFProbeError("The DXF file exceeds the configured intake limit.")

    try:
        import ezdxf
    except ImportError as exc:
        raise DXFProbeError(
            "ezdxf is not installed; install MEHR AI STUDIO with the cad-dxf extra."
        ) from exc

    try:
        document = ezdxf.readfile(str(path))
        modelspace = document.modelspace()
        entity_counts: Counter[str] = Counter()
        modelspace_entity_count = 0
        for entity in modelspace:
            entity_type = entity.dxftype()
            entity_counts[entity_type] += 1
            modelspace_entity_count += 1

        layer_names = sorted(str(layer.dxf.name) for layer in document.layers)
        block_names = sorted(str(block.name) for block in document.blocks)
        version = getattr(document, "dxfversion", None)
        declared_units = document.header.get("$INSUNITS")
    except Exception as exc:
        raise DXFProbeError(f"ezdxf could not read the DXF: {type(exc).__name__}") from exc

    return {
        "ok": True,
        "schema": "mehr-dxf-structural-probe-v1",
        "parser": "ezdxf",
        "parser_version": getattr(ezdxf, "__version__", "unknown"),
        "source": {
            "filename": path.name,
            "size_bytes": stat.st_size,
            "sha256": _sha256(path),
        },
        "dxf_version": version if isinstance(version, str) else None,
        "declared_insunits_raw": declared_units,
        "declared_insunits_status": (
            "declared_not_verified" if declared_units is not None else "unavailable"
        ),
        "modelspace_entity_count": modelspace_entity_count,
        "modelspace_entity_type_counts": dict(sorted(entity_counts.items())),
        "layer_count": len(layer_names),
        "layer_name_preview": layer_names[:preview_limit],
        "layer_preview_truncated": len(layer_names) > preview_limit,
        "block_definition_count": len(block_names),
        "block_name_preview": block_names[:preview_limit],
        "block_preview_truncated": len(block_names) > preview_limit,
        "coordinate_normalization_performed": False,
        "insert_geometry_expansion_performed": False,
        "quantity_calculations_performed": False,
        "engineering_readiness": "structural_dxf_probe_only",
    }


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Read-only structural inventory for an ASCII or binary DXF file."
    )
    parser.add_argument("file", help="Path to a .dxf file")
    parser.add_argument("--preview-limit", type=int, default=100)
    parser.add_argument("--max-bytes", type=int, default=MAX_DXF_BYTES)
    args = parser.parse_args()
    try:
        result = probe_dxf_file(
            args.file, preview_limit=args.preview_limit, max_bytes=args.max_bytes
        )
    except (DXFProbeError, OSError, ValueError) as exc:
        print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False))
        raise SystemExit(2) from exc
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
