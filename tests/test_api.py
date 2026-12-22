from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.main import create_app

SAMPLE = Path(__file__).resolve().parent.parent / "samples" / "sample_graph.json"
BASE = "http://127.0.0.1:8000"


def _client(**kwargs):
    return TestClient(create_app(**kwargs), base_url=BASE)


@pytest.fixture()
def client():
    return _client()


@pytest.fixture()
def loaded(client):
    r = client.post("/api/import", files={"file": ("sample_graph.json", SAMPLE.read_bytes())})
    assert r.status_code == 200
    return client


def test_health(client):
    body = client.get("/api/health").json()
    assert body["status"] == "ok"


def test_index_and_static_assets_are_served(client):
    assert "ADPathMapper" in client.get("/").text
    assert client.get("/graph.js").status_code == 200
    assert client.get("/vendor/cytoscape.min.js").status_code == 200


def test_graph_is_empty_before_import(client):
    assert client.get("/api/graph").json() == {
        "nodes": [], "edges": [], "source_files": [], "warnings": []}


def test_import_sample_and_read_graph(loaded):
    graph = loaded.get("/api/graph").json()
    assert len(graph["nodes"]) == 7
    assert len(graph["edges"]) == 7
    assert graph["source_files"] == ["sample_graph.json"]


def test_import_summary(client):
    r = client.post("/api/import", files={"file": ("sample_graph.json", SAMPLE.read_bytes())})
    assert r.json() == {"node_count": 7, "edge_count": 7,
                        "source_files": ["sample_graph.json"], "warnings": []}


def test_import_rejects_wrong_extension(client):
    r = client.post("/api/import", files={"file": ("notes.txt", b"hello")})
    assert r.status_code == 400


def test_import_rejects_invalid_json(client):
    r = client.post("/api/import", files={"file": ("x.json", b"{broken")})
    assert r.status_code == 400
    assert "Could not parse JSON" in r.json()["detail"]


def test_import_enforces_size_limit():
    client = _client(max_upload_bytes=100)
    r = client.post("/api/import", files={"file": ("x.json", b" " * 500)})
    assert r.status_code == 413


def test_failed_import_keeps_previous_graph(loaded):
    loaded.post("/api/import", files={"file": ("x.json", b"{broken")})
    assert len(loaded.get("/api/graph").json()["nodes"]) == 7


def test_paths_require_import(client):
    assert client.get("/api/paths", params={"source": "a", "target": "b"}).status_code == 400


def test_paths_by_id_and_by_name(loaded):
    by_id = loaded.get("/api/paths", params={"source": "S-1", "target": "S-7"}).json()
    by_name = loaded.get("/api/paths", params={"source": "alex@corp.local", "target": "CORP.LOCAL"}).json()
    assert by_id["count"] == by_name["count"] == 2
    assert by_id["paths"][0]["nodes"] == ["S-1", "S-3", "S-4", "S-5", "S-7"]  # via CanRDP, shortest
    assert len(by_id["paths"][1]["nodes"]) == 6
    assert "not proof of exploitability" in by_id["note"]


def test_paths_validation_and_errors(loaded):
    assert loaded.get("/api/paths", params={"source": "nobody", "target": "S-7"}).status_code == 404
    assert loaded.get("/api/paths", params={"source": "S-1", "target": "S-1"}).status_code == 400
    assert loaded.get("/api/paths", params={"source": "S-1", "target": "S-7", "limit": 0}).status_code == 422
    assert loaded.get("/api/paths", params={"source": "S-1", "target": "S-7", "cutoff": 99}).status_code == 422


def test_no_path_returns_empty_result(loaded):
    r = loaded.get("/api/paths", params={"source": "S-7", "target": "S-1"})
    assert r.status_code == 200 and r.json()["count"] == 0


def test_security_headers(client):
    r = client.get("/api/health")
    assert r.headers["x-content-type-options"] == "nosniff"
    assert "default-src 'self'" in r.headers["content-security-policy"]
    assert r.headers["cache-control"] == "no-store"


def test_unexpected_host_is_rejected(client):
    r = client.get("/api/health", headers={"Host": "evil.example"})
    assert r.status_code == 400


def test_allowed_hosts_are_configurable():
    client = TestClient(create_app(allowed_hosts=["tool.internal"]), base_url="http://tool.internal:8000")
    assert client.get("/api/health").status_code == 200


def test_cross_origin_post_is_blocked(client):
    r = client.post("/api/import", files={"file": ("x.json", b"{}")},
                    headers={"Origin": "http://evil.example"})
    assert r.status_code == 403


def test_same_origin_post_is_allowed(client):
    r = client.post("/api/import", files={"file": ("x.json", b'{"nodes":[{"id":"a"}]}')},
                    headers={"Origin": BASE})
    assert r.status_code == 200
