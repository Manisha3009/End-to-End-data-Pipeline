"""HTTP behaviour of every endpoint."""

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy.exc import OperationalError

from api.main import app
from monitoring.pipeline_monitor import PipelineMonitor
from tests.conftest import CUSTOMERS_CSV

KEY = {"X-API-Key": "test-api-key"}


@pytest.fixture
def client(engine):
    with TestClient(app, raise_server_exceptions=False) as client:
        yield client


@pytest.fixture
def client_with_data(loaded):
    with TestClient(app, raise_server_exceptions=False) as client:
        yield client


def test_health(client):
    assert client.get("/health").json() == {"status": "ok"}
    assert client.get("/health/ready").json()["database"] == "ok"


def test_readiness_reports_a_database_outage(client, monkeypatch):
    monkeypatch.setattr("api.routes.health.database_is_reachable", lambda: False)
    assert client.get("/health/ready").status_code == 503
    assert client.get("/health").status_code == 200


def test_trigger_run_then_follow_it(small_dataset):
    with TestClient(app) as client:
        accepted = client.post("/api/v1/pipeline/runs", headers=KEY)
        assert accepted.status_code == 202
        run = client.get(accepted.json()["status_url"]).json()  # the test client waits for background work
    assert (run["status"], run["triggered_by"], run["records_loaded"], run["success_rate"]) == (
        "success",
        "api",
        11,
        100,
    )


def test_second_trigger_while_running_is_refused(client, engine):
    PipelineMonitor.start("test", engine)
    assert client.post("/api/v1/pipeline/runs", headers=KEY).status_code == 409


def test_status_and_history(client_with_data):
    status = client_with_data.get("/api/v1/pipeline/status").json()
    assert status["is_running"] is False and status["statistics"]["total_runs"] == 1
    assert len(client_with_data.get("/api/v1/pipeline/runs", params={"status": "success"}).json()) == 1
    assert client_with_data.get("/api/v1/pipeline/runs", params={"status": "failed"}).json() == []
    assert client_with_data.get("/api/v1/pipeline/runs/unknown").status_code == 404


# --------------------------------------------------------------------------- security


@pytest.mark.parametrize(
    ("method", "path"),
    [("post", "/api/v1/pipeline/runs"), ("post", "/api/v1/ingestion/files"), ("get", "/api/v1/quality/rejected")],
)
def test_protected_endpoints_need_the_key(client, method, path):
    assert getattr(client, method)(path).status_code == 401
    assert getattr(client, method)(path, headers={"X-API-Key": "wrong"}).status_code == 401


def test_production_without_a_key_stays_locked(client, settings):
    settings(api_key=None, app_env="production")
    assert client.post("/api/v1/pipeline/runs").status_code == 503
    settings(app_env="development")
    assert client.post("/api/v1/pipeline/runs").status_code == 202


def test_database_errors_are_not_shown_to_the_caller(client, monkeypatch):
    def broken(*_args, **_kwargs):
        raise OperationalError("SELECT * FROM secret_table", {}, Exception("password=hunter2"))

    monkeypatch.setattr("api.routes.logs.list_logs", broken)
    response = client.get("/api/v1/logs")
    assert response.status_code == 503 and "request_id" in response.json()
    assert "secret_table" not in response.text and "hunter2" not in response.text


def test_the_key_never_appears_when_settings_are_printed(settings):
    assert "test-api-key" not in repr(settings(api_key=SecretStr("test-api-key")))


# --------------------------------------------------------------------------- uploads


def upload(client, name="customers.csv", content=CUSTOMERS_CSV, dataset="customers"):
    return client.post(
        "/api/v1/ingestion/files", headers=KEY, data={"dataset": dataset}, files={"file": (name, content)}
    )


def test_upload_accepts_a_good_file_once(client):
    first = upload(client)
    assert first.status_code == 201 and first.json()["row_count"] == 2 and "stored_path" not in first.json()
    assert upload(client).status_code == 409
    assert len(client.get("/api/v1/ingestion/files").json()) == 1


def test_upload_refuses_bad_files(client, settings):
    assert upload(client, name="x.exe").status_code == 422
    assert upload(client, dataset="payroll").status_code == 422
    assert "Missing columns" in upload(client, content=b"a,b\n1,2\n").json()["detail"]
    settings(max_upload_mb=1)
    assert upload(client, content=b"x" * (1024 * 1024 + 5)).status_code == 413


# --------------------------------------------------------------------------- analytics, quality, logs


def test_analytics(client_with_data):
    get = lambda path, **params: client_with_data.get(f"/api/v1/analytics/{path}", params=params).json()  # noqa: E731
    summary = get("summary")
    assert summary["kpis"]["total_revenue"] == {"value": 4900.0, "change_pct": None}
    assert summary["data_to"] == "2025-03-10"
    assert get("summary", region=["West", "South"], category="Sports")["kpis"]["total_revenue"]["value"] == 4000
    assert [m["revenue"] for m in get("monthly-revenue")] == [1900, 3000]
    assert len(get("trends")) == 38
    assert len(get("products", limit=1)) == 1
    assert get("regions")[0]["region"] == "South"
    assert sum(s["customers"] for s in get("customer-segments")) == 1
    assert get("forecast")["available"] is False


@pytest.mark.parametrize(
    "params", [{"start_date": "2025-05-01", "end_date": "2025-01-01"}, {"start_date": "yesterday"}]
)
def test_analytics_validates_its_input(client, params):
    assert client.get("/api/v1/analytics/summary", params=params).status_code == 422


def test_analytics_on_an_empty_warehouse(client):
    for path in ("summary", "monthly-revenue", "trends", "products", "regions", "customer-segments", "forecast"):
        assert client.get(f"/api/v1/analytics/{path}").status_code == 200


def test_quality_report(client_with_data):
    report = client_with_data.get("/api/v1/quality/reports").json()
    assert report["overall_status"] in {"passed", "warning", "failed"} and 0 < report["quality_score"] <= 100
    only = client_with_data.get("/api/v1/quality/reports", params={"dataset": "orders", "status": "passed"}).json()[
        "checks"
    ]
    assert only and {(c["dataset"], c["status"]) for c in only} == {("orders", "passed")}
    assert client_with_data.get("/api/v1/quality/reports", params={"run_id": "nope"}).status_code == 404
    assert client_with_data.get("/api/v1/quality/rejected", headers=KEY).json() == []


def test_logs(client_with_data):
    logs = client_with_data.get("/api/v1/logs", params={"stage": "load"}).json()
    assert len(logs) == 1 and logs[0]["records"] == 11
    assert client_with_data.get("/api/v1/logs", params={"search": "100%_"}).json() == []


def test_partner_demo_pages_and_filters(client):
    first = client.get("/partner-demo/orders", params={"page_size": 100}).json()
    assert len(first["data"]) == 100 and first["total_pages"] == -(-first["total"] // 100)
    late = client.get("/partner-demo/orders", params={"updated_since": "2026-11-30T00:00:00"}).json()
    assert 0 < late["total"] < first["total"]


def test_documentation_is_served(client):
    paths = client.get("/openapi.json").json()["paths"]
    assert client.get("/docs").status_code == 200 and len(paths) >= 17
