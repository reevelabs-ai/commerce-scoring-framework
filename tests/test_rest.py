"""REST channel, exercised as a WSGI callable (no sockets)."""
import io
import json

import pytest

from commerce_scoring.channels.rest import create_app

pytest.importorskip("numpy")


class Client:
    def __init__(self, app):
        self.app = app

    def __call__(self, method, path, body=None, *, raw=None, ctype="application/json"):
        data = raw if raw is not None else (b"" if body is None else json.dumps(body).encode())
        env = {"REQUEST_METHOD": method, "PATH_INFO": path, "CONTENT_TYPE": ctype,
               "CONTENT_LENGTH": str(len(data)), "wsgi.input": io.BytesIO(data)}
        seen = {}

        def start_response(status, headers):
            seen["status"], seen["headers"] = int(status.split()[0]), dict(headers)
        out = b"".join(self.app(env, start_response))
        assert seen["headers"]["Content-Type"] == "application/json"
        return seen["status"], (json.loads(out) if out else None)


@pytest.fixture
def client():
    return Client(create_app(max_body_bytes=200_000))


def test_health_and_metrics(client):
    assert client("GET", "/v1/health")[1]["status"] == "ok"
    status, body = client("GET", "/v1/metrics/")
    assert status == 200 and {m["key"] for m in body["metrics"]} >= {"rvi", "pcc"}


def test_catalog_flow(client, example_profile, example_items, example_enrichments):
    spec = {"catalog_id": "shop", **{k: example_profile[k] for k in ("schema", "scoring",
                                                                       "metrics")}}
    assert client("POST", "/v1/catalogs", spec)[0] == 201
    assert client("POST", "/v1/catalogs", spec)[0] == 409
    assert client("GET", "/v1/catalogs")[1] == {"catalogs": ["shop"]}
    assert client("POST", "/v1/catalogs/shop/items", example_items)[1]["created"] == 2
    status, body = client("POST", "/v1/catalogs/shop/enrichments", example_enrichments)
    assert status == 200 and body["applied"] == 2
    assert client("POST", "/v1/catalogs/shop/review", {"state": "ACCEPTED"})[0] == 200
    status, report = client("POST", "/v1/catalogs/shop/score", {"metrics": ["pcc"]})
    assert status == 200 and report["summary"]["pcc"]["mean_delta"] > 0
    status, run = client("GET", f"/v1/catalogs/shop/runs/{report['run_id']}")
    assert status == 200 and run["results"]
    assert client("DELETE", "/v1/catalogs/shop") == (204, None)
    assert client("GET", "/v1/catalogs/shop")[0] == 404


def test_stateless_endpoints(client, example_pairs, example_items, example_enrichments):
    status, body = client("POST", "/v1/score/dimensions", {**example_pairs,
                                                            "request": {"metrics": ["pcc"]}})
    assert status == 200 and body["scores"]["pcc"][0]["subject_id"] == "sku-1"
    status, body = client("POST", "/v1/score/documents",
                          {"items": example_items, "enrichments": example_enrichments,
                           "request": {"metrics": ["qai"]}})
    assert status == 200 and body["ingest"]["applied"] == 2


@pytest.mark.parametrize("req, status, code", [
    (("GET", "/v1/nope"), 404, "not_found"),
    (("DELETE", "/v1/metrics"), 405, "method_not_allowed"),
    (("POST", "/v1/score/dimensions", {"pairs": []}), 400, "invalid_request"),
    (("POST", "/v1/catalogs/x/score", {}), 404, "not_found"),
])
def test_error_bodies(client, req, status, code):
    got, body = client(*req)
    assert got == status and body["error"]["code"] == code and body["error"]["message"]


def test_transport_errors(client):
    assert client("POST", "/v1/score/dimensions", raw=b"{not json")[0] == 400
    assert client("POST", "/v1/score/dimensions", raw=b"a=1",
                  ctype="application/x-www-form-urlencoded")[0] == 415
    assert client("POST", "/v1/score/dimensions", raw=b" " * 300_000)[0] == 413


def test_internal_errors_do_not_leak(client, monkeypatch):
    def boom(*_a, **_k):
        raise RuntimeError("secret stack detail")
    monkeypatch.setattr(client.app.service, "list_metrics", boom)
    status, body = client("GET", "/v1/metrics")
    assert status == 500 and "secret" not in json.dumps(body)
