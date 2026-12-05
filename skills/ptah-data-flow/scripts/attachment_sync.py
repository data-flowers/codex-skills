"""Replace and verify a single reviewed attachment per targeted Airtable record."""
import argparse
import base64
import json
from pathlib import Path
import tempfile
import time
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlencode
from urllib.request import Request, urlopen

from attachment_media import identify, now_iso, request_bytes, sha256
from ptah_io import atomic_write_text

API_ROOT = "https://api.airtable.com/v0"
CONTENT_ROOT = "https://content.airtable.com/v0"


def request_json(
    url: str,
    token: str,
    *,
    method: str = "GET",
    payload: dict[str, Any] | None = None,
    attempts: int = 5,
    meter=None,
) -> dict[str, Any]:
    body = None if payload is None else json.dumps(payload).encode("utf-8")
    last_error: Exception | None = None
    for attempt in range(attempts):
        if meter:
            meter.request(attempt > 0)
            meter.add(**{method.lower(): 1})
        request = Request(
            url,
            data=body,
            method=method,
            headers={
                "Authorization": f"Bearer {token}",
                "Content-Type": "application/json",
            },
        )
        try:
            with urlopen(request, timeout=90) as response:
                return json.loads(response.read().decode("utf-8"))
        except HTTPError as error:
            if error.code not in {429, 500, 502, 503, 504}:
                raise RuntimeError(
                    f"Airtable {method} failed ({error.code})"
                ) from error
            last_error = error
        except (URLError, TimeoutError) as error:
            last_error = error
        if attempt + 1 < attempts:
            time.sleep(1.5 * (attempt + 1))
    raise RuntimeError(f"Airtable {method} failed: {last_error}")


def fetch_records(args: argparse.Namespace, token: str) -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = []
    offset = ""
    while True:
        query = {"pageSize": "100"}
        if args.view:
            query["view"] = args.view
        if offset:
            query["offset"] = offset
        payload = request_json(
            f"{API_ROOT}/{args.base}/{args.table}?{urlencode(query)}",
            token, meter=getattr(args, "sync_usage", None),
        )
        records.extend(payload.get("records", []))
        offset = str(payload.get("offset", ""))
        if not offset:
            return records


def fetch_record(
    args: argparse.Namespace,
    token: str,
    record_id: str,
) -> dict[str, Any]:
    return request_json(
        f"{API_ROOT}/{args.base}/{args.table}/{record_id}",
        token, meter=getattr(args, "sync_usage", None),
    )


def snapshot(args: argparse.Namespace, record: dict[str, Any]) -> dict[str, Any]:
    fields = dict(record.get("fields", {}))
    fields.pop(args.attachment_field, None)
    for field in args.ignore_field:
        fields.pop(field, None)
    return fields


def signature(item: dict[str, Any]) -> dict[str, Any]:
    return {
        key: item.get(key)
        for key in ("id", "filename", "type", "size", "width", "height")
    }


def is_current(
    args: argparse.Namespace,
    attachments: list[dict[str, Any]],
    image: dict[str, Any],
) -> bool:
    if len(attachments) != 1:
        return False
    item = attachments[0]
    optimized = image["optimized"]
    return (
        item.get("filename") == optimized["filename"]
        and item.get("type") == "image/webp"
        and item.get("size") == optimized["bytes"]
        and int(item.get("width") or 0) <= args.max_dimension
        and int(item.get("height") or 0) <= args.max_dimension
    )


def verify_served_attachment(
    attachment: dict[str, Any],
    image: dict[str, Any],
    *,
    magick: str,
    require_opaque: bool,
    meter=None,
) -> dict[str, Any]:
    url = str(attachment.get("url") or "")
    if not url:
        raise RuntimeError("Airtable attachment is missing its served URL")
    value, content_type = request_bytes(url, meter=meter)
    served_hash = sha256(value)
    optimized = image["optimized"]
    if served_hash != optimized["sha256"]:
        raise RuntimeError(
            "Airtable-served attachment bytes do not match the reviewed "
            f"optimized asset for {image['id']}"
        )
    result = {
        "bytes": len(value),
        "sha256": served_hash,
        "contentType": content_type,
        "matchesReviewedAsset": True,
    }
    thumbnails = attachment.get("thumbnails") or {}
    if not thumbnails:
        raise RuntimeError("Served thumbnails are unavailable")
    result["thumbnails"] = {}
    for size, thumbnail in thumbnails.items():
        thumbnail_url = thumbnail.get("url")
        if not thumbnail_url:
            raise RuntimeError(f"Served thumbnail URL unavailable for {size}")
        thumbnail_value, thumbnail_type = request_bytes(thumbnail_url, meter=meter)
        with tempfile.TemporaryDirectory(prefix="ptah-thumbnail-") as temp_name:
            thumbnail_path = Path(temp_name) / "thumbnail"
            thumbnail_path.write_bytes(thumbnail_value)
            thumbnail_info = identify(magick, thumbnail_path)
        if require_opaque and not thumbnail_info["opaque"]:
            raise RuntimeError(
                "Airtable-served thumbnail retained transparency for a "
                f"contrast-backed asset: {image['id']}"
            )
        result["thumbnails"][size] = {
            **thumbnail_info,
            "bytes": len(thumbnail_value),
            "sha256": sha256(thumbnail_value),
            "contentType": thumbnail_type,
        }
    if "large" in result["thumbnails"]:
        result["thumbnail"] = result["thumbnails"]["large"]
    return result


def replace_one(
    args: argparse.Namespace,
    token: str,
    record: dict[str, Any],
    image: dict[str, Any],
) -> dict[str, Any]:
    record_id = record["id"]
    before = record.get("fields", {}).get(args.attachment_field) or []
    before_ids = {item.get("id") for item in before}
    optimized = image["optimized"]
    path = Path(optimized["path"])
    upload_url = (
        f"{CONTENT_ROOT}/{args.base}/{record_id}/"
        f"{quote(args.attachment_field, safe='')}/uploadAttachment"
    )
    request_json(
        upload_url,
        token,
        method="POST", meter=getattr(args, "sync_usage", None),
        attempts=1,  # An uncertain append may have succeeded; inspect before retrying.
        payload={
            "contentType": "image/webp",
            "file": base64.b64encode(path.read_bytes()).decode("ascii"),
            "filename": optimized["filename"],
        },
    )
    uploaded = fetch_record(args, token, record_id)
    candidates = [
        item
        for item in uploaded.get("fields", {}).get(args.attachment_field) or []
        if item.get("id") not in before_ids
        and item.get("filename") == optimized["filename"]
    ]
    if len(candidates) != 1:
        raise RuntimeError(
            f"Expected one new attachment, found {len(candidates)}"
        )
    candidate = candidates[0]
    uploaded_ids = {item["id"] for item in uploaded["fields"][args.attachment_field]}
    if uploaded_ids != before_ids | {candidate["id"]} or snapshot(args, uploaded) != snapshot(args, record):
        raise RuntimeError(f"Record changed during append; inspect candidate {candidate['id']}")
    try:
        verify_served_attachment(candidate, image, magick=args.magick, require_opaque=args.require_opaque,
                                 meter=getattr(args, "verify_usage", None))
    except Exception as error:
        raise RuntimeError(f"Pending candidate {candidate['id']} failed verification: {error}") from error
    request_json(
        f"{API_ROOT}/{args.base}/{args.table}/{record_id}",
        token,
        method="PATCH", meter=getattr(args, "sync_usage", None),
        payload={
            "fields": {
                args.attachment_field: [{"id": candidates[0]["id"]}]
            }
        },
    )
    final = fetch_record(args, token, record_id)
    final_attachments = (
        final.get("fields", {}).get(args.attachment_field) or []
    )
    if not is_current(args, final_attachments, image) or final_attachments[0]["id"] != candidate["id"]:
        raise RuntimeError(
            f"Final attachment mismatch: "
            f"{[signature(item) for item in final_attachments]}"
        )
    if snapshot(args, record) != snapshot(args, final):
        raise RuntimeError("An unrelated Airtable field changed")
    served = verify_served_attachment(
        final_attachments[0],
        image,
        magick=args.magick,
        require_opaque=args.require_opaque, meter=getattr(args, "verify_usage", None),
    )
    return {
        "id": image["id"],
        "name": image["name"],
        "airtableRecordId": record_id,
        "before": [signature(item) for item in before],
        "after": [signature(item) for item in final_attachments],
        "served": served,
        "status": "replaced",
    }


def unique_targets(records, ids, field):
    by_id = {}
    for record in records:
        key = record.get("fields", {}).get(field)
        if key is None or str(key) not in ids:
            continue
        if not isinstance(key, str) or key in by_id:
            raise ValueError(f"Ambiguous Airtable {field}: {key!r}")
        by_id[key] = record
    if missing := ids - by_id.keys():
        raise ValueError(f"Airtable is missing local ids: {sorted(missing)[:10]}")
    return by_id


def sync(
    args: argparse.Namespace,
    token: str,
    rows: list[dict[str, str]],
    manifest: dict[str, Any],
) -> dict[str, Any]:
    before = fetch_records(args, token)
    local_ids = {row[args.id_field] for row in rows}
    remote_by_id = unique_targets(before, local_ids, args.id_field)

    images = list(manifest["images"])
    if args.only:
        needle = args.only.casefold()
        images = [
            image
            for image in images
            if image["id"] == args.only
            or needle in image["name"].casefold()
        ]
        if len(images) != 1:
            raise RuntimeError(f"--only matched {len(images)} images")

    before_snapshots = {
        record["id"]: snapshot(args, record) for record in before
    }
    results: list[dict[str, Any]] = []
    failures: list[dict[str, str]] = []
    for index, image in enumerate(images, start=1):
        record = remote_by_id[image["id"]]
        attachments = (
            record.get("fields", {}).get(args.attachment_field) or []
        )
        try:
            if not args.force and is_current(args, attachments, image):
                served = verify_served_attachment(
                    attachments[0],
                    image,
                    magick=args.magick,
                    require_opaque=args.require_opaque, meter=getattr(args, "verify_usage", None),
                )
                results.append(
                    {
                        "id": image["id"],
                        "name": image["name"],
                        "airtableRecordId": record["id"],
                        "before": [signature(item) for item in attachments],
                        "after": [signature(item) for item in attachments],
                        "served": served,
                        "status": "already-current",
                    }
                )
            else:
                results.append(replace_one(args, token, record, image))
        except Exception as error:  # noqa: BLE001
            failures.append(
                {
                    "id": image["id"],
                    "name": image["name"],
                    "error": str(error),
                }
            )
            break
        if index % args.progress_every == 0 or index == len(images):
            print(f"Synced {index}/{len(images)} attachments", flush=True)
        if index < len(images):
            time.sleep(0.25)

    after = fetch_records(args, token)
    after_snapshots = {
        record["id"]: snapshot(args, record) for record in after
    }
    preservation_mismatches = [
        record_id
        for record_id, value in before_snapshots.items()
        if value != after_snapshots.get(record_id)
    ]
    after_by_id = unique_targets(after, local_ids, args.id_field)
    attachment_mismatches = []
    for image in images:
        attachments = (
            after_by_id.get(image["id"], {})
            .get("fields", {})
            .get(args.attachment_field)
            or []
        )
        if not is_current(args, attachments, image):
            attachment_mismatches.append(image["id"])

    report = {
        "verifiedAt": now_iso(),
        "baseId": args.base,
        "tableId": args.table,
        "viewId": args.view,
        "attachmentField": args.attachment_field,
        "recordCountBefore": len(before),
        "recordCountAfter": len(after),
        "targetCount": len(images),
        "replacedCount": sum(
            result["status"] == "replaced" for result in results
        ),
        "alreadyCurrentCount": sum(
            result["status"] == "already-current" for result in results
        ),
        "failureCount": len(failures),
        "failures": failures,
        "preservationMismatchCount": len(preservation_mismatches),
        "preservationMismatchRecordIds": preservation_mismatches,
        "attachmentMismatchCount": len(attachment_mismatches),
        "attachmentMismatchIds": attachment_mismatches,
        "results": results,
        "verified": (
            len(before) == len(after)
            and not failures
            and not preservation_mismatches
            and not attachment_mismatches
        ),
    }
    args.report.parent.mkdir(parents=True, exist_ok=True)
    atomic_write_text(args.report, json.dumps(report, ensure_ascii=False, indent=2) + "\n")
    return report
