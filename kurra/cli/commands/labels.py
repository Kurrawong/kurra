"""CLI commands for managing RDF labels."""

import json
from pathlib import Path
from sys import stdout
from typing import Annotated, Literal

import typer
from rdflib import URIRef
from rich.table import Table
from rich.text import Text

from kurra.cli.console import console
from kurra.labels import (
    find_duplicate_labels,
    find_missing_labels,
    get_labels,
    jsonld_context,
)
from kurra.utils import load_graph

app = typer.Typer(help="Labelling commands")


@app.command(name="duplicates", help="Find nodes with distinct names or descriptions")
def find_duplicate_labels_command(
    file_or_dir: Annotated[
        Path,
        typer.Argument(exists=True, help="The RDF file or directory to scan"),
    ],
    names_or_descriptions: Annotated[
        Literal["names", "descriptions"],
        typer.Option(
            "--names-or-descriptions", "-n", help="The annotation type to check"
        ),
    ] = "names",
    additional_annotation_predicates: Annotated[
        list[str] | None,
        typer.Option(
            "--additional-annotation-predicates",
            "-a",
            help="An additional annotation predicate IRI; repeat for multiple IRIs",
        ),
    ] = None,
) -> None:
    """Print nodes with multiple distinct annotation literals as a table.

    Args:
        file_or_dir: The RDF file or directory to scan.
        names_or_descriptions: Check names (default) or descriptions.
        additional_annotation_predicates: Additional predicate IRIs, supplied by
            repeating the option.
    """
    duplicates = find_duplicate_labels(
        file_or_dir,
        names_or_descriptions,
        [URIRef(iri) for iri in additional_annotation_predicates or []],
    )
    if not duplicates:
        console.print(f"No nodes with duplicate {names_or_descriptions}")
        return

    table = Table(show_header=True, header_style="b")
    table.add_column("Node")
    table.add_column(names_or_descriptions.capitalize())
    for node, values in sorted(duplicates.items(), key=lambda item: str(item[0])):
        table.add_row(
            Text(node.n3()),
            Text("\n".join(sorted(value.n3() for value in values))),
        )
    console.print(table)


@app.command(name="find", help="Find IRIs missing labels")
def find_command(
    file_or_dir: str = typer.Argument(
        ..., help="The RDF file to find IRIs missing labels within"
    ),
    local_context: str = typer.Option(
        None,
        "--local-context",
        "-l",
        help="An RDF file or directory of RDF files containing labels",
    ),
) -> None:
    """Print every IRI in an RDF file or directory that is missing an `rdfs:label`.

    Args:
        file_or_dir: The RDF file or directory of RDF files to scan for IRIs missing labels.
        local_context: An RDF file or directory of files containing labels to check against, in addition to `f` itself.
    """
    if Path(file_or_dir).is_file() or Path(file_or_dir).is_dir():
        if local_context is not None:
            if Path(local_context).is_file() or Path(local_context).is_dir():
                for iri in find_missing_labels(Path(file_or_dir), Path(local_context)):
                    console.print(iri)
            else:
                console.print(
                    "[red]If a value for local context is given, it must be an existing file or directory[/red]"
                )
        else:
            for iri in find_missing_labels(Path(file_or_dir)):
                console.print(iri)
    else:
        console.print(
            "[red]The value for f must be an existing file or directory[/red]"
        )


@app.command(
    name="get",
    help="Gets labels for IRIs missing them from a given context or the KurrawongAI Semantic Background",
)
def get_command(
    file_or_dir: str = typer.Argument(
        ..., help="The RDF file with IRIs missing labels to get them for"
    ),
    local_context: str = typer.Option(
        None,
        "--local-context",
        "-l",
        help="An RDF file or directory of RDF files containing labels",
    ),
    additional_context: str = typer.Option(
        "https://fuseki.dev.kurrawong.ai/semback/sparql",
        "--additional-context",
        "-c",
        help="An additional source of labels",
    ),
    return_type: str = typer.Option(
        "graph",
        "--return-type",
        "-r",
        help="Return RDF in the longturtle format or a printed table of IRIs and labels. Either 'graph' or 'table'",
    ),
) -> None:
    """Fetch and print labels for IRIs that are missing them from a given context (`local_context`) or additional context (`additional_context`), by default the KurrawongAI Semantic Background.

    Args:
        file_or_dir: The RDF file or directory of RDF files to scan for IRIs missing labels.
        local_context: An RDF file or directory of files containing labels to check against, in addition to `f` itself.
        additional_context: A further RDF source (file, directory, or SPARQL endpoint) to fetch missing labels from.
        return_type: `graph` to output longturtle RDF, `table` for a printed table of IRIs and labels.
    """
    iris = []
    if Path(file_or_dir).is_file() or Path(file_or_dir).is_dir():
        if local_context is not None:
            if Path(local_context).is_file() or Path(local_context).is_dir():
                iris = find_missing_labels(Path(file_or_dir), Path(local_context))
            else:
                console.print(
                    "[red]If a value for local context is given, it must be an existing file or directory[/red]"
                )
        else:
            iris = find_missing_labels(Path(file_or_dir))
    else:
        console.print(
            "[red]The value for f must be an existing file or directory[/red]"
        )

    if iris:
        if Path(additional_context).is_file() or Path(additional_context).is_dir():
            rdf = get_labels(iris, Path(additional_context, return_type))
        else:
            rdf = get_labels(iris, additional_context, return_type)

        if return_type == "graph":
            console.print(rdf.serialize(format="longturtle"))
        else:
            t = Table(show_header=True, header_style="b")
            t.add_column("IRI", no_wrap=True)
            t.add_column("Label", no_wrap=True)
            for iri, label in rdf.items():
                t.add_row(iri, label)
            console.print(t)
    else:
        console.print("No IRIs missing labels")


@app.command(
    "context", help="Generate a JSON-LD context based on the labels in a given RDF file"
)
def context_command(
    rdf: Annotated[
        Path, typer.Argument(help="The RDF file to generate a JSON-LD context from")
    ],
    local_context: Annotated[
        Path | None,
        typer.Option(
            "--local-context",
            "-l",
            help="An RDF file or directory of RDF files containing labels",
        ),
    ] = None,
) -> None:
    """Generate a JSON-LD context from the labels in a given RDF file.

    Args:
        rdf: The RDF file to generate a JSON-LD context from.
        local_context: An RDF file or directory of files containing labels to source from, in addition to `rdf` itself.
    """
    if local_context is not None:
        ctx = jsonld_context(load_graph(rdf), load_graph(local_context))
    else:
        ctx = jsonld_context(load_graph(rdf))
    json.dump(ctx, stdout, indent=4)
