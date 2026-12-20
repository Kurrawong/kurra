import pytest
import typer
from rich.text import Text
from typer.testing import CliRunner

from kurra.cli import app
from kurra.cli.commands import sparql
from kurra.cli.inputs import validate_source, validate_url

runner = CliRunner()


@pytest.mark.parametrize(
    "args",
    [
        ["file", "reformat", "{missing}"],
        ["file", "merge", "{missing}"],
        ["file", "hierarchy", "{missing}"],
        ["file", "quads", "{missing}", "urn:graph"],
        ["file", "sparql", "{missing}", "--q", "ASK {}"],
        ["labels", "find", "{missing}"],
        ["labels", "get", "{missing}"],
        ["labels", "duplicates", "{missing}"],
        ["labels", "context", "{missing}"],
        ["shacl", "validate", "{missing}", "-s", "86"],
        ["shacl", "infer", "{missing}", "{missing}"],
        ["sparql", "query", "{missing}", "ASK {}"],
        ["db", "gsp", "put", "{missing}", "https://example.com/ds"],
        ["db", "gsp", "post", "{missing}", "https://example.com/ds"],
        ["db", "gsp", "upload", "{missing}", "https://example.com/ds"],
    ],
)
def test_missing_input_paths_have_usage_errors(tmp_path, args):
    missing = str(tmp_path / "missing.rdf")
    result = runner.invoke(app, [arg.replace("{missing}", missing) for arg in args])

    assert result.exit_code == 2, result.output
    assert "does not exist" in result.output
    assert "Traceback" not in result.output


@pytest.mark.parametrize(
    "args",
    [
        ["db", "fuseki", "ping", "not-a-url"],
        ["db", "gsp", "exists", "not-a-url"],
        ["db", "sparql", "not-a-url", "ASK {}"],
        ["file", "hierarchy", "https:/invalid"],
    ],
)
def test_invalid_urls_have_usage_errors(args):
    result = runner.invoke(app, args)

    assert result.exit_code == 2, result.output
    assert "HTTP or HTTPS URL" in result.output
    assert "Traceback" not in result.output


def test_sources_accept_existing_paths(tmp_path):
    source = tmp_path / "input.rdf"
    source.touch()
    assert validate_source(str(source)) == str(source)
    assert validate_source(str(tmp_path)) == str(tmp_path)


@pytest.mark.parametrize("value", ["ftp://example.com", "https://", "https://host:bad"])
def test_invalid_url_syntax(value):
    with pytest.raises(typer.BadParameter, match="HTTP or HTTPS URL"):
        validate_url(value)


def test_remote_source_url_is_not_normalized_as_a_path(monkeypatch):
    url = "https://example.com/ds?graph=https://example.com/graph"
    received = []

    def query(source, *args, **kwargs):
        received.append(source)
        return ""

    monkeypatch.setattr(sparql, "query", query)
    result = runner.invoke(app, ["sparql", "query", url, "ASK {}"])

    assert result.exit_code == 0, result.output
    assert received == [url]


def test_shacl_shapes_path_is_validated(tmp_path):
    source = tmp_path / "input.rdf"
    source.touch()
    result = runner.invoke(
        app, ["shacl", "validate", str(source), "-s", str(tmp_path / "missing.rdf")]
    )
    assert result.exit_code == 2
    assert "does not exist" in result.output


@pytest.mark.parametrize("width", [60, 80, 120])
def test_directory_rejected_for_file_only_input(tmp_path, width):
    result = runner.invoke(
        app,
        ["file", "quads", str(tmp_path), "urn:graph"],
        env={"COLUMNS": str(width)},
        color=True,
    )
    assert result.exit_code == 2
    # Rich may wrap the reason across panel rows and colour it in CI.
    plain_output = Text.from_ansi(result.output).plain
    message = " ".join(line.strip(" │") for line in plain_output.splitlines())
    assert "is a directory" in message
