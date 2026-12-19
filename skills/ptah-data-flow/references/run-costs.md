# Stage costs and workload

## Managed projects

Use [Garden job receipts](garden.md) and the frozen cohort. Count an attempt once across retries of the same request key. Separate actual cash, metered credit, estimates, outstanding reservations and unpriced attempts. Track review effort separately. Do not double count an imported receipt and its original run. Quote cost per accepted change only with complete comparable costs and a positive accepted count. A missing receipt is an accounting gap. Never rerun paid work to replace it.

## Standalone projects

For a project total, pass the dataset directory or its receipt directories to [the offline cost report](../scripts/ptah_cost_report.py). Use a dataset-scoped output and add its path to `artifacts.costReport` in the state file.

```bash
python3 /path/to/ptah-data-flow/scripts/ptah_cost_report.py ./data --output ./reports/cost.json
```

Read `known_usd` together with `coverage`, `run_statuses` and each stage’s `unpriced` counts. The total covers the supplied runs. Each stage groups one provider and operation. It shows attempts, retries, priced attempts, local cache hits, accepted rows, units and USD. A retry or rejected response is already included in the stage subtotal. The per-row amount uses newly accepted rows and requires full dollar coverage for that stage. Billing exports can supply observed charges. Gemini stage amounts use public paid-standard text list prices.

| Command | Stage evidence |
|---|---|
| Gemini description and context runners | Every submission, response or error, validation outcome, local cache hit, CSV write count and bytes. Each invocation has a receipt beside its journal. The existing usage summary points to the latest invocation. |
| Tech Week fetch | Source HTTP requests including retries, detail cache hits and accepted event count. |
| Attachment optimizer | Source requests and downloaded bytes, transformations, manifest reuse, Airtable reads and writes, and CDN verification requests, including available thumbnails. |
| Airtable CSV upload | Schema reads and actual record-write attempts separately. Dry runs can read the schema. Offline saved-boundary dry runs make zero requests. |

The three non-Gemini commands write individual receipts under `ptah-receipts/<run-id>/receipt.json` beside their input CSV, manifest or Tech Week output. Use `--receipt-dir ./reports/runs` to collect them in a common directory. A provider with unknown account pricing contributes measured units and unpriced attempts. Hosting, session usage, subscriptions and external research require their own evidence.

## Before a rewrite

Run the normal command with `--preflight` for selected rows, validated cache hits, pending rows, initial requests and maximum attempts. To estimate a comparable run, add `--pilot-receipt PATH` using an individual completed rewrite receipt from a representative sample. The range multiplies pending rows by the lowest and highest fully priced per-row group averages in that sample, including each group’s retries. The receipt must match the generation policy, batch size, retry policy, model and price period. A single observed group produces one point. The forecast remains unknown without suitable evidence. Treat it as a sample estimate and use provider billing controls for spending limits.

## Gemini pricing and legacy evidence

Text token charges use disjoint components. Subtract cached input from total prompt input, price cached input separately, and include both visible and thinking output. The reader reconciles these counts to the reported total before pricing. Unknown models, missing dates or usage, tool tokens, unsupported modalities or tiers leave the attempt unpriced. Grouping rows in a prompt uses the normal generateContent rate. The card covers Gemini 3.6 and 3.8 Flash from their release dates and applies the published January 2027 rate change. [Google pricing](https://ai.google.dev/gemini-api/docs/pricing) · [Model release dates](https://ai.google.dev/gemini-api/docs/changelog)

Pass old rewrite JSONL journals or taxonomy JSON reports containing `usageEvents` as explicit file arguments. Supply `--legacy-date YYYY-MM-DD` for undated evidence and `--legacy-stage NAME` to label a taxonomy report. Historical journals without a closing event have an incomplete status. Taxonomy reports describe the events the producer included. Their accepted-row denominator remains unknown. Copies of a receipt and its journal count once per run.

## Other providers

A dataset-specific script can write a version 1 receipt with a stable run ID and one entry per distinct stage, provider and operation. Use a new run ID for a separately incurred run. Record provider-reported USD when available. Put measured Websets credits in `units`. Use `null` for missing dollar evidence and give the number of unpriced attempts by reason. Every attempt must be either priced or unpriced.

```json
{
  "receipt_version": 1,
  "run_id": "example-research-run-01",
  "status": "complete",
  "stages": [{
    "stage": "research",
    "provider": "exa",
    "operation": "websets enrichment",
    "attempts": 1,
    "retries": 0,
    "priced_attempts": 0,
    "cache_hits": 0,
    "accepted_rows": 6,
    "units": {"websets_credits": 12},
    "reported_usd": null,
    "unpriced": {"account_rate_unknown": 1}
  }]
}
```
