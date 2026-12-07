"""Deterministic Persian construction site daily-report generator.

This module formats operator-supplied facts. It does not infer, verify, or
certify site conditions, quantities, safety compliance, or legal compliance.
"""
import re
from datetime import date
from typing import Any

_TEXT_LIMITS = {
    "report_date": 10,
    "project_name": 200,
    "site_location": 200,
    "supervisor": 160,
    "weather": 160,
    "notes": 4000,
}
_MAX_LIST_ITEMS = 100
_MAX_LIST_ITEM_LENGTH = 500


def _clean_text(value: str, field: str, *, required: bool = False) -> str:
    if not isinstance(value, str):
        raise TypeError(f"{field} must be a string")
    cleaned = value.strip()
    if required and not cleaned:
        raise ValueError(f"{field} is required")
    limit = _TEXT_LIMITS[field]
    if len(cleaned) > limit:
        raise ValueError(f"{field} must be at most {limit} characters")
    return cleaned


def _clean_list(values: list[str], field: str) -> list[str]:
    if not isinstance(values, list):
        raise TypeError(f"{field} must be a list of strings")
    if len(values) > _MAX_LIST_ITEMS:
        raise ValueError(f"{field} must contain at most {_MAX_LIST_ITEMS} items")
    if any(not isinstance(item, str) for item in values):
        raise TypeError(f"{field} must contain only strings")
    cleaned = [item.strip() for item in values if item.strip()]
    if any(len(item) > _MAX_LIST_ITEM_LENGTH for item in cleaned):
        raise ValueError(
            f"{field} items must be at most {_MAX_LIST_ITEM_LENGTH} characters"
        )
    return cleaned


def generate_site_daily_report(
    project_name: str,
    report_date: str,
    site_location: str,
    supervisor: str,
    work_items: list[str],
    workforce: list[str] | None = None,
    equipment: list[str] | None = None,
    materials: list[str] | None = None,
    weather: str = "",
    safety_observations: list[str] | None = None,
    incidents: list[str] | None = None,
    delays: list[str] | None = None,
    next_day_plan: list[str] | None = None,
    notes: str = "",
) -> dict[str, Any]:
    """Validate supplied site facts and render a Persian Markdown report."""
    project_name = _clean_text(project_name, "project_name", required=True)
    site_location = _clean_text(site_location, "site_location", required=True)
    supervisor = _clean_text(supervisor, "supervisor", required=True)
    weather = _clean_text(weather, "weather")
    notes = _clean_text(notes, "notes")
    date_value = _clean_text(report_date, "report_date", required=True)
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", date_value):
        raise ValueError("report_date must use YYYY-MM-DD format")
    try:
        parsed_date = date.fromisoformat(date_value)
    except ValueError as exc:
        raise ValueError("report_date must use YYYY-MM-DD format") from exc

    fields = {
        "work_items": _clean_list(work_items, "work_items"),
        "workforce": _clean_list(workforce or [], "workforce"),
        "equipment": _clean_list(equipment or [], "equipment"),
        "materials": _clean_list(materials or [], "materials"),
        "safety_observations": _clean_list(safety_observations or [], "safety_observations"),
        "incidents": _clean_list(incidents or [], "incidents"),
        "delays": _clean_list(delays or [], "delays"),
        "next_day_plan": _clean_list(next_day_plan or [], "next_day_plan"),
    }
    if not fields["work_items"]:
        raise ValueError("at least one work item is required")

    def section(title: str, items: list[str], empty: str = "ثبت نشده") -> str:
        body = "\n".join(f"- {item}" for item in items) if items else f"- {empty}"
        return f"### {title}\n{body}"

    lines = [
        f"# گزارش روزانه کارگاه — {project_name}",
        "",
        f"- **تاریخ:** {parsed_date.isoformat()}",
        f"- **محل پروژه:** {site_location}",
        f"- **مسئول گزارش:** {supervisor}",
        f"- **وضعیت هوا:** {weather or 'ثبت نشده'}",
        "",
        section("عملیات و فعالیت‌های انجام‌شده", fields["work_items"]),
        "",
        section("نیروی انسانی", fields["workforce"]),
        "",
        section("ماشین‌آلات و تجهیزات", fields["equipment"]),
        "",
        section("مصالح مصرفی یا ورودی", fields["materials"]),
        "",
        section("ملاحظات ایمنی", fields["safety_observations"]),
        "",
        section("حوادث و رویدادها", fields["incidents"], "موردی گزارش نشده"),
        "",
        section("تأخیرها و موانع", fields["delays"], "موردی گزارش نشده"),
        "",
        section("برنامه روز آینده", fields["next_day_plan"]),
        "",
        f"### توضیحات تکمیلی\n{notes or '—'}",
        "",
        (
            "> این گزارش صرفاً بر اساس اطلاعات واردشده تهیه شده است؛ صحت میدانی، مقادیر اجرایی، "
            "انطباق با نقشه‌ها و مقررات، و کفایت اقدامات ایمنی باید توسط مسئول صلاحیت‌دار بررسی شود."
        ),
    ]
    report = "\n".join(lines)
    return {
        "ok": True,
        "project_name": project_name,
        "report_date": parsed_date.isoformat(),
        "completeness": {
            "work_items": len(fields["work_items"]),
            "workforce_entries": len(fields["workforce"]),
            "equipment_entries": len(fields["equipment"]),
            "materials_entries": len(fields["materials"]),
            "safety_entries": len(fields["safety_observations"]),
            "incident_entries": len(fields["incidents"]),
            "delay_entries": len(fields["delays"]),
            "next_day_tasks": len(fields["next_day_plan"]),
        },
        "markdown": report,
        "limitations": [
            "Generated only from user-supplied information.",
            "No field verification, quantity takeoff, drawing analysis, or compliance certification.",
        ],
    }
