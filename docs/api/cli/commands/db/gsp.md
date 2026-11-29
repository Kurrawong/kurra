# Graph Store Protocol commands

## Input validation

`put`, `post`, and `upload` require an existing readable file or directory. All GSP commands require a syntactically valid
HTTP(S) endpoint URL. These checks run before contacting the endpoint; they do not verify server availability or
credentials. Invalid arguments and execution errors are reported without application tracebacks. See
[CLI input validation and errors](../../app.md).

::: kurra.cli.commands.db.gsp

