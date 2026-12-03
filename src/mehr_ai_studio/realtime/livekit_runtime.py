"""Isolated LiveKit Agents runtime with MEHR-owned authorization and consent.

The LiveKit SDK is an optional dependency. Importing this module never imports it.
"""

from __future__ import annotations

import asyncio
import inspect
import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any, Protocol

_IDENTIFIER_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,127}\Z")


class LiveSessionRejected(PermissionError):
    """Raised when a room/session does not satisfy MEHR authorization policy."""


@dataclass(frozen=True, slots=True)
class LiveSessionGrant:
    """Trusted grant produced by MEHR authorization, never from client metadata."""

    tenant_id: str
    session_id: str
    room_name: str
    participant_identity: str
    microphone_consent: bool = False
    camera_consent: bool = False
    max_duration_seconds: int = 600

    def __post_init__(self) -> None:
        for field_name in (
            "tenant_id",
            "session_id",
            "room_name",
            "participant_identity",
        ):
            value = getattr(self, field_name)
            if not isinstance(value, str) or not _IDENTIFIER_RE.fullmatch(value):
                raise ValueError(f"{field_name} must be a safe 1-128 character identifier")
        if not isinstance(self.microphone_consent, bool):
            raise TypeError("microphone_consent must be a boolean")
        if not isinstance(self.camera_consent, bool):
            raise TypeError("camera_consent must be a boolean")
        if (
            isinstance(self.max_duration_seconds, bool)
            or not isinstance(self.max_duration_seconds, int)
            or not 30 <= self.max_duration_seconds <= 3600
        ):
            raise ValueError("max_duration_seconds must be between 30 and 3600")


class ShutdownContext(Protocol):
    room: Any

    async def wait_for_shutdown(self) -> None: ...


Authorizer = Callable[[ShutdownContext], Awaitable[LiveSessionGrant]]
AgentBuilder = Callable[[LiveSessionGrant], Any]
SessionFactory = Callable[..., Any]
SamplerFactory = Callable[[LiveSessionGrant], Any]
RoomOptionsFactory = Callable[[LiveSessionGrant], Any]


class LiveKitAgentRuntime:
    """Run one authorized LiveKit AgentSession with bounded lifetime and cleanup.

    MEHR must provide an authorizer that validates its signed session grant and
    tenant policy, plus an agent builder configured with server-side STT/LLM/TTS.
    Camera input is rejected unless explicit consent and a bounded sampler are
    both supplied.
    """

    def __init__(
        self,
        *,
        authorize: Authorizer,
        build_agent: AgentBuilder,
        session_factory: SessionFactory | None = None,
        room_options_factory: RoomOptionsFactory | None = None,
        video_sampler_factory: SamplerFactory | None = None,
        max_concurrent_sessions: int = 8,
        startup_timeout_seconds: float = 15.0,
        cleanup_timeout_seconds: float = 10.0,
    ) -> None:
        if not callable(authorize) or not callable(build_agent):
            raise TypeError("authorize and build_agent must be callable")
        if (
            isinstance(max_concurrent_sessions, bool)
            or not isinstance(max_concurrent_sessions, int)
            or max_concurrent_sessions < 1
        ):
            raise ValueError("max_concurrent_sessions must be a positive integer")
        if startup_timeout_seconds <= 0 or cleanup_timeout_seconds <= 0:
            raise ValueError("timeouts must be positive")
        self._authorize = authorize
        self._build_agent = build_agent
        self._session_factory = session_factory or self._default_session_factory
        self._room_options_factory = room_options_factory or self._room_options
        self._video_sampler_factory = video_sampler_factory
        self._startup_timeout = startup_timeout_seconds
        self._cleanup_timeout = cleanup_timeout_seconds
        self._slots = asyncio.Semaphore(max_concurrent_sessions)

    @staticmethod
    def _default_session_factory(*, video_sampler: Any) -> Any:
        try:
            from livekit.agents import AgentSession, TurnHandlingOptions
        except ImportError as exc:
            raise RuntimeError(
                "Install MEHR AI Studio with the 'realtime' extra to run LiveKit Agents"
            ) from exc
        return AgentSession(
            video_sampler=video_sampler,
            turn_handling=TurnHandlingOptions(interruption={"enabled": True}),
        )

    @staticmethod
    def _room_options(grant: LiveSessionGrant) -> Any:
        try:
            from livekit.agents import room_io
        except ImportError as exc:
            raise RuntimeError(
                "Install MEHR AI Studio with the 'realtime' extra to run LiveKit Agents"
            ) from exc
        return room_io.RoomOptions(
            audio_input=grant.microphone_consent,
            audio_output=True,
            video_input=grant.camera_consent,
            participant_identity=grant.participant_identity,
            close_on_disconnect=True,
        )

    @staticmethod
    def _validate_room_participant(ctx: ShutdownContext, grant: LiveSessionGrant) -> None:
        room = getattr(ctx, "room", None)
        if room is None or getattr(room, "name", None) != grant.room_name:
            raise LiveSessionRejected("authorized room does not match the connected room")
        participants = getattr(room, "remote_participants", {})
        if grant.participant_identity not in participants:
            raise LiveSessionRejected("authorized participant is not present in the room")

    async def run(self, ctx: ShutdownContext) -> str:
        """Authorize, start, wait for disconnect/timeout, and always clean up."""
        grant = await asyncio.wait_for(
            self._authorize(ctx), timeout=self._startup_timeout
        )
        if not isinstance(grant, LiveSessionGrant):
            raise LiveSessionRejected("authorizer returned an invalid session grant")
        self._validate_room_participant(ctx, grant)
        if not grant.microphone_consent:
            raise LiveSessionRejected("microphone input requires explicit consent")
        if grant.camera_consent and self._video_sampler_factory is None:
            raise LiveSessionRejected(
                "camera consent requires an explicit bounded video sampler"
            )

        async with self._slots:
            sampler = (
                self._video_sampler_factory(grant)
                if grant.camera_consent and self._video_sampler_factory is not None
                else None
            )
            session = self._session_factory(video_sampler=sampler)
            outcome = "disconnected"
            try:
                agent = self._build_agent(grant)
                if inspect.isawaitable(agent):
                    agent = await asyncio.wait_for(
                        agent, timeout=self._startup_timeout
                    )
                await asyncio.wait_for(
                    session.start(
                        room=ctx.room,
                        agent=agent,
                        room_options=self._room_options_factory(grant),
                    ),
                    timeout=self._startup_timeout,
                )
                try:
                    await asyncio.wait_for(
                        ctx.wait_for_shutdown(),
                        timeout=grant.max_duration_seconds,
                    )
                except TimeoutError:
                    outcome = "max_duration_reached"
                return outcome
            finally:
                shutdown = getattr(session, "shutdown", None)
                if callable(shutdown):
                    result = shutdown(drain=False)
                    if inspect.isawaitable(result):
                        await asyncio.wait_for(
                            result, timeout=self._cleanup_timeout
                        )


def register_livekit_agent(
    server: Any,
    runtime: LiveKitAgentRuntime,
    *,
    agent_name: str = "mehr-ai-studio",
) -> Any:
    """Register the runtime as a LiveKit Agents rtc_session entrypoint."""
    if not isinstance(agent_name, str) or not _IDENTIFIER_RE.fullmatch(agent_name):
        raise ValueError("agent_name must be a safe 1-128 character identifier")
    rtc_session = getattr(server, "rtc_session", None)
    if not callable(rtc_session):
        raise TypeError("server must expose a callable rtc_session decorator")

    decorator = rtc_session(agent_name=agent_name)

    async def entrypoint(ctx: ShutdownContext) -> None:
        await runtime.run(ctx)

    return decorator(entrypoint)
