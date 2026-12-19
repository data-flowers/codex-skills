#!/usr/bin/env python3
"""Resolve Ptah ownership and prepare read-only Garden requests. Never dispatch."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import stat
import sys

BINDING = "ptah-data-flow.garden.json"
HANDOFF = "ptah-data-flow.garden-state.json"
POINTERS = {"datasetId", "operation", "requestKey", "jobId", "changeId",
            "releaseId", "revision", "skillVersion"}


def identifier(value, key):
    if (not isinstance(value, str) or not value.strip() or value != value.strip()
            or len(value) > 512 or not value.isprintable()):
        raise ValueError(f"Invalid {key}")
    return value


def unique_object(items):
    result = {}
    for key, value in items:
        if key in result:
            raise ValueError("Duplicate key in Garden metadata")
        result[key] = value
    return result


def metadata(path, allowed):
    try:
        info = path.lstat()
    except FileNotFoundError:
        return None
    if not stat.S_ISREG(info.st_mode) or info.st_size > 4096:
        raise ValueError(f"Expected a small regular file for {path.name}")
    try:
        obj = json.loads(path.read_bytes(), object_pairs_hook=unique_object)
    except (ValueError, RecursionError):
        raise ValueError(f"Invalid Garden metadata in {path.name}") from None
    if not isinstance(obj, dict) or set(obj) - allowed or "datasetId" not in obj:
        raise ValueError(f"Unexpected Garden metadata in {path.name}")
    for key, value in obj.items():
        if key == "revision":
            if type(value) is not int or value < 1:
                raise ValueError("Invalid revision")
        else:
            identifier(value, key)
    return obj


def resolve(project, dataset=None):
    """Only explicit ownership and the project binding can select a Garden writer."""
    if not project.is_dir():
        raise ValueError("Supply the existing project root")
    binding = metadata(project / BINDING, {"datasetId"})
    if dataset is not None:
        identifier(dataset, "datasetId")
        if binding and binding["datasetId"] != dataset:
            raise ValueError("Dataset conflicts with project binding")
    elif binding:
        dataset = binding["datasetId"]
    pointer = metadata(project / HANDOFF, POINTERS)
    if pointer and pointer["datasetId"] != dataset:
        raise ValueError("Unbound or mismatched Garden handoff. Confirm the dataset first")
    if dataset is None:
        return {"mode": "legacy"}
    return {"mode": "garden", "datasetId": dataset, "handoff": pointer}


def prepare(route, action, payload=None, request_key=None):
    """Return a draft for the trusted client. Only Garden can check caller grants."""
    if route["mode"] != "garden":
        raise ValueError("Garden requests require a managed project")
    args = {"datasetId": route["datasetId"]}
    pointer = route.get("handoff") or {}
    if action == "audit":
        if not isinstance(payload, dict) or payload.get("operation") != "audit":
            raise ValueError("Only offline audit payloads are supported")
        check = payload.get("check")
        if check not in ("missing", "evidenceAge", "freshness"):
            raise ValueError("Unknown audit check")
        keys = {"operation", "scope", "fields", "check", "externalRequests", "maxCost"}
        if check != "missing":
            from datetime import date
            keys.update(("policyVersion", "asOf"))
            identifier(payload.get("policyVersion"), "policyVersion")
            as_of = identifier(payload.get("asOf"), "asOf")
            if date.fromisoformat(as_of).isoformat() != as_of:
                raise ValueError("Expected YYYY-MM-DD")
        if (set(payload) != keys or payload["externalRequests"] is not False
                or payload["maxCost"] != {"amount": 0, "currency": "USD"}
                or type(payload["maxCost"]["amount"]) is not int):
            raise ValueError("Require explicit offline access and zero USD with no extra options")
        fields = payload["fields"]
        if not isinstance(fields, list) or not fields:
            raise ValueError("Choose permitted fields")
        for field in fields:
            identifier(field, "field")
        if len(set(fields)) != len(fields):
            raise ValueError("Duplicate fields")
        scope = payload["scope"]
        if not isinstance(scope, dict):
            raise ValueError("Supply one audit scope")
        if scope.get("kind") == "working" and set(scope) == {"kind", "revision", "projection"}:
            if type(scope["revision"]) is not int or scope["revision"] < 1:
                raise ValueError("Invalid revision")
            identifier(scope["projection"], "projection")
        elif (check != "freshness" and scope.get("kind") == "release"
              and set(scope) == {"kind", "releaseId"}):
            identifier(scope["releaseId"], "releaseId")
        else:
            raise ValueError("Invalid audit scope")
        args.update(payload=payload, requestKey=identifier(request_key, "requestKey"))
        tool = "garden_audit"
    elif action == "resume":
        if pointer.get("jobId"):
            args["jobId"] = pointer["jobId"]
            tool = "garden_job"
        elif pointer.get("changeId"):
            args["changeId"] = pointer["changeId"]
            tool = "garden_changes"
        elif pointer.get("operation") == "propose":
            tool = "garden_changes"
        else:
            tool = "garden_job"
    elif action in ("summary", "schema"):
        tool = "garden_" + action
    else:
        raise ValueError("Unsupported Garden action")
    return {"tool": tool, "arguments": args}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("route", "summary", "schema", "resume", "audit"))
    parser.add_argument("--project", type=Path, required=True, help="Trusted project root")
    parser.add_argument("--dataset", help="Explicit managed dataset ID")
    parser.add_argument("--request-key", help="For audit only. Supply audit JSON on stdin")
    args = parser.parse_args()
    if (args.action == "audit") != (args.request_key is not None):
        parser.error("Use --request-key exactly for audit")
    try:
        route = resolve(args.project, args.dataset)
        if args.action == "route":
            output = route
        else:
            body = json.load(sys.stdin, object_pairs_hook=unique_object) if args.action == "audit" else None
            output = prepare(route, args.action, body, args.request_key)
        print(json.dumps(output, ensure_ascii=False))
    except (OSError, ValueError, RecursionError):
        sys.exit("Ptah routing blocked. Check the project binding, handoff and request. Do not switch writers.")


if __name__ == "__main__":
    main()
