import pytest

pytest.importorskip("fastapi")
pytest.importorskip("httpx2")

from fastapi.testclient import TestClient  # noqa: E402

from lac.samples import FILES  # noqa: E402


def test_api_flow(tmp_path, monkeypatch):
    monkeypatch.setenv("LAC_DB", str(tmp_path / "lac.db"))
    from lac.api import app

    client = TestClient(app)
    assert client.get("/health").json()["ok"] is True
    assert client.get("/events").status_code == 404

    files = [("files", (name, build().encode("utf-8"), "text/plain")) for name, build in FILES.items()]
    response = client.post("/analyze?year=2026", files=files)
    assert response.status_code == 200
    body = response.json()
    assert body["stats"]["event_count"] > 0 and body["top"][0]["host"] == "TPE-A03-RTR01"

    p1 = client.get("/events", params={"priority": "P1"}).json()
    assert p1["count"] > 0 and all(e["priority"] == "P1" for e in p1["events"])
    assert client.get("/events", params={"level": "FATAL"}).status_code == 400

    event_id = body["top"][0]["event_id"]
    assert client.get(f"/events/{event_id}").json()["event_id"] == event_id
    assert client.get("/events/EVT-none").status_code == 404
    assert client.get("/export/alarms.csv").text.startswith("site_id,description,severity,timestamp\n")
    assert client.get("/report").status_code == 200
