#!/usr/bin/env python3
"""Optimize Ptah CSV image sources and safely replace Airtable attachments."""
import argparse
import json
import os
from pathlib import Path
import shutil
import sys

from attachment_media import sha256
from attachment_prepare import prepare, reuse_manifest
from attachment_sync import sync
from ptah_io import load_csv
from stage_receipt import StageUsage, save_receipt


def load_env(path: Path) -> None:
    if not path.exists():
        return
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip("\"'"))


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Optimize Ptah CSV image sources and optionally replace only the "
            "matching Airtable attachment fields."
        )
    )
    parser.add_argument("--input", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--report", type=Path)
    parser.add_argument("--source-root", type=Path, default=Path.cwd())
    parser.add_argument("--id-field", default="Id")
    parser.add_argument("--name-field", default="Name")
    parser.add_argument("--source-field", default="Logo")
    parser.add_argument("--attachment-field", default="Logo")
    parser.add_argument("--max-dimension", type=int, default=256)
    parser.add_argument("--quality", type=int, default=84)
    parser.add_argument(
        "--require-opaque",
        action="store_true",
        help=(
            "Fail preparation or manifest reuse when an optimized image retains "
            "transparency; use for contrast-backed white or translucent marks."
        ),
    )
    parser.add_argument("--workers", type=int, default=6)
    parser.add_argument("--progress-every", type=int, default=25)
    parser.add_argument("--magick", default=shutil.which("magick") or "")
    parser.add_argument("--reuse-manifest", action="store_true")
    parser.add_argument("--refresh-remote-sources", action="store_true", help="Refetch remote sources even when their URL is unchanged")
    parser.add_argument("--execute", action="store_true")
    selection = parser.add_mutually_exclusive_group()
    selection.add_argument("--only", default="", help="Prepare all sources and pilot one remote replacement")
    selection.add_argument("--only-id", help="Prepare and optionally replace one exact stable id")
    parser.add_argument("--receipt-dir", type=Path)
    parser.add_argument("--force", action="store_true")
    parser.add_argument("--base", default="")
    parser.add_argument("--table", default="")
    parser.add_argument("--view", default="")
    parser.add_argument("--token-env", default="AIRTABLE_TOKEN")
    parser.add_argument("--env-file", type=Path, default=Path(".env"))
    parser.add_argument(
        "--ignore-field",
        action="append",
        default=["Updated At"],
        help="Field excluded from preservation comparison; repeat as needed.",
    )
    args = parser.parse_args()
    if not args.magick:
        parser.error("ImageMagick 'magick' was not found")
    if not 64 <= args.max_dimension <= 4096:
        parser.error("--max-dimension must be between 64 and 4096")
    if not 1 <= args.quality <= 100:
        parser.error("--quality must be between 1 and 100")
    if not 1 <= args.workers <= 12:
        parser.error("--workers must be between 1 and 12")
    if args.progress_every < 1:
        parser.error("--progress-every must be at least 1")
    if args.only and not args.execute:
        parser.error("--only requires --execute")
    if args.execute and (not args.base or not args.table):
        parser.error("--execute requires --base and --table")
    args.input = args.input.resolve()
    args.output_dir = args.output_dir.resolve()
    args.manifest = args.manifest.resolve()
    if args.only_id is not None:
        full_manifest = args.manifest
        key = sha256(args.only_id.encode())[:16]
        args.manifest = full_manifest.with_name(f"{full_manifest.stem}.id-{key}{full_manifest.suffix}")
        args.reuse_from = args.manifest if args.manifest.exists() else full_manifest
    args.source_root = args.source_root.resolve()
    args.report = (
        args.report.resolve()
        if args.report
        else args.manifest.with_name(
            f"{args.manifest.stem}.airtable-verification.json"
        )
    )
    args.receipt_dir = args.receipt_dir or args.manifest.parent / "ptah-receipts"
    return args


def run(args) -> int:
    _, rows = load_csv(args.input)
    required = {args.id_field, args.name_field, args.source_field}
    if not rows or not required.issubset(rows[0]):
        raise SystemExit(
            f"Input must contain {sorted(required)} and at least one row"
        )
    ids = [row[args.id_field] for row in rows]
    if any(not value.strip() for value in ids) or len(ids) != len(set(ids)):
        raise SystemExit("Input ids must be nonblank and unique")

    if args.only_id is not None:
        rows = [row for row in rows if row[args.id_field] == args.only_id and row[args.source_field].strip()]
        if len(rows) != 1:
            raise ValueError("--only-id requires exactly one row with a source")

    manifest = (
        reuse_manifest(args, rows)
        if args.reuse_manifest
        else prepare(args, rows)
    )
    args.source_usage.cache_hits = manifest["reusedCount"]
    args.source_usage.accepted = manifest["processedCount"]
    args.source_usage.add(transformed=manifest["processedCount"] - manifest["reusedCount"],
                          optimized_bytes=manifest["optimizedBytes"])
    summary = {
        key: manifest[key]
        for key in (
            "sourceCount",
            "processedCount",
            "errorCount",
            "originalBytes",
            "optimizedBytes",
            "savedBytes",
            "compressionPercent",
        )
    }
    print(json.dumps(summary, indent=2))
    if manifest["errorCount"]:
        return 1
    if not args.execute:
        return 0

    load_env(args.env_file)
    token = os.environ.get(args.token_env, "")
    if not token:
        raise SystemExit(
            f"{args.token_env} is missing from the environment or {args.env_file}"
        )
    report = sync(args, token, rows, manifest)
    args.sync_usage.accepted = report["replacedCount"]
    args.verify_usage.accepted = len(report["results"])
    print(
        json.dumps(
            {key: value for key, value in report.items() if key != "results"},
            indent=2,
        )
    )
    return 0 if report["verified"] else 1


def main() -> int:
    args = parse_args()
    args.source_usage = StageUsage("logo preparation", "image sources", "fetch and transform")
    args.sync_usage = StageUsage("logo publication", "airtable", "sync attachments")
    args.verify_usage = StageUsage("logo verification", "airtable CDN", "read served artwork")
    code = 1
    try:
        code = run(args)
        return code
    finally:
        stages = [args.source_usage]
        if args.execute:
            stages += [args.sync_usage, args.verify_usage]
        receipt = save_receipt(args.receipt_dir, stages, "failed" if code else "complete")
        print("Stage receipt", receipt, file=sys.stderr)


if __name__ == "__main__":
    raise SystemExit(main())
