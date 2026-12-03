"""Fail-closed configuration for the isolated media-ingest probe."""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from typing import Mapping

_ROOM_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,127}\\Z")


@dataclass(frozen=True, slots=True)
class ProbeConfig:
    """Credentials and room context; never expose the token in repr output."""

    url: str
    token: str = field(repr=False)
    room: str

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> "ProbeConfig":
        """Load a session approved by MEHR's control plane, failing closed."""
        source = os.environ if env is None else env
        if source.get("MEHR_MEDIA_SESSION_APPROVED", "").lower() != "true":
            raise ValueError("media session has not been explicitly approved")

        url = source.get("LIVEKIT_URL", "").strip()
        token = source.get("LIVEKIT_TOKEN", "").strip()
        room = source.get("LIVEKIT_ROOM", "").strip()

        if not url.startswith("wss://"):
            raise ValueError("LIVEKIT_URL must use wss://")
        if not token:
            raise ValueError("LIVEKIT_TOKEN is required")
        if not _ROOM_RE.fullmatch(room):
            raise ValueError("LIVEKIT_ROOM must be a 1-128 character room identifier")

        return cls(url=url, token=token, room=room)
