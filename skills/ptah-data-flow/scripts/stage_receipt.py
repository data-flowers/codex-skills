"""Operational receipts for services whose account-specific charge is unknown."""
from collections import Counter
from datetime import datetime, timezone
import json
from pathlib import Path
from threading import Lock
from uuid import uuid4

from ptah_io import atomic_write_text


class StageUsage:
    def __init__(self, stage, provider, operation):
        self.stage, self.provider, self.operation = stage, provider, operation
        self.attempts = self.retries = self.cache_hits = 0
        self.accepted = None
        self.units = Counter()
        self.lock = Lock()

    def request(self, retry=False):
        with self.lock:
            self.attempts += 1
            self.retries += retry

    def add(self, **units):
        with self.lock:
            self.units.update(units)

    def summary(self):
        return {"stage": self.stage, "provider": self.provider, "operation": self.operation,
                "attempts": self.attempts, "retries": self.retries, "priced_attempts": 0,
                "cache_hits": self.cache_hits, "accepted_rows": self.accepted, "units": dict(self.units),
                "estimated_usd": None if self.attempts else "0",
                "unpriced": {"provider_plan_unknown": self.attempts} if self.attempts else {}}


def save_receipt(directory: Path, stages, status):
    run_id = str(uuid4())
    path = directory / run_id / "receipt.json"
    payload = {"receipt_version": 1, "run_id": run_id, "status": status, "finished_at": datetime.now(timezone.utc).isoformat(), "stages": [s.summary() for s in stages]}
    atomic_write_text(path, json.dumps(payload, indent=2) + "\n")
    return path
