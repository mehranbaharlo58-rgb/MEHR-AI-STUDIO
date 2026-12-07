"""Fail-closed configuration tests for the isolated Pipecat probe."""

import sys
from pathlib import Path

import pytest

# The experiment is intentionally outside the installed core package.
REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
if str(REPOSITORY_ROOT) not in sys.path:
    sys.path.insert(0, str(REPOSITORY_ROOT))

from experiments.pipecat_livekit_probe.config import ProbeConfig


def _approved_env(**overrides):
    env = {
        "MEHR_MEDIA_SESSION_APPROVED": "true",
        "LIVEKIT_URL": "wss://example.livekit.cloud",
        "LIVEKIT_TOKEN": "short-lived-test-token",
        "LIVEKIT_ROOM": "session_123",
    }
    env.update(overrides)
    return env


def test_loads_approved_room_context_without_exposing_token_in_repr():
    config = ProbeConfig.from_env(_approved_env())

    assert config.url == "wss://example.livekit.cloud"
    assert config.room == "session_123"
    assert config.token == "short-lived-test-token"
    assert "short-lived-test-token" not in repr(config)


def test_rejects_unapproved_session():
    with pytest.raises(ValueError, match="not been explicitly approved"):
        ProbeConfig.from_env(_approved_env(MEHR_MEDIA_SESSION_APPROVED="false"))


@pytest.mark.parametrize("url", ["", "http://example.test", "ws://example.test"])
def test_rejects_non_tls_livekit_url(url):
    with pytest.raises(ValueError, match="wss://"):
        ProbeConfig.from_env(_approved_env(LIVEKIT_URL=url))


def test_rejects_missing_token():
    with pytest.raises(ValueError, match="LIVEKIT_TOKEN"):
        ProbeConfig.from_env(_approved_env(LIVEKIT_TOKEN=" "))


@pytest.mark.parametrize("room", ["", "bad room", "room@example.test", "x" * 129])
def test_rejects_invalid_room_identifier(room):
    with pytest.raises(ValueError, match="LIVEKIT_ROOM"):
        ProbeConfig.from_env(_approved_env(LIVEKIT_ROOM=room))
