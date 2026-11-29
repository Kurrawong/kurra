# CLI application

## Input paths and URLs

Required file and directory arguments are validated before the command processes RDF, runs a query, or contacts a service.
Local inputs must exist and be readable. Commands expecting a single file reject directories; commands accepting a file
or directory allow either. For commands accepting multiple inputs, each supplied path is checked.

For example, these commands accept a local RDF source:

```shell
kurra file reformat vocabulary.ttl
kurra labels duplicates vocabularies/
kurra shacl validate data.rdf extra.jsonld -s shapes.ttl
```

Commands that accept remote sources or service endpoints require HTTP or HTTPS URLs with a hostname and a valid port,
if supplied. URL validation checks syntax only; it does not check whether the server is reachable or requires credentials.
URLs remain strings, preserving their scheme, path, and query parameters.

```shell
kurra file hierarchy https://example.com/vocabulary.ttl
kurra sparql query https://example.com/sparql 'ASK { ?s ?p ?o }'
kurra db fuseki ping http://localhost:3030
```

SHACL's required `--shacl` option also accepts an existing readable file or directory, an HTTP(S) URL, or a numeric
registered validator ID. Inline SPARQL text remains valid wherever a command accepts a query string or query-file path;
it is not treated as a mandatory filesystem path.

These checks apply to required input arguments. Optional contexts retain their command-specific handling, and output
paths are not required to exist before the command runs. See each command's `--help` for its supported input types.

## Errors and exit status

Invalid arguments produce a concise error panel and exit with status `2`. For example:

```shell
kurra shacl validate reformat tests/shacl/advanced-data.ttl -s 86
```

If no path named `reformat` exists, the error is:

```text
Invalid value for 'file_or_dir': Path 'reformat' does not exist.
```

The command stops before validation begins. Unknown words in an input position are checked as paths, rather than treated
as additional subcommands.

Failures during command execution produce an error panel with a concise message and exit with status `1`. Application
tracebacks, stack frames, and local variables are not printed. For otherwise unhandled exceptions, only the first line
of the exception message is shown. A valid path or URL can still fail later because of invalid RDF, unavailable services,
authentication errors, or other processing errors.

Use `kurra --help` or `kurra <command> --help` to inspect the expected arguments and options.

## Application reference

::: kurra.cli.app

