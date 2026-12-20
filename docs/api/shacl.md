# SHACL

## Manage cached validators

Kurra caches Semantic Background validators in `~/.kurra`. Use `sync_validators()` to explicitly add and refresh
validators. Ordinary validation uses the cached graph unchanged; if a requested validator is missing, only that
reference is fetched. `check_validator_known()` has the same fetch-only behaviour for missing references.

```python
from kurra.shacl import list_local_validators, pull_validator, sync_validators, validate

# Explicitly add missing validators and refresh eligible cached entries.
validators = sync_validators()

# Restrict sync to selected references; [] does no work on validator graphs.
sync_validators(validator_iris=["https://linked.data.gov.au/def/vocpub/validator"])

# Explicitly fetch the currently published graph, even if its date has not changed.
graph = pull_validator("https://linked.data.gov.au/def/vocpub/validator")

# Inspect stable local IDs, names, imports, version IRIs and modification dates.
validators = list_local_validators()
```

### Refresh precedence

| Published and cached metadata | Behaviour during explicit sync |
| --- | --- |
| Published `owl:versionIRI` differs from cached version, or cache has no version | Refresh the unversioned entry, regardless of dates |
| Published `owl:versionIRI` matches cached version | Retain the cached entry, even if the published date is newer |
| Neither entry has `owl:versionIRI`; published `schema:dateModified` is newer | Refresh the cached entry |
| Neither entry has `owl:versionIRI`; dates are equal or published date is older | Retain the cached entry |
| Previously cached version metadata disappears from publication | Retain and report the inconsistency |
| Dates are missing, invalid or ambiguous, with no version to decide | Retain and explain why |
| Entry is pinned to a version IRI | Retain permanently |

Version IRIs are compared as identifiers. Kurra does not attempt to order version strings. A changed published version
is authoritative even if its date is older. Date comparison supports `xsd:date`, `xsd:dateTime` and `xsd:dateTimeStamp`.
Dates represent midnight; timezone-free values are interpreted as UTC, and timestamps with offsets are compared in UTC.
An `xsd:dateTimeStamp` must include a timezone. Multiple distinct dates cannot be compared; multiple or invalid version
IRIs cause that validator's sync to fail rather than fall back to dates.

`sync_validators(force=True)` refreshes date-only entries when dates are unchanged, missing or invalid. It does not
override version identity, disappearing version metadata or pinned copies. An explicit `pull_validator()` of an
unversioned reference fetches the published graph regardless of date or matching version, but still refuses to discard
previously cached version metadata if publication loses it.

Sync prints added, refreshed, retained, pinned and failed outcomes with reasons, and returns the full local listing.
Successful changes are saved even if another validator fails; a failure raises `RuntimeError` after reporting outcomes.
Failed downloads or inconsistent metadata preserve the previous graph. Refresh replaces the graph completely, including
removal of constraints no longer published. Existing numeric IDs stay stable; entries removed from the remote catalogue
remain cached. Older caches remain readable without migration. Entries with no cached comparison metadata need a
published version IRI, an explicit pull, or a forced date-only sync to refresh.

### Pin a version

Pull an exact published version before using it for reproducible validation:

```python
from kurra.shacl import pull_validator, validate

version_iri = "https://linked.data.gov.au/def/vocpub/validator/5.9"
pull_validator(version_iri)
valid, report, message = validate("vocabulary.ttl", version_iri)
```

The example version must still be published when first pulled. Unversioned and pinned copies coexist independently.
Once cached, a pinned copy can be used offline and will never be replaced by sync or a later pull. Imported validators
are not automatically version-pinned: use a self-contained shapes graph or separately manage dependencies when full
reproducibility is required.

Fragment versions such as `https://example.com/validator#1.0` resolve through the unversioned named graph. Existing
path-based version IRIs are resolved through their `owl:versionIRI` relationship in the catalogue metadata. A trailing
`#` belonging to the unversioned IRI, as in SHACL-SHACL, is preserved. Kurra verifies the downloaded graph's declared
version before saving a pinned copy; it never silently substitutes the latest version. Historical versions no longer
published cannot be fetched unless they are already cached.

See the [SHACL CLI guide](cli/commands/shacl.md) for the corresponding commands.

## Function reference

::: kurra.shacl

