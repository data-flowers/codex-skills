"""Estimate standard paid generateContent text usage at published USD list prices."""

from collections import Counter
from datetime import date
from decimal import Decimal

RATE_SOURCE = "https://ai.google.dev/gemini-api/docs/pricing"
RATE_CARD = "gemini-text-standard-2026-12-05"
COMPONENTS = ("uncached_input", "cached_input", "visible_output", "thinking")
MODEL_STARTS = {"gemini-3.6-flash": date(2026, 7, 21), "gemini-3.8-flash": date(2026, 9, 2)}


def pricing_period(day):
    return "through-2026" if day < date(2027, 1, 1) else "from-2027"


def estimate(model, when, usage):
    """Return disjoint token and cost components, or an actionable coverage reason."""
    if not isinstance(usage, dict) or not usage:
        return None, "missing_usage"
    if model not in MODEL_STARTS:
        return None, "unknown_model"
    if str(usage.get("serviceTier", "standard")).lower() != "standard":
        return None, "unsupported_tier"
    for key in ("promptTokensDetails", "cacheTokensDetails", "candidatesTokensDetails"):
        details = usage.get(key, [])
        if not isinstance(details, list) or any(not isinstance(part, dict) or part.get("modality") != "TEXT" for part in details):
            return None, "unsupported_modality"
    if usage.get("toolUsePromptTokenCount") or usage.get("toolUsePromptTokensDetails"):
        return None, "tool_usage"
    try:
        day = date.fromisoformat((when or "")[:10])
    except (TypeError, ValueError):
        return None, "unknown_date"
    if day < MODEL_STARTS[model]:
        return None, "unknown_rate_period"
    prompt, cached, visible, thinking, total = (
        usage.get("promptTokenCount"), usage.get("cachedContentTokenCount", 0),
        usage.get("candidatesTokenCount", 0), usage.get("thoughtsTokenCount", 0),
        usage.get("totalTokenCount"))
    if any(type(n) is not int or n < 0 for n in (prompt, cached, visible, thinking, total)):
        return None, "incomplete_usage"
    if prompt < cached or prompt + visible + thinking != total:
        return None, "unreconciled_usage"
    rates = ("0.75", "0.075", "3.75", "3.75") if day.year == 2026 else ("1.50", "0.15", "7.50", "7.50")
    counts = dict(zip(COMPONENTS, (prompt - cached, cached, visible, thinking)))
    amounts = {key: counts[key] * Decimal(rate) / 1_000_000 for key, rate in zip(COMPONENTS, rates)}
    return (counts, amounts), None


class GeminiUsage:
    def __init__(self):
        self.calls = self.retries = self.priced = self.cache_hits = self.no_usage = 0
        self.retry_cost = Decimal(0)
        self.outcome_cost, self.models = Counter(), Counter()
        self.priced_retries = 0
        self.pilot_groups = 0
        self.periods = set()
        self.pilot_low = self.pilot_high = None
        self.pending_groups = {}
        self.tokens, self.amounts, self.unpriced = Counter(), Counter(), Counter()
        self.usage, self.outcomes = Counter(), Counter()

    def record(self, event):
        if event["type"] == "cache":
            self.cache_hits += 1
            return
        if event["type"] != "api":
            return
        self.calls += 1
        self.models[event.get("model_version") or event.get("model") or "unknown"] += 1
        retry = event.get("attempt", 1) > 1
        self.retries += retry
        self.outcomes[event.get("status", "unknown")] += 1
        usage = event.get("usage")
        self.no_usage += not bool(usage)
        if isinstance(usage, dict):
            self.usage.update({k: v for k, v in usage.items() if type(v) is int})
        value, reason = estimate(event.get("model_version") or event.get("model"), event.get("timestamp"), usage)
        self.record_group(event, value)
        if reason:
            self.unpriced[reason] += 1
            return
        counts, amounts = value
        self.priced += 1
        self.periods.add(pricing_period(date.fromisoformat(event["timestamp"][:10])))
        self.tokens.update(counts)
        self.amounts.update(amounts)
        amount = sum(amounts.values())
        self.outcome_cost[event.get("status", "unknown")] += amount
        if retry:
            self.priced_retries += 1
            self.retry_cost += amount

    def record_group(self, event, value):
        group = event.get("group_id")
        if not group:
            return
        cumulative = self.pending_groups.get(group, Decimal(0))
        cumulative = cumulative + sum(value[1].values()) if value and cumulative is not None else None
        if event.get("status") == "accepted":
            self.pending_groups.pop(group, None)
            if cumulative is not None and event.get("ids"):
                per_row = cumulative / len(event["ids"])
                self.pilot_groups += 1
                self.pilot_low = min(self.pilot_low, per_row) if self.pilot_low is not None else per_row
                self.pilot_high = max(self.pilot_high, per_row) if self.pilot_high is not None else per_row
        else:
            self.pending_groups[group] = cumulative

    def pilot(self):
        if not self.pilot_groups or len(self.periods) != 1:
            return None
        return {"pricing_period": next(iter(self.periods)), "priced_groups": self.pilot_groups, "low_usd_per_row": str(self.pilot_low),
                "high_usd_per_row": str(self.pilot_high)}

    def stage(self, stage, accepted=None):
        known = sum(self.amounts.values(), Decimal(0))
        return {"stage": stage, "provider": "gemini", "operation": "generateContent",
                "attempts": self.calls, "retries": self.retries, "priced_attempts": self.priced,
                "accepted_rows": accepted, "cache_hits": self.cache_hits, "outcomes": dict(self.outcomes),
                "unpriced": dict(self.unpriced), "tokens": dict(self.tokens),
                "estimated_usd_by_component": {k: str(v) for k, v in self.amounts.items()},
                "estimated_usd": str(known) if self.priced or not self.calls else None,
                "models": dict(self.models), "priced_retries": self.priced_retries,
                "estimated_usd_by_outcome": {k: str(v) for k, v in self.outcome_cost.items()},
                "priced_retry_usd": str(self.retry_cost) if self.priced_retries or not self.retries else None,
                "estimated_usd_per_accepted_row": str(known / accepted) if accepted and self.priced == self.calls else None,
                "rate_card": RATE_CARD, "rate_source": RATE_SOURCE, "basis": "paid-standard text list price"}
