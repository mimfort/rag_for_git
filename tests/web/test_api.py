"""Тесты API-роутера reviewer.web.api.

Не требуют реального Postgres — используют фейковый ReviewHistory.
"""
from __future__ import annotations

import pathlib
from datetime import datetime, timezone

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from reviewer.config.settings import Settings
from reviewer.web.api import make_router

_DIST_INDEX = (
    pathlib.Path(__file__).resolve().parent.parent.parent
    / "web" / "frontend" / "dist" / "index.html"
)


@pytest.mark.skipif(not _DIST_INDEX.exists(), reason="фронт не собран (web/frontend/dist)")
def test_spa_fallback_serves_index_on_client_routes():
    """SPA-fallback: клиентские роуты при прямом запросе/обновлении отдают index.html
    (а не 404), несуществующий /api/* остаётся JSON-404."""
    from reviewer.config.settings import Settings
    from reviewer.web.app import create_app

    client = TestClient(create_app(Settings()))
    for route in ("/", "/runs", "/runs/11"):
        r = client.get(route)
        assert r.status_code == 200, route
        assert "text/html" in r.headers["content-type"], route
    r = client.get("/api/does-not-exist")
    assert r.status_code == 404
    assert "application/json" in r.headers["content-type"]


# ---------------------------------------------------------------------------
# Фейковый стор
# ---------------------------------------------------------------------------

_NOW = datetime.now(timezone.utc).isoformat()

_FAKE_RUN = {
    "id": 1,
    "created_at": _NOW,
    "repo": "owner/repo",
    "pr_number": 42,
    "base_sha": "abc1234",
    "head_sha": "def5678",
    "model": "anthropic/claude-sonnet-4.5",
    "model_verify": None,
    "dry_run": False,
    "started_at": _NOW,
    "finished_at": _NOW,
    "duration_ms": 1500,
    "status": "ok",
    "files_reviewed": 3,
    "files_skipped": 0,
    "files_failed": 0,
    "findings_analyzed": 5,
    "findings_kept": 3,
    "verify_rejected": 2,
    "comments_inline": 2,
    "comments_summary": 1,
    "usage": {"analyze": {"calls": 3, "input_tokens": 1000, "output_tokens": 200,
                           "cache_read_tokens": 0, "cost": 0.01}},
    "total_cost": 0.01,
    "error_text": None,
}

_FAKE_RUN_WITH_FINDINGS = {
    **_FAKE_RUN,
    "findings": [
        {
            "id": 1,
            "file": "reviewer/app.py",
            "line": 10,
            "category": "correctness",
            "severity": "high",
            "confidence": 0.9,
            "is_real": True,
            "published": True,
            "inline": True,
            "fingerprint": "abc123",
            "message": "Потенциальный NullPointerException",
        },
    ],
}

_FAKE_STATS = {
    "total_runs": 10,
    "total_cost": 0.5,
    "avg_cost_per_run": 0.05,
    "total_findings": 30,
    "verify_reject_rate": 0.2,
    "cost_over_time": [{"date": "2026-06-01", "cost": 0.1}],
    "runs_over_time": [{"date": "2026-06-01", "count": 3}],
    "findings_by_category": [{"category": "correctness", "count": 15}],
    "findings_by_severity": [{"severity": "high", "count": 10}],
}


_FAKE_TRACE_STEPS = [
    {
        "id": 1,
        "run_id": 1,
        "seq": 1,
        "stage": "analyze",
        "unit": "reviewer/app.py",
        "kind": "prompt",
        "name": None,
        "text": "Текст промпта",
        "tool_calls": None,
        "tokens": 0,
        "cost": 0.0,
        "created_at": _NOW,
    },
    {
        "id": 2,
        "run_id": 1,
        "seq": 2,
        "stage": "analyze",
        "unit": "reviewer/app.py",
        "kind": "llm_call",
        "name": None,
        "text": "Рассуждение модели",
        "tool_calls": [{"name": "search_code", "args": {"query": "def connect"}}],
        "tokens": 250,
        "cost": 0.005,
        "created_at": _NOW,
    },
]


_FAKE_QUALITY = {
    "trend": [
        {"date": _NOW, "task_key": "PRI-999", "prs": [1], "expected_core": 12,
         "predicted": 6, "hit_core": 5, "core_recall": 0.4167, "precision": 0.83},
    ],
    "aggregate": {"n_measured": 1, "no_measurement": 2, "core_recall_median": 0.4167,
                  "core_recall_mean": 0.4167, "denominator_median": 12},
    "bulk": {"n_measured": 1, "core_recall_median": 0.4167},
    "misses": [{"category": "tests/", "count": 3}],
    "bulk_threshold": 10,
    "no_measurement_by_status": {"no_brief": 2},
}


class FakeHistory:
    """Фейковый ReviewHistory для тестов без БД."""

    def list_runs(
        self,
        repo=None,
        status=None,
        limit: int = 50,
        offset: int = 0,
    ) -> list[dict]:
        runs = [_FAKE_RUN]
        if repo is not None:
            runs = [r for r in runs if r["repo"] == repo]
        if status is not None:
            runs = [r for r in runs if r["status"] == status]
        return runs[offset: offset + limit]

    def get_run(self, run_id: int) -> dict | None:
        if run_id == 1:
            return _FAKE_RUN_WITH_FINDINGS
        return None

    def get_trace(self, run_id: int) -> list[dict]:
        if run_id == 1:
            return _FAKE_TRACE_STEPS
        return []

    def stage_breakdown(self, run_id: int) -> list[dict]:
        from reviewer.web.history import aggregate_stages, merge_stage_costs
        if run_id != 1:
            return []
        usage_by_stage = {"analyze": {"fresh_in": 100, "output": 0,
                                       "cache_write": 0, "cache_read": 0}}
        return merge_stage_costs(aggregate_stages(_FAKE_TRACE_STEPS), usage_by_stage)

    def stats(self, days: int = 30) -> dict:
        return _FAKE_STATS

    def days_since_last_run(self, repo: str) -> int | None:
        if any(r["repo"] == repo for r in self.list_runs(repo=repo)):
            return 0
        return None

    def brief_quality_trend(self, days: int = 90, repo: str | None = None) -> dict:
        return _FAKE_QUALITY


# ---------------------------------------------------------------------------
# Фикстура: TestClient с фейковым стором
# ---------------------------------------------------------------------------

@pytest.fixture
def client() -> TestClient:
    app = FastAPI()
    router = make_router(FakeHistory())
    app.include_router(router)
    return TestClient(app)


@pytest.fixture
def client_with_auth() -> TestClient:
    """TestClient с включённой Basic Auth."""
    app = FastAPI()
    settings = Settings(web_admin_user="admin", web_admin_password="secret")
    router = make_router(FakeHistory(), settings)
    app.include_router(router)
    return TestClient(app)


def test_quality_endpoint_returns_trend(client):
    """GET /api/quality отдаёт динамику метрики качества брифа."""
    response = client.get("/api/quality?days=90")
    assert response.status_code == 200
    body = response.json()
    assert body["trend"][0]["task_key"] == "PRI-999"
    assert body["bulk_threshold"] == 10


def test_quality_endpoint_validates_days(client):
    """days вне диапазона 1..365 отклоняется валидацией FastAPI."""
    assert client.get("/api/quality?days=0").status_code == 422


# ---------------------------------------------------------------------------
# Тесты /api/runs
# ---------------------------------------------------------------------------

def test_list_runs_returns_200(client):
    resp = client.get("/api/runs")
    assert resp.status_code == 200
    data = resp.json()
    assert "runs" in data
    assert isinstance(data["runs"], list)
    assert "limit" in data
    assert "offset" in data


def test_list_runs_contains_expected_fields(client):
    resp = client.get("/api/runs")
    runs = resp.json()["runs"]
    assert len(runs) == 1
    run = runs[0]
    assert run["repo"] == "owner/repo"
    assert run["pr_number"] == 42
    assert run["status"] == "ok"
    assert run["total_cost"] == 0.01


def test_list_runs_filter_by_repo_found(client):
    resp = client.get("/api/runs", params={"repo": "owner/repo"})
    assert resp.status_code == 200
    runs = resp.json()["runs"]
    assert len(runs) == 1


def test_list_runs_filter_by_repo_not_found(client):
    resp = client.get("/api/runs", params={"repo": "other/repo"})
    assert resp.status_code == 200
    runs = resp.json()["runs"]
    assert len(runs) == 0


def test_list_runs_filter_by_status(client):
    resp = client.get("/api/runs", params={"status": "ok"})
    assert resp.status_code == 200
    runs = resp.json()["runs"]
    assert all(r["status"] == "ok" for r in runs)


def test_list_runs_pagination(client):
    resp = client.get("/api/runs", params={"limit": 10, "offset": 0})
    assert resp.status_code == 200
    data = resp.json()
    assert data["limit"] == 10
    assert data["offset"] == 0


# ---------------------------------------------------------------------------
# Тесты /api/runs/{id}
# ---------------------------------------------------------------------------

def test_get_run_200(client):
    resp = client.get("/api/runs/1")
    assert resp.status_code == 200
    data = resp.json()
    assert data["id"] == 1
    assert data["repo"] == "owner/repo"
    assert "findings" in data
    assert isinstance(data["findings"], list)
    assert len(data["findings"]) == 1


def test_get_run_findings_fields(client):
    resp = client.get("/api/runs/1")
    f = resp.json()["findings"][0]
    assert "file" in f
    assert "line" in f
    assert "category" in f
    assert "severity" in f
    assert "confidence" in f
    assert "is_real" in f
    assert "published" in f
    assert "inline" in f
    assert "fingerprint" in f
    assert "message" in f


def test_get_run_404_for_unknown_id(client):
    resp = client.get("/api/runs/999")
    assert resp.status_code == 404
    assert "не найден" in resp.json()["detail"].lower() or "404" in str(resp.status_code)


# ---------------------------------------------------------------------------
# Тесты /api/stats
# ---------------------------------------------------------------------------

def test_get_stats_200(client):
    resp = client.get("/api/stats")
    assert resp.status_code == 200
    data = resp.json()
    assert data["total_runs"] == 10
    assert data["total_cost"] == 0.5
    assert data["avg_cost_per_run"] == 0.05
    assert data["total_findings"] == 30
    assert data["verify_reject_rate"] == 0.2


def test_get_stats_time_series(client):
    resp = client.get("/api/stats")
    data = resp.json()
    assert isinstance(data["cost_over_time"], list)
    assert isinstance(data["runs_over_time"], list)
    cost_point = data["cost_over_time"][0]
    assert "date" in cost_point
    assert "cost" in cost_point
    runs_point = data["runs_over_time"][0]
    assert "date" in runs_point
    assert "count" in runs_point


def test_get_stats_breakdown(client):
    resp = client.get("/api/stats")
    data = resp.json()
    assert isinstance(data["findings_by_category"], list)
    assert isinstance(data["findings_by_severity"], list)
    cat = data["findings_by_category"][0]
    assert "category" in cat and "count" in cat
    sev = data["findings_by_severity"][0]
    assert "severity" in sev and "count" in sev


def test_get_stats_custom_days(client):
    resp = client.get("/api/stats", params={"days": 7})
    assert resp.status_code == 200


def test_get_stats_days_validation(client):
    """days должен быть в диапазоне 1..365."""
    resp = client.get("/api/stats", params={"days": 0})
    assert resp.status_code == 422

    resp = client.get("/api/stats", params={"days": 366})
    assert resp.status_code == 422


# ---------------------------------------------------------------------------
# Тесты /api/runs/{id}/trace
# ---------------------------------------------------------------------------

def test_get_trace_200(client):
    """GET /api/runs/1/trace возвращает 200 и список шагов."""
    resp = client.get("/api/runs/1/trace")
    assert resp.status_code == 200
    data = resp.json()
    assert "steps" in data
    assert isinstance(data["steps"], list)
    assert len(data["steps"]) == 2


def test_get_trace_step_fields(client):
    """Каждый шаг трейса содержит обязательные поля."""
    resp = client.get("/api/runs/1/trace")
    steps = resp.json()["steps"]
    s = steps[0]
    for key in ("seq", "stage", "unit", "kind", "name", "text", "tool_calls", "tokens", "cost"):
        assert key in s, f"Отсутствует поле шага: {key}"


def test_get_trace_step_values(client):
    """Значения полей первого шага совпадают с фейковыми данными."""
    resp = client.get("/api/runs/1/trace")
    s = resp.json()["steps"][0]
    assert s["stage"] == "analyze"
    assert s["unit"] == "reviewer/app.py"
    assert s["kind"] == "prompt"
    assert s["text"] == "Текст промпта"
    assert s["tokens"] == 0
    assert s["tool_calls"] is None


def test_get_trace_llm_call_has_tool_calls(client):
    """Шаг llm_call содержит непустой tool_calls."""
    resp = client.get("/api/runs/1/trace")
    steps = resp.json()["steps"]
    llm_steps = [s for s in steps if s["kind"] == "llm_call"]
    assert len(llm_steps) >= 1
    s = llm_steps[0]
    assert s["tool_calls"] is not None
    assert s["tool_calls"][0]["name"] == "search_code"


def test_get_trace_empty_for_unknown_run(client):
    """GET /api/runs/999/trace возвращает пустой список шагов (не 404)."""
    resp = client.get("/api/runs/999/trace")
    assert resp.status_code == 200
    data = resp.json()
    assert data["steps"] == []


def test_get_trace_contains_stage_breakdown(client):
    """Ответ трейса содержит разрез by_stage: шаги/payload + расход по стадиям."""
    resp = client.get("/api/runs/1/trace")
    assert resp.status_code == 200
    data = resp.json()
    assert "by_stage" in data
    by_stage = {r["stage"]: r for r in data["by_stage"]}
    assert by_stage["analyze"]["steps"] == 2
    assert by_stage["analyze"]["cost"] is not None


def test_get_trace_stage_breakdown_empty_for_unknown_run(client):
    """Прогон без трейса — by_stage пустой список, а не ошибка."""
    resp = client.get("/api/runs/999/trace")
    assert resp.status_code == 200
    assert resp.json()["by_stage"] == []


# ---------------------------------------------------------------------------
# Тесты Basic Auth
# ---------------------------------------------------------------------------

def test_auth_disabled_by_default(client):
    """Без заданных учётных данных API доступен без аутентификации."""
    resp = client.get("/api/runs")
    assert resp.status_code == 200


def test_auth_enabled_no_credentials_returns_401(client_with_auth):
    """При включённой auth запрос без credentials возвращает 401."""
    resp = client_with_auth.get("/api/runs")
    assert resp.status_code == 401
    assert "WWW-Authenticate" in resp.headers
    assert "Basic" in resp.headers["WWW-Authenticate"]


def test_auth_enabled_wrong_credentials_returns_401(client_with_auth):
    """Неверные учётные данные возвращают 401."""
    resp = client_with_auth.get(
        "/api/runs",
        auth=("admin", "wrong"),
    )
    assert resp.status_code == 401


def test_auth_enabled_wrong_username_returns_401(client_with_auth):
    """Неверный логин (но верный пароль) тоже отклоняется — проверяются оба поля."""
    resp = client_with_auth.get(
        "/api/runs",
        auth=("wrong", "secret"),
    )
    assert resp.status_code == 401


def test_auth_enabled_correct_credentials_returns_200(client_with_auth):
    """Корректные учётные данные пропускают запрос."""
    resp = client_with_auth.get(
        "/api/runs",
        auth=("admin", "secret"),
    )
    assert resp.status_code == 200
    data = resp.json()
    assert "runs" in data


def test_auth_enabled_case_insensitive_scheme(client_with_auth):
    """Схема Authorization воспринимается без учёта регистра."""
    import base64
    credentials = base64.b64encode(b"admin:secret").decode("ascii")
    resp = client_with_auth.get(
        "/api/runs",
        headers={"Authorization": f"basic {credentials}"},
    )
    assert resp.status_code == 200
    assert "runs" in resp.json()


def test_get_history_gap(client):
    response = client.get("/api/runs/gap?repo=test/repo")
    assert response.status_code == 200
    data = response.json()
    assert data["repo"] == "test/repo"
    assert data["days_since_last_run"] is None or isinstance(data["days_since_last_run"], int)


def test_auth_enabled_applies_to_all_endpoints(client_with_auth):
    """Все /api/* эндпоинты защищены auth."""
    endpoints = [
        "/api/runs",
        "/api/runs/1",
        "/api/runs/1/trace",
        "/api/stats",
        "/api/runs/gap?repo=owner/repo",
    ]
    for endpoint in endpoints:
        resp_no_auth = client_with_auth.get(endpoint)
        assert resp_no_auth.status_code == 401, f"{endpoint} должен требовать auth"

        resp_auth = client_with_auth.get(endpoint, auth=("admin", "secret"))
        assert resp_auth.status_code == 200, f"{endpoint} должен быть доступен с auth"


def test_analytics_all_time_passes_unbounded_window():
    from unittest.mock import patch

    client = TestClient(FastAPI())
    history = FakeHistory()
    client.app.include_router(make_router(history, Settings()))
    with patch.object(history, "stats", wraps=history.stats) as stats:
        assert client.get("/api/stats?days=all").status_code == 200
        stats.assert_called_once_with(days=None)
    with patch.object(history, "brief_quality_trend", wraps=history.brief_quality_trend) as quality:
        assert client.get("/api/quality?days=all&repo=o/r").status_code == 200
        quality.assert_called_once_with(days=None, repo="o/r")
