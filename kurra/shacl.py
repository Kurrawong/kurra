"""SHACL functions."""

import json
import warnings
from collections.abc import Sequence
from datetime import datetime, timezone
from importlib.metadata import version
from pathlib import Path
from pickle import dump, load
from random import choice
from tempfile import NamedTemporaryFile
from typing import Literal, overload
from urllib.parse import urlsplit

import httpx2
from pyshacl import validate as v
from rdflib import BNode, Dataset, Graph, Namespace, URIRef
from rdflib import Literal as RDFLiteral
from rdflib.namespace import OWL, PROV, RDF, SDO, SH, XSD, DefinedNamespace
from srl.engine import RuleEngine
from srl.parser import SRLParser

import kurra.sparql
from kurra.db.gsp import get as gsp_get
from kurra.sparql import query
from kurra.utils import GraphInput, load_graph, make_httpx_client

EX = Namespace("http://example.com/")
SEMBACK_SPARQL_ENDPOINT = "https://fuseki.dev.kurrawong.ai/semback/sparql"


def _cached_validators() -> Dataset:
    path = Path.home() / ".kurra" / "validators.pkl"
    return _load_pickle(path) if path.is_file() else Dataset()


def _cached_graph(dataset: Dataset, iri: str) -> Graph | None:
    return next((g for g in dataset.graphs() if str(g.identifier) == iri), None)


def _metadata_subject(graph: Graph, iri: str) -> URIRef:
    # Pinned copies retain the original graph's metadata subject.
    subjects = list(graph.subjects(OWL.versionIRI, URIRef(iri)))
    return subjects[0] if len(subjects) == 1 else URIRef(iri)


def _version_iri(graph: Graph, iri: str) -> str | None:
    values = set(graph.objects(_metadata_subject(graph, iri), OWL.versionIRI))
    if not values:
        return None
    if len(values) != 1 or not isinstance(next(iter(values)), URIRef):
        raise ValueError(f"Invalid or ambiguous owl:versionIRI for {iri}")
    return str(next(iter(values)))


def _modified_date(graph: Graph, iri: str) -> datetime | None:
    values = set(graph.objects(_metadata_subject(graph, iri), SDO.dateModified))
    if len(values) != 1:
        return None
    value = next(iter(values))
    if (
        not isinstance(value, RDFLiteral)
        or value.ill_typed is True
        or value.datatype
        not in (
            XSD.date,
            XSD.dateTime,
            XSD.dateTimeStamp,
        )
    ):
        return None
    try:
        parsed = str(value)
        if value.datatype == XSD.date:
            # Preserve an explicit timezone on xsd:date values.
            parsed = parsed[:10] + "T00:00:00" + parsed[10:]
        result = datetime.fromisoformat(parsed.replace("Z", "+00:00"))
        if value.datatype == XSD.dateTimeStamp and result.tzinfo is None:
            return None
        return result.replace(tzinfo=result.tzinfo or timezone.utc).astimezone(
            timezone.utc
        )
    except ValueError:
        return None


def _remote_validators(client: httpx2.Client) -> dict[str, Graph]:
    response = query(
        SEMBACK_SPARQL_ENDPOINT,
        """
        PREFIX schema: <https://schema.org/>
        PREFIX owl: <http://www.w3.org/2002/07/owl#>
        SELECT ?p ?modified ?version WHERE {
            <https://data.kurrawong.ai/sb/validators> schema:hasPart ?p .
            OPTIONAL { GRAPH ?p { ?p schema:dateModified ?modified } }
            OPTIONAL { GRAPH ?p { ?p owl:versionIRI ?version } }
        }
        """,
        http_client=client,
        return_format="original",
    )
    catalogue = {}
    for row in json.loads(response)["results"]["bindings"]:
        iri = row["p"]["value"]
        graph = catalogue.setdefault(iri, Graph(identifier=URIRef(iri)))
        for key, predicate in (
            ("version", OWL.versionIRI),
            ("modified", SDO.dateModified),
        ):
            if key in row:
                binding = row[key]
                value = (
                    URIRef(binding["value"])
                    if binding["type"] == "uri"
                    else RDFLiteral(
                        binding["value"],
                        datatype=binding.get("datatype"),
                        lang=binding.get("xml:lang"),
                    )
                )
                graph.add((URIRef(iri), predicate, value))
    return catalogue


def _resolve_validator_iri(iri: str, catalogue: dict[str, Graph]) -> tuple[str, bool]:
    """Resolve a reference to its catalogue graph and whether it is pinned."""
    if iri in catalogue:
        return iri, False
    matches = [
        base
        for base, graph in catalogue.items()
        if (URIRef(base), OWL.versionIRI, URIRef(iri)) in graph
    ]
    if len(matches) == 1:
        return matches[0], True
    if len(matches) > 1:
        raise ValueError(f"Ambiguous validator version: {iri}")
    base, separator, fragment = iri.partition("#")
    if separator and fragment:
        # Some unversioned identifiers (notably SHACL-SHACL) end in '#'.
        for candidate in (base, base + "#"):
            if candidate in catalogue:
                raise ValueError(f"Requested validator version is unavailable: {iri}")
    raise ValueError(f"Validator not in remote catalogue: {iri}")


def _download_validator(base: str, client: httpx2.Client) -> Graph:
    graph = gsp_get(SEMBACK_SPARQL_ENDPOINT, base, http_client=client)
    if not isinstance(graph, Graph) or not len(graph):
        raise RuntimeError(
            f"The graph {base} was not obtained from {SEMBACK_SPARQL_ENDPOINT}"
        )
    return graph


def _write_validator_cache(dataset: Dataset) -> None:
    directory = Path.home() / ".kurra"
    directory.mkdir(exist_ok=True)
    ids_path = directory / "validator_ids.pkl"
    ids = _load_pickle(ids_path) if ids_path.is_file() else {}
    next_id = max(ids.values(), default=0) + 1
    for graph in sorted(dataset.graphs(), key=lambda g: str(g.identifier)):
        if graph.identifier == dataset.default_graph.identifier:
            continue
        if graph.identifier not in ids:
            ids[graph.identifier] = next_id
            next_id += 1
    # Publish IDs first: extra IDs are harmless if the dataset replacement fails.
    for name, value in (("validator_ids.pkl", ids), ("validators.pkl", dataset)):
        temporary_path = None
        try:
            with NamedTemporaryFile(dir=directory, delete=False) as temporary:
                temporary_path = Path(temporary.name)
                dump(value, temporary)
            temporary_path.replace(directory / name)
        finally:
            if temporary_path is not None:
                temporary_path.unlink(missing_ok=True)


def _store_validator(dataset: Dataset, iri: str, graph: Graph) -> None:
    dataset.remove_graph(URIRef(iri))
    target = dataset.graph(URIRef(iri))
    target += graph


def _refresh_reason(
    local: Graph, remote: Graph, iri: str, force: bool = False
) -> tuple[bool, str]:
    local_version = _version_iri(local, iri)
    remote_version = _version_iri(remote, iri)
    if local_version == iri:
        return False, "pinned version"
    if remote_version is not None:
        return (
            remote_version != local_version,
            "version changed" if remote_version != local_version else "same version",
        )
    if local_version is not None:
        return False, "published version metadata disappeared"
    if force:
        return True, "forced date-only refresh"
    old_date, new_date = _modified_date(local, iri), _modified_date(remote, iri)
    if old_date is None or new_date is None:
        return False, "missing, invalid or ambiguous modification date"
    return (
        new_date > old_date,
        "newer modification date"
        if new_date > old_date
        else "same or older modification date",
    )


class SH12(DefinedNamespace):
    """SHACL 1.2 Profiling vocabulary terms not yet in rdflib's DefinedNamespace SH."""

    _NS = Namespace(str(SH))
    _fail = True

    DataGraph: URIRef
    ShapesGraph: URIRef
    ShaclAgent: URIRef
    ShaclActivity: URIRef
    usedDataGraph: URIRef
    usedShapesGraph: URIRef


def _summarize_validation_results(validation_report: Graph) -> Graph:
    """Create a compact summary of a pySHACL validation results graph."""
    sg = Graph()
    sg.bind("ex", EX)
    sg.bind("sh", SH)

    results = set(
        validation_report.subjects(predicate=RDF.type, object=SH.ValidationResult)
    )
    report_summary = BNode()
    sg.add((report_summary, RDF.type, EX.ValidationReportSummary))

    summary = BNode()
    sg.add((summary, RDF.type, EX.ValidationCounts))
    sg.add((report_summary, EX["counts"], summary))

    for severity, predicate in (
        (SH.Violation, EX.violationCount),
        (SH.Warning, EX.warningCount),
        (SH.Info, EX.infoCount),
    ):
        count = sum(
            1
            for result in results
            if (result, SH.resultSeverity, severity) in validation_report
        )
        sg.add((summary, predicate, RDFLiteral(count)))

    results_by_shape = {}
    for result in results:
        for shape in validation_report.objects(result, SH.sourceShape):
            results_by_shape.setdefault(shape, []).append(result)

    for shape, shape_results in results_by_shape.items():
        s = BNode()
        sg.add((s, RDF.type, EX.ValidationResultSummary))
        sg.add((report_summary, EX["result"], s))
        sg.add((s, EX["count"], RDFLiteral(len(shape_results))))
        sg.add((s, SH.sourceShape, shape))

        examples = [
            (focus_node, message)
            for result in shape_results
            for focus_node in validation_report.objects(result, SH.focusNode)
            for message in validation_report.objects(result, SH.resultMessage)
        ]
        if examples:
            focus_node, message = choice(examples)
            sg.add((s, EX.exampleNode, focus_node))
            sg.add((s, SH.resultMessage, message))

    return sg


def _load_pickle(path: Path):
    with path.open("rb") as pickle_file:
        return load(pickle_file)


def _extract_data_graph_nodes(
    data: GraphInput | Sequence[GraphInput],
) -> list[URIRef | BNode]:
    """Identifies the Data Graph(s) supplied to validate(), by file location if known."""
    items = data if isinstance(data, Sequence) and not isinstance(data, str) else [data]
    return [
        URIRef(item.resolve().as_uri()) if isinstance(item, Path) else BNode()
        for item in items
    ]


def _extract_shapes_graph_node(shacl: Graph | Path | str | int) -> URIRef | BNode:
    """Identifies the Shapes Graph supplied to validate(): its Semantic Background IRI if resolved via one, its file location if given as a path, otherwise a blank node."""
    if isinstance(shacl, str) and shacl.startswith("http"):
        return URIRef(shacl)

    if isinstance(shacl, int) or (isinstance(shacl, str) and shacl.isnumeric()):
        local_validators = list_local_validators()
        for iri, info in local_validators.items():
            if int(info["id"]) == int(shacl):
                return URIRef(iri)

    if isinstance(shacl, Path):
        return URIRef(shacl.resolve().as_uri())

    if isinstance(shacl, str) and Path(shacl).exists():
        return URIRef(Path(shacl).resolve().as_uri())

    return BNode()


def _build_provenance_graph(
    report_graph: Graph,
    data_graph_nodes: list[URIRef | BNode],
    shapes_graph_node: URIRef | BNode,
    started_at: datetime,
    ended_at: datetime,
    engine: str = "pyshacl",
) -> Graph:
    """Builds a PROV-O provenance graph for a validation run, following the activity-centric pattern in the SHACL 1.2 Profiling vocabulary's persisting validation results section."""
    pg = Graph()
    pg += report_graph
    pg.bind("prov", PROV)
    pg.bind("sh", SH12)

    report_node = pg.value(predicate=RDF.type, object=SH.ValidationReport)

    agent_node = URIRef(f"https://pypi.org/project/{engine}/{version(engine)}/")
    pg.add((agent_node, RDF.type, SH12.ShaclAgent))

    for data_graph_node in data_graph_nodes:
        pg.add((data_graph_node, RDF.type, SH12.DataGraph))

    pg.add((shapes_graph_node, RDF.type, SH12.ShapesGraph))

    activity_node = BNode()
    pg.add((activity_node, RDF.type, SH12.ShaclActivity))
    pg.add((activity_node, SDO.description, RDFLiteral("Validation Activity")))
    pg.add((activity_node, PROV.wasAssociatedWith, agent_node))
    for data_graph_node in data_graph_nodes:
        pg.add((activity_node, SH12.usedDataGraph, data_graph_node))
    pg.add((activity_node, SH12.usedShapesGraph, shapes_graph_node))
    if report_node is not None:
        pg.add((activity_node, PROV.generated, report_node))
    pg.add(
        (
            activity_node,
            PROV.startedAtTime,
            RDFLiteral(started_at.isoformat()[:19], datatype=XSD.dateTime),
        )
    )
    pg.add(
        (
            activity_node,
            PROV.endedAtTime,
            RDFLiteral(ended_at.isoformat()[:19], datatype=XSD.dateTime),
        )
    )

    return pg


def _validate_with_rudof(
    data: GraphInput | Sequence[GraphInput], shapes_graph: Graph
) -> tuple[bool, Graph, str]:
    from pyrudof import (
        RDFFormat,
        ReaderMode,
        ResultShaclValidationFormat,
        Rudof,
        RudofConfig,
        ShaclFormat,
        ShaclValidationMode,
    )

    def as_turtle(graph: Graph) -> str:
        if isinstance(graph, Dataset) and not graph.default_union:
            union = Graph()
            union.addN((s, p, o, union) for s, p, o, _ in graph.quads())
            graph = union
        return graph.serialize(format="turtle")

    rudof = Rudof(RudofConfig())
    rudof.read_shacl(as_turtle(shapes_graph), ShaclFormat.Turtle)
    formats = {
        ".rdf": RDFFormat.RdfXml,
        ".xml": RDFFormat.RdfXml,
        ".owl": RDFFormat.RdfXml,
        ".nt": RDFFormat.NTriples,
        ".n3": RDFFormat.N3,
        ".nq": RDFFormat.NQuads,
        ".trig": RDFFormat.TriG,
        ".json": RDFFormat.JsonLd,
        ".jsonld": RDFFormat.JsonLd,
    }
    items = data if isinstance(data, (list, tuple)) else [data]
    for item in items:
        if not isinstance(item, Path):
            rudof.read_data(
                as_turtle(load_graph(item)),
                RDFFormat.Turtle,
                reader_mode=ReaderMode.Strict,
                merge=True,
            )
            continue
        if not item.exists():
            raise FileNotFoundError(f"Graph path does not exist: {item}")
        paths = sorted(item.glob("*.ttl")) if item.is_dir() else [item]
        for path in paths:
            if path.is_file():
                rudof.read_data(
                    path,
                    formats.get(path.suffix.lower(), RDFFormat.Turtle),
                    base=path.resolve().as_uri(),
                    reader_mode=ReaderMode.Strict,
                    merge=True,
                )
    report = rudof.validate_shacl(ShaclValidationMode.Native)
    graph = Graph().parse(
        data=rudof.serialize_shacl_validation_results(
            ResultShaclValidationFormat.Turtle
        ),
        format="turtle",
    )
    # Match pySHACL's allow_warnings=True handling of non-violation results.
    report_node = graph.value(predicate=RDF.type, object=SH.ValidationReport)
    results = list(graph.objects(report_node, SH.result))
    conforms = report.conforms or (
        bool(results)
        and all(
            graph.value(result, SH.resultSeverity) in (SH.Info, SH.Warning)
            for result in results
        )
    )
    graph.set((report_node, SH.conforms, RDFLiteral(conforms)))
    message = rudof.serialize_shacl_validation_results(
        ResultShaclValidationFormat.Details
    )
    return conforms, graph, message


@overload
def validate(
    data: GraphInput | Sequence[GraphInput],
    shacl: Graph | Path | str | int,
    hide_warnings: bool = False,
    advanced: bool = False,
    return_type: Literal["basic"] = "basic",
    *,
    use_rudof: bool = False,
) -> tuple[bool, Graph, str]: ...


@overload
def validate(
    data: GraphInput | Sequence[GraphInput],
    shacl: Graph | Path | str | int,
    hide_warnings: bool,
    advanced: bool,
    return_type: Literal["summary"],
    *,
    use_rudof: bool = False,
) -> tuple[bool, Graph, str, Graph]: ...


@overload
def validate(
    data: GraphInput | Sequence[GraphInput],
    shacl: Graph | Path | str | int,
    hide_warnings: bool,
    advanced: bool,
    return_type: Literal["provenance"],
    *,
    use_rudof: bool = False,
) -> tuple[bool, Graph, str, Graph]: ...


def validate(
    data: GraphInput | Sequence[GraphInput],
    shacl: Graph | Path | str | int,
    hide_warnings: bool = False,
    advanced: bool = False,
    return_type: Literal["basic", "summary", "provenance"] = "basic",
    *,
    use_rudof: bool = False,
) -> tuple[bool, Graph, str] | tuple[bool, Graph, str, Graph]:
    """Validates a data graph using a shapes graph.

    Args:
        data: A local RDF file path (a string or Path), a graph, or a sequence of these inputs.
            Multiple inputs are merged before validation.
        shacl: The SHACL shapes to validate with
        hide_warnings: If True, remove Warning and Info results from the report.
        advanced: Enable pySHACL's advanced features. This setting does not apply to Rudof.
        use_rudof: If true, use Rudof if installed; otherwise warn and use pySHACL.
        return_type: What to return alongside the validation status, results graph and message.
            "basic" (the default) returns just those three. "summary" adds a compact summary graph.
            "provenance" adds a PROV-O provenance graph, per the SHACL 1.2 Profiling vocabulary's
            persisting validation results guidance.

    Returns:
        tuple[bool, Graph, str] | tuple[bool, Graph, str, Graph]: The validation status,
            results graph and message, plus a summary graph or a provenance graph if
            requested via return_type.

    Raises:
        ValueError: If a local validator ID or requested version is unavailable.
        RuntimeError: If the shapes graph cannot be resolved, locally or from the Semantic Background.
    """
    shapes_graph = get_validator_graph(shacl)

    if shapes_graph is None:
        raise RuntimeError(f"Not able to load shapes graph: {shacl}")

    def resolve_data_path(item: GraphInput) -> GraphInput:
        if isinstance(item, str):
            path = Path(item)
            try:
                if path.exists():
                    return path
            except OSError:
                # A serialized RDF string need not be a valid filesystem path.
                pass
        return item

    if isinstance(data, Sequence) and not isinstance(data, str):
        data = [resolve_data_path(item) for item in data]
    else:
        data = resolve_data_path(data)
    if use_rudof:
        started_at = datetime.now()
        try:
            tf, g, msg = _validate_with_rudof(data, shapes_graph)
        except ModuleNotFoundError as exc:
            if exc.name != "pyrudof":
                raise
            warnings.warn(
                "pyrudof is not installed; falling back to pySHACL. "
                'To enable Rudof, install "kurra[rudof]".',
                stacklevel=2,
            )
            use_rudof = False

    if not use_rudof:
        data_graph = load_graph(data)
        started_at = datetime.now()
        tf, g, msg = v(
            data_graph, shacl_graph=shapes_graph, allow_warnings=True, advanced=advanced
        )
    ended_at = datetime.now()

    if hide_warnings:
        for s in g.subjects(predicate=RDF.type, object=SH.ValidationResult):
            if not g.value(subject=s, predicate=SH.resultSeverity) == SH.Violation:
                g = g - g.cbd(s)

    result = [tf, g, msg]
    if return_type == "summary":
        result.append(_summarize_validation_results(g))
    elif return_type == "provenance":
        result.append(
            _build_provenance_graph(
                g,
                _extract_data_graph_nodes(data),
                _extract_shapes_graph_node(shacl),
                started_at,
                ended_at,
                engine="pyrudof" if use_rudof else "pyshacl",
            )
        )
    return tuple(result)


def list_local_validators() -> dict[str, dict[str, str | list[str]]]:
    """List the SHACL validators cached locally, without contacting the Semantic Background.

    Returns:
        A dict keyed by validator IRI, each value holding `id`, `name`, `imports`,
        `version`, and `modified`. Missing metadata is represented by an empty
        string. Empty if nothing is cached yet. Numeric IDs remain stable as
        validators are added or refreshed.
    """
    kurra_cache = Path().home() / ".kurra"
    validators_cache = kurra_cache / "validators.pkl"
    validator_ids_cache = kurra_cache / "validator_ids.pkl"

    if Path.is_file(validators_cache):
        local_validators = {}
        cv = _load_pickle(validators_cache)
        cv: Dataset
        validator_iris = [
            x.identifier
            for x in cv.graphs()
            if str(x.identifier) not in ["urn:x-rdflib:default"]
        ]

        validator_ids = _load_pickle(validator_ids_cache)

        for validator_iri in sorted(validator_iris):
            validator_id = validator_ids[validator_iri]
            graph = cv.graph(validator_iri)
            subject = _metadata_subject(graph, str(validator_iri))
            validator_name = graph.value(subject=subject, predicate=SDO.name)
            validator_imports = [
                str(obj)
                for obj in load_graph(cv.graph(validator_iri)).objects(
                    subject=subject, predicate=OWL.imports
                )
            ]
            local_validators[str(validator_iri)] = {
                "name": str(validator_name),
                "id": str(validator_id),
                "imports": validator_imports,
                "version": ", ".join(
                    sorted(str(x) for x in graph.objects(subject, OWL.versionIRI))
                ),
                "modified": ", ".join(
                    sorted(str(x) for x in graph.objects(subject, SDO.dateModified))
                ),
            }

        return local_validators
    else:
        return {}


def sync_validators(
    http_client: httpx2.Client | None = None,
    validator_iris: list[str] | None = None,
    *,
    force: bool = False,
) -> dict[str, dict[str, str | list[str]]]:
    """Explicitly add and refresh Semantic Background validators in the local cache.

    Published version IRIs take precedence over modification dates: a changed
    version refreshes the unversioned entry, and an unchanged version retains it.
    Without version IRIs on either side, only a newer valid modification date
    triggers refresh. Missing/invalid dates or disappearing version metadata
    retain the cached graph. Version-pinned entries are never replaced.

    Args:
        http_client: Optional client, including credentials. Otherwise a client
            with a 30-second timeout is created.
        validator_iris: Restrict sync to these references. An empty list syncs
            nothing; None syncs the whole remote catalogue. Other local entries
            are retained, including validators removed from the catalogue.
        force: Refresh date-only entries even when dates cannot be compared.
            Does not override version identity or replace pinned entries.

    Returns:
        The local listing, as returned by `list_local_validators`. Prints each
        outcome (added, refreshed, retained, pinned, or failed) and its reason.

    Raises:
        RuntimeError: If one or more validators fail to sync. Successful changes
            are saved, and failed entries retain their previous cached graph.
    """
    if http_client is None:
        with make_httpx_client() as client:
            return sync_validators(
                http_client=client, validator_iris=validator_iris, force=force
            )

    catalogue = _remote_validators(http_client)
    dataset = _cached_validators()
    requested = set(catalogue if validator_iris is None else validator_iris)
    if validator_iris is not None:
        print(f"Syncing only the {len(requested)} requested validators")

    changed = False
    failures = []
    for iri in sorted(requested):
        local = _cached_graph(dataset, iri)
        try:
            if local is not None and _version_iri(local, iri) == iri:
                print(f"Pinned: {iri} (never replaced)")
                continue
            if iri not in catalogue:
                # Exact pinned references can be requested independently of the catalogue keys.
                base, pinned = _resolve_validator_iri(iri, catalogue)
            else:
                base, pinned = iri, False
            remote = catalogue[base]
            reason = "not cached"
            if local is not None:
                refresh, reason = _refresh_reason(local, remote, base, force)
                if not refresh:
                    print(f"Retained: {iri} ({reason})")
                    continue
            graph = _download_validator(base, http_client)
            expected_version = iri if pinned else _version_iri(remote, base)
            if _version_iri(graph, base) != expected_version:
                raise ValueError(
                    f"Downloaded version differs from requested/catalogue version for {iri}; retry sync"
                )
            if local is not None:
                refresh, reason = _refresh_reason(local, graph, base, force)
                if not refresh:
                    print(f"Retained: {iri} ({reason})")
                    continue
            _store_validator(dataset, iri, graph)
            changed = True
            print(f"{'Refreshed' if local is not None else 'Added'}: {iri} ({reason})")
        except Exception as exc:
            failures.append(iri)
            print(f"Failed: {iri} ({exc}); previous cache retained")

    if validator_iris is None:
        for graph in dataset.graphs():
            iri = str(graph.identifier)
            if (
                graph.identifier != dataset.default_graph.identifier
                and iri not in requested
            ):
                print(
                    f"{'Pinned' if _version_iri(graph, iri) == iri else 'Retained'}: {iri} (not in remote catalogue)"
                )
    if changed:
        _write_validator_cache(dataset)
    if failures:
        raise RuntimeError(
            f"Failed to sync {len(failures)} validator(s): {', '.join(failures)}"
        )
    return list_local_validators()


def pull_validator(iri: str, http_client: httpx2.Client | None = None) -> Graph:
    """Explicitly fetch one validator by unversioned or versioned IRI.

    An unversioned pull fetches the currently published graph even if its date
    is missing or unchanged. A pinned pull checks the declared owl:versionIRI
    before caching a separate immutable copy. An already cached pinned copy is
    returned without network access. Historical versions no longer published
    by Semantic Background cannot be fetched, but cached copies remain usable.

    Args:
        iri: An HTTP(S) validator IRI. Fragment versions resolve through their
            unversioned named graph; path versions use the catalogue's
            owl:versionIRI relationship. Unversioned trailing '#' is preserved.
        http_client: Optional HTTP client; a 30-second client is created otherwise.

    Returns:
        The shapes graph, identified by the requested IRI.

    Raises:
        ValueError: If the IRI is invalid, unknown, ambiguous, or the requested
            version is not currently available. Existing pinned entries are
            never replaced, and an unversioned pull cannot discard a previously
            declared version when published version metadata disappears.
        RuntimeError: If the graph cannot be downloaded. The previous cache is
            retained on any fetch or metadata failure.
    """
    parts = urlsplit(iri)
    if parts.scheme not in ("http", "https") or not parts.netloc:
        raise ValueError("Validator IRI must be an absolute HTTP(S) IRI")
    dataset = _cached_validators()
    local = _cached_graph(dataset, iri)
    if local is not None and _version_iri(local, iri) == iri:
        return local
    if http_client is None:
        with make_httpx_client() as client:
            return pull_validator(iri, http_client=client)
    catalogue = _remote_validators(http_client)
    base, pinned = _resolve_validator_iri(iri, catalogue)
    graph = _download_validator(base, http_client)
    expected = iri if pinned else _version_iri(catalogue[base], base)
    actual = _version_iri(graph, base)
    if actual != expected:
        raise ValueError(
            f"Downloaded version differs from requested/catalogue version for {iri}"
        )
    if local is not None and _version_iri(local, iri) and not actual:
        raise ValueError(f"Published version metadata disappeared for {iri}")
    _store_validator(dataset, iri, graph)
    _write_validator_cache(dataset)
    return dataset.graph(URIRef(iri))


def get_validator_graph(
    graph_or_file_or_url_or_id: Graph | Path | str | int,
) -> Graph | None:
    """Resolve a validator reference to its shapes graph.

    Args:
        graph_or_file_or_url_or_id: A Graph, RDF file path, local validator ID,
            or validator IRI. Cached IRIs are used without refreshing; missing
            IRIs are fetched through `pull_validator`.

    Returns:
        The resolved shapes Graph, or None if it could not be resolved.
    """
    kurra_cache = Path().home() / ".kurra"
    validators_cache = kurra_cache / "validators.pkl"
    validator_ids_cache = kurra_cache / "validator_ids.pkl"

    # it's a local ID so look it up in cache
    if isinstance(graph_or_file_or_url_or_id, int) or (
        isinstance(graph_or_file_or_url_or_id, str)
        and graph_or_file_or_url_or_id.isdigit()
    ):
        validator_ids = (
            _load_pickle(validator_ids_cache) if validator_ids_cache.is_file() else {}
        )
        validator_iris = [
            key
            for key, value in validator_ids.items()
            if value == int(graph_or_file_or_url_or_id)
        ]
        if len(validator_iris) != 1:
            raise ValueError(
                f"Could not find validator for {graph_or_file_or_url_or_id}"
            )

        cv = _load_pickle(validators_cache)
        cv: Dataset
        graph = _cached_graph(cv, str(validator_iris[0]))
        if graph is None:
            raise ValueError(
                f"Could not find validator for {graph_or_file_or_url_or_id}"
            )
        return graph

    # cater for CLI making paths strings
    if isinstance(graph_or_file_or_url_or_id, str):
        if graph_or_file_or_url_or_id.startswith(("http://", "https://")):
            cached = _cached_graph(_cached_validators(), graph_or_file_or_url_or_id)
            return (
                cached
                if cached is not None
                else pull_validator(graph_or_file_or_url_or_id)
            )
        if Path(graph_or_file_or_url_or_id).exists():
            return load_graph(Path(graph_or_file_or_url_or_id))

    try:
        return load_graph(graph_or_file_or_url_or_id)
    except Exception:
        return None


def check_validator_known(validator_iri: str) -> bool:
    """Check a validator IRI locally, fetching only that reference if missing.

    Args:
        validator_iri: The IRI of the validator to check.

    Returns:
        True if cached or successfully fetched from Semantic Background. False
        for unknown or unavailable versions. Network failures propagate.
    """
    if _cached_graph(_cached_validators(), validator_iri) is not None:
        return True
    try:
        pull_validator(validator_iri)
    except ValueError:
        return False
    return True


def infer(
    data: Graph | Path | str,
    rules: Graph | Path | str,
    include_base: bool = False,
) -> Graph:
    """Apply SHACL Rules (SRL) to a data graph and return the inferred triples.

    If `rules` contains a SPARQL `DELETE` statement, it is run directly as a SPARQL update instead of being parsed as SRL.

    Args:
        data: The data graph to apply the rules to.
        rules: The SRL rules to apply, as a string or a path to a `.srl` file, or a raw SPARQL update if it contains `DELETE`.
        include_base: If True, include the original data triples in the result.

    Returns:
        The inferred triples, or (if `include_base`) the inferred triples plus the original data.

    Raises:
        NotImplementedError: If `rules` is a Graph (not yet supported).
        ValueError: If `rules` is a Path without a `.srl` suffix.
    """
    data_graph = load_graph(data)

    if not isinstance(rules, (Path, str)):
        raise NotImplementedError(
            "Only SHACL Rules in files ending .srl or as a string containing the Shape Rules Language (SRL) syntax is "
            "currently supported. The RDF format will be supported soon."
        )

    if isinstance(rules, Path):
        if rules.suffix == ".srl":
            rules = rules.read_text()
        else:
            raise ValueError(
                f"You have specified an unknown file type for the rules. It must end with .srl. You supplied a file with: {rules.suffix}"
            )

    if "DELETE" in rules:
        if isinstance(rules, Path):
            rules = rules.read_text()

        return kurra.sparql.query(data_graph, rules)

    interim_result = RuleEngine(SRLParser().parse(rules)).evaluate(
        data_graph, inplace=False
    )

    if include_base:
        return interim_result
    else:
        return interim_result - data_graph
