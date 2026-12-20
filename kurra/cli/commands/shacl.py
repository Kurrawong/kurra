"""CLI commands for SHACL validation and inference."""

from pathlib import Path
from typing import Annotated, Literal

import typer
from rich.table import Table

import kurra.shacl
from kurra.cli.console import console
from kurra.cli.inputs import InputFile, InputPaths, validate_source
from kurra.cli.utils import (
    format_shacl_graph_as_rich_table,
    format_shacl_summary_as_rich_table,
)
from kurra.shacl import list_local_validators, sync_validators, validate

app = typer.Typer(help="SHACL commands")


def _parse_shacl(value: str | Path | int) -> Path | str | int:
    """Convert a CLI SHACL value to the type expected by `validate`."""
    if isinstance(value, (Path, int)):
        return value
    if value.isdigit():
        return int(value)

    path = Path(value)
    validate_source(value)
    return path if path.exists() else value


@app.command(
    name="validate",
    help="Validate a given file or directory of RDF files using a given SHACL file or directory of files",
)
def validate_command(
    file_or_dir: InputPaths,
    shacl: Annotated[
        str,
        typer.Option(
            "--shacl",
            "-s",
            callback=_parse_shacl,
            help="The file, directory of files, IRI of or the kurra ID for the SHACL graph to validate with",
        ),
    ],
    hide_warnings: Annotated[
        bool,
        typer.Option(
            "--hide-warnings", "-hw", help="Hides Shapes results of Warning and Info"
        ),
    ] = False,
    advanced: Annotated[
        bool,
        typer.Option(
            "--advanced",
            "-a",
            help="Enable pySHACL Advanced Features (SHACL Rules, SPARQL-based constraints/targets/functions)",
        ),
    ] = False,
    return_type: Annotated[
        Literal["basic", "summary", "provenance"],
        typer.Option(
            "--return",
            "-r",
            help="What to return: the full validation results, a summary table/graph, or a PROV-O provenance graph",
        ),
    ] = "basic",
    output_format: Annotated[
        Literal["table", "rdf"],
        typer.Option(
            "--format",
            "-f",
            help="Output format: a Rich table or Long Turtle RDF. Has no effect if --return-type is provenance, which is always output as Turtle",
        ),
    ] = "table",
    use_rudof: Annotated[
        bool,
        typer.Option(
            "-x",
            help="If present, Rudof (https://rudof-project.github.io) is used for SHACL validation instead of pySHACL.",
        ),
    ] = False,
) -> None:
    """Validate an RDF file, or directory of files against a SHACL file, directory, or registered validator.

    Args:
        file_or_dir: The file, files, or directory of RDF files to be validated.
        shacl: The file, directory of files, IRI of, or kurra ID for the SHACL graph to validate with.
        hide_warnings: If True, hide SHACL results of severity Warning and Info.
        advanced: If True, enable SHACL Advanced Features (SHACL Rules, SPARQL-based constraints/targets/functions).
        return_type: `basic` (default) for full results, `summary` for a compact report,
            or `provenance` for a PROV-O provenance graph.
        output_format: `table` (default) to print a Rich table, or `rdf` for longturtle.
            Provenance is always output as longturtle.
        use_rudof: If True, use Rudof if installed; otherwise warn and use pySHACL.
    """
    valid, g, txt, *extra_graph = validate(
        file_or_dir,
        shacl,
        hide_warnings=hide_warnings,
        advanced=advanced,
        return_type=return_type,
        use_rudof=use_rudof,
    )
    extra_graph = extra_graph[0] if extra_graph else None

    if return_type == "provenance":
        console.print(extra_graph.serialize(format="longturtle"))
        return

    output_graph = extra_graph if return_type == "summary" else g
    if output_format == "rdf":
        console.print(output_graph.serialize(format="longturtle"))
    else:
        if valid:
            console.print("The data is valid")
        else:
            console.print("The data is NOT valid")
            console.print("The errors are:")

            if return_type == "summary":
                console.print(format_shacl_summary_as_rich_table(extra_graph))
            else:
                console.print(format_shacl_graph_as_rich_table(g))


@app.command(
    name="listv",
    help="Lists all known SHACL validators",
)
def listv_command():
    """Print a table of all known SHACL validators with ID, Name, IRI, and nested validator dependency rows."""
    validators = list_local_validators()
    if not validators:
        console.print("No local validators found")
        return

    t = Table()
    t.add_column("ID")
    t.add_column("Name")
    t.add_column("IRI")
    t.add_column("Version IRI")
    t.add_column("Modified")

    def add_rows_with_deps(
        iri: str,
        prefix: str = "",
        connector: str = "",
        ancestors: frozenset[str] = frozenset(),
    ):
        t.add_row(
            validators[iri]["id"],
            f"{prefix}{connector}{validators[iri]['name']}",
            iri,
            validators[iri]["version"],
            validators[iri]["modified"],
        )
        if iri in ancestors:
            return

        children = [
            child for child in validators[iri]["imports"] if child in validators
        ]  # skips non-validator imports, but could skip unregistered validators or validators skipped by incomplete syncs
        for i, child in enumerate(children):
            last = i == len(children) - 1
            add_rows_with_deps(
                child,
                prefix
                + ("    " if connector == "└── " else "│   " if connector else ""),
                "└── " if last else "├── ",
                ancestors | {iri},
            )

    for iri in validators:
        add_rows_with_deps(iri)

    console.print(t)


@app.command(
    name="syncv",
    help="Add and refresh validators, comparing version IRIs before modification dates; pinned copies are retained",
)
def syncv_command(
    force: Annotated[
        bool,
        typer.Option(
            "--force",
            help="Refresh date-only validators even with missing or unchanged dates; never override version identity or pinned copies",
        ),
    ] = False,
):
    """Explicitly refresh cached validators, reporting each outcome and reason.

    Args:
        force: Refresh date-only entries regardless of modification dates.
    """
    sync_validators(force=force)


@app.command(
    name="pullv",
    help="Explicitly pull one validator IRI; versioned references create immutable pinned copies",
)
def pullv_command(
    iri: Annotated[
        str, typer.Argument(help="Unversioned or versioned HTTP(S) validator IRI")
    ],
):
    """Fetch one validator, verifying any requested version before caching it.

    Args:
        iri: The validator IRI. Quote fragment IRIs in the shell.
    """
    graph = kurra.shacl.pull_validator(iri)
    console.print(f"Validator available: {graph.identifier} ({len(graph)} triples)")


@app.command(
    name="infer",
    help="Infer new triples from given data using SHACL Rules (SRL syntax only)",
)
def infer_command(
    data: InputFile,
    rules: InputFile,
    include_base: str = typer.Option(
        "false",
        "--include-base",
        "-ib",
        help="whether to include the data triples in output",
    ),
):
    """Infer new triples from RDF data using a SHACL Rules (SRL) file.

    Args:
        data: The path to an RDF file in any format supported by infer().
        rules: The path to a SHACL Rules (`.srl`) file containing the rules to apply.
        include_base: Whether to include the original data triples in the output, as the string `"true"` or `"false"`.
    """
    data = Path(data)
    rules = Path(rules)

    if rules.suffix != ".srl":
        raise typer.BadParameter("Expected a .srl rules file", param_hint="rules")

    results_graph = kurra.shacl.infer(
        data, rules, include_base=True if include_base == "true" else False
    )
    console.print(results_graph.serialize(format="longturtle"))
