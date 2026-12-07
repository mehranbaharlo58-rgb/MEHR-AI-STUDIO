"""Loopback-only Persian browser UI for construction daily reports."""

from __future__ import annotations

import json
import os
import sqlite3
from http import HTTPStatus

from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import HTMLResponse, JSONResponse, Response
from starlette.routing import Route

from .site_daily_report import generate_site_daily_report
from .site_report_history import SiteReportHistory
from .provider import ProviderError, ProviderNotConfigured, generate_text
from .config import settings

MAX_REQUEST_BYTES = 64 * 1024

INDEX_HTML = r"""<!doctype html>
<html lang="fa" dir="rtl">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="theme-color" content="#111827">
<title>مهر | گزارش روزانه کارگاه</title>
<style>
:root{color-scheme:dark;--bg:#0b1220;--panel:#111c2e;--line:#26364d;--muted:#9aabc2;--text:#edf3fb;--accent:#38bdf8;--accent2:#0e7490}
*{box-sizing:border-box}body{margin:0;background:linear-gradient(145deg,#0b1220,#101d31);color:var(--text);font-family:Tahoma,Arial,sans-serif;line-height:1.8}
main{width:min(980px,calc(100% - 28px));margin:28px auto 60px}.top{padding:24px 26px;border:1px solid var(--line);border-radius:20px;background:#111c2e}
.kicker{color:var(--accent);font-size:13px;font-weight:bold}.top h1{font-size:25px;margin:6px 0}.top p{color:var(--muted);margin:0}
form{margin-top:18px}.grid{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:14px}.panel{background:rgba(17,28,46,.96);border:1px solid var(--line);border-radius:16px;padding:18px;margin-bottom:14px}.panel h2{font-size:16px;margin:0 0 14px}
.field{display:flex;flex-direction:column;gap:6px}.field label{font-size:13px;color:#cbd8e8}.field input,.field textarea{width:100%;border:1px solid #344760;background:#0b1525;color:var(--text);border-radius:10px;padding:11px 12px;font:inherit;outline:none}.field input:focus,.field textarea:focus{border-color:var(--accent)}.field textarea{min-height:96px;resize:vertical}.hint{font-size:11px;color:var(--muted)}
.actions{display:flex;gap:10px;flex-wrap:wrap;margin:16px 0}.btn{border:0;border-radius:10px;padding:11px 18px;font:inherit;font-weight:bold;cursor:pointer}.primary{background:var(--accent);color:#082032}.secondary{background:#26364d;color:var(--text)}.btn:disabled{opacity:.55;cursor:wait}
#status{color:var(--muted);font-size:13px;min-height:26px}#output{display:none;white-space:pre-wrap;direction:rtl;text-align:right;background:#07101d;border:1px solid var(--line);border-radius:12px;padding:16px;overflow-wrap:anywhere;font:13px/2 Tahoma,Arial,sans-serif;max-height:620px;overflow:auto}
.notice{color:#fcd38d;font-size:12px;border-right:3px solid #d97706;padding:8px 12px;background:#2b2118;border-radius:8px}
@media(max-width:680px){.grid{grid-template-columns:1fr}.top{padding:20px}.top h1{font-size:21px}}
</style>
</head>
<body>
<main>
<header class="top">
<div class="kicker">MEHR AI STUDIO · ابزار محلی</div>
<h1>گزارش روزانه کارگاه</h1>
<p>اطلاعات واقعی کارگاه را وارد کنید و گزارش فارسی ساختاریافته بگیرید.</p>
</header>
<form id="report-form">
<section class="panel">
<h2>مشخصات پروژه</h2>
<div class="grid">
<div class="field"><label for="project_name">نام پروژه *</label><input id="project_name" required maxlength="200" placeholder="مثلاً ساختمان اداری"></div>
<div class="field"><label for="report_date">تاریخ گزارش *</label><input id="report_date" type="date" required></div>
<div class="field"><label for="site_location">محل پروژه *</label><input id="site_location" required maxlength="200" placeholder="شهر و نشانی کارگاه"></div>
<div class="field"><label for="supervisor">مسئول گزارش *</label><input id="supervisor" required maxlength="160" placeholder="نام مسئول"></div>
<div class="field"><label for="weather">وضعیت هوا</label><input id="weather" maxlength="160" placeholder="مثلاً نیمه‌ابری"></div>
</div>
</section>
<section class="panel">
<h2>عملیات و منابع</h2>
<div class="grid">
<div class="field"><label for="work_items">فعالیت‌های انجام‌شده * <span class="hint">هر مورد در یک خط</span></label><textarea id="work_items" required placeholder="اجرای آرماتوربندی فونداسیون"></textarea></div>
<div class="field"><label for="workforce">نیروی انسانی <span class="hint">هر مورد در یک خط</span></label><textarea id="workforce" placeholder="۶ نفر آرماتوربند"></textarea></div>
<div class="field"><label for="equipment">ماشین‌آلات و تجهیزات</label><textarea id="equipment" placeholder="دستگاه خم و برش"></textarea></div>
<div class="field"><label for="materials">مصالح مصرفی یا ورودی</label><textarea id="materials" placeholder="۲ تن میلگرد"></textarea></div>
</div>
</section>
<section class="panel">
<h2>ایمنی، موانع و برنامه</h2>
<div class="grid">
<div class="field"><label for="safety_observations">ملاحظات ایمنی</label><textarea id="safety_observations"></textarea></div>
<div class="field"><label for="incidents">حوادث و رویدادها</label><textarea id="incidents"></textarea></div>
<div class="field"><label for="delays">تأخیرها و موانع</label><textarea id="delays"></textarea></div>
<div class="field"><label for="next_day_plan">برنامه روز آینده</label><textarea id="next_day_plan"></textarea></div>
</div>
<div class="field" style="margin-top:14px"><label for="notes">توضیحات تکمیلی</label><textarea id="notes"></textarea></div>
</section>
<div class="field" style="margin:14px 0"><label><input id="use_ai" type="checkbox" style="width:auto"> بازنویسی اختیاری با هوش مصنوعی (ارسال اطلاعات این گزارش به ارائه‌دهنده تنظیم‌شده)</label><span class="hint">در حالت پیش‌فرض خاموش است. خروجی AI باید از نظر اعداد و واقعیت‌های کارگاه بازبینی شود.</span></div>\n<div class="notice">گزارش فقط بر اساس داده‌های واردشده تولید می‌شود. صحت میدانی، احجام، نقشه‌ها و انطباق مقررات را تأیید نمی‌کند.</div>
<div class="actions"><button class="btn primary" id="generate" type="submit">تولید گزارش</button><button class="btn secondary" type="reset">پاک کردن فرم</button></div>
<div id="status" role="status" aria-live="polite"></div>
</form>
<section class="panel" id="result-panel" aria-live="polite" style="display:none">
<h2>گزارش تولیدشده</h2>
<div class="actions"><button class="btn primary" id="copy" type="button">کپی گزارش</button><button class="btn secondary" id="download" type="button">ذخیره فایل متنی</button></div>
<pre id="output"></pre>
</section>
<section class="panel" id="history-panel">
<h2>سوابق گزارش‌های ذخیره‌شده</h2>
<div id="history-list" aria-live="polite">در حال دریافت سوابق…</div>
</section>
</main>
<script>
const form=document.getElementById('report-form');
const statusEl=document.getElementById('status');
const output=document.getElementById('output');
const resultPanel=document.getElementById('result-panel');
const listFields=['work_items','workforce','equipment','materials','safety_observations','incidents','delays','next_day_plan'];
let latestReport='';
const today=new Date();
document.getElementById('report_date').value=[today.getFullYear(),String(today.getMonth()+1).padStart(2,'0'),String(today.getDate()).padStart(2,'0')].join('-');
function value(id){return document.getElementById(id).value.trim()}
async function loadHistory(){
 const host=document.getElementById('history-list');
 try{
  const response=await fetch('/api/reports/daily?limit=20');const data=await response.json();
  if(!response.ok)throw new Error(data.message||'خطا در دریافت سوابق');
  host.replaceChildren();
  if(!data.reports.length){host.textContent='هنوز گزارشی ذخیره نشده است.';return}
  for(const item of data.reports){
   const button=document.createElement('button');button.type='button';button.className='btn secondary';
   button.style.margin='4px';button.textContent=item.report_date+' · '+item.project_name+' · '+item.site_location;
   button.addEventListener('click',async()=>{
    const detail=await fetch('/api/reports/daily/'+encodeURIComponent(item.report_id));const result=await detail.json();
    if(!detail.ok){statusEl.textContent=result.message||'خطا در دریافت گزارش';return}
    latestReport=result.report.markdown;output.textContent=latestReport;output.style.display='block';resultPanel.style.display='block';statusEl.textContent='گزارش ذخیره‌شده بارگذاری شد.';
   });host.append(button);
  }
 }catch(error){host.textContent=error.message||'دریافت سوابق ممکن نشد.'}
}
function lines(id){return value(id).split(/\r?\n/).map(x=>x.trim()).filter(Boolean)}
form.addEventListener('submit',async event=>{
 event.preventDefault();
 const button=document.getElementById('generate');
 button.disabled=true;statusEl.textContent='در حال تولید گزارش…';
 const payload={};
 for(const id of ['project_name','report_date','site_location','supervisor','weather','notes'])payload[id]=value(id);
 for(const id of listFields)payload[id]=lines(id);
 try{
  const response=await fetch('/api/reports/daily',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(payload)});
  const data=await response.json();
  if(!response.ok)throw new Error(data.message||'خطا در تولید گزارش');
  latestReport=data.markdown;output.textContent=latestReport;output.style.display='block';resultPanel.style.display='block';statusEl.textContent='گزارش تولید و در سوابق محلی ذخیره شد.';loadHistory();
 }catch(error){statusEl.textContent=error.message||'ارتباط با سرویس برقرار نشد.'}
 finally{button.disabled=false}
});
document.getElementById('copy').addEventListener('click',async()=>{
 try{await navigator.clipboard.writeText(latestReport);statusEl.textContent='گزارش کپی شد.'}
 catch{statusEl.textContent='کپی خودکار در این مرورگر مجاز نیست؛ متن گزارش را انتخاب و کپی کنید.'}
});
document.getElementById('download').addEventListener('click',()=>{
 const blob=new Blob([latestReport],{type:'text/markdown;charset=utf-8'});
 const url=URL.createObjectURL(blob);const a=document.createElement('a');a.href=url;a.download='mehr-site-daily-report.md';a.click();URL.revokeObjectURL(url);
});
form.addEventListener('reset',()=>{resultPanel.style.display='none';latestReport='';statusEl.textContent='فرم پاک شد.'});
loadHistory();
</script>
</body>
</html>"""


def _response_headers(response: Response) -> Response:
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "no-referrer"
    response.headers["Cache-Control"] = "no-store"
    response.headers["Content-Security-Policy"] = (
        "default-src 'self'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; "
        "connect-src 'self'; img-src 'self' data:; object-src 'none'; "
        "base-uri 'none'; frame-ancestors 'none'"
    )
    return response


async def index(_: Request) -> Response:
    return _response_headers(HTMLResponse(INDEX_HTML))


async def create_daily_report(request: Request) -> Response:
    content_type = request.headers.get("content-type", "").split(";", 1)[0].strip().lower()
    if content_type != "application/json":
        return _response_headers(JSONResponse(
            {"ok": False, "error": "content_type_required", "message": "درخواست باید JSON باشد."},
            status_code=HTTPStatus.UNSUPPORTED_MEDIA_TYPE,
        ))
    body_parts = []
    body_size = 0
    async for chunk in request.stream():
        body_size += len(chunk)
        if body_size > MAX_REQUEST_BYTES:
            return _response_headers(JSONResponse(
                {"ok": False, "error": "request_too_large", "message": "حجم درخواست بیش از حد مجاز است."},
                status_code=HTTPStatus.REQUEST_ENTITY_TOO_LARGE,
            ))
        body_parts.append(chunk)
    body = b"".join(body_parts)
    try:
        payload = json.loads(body)
    except (json.JSONDecodeError, UnicodeDecodeError):
        return _response_headers(JSONResponse(
            {"ok": False, "error": "invalid_json", "message": "ساختار JSON معتبر نیست."},
            status_code=HTTPStatus.BAD_REQUEST,
        ))
    if not isinstance(payload, dict):
        return _response_headers(JSONResponse(
            {"ok": False, "error": "invalid_payload", "message": "بدنه درخواست باید یک شیء JSON باشد."},
            status_code=HTTPStatus.BAD_REQUEST,
        ))
    allowed = {
        "project_name", "report_date", "site_location", "supervisor", "work_items",
        "workforce", "equipment", "materials", "weather", "safety_observations",
        "incidents", "delays", "next_day_plan", "notes", "use_ai",
    }
    unknown = set(payload) - allowed
    if unknown:
        return _response_headers(JSONResponse(
            {"ok": False, "error": "unknown_fields", "message": "فیلدهای ناشناخته در درخواست وجود دارد."},
            status_code=HTTPStatus.BAD_REQUEST,
        ))
    use_ai = payload.get("use_ai", False)
    if not isinstance(use_ai, bool):
        return _response_headers(JSONResponse(
            {"ok": False, "error": "validation_error", "message": "use_ai must be a boolean"},
            status_code=HTTPStatus.BAD_REQUEST,
        ))
    report_payload = {key: value for key, value in payload.items() if key != "use_ai"}
    try:
        result = generate_site_daily_report(**report_payload)
    except (TypeError, ValueError) as exc:
        return _response_headers(JSONResponse(
            {"ok": False, "error": "validation_error", "message": str(exc)},
            status_code=HTTPStatus.BAD_REQUEST,
        ))
    if use_ai:
        try:
            ai_result = generate_text(
                prompt=(
                    "بازنویسی حرفه‌ای گزارش روزانه کارگاه به فارسی. فقط متن داده‌شده را روان "
                    "کن؛ هیچ عدد، نام، فعالیت، تاریخ، مقدار یا واقعیتی را اضافه، حذف یا تغییر "
                    "نده. اگر داده‌ای مبهم است، بدون حدس حفظ کن. خروجی فقط Markdown باشد.\n\n"
                    + result["markdown"]
                ),
                system="تو ویراستار فنی گزارش‌های کارگاهی هستی. هیچ واقعیتی را جعل یا استنتاج نکن.",
            )
            result["markdown"] = ai_result["text"]
            result["generation_mode"] = "ai_rewritten"
            result["provider_model"] = ai_result.get("model")
        except ProviderNotConfigured:
            return _response_headers(JSONResponse(
                {"ok": False, "error": "provider_not_configured",
                 "message": "ارائه‌دهنده هوش مصنوعی تنظیم نشده است."},
                status_code=HTTPStatus.SERVICE_UNAVAILABLE,
            ))
        except ProviderError:
            return _response_headers(JSONResponse(
                {"ok": False, "error": "provider_error",
                 "message": "ارتباط با ارائه‌دهنده هوش مصنوعی ناموفق بود."},
                status_code=HTTPStatus.BAD_GATEWAY,
            ))
    else:
        result["generation_mode"] = "deterministic"
    try:
        saved = SiteReportHistory().save(result, payload)
    except (OSError, sqlite3.Error, ValueError):
        return _response_headers(JSONResponse(
            {"ok": False, "error": "persistence_error",
             "message": "گزارش تولید شد اما ذخیره‌سازی محلی انجام نشد."},
            status_code=HTTPStatus.INTERNAL_SERVER_ERROR,
        ))
    result["history"] = saved
    return _response_headers(JSONResponse(result))


async def list_daily_reports(request: Request) -> Response:
    raw_limit = request.query_params.get("limit", "20")
    try:
        limit = int(raw_limit)
        reports = SiteReportHistory().list_recent(limit)
    except (ValueError, OSError, sqlite3.Error):
        return _response_headers(JSONResponse(
            {"ok": False, "error": "invalid_history_request",
             "message": "درخواست سوابق معتبر نیست."},
            status_code=HTTPStatus.BAD_REQUEST,
        ))
    return _response_headers(JSONResponse({"ok": True, "reports": reports}))


async def get_daily_report(request: Request) -> Response:
    try:
        record = SiteReportHistory().get(request.path_params["report_id"])
    except (OSError, sqlite3.Error):
        return _response_headers(JSONResponse(
            {"ok": False, "error": "history_unavailable",
             "message": "خواندن سوابق محلی ممکن نیست."},
            status_code=HTTPStatus.INTERNAL_SERVER_ERROR,
        ))
    if record is None:
        return _response_headers(JSONResponse(
            {"ok": False, "error": "report_not_found",
             "message": "گزارش موردنظر پیدا نشد."},
            status_code=HTTPStatus.NOT_FOUND,
        ))
    return _response_headers(JSONResponse({"ok": True, "report": record}))


async def ai_status(_: Request) -> Response:
    configured = bool(
        settings.provider_base_url and settings.provider_api_key and settings.provider_model
    )
    return _response_headers(JSONResponse({
        "ok": True,
        "configured": configured,
        "mode": "openai_compatible" if configured else "deterministic_only",
        "model": settings.provider_model if configured else None,
    }))


async def health(_: Request) -> Response:
    return _response_headers(JSONResponse({"ok": True, "service": "mehr-site-report-local"}))


app = Starlette(routes=[
    Route("/", index, methods=["GET"]),
    Route("/api/reports/daily", create_daily_report, methods=["POST"]),\n    Route("/api/reports/daily", list_daily_reports, methods=["GET"]),\n    Route("/api/reports/daily/{report_id:str}", get_daily_report, methods=["GET"]),
    Route("/health", health, methods=["GET"]),\n    Route("/api/ai/status", ai_status, methods=["GET"]),
])


def main() -> None:
    """Start a loopback-only browser app; non-loopback binds are forbidden."""
    import uvicorn

    host = os.getenv("MEHR_SITE_HOST", "127.0.0.1").strip()
    if host not in {"127.0.0.1", "localhost", "::1"}:
        raise ValueError("The construction report web UI is loopback-only; public binds are forbidden.")
    try:
        port = int(os.getenv("MEHR_SITE_PORT", "8765"))
    except ValueError as exc:
        raise ValueError("MEHR_SITE_PORT must be an integer") from exc
    if not 1 <= port <= 65535:
        raise ValueError("MEHR_SITE_PORT must be between 1 and 65535")
    uvicorn.run(app, host=host, port=port, proxy_headers=False, access_log=False)


if __name__ == "__main__":
    main()
