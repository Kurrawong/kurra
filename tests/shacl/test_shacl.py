from contextlib import nullcontext
from pathlib import Path
from pickle import dump, load

import httpx2
import pytest
from rdflib import Graph, Literal, Namespace, URIRef
from rdflib.compare import isomorphic
from rdflib.namespace import OWL, PROV, RDF, SDO, SH

from kurra.shacl import (
    SH12,
    check_validator_known,
    list_local_validators,
    sync_validators,
    validate,
)
from kurra.utils import load_graph, make_httpx_client

SHACL_TEST_DIR = Path(__file__).parent.resolve()
EX = Namespace("http://example.com/")


@pytest.fixture
def validator_service(monkeypatch, tmp_path):
    """Exercise HTTP and cache handling against a fixed validator catalogue."""
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))
    vocpub_iri = "https://linked.data.gov.au/def/vocpub/validator"
    other_iri = "https://example.com/validator"
    vocpub = Graph(identifier=URIRef(vocpub_iri))
    vocpub += load_graph(SHACL_TEST_DIR / "validator-vocpub-410.ttl")
    vocpub.add((URIRef(vocpub_iri), SDO.name, Literal("VocPub")))
    other = Graph(identifier=URIRef(other_iri))
    other.add((URIRef(other_iri), SDO.name, Literal("Other validator")))
    other.add((URIRef(other_iri), OWL.imports, URIRef(vocpub_iri)))
    validators = {vocpub_iri: vocpub, other_iri: other}
    downloaded = []

    def respond(request):
        assert request.url.host == "fuseki.dev.kurrawong.ai"
        if request.method == "POST":
            assert request.url.path == "/semback/sparql"
            return httpx2.Response(
                200,
                json={
                    "head": {"vars": ["p"]},
                    "results": {
                        "bindings": [
                            {"p": {"type": "uri", "value": iri}} for iri in validators
                        ]
                    },
                },
            )
        assert request.method == "GET"
        assert request.url.path == "/semback/sparql"
        iri = request.url.params["graph"]
        downloaded.append(iri)
        return httpx2.Response(
            200,
            text=validators[iri].serialize(format="turtle"),
            headers={"Content-Type": "text/turtle"},
        )

    with make_httpx_client(transport=httpx2.MockTransport(respond)) as client:
        yield client, validators, downloaded


def test_validate_simple():
    shacl_graph = load_graph(SHACL_TEST_DIR / "validator-vocpub-410.ttl")

    data_file = SHACL_TEST_DIR / "vocab-valid.ttl"
    valid, g, txt = validate(data_file, shacl_graph)
    assert valid

    data_file2 = SHACL_TEST_DIR / "vocab-invalid.ttl"
    valid2, g2, txt2, summary2 = validate(
        data_file2, shacl_graph, return_type="summary"
    )
    assert not valid2
    results = set(g2.subjects(RDF.type, SH.ValidationResult))
    assert len(summary2) > 0
    report_summary = summary2.value(
        predicate=RDF.type, object=EX.ValidationReportSummary, any=False
    )
    counts = summary2.value(report_summary, EX["counts"], any=False)
    assert (counts, RDF.type, EX.ValidationCounts) in summary2

    for severity, count_predicate in (
        (SH.Violation, EX.violationCount),
        (SH.Warning, EX.warningCount),
        (SH.Info, EX.infoCount),
    ):
        expected = sum(
            1 for result in results if (result, SH.resultSeverity, severity) in g2
        )
        assert (counts, count_predicate, Literal(expected)) in summary2

    for result_summary in summary2.subjects(RDF.type, EX.ValidationResultSummary):
        assert (report_summary, EX["result"], result_summary) in summary2
        shape = summary2.value(result_summary, SH.sourceShape)
        shape_results = {
            result for result in results if (result, SH.sourceShape, shape) in g2
        }
        assert summary2.value(result_summary, EX["count"]) == Literal(
            len(shape_results)
        )
        messages = list(summary2.objects(result_summary, SH.resultMessage))
        assert len(messages) == 1
        example_node = summary2.value(result_summary, EX.exampleNode)
        assert any(
            (result, SH.focusNode, example_node) in g2
            and (result, SH.resultMessage, messages[0]) in g2
            for result in shape_results
        )

    data_file3 = SHACL_TEST_DIR / "vocab-invalid2.ttl"
    valid3, g3, txt3 = validate(data_file3, shacl_graph)
    assert not valid3


def test_validate_multiple_data_files():
    data_files = [
        Path(__file__).parent / "vocab-invalid.ttl",
        Path(__file__).parent / "vocab-invalid-additions.ttl",
    ]
    v = validate(data_files, "https://linked.data.gov.au/def/vocpub/validator")
    assert v[0]


def test_sync_validators(validator_service):
    client, remote_validators, downloaded = validator_service
    kurra_cache = Path().home() / ".kurra"
    validators_cache = kurra_cache / "validators.pkl"
    assert list_local_validators() == {}
    known_validators = sync_validators(http_client=client)
    assert set(known_validators) == set(remote_validators)
    assert sorted(downloaded) == sorted(remote_validators)

    downloaded.clear()
    assert sync_validators(http_client=client) == known_validators
    assert sorted(downloaded) == sorted(remote_validators)
    downloaded.clear()

    removed_iri = "https://example.com/validator"
    with validators_cache.open("rb") as f:
        d = load(f)
    d.remove_graph(URIRef(removed_iri))
    with open(validators_cache, "wb") as f:
        dump(d, f)

    assert set(list_local_validators()) == set(remote_validators) - {removed_iri}
    assert sync_validators(http_client=client) == known_validators
    assert sorted(downloaded) == sorted(remote_validators)


@pytest.mark.parametrize("requested", [[], ["https://example.com/validator"]])
def test_sync_selected_validators(validator_service, capsys, requested):
    client, _, downloaded = validator_service
    validators = sync_validators(http_client=client, validator_iris=requested)
    assert set(validators) == set(requested)
    assert downloaded == requested
    output = capsys.readouterr().out
    assert f"Syncing only the {len(requested)} requested validators" in output

    downloaded.clear()
    assert sync_validators(http_client=client, validator_iris=requested) == validators
    assert downloaded == requested
    assert "Added:" not in capsys.readouterr().out


def test_sync_selection_preserves_cache(validator_service, capsys):
    client, remote_validators, downloaded = validator_service
    first, second = remote_validators
    sync_validators(http_client=client, validator_iris=[first])
    downloaded.clear()
    missing = "https://example.com/missing"
    with pytest.raises(RuntimeError, match="Failed to sync 1 validator"):
        sync_validators(http_client=client, validator_iris=[second, second, missing])
    validators = list_local_validators()
    assert set(validators) == set(remote_validators)
    assert downloaded == [second]
    assert f"Validator not in remote catalogue: {missing}" in capsys.readouterr().out


def test_list_local_validators(validator_service):
    client, remote_validators, downloaded = validator_service
    assert list_local_validators() == {}
    sync_validators(http_client=client)
    downloaded.clear()

    validators = list_local_validators()
    assert set(validators) == set(remote_validators)
    assert validators["https://example.com/validator"] == {
        "name": "Other validator",
        "id": "1",
        "imports": ["https://linked.data.gov.au/def/vocpub/validator"],
        "version": "",
        "modified": "",
    }
    assert (
        validators["https://linked.data.gov.au/def/vocpub/validator"]["name"]
        == "VocPub"
    )
    assert downloaded == []


@pytest.mark.parametrize(
    "filename, expected_valid",
    [("vocab-valid.ttl", True), ("vocab-invalid.ttl", False)],
)
def test_validate_by_id(validator_service, filename, expected_valid):
    client, remote_validators, _ = validator_service
    validators = sync_validators(http_client=client)
    iri = "https://linked.data.gov.au/def/vocpub/validator"
    validator_id = int(validators[iri]["id"])
    data_file = SHACL_TEST_DIR / filename

    valid, report, _ = validate(data_file, validator_id)
    reference_valid, reference_report, _ = validate(data_file, remote_validators[iri])

    assert valid is expected_valid
    assert valid == reference_valid
    assert isomorphic(report, reference_report)


def test_validate_advanced():
    shacl_graph = load_graph(SHACL_TEST_DIR / "advanced-validator.ttl")
    data_file = SHACL_TEST_DIR / "advanced-data.ttl"

    valid, g, txt = validate(data_file, shacl_graph)
    assert not valid

    valid, g, txt = validate(data_file, shacl_graph, advanced=True)
    assert valid


def test_check_validator_known(validator_service, monkeypatch):
    client, _, _ = validator_service
    monkeypatch.setattr("kurra.shacl.make_httpx_client", lambda: nullcontext(client))
    assert check_validator_known("https://linked.data.gov.au/def/vocpub/validator")
    assert not check_validator_known("https://linked.data.gov.au/def/vocpub/validatorx")


def test_summary(monkeypatch):
    # don't select a random node, select the first, ordered by string value
    # to ensure the exampleNode values in the expected and actual are the same
    monkeypatch.setattr(
        "kurra.shacl.choice",
        lambda examples: sorted(examples, key=lambda x: tuple(map(str, x)))[0],
    )

    expected = load_graph(
        """
        PREFIX ex: <http://example.com/>
        PREFIX schema: <https://schema.org/>
        PREFIX sh: <http://www.w3.org/ns/shacl#>

        [] a ex:ValidationReportSummary ;
            ex:counts [
                a ex:ValidationCounts ;
                ex:infoCount 0 ;
                ex:violationCount 1971 ;
                ex:warningCount 1314
            ] ;
            ex:result
                [
                    a ex:ValidationResultSummary ;
                    ex:count 657 ;
                    ex:exampleNode schema:AMRadioChannel ;
                    sh:resultMessage "Node :AMRadioChannel must conform to one or more shapes in <https://linked.data.gov.au/def/ontpub/req/2.2.1-prefLabel> , <https://linked.data.gov.au/def/ontpub/req/2.2.1-name>" ;
                    sh:sourceShape <https://linked.data.gov.au/def/ontpub/req/2.2.1>
                ],
                [
                    a ex:ValidationResultSummary ;
                    ex:count 657 ;
                    ex:exampleNode schema:AMRadioChannel ;
                    sh:resultMessage "Node :AMRadioChannel must conform to one or more shapes in <https://linked.data.gov.au/def/ontpub/req/2.2.2-property-shape-01> , <https://linked.data.gov.au/def/ontpub/req/2.2.2-property-shape-02>" ;
                    sh:sourceShape <https://linked.data.gov.au/def/ontpub/req/2.2.2>
                ],
                [
                    a ex:ValidationResultSummary ;
                    ex:count 657 ;
                    ex:exampleNode schema:AMRadioChannel ;
                    sh:resultMessage "Node :AMRadioChannel must conform to one or more shapes in <https://linked.data.gov.au/def/ontpub/req/2.2.3-property-shape-01> , <https://linked.data.gov.au/def/ontpub/req/2.2.3-property-shape-02> , <https://linked.data.gov.au/def/ontpub/req/2.2.3-property-shape-03>" ;
                    sh:sourceShape <https://linked.data.gov.au/def/ontpub/req/2.2.3>
                ],
                [
                    a ex:ValidationResultSummary ;
                    ex:count 657 ;
                    ex:exampleNode schema:AMRadioChannel ;
                    sh:resultMessage "Requirement 2.1.16: All sh:NodeShape and sh:PropertyShape instances MUST indicate the ontology that defines then with the rdfs:isDefinedBy property." ;
                    sh:sourceShape <https://linked.data.gov.au/def/ontpub/req/2.1.16-property-shape>
                ],
                [
                    a ex:ValidationResultSummary ;
                    ex:count 657 ;
                    ex:exampleNode schema:AMRadioChannel ;
                    sh:resultMessage "Requirement 2.2.4: Each element in an ontology SHOULD have at least one example of use indicated with a skos:example property that should be a text literal, preferably showing RDF source code." ;
                    sh:sourceShape <https://linked.data.gov.au/def/ontpub/req/2.2.4-property>
                ] .
             """
    )
    _, _, _, summary = validate(
        SHACL_TEST_DIR / "sdo-orig.ttl",
        "https://linked.data.gov.au/def/ontpub/validator",
        return_type="summary",
    )

    assert isomorphic(summary, expected)


def test_provenance():
    data_file = SHACL_TEST_DIR / "vocab-invalid.ttl"
    shacl_file = SHACL_TEST_DIR / "validator-vocpub-410.ttl"

    valid, g, txt, provenance = validate(
        data_file, shacl_file, return_type="provenance"
    )
    assert not valid

    # Can't really do expected string like summary test because of the startedAtTime and endedAtTime values
    report_node = provenance.value(predicate=RDF.type, object=SH.ValidationReport)
    assert report_node is not None
    assert (report_node, SH.conforms, Literal(False)) in provenance

    activity_node = provenance.value(predicate=RDF.type, object=SH12.ShaclActivity)
    assert activity_node is not None
    assert (activity_node, PROV.generated, report_node) in provenance
    assert provenance.value(activity_node, PROV.startedAtTime) is not None
    assert provenance.value(activity_node, PROV.endedAtTime) is not None

    agent_node = provenance.value(predicate=RDF.type, object=SH12.ShaclAgent)
    assert str(agent_node).startswith("https://pypi.org/project/pyshacl/")
    assert (activity_node, PROV.wasAssociatedWith, agent_node) in provenance

    data_graph_node = URIRef(data_file.resolve().as_uri())
    assert (data_graph_node, RDF.type, SH12.DataGraph) in provenance
    assert (activity_node, SH12.usedDataGraph, data_graph_node) in provenance

    shapes_graph_node = URIRef(shacl_file.resolve().as_uri())
    assert (shapes_graph_node, RDF.type, SH12.ShapesGraph) in provenance
    assert (activity_node, SH12.usedShapesGraph, shapes_graph_node) in provenance


def test_provenance_iri():
    """A Semantic Background validator IRI is used as the Shapes Graph node directly"""
    _, _, _, provenance = validate(
        SHACL_TEST_DIR / "vocab-invalid.ttl",
        "https://linked.data.gov.au/def/vocpub/validator",
        return_type="provenance",
    )
    shapes_graph_node = URIRef("https://linked.data.gov.au/def/vocpub/validator")
    assert (shapes_graph_node, RDF.type, SH12.ShapesGraph) in provenance


def test_validate_iri_cold_cache(validator_service, monkeypatch):
    """Validating by IRI fetches only that validator into an empty cache."""
    client, _, downloaded = validator_service
    monkeypatch.setattr("kurra.shacl.make_httpx_client", lambda: nullcontext(client))

    valid, _, _ = validate(
        SHACL_TEST_DIR / "vocab-valid.ttl",
        "https://linked.data.gov.au/def/vocpub/validator",
    )
    assert valid
    assert downloaded == ["https://linked.data.gov.au/def/vocpub/validator"]
