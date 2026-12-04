"""The public demo can't be fed data (app/core/access.py)."""

import pytest
from fastapi.testclient import TestClient

from app.core import access
from app.main import app

HOSTED = "postgresql+psycopg://demo-db.example.com:5432/keelfarms"
LOCAL = "postgresql+psycopg://localhost:5432/keelfarms"

IMPORT_ROUTES = [
    ("post", "/api/imports/mobisoft/preview"),
    ("post", "/api/imports/mobisoft/apply"),
    ("post", "/api/imports/mobisoft/surveys/1/accept"),
    ("post", "/api/imports/mobisoft/surveys/1/reject"),
    ("post", "/api/imports/quickbooks/preview"),
    ("post", "/api/imports/quickbooks/apply"),
    ("post", "/api/route-import/preview"),
    ("post", "/api/route-import/apply"),
    ("post", "/api/data-sources"),
    ("patch", "/api/data-sources/1"),
    ("delete", "/api/data-sources/1"),
    ("post", "/api/data-sources/1/upload"),
    ("post", "/api/data-sources/1/refresh"),
]


@pytest.fixture()
def settings(monkeypatch):
    monkeypatch.setattr(access.settings, "allow_data_imports", None)
    return access.settings


@pytest.mark.parametrize(("method", "path"), IMPORT_ROUTES)
def test_a_hosted_database_refuses_imports(settings, monkeypatch, method, path):
    monkeypatch.setattr(settings, "database_url", HOSTED)

    response = getattr(TestClient(app), method)(path, **({} if method == "delete" else {"json": {}}))

    assert response.status_code == 403
    assert "public demo" in response.json()["detail"]


def test_a_local_database_takes_imports(settings, monkeypatch):
    monkeypatch.setattr(settings, "database_url", LOCAL)
    assert access.data_imports_allowed()


def test_a_hosted_deployment_can_turn_imports_on_deliberately(settings, monkeypatch):
    monkeypatch.setattr(settings, "database_url", HOSTED)
    monkeypatch.setattr(settings, "allow_data_imports", True)
    assert access.data_imports_allowed()



def test_office_api_rejects_remote_peer_and_unapproved_host(monkeypatch):
    from fastapi.testclient import TestClient

    from app.main import app

    monkeypatch.setattr(access.settings, "local_only", True)
    loopback_url = "http://127.0.0.1:8000"
    with TestClient(app, base_url=loopback_url, client=("127.0.0.1", 54321)) as client:
        assert client.get("/api/health").status_code == 200
        assert client.get("/api/health", headers={"Host": "external.example"}).status_code == 403
    with TestClient(app, base_url=loopback_url, client=("192.0.2.1", 54321)) as client:
        assert client.get("/api/health").status_code == 403
        assert client.post("/api/accounts", json={}).status_code == 403
