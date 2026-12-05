"""Disk-backed attempt journals and per-invocation receipts for Ptah rewrites."""

from datetime import datetime, timezone
from decimal import Decimal
import json
from pathlib import Path
import threading
import time
import uuid

from gemini_cost import GeminiUsage, pricing_period, RATE_CARD
from ptah_io import atomic_write_text


def forecast(path, policy, pending, model, today):
    if not pending:
        return {"low_usd": "0", "high_usd": "0", "pending_rows": 0}
    if not path:
        return None
    receipt = json.loads(path.read_text())
    pilot = receipt.get("pilot")
    stage = next(iter(receipt.get("stages", [])), {})
    if not (receipt.get("status") == "complete" and receipt.get("policy") == policy and pilot
            and stage.get("priced_attempts") == stage.get("attempts") and set(stage.get("models", {})) == {model}
            and stage.get("rate_card") == RATE_CARD and pilot.get("pricing_period") == pricing_period(today.date())):
        return None
    return {"low_usd": str(pending * Decimal(pilot["low_usd_per_row"])),
            "high_usd": str(pending * Decimal(pilot["high_usd_per_row"])),
            "sample_groups": pilot["priced_groups"], "pending_rows": pending,
            "pilot_run_id": receipt["run_id"], "rate_card": stage["rate_card"]}


class RunLog:
    def __init__(self, report: Path, model: str, version: str, target: str, policy=None, mode="rewrite"):
        self.report = report
        self.policy, self.mode = policy, mode
        self.started_at = datetime.now(timezone.utc)
        self.run_id = str(uuid.uuid4())
        directory = report.parent / (report.stem + ".runs") / self.run_id
        directory.mkdir(parents=True)
        self.journal = directory / "events.jsonl"
        self.receipt = directory / "receipt.json"
        self.model, self.version, self.target = model, version, target
        self.ledger = GeminiUsage()
        self.finished = False
        self.lock = threading.Lock()
        self.open_attempts = {}
        self.start = time.monotonic()
        self.record(type="start")

    def start_attempt(self, attempt):
        attempt_id = str(uuid.uuid4())
        self.record(type="submitted", attempt_id=attempt_id, attempt=attempt)
        return attempt_id

    def record(self, **event):
        stamp = datetime.now(timezone.utc).isoformat()
        event = {"run_id": self.run_id, "event_id": str(uuid.uuid4()), "model": self.model, "prompt_version": self.version,
                 "stage": "rewrite", "target_column": self.target, "timestamp": stamp, **event}
        with self.lock:
            with self.journal.open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(event, ensure_ascii=False) + "\n")
            if event["type"] == "submitted":
                self.open_attempts[event["attempt_id"]] = event["attempt"]
            elif event["type"] == "api":
                self.open_attempts.pop(event.get("attempt_id"), None)
            self.ledger.record(event)

    def finish(self, *, status, rows, accepted=None, csv_writes=0, csv_bytes=0):
        if self.finished:
            raise ValueError("This run already has a final receipt")
        for attempt_id, attempt in list(self.open_attempts.items()):
            self.record(type="api", status="unconfirmed", attempt_id=attempt_id, attempt=attempt)
        self.record(type="finish", status=status, accepted_rows=accepted)
        stage = self.ledger.stage(self.target, accepted)
        summary = {"receipt_version": 1, "run_id": self.run_id, "model": self.model,
                   "prompt_version": self.version, "status": status, "target_column": self.target,
                   "started_at": self.started_at.isoformat(), "mode": self.mode, "policy": self.policy,
                   "pilot": self.ledger.pilot(),
                   "rows": rows, "api_calls": self.ledger.calls, "retries": self.ledger.retries,
                   "cache_hits": self.ledger.cache_hits, "usage_unavailable_calls": self.ledger.no_usage,
                   "usage": dict(self.ledger.usage), "stages": [stage],
                   "csv_writes": csv_writes, "csv_bytes_written": csv_bytes,
                   "elapsed_seconds": round(time.monotonic() - self.start, 3),
                   "events_file": str(self.journal.resolve()), "receipt_file": str(self.receipt.resolve())}
        payload = json.dumps(summary, indent=2) + "\n"
        atomic_write_text(self.receipt, payload)
        self.finished = True
        atomic_write_text(self.report, payload)
        return summary
