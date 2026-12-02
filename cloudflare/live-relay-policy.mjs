// Pure validation and accounting rules for the server-owned Realtime WebSocket relay.
// The relay must call these functions before forwarding client events to OpenAI.
export const LIVE_RELAY_LIMITS = Object.freeze({
  sessionDurationMs: 10 * 60 * 1000,
  maxClientMessageBytes: 700 * 1024,
  maxAudioChunkBytes: 48 * 1024,
  // 24 kHz mono PCM16 for ten minutes is 28.8 MB; 27 MiB stays below that.
  maxAudioInputBytes: 27 * 1024 * 1024,
  maxImageFrameBytes: 512 * 1024,
  maxImageFrames: 300,
  maxImageInputBytes: 16 * 1024 * 1024,
  maxResponseCount: 16,
  maxOutputTokensPerResponse: 512,
  maxOutputTokensPerSession: 8192,
  maxOutputAudioBytes: 32 * 1024 * 1024,
});

const CLIENT_EVENT_TYPES = new Set([
  "input_audio_buffer.append",
  "input_audio_buffer.commit",
  "input_audio_buffer.clear",
  "conversation.item.create",
  "response.create",
  "response.cancel",
]);

function byteLength(value) {
  return new TextEncoder().encode(value).byteLength;
}

function base64ByteLength(value) {
  if (typeof value !== "string" || value.length === 0 ||
      value.length % 4 !== 0 ||
      !/^(?:[A-Za-z0-9+/]{4})*(?:[A-Za-z0-9+/]{2}==|[A-Za-z0-9+/]{3}=)?$/.test(value)) return null;
  const padding = value.endsWith("==") ? 2 : value.endsWith("=") ? 1 : 0;
  return (value.length / 4) * 3 - padding;
}

function decodeJpegDataUri(value) {
  if (typeof value !== "string" || !value.startsWith("data:image/jpeg;base64,")) return null;
  const encoded = value.slice("data:image/jpeg;base64,".length);
  const bytes = base64ByteLength(encoded);
  if (bytes === null || bytes < 4) return null;
  try {
    const binary = atob(encoded);
    if (binary.length !== bytes || binary.charCodeAt(0) !== 0xff ||
        binary.charCodeAt(1) !== 0xd8 || binary.charCodeAt(bytes - 2) !== 0xff ||
        binary.charCodeAt(bytes - 1) !== 0xd9) return null;
    return bytes;
  } catch { return null; }
}

export function createLiveRelayCounters() {
  return {
    audioInputBytes: 0,
    imageInputBytes: 0,
    imageFrames: 0,
    responseCount: 0,
    outputTokens: 0,
    outputAudioBytes: 0,
    seenClientEventIds: new Set(),
    seenClientEventIdOrder: [],
    seenServerEventIds: new Set(),
    seenServerEventIdOrder: [],
  };
}

function rememberBoundedEventId(set, order, id, capacity = 2048) {
  if (!id) return;
  set.add(id);
  order.push(id);
  if (order.length > capacity) set.delete(order.shift());
}

export function validateLiveRelayClientMessage(raw, counters, limits = LIVE_RELAY_LIMITS) {
  if (typeof raw !== "string" || byteLength(raw) > limits.maxClientMessageBytes) {
    return { ok: false, error: "client_message_too_large" };
  }

  let event;
  try { event = JSON.parse(raw); } catch { return { ok: false, error: "invalid_json" }; }
  if (!event || typeof event !== "object" || Array.isArray(event) ||
      typeof event.type !== "string" || !CLIENT_EVENT_TYPES.has(event.type)) {
    return { ok: false, error: "client_event_not_allowed" };
  }

  if (event.event_id !== undefined) {
    if (typeof event.event_id !== "string" || event.event_id.length > 128 ||
        counters.seenClientEventIds.has(event.event_id)) {
      return { ok: false, error: "duplicate_or_invalid_event_id" };
    }
  }

  let audioBytes = 0;
  let imageBytes = 0;
  let imageFrames = 0;

  if (event.type === "input_audio_buffer.append") {
    audioBytes = base64ByteLength(event.audio);
    if (audioBytes === null || audioBytes > limits.maxAudioChunkBytes) {
      return { ok: false, error: "audio_chunk_invalid_or_too_large" };
    }
    if (counters.audioInputBytes + audioBytes > limits.maxAudioInputBytes) {
      return { ok: false, error: "audio_input_limit_reached" };
    }
  }

  if (event.type === "conversation.item.create") {
    const item = event.item;
    if (!item || item.type !== "message" || item.role !== "user" ||
        !Array.isArray(item.content) || item.content.length < 1 || item.content.length > 4) {
      return { ok: false, error: "conversation_item_not_allowed" };
    }
    for (const part of item.content) {
      if (!part || !["input_text", "input_image"].includes(part.type)) {
        return { ok: false, error: "conversation_content_not_allowed" };
      }
      if (part.type === "input_text" &&
          (typeof part.text !== "string" || part.text.length > 4000)) {
        return { ok: false, error: "input_text_invalid_or_too_large" };
      }
      if (part.type === "input_image") {
        const size = decodeJpegDataUri(part.image_url);
        if (size === null || size > limits.maxImageFrameBytes) {
          return { ok: false, error: "image_must_be_bounded_jpeg_data_uri" };
        }
        imageBytes += size;
        imageFrames += 1;
      }
    }
    if (counters.imageFrames + imageFrames > limits.maxImageFrames ||
        counters.imageInputBytes + imageBytes > limits.maxImageInputBytes) {
      return { ok: false, error: "image_input_limit_reached" };
    }
  }

  if (event.type === "response.create" && event.response !== undefined) {
    const requested = event.response?.max_output_tokens;
    if (requested !== undefined &&
        (!Number.isInteger(requested) || requested < 1 || requested > limits.maxOutputTokensPerResponse)) {
      return { ok: false, error: "response_output_limit_exceeded" };
    }
  }

  if (event.event_id) rememberBoundedEventId(counters.seenClientEventIds, counters.seenClientEventIdOrder, event.event_id);
  counters.audioInputBytes += audioBytes;
  counters.imageInputBytes += imageBytes;
  counters.imageFrames += imageFrames;
  return { ok: true, event, audioBytes, imageBytes, imageFrames };
}

export function accountLiveRelayServerEvent(event, counters, limits = LIVE_RELAY_LIMITS) {
  if (!event || typeof event !== "object" || Array.isArray(event) || typeof event.type !== "string") {
    return { ok: false, error: "invalid_provider_event", close: true };
  }
  if (event.event_id && counters.seenServerEventIds.has(event.event_id)) {
    return { ok: true, duplicate: true, close: false };
  }
  if (event.event_id) rememberBoundedEventId(counters.seenServerEventIds, counters.seenServerEventIdOrder, event.event_id);

  let outputAudioBytes = 0;
  if (event.type === "response.output_audio.delta") {
    outputAudioBytes = base64ByteLength(event.delta);
    if (outputAudioBytes === null ||
        counters.outputAudioBytes + outputAudioBytes > limits.maxOutputAudioBytes) {
      return { ok: false, error: "output_audio_limit_reached", close: true };
    }
  }

  let responseCount = 0;
  let outputTokens = 0;
  if (event.type === "response.done") {
    responseCount = 1;
    const usage = event.response?.usage;
    outputTokens = Number.isInteger(usage?.output_tokens) && usage.output_tokens >= 0
      ? usage.output_tokens : 0;
    if (counters.responseCount + responseCount > limits.maxResponseCount ||
        counters.outputTokens + outputTokens > limits.maxOutputTokensPerSession) {
      return { ok: false, error: "session_response_limit_reached", close: true };
    }
  }

  counters.outputAudioBytes += outputAudioBytes;
  counters.responseCount += responseCount;
  counters.outputTokens += outputTokens;
  return { ok: true, duplicate: false, close: false, outputAudioBytes, responseCount, outputTokens };
}
