"""Read-only DWG intake through an installed LibreDWG dwgread executable.

This milestone validates LibreDWG's native JSON structure and inventories the
exported object records. It does not claim that every source entity was read.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import tempfile
from collections import Counter
from pathlib import Path
from typing import Any

from .dwg_geometry import extract_geometry_records
from .dwg_handles import audit_handle_references

MAX_DWG_BYTES = 100 * 1024 * 1024
MAX_JSON_BYTES = 100 * 1024 * 1024
DEFAULT_TIMEOUT_SECONDS = 60

# AutoCAD $INSUNITS enum; declaration only, not verified coordinate units.
_INSUNITS_NAMES = {
    0: "unitless", 1: "inches", 2: "feet", 3: "miles",
    4: "millimeters", 5: "centimeters", 6: "meters", 7: "kilometers",
    8: "microinches", 9: "mils", 10: "yards", 11: "angstroms",
    12: "nanometers", 13: "micrometers", 14: "decimeters",
    15: "decameters", 16: "hectometers", 17: "gigameters",
    18: "astronomical_units", 19: "light_years", 20: "parsecs",
    21: "us_survey_feet", 22: "us_survey_inches",
    23: "us_survey_yards", 24: "us_survey_miles",
}


def _declared_insunits_name(raw_value: Any) -> str | None:
    """Map a scalar AutoCAD $INSUNITS enum without coercing unknown shapes."""
    if isinstance(raw_value, bool) or not isinstance(raw_value, int):
        return None
    return _INSUNITS_NAMES.get(raw_value)


_REQUIRED_JSON_SECTIONS = ("FILEHEADER", "HEADER", "OBJECTS")


class DWGAnalysisError(ValueError):
    """Raised when a DWG cannot be safely passed through the parser."""


def _reject_json_constant(value: str) -> None:
    raise ValueError(f"non-standard JSON constant: {value}")


def _libredwg_object_pairs(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    """Preserve LibreDWG's known two-level subclass chain; reject other duplicates."""
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key not in result:
            result[key] = value
            continue
        if key != "_subclass":
            raise ValueError(f"duplicate JSON object key: {key}")
        previous = result[key]
        if (
            not isinstance(previous, str)
            or not isinstance(value, str)
            or previous not in {"AcDbEntity", "AcDbPlotSettings"}
            or not value.startswith("AcDb")
            or value == previous
        ):
            raise ValueError("duplicate JSON object key: _subclass (unsupported subclass chain)")
        result[key] = [previous, value]
    return result


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _summarize_json(parsed: Any) -> dict[str, Any]:
    """Validate the documented LibreDWG JSON envelope without guessing geometry."""
    if not isinstance(parsed, dict):
        raise DWGAnalysisError("LibreDWG JSON root must be an object.")
    missing = [key for key in _REQUIRED_JSON_SECTIONS if key not in parsed]
    if missing:
        raise DWGAnalysisError(
            "LibreDWG JSON is missing required sections: " + ", ".join(missing)
        )
    if not isinstance(parsed["FILEHEADER"], dict):
        raise DWGAnalysisError("LibreDWG FILEHEADER section must be an object.")
    if not isinstance(parsed["HEADER"], dict):
        raise DWGAnalysisError("LibreDWG HEADER section must be an object.")
    if not isinstance(parsed["OBJECTS"], list):
        raise DWGAnalysisError("LibreDWG OBJECTS section must be an array.")

    classes = parsed.get("CLASSES", [])
    if classes is not None and not isinstance(classes, list):
        raise DWGAnalysisError("LibreDWG CLASSES section must be an array when present.")

    object_records = parsed["OBJECTS"]
    malformed_records = sum(not isinstance(record, dict) for record in object_records)
    type_counts: Counter[str] = Counter()
    entity_records = 0
    object_records_count = 0
    unclassified_records = 0
    missing_symbolic_type = 0
    proxy_records = 0
    unknown_records = 0
    seen_handles: set[str] = set()
    duplicate_handles: set[str] = set()
    entity_handles: set[str] = set()
    duplicate_entity_handles: set[str] = set()

    for record in object_records:
        if not isinstance(record, dict):
            continue
        # LibreDWG's JSON writer emits the symbolic fixed type as "entity"
        # for entities and "object" for non-entity objects. Its "type" field
        # is a numeric DWG type code, not a symbolic entity name.
        entity_name = record.get("entity")
        object_name = record.get("object")
        if isinstance(entity_name, str) and entity_name.strip():
            entity_records += 1
        elif isinstance(object_name, str) and object_name.strip():
            object_records_count += 1
        else:
            unclassified_records += 1

        raw_type = (
            entity_name
            or object_name
            or record.get("dxfname")
            or record.get("object_type")
            or (record.get("type") if isinstance(record.get("type"), str) else None)
        )
        if isinstance(raw_type, str) and raw_type.strip():
            normalized_type = raw_type.strip()
            type_counts[normalized_type] += 1
            if normalized_type in {"PROXY_ENTITY", "PROXY_OBJECT"}:
                proxy_records += 1
            if normalized_type.startswith("UNKNOWN_") or normalized_type in {
                "UNKNOWN_ENT", "UNKNOWN_OBJ"
            }:
                unknown_records += 1
        else:
            missing_symbolic_type += 1

        raw_handle = record.get("handle")
        # LibreDWG's JSON writer serializes a Dwg_Handle as
        # [code, size, value]. Some historical/alternate exports may expose
        # a scalar, so retain scalar support without guessing other arrays.
        handle_value = (
            raw_handle[2]
            if isinstance(raw_handle, list)
            and len(raw_handle) >= 3
            else raw_handle
        )
        if isinstance(handle_value, (str, int)) and not isinstance(handle_value, bool):
            handle = (
                format(handle_value, "X")
                if isinstance(handle_value, int) and handle_value >= 0
                else str(handle_value).strip().upper()
            )
            if handle:
                if handle in seen_handles:
                    duplicate_handles.add(handle)
                seen_handles.add(handle)
                if isinstance(entity_name, str) and entity_name.strip():
                    if handle in entity_handles:
                        duplicate_entity_handles.add(handle)
                    entity_handles.add(handle)

    fileheader = parsed["FILEHEADER"]
    version = fileheader.get("version")
    header = parsed["HEADER"]
    sorted_entity_handles = sorted(entity_handles)
    entity_handle_limit = 100_000
    return {
        "sections_present": sorted(str(key) for key in parsed),
        "dwg_version": version if isinstance(version, str) else None,
        "object_record_count": len(object_records),
        "malformed_object_record_count": malformed_records,
        "entity_record_count": entity_records,
        "object_record_kind_count": object_records_count,
        "unclassified_record_count": unclassified_records,
        "records_missing_symbolic_type_count": missing_symbolic_type,
        "proxy_record_count": proxy_records,
        "unknown_record_count": unknown_records,
        "duplicate_handle_count": len(duplicate_handles),
        "class_record_count": len(classes or []),
        "explicit_type_counts": dict(sorted(type_counts.items())),
        "entity_handle_inventory": sorted_entity_handles[:entity_handle_limit],
        "entity_handle_count": len(entity_handles),
        "entity_handle_inventory_truncated": len(entity_handles) > entity_handle_limit,
        "duplicate_entity_handle_count": len(duplicate_entity_handles),
        "duplicate_entity_handles": sorted(duplicate_entity_handles),
        "header_variable_count": len(header),
        "declared_insunits_raw": header.get("$INSUNITS"),
        "declared_insunits_name": _declared_insunits_name(header.get("$INSUNITS")),
        "declared_insunits_status": (
            "declared_not_verified"
            if _declared_insunits_name(header.get("$INSUNITS")) is not None
            else "unknown_or_unavailable"
        ),
    }


def analyze_dwg_file(
    file_path: str | Path,
    *,
    dwgread_bin: str | None = None,
    max_bytes: int = MAX_DWG_BYTES,
    timeout_seconds: int = DEFAULT_TIMEOUT_SECONDS,
) -> dict[str, Any]:
    """Run LibreDWG's read-only JSON export and return a bounded intake receipt.

    The external executable must be installed separately. No shell is used;
    output is written only inside a temporary directory and removed on return.
    """
    path = Path(file_path)
    if path.suffix.lower() != ".dwg":
        raise DWGAnalysisError("Only .dwg files are accepted by this intake stage.")
    try:
        stat = path.stat()
    except OSError as exc:
        raise DWGAnalysisError("The DWG file could not be accessed.") from exc
    if not path.is_file() or stat.st_size <= 0:
        raise DWGAnalysisError("The DWG file is empty or is not a regular file.")
    if isinstance(max_bytes, bool) or not isinstance(max_bytes, int) or max_bytes < 1:
        raise ValueError("max_bytes must be a positive integer")
    if stat.st_size > max_bytes:
        raise DWGAnalysisError(f"DWG file exceeds the {max_bytes}-byte intake limit.")
    if isinstance(timeout_seconds, bool) or not isinstance(timeout_seconds, int) or timeout_seconds < 1:
        raise ValueError("timeout_seconds must be a positive integer")

    executable = dwgread_bin or os.environ.get("MEHR_DWGREAD_BIN", "dwgread")
    resolved = shutil.which(executable)
    if resolved is None:
        raise DWGAnalysisError(
            "LibreDWG dwgread was not found. Install LibreDWG and set MEHR_DWGREAD_BIN if needed."
        )

    with tempfile.TemporaryDirectory(prefix="mehr-dwg-") as temp_dir:
        staged_path = Path(temp_dir) / "source.dwg"
        try:
            shutil.copyfile(path, staged_path)
            staged_stat = staged_path.stat()
            current_stat = path.stat()
        except OSError as exc:
            raise DWGAnalysisError("The DWG file could not be staged for parsing.") from exc
        original_identity = (
            stat.st_dev, stat.st_ino, stat.st_size,
            stat.st_mtime_ns, stat.st_ctime_ns,
        )
        current_identity = (
            current_stat.st_dev, current_stat.st_ino, current_stat.st_size,
            current_stat.st_mtime_ns, current_stat.st_ctime_ns,
        )
        if staged_stat.st_size != stat.st_size or current_identity != original_identity:
            raise DWGAnalysisError("The DWG file changed while it was being staged.")
        source_sha256 = _sha256(staged_path)
        output_path = Path(temp_dir) / "drawing.json"
        command = [
            resolved,
            "--format",
            "JSON",
            "-o",
            str(output_path),
            str(staged_path),
        ]
        try:
            completed = subprocess.run(
                command,
                check=False,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=timeout_seconds,
                shell=False,
                cwd=temp_dir,
            )
        except subprocess.TimeoutExpired as exc:
            raise DWGAnalysisError(
                f"DWG parsing exceeded the {timeout_seconds}-second time limit."
            ) from exc
        except OSError as exc:
            raise DWGAnalysisError("LibreDWG could not be started.") from exc

        if completed.returncode != 0:
            raise DWGAnalysisError(
                f"LibreDWG failed with exit code {completed.returncode}."
            )
        if not output_path.is_file():
            raise DWGAnalysisError("LibreDWG completed without producing its JSON output.")
        try:
            with output_path.open("rb") as stream:
                output_before = os.fstat(stream.fileno())
                output_size = output_before.st_size
                if output_size <= 0:
                    raise DWGAnalysisError("LibreDWG produced an empty JSON output.")
                if output_size > MAX_JSON_BYTES:
                    raise DWGAnalysisError("LibreDWG JSON output exceeds the intake limit.")
                raw_bytes = stream.read(MAX_JSON_BYTES + 1)
                output_after = os.fstat(stream.fileno())
        except OSError as exc:
            raise DWGAnalysisError("LibreDWG JSON output could not be read.") from exc
        before_identity = (
            output_before.st_dev, output_before.st_ino, output_before.st_size,
            output_before.st_mtime_ns, output_before.st_ctime_ns,
        )
        after_identity = (
            output_after.st_dev, output_after.st_ino, output_after.st_size,
            output_after.st_mtime_ns, output_after.st_ctime_ns,
        )
        if len(raw_bytes) > MAX_JSON_BYTES or len(raw_bytes) != output_size:
            raise DWGAnalysisError("LibreDWG JSON output changed or exceeded the intake limit while being read.")
        if before_identity != after_identity:
            raise DWGAnalysisError("LibreDWG JSON output changed while being read.")
        try:
            raw_json = raw_bytes.decode("utf-8")
        except UnicodeError as exc:
            raise DWGAnalysisError("LibreDWG output was not valid UTF-8 JSON.") from exc
        try:
            parsed = json.loads(
                raw_json,
                parse_constant=_reject_json_constant,
                object_pairs_hook=_libredwg_object_pairs,
            )
        except (ValueError, RecursionError) as exc:
            raise DWGAnalysisError(f"LibreDWG output is not valid UTF-8 JSON (strict JSON validation): {exc}") from exc

    inventory = _summarize_json(parsed)
    handle_audit = audit_handle_references(parsed)
    geometry_result = extract_geometry_records(parsed["OBJECTS"], record_limit=5)
    geometry_inventory = {
        key: value
        for key, value in geometry_result.items()
        if key != "records"
    }
    geometry_inventory["preview_records"] = geometry_result["records"]
    return {
        "ok": True,
        "analysis_type": "dwg_native_parser_intake",
        "status": "json_structure_validated",
        "source": {
            "file_name": path.name,
            "size_bytes": stat.st_size,
            "sha256": source_sha256,
        },
        "parser": {
            "name": "LibreDWG",
            "executable": Path(resolved).name,
            "output_format": "JSON",
            "json_size_bytes": output_size,
            "exit_code": completed.returncode,
        },
        "inventory": inventory,
        "handle_audit": handle_audit,
        "geometry_inventory": geometry_inventory,
        "engineering_readiness": {
            "geometry_normalized": False,
            "units_verified": False,
            "blocks_expanded": False,
            "source_entity_completeness_verified": False,
            "boq_available": False,
        },
        "limitations": [
            "The LibreDWG JSON envelope and OBJECTS array were validated; this does not prove every source entity was decoded.",
            "Entity completeness, units, block transforms, dimensions, and geometry are not yet normalized or verified.",
            "No BOQ, reinforcement schedule, material quantity, or structural interpretation is produced.",
            "A representative real DWG must pass review before parser compatibility is accepted.",
        ],
    }

def main() -> int:
    """Run native DWG intake from the command line and emit a JSON receipt."""
    parser = argparse.ArgumentParser(
        description="Run read-only native DWG intake through LibreDWG dwgread."
    )
    parser.add_argument("dwg_file", help="Path to the source DWG file")
    parser.add_argument(
        "--output",
        help="Optional path for the JSON intake receipt; stdout is used when omitted",
    )
    args = parser.parse_args()
    try:
        report = analyze_dwg_file(args.dwg_file)
    except (DWGAnalysisError, OSError, ValueError) as exc:
        parser.exit(2, f"DWG intake failed: {exc}\n")

    rendered = json.dumps(report, ensure_ascii=False, indent=2)
    if args.output:
        output_path = Path(args.output)
        source_path = Path(args.dwg_file)
        try:
            if output_path.resolve() == source_path.resolve():
                parser.error("--output must not overwrite the source DWG")
        except OSError as exc:
            parser.error(f"could not validate output path: {exc}")
        output_path.write_text(rendered + "\n", encoding="utf-8")
    print(rendered)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
