import pytest

from mehr_ai_studio.site_daily_report import generate_site_daily_report


def test_generates_persian_report_from_supplied_facts():
    result = generate_site_daily_report(
        project_name="ساختمان اداری",
        report_date="2026-12-04",
        site_location="گرگان",
        supervisor="مهندس ناظر",
        work_items=["اجرای آرماتوربندی فونداسیون"],
        workforce=["۶ نفر آرماتوربند"],
        equipment=["دستگاه خم و برش"],
        materials=["۲ تن میلگرد"],
        safety_observations=["استفاده از کلاه ایمنی"],
        incidents=[],
        delays=["تأخیر در تأمین مصالح"],
        next_day_plan=["بازرسی آرماتوربندی"],
    )
    assert result["ok"] is True
    assert result["report_date"] == "2026-12-04"
    assert "گزارش روزانه کارگاه" in result["markdown"]
    assert "اجرای آرماتوربندی فونداسیون" in result["markdown"]
    assert "تأخیر در تأمین مصالح" in result["markdown"]
    assert result["completeness"]["work_items"] == 1
    assert any("No field verification" in item for item in result["limitations"])


@pytest.mark.parametrize(
    "kwargs",
    [
        {"project_name": "", "site_location": "گرگان", "supervisor": "ناظر"},
        {"project_name": "پروژه", "site_location": "", "supervisor": "ناظر"},
        {"project_name": "پروژه", "site_location": "گرگان", "supervisor": ""},
    ],
)
def test_requires_project_location_and_supervisor(kwargs):
    base = {
        "project_name": "پروژه",
        "report_date": "2026-12-04",
        "site_location": "گرگان",
        "supervisor": "ناظر",
        "work_items": ["فعالیت"],
    }
    base.update(kwargs)
    with pytest.raises(ValueError):
        generate_site_daily_report(**base)


def test_rejects_invalid_date_and_empty_work_items():
    base = {
        "project_name": "پروژه",
        "report_date": "04/12/2026",
        "site_location": "گرگان",
        "supervisor": "ناظر",
        "work_items": ["فعالیت"],
    }
    with pytest.raises(ValueError, match="YYYY-MM-DD"):
        generate_site_daily_report(**base)
    base["report_date"] = "2026-12-04"
    base["work_items"] = [" ", ""]
    with pytest.raises(ValueError, match="work item"):
        generate_site_daily_report(**base)


def test_rejects_non_string_list_entries():
    with pytest.raises(TypeError):
        generate_site_daily_report(
            project_name="پروژه",
            report_date="2026-12-04",
            site_location="گرگان",
            supervisor="ناظر",
            work_items=["فعالیت"],
            workforce=[4],
        )


def test_empty_optional_sections_are_explicit():
    result = generate_site_daily_report(
        project_name="پروژه",
        report_date="2026-12-04",
        site_location="گرگان",
        supervisor="ناظر",
        work_items=["فعالیت"],
    )
    assert "ثبت نشده" in result["markdown"]
    assert "موردی گزارش نشده" in result["markdown"]


@pytest.mark.parametrize(
    ("field", "limit"),
    [
        ("project_name", 200),
        ("site_location", 200),
        ("supervisor", 160),
        ("weather", 160),
        ("notes", 4000),
    ],
)
def test_rejects_text_fields_over_documented_limits(field, limit):
    payload = {
        "project_name": "پروژه",
        "report_date": "2026-12-04",
        "site_location": "گرگان",
        "supervisor": "ناظر",
        "work_items": ["فعالیت"],
    }
    payload[field] = "x" * (limit + 1)
    with pytest.raises(ValueError, match="at most"):
        generate_site_daily_report(**payload)


def test_rejects_list_item_over_500_characters():
    with pytest.raises(ValueError, match="items must be at most"):
        generate_site_daily_report(
            project_name="پروژه",
            report_date="2026-12-04",
            site_location="گرگان",
            supervisor="ناظر",
            work_items=["x" * 501],
        )


def test_rejects_more_than_100_list_items():
    with pytest.raises(ValueError, match="at most 100 items"):
        generate_site_daily_report(
            project_name="پروژه",
            report_date="2026-12-04",
            site_location="گرگان",
            supervisor="ناظر",
            work_items=["فعالیت"] * 101,
        )


@pytest.mark.parametrize("date_value", ["20261204", "2026-W49-1", "2026-12-4"])
def test_requires_exact_iso_calendar_date_format(date_value):
    with pytest.raises(ValueError, match="YYYY-MM-DD"):
        generate_site_daily_report(
            project_name="پروژه",
            report_date=date_value,
            site_location="گرگان",
            supervisor="ناظر",
            work_items=["فعالیت"],
        )
