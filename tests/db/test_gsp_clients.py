"""Client ownership across GSP operations, wrappers and failure paths."""

import httpx2
import pytest
from rdflib import Graph

from kurra.db import gsp

ENDPOINT = "http://example.com/ds"
DATA = '<urn:s> <urn:p> "value" .'
OPERATIONS = [
    "get",
    "get-original",
    "put",
    "post",
    "delete",
    "clear",
    "clear-default",
    "clear-all",
    "upload",
    "upload-append",
]


class TrackingTransport(httpx2.MockTransport):
    def __init__(self, handler):
        super().__init__(handler)
        self.close_count = 0

    def close(self):
        self.close_count += 1
        super().close()


class TrackingClient(httpx2.Client):
    def __init__(self, handler):
        self.tracked_transport = TrackingTransport(handler)
        super().__init__(transport=self.tracked_transport)

    @property
    def close_count(self):
        return self.tracked_transport.close_count


def invoke(operation, client, data=DATA):
    if operation.startswith("get"):
        return gsp.get(
            ENDPOINT,
            "urn:g",
            return_format="original" if operation == "get-original" else "python",
            http_client=client,
        )
    if operation in ("put", "post"):
        return getattr(gsp, operation)(ENDPOINT, data, "urn:g", http_client=client)
    if operation == "delete":
        return gsp.delete(ENDPOINT, "urn:g", http_client=client)
    if operation.startswith("clear"):
        graph = {"clear": "urn:g", "clear-default": "default", "clear-all": "all"}[
            operation
        ]
        return gsp.clear(ENDPOINT, graph, http_client=client)
    return gsp.upload(
        ENDPOINT, data, "urn:g", append=operation == "upload-append", http_client=client
    )


def graph_list_response():
    return httpx2.Response(
        200,
        json={
            "head": {"vars": ["g"]},
            "results": {"bindings": [{"g": {"type": "uri", "value": "urn:g"}}]},
        },
    )


@pytest.mark.parametrize("operation", OPERATIONS)
@pytest.mark.parametrize("caller_owned", [False, True])
@pytest.mark.parametrize("outcome", ["success", "http-error", "connection-error"])
def test_gsp_client_lifecycle(monkeypatch, operation, caller_owned, outcome):
    requests = []

    def respond(request):
        requests.append(request)
        if outcome == "connection-error":
            raise httpx2.ConnectError("Connection failed", request=request)
        if outcome == "http-error":
            return httpx2.Response(503, text="Unavailable")
        if "application/sparql-query" in request.headers.get("Content-Type", ""):
            return graph_list_response()
        return httpx2.Response(200, text=DATA)

    client = TrackingClient(respond)
    created = []

    def factory():
        created.append(client)
        return client

    monkeypatch.setattr(gsp, "make_httpx_client", factory)
    supplied = client if caller_owned else None
    try:
        if outcome == "connection-error":
            with pytest.raises(httpx2.ConnectError):
                invoke(operation, supplied)
        elif outcome == "http-error" and operation == "clear-all":
            with pytest.raises(RuntimeError, match="503"):
                invoke(operation, supplied)
        else:
            result = invoke(operation, supplied)
            if outcome == "http-error":
                assert result == (503, "Unavailable")
            elif operation == "get":
                assert isinstance(result, Graph) and len(result) == 1
            elif operation == "get-original":
                assert result == DATA
            else:
                assert result == (True, None)
        assert client.is_closed is not caller_owned
        assert client.close_count == (0 if caller_owned else 1)
        assert len(created) == (0 if caller_owned else 1)
        if outcome == "success" and operation == "clear-all":
            assert [request.method for request in requests] == [
                "POST",
                "DELETE",
                "DELETE",
            ]
    finally:
        if not client.is_closed:
            client.close()


@pytest.mark.parametrize("operation", ["get", "put", "post", "upload", "upload-append"])
@pytest.mark.parametrize("caller_owned", [False, True])
def test_client_ownership_on_rdf_parse_failure(monkeypatch, operation, caller_owned):
    client = TrackingClient(lambda request: httpx2.Response(200, text="not valid RDF"))
    monkeypatch.setattr(gsp, "make_httpx_client", lambda: client)
    try:
        with pytest.raises(Exception):
            invoke(operation, client if caller_owned else None, data="not valid RDF")
        assert client.close_count == (0 if caller_owned else 1)
        assert client.is_closed is not caller_owned
    finally:
        if not client.is_closed:
            client.close()


@pytest.mark.parametrize("caller_owned", [False, True])
def test_clear_all_reuses_client_and_closes_after_partial_failure(
    monkeypatch, caller_owned
):
    def respond(request):
        if request.method == "POST":
            return graph_list_response()
        if "default" in request.url.params:
            raise httpx2.ConnectError("Default graph deletion failed", request=request)
        return httpx2.Response(204)

    client = TrackingClient(respond)
    created = []

    def factory():
        created.append(client)
        return client

    monkeypatch.setattr(gsp, "make_httpx_client", factory)
    try:
        with pytest.raises(httpx2.ConnectError, match="Default graph deletion failed"):
            invoke("clear-all", client if caller_owned else None)
        assert client.close_count == (0 if caller_owned else 1)
        assert len(created) == (0 if caller_owned else 1)
    finally:
        if not client.is_closed:
            client.close()
