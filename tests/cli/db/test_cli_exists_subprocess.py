"""Exercise the installed kurra command, including real process exit codes."""

import json
import shutil
import subprocess
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

import pytest

from kurra.db.gsp import delete, put


def run_exists(endpoint, graph):
    command = [shutil.which("kurra"), "db", "gsp", "exists", endpoint, "-g", graph]
    assert command[0] is not None, "The kurra CLI must be installed"
    return subprocess.run(command, capture_output=True, text=True, timeout=30)


def test_exists_command_line_lifecycle(fuseki_container, http_client):
    endpoint = f"http://localhost:{fuseki_container.get_exposed_port(3030)}/ds"
    graph = "urn:kurra:test:exists"
    missing = run_exists(endpoint, graph)
    assert missing.returncode == 1, missing.stderr
    assert missing.stdout.strip() == "False"

    assert put(
        endpoint, '<urn:s> <urn:p> "value" .', graph, http_client=http_client
    ) == (True, None)
    present = run_exists(endpoint, graph)
    assert present.returncode == 0, present.stderr
    assert present.stdout.strip() == "True"

    assert delete(endpoint, graph, http_client=http_client) == (True, None)
    removed = run_exists(endpoint, graph)
    assert removed.returncode == 1, removed.stderr
    assert removed.stdout.strip() == "False"


@pytest.mark.parametrize("status", [302, 401, 403, 500])
@pytest.mark.parametrize("endpoint_path", ["/ds", "/repositories/test"])
def test_exists_command_line_http_errors(status, endpoint_path):
    class Handler(BaseHTTPRequestHandler):
        def do_HEAD(self):
            self.send_response(status)
            self.end_headers()

        do_GET = do_HEAD

        def log_message(self, *args):
            pass

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            result = run_exists(
                f"http://127.0.0.1:{server.server_port}{endpoint_path}", "urn:graph"
            )
        finally:
            server.shutdown()
            thread.join()
    output = result.stdout + result.stderr
    assert result.returncode != 0
    assert str(status) in output
    assert "Error" in output
    assert "False" not in output
    assert "Traceback" not in output


@pytest.mark.parametrize("present", [False, True])
def test_graphdb_command_line_ignores_misleading_head_status(present):
    requests = []

    class Handler(BaseHTTPRequestHandler):
        def do_HEAD(self):
            requests.append("HEAD")
            self.send_response(200)
            self.end_headers()

        def do_GET(self):
            requests.append("GET")
            params = parse_qs(urlsplit(self.path).query)
            assert params["default-graph-uri"] == ["urn:graph"]
            assert params["query"] == ["ASK { ?s ?p ?o }"]
            body = json.dumps({"boolean": present}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/sparql-results+json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            result = run_exists(
                f"http://127.0.0.1:{server.server_port}/repositories/test", "urn:graph"
            )
        finally:
            server.shutdown()
            thread.join()
    assert result.stdout.strip() == str(present)
    assert result.returncode == (0 if present else 1)
    assert requests == ["GET"]
