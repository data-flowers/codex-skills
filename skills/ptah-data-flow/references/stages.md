# Stages

## Garden-managed stages

Use the [managed first move](garden.md) and stop before the local runners below. Stage 0 resolves scope and outstanding jobs. Stages 1–2 use registered sources and identity review. Stage 2b reconciles field observations. Stages 3–4 apply taxonomy and editorial judgment to the permitted evidence. Stage 5 proposes supported changes for owner review. Stage 5b checks adoption of the authorized release in each app. Stage 6 starts with due claims and unresolved coverage. Never infer acceptance from job completion or deployment from acceptance.

## Global lifecycle

The user may enter from any point:

- only a topic
- only raw files
- a messy working CSV
- an existing Airtable base
- a broken Ptah result

The target does not change. Every successful path converges to one publish shape:

1. `Id`
2. `Category`
3. `Subcategory`
4. `Name`
5. `Website`
6. `Logo`
7. `Description`
8. `Year Founded`
9. `Email`
10. `Tech Capabilities`
11. `Updated At`
12. `AI Context`

Airtable is the storage and publish boundary. It is not the main editing model.

## Stage 0: triage and global view

Goal:

- understand what artifacts exist
- identify the current stage
- choose the next bounded transform

Default rule:

- if the user already has Airtable or Ptah but the failure mode is still ambiguous, start in Stage 0 first
- only move into Stage 6 after you know this is truly a maintenance or repair lane

Questions to answer:

- what is the current source of truth
- what is missing
- what is already published
- is the problem upstream data, boundary setup, or viewer behavior
- which later stages are already obviously on the critical path
- whether those later stages will require external credentials such as `GEMINI_API_KEY` or `EXA_API_KEY`

Early preflight rule:

- if Stage 4 curation or Exa-based enrichment is clearly inevitable, check for the needed key early in Stage 0 rather than discovering the blocker only after finishing deterministic local cleanup
- if `EXA_API_KEY` is missing, ordinary web search is the default fallback unless the user explicitly wants Exa or the job clearly depends on Websets-scale enrichment

## Stage 1: source-system discovery and recovery

Goal:

- understand how the source enumerates collections and entities
- identify stable identifiers, direct entity surfaces, and source relationships
- convert rough input into one workable structured source dataset

Common entry cases:

- pasted list
- CSV
- spreadsheet export
- HTML export
- nested list
- markdown or text
- PDF
- topic-based generation

Exit criteria:

- one structured source dataset exists
- row count is understood
- exact duplicates from pagination or export problems are handled
- the source access pattern and identifier strategy are recorded
- multi-surface and crawlable sources have a source manifest as described in
  [source-system and coverage](source-system-and-coverage.md)

## Stage 2: identity, scope, and canonicalization

Goal:

- establish one counted in-scope population
- anchor entities with source identity and preserve source relationships
- convert messy or heterogeneous source data into one canonical working dataset

Exit criteria:

- one working dataset exists
- source identifiers are preserved
- stable ids are opaque text, not inferred numeric values
- source-id uniqueness and profile-URL coverage match declared availability
- discovered, in-scope, excluded, attempted, recovered, and failed counts
  reconcile through the source manifest when the source has multiple surfaces
- entity kind is understood
- obvious missingness and schema problems are known
- placeholder, individual, and non-organization candidates are listed separately
- taxonomy readiness is measured from grounded descriptions or equivalent evidence

## Stage 2b: grounding and evidence recovery

Goal:

- assemble the evidence layer needed for taxonomy and later curation

Common evidence:

- official source profiles and structured source fields
- source product, service, organization, or affiliation tags
- first-party website content
- supported fallback evidence with provenance

Exit criteria:

- evidence basis and retrieval status are recorded per entity or in a sidecar
- profile and field coverage are reported against the counted in-scope population
- generated descriptions remain distinguishable from original source text
- the grounding threshold for taxonomy is met, or the reviewed sparse-source
  exception and its limitations are recorded
- low-evidence rows form an explicit review queue

## Stage 3: taxonomy design and assignment

Goal:

- define `Category` and `Subcategory` in a way that fits both the data and the Ptah contract

Exit criteria:

- category model is explicit
- subcategory model is explicit
- initial, final, and original source classification layers are distinct when reclassification is requested
- original source labels are preserved mechanically across all rows
- label distribution has been reviewed and, if needed, revised
- evidence basis and confidence are available for each assignment
- the taxonomy was assigned from the grounded evidence layer, or a documented
  sparse-source exception was reviewed

## Stage 4: presentation curation and optional enrichment

Goal:

- improve display quality and AI usefulness while preserving the evidence layer

Common work:

- rewrite descriptions
- rewrite AI context
- enrich optional fields
- add search-derived candidates and re-merge

Important:

- distinguish “field present” from “field truly curated”
- use Stage 2b when rows need more grounding before rewrite or classification
- before model-backed enrichment or rewrite, check whether the required API key or credential is already available in the environment or current run context
- if there is an explicit rewrite policy, prompt, bundled runner, or model-backed enrichment path for `Description` or `AI Context`, use that path
- deterministic source-derived fact strings belong in working notes, helper columns, or draft diagnostics; they are not a substitute for final curated `AI Context`
- if no such path is available yet, leave the field blank or clearly pending rather than fabricating an ad-hoc placeholder just to satisfy the 12-column shape
- if the intended rewrite or enrich path is clear but blocked only by a missing credential, stop there, mark the blocker clearly, and ask for that credential
- missing `EXA_API_KEY` is not a hard blocker by default; fall back to ordinary web search and keep provenance unless the user specifically asked for Exa
- for event exports, preserve an attendee-to-organization research sidecar before
  discarding contact columns; use affiliations to resolve entities without
  publishing attendee details
- reject generic host-platform metadata and repeated boilerplate as descriptions

Exit criteria:

- enough grounded source material exists for the curated fields you plan to fill
- every enriched row has direct-source, supported-fallback, or limited evidence status
- the model transmission allowlist and context cap are recorded when an external model is used
- curated fields are usable
- output quality has been reviewed at the distribution level

## Stage 5: publish and verify

Goal:

- map the working dataset into the boundary contract and verify the actual publish target

Important:

- a local 12-field export is a valid stopping point when no Airtable base or Ptah connection is in scope
- a CSV import cannot preserve Airtable computed-field types; for a new table, provision and audit native `Updated At` as `lastModifiedTime` before importing an upload artifact that omits `Updated At`
- do not call a dataset fully publish-ready if enrichment-managed fields are still pending
- do not call a dataset fully publish-ready if the export still contains raw-source-only `Description` rows, deterministic placeholder `AI Context`, or other known curation gaps
- default sequencing is to finish the intended curation pass before the first Airtable upload, unless the user explicitly wants a phased publish
- if a curate step is still clearly available and not blocked, keep going rather than stopping at a draft boundary
- audit publication eligibility before setting `Published`; placeholders,
  individuals, private registrations, and “no organization” rows require an
  explicit include/exclude decision
- for GUI CSV import, exclude the header row, map every intended field, and
  require the preview create/update count to match the verified upload manifest
- reconcile `ptah-data-flow.state.json` after remote verification; clear resolved
  blockers and replace stale next actions
- reserve this complete audit-and-verification path for first/full publication or
  another high-risk boundary operation; routine narrow edits belong in Stage 6

Exit criteria:

- field order and types are confirmed
- required boundary fields are correct
- expected create, update, skip, unpublished, and filtered-view counts are explicit
- `Updated At` was verified as `lastModifiedTime` both before and after first import into any new table
- the published data is trustworthy enough to check in Ptah

## Stage 5b: connect, deploy, and verify the gateway

Goal:

- activate the saved Ptah connection on the intended production gateway and hostname

Important:

- identify the actual deployment platform before assuming the gateway is an SSH target
- verify the saved connection through the live provider endpoint before configuring the hostname
- keep the map configuration in canonical source, not only an isolated deployment snapshot
- inspect dirty repository state and companion-service deployment scope before production writes
- require explicit approval when the production snapshot contains unrelated changes
- verify the final custom-domain manifest after propagation; the immutable deployment URL alone is insufficient

Exit criteria:

- connection id and provider mapping are verified
- custom domain is active and routes to the intended map
- live provider count and unique ids match the published dataset
- deployment evidence is saved
- canonical source contains the deployed configuration, or the remaining persistence risk is explicitly recorded

## Stage 6: maintenance and repair

Goal:

- keep an already-published workflow healthy

Examples:

- schema drift
- PAT or access failures
- stale or weak content
- new data needs merge and dedupe
- taxonomy drift
- viewer complaints

Important:

Maintenance is not a separate system. It is the same lifecycle after first publish.

Default routine path on a known clean Airtable table:

1. assume the local Ptah process is the only writer unless current evidence says otherwise
2. validate only the changed ids, values, and taxonomy pairs
3. update the canonical dataset
4. PATCH only the stable key and changed fields
5. treat a successful API response as completion

Do not rerun whole-dataset gates, distributions, schema inspection, remote
readbacks, counts, manifests, hashes, progress/state rewrites, or browser checks
for this routine path. Escalate to Stage 5-style verification only for first/full
publish, large imports or deletes, schema/attachment/publication/deployment work,
stale or surprising remote state, or an explicit request.

When concurrent writers later become real, compare only touched remote fields
with their previous canonical values immediately before writing. Report conflicts
instead of overwriting them; do not introduce a global locking system.

Priority rule:

- if the user also brings new rows or a new export at the same time, first repair or re-establish the current source of truth
- only then merge new intake into that repaired working dataset

## Second-look rule

After substantive Stage 2, Stage 2b, Stage 3, Stage 4, Stage 5, and Stage 5b work, perform a
second look before declaring success. Do not apply this whole-dataset review to
routine Stage 6 field edits under an unchanged schema and taxonomy.

That review should check:

- full-dataset patterns, not just a few rows
- label distributions
- sparsity and multi-tag behavior
- repeated phrasing in generated fields
- boundary mismatches

Do not wait for the user to ask for this review.
