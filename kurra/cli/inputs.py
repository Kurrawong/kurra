"""Shared validation for required CLI input paths and HTTP URLs."""

from pathlib import Path
from typing import Annotated
from urllib.parse import urlsplit

import typer
from typer.models import TyperPath


def validate_url(value: str) -> str:
    """Check HTTP(S) URL syntax without contacting the remote service."""
    try:
        url = urlsplit(value)
        valid = (
            url.scheme in ("http", "https")
            and bool(url.hostname)
            and not any(character.isspace() for character in value)
        )
        url.port
    except ValueError:
        valid = False
    if not valid:
        raise typer.BadParameter("Expected an HTTP or HTTPS URL with a hostname")
    return value


def validate_source(value: str) -> str:
    """Accept a readable local file/directory or an HTTP(S) URL."""
    if "://" in value or value.startswith(("http:", "https:")):
        return validate_url(value)
    TyperPath(exists=True, readable=True).convert(value, None, None)
    return value


InputFile = Annotated[
    Path,
    typer.Argument(
        exists=True, readable=True, dir_okay=False, help="An existing readable file"
    ),
]
InputPath = Annotated[
    Path,
    typer.Argument(
        exists=True, readable=True, help="An existing readable file or directory"
    ),
]
InputPaths = Annotated[
    list[Path],
    typer.Argument(
        exists=True, readable=True, help="Existing readable files or directories"
    ),
]
InputFiles = Annotated[
    list[Path],
    typer.Argument(
        exists=True, readable=True, dir_okay=False, help="Existing readable files"
    ),
]
InputSource = Annotated[
    str,
    typer.Argument(
        callback=validate_source, help="A readable file/directory or HTTP(S) URL"
    ),
]
InputURL = Annotated[str, typer.Argument(callback=validate_url, help="An HTTP(S) URL")]
