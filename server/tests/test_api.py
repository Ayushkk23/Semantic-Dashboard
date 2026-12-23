import importlib

import pytest
from fastapi.testclient import TestClient

from app.core import config


@pytest.fixture
def client(tmp_path, warehouse, monkeypatch):
    data = tmp_path / "data"
    data.mkdir()
    (data / "warehouse.duckdb").write_bytes(warehouse.read_bytes())
    monkeypatch.setenv("DATA_DIR", str(data))
    monkeypatch.setenv("LLM", "fake")
    config.get_settings.cache_clear()
    import app.main

    importlib.reload(app.main)
    with TestClient(app.main.app) as c:
        yield c
    config.get_settings.cache_clear()


def test_users_and_seeded_dashboards(client):
    users = client.get("/api/users").json()
    assert [u["id"] for u in users] == ["tara", "neel", "meera", "arjun"]
    view = client.get("/api/users/neel/dashboard").json()
    assert view["dashboard"]["title"] == "Money view"
    assert all("data" in w for w in view["widgets"])
    assert "SELECT" in view["widgets"][0]["data"]["sql"]
    assert view["formats"]["net_revenue"]["format"] == "inr"


def test_chat_then_undo_then_reset(client):
    r = client.post("/api/users/tara/chat", json={"message": "Remove the table"}).json()
    assert r["reply"]["dashboard_changed"]
    assert all(w["widget"]["type"] != "table" for w in r["view"]["widgets"])
    assert client.post("/api/users/tara/undo").json()["can_undo"] is False
    assert client.post("/api/users/tara/undo").status_code == 409
    client.post("/api/users/tara/chat", json={"message": "make it weekly"})
    reset = client.post("/api/users/tara/reset").json()
    assert reset["dashboard"]["widgets"][3]["query"]["grain"] == "month"


def test_query_endpoint_enforces_access(client):
    ok = client.post(
        "/api/users/meera/query", json={"metrics": ["orders"], "dimensions": ["region"]}
    )
    assert [r["region"] for r in ok.json()["rows"]] == ["West"]
    denied = client.post(
        "/api/users/meera/query",
        json={"metrics": ["orders"], "filters": [{"dimension": "region", "values": ["North"]}]},
    )
    assert denied.status_code == 403
    assert client.get("/api/users/nobody/dashboard").status_code == 404


def test_suggestions_and_health(client):
    assert client.get("/api/health").json()["llm"] == "fake"
    assert "Make it weekly" in client.get("/api/users/tara/suggestions").json()


def test_provider_switch_rebuilds_agent_without_restart(client):
    assert client.get("/api/health").json()["llm"] == "fake"
    switched = client.post("/api/provider", json={"provider": "gemini"})
    assert switched.status_code == 200
    assert switched.json()["llm"] == "gemini"
    back = client.post("/api/provider", json={"provider": "fake"})
    assert back.status_code == 200 and back.json()["llm"] == "fake"
    assert client.post("/api/provider", json={"provider": "claude"}).status_code == 422


def test_analysis_options_values_and_access(client):
    options = client.get("/api/users/meera/analysis-options").json()
    assert "net_revenue" in [m["name"] for m in options["metrics"]]
    assert "marketing_spend" not in [m["name"] for m in options["metrics"]]
    assert client.get("/api/users/meera/dimensions/region/values").json() == ["West"]
    response = client.post("/api/users/meera/analysis", json={"dimension": "region"})
    assert response.status_code == 200
    assert [c["value"] for c in response.json()["contributions"]] == ["West"]
    denied = client.post(
        "/api/users/meera/analysis", json={"metric": "marketing_spend", "dimension": "channel"}
    )
    assert denied.status_code == 403
    assert client.post("/api/users/tara/analysis", json={"sql": "SELECT 1"}).status_code == 422


def test_controls_preview_is_read_only_and_apply_is_undoable(client):
    path = "/api/users/tara/dashboard"
    before = client.get(path).json()
    body = {
        "expected_dashboard": before["dashboard"],
        "ops": [
            {"op": "set_grain", "grain": "week"},
            {"op": "set_filter", "filter": {"dimension": "state", "values": ["Maharashtra"]}},
        ],
    }
    preview = client.post(path + "/preview", json=body)
    assert preview.status_code == 200
    assert client.get(path).json()["dashboard"] == before["dashboard"]
    assert client.get(path).json()["history"] == before["history"]
    applied = client.patch(path, json=body)
    assert applied.status_code == 200
    assert applied.json()["dashboard"] == preview.json()["dashboard"]
    assert applied.json()["history"][-1]["request"] == "Dashboard controls"
    # The same old preview cannot overwrite a subsequent dashboard change.
    assert client.patch(path, json=body).status_code == 409
    restored = client.post("/api/users/tara/undo").json()
    assert restored["dashboard"] == before["dashboard"]


def test_controls_reject_invalid_edits_without_mutating(client):
    path = "/api/users/meera/dashboard"
    before = client.get(path).json()["dashboard"]
    denied = {
        "expected_dashboard": before,
        "ops": [{"op": "set_filter", "filter": {"dimension": "region", "values": ["North"]}}],
    }
    assert client.post(path + "/preview", json=denied).status_code == 400
    assert client.patch(path, json=denied).status_code == 400
    empty = {
        "expected_dashboard": before,
        "ops": [{"op": "remove_widget", "id": w["id"]} for w in before["widgets"]],
    }
    assert client.patch(path, json=empty).status_code == 422
    assert client.get(path).json()["dashboard"] == before


def test_preview_calls_out_filters_that_widgets_cannot_take(client):
    path = "/api/users/arjun/dashboard"
    before = client.get(path).json()["dashboard"]
    response = client.post(
        path + "/preview",
        json={
            "expected_dashboard": before,
            "ops": [
                {"op": "set_filter", "filter": {"dimension": "state", "values": ["Maharashtra"]}}
            ],
        },
    )
    assert response.status_code == 200
    assert any("Not filtered by state" in note for note in response.json()["warnings"])
