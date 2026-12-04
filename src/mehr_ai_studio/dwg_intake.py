"""Read-only DWG intake through an installed LibreDWG dwgread executable.

This first DWG milestone validates the native file-to-JSON parser boundary.
It deliberately does not infer engineering meaning or produce quantities.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any

MAX_DWG_BYTES = 100 * 1024 * 1024
MAX_JSON_BYTES = 100 * 1024 * 1024
DEFAULT_TIMEOUT_SECONDS = 60


class DWGAnalysisError(ValueError):
    """Raised when a DWG cannot be safely passed through the parser."""


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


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
        output_path = Path(temp_dir) / "drawing.json"
        command = [
            resolved,
            "--format",
            "JSON",
            "--output",
            str(output_path),
            str(path.resolve()),
        ]
        try:
            completed = subprocess.run(
                command,
                check=False,
                capture_output=True,
                text=True,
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
        output_size = output_path.stat().st_size
        if output_size <= 0:
            raise DWGAnalysisError("LibreDWG produced an empty JSON output.")
        if output_size > MAX_JSON_BYTES:
            raise DWGAnalysisError("LibreDWG JSON output exceeds the intake limit.")
        try:
            parsed = json.loads(output_path.read_text(encoding="utf-8"))
        except (OSError, UnicodeError, json.JSONDecodeError) as exc:
            raise DWGAnalysisError("LibreDWG output was not valid UTF-8 JSON.") from exc

    if not isinstance(parsed, (dict, list)):
        raise DWGAnalysisError("LibreDWG JSON root must be an object or array.")

    root_keys = sorted(str(key) for key in parsed) if isinstance(parsed, dict) else []
    return {
        "ok": True,
        "analysis_type": "dwg_native_parser_intake",
        "status": "parsed_json_only",
        "source": {
            "file_name": path.name,
            "size_bytes": stat.st_size,
            "sha256": _sha256(path),
        },
        "parser": {
            "name": "LibreDWG",
            "executable": Path(resolved).name,
            "output_format": "JSON",
            "json_size_bytes": output_size,
            "root_type": "object" if isinstance(parsed, dict) else "array",
            "root_keys": root_keys,
            "exit_code": completed.returncode,
        },
        "engineering_readiness": {
            "geometry_normalized": False,
            "units_verified": False,
            "blocks_expanded": False,
            "boq_available": False,
        },
        "limitations": [
            "This milestone proves only that LibreDWG produced valid JSON for the source file.",
            "Entity completeness, units, block transforms, dimensions, and geometry are not yet normalized or verified.",
            "No BOQ, reinforcement schedule, material quantity, or structural interpretation is produced.",
            "A representative real DWG must pass review before parser compatibility is accepted.",
        ],
    }
