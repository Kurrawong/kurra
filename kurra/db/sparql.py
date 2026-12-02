"""SPARQL functions for remote SPARQL endpoints (not local files)."""

from contextlib import nullcontext
from pathlib import Path
from typing import TYPE_CHECKING, overload
from typing import Literal as LiteralType

import httpx2
from rdflib import Graph

from kurra import __version__
from kurra.utils import (
    add_namespaces_to_query_or_data,
    convert_sparql_json_to_python,
    is_construct_or_describe_query,
    is_select_or_ask_query,
    is_update_query,
    make_httpx_client,
    make_sparql_dataframe,
    make_system_specific_sparql_endpoint,
    sparql_statement_return_type,
    statement_type_for_query,
)

if TYPE_CHECKING:
    from pandas import DataFrame

USER_AGENT_STRING = (
    f"kurra/{__version__} (https://pypi.org/project/kurra/; info@kurrawong.ai)"
)


@overload
def query(
    sparql_endpoint: str,
    q: str | Path,
    namespaces: dict[str, str] | None = None,
    http_client: httpx2.Client | None = None,
    return_format: LiteralType["original"] = "original",
    return_bindings_only: bool = False,
    user_agent: str = USER_AGENT_STRING,
) -> str: ...
@overload
def query(
    sparql_endpoint: str,
    q: str | Path,
    namespaces: dict[str, str] | None,
    http_client: httpx2.Client | None,
    return_format: LiteralType["python"],
    return_bindings_only: bool = False,
    user_agent: str = USER_AGENT_STRING,
) -> Graph: ...
@overload
def query(
    sparql_endpoint: str,
    q: str | Path,
    namespaces: dict[str, str] | None,
    http_client: httpx2.Client | None,
    return_format: LiteralType["dataframe"],
    return_bindings_only: bool = False,
    user_agent: str = USER_AGENT_STRING,
) -> "DataFrame": ...
def query(
    sparql_endpoint: str,
    q: str | Path,
    namespaces: dict[str, str] | None = None,
    http_client: httpx2.Client | None = None,
    return_format: LiteralType["original", "python", "dataframe"] = "original",
    return_bindings_only: bool = False,
    user_agent: str = USER_AGENT_STRING,
) -> "str | Graph | dict | DataFrame":
    """Run a SPARQL query or update against a remote SPARQL endpoint.

    Args:
        sparql_endpoint: The SPARQL endpoint URL to query.
        q: The SPARQL query or update, as a string or a path to a file containing one.
        namespaces: Namespace prefixes to add to `q` before running it.
        http_client: An optional HTTPX client to contain credentials if needed. A new one is created if not given.
        return_format: `"original"` for the endpoint's raw response, `"python"` for parsed Python objects, or `"dataframe"` for a pandas DataFrame (SELECT/ASK only).
        return_bindings_only: If True, return just the result bindings rather than the full SPARQL results structure.
        user_agent: The User-Agent header to send.

    Returns:
        The query result, in the requested `return_format`. CONSTRUCT/DESCRIBE queries always return the endpoint's raw text.

    Raises:
        ValueError: If `sparql_endpoint` or `q` is not given, `return_format` is invalid, `return_format` is `"dataframe"` for a non-SELECT/ASK query, or pandas is not installed for `"dataframe"`.
        RuntimeError: If the endpoint responds with an error status.
    """
    if sparql_endpoint is None:
        raise ValueError("You must supply a sparql_endpoint")

    if q is None:
        raise ValueError("You must supply a query")

    if isinstance(q, Path):
        q = q.read_text()
    elif isinstance(q, str) and len(q) < 260 and Path(q).is_file():
        q = Path(q).read_text()

    if return_format not in ["original", "python", "dataframe"]:
        raise ValueError(
            f"return_format {return_format} must be either 'original', 'python' or 'dataframe'"
        )

    if namespaces is not None:
        q = add_namespaces_to_query_or_data(q, namespaces)

    # Import here because kurra.sparql delegates remote requests to this module.
    from kurra.sparql import validate

    validate(q)

    headers = {}
    headers["Content-Type"] = "application/sparql-update"

    statement = statement_type_for_query(q)

    if return_format == "dataframe":
        if not is_select_or_ask_query(q, statement):
            raise ValueError(
                'Only SELECT and ASK queries can have return_format set to "dataframe"'
            )

        try:
            import pandas

            pandas.DataFrame
        except ImportError:
            raise ValueError(
                'You selected the output format "dataframe" but the pandas Python package is not installed.'
            )

    if is_update_query(q, statement):
        headers["Content-Type"] = "application/sparql-update"
    else:
        headers = {"Content-Type": "application/sparql-query"}

    headers["Accept"] = sparql_statement_return_type(q, statement)
    headers["User-Agent"] = user_agent

    ssse = make_system_specific_sparql_endpoint(sparql_endpoint, q, statement)

    # Close clients created here on every return/error path; caller-owned clients
    # remain open so credentials and pooled connections can be reused.
    manager = (
        nullcontext(http_client) if http_client is not None else make_httpx_client()
    )
    with manager as client:
        r = client.post(
            ssse,
            headers=headers,
            content=str(q),
            follow_redirects=True,
        )

        status_code = r.status_code

        # in case the endpoint doesn't allow POST
        if 400 <= status_code < 600:
            r = client.get(
                sparql_endpoint,
                headers=headers,
                params={"query": str(q)},
                follow_redirects=True,
            )

            status_code = r.status_code

        if status_code not in (200, 201, 204):
            raise RuntimeError(f"ERROR {status_code}: {r.text}")

        if status_code == 204:
            return ""

        if is_construct_or_describe_query(q, statement):
            return r.text

        if return_format == "python":
            return convert_sparql_json_to_python(r, return_bindings_only)

        elif return_format == "dataframe":
            return make_sparql_dataframe(r.json())

        # original format - JSON
        return r.text
