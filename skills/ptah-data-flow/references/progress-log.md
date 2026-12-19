# State and progress handoff

## Garden-managed handoff

For [Garden projects](garden.md), recover authoritative progress from the service. Skip the standalone state and chronology below. If a local pointer is useful, keep it under 4 KB in the private project root as `ptah-data-flow.garden-state.json`. Store only known fields. The dataset ID is required. Other keys are optional.

```json
{
  "datasetId": "world",
  "operation": "audit",
  "requestKey": "world-3-site-age-2026-12-19",
  "jobId": "example-job",
  "revision": 3,
  "skillVersion": "example-version"
}
```

Record the actual skill revision or release when known. Optional `changeId` and `releaseId` are opaque references. Never store credentials, raw evidence, results, grants or endpoints. Treat the pointer as disposable. Resolve a missing ID from permitted recent jobs or changes before retrying. It cannot change the writer or supersede a newer revision.

## Standalone projects

Use two artifacts with different purposes:

- `./ptah-data-flow.state.json`: compact current state, read by default
- `./ptah-data-flow.progress.md`: chronological evidence, read only when needed

## Current-state file

Keep the state file under 4 KB. It should answer the next agent's routing
questions without replaying project history.

```json
{
  "version": 2,
  "dataset": "example-map",
  "stage": "stage-6-maintenance",
  "status": "published",
  "publicationState": "Ptah-visible",
  "sourceOfTruth": "./data/entities.canonical.json",
  "publishArtifact": "./data/entities.ptah.csv",
  "counts": {
    "canonical": 100,
    "published": 97,
    "unpublished": 3
  },
  "remote": {
    "airtableUrl": "https://airtable.com/app.../tbl.../viw...",
    "baseId": "app...",
    "tableId": "tbl...",
    "viewId": "viw...",
    "pat": "present",
    "credentialSource": "active-workspace-env",
    "connectionId": "uuid",
    "gatewayOrigin": "https://example-map.data.flowers"
  },
  "artifacts": {
    "sourceManifest": "./data/source-manifest.json",
    "costReport": "./reports/cost.json",
    "latestCoverage": "./data/grounding-audit.json",
    "latestVerification": "./data/verification.json",
    "latestManifest": "./data/manifest.json"
  },
  "sourceHash": "sha256:...",
  "hashes": {
    "canonical": "sha256:...",
    "publishArtifact": "sha256:...",
    "uploadArtifact": "sha256:..."
  },
  "taxonomyVersion": "v1",
  "blockers": [],
  "next": ["Refresh only changed source rows"],
  "updatedAt": "2026-01-01T00:00:00Z"
}
```

Rules:

- Record secret status only (`present` or `missing`), never values.
- Record only an authorized credential source label or path. Do not discover a
  working token by testing unrelated project credentials.
- Keep only the latest authoritative artifact for each concern.
- Use stable ids, hashes, counts, and status enums rather than prose when the
  state describes a full-dataset or publication milestone.
- For a counted source system, retain the source manifest and latest coverage
  report paths. Use `stored`, `publish-enabled`, `view-visible`, or
  `Ptah-visible` for the furthest verified publication milestone.
- Update atomically after a stage succeeds. Do not advance state before
  verification passes.
- Derive counts and hashes from the current artifacts; do not carry them forward
  manually from an earlier report.
- Remove resolved blockers and replace stale next actions in the same update that
  records successful verification.
- Include only one to three next actions and current blockers.
- A newer direct inspection overrides stale state; update the file when it
  changes a routing fact, stage boundary, blocker, or next action.

Do not reconcile this file after every routine narrow field edit. For such edits,
the canonical change plus successful narrow Airtable response is sufficient.
Before a milestone handoff, first/full publish, or high-risk operation, compare
the state file with the applicable canonical and verification artifacts. Run the
publication gate only when publication readiness is actually being established
or materially changed.

The version-2 shape uses artifact-specific keys under `hashes`. The dataset
checker also reads version-1 nested hashes and legacy `canonicalHash`. It compares
only the requested artifact role, and skips a state entry that names a different
file. Freshness findings describe handoff drift; they are separate from data
validity and do not block an intentional update before state reconciliation.

## Historical progress log

Use Markdown for decisions and evidence that should survive but are not required
for every continuation. Append or compact it after:

- source-of-truth changes
- taxonomy revisions
- model-policy changes
- publish or deployment completion
- important failure diagnoses
- retirement, exception, or rollback decisions

Recommended sections:

```md
# Ptah data flow progress

## Current stage
- Dataset: example-map
- Stage: Stage 6 - maintenance

## Completed work
- 2026-01-01: Published 97 rows; verification passed.

## Pitfalls and findings
- Updated At is native Airtable lastModifiedTime.

## Next moves
- Refresh only changed source rows.

## Open questions
- None.
```

Keep chronology factual. Store detailed counts and machine output in JSON reports,
then link their paths instead of pasting them into Markdown.

## Read policy

At task start:

1. Read `ptah-data-flow.state.json` if present.
2. Inspect the latest artifacts named there.
3. Read the progress log only if state is missing, contradictory, or insufficient
   for the current decision, or when the user requests history.

This policy prevents a long project history from becoming recurring model input
while retaining a durable audit trail on disk.
