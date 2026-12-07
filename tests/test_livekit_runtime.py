"""Contract tests for the isolated LiveKit Agents runtime."""

import asyncio
from types import SimpleNamespace

import pytest

from mehr_ai_studio.realtime.livekit_runtime import (
    LiveKitAgentRuntime,
    LiveSessionGrant,
    LiveSessionRejected,
)


class FakeSession:
    def __init__(self, *, video_sampler):
        self.video_sampler = video_sampler
        self.started = False
        self.shutdown_called = False
        self.start_kwargs = None

    async def start(self, **kwargs):
        self.started = True
        self.start_kwargs = kwargs

    def shutdown(self, *, drain):
        assert drain is False
        self.shutdown_called = True


class FakeContext:
    def __init__(self, *, room_name="room_1", participant="user_1", wait=None):
        self.room = SimpleNamespace(
            name=room_name,
            remote_participants={participant: object()},
        )
        self._wait = wait

    async def wait_for_shutdown(self):
        if self._wait is not None:
            if callable(self._wait):
                await self._wait()
            else:
                await self._wait


def grant(**overrides):
    values = {
        "tenant_id": "tenant_1",
        "session_id": "session_1",
        "room_name": "room_1",
        "participant_identity": "user_1",
        "microphone_consent": True,
    }
    values.update(overrides)
    return LiveSessionGrant(**values)


def fake_room_options(session_grant):
    return SimpleNamespace(
        audio_input=True,
        audio_output=True,
        video_input=session_grant.camera_consent,
        participant_identity=session_grant.participant_identity,
        close_on_disconnect=True,
    )


def run(coro):
    return asyncio.run(coro)


def test_voice_session_starts_with_video_disabled_and_cleans_up():
    session = FakeSession(video_sampler=None)
    captured = {}

    def session_factory(**kwargs):
        captured.update(kwargs)
        return session

    async def authorize(_ctx):
        return grant()

    runtime = LiveKitAgentRuntime(
        authorize=authorize,
        build_agent=lambda _grant: object(),
        session_factory=session_factory,
        room_options_factory=fake_room_options,
    )
    ctx = FakeContext()

    assert run(runtime.run(ctx)) == "disconnected"
    assert captured == {"video_sampler": None}
    assert session.started
    assert session.shutdown_called
    assert session.start_kwargs["room_options"].video_input is False
    assert session.start_kwargs["room_options"].audio_input is True
    assert session.start_kwargs["room_options"].participant_identity == "user_1"


def test_camera_requires_explicit_consent_and_bounded_sampler():
    sessions = []

    def session_factory(**kwargs):
        session = FakeSession(**kwargs)
        sessions.append(session)
        return session

    async def authorize(_ctx):
        return grant(camera_consent=True)

    runtime_without_sampler = LiveKitAgentRuntime(
        authorize=authorize,
        build_agent=lambda _grant: object(),
        session_factory=session_factory,
        room_options_factory=fake_room_options,
    )
    with pytest.raises(LiveSessionRejected, match="bounded video sampler"):
        run(runtime_without_sampler.run(FakeContext()))
    assert sessions == []

    sampler = object()
    runtime = LiveKitAgentRuntime(
        authorize=authorize,
        build_agent=lambda _grant: object(),
        session_factory=session_factory,
        room_options_factory=fake_room_options,
        video_sampler_factory=lambda _grant: sampler,
    )
    assert run(runtime.run(FakeContext())) == "disconnected"
    assert sessions[0].video_sampler is sampler
    assert sessions[0].start_kwargs["room_options"].video_input is True


def test_rejects_room_mismatch_before_session_creation():
    created = []

    async def authorize(_ctx):
        return grant(room_name="other_room")

    runtime = LiveKitAgentRuntime(
        authorize=authorize,
        build_agent=lambda _grant: object(),
        session_factory=lambda **kwargs: created.append(kwargs),
        room_options_factory=fake_room_options,
    )
    with pytest.raises(LiveSessionRejected, match="room"):
        run(runtime.run(FakeContext()))
    assert created == []


def test_rejects_missing_authorized_participant():
    async def authorize(_ctx):
        return grant(participant_identity="different_user")

    runtime = LiveKitAgentRuntime(
        authorize=authorize,
        build_agent=lambda _grant: object(),
        session_factory=lambda **kwargs: FakeSession(**kwargs),
        room_options_factory=fake_room_options,
    )
    with pytest.raises(LiveSessionRejected, match="participant"):
        run(runtime.run(FakeContext()))


def test_authorizer_must_return_mehr_grant():
    async def authorize(_ctx):
        return {"tenant_id": "tenant_1"}

    runtime = LiveKitAgentRuntime(
        authorize=authorize,
        build_agent=lambda _grant: object(),
        session_factory=lambda **kwargs: FakeSession(**kwargs),
        room_options_factory=fake_room_options,
    )
    with pytest.raises(LiveSessionRejected, match="invalid session grant"):
        run(runtime.run(FakeContext()))


def test_session_max_duration_triggers_cleanup(monkeypatch):
    session = FakeSession(video_sampler=None)

    async def never_shutdown():
        await asyncio.Event().wait()

    async def authorize(_ctx):
        return grant(max_duration_seconds=30)

    runtime = LiveKitAgentRuntime(
        authorize=authorize,
        build_agent=lambda _grant: object(),
        session_factory=lambda **kwargs: session,
        room_options_factory=fake_room_options,
    )
    original_wait_for = asyncio.wait_for

    async def immediate_timeout(awaitable, timeout):
        if timeout == 30:
            return await original_wait_for(awaitable, timeout=0.01)
        return await original_wait_for(awaitable, timeout)

    monkeypatch.setattr(asyncio, "wait_for", immediate_timeout)
    assert run(runtime.run(FakeContext(wait=never_shutdown))) == "max_duration_reached"
    assert session.shutdown_called


@pytest.mark.parametrize("duration", [True, 29, 3601, "60"])
def test_grant_rejects_unsafe_duration(duration):
    with pytest.raises((TypeError, ValueError)):
        grant(max_duration_seconds=duration)


def test_grant_rejects_invalid_identifiers():
    with pytest.raises(ValueError, match="room_name"):
        grant(room_name="not a valid room")


def test_runtime_rejects_zero_concurrency():
    async def authorize(_ctx):
        return grant()

    with pytest.raises(ValueError, match="max_concurrent_sessions"):
        LiveKitAgentRuntime(
            authorize=authorize,
            build_agent=lambda _grant: object(),
            max_concurrent_sessions=0,
        )



def test_registers_livekit_rtc_session_entrypoint():
    registered = {}

    class FakeServer:
        def rtc_session(self, *, agent_name):
            registered["agent_name"] = agent_name

            def decorator(function):
                registered["entrypoint"] = function
                return function

            return decorator

    async def authorize(_ctx):
        return grant()

    runtime = LiveKitAgentRuntime(
        authorize=authorize,
        build_agent=lambda _grant: object(),
        session_factory=lambda **kwargs: FakeSession(**kwargs),
        room_options_factory=fake_room_options,
    )
    from mehr_ai_studio.realtime.livekit_runtime import register_livekit_agent

    entrypoint = register_livekit_agent(FakeServer(), runtime)
    assert registered["agent_name"] == "mehr-ai-studio"
    assert registered["entrypoint"] is entrypoint


def test_agent_builder_failure_still_cleans_up_session():
    session = FakeSession(video_sampler=None)

    async def authorize(_ctx):
        return grant()

    def fail_build(_grant):
        raise RuntimeError("agent configuration failed")

    runtime = LiveKitAgentRuntime(
        authorize=authorize,
        build_agent=fail_build,
        session_factory=lambda **kwargs: session,
        room_options_factory=fake_room_options,
    )
    with pytest.raises(RuntimeError, match="agent configuration failed"):
        run(runtime.run(FakeContext()))
    assert session.shutdown_called



def test_microphone_is_rejected_without_explicit_consent():
    async def authorize(_ctx):
        return grant(microphone_consent=False)

    runtime = LiveKitAgentRuntime(
        authorize=authorize,
        build_agent=lambda _grant: object(),
        session_factory=lambda **kwargs: FakeSession(**kwargs),
        room_options_factory=fake_room_options,
    )
    with pytest.raises(LiveSessionRejected, match="microphone input"):
        run(runtime.run(FakeContext()))



def test_default_livekit_sdk_factories_construct_real_sdk_objects():
    livekit_agents = pytest.importorskip("livekit.agents")
    from livekit.agents import AgentSession, room_io

    from mehr_ai_studio.realtime.livekit_runtime import LiveKitAgentRuntime

    session = LiveKitAgentRuntime._default_session_factory(video_sampler=None)
    options = LiveKitAgentRuntime._room_options(grant())
    assert isinstance(session, AgentSession)
    assert isinstance(options, room_io.RoomOptions)
    assert options.audio_input is True
    assert options.video_input is False
    assert options.participant_identity == "user_1"
    session.shutdown(drain=False)
