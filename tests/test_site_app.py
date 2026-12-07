"""Tests for the local Persian construction report browser app."""

import json
from types import SimpleNamespace

import pytest
from starlette.testclient import TestClient

from mehr_ai_studio import site_app


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("MEHR_SITE_REPORT_DB", str(tmp_path / "site-reports.sqlite3"))
    return TestClient(site_app.app)


def test_home_page_is_persian_rtl_and_has_no_remote_assets(client):
    response = client.get("/")
    assert response.status_code == 200
    assert 'lang="fa" dir="rtl"' in response.text
    assert "گزارش روزانه کارگاه" in response.text
    assert "https://" not in response.text
    assert response.headers["X-Frame-Options"] == "DENY"
    assert "frame-ancestors 'none'" in response.headers["Content-Security-Policy"]


def test_health_endpoint(client):
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"ok": True, "service": "mehr-site-report-local"}


def test_daily_report_api_returns_markdown_and_completeness(client):
    response = client.post(
        "/api/reports/daily",
        json={
            "project_name": "ساختمان اداری",
            "report_date": "2026-12-04",
            "site_location": "گرگان",
            "supervisor": "مهندس ناظر",
            "work_items": ["اجرای آرماتوربندی"],
            "workforce": ["۶ نفر"],
            "incidents": [],
        },
    )
    assert response.status_code == 200
    result = response.json()
    assert result["ok"] is True
    assert "گزارش روزانه کارگاه" in result["markdown"]
    assert result["completeness"]["work_items"] == 1


def test_daily_report_api_rejects_missing_required_fields(client):
    response = client.post(
        "/api/reports/daily",
        json={"project_name": "پروژه", "work_items": ["فعالیت"]},
    )
    assert response.status_code == 400
    assert response.json()["error"] == "validation_error"


def test_daily_report_api_rejects_unknown_fields(client):
    response = client.post(
        "/api/reports/daily",
        json={
            "project_name": "پروژه",
            "report_date": "2026-12-04",
            "site_location": "گرگان",
            "supervisor": "ناظر",
            "work_items": ["فعالیت"],
            "tenant_id": "attacker-controlled",
        },
    )
    assert response.status_code == 400
    assert response.json()["error"] == "unknown_fields"


def test_daily_report_api_requires_json_content_type(client):
    response = client.post(
        "/api/reports/daily",
        content="not-json",
        headers={"content-type": "text/plain"},
    )
    assert response.status_code == 415
    assert response.json()["error"] == "content_type_required"


def test_daily_report_api_rejects_malformed_json(client):
    response = client.post(
        "/api/reports/daily",
        content="{",
        headers={"content-type": "application/json"},
    )
    assert response.status_code == 400
    assert response.json()["error"] == "invalid_json"


def test_daily_report_api_rejects_oversized_request(client):
    response = client.post(
        "/api/reports/daily",
        content=json.dumps({"notes": "x" * (site_app.MAX_REQUEST_BYTES + 1)}),
        headers={"content-type": "application/json"},
    )
    assert response.status_code == 413
    assert response.json()["error"] == "request_too_large"


def test_main_forbids_public_network_bind(monkeypatch):
    monkeypatch.setenv("MEHR_SITE_HOST", "0.0.0.0")
    with pytest.raises(ValueError, match="loopback-only"):
        site_app.main()


def test_main_defaults_to_loopback(monkeypatch):
    import uvicorn

    calls = {}
    monkeypatch.delenv("MEHR_SITE_HOST", raising=False)
    monkeypatch.delenv("MEHR_SITE_PORT", raising=False)
    monkeypatch.setattr(uvicorn, "run", lambda app, **kwargs: calls.update(kwargs))
    monkeypatch.setattr(site_app, "app", "fake-asgi-app")

    site_app.main()

    assert calls == {
        "host": "127.0.0.1",
        "port": 8765,
        "proxy_headers": False,
        "access_log": False,
    }



def test_daily_report_is_persisted_and_available_in_history_api(client):
    created = client.post(
        "/api/reports/daily",
        json={
            "project_name": "پروژه آزمایشی",
            "report_date": "2026-12-06",
            "site_location": "گرگان",
            "supervisor": "ناظر",
            "work_items": ["بتن‌ریزی"],
        },
    )
    assert created.status_code == 200
    report_id = created.json()["history"]["report_id"]

    listed = client.get("/api/reports/daily?limit=5")
    assert listed.status_code == 200
    assert listed.json()["reports"][0]["report_id"] == report_id

    detail = client.get(f"/api/reports/daily/{report_id}")
    assert detail.status_code == 200
    assert "بتن‌ریزی" in detail.json()["report"]["markdown"]
    assert detail.json()["report"]["payload"]["project_name"] == "پروژه آزمایشی"


def test_history_api_returns_404_for_unknown_report(client):
    response = client.get("/api/reports/daily/not-a-real-report")
    assert response.status_code == 404
    assert response.json()["error"] == "report_not_found"


def test_history_api_rejects_invalid_limit(client):
    response = client.get("/api/reports/daily?limit=0")
    assert response.status_code == 400
    assert response.json()["error"] == "invalid_history_request"



def test_ai_rewrite_requires_explicit_provider_configuration(client, monkeypatch):
    monkeypatch.setattr(site_app, "settings", SimpleNamespace(
        provider_base_url="", provider_api_key="", provider_model=""
    ))
    response = client.post(
        "/api/reports/daily",
        json={
            "project_name": "پروژه",
            "report_date": "2026-12-06",
            "site_location": "گرگان",
            "supervisor": "ناظر",
            "work_items": ["اجرای فونداسیون"],
            "use_ai": True,
        },
    )
    assert response.status_code == 503
    assert response.json()["error"] == "provider_not_configured"


def test_ai_rewrite_uses_existing_compatible_provider_and_persists_result(client, monkeypatch):
    monkeypatch.setattr(
        site_app,
        "generate_text",
        lambda prompt, system: {"text": "# گزارش بازنویسی‌شده", "model": "mock-model"},
    )
    response = client.post(
        "/api/reports/daily",
        json={
            "project_name": "پروژه",
            "report_date": "2026-12-06",
            "site_location": "گرگان",
            "supervisor": "ناظر",
            "work_items": ["اجرای فونداسیون"],
            "use_ai": True,
        },
    )
    assert response.status_code == 200
    result = response.json()
    assert result["generation_mode"] == "ai_rewritten"
    assert result["provider_model"] == "mock-model"
    assert result["markdown"] == "# گزارش بازنویسی‌شده"
    detail = client.get(f"/api/reports/daily/{result['history']['report_id']}")
    assert detail.json()["report"]["markdown"] == "# گزارش بازنویسی‌شده"


def test_ai_status_does_not_expose_provider_secret(client, monkeypatch):
    monkeypatch.setattr(site_app, "settings", SimpleNamespace(
        provider_base_url="http://localhost:11434/v1",
        provider_api_key="private-test-key",
        provider_model="local-model",
    ))
    response = client.get("/api/ai/status")
    assert response.status_code == 200
    assert response.json() == {
        "ok": True, "configured": True,
        "mode": "openai_compatible", "model": "local-model",
    }
    assert "private-test-key" not in response.text
