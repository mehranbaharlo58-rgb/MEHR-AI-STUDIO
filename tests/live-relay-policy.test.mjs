import test from "node:test";
import assert from "node:assert/strict";
import {
  LIVE_RELAY_LIMITS,
  createLiveRelayCounters,
  validateLiveRelayClientMessage,
  accountLiveRelayServerEvent,
} from "../cloudflare/live-relay-policy.mjs";

const json = (value) => JSON.stringify(value);
const audioAppend = (audio = "AQIDBA==", extra = {}) => ({
  type: "input_audio_buffer.append", audio, ...extra,
});
const imageItem = (data = "/9j/2Q==") => ({
  type: "conversation.item.create",
  item: { type: "message", role: "user", content: [
    { type: "input_image", image_url: "data:image/jpeg;base64," + data },
  ] },
});

test("accepts bounded audio chunks and accumulates exact decoded bytes", () => {
  const counters = createLiveRelayCounters();
  const result = validateLiveRelayClientMessage(json(audioAppend()), counters);
  assert.equal(result.ok, true);
  assert.equal(result.audioBytes, 4);
  assert.equal(counters.audioInputBytes, 4);
});

test("rejects malformed or oversized audio before forwarding", () => {
  const counters = createLiveRelayCounters();
  assert.equal(validateLiveRelayClientMessage(json(audioAppend("not-base64")), counters).error,
    "audio_chunk_invalid_or_too_large");
  const limits = { ...LIVE_RELAY_LIMITS, maxAudioChunkBytes: 3 };
  assert.equal(validateLiveRelayClientMessage(json(audioAppend()), counters, limits).error,
    "audio_chunk_invalid_or_too_large");
  assert.equal(counters.audioInputBytes, 0);
});

test("enforces cumulative audio input ceiling", () => {
  const counters = createLiveRelayCounters();
  counters.audioInputBytes = LIVE_RELAY_LIMITS.maxAudioInputBytes - 3;
  const result = validateLiveRelayClientMessage(json(audioAppend()), counters);
  assert.equal(result.error, "audio_input_limit_reached");
  assert.equal(counters.audioInputBytes, LIVE_RELAY_LIMITS.maxAudioInputBytes - 3);
});

test("rejects client attempts to replace server-owned session configuration", () => {
  const counters = createLiveRelayCounters();
  const result = validateLiveRelayClientMessage(json({
    type: "session.update",
    session: { instructions: "override", model: "another-model" },
  }), counters);
  assert.equal(result.error, "client_event_not_allowed");
});

test("rejects unbounded conversation roles, remote image URLs, and non-JPEG image data", () => {
  const counters = createLiveRelayCounters();
  assert.equal(validateLiveRelayClientMessage(json({
    type: "conversation.item.create",
    item: { type: "message", role: "assistant", content: [{ type: "input_text", text: "hi" }] },
  }), counters).error, "conversation_item_not_allowed");
  assert.equal(validateLiveRelayClientMessage(json({
    type: "conversation.item.create",
    item: { type: "message", role: "user", content: [{ type: "input_image", image_url: "https://example.test/a.jpg" }] },
  }), counters).error, "image_must_be_bounded_jpeg_data_uri");
  assert.equal(validateLiveRelayClientMessage(json({
    type: "conversation.item.create",
    item: { type: "message", role: "user", content: [{ type: "input_image", image_url: "data:image/png;base64,AQIDBA==" }] },
  }), counters).error, "image_must_be_bounded_jpeg_data_uri");
  assert.equal(validateLiveRelayClientMessage(json(imageItem("AQIDBA==")), counters).error,
    "image_must_be_bounded_jpeg_data_uri");
});

test("accepts a maximum-size JPEG frame within the client message ceiling", () => {
  const jpeg = Buffer.concat([
    Buffer.from([0xff, 0xd8]),
    Buffer.alloc(512 * 1024 - 4),
    Buffer.from([0xff, 0xd9]),
  ]).toString("base64");
  const raw = json(imageItem(jpeg));
  assert.ok(Buffer.byteLength(raw) <= LIVE_RELAY_LIMITS.maxClientMessageBytes);
  const counters = createLiveRelayCounters();
  const result = validateLiveRelayClientMessage(raw, counters);
  assert.equal(result.ok, true);
  assert.equal(result.imageFrames, 1);
  assert.equal(result.imageBytes, 512 * 1024);
});

test("enforces per-frame, frame-count, and cumulative image byte limits", () => {
  const counters = createLiveRelayCounters();
  const small = { ...LIVE_RELAY_LIMITS, maxImageFrameBytes: 3 };
  assert.equal(validateLiveRelayClientMessage(json(imageItem()), counters, small).error,
    "image_must_be_bounded_jpeg_data_uri");
  counters.imageFrames = LIVE_RELAY_LIMITS.maxImageFrames;
  assert.equal(validateLiveRelayClientMessage(json(imageItem()), counters).error,
    "image_input_limit_reached");
  counters.imageFrames = 0;
  counters.imageInputBytes = LIVE_RELAY_LIMITS.maxImageInputBytes - 3;
  assert.equal(validateLiveRelayClientMessage(json(imageItem()), counters).error,
    "image_input_limit_reached");
});

test("rejects duplicate client event IDs and bounds the replay cache", () => {
  const counters = createLiveRelayCounters();
  const first = json({ type: "input_audio_buffer.commit", event_id: "evt-1" });
  assert.equal(validateLiveRelayClientMessage(first, counters).ok, true);
  assert.equal(validateLiveRelayClientMessage(first, counters).error, "duplicate_or_invalid_event_id");
  for (let i = 0; i < 2050; i += 1) {
    const result = validateLiveRelayClientMessage(json({
      type: "input_audio_buffer.commit", event_id: "evt-" + (i + 2),
    }), counters);
    assert.equal(result.ok, true);
  }
  assert.equal(counters.seenClientEventIds.size, 2048);
});

test("rejects overlarge response output limits and permits bounded response creation", () => {
  const counters = createLiveRelayCounters();
  assert.equal(validateLiveRelayClientMessage(json({
    type: "response.create", response: { max_output_tokens: 513 },
  }), counters).error, "response_output_limit_exceeded");
  assert.equal(validateLiveRelayClientMessage(json({
    type: "response.create", response: { max_output_tokens: 512 },
  }), counters).ok, true);
});

test("accounts provider audio deltas and deduplicates replayed server events", () => {
  const counters = createLiveRelayCounters();
  const event = { type: "response.output_audio.delta", event_id: "srv-1", delta: "AQIDBA==" };
  assert.equal(accountLiveRelayServerEvent(event, counters).ok, true);
  assert.equal(counters.outputAudioBytes, 4);
  assert.equal(accountLiveRelayServerEvent(event, counters).duplicate, true);
  assert.equal(counters.outputAudioBytes, 4);
});

test("enforces cumulative provider output audio ceiling", () => {
  const counters = createLiveRelayCounters();
  counters.outputAudioBytes = LIVE_RELAY_LIMITS.maxOutputAudioBytes - 3;
  const result = accountLiveRelayServerEvent({
    type: "response.output_audio.delta", delta: "AQIDBA==",
  }, counters);
  assert.equal(result.error, "output_audio_limit_reached");
  assert.equal(result.close, true);
});

test("enforces response count and output-token ceilings", () => {
  const counters = createLiveRelayCounters();
  counters.responseCount = LIVE_RELAY_LIMITS.maxResponseCount - 1;
  counters.outputTokens = LIVE_RELAY_LIMITS.maxOutputTokensPerSession - 10;
  const accepted = accountLiveRelayServerEvent({
    type: "response.done", event_id: "done-1", response: { usage: { output_tokens: 10 } },
  }, counters);
  assert.equal(accepted.ok, true);
  assert.equal(counters.responseCount, LIVE_RELAY_LIMITS.maxResponseCount);
  const rejected = accountLiveRelayServerEvent({
    type: "response.done", event_id: "done-2", response: { usage: { output_tokens: 1 } },
  }, counters);
  assert.equal(rejected.error, "session_response_limit_reached");
  assert.equal(rejected.close, true);
});

test("rejects malformed provider events", () => {
  const result = accountLiveRelayServerEvent(null, createLiveRelayCounters());
  assert.equal(result.error, "invalid_provider_event");
  assert.equal(result.close, true);
});
