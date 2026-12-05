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
