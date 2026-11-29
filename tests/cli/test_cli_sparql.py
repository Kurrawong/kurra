import json
import re
from pathlib import Path
from textwrap import dedent

from typer.testing import CliRunner

from kurra.cli import app
from kurra.db.gsp import get, upload


def strip_ansi_and_non_ascii(text: str) -> str:
    # Remove ANSI escape sequences
    ansi_escape = re.compile(r"\x1B(?:[@-Z\\-_]|\[[0-?]*[ -/]*[@-~])")
    text = ansi_escape.sub("", text)
    # Remove remaining non-ASCII characters
    return text.encode("ascii", errors="ignore").decode("ascii")


runner = CliRunner()

LANG_TEST_VOC = Path(__file__).parent.parent.resolve() / "sparql" / "language-test.ttl"
TESTING_GRAPH = "https://example.com/testing-graph"


def test_query_db(fuseki_container, http_client):
    sparql_endpoint = f"http://localhost:{fuseki_container.get_exposed_port(3030)}/ds"
    TESTING_GRAPH = "https://example.com/testing-graph"

    upload(
        sparql_endpoint, LANG_TEST_VOC, TESTING_GRAPH, False, http_client=http_client
    )

    q = dedent("""
        PREFIX skos: <http://www.w3.org/2004/02/skos/core#> 
        SELECT * 
        WHERE { 
            GRAPH ?g {
                ?c a skos:Concept .
            } 
        }""").replace("\n", "")

    result = runner.invoke(
        app,
        [
            "sparql",
            sparql_endpoint,
            q,
        ],
    )
    assert result.exit_code == 0


def test_query_file_basic():
    # TODO: work out why this test fails but the direct call works
    # direct call:
    # kurra sparql /Users/nick/work/kurrawong/kurra/tests/test_sparql/language-test.ttl "PREFIX skos: <http://www.w3.org/2004/02/skos/core#> SELECT * WHERE {     ?c a skos:Concept .}"
    q = dedent("""
        PREFIX skos: <http://www.w3.org/2004/02/skos/core#> 
        SELECT * 
        WHERE { 
            ?c a skos:Concept .
        }""").replace("\n", "")

    result = runner.invoke(
        app,
        ["sparql", str(LANG_TEST_VOC), q],
    )
    assert (
        "https://example.com/demo-vocabs/language-test/lang-and-no-lang"
        in result.output
    )


def test_select(fuseki_container, http_client):
    sparql_endpoint = f"http://localhost:{fuseki_container.get_exposed_port(3030)}/ds"

    upload(
        sparql_endpoint, LANG_TEST_VOC, TESTING_GRAPH, False, http_client=http_client
    )

    result = runner.invoke(
        app,
        [
            "sparql",
            sparql_endpoint,
            "SELECT * WHERE { <https://example.com/demo-vocabs/language-test> ?p ?o }",
        ],
    )
    assert "https://example.com/demo-vocabs/lan" in result.output


def test_describe(fuseki_container, http_client):
    sparql_endpoint = f"http://localhost:{fuseki_container.get_exposed_port(3030)}/ds"

    upload(
        sparql_endpoint, LANG_TEST_VOC, TESTING_GRAPH, False, http_client=http_client
    )

    result = runner.invoke(
        app,
        [
            "sparql",
            sparql_endpoint,
            "DESCRIBE <https://example.com/demo-vocabs/language-test>",
        ],
    )
    assert "Made in Nov 2024 just for testing" in result.output


def test_fuseki_sparql_drop():
    result = runner.invoke(
        app,
        [
            "db",
            "sparql",
            "DROP ALL",
            "http://localhost:3030",
            "-u",
            "admin",
            "-p",
            "admin",
        ],
    )
    # These reversed positional arguments must produce a concise parser error.
    assert result.exit_code == 1
    assert "Failed to parse as SPARQL query/update" in result.output
    assert "Traceback" not in result.output


def test_query_file():
    LANG_TEST_VOC_PATH_STR = str(
        Path(__file__).parent.parent / "sparql/language-test.ttl"
    )

    result = runner.invoke(
        app,
        [
            "sparql",
            LANG_TEST_VOC_PATH_STR,
            str(Path(__file__).parent.parent / "sparql/q.sparql"),
        ],
    )

    assert "count" in result.output

    q = """
        PREFIX skos: <http://www.w3.org/2004/02/skos/core#>

        SELECT (COUNT(?c) AS ?count)
        WHERE {
            ?c a skos:Concept ;
        }
        """

    result = runner.invoke(
        app,
        [
            "sparql",
            LANG_TEST_VOC_PATH_STR,
            q,
        ],
    )

    assert "count" in result.output

    # checks to ensure a 'long file name' which is really just a textual SPARQL query is handled but fails to parse as it's not a real query
    q = "Sed ut perspiciatis unde omnis iste natus error sit voluptatem accusantium doloremque laudantium, totam rem aperiam, eaque ipsa quae ab illo inventore veritatis et quasi architecto beatae vitae dicta sunt explicabo. Nemo enim ipsam voluptatem quia voluptas sit aspernatur aut odit aut fugit, sed quia consequuntur magni dolores eos qui ratione voluptatem sequi nesciunt. Neque porro quisquam est, qui dolorem ipsum quia dolor sit amet, consectetur, adipisci velit, sed quia non numquam eius modi tempora incidunt ut labore et dolore magnam aliquam quaerat voluptatem. Ut enim ad minima veniam, quis nostrum exercitationem ullam corporis suscipit laboriosam, nisi ut aliquid ex ea commodi consequatur? Quis autem vel eum iure reprehenderit qui in ea voluptate velit esse quam nihil molestiae consequatur, vel illum qui dolorem eum fugiat quo voluptas nulla pariatur? At vero eos et accusamus et iusto odio dignissimos ducimus qui blanditiis praesentium voluptatum deleniti atque corrupti quos dolores."

    result = runner.invoke(
        app,
        [
            "sparql",
            LANG_TEST_VOC_PATH_STR,
            q,
        ],
    )

    assert result.exit_code == 1
    assert "Failed to parse as SPARQL query/update" in result.output
    assert "Traceback" not in result.output


def test_issue_37():
    u = """
        PREFIX ex: <http://example.com/>
        
        DELETE {
            ?x ex:description ?d
        }
        INSERT {
            ?x ex:description ?d
        }
        WHERE {
            ?x ex:description ?d
        }
        """
    result = runner.invoke(
        app,
        [
            "sparql",
            str(Path(__file__).parent / "issue-37.ttl"),
            u,
        ],
    )
    assert len(result.output.split("\n")) == 7  # same length as original issue-37.ttl


def test_return_csv():
    LANG_TEST_VOC_PATH_STR = str(
        Path(__file__).parent.parent / "sparql/language-test.ttl"
    )

    result = runner.invoke(
        app,
        [
            "sparql",
            LANG_TEST_VOC_PATH_STR,
            str(Path(__file__).parent.parent / "sparql/q2.sparql"),
            "-f",
            "csv",
        ],
    )

    assert (
        strip_ansi_and_non_ascii(result.output.strip())
        == """c
https://example.com/demo-vocabs/language-test/altlabels
https://example.com/demo-vocabs/language-test/en-id-labels
https://example.com/demo-vocabs/language-test/en-only
https://example.com/demo-vocabs/language-test/en-variant
https://example.com/demo-vocabs/language-test/lang-and-no-lang
https://example.com/demo-vocabs/language-test/no-lang
https://example.com/demo-vocabs/language-test/three-lang"""
    )


def test_return_json_serializes_rdf_literal_values(tmp_path):
    source = tmp_path / "literal-values.ttl"
    source.write_text(
        """
        @prefix ex: <http://example.com/> .
        @prefix xsd: <http://www.w3.org/2001/XMLSchema#> .

        ex:subject
            ex:boolean true ;
            ex:date "2024-11-21"^^xsd:date ;
            ex:dateTime "2024-11-21T14:30:20"^^xsd:dateTime ;
            ex:decimal "12.30"^^xsd:decimal ;
            ex:duration "P1Y2M"^^xsd:duration ;
            ex:integer 42 ;
            ex:time "14:30:20"^^xsd:time ;
        .
        """,
        encoding="utf-8",
    )
    query = """
        PREFIX ex: <http://example.com/>
        SELECT ?boolean ?date ?dateTime ?decimal ?duration ?integer ?time
        WHERE {
            ex:subject
                ex:boolean ?boolean ;
                ex:date ?date ;
                ex:dateTime ?dateTime ;
                ex:decimal ?decimal ;
                ex:duration ?duration ;
                ex:integer ?integer ;
                ex:time ?time .
        }
    """

    result = runner.invoke(app, ["sparql", str(source), query, "-f", "json"])

    assert result.exit_code == 0
    binding = json.loads(result.output)["results"]["bindings"][0]
    assert binding == {
        "boolean": True,
        "date": "2024-11-21",
        "dateTime": "2024-11-21T14:30:20",
        "decimal": 12.3,
        "duration": "P1Y2M",
        "integer": 42,
        "time": "14:30:20",
    }


def test_return_json_serializes_language_test_date():
    result = runner.invoke(
        app,
        [
            "sparql",
            str(LANG_TEST_VOC),
            "SELECT * WHERE {?s <https://schema.org/dateCreated> ?o}",
            "-f",
            "json",
        ],
    )

    assert result.exit_code == 0
    binding = json.loads(result.output)["results"]["bindings"][0]
    assert binding["o"] == "2024-11-21"


def test_drop(fuseki_container, http_client):
    SPARQL_ENDPOINT = f"http://localhost:{fuseki_container.get_exposed_port(3030)}/ds"
    TESTING_GRAPH = "https://example.com/testing-graph"
    TESTING_GRAPH2 = "https://example.com/testing-graph2"

    upload(
        SPARQL_ENDPOINT, LANG_TEST_VOC, TESTING_GRAPH, False, http_client=http_client
    )
    upload(
        SPARQL_ENDPOINT, LANG_TEST_VOC, TESTING_GRAPH2, False, http_client=http_client
    )

    result = runner.invoke(
        app,
        [
            "sparql",
            SPARQL_ENDPOINT,
            "DROP ALL",
        ],
    )
    assert result.exit_code == 0
    assert get(SPARQL_ENDPOINT, TESTING_GRAPH, http_client=http_client)[0] == 404
    assert get(SPARQL_ENDPOINT, TESTING_GRAPH, http_client=http_client)[0] == 404
    assert result.output.strip() == "Operation completed successfully"
