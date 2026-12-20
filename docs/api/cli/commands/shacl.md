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

## List, sync and pull validators

```shell
kurra shacl listv
kurra shacl syncv
kurra shacl pullv https://linked.data.gov.au/def/vocpub/validator
kurra shacl pullv https://linked.data.gov.au/def/vocpub/validator/5.9
kurra shacl validate vocabulary.ttl -s https://linked.data.gov.au/def/vocpub/validator/5.9
```

`listv` shows cached IDs, names, imports, versions and modification dates without contacting Semantic Background.
The Version column displays the fragment or final path component of the declared version IRI, for example `5.9`.
Validators without a version IRI have a blank Version cell. Numeric IDs remain stable as other validators are added
or refreshed. The Python listing retains the full version IRI.

`syncv` explicitly adds missing validators and refreshes unversioned cached entries. **Version IRIs take precedence over
dates**: a different published `owl:versionIRI` refreshes the graph, while an identical version retains it even if its
date changed. If neither the published nor cached validator has a version IRI, every explicit sync refreshes it,
regardless of whether dates are unchanged, older, missing, invalid or ambiguous. Disappearing version metadata retains
the cache.
Each added, refreshed, retained, pinned or failed outcome includes a reason. Failures produce a nonzero exit status;
successful updates are still saved, while failed entries retain their previous graphs.

`syncv` has no force option. It never overrides version identity or replaces a pinned copy. Normal validation never
refreshes existing entries: it only fetches the requested reference when missing.

`pullv IRI` explicitly fetches one validator. An unversioned pull fetches the currently published graph regardless of
date or matching version; it still refuses to discard cached version metadata if publication loses it. A versioned
pull creates a separate immutable pinned copy after verifying the graph's declared version. An already cached pinned
copy is returned without a download. It coexists with the unversioned entry and can be used offline.

Quote fragment version IRIs when using them in a shell:

```shell
kurra shacl pullv 'https://example.com/validator#1.0'
kurra shacl validate vocabulary.ttl -s 'https://example.com/validator#1.0'
```

The example endpoint must be registered in Semantic Background and publish that version. Fragment references resolve
through unversioned named graphs; path-based versions use catalogue metadata. A historical version that is no longer
published cannot be fetched for the first time. Kurra reports an error instead of substituting another version.
Pinning a validator does not automatically pin imported validators.

See the [Python API guide](../../shacl.md) for the full refresh rules, date handling and library examples.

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

