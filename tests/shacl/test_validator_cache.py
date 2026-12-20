"""Validator cache integration tests against an in-memory Semantic Background."""

from pathlib import Path
from pickle import dump, load
from types import SimpleNamespace

import httpx2
import pytest
from rdflib import Dataset, Graph, Literal, Namespace, URIRef
from rdflib.compare import isomorphic
from rdflib.namespace import OWL, RDF, SDO, SH, XSD
from typer.testing import CliRunner

import kurra.shacl as shacl
from kurra.cli import app
from kurra.utils import make_httpx_client

BASE = "https://example.com/validator"
EX = Namespace("https://example.com/")


def validator(iri=BASE, version=None, modified="2026-01-01", constraint="old"):
    graph = Graph(identifier=URIRef(iri))
    subject = URIRef(iri)
    graph.add((subject, SDO.name, Literal("Test validator")))
    if version:
        graph.add((subject, OWL.versionIRI, URIRef(version)))
    if modified is not None:
        value = (
            modified
            if isinstance(modified, Literal)
            else Literal(modified, datatype=XSD.date)
        )
        graph.add((subject, SDO.dateModified, value))
    graph.add((EX.shape, RDF.type, SH.NodeShape))
    graph.add((EX.shape, SH.targetClass, EX.Thing))
    graph.add((EX.shape, SH.message, Literal(constraint)))
    return graph


@pytest.fixture
def service(monkeypatch, tmp_path):
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))
    state = SimpleNamespace(
        graphs={BASE: validator()},
        downloads=[],
        requests=[],
        errors={},
        on_download=None,
    )

    def respond(request):
        state.requests.append(request)
        if request.method == "POST":
            dataset = Dataset()
            for iri, graph in state.graphs.items():
                dataset.default_graph.add(
                    (
                        URIRef("https://data.kurrawong.ai/sb/validators"),
                        SDO.hasPart,
                        URIRef(iri),
                    )
                )
                dataset.graph(URIRef(iri)).__iadd__(graph)
            return httpx2.Response(
                200,
                content=dataset.query(request.content.decode()).serialize(
                    format="json"
                ),
                headers={"Content-Type": "application/sparql-results+json"},
            )
        iri = request.url.params["graph"]
        state.downloads.append(iri)
        if iri in state.errors:
            return httpx2.Response(state.errors[iri], text="Cannot download")
        if state.on_download:
            state.on_download()
        return httpx2.Response(
            200,
            text=state.graphs[iri].serialize(format="turtle"),
            headers={"Content-Type": "text/turtle"},
        )

    with make_httpx_client(transport=httpx2.MockTransport(respond)) as client:
        state.client = client
        monkeypatch.setattr(
            shacl,
            "make_httpx_client",
            lambda: make_httpx_client(transport=httpx2.MockTransport(respond)),
        )
        yield state


def cached(iri=BASE):
    with (Path.home() / ".kurra" / "validators.pkl").open("rb") as stream:
        return load(stream).graph(URIRef(iri))


def test_date_refresh_replaces_graph_and_preserves_ids(service, capsys):
    before = shacl.sync_validators(http_client=service.client)
    service.graphs[BASE] = validator(modified="2026-02-01", constraint="new")
    earlier_iri = "https://example.com/aaa"
    service.graphs[earlier_iri] = validator(earlier_iri)
    after = shacl.sync_validators(http_client=service.client)
    assert after[BASE]["id"] == before[BASE]["id"]
    assert after[earlier_iri]["id"] != after[BASE]["id"]
    assert isomorphic(cached(), service.graphs[BASE])
    assert (EX.shape, SH.message, Literal("old")) not in cached()
    assert "Refreshed:" in capsys.readouterr().out


@pytest.mark.parametrize(
    ("old_version", "new_version", "new_date", "refresh"),
    [
        (BASE + "#1", BASE + "#1", "2026-12-01", False),
        (BASE + "#1", BASE + "#2", "2025-01-01", True),
        (None, BASE + "#1", "2025-01-01", True),
        (BASE + "#1", None, "2026-12-01", False),
    ],
)
def test_version_precedes_date(service, old_version, new_version, new_date, refresh):
    service.graphs[BASE] = validator(version=old_version)
    shacl.sync_validators(http_client=service.client)
    original = cached()
    service.downloads.clear()
    service.graphs[BASE] = validator(
        version=new_version, modified=new_date, constraint="new"
    )
    shacl.sync_validators(http_client=service.client, force=True)
    assert service.downloads == ([BASE] if refresh else [])
    assert isomorphic(cached(), service.graphs[BASE] if refresh else original)


@pytest.mark.parametrize(
    "new_date",
    [
        "2026-01-01",
        "2025-01-01",
        None,
        Literal("bad-date"),
        Literal("2027-01-01"),
        Literal("2027-02-30", datatype=XSD.date, normalize=False),
    ],
)
def test_date_only_retained_without_newer_typed_date(service, new_date):
    shacl.sync_validators(http_client=service.client)
    service.downloads.clear()
    service.graphs[BASE] = validator(modified=new_date, constraint="changed")
    shacl.sync_validators(http_client=service.client)
    assert service.downloads == []
    assert (EX.shape, SH.message, Literal("old")) in cached()


def test_legacy_cache_without_dates_requires_explicit_pull_or_force(service):
    directory = Path.home() / ".kurra"
    directory.mkdir()
    dataset = Dataset()
    dataset.graph(URIRef(BASE)).__iadd__(validator(modified=None))
    with (directory / "validators.pkl").open("wb") as stream:
        dump(dataset, stream)
    with (directory / "validator_ids.pkl").open("wb") as stream:
        dump({URIRef(BASE): 42}, stream)
    shacl.sync_validators(http_client=service.client)
    assert service.downloads == []
    shacl.sync_validators(http_client=service.client, force=True)
    assert service.downloads == [BASE]
    assert shacl.list_local_validators()[BASE]["id"] == "42"
    assert shacl.validate(Graph(), 42)[0]
    service.graphs[BASE] = validator(modified=None, constraint="explicit pull")
    shacl.pull_validator(BASE, http_client=service.client)
    assert isomorphic(cached(), service.graphs[BASE])


@pytest.mark.parametrize(
    ("old_date", "new_date", "refresh"),
    [
        (
            Literal("2026-01-01", datatype=XSD.date),
            Literal("2026-01-01T01:00:00Z", datatype=XSD.dateTime),
            True,
        ),
        (
            Literal("2026-01-01T00:00:00Z", datatype=XSD.dateTime),
            Literal("2026-01-01T01:00:00+02:00", datatype=XSD.dateTime),
            False,
        ),
        (
            Literal("2026-01-01T00:00:00", datatype=XSD.dateTime),
            Literal("2026-01-01T00:00:01Z", datatype=XSD.dateTimeStamp),
            True,
        ),
        (
            Literal("2026-01-01", datatype=XSD.date),
            Literal("2026-02-01T00:00:00", datatype=XSD.dateTimeStamp),
            False,
        ),
    ],
)
def test_date_and_timestamp_comparison(service, old_date, new_date, refresh):
    service.graphs[BASE] = validator(modified=old_date)
    shacl.pull_validator(BASE, http_client=service.client)
    service.downloads.clear()
    service.graphs[BASE] = validator(modified=new_date, constraint="new")
    shacl.sync_validators(http_client=service.client)
    assert service.downloads == ([BASE] if refresh else [])


def test_ambiguous_dates_retained_and_versions_fail(service):
    shacl.pull_validator(BASE, http_client=service.client)
    original = cached()
    service.graphs[BASE].add(
        (URIRef(BASE), SDO.dateModified, Literal("2027-01-01", datatype=XSD.date))
    )
    service.downloads.clear()
    shacl.sync_validators(http_client=service.client)
    assert service.downloads == []
    service.graphs[BASE].add((URIRef(BASE), OWL.versionIRI, URIRef(BASE + "#1")))
    service.graphs[BASE].add((URIRef(BASE), OWL.versionIRI, URIRef(BASE + "#2")))
    with pytest.raises(RuntimeError, match="Failed to sync"):
        shacl.sync_validators(http_client=service.client)
    assert isomorphic(cached(), original)


def test_pull_cannot_discard_cached_version_metadata(service):
    service.graphs[BASE] = validator(version=BASE + "#1")
    shacl.pull_validator(BASE, http_client=service.client)
    original = cached()
    service.graphs[BASE] = validator(modified="2027-01-01")
    with pytest.raises(ValueError, match="version metadata disappeared"):
        shacl.pull_validator(BASE, http_client=service.client)
    assert isomorphic(cached(), original)


def test_selected_sync_can_add_and_retain_pinned_version(service):
    version = BASE + "#1"
    service.graphs[BASE] = validator(version=version)
    shacl.sync_validators(http_client=service.client, validator_iris=[version])
    assert set(shacl.list_local_validators()) == {version}
    service.graphs.clear()
    service.downloads.clear()
    shacl.sync_validators(
        http_client=service.client, validator_iris=[version], force=True
    )
    assert service.downloads == []


@pytest.mark.parametrize("version", [BASE + "#1", BASE + "/1"])
def test_pinned_and_unversioned_coexist_and_pin_is_offline(service, version, capsys):
    service.graphs[BASE] = validator(version=version)
    pinned = shacl.pull_validator(version, http_client=service.client)
    shacl.pull_validator(BASE, http_client=service.client)
    service.graphs[BASE] = validator(version=BASE + "#2", constraint="new")
    shacl.sync_validators(http_client=service.client, force=True)
    assert isomorphic(cached(version), pinned)
    assert isomorphic(cached(), service.graphs[BASE])
    assert shacl.list_local_validators()[version]["name"] == "Test validator"
    assert shacl.list_local_validators()[version]["version"] == version
    service.requests.clear()
    service.graphs.clear()
    assert isomorphic(shacl.pull_validator(version, http_client=service.client), pinned)
    assert shacl.validate(Graph(), version)[0]
    assert shacl.check_validator_known(version)
    assert service.requests == []
    assert "Pinned:" in capsys.readouterr().out


def test_unavailable_pin_is_not_substituted(service):
    service.graphs[BASE] = validator(version=BASE + "#2")
    with pytest.raises(ValueError, match="unavailable"):
        shacl.pull_validator(BASE + "#1", http_client=service.client)
    assert shacl.list_local_validators() == {}
    assert service.downloads == []


def test_trailing_hash_named_graph(service):
    base = "http://www.w3.org/ns/shacl-shacl#"
    version = base + "1.0.1"
    service.graphs = {base: validator(base, version=version)}
    shacl.pull_validator(version, http_client=service.client)
    assert service.downloads == [base]
    assert isomorphic(cached(version), service.graphs[base])


def test_missing_reference_fetch_does_not_refresh_other_entries(service):
    shacl.sync_validators(http_client=service.client)
    service.downloads.clear()
    service.graphs[BASE] = validator(modified="2027-01-01", constraint="changed")
    other = "https://example.com/other"
    service.graphs[other] = validator(other)
    assert shacl.validate(Graph(), other)[0]
    assert service.downloads == [other]
    assert (EX.shape, SH.message, Literal("old")) in cached()
    service.requests.clear()
    assert shacl.validate(Graph(), BASE)[0]
    assert shacl.check_validator_known(BASE)
    assert service.requests == []
    third = "https://example.com/third"
    service.graphs[third] = validator(third)
    assert shacl.check_validator_known(third)
    assert service.downloads == [other, third]
    assert not shacl.check_validator_known("https://example.com/missing")


def test_selected_sync_and_removed_catalogue_entries(service, capsys):
    shacl.sync_validators(http_client=service.client)
    other = "https://example.com/other"
    service.graphs[other] = validator(other)
    service.graphs[BASE] = validator(modified="2027-01-01", constraint="changed")
    service.downloads.clear()
    shacl.sync_validators(http_client=service.client, validator_iris=[])
    assert service.downloads == []
    shacl.sync_validators(http_client=service.client, validator_iris=[other, other])
    assert service.downloads == [other]
    assert (EX.shape, SH.message, Literal("old")) in cached()
    del service.graphs[BASE]
    shacl.sync_validators(http_client=service.client)
    assert BASE in shacl.list_local_validators()
    assert "not in remote catalogue" in capsys.readouterr().out


@pytest.mark.parametrize("status", [404, 422, 500])
def test_failed_download_preserves_cache_but_saves_successes(service, status, capsys):
    shacl.sync_validators(http_client=service.client)
    original = cached()
    other = "https://example.com/other"
    service.graphs[other] = validator(other)
    service.graphs[BASE] = validator(modified="2027-01-01")
    service.errors[BASE] = status
    with pytest.raises(RuntimeError, match="Failed to sync 1"):
        shacl.sync_validators(http_client=service.client)
    assert isomorphic(cached(), original)
    assert other in shacl.list_local_validators()
    assert "Failed:" in capsys.readouterr().out


def test_changed_version_during_download_preserves_cache(service):
    service.graphs[BASE] = validator(version=BASE + "#1")
    shacl.pull_validator(BASE, http_client=service.client)
    original = cached()
    service.graphs[BASE] = validator(version=BASE + "#2")
    service.on_download = lambda: service.graphs.update(
        {BASE: validator(version=BASE + "#3")}
    )
    with pytest.raises(RuntimeError, match="Failed to sync"):
        shacl.sync_validators(http_client=service.client)
    assert isomorphic(cached(), original)
    service.on_download = lambda: service.graphs.update(
        {BASE: validator(version=BASE + "#4")}
    )
    with pytest.raises(ValueError, match="Downloaded version differs"):
        shacl.pull_validator(BASE + "#3", http_client=service.client)


def test_cli_pull_sync_list_and_errors(service):
    runner = CliRunner()
    assert (
        runner.invoke(app, ["shacl", "listv"]).output.strip()
        == "No local validators found"
    )
    service.graphs[BASE] = validator(version=BASE + "#1")
    pulled = runner.invoke(app, ["shacl", "pullv", BASE + "#1"])
    assert pulled.exit_code == 0, pulled.output
    assert "Validator available:" in pulled.output
    synced = runner.invoke(app, ["shacl", "syncv", "--force"])
    assert synced.exit_code == 0, synced.output
    assert "Added:" in synced.output and "Pinned:" in synced.output
    listing = runner.invoke(app, ["shacl", "listv"], env={"COLUMNS": "300"})
    assert listing.exit_code == 0, listing.output
    assert "Version IRI" in listing.output and "2026-01-01" in listing.output
    failure = runner.invoke(app, ["shacl", "pullv", BASE + "#missing"])
    assert failure.exit_code != 0 and "unavailable" in failure.output
    assert "Traceback" not in failure.output
    assert runner.invoke(app, ["shacl", "pullv", "relative"]).exit_code != 0
