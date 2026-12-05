"""Status handling and client ownership for GSP HEAD requests."""

import httpx2
import pytest

from kurra.db import gsp
from kurra.utils import make_httpx_client


@pytest.mark.parametrize("status, expected", [(200, True), (204, True), (404, False)])
@pytest.mark.parametrize("graph", [None, "https://example.com/graph?x=1&y=2#part"])
def test_exists_status_and_graph_selection(status, expected, graph):
    def respond(request):
        assert request.method == "HEAD"
        if graph is None:
            assert request.url.query == b"default"
        else:
            assert request.url.params["graph"] == graph
        return httpx2.Response(status)

    with make_httpx_client(transport=httpx2.MockTransport(respond)) as client:
        assert gsp.exists("http://example.com/ds", graph, client) is expected
        assert not client.is_closed


@pytest.mark.parametrize("status", [302, 400, 401, 403, 405, 429, 500, 503])
@pytest.mark.parametrize("caller_owned", [False, True])
def test_exists_http_errors_and_client_ownership(monkeypatch, status, caller_owned):
    client = make_httpx_client(
        transport=httpx2.MockTransport(lambda request: httpx2.Response(status))
    )
    monkeypatch.setattr(gsp, "make_httpx_client", lambda: client)
    try:
        with pytest.raises(httpx2.HTTPStatusError) as error:
            gsp.exists(
                "http://example.com/ds", "urn:graph", client if caller_owned else None
            )
        assert error.value.response.status_code == status
        assert client.is_closed is not caller_owned
    finally:
        client.close()


@pytest.mark.parametrize("status", [200, 404])
def test_exists_closes_owned_client(monkeypatch, status):
    client = make_httpx_client(
        transport=httpx2.MockTransport(lambda request: httpx2.Response(status))
    )
    monkeypatch.setattr(gsp, "make_httpx_client", lambda: client)
    assert gsp.exists("http://example.com/ds", "urn:graph") is (status == 200)
    assert client.is_closed


def test_exists_closes_client_on_connection_failure(monkeypatch):
    def fail(request):
        raise httpx2.ConnectError("Connection failed", request=request)

    client = make_httpx_client(transport=httpx2.MockTransport(fail))
    monkeypatch.setattr(gsp, "make_httpx_client", lambda: client)
    with pytest.raises(httpx2.ConnectError):
        gsp.exists("http://example.com/ds", "urn:graph")
    assert client.is_closed


@pytest.mark.parametrize("present", [False, True])
@pytest.mark.parametrize("caller_owned", [False, True])
def test_graphdb_uses_parameterized_ask_not_always_successful_head(
    monkeypatch, present, caller_owned
):
    graph = "https://example.com/graph?x=1&y=2#part"
    requests = []

    def respond(request):
        requests.append(request)
        # Reproduce GraphDB: a missing graph's HEAD still returns 200.
        if request.method == "HEAD":
            return httpx2.Response(200)
        assert request.url.path == "/repositories/test"
        assert request.url.params["query"] == "ASK { ?s ?p ?o }"
        assert request.url.params["default-graph-uri"] == graph
        assert request.headers["Accept"] == "application/sparql-results+json"
        return httpx2.Response(200, json={"boolean": present})

    client = make_httpx_client(transport=httpx2.MockTransport(respond))
    monkeypatch.setattr(gsp, "make_httpx_client", lambda: client)
    try:
        assert (
            gsp.exists(
                "http://example.com/repositories/test",
                graph,
                client if caller_owned else None,
            )
            is present
        )
        assert [request.method for request in requests] == ["GET"]
        assert client.is_closed is not caller_owned
    finally:
        client.close()


@pytest.mark.parametrize("status", [302, 401, 403, 404, 500])
def test_graphdb_http_errors_are_not_missing_graphs(monkeypatch, status):
    client = make_httpx_client(
        transport=httpx2.MockTransport(lambda request: httpx2.Response(status))
    )
    monkeypatch.setattr(gsp, "make_httpx_client", lambda: client)
    with pytest.raises(httpx2.HTTPStatusError) as error:
        gsp.exists("http://example.com/repositories/test", "urn:g")
    assert error.value.response.status_code == status
    assert client.is_closed


@pytest.mark.parametrize(
    "payload", [{}, {"boolean": "false"}, {"boolean": None}, [], False]
)
def test_graphdb_rejects_malformed_ask_results(monkeypatch, payload):
    client = make_httpx_client(
        transport=httpx2.MockTransport(
            lambda request: httpx2.Response(200, json=payload)
        )
    )
    monkeypatch.setattr(gsp, "make_httpx_client", lambda: client)
    with pytest.raises(RuntimeError, match="boolean SPARQL ASK result"):
        gsp.exists("http://example.com/repositories/test", "urn:g")
    assert client.is_closed


def test_graphdb_invalid_json_closes_client(monkeypatch):
    client = make_httpx_client(
        transport=httpx2.MockTransport(
            lambda request: httpx2.Response(200, text="not JSON")
        )
    )
    monkeypatch.setattr(gsp, "make_httpx_client", lambda: client)
    with pytest.raises(RuntimeError, match="valid SPARQL ASK JSON"):
        gsp.exists("http://example.com/repositories/test", "urn:g")
    assert client.is_closed


def test_graphdb_default_graph_still_uses_head():
    def respond(request):
        assert request.method == "HEAD"
        assert request.url.path == "/repositories/test/rdf-graphs/service"
        assert request.url.query == b"default"
        return httpx2.Response(200)

    with make_httpx_client(transport=httpx2.MockTransport(respond)) as client:
        assert gsp.exists("http://example.com/repositories/test", None, client)
        assert not client.is_closed


def test_graphdb_named_graph_lifecycle(graphdb_container, http_client):
    endpoint = (
        f"http://localhost:{graphdb_container.get_exposed_port(7200)}/repositories/test"
    )
    graph = "urn:kurra:graphdb:exists-regression"
    assert not gsp.exists(endpoint, graph, http_client)
    assert gsp.put(
        endpoint, '<urn:s> <urn:p> "value" .', graph, http_client=http_client
    ) == (True, None)
    assert gsp.exists(endpoint, graph, http_client)
    assert gsp.exists(endpoint, None, http_client)
    assert gsp.delete(endpoint, graph, http_client=http_client) == (True, None)
    assert not gsp.exists(endpoint, graph, http_client)
