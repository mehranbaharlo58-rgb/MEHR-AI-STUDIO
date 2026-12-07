"""Receive-only Pipecat probe; no STT, LLM, TTS, or paid provider is configured."""

from __future__ import annotations

import asyncio

from loguru import logger
from pipecat.pipeline.pipeline import Pipeline
from pipecat.pipeline.worker import (
    PipelineParams,
    PipelineWorker,
    ProcessorUnusablePolicy,
)
from pipecat.processors.frame_processor import FrameDirection, FrameProcessor
from pipecat.transports.livekit.transport import LiveKitParams, LiveKitTransport
from pipecat.workers.runner import WorkerRunner

from experiments.pipecat_livekit_probe.config import ProbeConfig


class MediaFrameCounter(FrameProcessor):
    """Count media frame metadata only; never retain or log media payloads."""

    def __init__(self) -> None:
        super().__init__(name="mehr-media-frame-counter")
        self.audio_frames = 0
        self.video_frames = 0
        self.other_frames = 0
        self._reported_frames = 0

    async def process_frame(self, frame, direction: FrameDirection) -> None:
        await super().process_frame(frame, direction)
        frame_name = type(frame).__name__.lower()
        if "audio" in frame_name:
            self.audio_frames += 1
        elif "image" in frame_name or "video" in frame_name:
            self.video_frames += 1
        else:
            self.other_frames += 1

        total = self.audio_frames + self.video_frames
        if total and total // 100 > self._reported_frames // 100:
            self._reported_frames = total
            logger.info(
                "media frames observed: audio={}, video={}",
                self.audio_frames,
                self.video_frames,
            )
        await self.push_frame(frame, direction)


async def main() -> None:
    config = ProbeConfig.from_env()
    transport = LiveKitTransport(
        url=config.url,
        token=config.token,
        room_name=config.room,
        params=LiveKitParams(
            audio_in_enabled=True,
            video_in_enabled=True,
            audio_out_enabled=False,
            video_out_enabled=False,
        ),
    )
    probe = MediaFrameCounter()
    pipeline = Pipeline([transport.input(), probe])
    worker = PipelineWorker(
        pipeline,
        params=PipelineParams(enable_metrics=False, enable_usage_metrics=False),
        processor_unusable_policy=ProcessorUnusablePolicy.END,
    )
    runner = WorkerRunner()
    await runner.add_workers(worker)
    logger.info("MEHR receive-only media probe starting for room {}", config.room)
    await runner.run()


if __name__ == "__main__":
    asyncio.run(main())
