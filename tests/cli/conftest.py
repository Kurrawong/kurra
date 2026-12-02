import time
from pathlib import Path

import docker
import pytest
from testcontainers.core.container import DockerContainer

from kurra.utils import make_httpx_client

FUSEKI_IMAGE = "ghcr.io/kurrawong/fuseki:6.2.0-1"


def wait_for_logs(container, text, timeout=30, interval=0.5):
    """
    Wait until the container emits a log line containing `text`.
    """
    client = docker.from_env()
    start_time = time.time()

    while True:
        # Read logs incrementally
        logs = client.containers.get(container._container.id).logs().decode("utf-8")
        if text in logs:
            return True

        if time.time() - start_time > timeout:
            raise TimeoutError(f"Timed out waiting for log: {text}")

        time.sleep(interval)


@pytest.fixture(scope="function")
def fuseki_container(request: pytest.FixtureRequest):
    container = DockerContainer(FUSEKI_IMAGE)
    # Fuseki 6.2 disables assembler uploads unless the server explicitly opts in.
    container.with_env(
        "JAVA_OPTS", "-Xmx2048m -Xms2048m -Dfuseki:allowAddByConfigFile=true"
    )
    container.with_volume_mapping(
        str(Path(__file__).parent.parent / "db" / "shiro.ini"),
        "/opt/fuseki/shiro.ini",
    )
    container.with_volume_mapping(
        str(Path(__file__).parent.parent / "db" / "config.ttl"),
        "/opt/fuseki/configuration/ds.ttl",
    )
    container.with_exposed_ports(3030)

    def cleanup():
        container.stop()

    request.addfinalizer(cleanup)
    container.start()
    wait_for_logs(container, "Start Fuseki")
    return container


@pytest.fixture(scope="function")
def http_client(request: pytest.FixtureRequest):
    _http_client = make_httpx_client("admin", "admin")

    def cleanup():
        _http_client.close()

    request.addfinalizer(cleanup)
    return _http_client
