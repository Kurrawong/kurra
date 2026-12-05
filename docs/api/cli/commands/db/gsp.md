# Graph Store Protocol commands

## Input validation

`put`, `post`, and `upload` require an existing readable file or directory. All GSP commands require a syntactically valid
HTTP(S) endpoint URL. These checks run before contacting the endpoint; they do not verify server availability or
credentials. Invalid arguments and execution errors are reported without application tracebacks. See
[CLI input validation and errors](../../app.md).

## Check whether a graph exists

```shell
kurra db gsp exists http://localhost:3030/ds --graph https://example.com/graph
```

Omit `--graph` (`-g`) to check the default graph. A graph can exist even if it contains no triples.

| Server response | Console output | Exit code |
| --- | --- | --- |
| Successful HEAD request | `True` | `0` |
| HTTP 404 (graph not found) | `False` | `1` |
| Other HTTP failures, redirects, or connection errors | Error message; no `False` | `1` |

Authentication failures such as HTTP 401/403 and server failures such as HTTP 500 are reported as errors, rather than
interpreted as missing graphs. Because both missing graphs and request failures have a nonzero exit status, consult the
output to distinguish them. HTTP 404 is interpreted as a missing graph, so ensure the dataset endpoint itself is correct.

## Command reference

::: kurra.cli.commands.db.gsp

