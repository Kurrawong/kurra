"""HTTP client ownership regressions, including the label-query call paths."""

import httpx2
import pytest
from rdflib import Graph, URIRef

import kurra.db.sparql as remote
from kurra.db import fuseki
from kurra.labels import get_labels
from kurra.sparql import query
from kurra.utils import make_httpx_client

ENDPOINT = "https://example.com/sparql"


def run_query(kind, client=None):
    if kind.startswith("labels"):
        return get_labels(
            [URIRef("urn:s")],
            ENDPOINT,
            return_type="graph" if kind == "labels-graph" else "dict",
            http_client=client,
        )
    function = remote.query if kind == "remote" else query
    return function(
        ENDPOINT,
        "SELECT * WHERE { ?s ?p ?o }",
        http_client=client,
        return_format="python",
    )


def response(request):
    if "CONSTRUCT" in request.content.decode():
        return httpx2.Response(200, text='<urn:s> <urn:p> "value" .')
    return httpx2.Response(
        200,
        json={
            "head": {"vars": ["iri", "label"]},
            "results": {
                "bindings": [
                    {
                        "iri": {"type": "uri", "value": "urn:s"},
                        "label": {"type": "literal", "value": "value"},
                    }
                ]
            },
        },
    )


@pytest.mark.parametrize("kind", ["remote", "query", "labels-graph", "labels-dict"])
def test_owned_client_is_closed(monkeypatch, kind):
    client = make_httpx_client(transport=httpx2.MockTransport(response))
    monkeypatch.setattr(remote, "make_httpx_client", lambda: client)
    assert run_query(kind)
    assert client.is_closed


@pytest.mark.parametrize("kind", ["remote", "query", "labels-graph", "labels-dict"])
@pytest.mark.parametrize("failure", ["http", "connection", "malformed"])
def test_owned_client_closed_on_failure(monkeypatch, kind, failure):
    def fail(request):
        if failure == "connection":
            raise httpx2.ConnectError("Connection failed", request=request)
        if failure == "http":
            return httpx2.Response(500, text="Server error")
        return httpx2.Response(200, text="not RDF or JSON")

    client = make_httpx_client(transport=httpx2.MockTransport(fail))
    monkeypatch.setattr(remote, "make_httpx_client", lambda: client)
    try:
        with pytest.raises(Exception):
            run_query(kind)
        assert client.is_closed
    finally:
        client.close()


@pytest.mark.parametrize("kind", ["remote", "query", "labels-graph", "labels-dict"])
def test_caller_client_remains_open(kind):
    with make_httpx_client(transport=httpx2.MockTransport(response)) as client:
        assert run_query(kind, client)
        assert not client.is_closed


def test_local_query_does_not_create_client(monkeypatch):
    def unexpected_client():
        pytest.fail("Local graph queries must not create an HTTP client")

    monkeypatch.setattr(remote, "make_httpx_client", unexpected_client)
    result = query(Graph(), "ASK { ?s ?p ?o }", return_format="python")
    assert result["boolean"] is False


@pytest.mark.parametrize("caller_owned", [False, True])
@pytest.mark.parametrize("connection_error", [False, True])
def test_describe_client_ownership_on_error(
    monkeypatch, caller_owned, connection_error
):
    def fail(request):
        if connection_error:
            raise httpx2.ConnectError("Connection failed", request=request)
        return httpx2.Response(404, text="Missing dataset")

    client = make_httpx_client(transport=httpx2.MockTransport(fail))
    monkeypatch.setattr(fuseki, "make_httpx_client", lambda: client)
    try:
        with pytest.raises((fuseki.FusekiError, httpx2.ConnectError)):
            fuseki.describe(ENDPOINT, http_client=client if caller_owned else None)
        assert client.is_closed is not caller_owned
    finally:
        client.close()
