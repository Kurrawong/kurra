# SHACL commands

## Validate RDF sources

`kurra shacl validate` accepts one or more existing readable files or directories. Each input path is checked before
validation. The required `--shacl` (`-s`) option accepts a local shapes file or directory, an HTTP(S) URL, or a registered
validator ID:

```shell
kurra shacl validate data.ttl -s shapes.ttl
kurra shacl validate data.rdf extra.jsonld -s https://example.com/shapes.ttl
kurra shacl validate data/ -s 86
```

Missing paths and malformed URLs produce usage errors without application tracebacks. See
[input validation and error handling](../app.md) for the shared CLI behavior and exit statuses.

## Infer triples from RDF

`kurra shacl infer` accepts any RDF file format that `kurra.shacl.infer()` can parse, including RDF/XML, N-Triples,
JSON-LD, and Turtle. The data filename does not have to end in `.ttl`. Both the data file and rules file must exist
and be readable; directories are rejected. Rules must still use a `.srl` file.

```shell
kurra shacl infer data.rdf rules.srl
kurra shacl infer data.nt rules.srl
kurra shacl infer data.jsonld rules.srl --include-base true
```

By default, only inferred triples are printed. `--include-base true` also includes the input triples. Output is
serialized as Long Turtle regardless of the input format.

## Command reference

::: kurra.cli.commands.shacl

