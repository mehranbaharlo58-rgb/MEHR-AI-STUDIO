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
      unauthorized: "کلید دسترسی رد شد؛ مقدار secret سمت Worker را بررسی کن.",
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
