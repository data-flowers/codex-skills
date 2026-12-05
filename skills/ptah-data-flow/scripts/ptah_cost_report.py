#!/usr/bin/env python3
"""Aggregate stage receipts, rewrite journals, and historical taxonomy usage offline."""

import argparse
from collections import Counter, defaultdict
from datetime import date
from decimal import Decimal
import hashlib
import json
from pathlib import Path

from gemini_cost import GeminiUsage
from ptah_io import atomic_write_text


def digest(path):
    result = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            result.update(chunk)
    return result.hexdigest()


def validate_receipt(receipt):
    if not isinstance(receipt.get("run_id"), str) or not receipt["run_id"] or not isinstance(receipt.get("status"), str):
        raise ValueError("A receipt needs a run ID and status")
    if not isinstance(receipt.get("stages"), list) or not receipt["stages"]:
        raise ValueError("A receipt needs at least one stage")
    for stage in receipt["stages"]:
        for key in ("stage", "provider", "operation"):
            if not isinstance(stage.get(key), str) or not stage[key]:
                raise ValueError(f"Missing stage field {key}")
        for key in ("attempts", "retries", "priced_attempts", "cache_hits"):
            if type(stage.get(key)) is not int or stage[key] < 0:
                raise ValueError(f"Invalid stage count {key}")
        reasons = stage.get("unpriced")
        if not isinstance(reasons, dict) or any(type(n) is not int or n < 0 for n in reasons.values()):
            raise ValueError("Invalid unpriced attempt counts")
        if stage["attempts"] != stage["priced_attempts"] + sum(reasons.values()) or stage["retries"] > stage["attempts"]:
            raise ValueError("Stage attempt counts do not reconcile")
        amounts = [stage[key] for key in ("estimated_usd", "reported_usd") if stage.get(key) is not None]
        if stage["priced_attempts"] and not amounts:
            raise ValueError("A priced stage needs an amount")
        for value in amounts:
            amount = Decimal(str(value))
            if not amount.is_finite() or amount < 0:
                raise ValueError("Invalid USD amount")


def read_inputs(paths, legacy_date=None, legacy_stage="taxonomy"):
    receipts, journals = {}, []
    for path in paths:
        if path.is_dir():
            # Each invocation directory contains one journal and an optional final receipt.
            receipts_in_dir = set(path.rglob("receipt.json"))
            unfinished = [p for p in path.rglob("events.jsonl") if p.with_name("receipt.json") not in receipts_in_dir]
            journals.extend(unfinished)
            files = sorted(receipts_in_dir)
            if not files and not unfinished:
                raise ValueError(f"No run receipts or journals in {path}")
        else:
            files = [path]
        for file in files:
            if file.suffix == ".jsonl":
                journals.append(file)
                continue
            data = json.loads(file.read_text())
            if data.get("receipt_version") == 1:
                validate_receipt(data)
                receipt = {key: data[key] for key in ("run_id", "status", "stages")}
            elif isinstance(data.get("usageEvents"), list):
                meter = GeminiUsage()
                for event in data["usageEvents"]:
                    meter.record({**event, "type": "api", "model": event.get("model", data.get("model")),
                                  "timestamp": event.get("timestamp") or legacy_date})
                receipt = {"run_id": digest(file), "status": "reported-events-only",
                           "stages": [meter.stage(legacy_stage)]}
            else:
                raise ValueError(f"Unsupported receipt format: {file}")
            key = receipt["run_id"]
            if key in receipts and receipts[key] != receipt:
                raise ValueError(f"Conflicting receipts for run {key}")
            receipts[key] = receipt

    add_journals(receipts, journals, legacy_date, legacy_stage)
    return receipts


def add_journals(receipts, journals, legacy_date, legacy_stage):
    meters, pending, endings, seen, torn = {}, defaultdict(dict), {}, set(), set()
    for path in sorted(set(journals)):
        source = digest(path)
        file_runs = set()
        with path.open() as handle:
            for index, line in enumerate(handle):
                try:
                    event = json.loads(line)
                except json.JSONDecodeError:
                    if not line.endswith("\n"):  # Torn final append after abrupt termination.
                        torn.update(file_runs or {source})
                        if not file_runs:
                            meters[(source, legacy_stage)] = GeminiUsage()
                        break
                    raise
                run = event.get("run_id") or source
                file_runs.add(run)
                if run in receipts:
                    continue
                occurrence = event.get("event_id") or event.get("attempt_id")
                if not occurrence and event.get("run_id") and event["type"] == "api" and event.get("ids"):
                    occurrence = (tuple(event["ids"]), event.get("attempt", 1))
                if not occurrence and event.get("run_id") and event["type"] == "cache" and "id" in event:
                    occurrence = event["id"]
                identity = (run, event["type"], occurrence or (source, index))
                if identity in seen:
                    continue
                seen.add(identity)
                stage = event.get("target_column") or event.get("stage") or legacy_stage
                key = (run, stage)
                if key not in meters:
                    meters[key] = GeminiUsage()
                meter = meters[key]
                if not event.get("timestamp"):
                    event["timestamp"] = legacy_date
                if event["type"] == "submitted":
                    pending[key][event["attempt_id"]] = event
                elif event["type"] == "api":
                    pending[key].pop(event.get("attempt_id"), None)
                elif event["type"] == "finish":
                    endings[run] = event
                meter.record(event)
    for (run, stage), meter in meters.items():
        for event in pending[(run, stage)].values():
            meter.record({**event, "type": "api", "status": "unconfirmed"})
        end = {} if run in torn else endings.get(run, {})
        receipt = receipts.setdefault(run, {"run_id": run, "status": end.get("status", "incomplete"), "stages": []})
        receipt["stages"].append(meter.stage(stage, end.get("accepted_rows")))


def aggregate(receipts):
    groups = defaultdict(list)
    for receipt in receipts.values():
        for stage in receipt["stages"]:
            groups[(stage["stage"], stage["provider"], stage["operation"])].append(stage)
    total = Decimal(0)
    has_known = False
    stages = []
    for (stage, provider, operation), entries in sorted(groups.items()):
        counts = Counter()
        components, reasons, units, tokens = Counter(), Counter(), Counter(), Counter()
        models, outcomes, outcome_cost = Counter(), Counter(), Counter()
        rate_cards, rate_sources, bases = set(), set(), set()
        known = reported = retry_cost = Decimal(0)
        known_retry = False
        estimates = charges = 0
        accepted = []
        for entry in entries:
            for key in ("attempts", "retries", "priced_attempts", "cache_hits"):
                counts[key] += entry[key]
            accepted.append(entry.get("accepted_rows"))
            reasons.update(entry["unpriced"])
            units.update(entry.get("units", {}))
            tokens.update(entry.get("tokens", {}))
            models.update(entry.get("models", {}))
            outcomes.update(entry.get("outcomes", {}))
            if entry.get("rate_card"):
                rate_cards.add(entry["rate_card"])
                rate_sources.add(entry["rate_source"])
                bases.add(entry["basis"])
            if entry.get("priced_retry_usd") is not None:
                known_retry = True
                retry_cost += Decimal(entry["priced_retry_usd"])
            outcome_cost.update({k: Decimal(v) for k, v in entry.get("estimated_usd_by_outcome", {}).items()})
            if entry.get("reported_usd") is not None:
                reported += Decimal(str(entry["reported_usd"]))
                charges += 1
            elif entry.get("estimated_usd") is not None:
                known += Decimal(str(entry["estimated_usd"]))
                estimates += 1
                components.update({k: Decimal(v) for k, v in entry.get("estimated_usd_by_component", {}).items()})
        amount = reported + known
        total += amount
        has_known |= bool(estimates or charges)
        accepted_total = sum(accepted) if all(type(n) is int for n in accepted) else None
        stages.append({"stage": stage, "provider": provider, "operation": operation, "runs": len(entries),
                       **counts, "accepted_rows": accepted_total, "tokens": dict(tokens), "units": dict(units),
                       "models": dict(models), "outcomes": dict(outcomes), "rate_cards": sorted(rate_cards),
                       "rate_sources": sorted(rate_sources), "pricing_basis": sorted(bases),
                       "priced_retry_usd": str(retry_cost) if known_retry else None,
                       "estimated_usd_by_outcome": {k: str(v) for k, v in outcome_cost.items()},
                       "estimated_usd_by_component": {k: str(v) for k, v in components.items()},
                       "estimated_usd": str(known) if estimates else None,
                       "reported_usd": str(reported) if charges else None, "unpriced": dict(reasons),
                       "usd_per_accepted_row": str(amount / accepted_total) if accepted_total and not reasons and (estimates or charges) else None})
    return {"runs": len(receipts), "run_statuses": dict(Counter(r["status"] for r in receipts.values())),
            "known_usd": str(total) if has_known else None,
            "coverage": "partial" if any(s["unpriced"] for s in stages) or any(
                r["status"] not in {"complete", "dry-run"} for r in receipts.values()) else "complete",
            "stages": stages}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("inputs", nargs="+", type=Path)
    parser.add_argument("--legacy-date", type=date.fromisoformat, help="Pricing date for undated evidence")
    parser.add_argument("--legacy-stage", default="taxonomy")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    result = aggregate(read_inputs(args.inputs, args.legacy_date.isoformat() if args.legacy_date else None, args.legacy_stage))
    payload = json.dumps(result, indent=2)
    if args.output:
        atomic_write_text(args.output, payload + "\n")
    print(payload)


if __name__ == "__main__":
    main()
