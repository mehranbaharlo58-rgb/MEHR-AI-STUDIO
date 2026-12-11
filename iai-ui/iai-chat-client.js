const MAX_MESSAGES = 20;
const MAX_MESSAGE_CHARS = 12_000;

function normalizeEndpoint(endpoint) {
  let parsed;
  try { parsed = new URL(endpoint); } catch { throw new Error("نشانی API معتبر نیست."); }
  if (parsed.protocol !== "https:" && parsed.hostname !== "localhost" && parsed.hostname !== "127.0.0.1") {
    throw new Error("اتصال API باید از HTTPS استفاده کند.");
  }
  if (parsed.username || parsed.password || parsed.search || parsed.hash) {
    throw new Error("نشانی API نباید اطلاعات ورود یا پارامتر اضافی داشته باشد.");
  }
  return parsed.toString().replace(/\/$/, "");
}

function validateToken(token) {
  if (typeof token !== "string" || token.trim().length < 32) {
    throw new Error("کلید دسترسی باید حداقل ۳۲ نویسه داشته باشد.");
  }
  return token.trim();
}

async function parseResponse(response) {
  let payload;
  try { payload = await response.json(); } catch { throw new Error("پاسخ سرور قابل خواندن نیست."); }
  if (!response.ok || payload?.ok !== true) {
    const messages = {
      unauthorized: "نشست یا کلید دسترسی معتبر نیست؛ دوباره متصل شو.",
      challenge_failed: "اعتبارسنجی امنیتی تأیید نشد؛ دوباره تلاش کن.",
      session_rate_limited: "تعداد تلاش‌ها زیاد است؛ کمی بعد دوباره تلاش کن.",
      generation_rate_limited: "درخواست‌های گفتگو به حد مجاز رسیده‌اند؛ کمی بعد تلاش کن.",
      guest_access_not_configured: "اتصال مهمان هنوز روی سرویس پیکربندی نشده است.",
      origin_not_allowed: "مبدأ این صفحه در Worker مجاز نیست.",
      provider_unavailable: "ارائه‌دهنده مدل موقتاً پاسخ نمی‌دهد.",
      ai_quota_or_billing_limit: "محدودیت سهمیه یا اعتبار سرویس هوش مصنوعی فعال شده است.",
      workers_ai_binding_missing: "اتصال Workers AI روی Worker فعال نیست.",
      invalid_messages: "ساختار پیام گفتگو معتبر نیست.",
      request_too_large: "حجم گفتگو از حد مجاز بیشتر است.",
      provider_response_invalid: "پاسخ مدل معتبر نیست."
    };
    throw new Error(messages[payload?.error] || "درخواست به موتور هوش مصنوعی ناموفق بود.");
  }
  return payload;
}

export function createIaiChatClient({ endpoint, token, fetchImpl = globalThis.fetch }) {
  const base = normalizeEndpoint(endpoint);
  const secret = validateToken(token);
  if (typeof fetchImpl !== "function") throw new Error("Fetch API در این محیط در دسترس نیست.");

  async function request(path, init = {}) {
    let response;
    try {
      response = await fetchImpl(base + path, {
        ...init,
        headers: {
          "Authorization": "Bearer " + secret,
          "Content-Type": "application/json",
          ...(init.headers || {})
        },
        cache: "no-store",
        credentials: "omit",
        redirect: "error"
      });
    } catch {
      throw new Error("ارتباط امن با API برقرار نشد؛ نشانی و وضعیت Worker را بررسی کن.");
    }
    return parseResponse(response);
  }

  return Object.freeze({
    async health() {
      const payload = await request("/api/health", { method: "GET" });
      if (payload.provider_configured !== true) throw new Error("اتصال مدل در Worker پیکربندی نشده است.");
      return { model: payload.model || "configured" };
    },
    async send(messages) {
      if (!Array.isArray(messages) || messages.length < 1 || messages.length > MAX_MESSAGES) {
        throw new Error("تعداد پیام‌های گفتگو خارج از محدوده مجاز است.");
      }
      let total = 0;
      const normalized = messages.map(message => {
        if (!message || !["user", "assistant"].includes(message.role) ||
            typeof message.content !== "string" || !message.content.trim() ||
            message.content.length > MAX_MESSAGE_CHARS) {
          throw new Error("ساختار پیام گفتگو معتبر نیست.");
        }
        total += message.content.length;
        return { role: message.role, content: message.content.trim() };
      });
      if (total > 16_000 || normalized.at(-1).role !== "user") {
        throw new Error("حجم یا ترتیب پیام‌های گفتگو معتبر نیست.");
      }
      const payload = await request("/api/generate", {
        method: "POST",
        body: JSON.stringify({ messages: normalized })
      });
      if (typeof payload.generated?.text !== "string" || !payload.generated.text.trim()) {
        throw new Error("پاسخ مدل خالی یا نامعتبر است.");
      }
      return { text: payload.generated.text, model: payload.generated.model || null };
    }
  });
}


export async function createIaiGuestChatClient({ endpoint, turnstileToken, fetchImpl = globalThis.fetch }) {
  const base = normalizeEndpoint(endpoint);
  if (typeof fetchImpl !== "function") throw new Error("Fetch API در این محیط در دسترس نیست.");
  if (typeof turnstileToken !== "string" || !turnstileToken.trim() || turnstileToken.length > 2048) {
    throw new Error("اعتبارسنجی امنیتی کامل نشد؛ دوباره تلاش کن.");
  }
  let response;
  try {
    response = await fetchImpl(base + "/api/session", {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ turnstileToken }), cache: "no-store", credentials: "omit", redirect: "error"
    });
  } catch { throw new Error("ارتباط امن با سرویس IAI برقرار نشد."); }
  const session = await parseResponse(response);
  if (typeof session.token !== "string" || !Number.isInteger(session.expires_in) || session.expires_in < 1) {
    throw new Error("پاسخ نشست مهمان معتبر نیست.");
  }
  let token = session.token;
  const expiresAt = Date.now() + session.expires_in * 1000;
  async function send(messages) {
    if (!token || Date.now() >= expiresAt) {
      token = "";
      throw new Error("نشست گفتگو منقضی شده است؛ اعتبارسنجی را دوباره انجام بده.");
    }
    if (!Array.isArray(messages) || messages.length < 1 || messages.length > MAX_MESSAGES) {
      throw new Error("تعداد پیام‌های گفتگو خارج از محدوده مجاز است.");
    }
    let total = 0;
    const normalized = messages.map(message => {
      if (!message || !["user", "assistant"].includes(message.role) ||
          typeof message.content !== "string" || !message.content.trim() ||
          message.content.length > MAX_MESSAGE_CHARS) throw new Error("ساختار پیام گفتگو معتبر نیست.");
      total += message.content.length;
      return { role: message.role, content: message.content.trim() };
    });
    if (total > 16_000 || normalized.at(-1).role !== "user") throw new Error("حجم یا ترتیب پیام‌های گفتگو معتبر نیست.");
    let result;
    try {
      result = await fetchImpl(base + "/api/generate", {
        method: "POST",
        headers: { "Authorization": "Bearer " + token, "Content-Type": "application/json" },
        body: JSON.stringify({ messages: normalized }), cache: "no-store", credentials: "omit", redirect: "error"
      });
    } catch { throw new Error("ارتباط امن با API برقرار نشد."); }
    const payload = await parseResponse(result);
    if (typeof payload.generated?.text !== "string" || !payload.generated.text.trim()) throw new Error("پاسخ مدل خالی یا نامعتبر است.");
    return { text: payload.generated.text, model: payload.generated.model || null };
  }
  return Object.freeze({ send, clear() { token = ""; }, expiresAt });
}
