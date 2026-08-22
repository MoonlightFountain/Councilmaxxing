from fastapi.testclient import TestClient

from councilgraph.api import app

client = TestClient(app)


def test_health():
    r = client.get("/health")
    assert r.status_code == 200
    assert r.json()["contract_ok"] is True


def test_composition_and_404():
    r = client.get("/v1/councils/southend/composition")
    assert r.status_code == 200
    assert r.json()["council"] == "Southend-on-Sea"
    r = client.get("/v1/councils/Narnia/composition")
    assert r.status_code == 404
    assert r.json()["detail"]["error"] == "council_not_found"


def test_activity_and_signals():
    assert client.get("/v1/activity").json()["meeting_count"] == 5
    r = client.get("/v1/signals", params={"term_group": "closure", "council": "Cheshire East"})
    assert r.status_code == 200
    body = r.json()
    assert body["count"] >= 1 and body["signals"][0]["status"] == "machine_candidate"
    assert client.get("/v1/signals", params={"term_group": "bananas"}).status_code == 422


def test_rest_mcp_parity_shapes():
    """REST and MCP call the same service; the REST body must equal service.model_dump()."""
    from councilgraph import service

    assert client.get("/v1/councils/Adur/composition").json() == service.party_composition("Adur").model_dump()
