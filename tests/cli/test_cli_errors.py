import pytest
import typer
from typer.testing import CliRunner

from kurra.cli import app
from kurra.cli.commands import labels, shacl

runner = CliRunner()


@pytest.mark.parametrize(
    ("error", "exit_code"), [(typer.Exit(7), 7), (typer.Abort(), 1)]
)
def test_typer_control_flow_is_preserved(tmp_path, monkeypatch, error, exit_code):
    source = tmp_path / "data.nt"
    source.touch()

    def stop(*args, **kwargs):
        raise error

    monkeypatch.setattr(shacl, "validate", stop)
    result = runner.invoke(app, ["shacl", "validate", str(source), "-s", "86"])
    assert result.exit_code == exit_code, result.output
    assert "Unable to complete the command" not in result.output
    if isinstance(error, typer.Abort):
        assert "Aborted" in result.output


def test_validate_rejects_unknown_path_before_validation(tmp_path, monkeypatch):
    source = tmp_path / "data.nt"
    source.write_text("")

    def unexpected_validation(*args, **kwargs):
        pytest.fail("Validation must not run for a missing input path")

    monkeypatch.setattr(shacl, "validate", unexpected_validation)
    result = runner.invoke(
        app, ["shacl", "validate", "reformat", str(source), "-s", "86"]
    )

    assert result.exit_code == 2
    assert "reformat" in result.output
    assert "does not exist" in result.output
    assert "Traceback" not in result.output


@pytest.mark.parametrize("command", ["shacl", "labels"])
def test_command_failures_are_concise(tmp_path, monkeypatch, command):
    source = tmp_path / "data.nt"
    source.write_text("")

    def fail(*args, **kwargs):
        raise RuntimeError("Cannot read RDF input\nInternal diagnostic details")

    if command == "shacl":
        monkeypatch.setattr(shacl, "validate", fail)
        args = ["shacl", "validate", str(source), "-s", "86"]
    else:
        monkeypatch.setattr(labels, "find_duplicate_labels", fail)
        args = ["labels", "duplicates", str(source)]

    result = runner.invoke(app, args, catch_exceptions=False)

    assert result.exit_code == 1
    assert "Cannot read RDF input" in result.output
    assert "Internal diagnostic details" not in result.output
    assert "Traceback" not in result.output
    assert "RuntimeError" not in result.output
