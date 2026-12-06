from fastapi.testclient import TestClient

from sahayak.config import settings
from sahayak.main import app
from sahayak.store import store


def test_pages_and_health():
    c = TestClient(app)
    for path in ["/", "/m", "/static/js/mobile.js", "/static/js/i18n.js", "/static/css/mobile.css", "/operator", "/metrics", "/sw.js", "/manifest.webmanifest", "/static/js/app.js", "/static/record.html"]:
        assert c.get(path).status_code == 200, path
    assert c.get("/healthz").json()["ok"] is True


def test_metrics_shape():
    m = TestClient(app).get("/api/metrics").json()
    assert {"sessions", "latency_ms", "tasks", "gemini_cost"} <= set(m["live"])


def test_eval_scripts_endpoint():
    r = TestClient(app).get("/api/eval-scripts?set=dev")
    assert r.status_code == 200 and r.json()[0]["id"] == "S01"
    assert TestClient(app).get("/api/eval-scripts?set=../x").status_code == 422


def test_operator_auth_and_approval_flow():
    store.reset()
    store.start_session("S-T")
    app_ = store.create_application("S-T", "PMJJBY")
    app_["status"] = "pending_operator"
    c = TestClient(app)
    with c.websocket_connect("/ws/operator?key=wrong") as ws:
        assert ws.receive_json()["type"] == "auth_error"
    with c.websocket_connect(f"/ws/operator?key={settings.operator_key}") as ws:
        snap = ws.receive_json()
        assert snap["type"] == "snapshot"
        ws.send_json({"type": "approve", "application_id": app_["application_id"], "note": "ok"})
        for _ in range(10):  # application + audit events arrive alongside the ack
            if ws.receive_json().get("type") == "op_ok":
                break
        else:
            raise AssertionError("no op_ok")
    assert store.applications[app_["application_id"]]["status"] == "approved"
