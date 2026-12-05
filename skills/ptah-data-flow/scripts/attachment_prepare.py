"""Acquire and transform source artwork and validate reusable manifest entries."""
import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
import json
import mimetypes
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
from typing import Any
from urllib.parse import urlparse

from attachment_media import identify, now_iso, request_bytes, sha256
from ptah_io import atomic_write_text


def slugify(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", value.lower()).strip("-")[:56] or "image"


def select_ico_frame(magick: str, path: Path, target_size: int) -> int:
    result = subprocess.run(
        [
            magick,
            "identify",
            "-format",
            "%p|%w|%h\n",
            str(path),
        ],
        check=True,
        capture_output=True,
        text=True,
    )
    frames: list[tuple[int, int, int]] = []
    for line in result.stdout.splitlines():
        scene, width, height = line.split("|")
        frames.append((int(scene), int(width), int(height)))
    if not frames:
        raise RuntimeError("ICO source contains no decodable frames")
    sufficient = [frame for frame in frames if max(frame[1], frame[2]) >= target_size]
    if sufficient:
        selected = min(
            sufficient,
            key=lambda frame: (max(frame[1], frame[2]), frame[1] * frame[2]),
        )
    else:
        selected = max(
            frames,
            key=lambda frame: (max(frame[1], frame[2]), frame[1] * frame[2]),
        )
    return selected[0]


def rasterize_svg(source: Path, output: Path, target_size: int) -> str:
    raster_size = min(target_size * 2, 1024)
    rsvg_convert = shutil.which("rsvg-convert")
    if rsvg_convert:
        subprocess.run(
            [
                rsvg_convert,
                "--keep-aspect-ratio",
                "--width",
                str(raster_size),
                "--height",
                str(raster_size),
                "--output",
                str(output),
                str(source),
            ],
            check=True,
            capture_output=True,
        )
        return "rsvg-convert"
    inkscape = shutil.which("inkscape")
    if inkscape:
        subprocess.run(
            [
                inkscape,
                str(source),
                f"--export-filename={output}",
                f"--export-width={raster_size}",
            ],
            check=True,
            capture_output=True,
        )
        return "inkscape"
    raise RuntimeError(
        "SVG source requires local rasterization before upload; install "
        "rsvg-convert or Inkscape"
    )


def source_bytes(source: str, source_root: Path, meter=None) -> tuple[bytes, str]:
    if source.startswith(("https://", "http://")):
        return request_bytes(source, meter=meter)
    path = Path(source)
    if not path.is_absolute():
        path = source_root / path
    value = path.read_bytes()
    return value, mimetypes.guess_type(path.name)[0] or "application/octet-stream"


def unsupported_source_suffix(source: str, content_type: str) -> str:
    by_content_type = {
        "image/svg+xml": ".svg",
        "image/vnd.microsoft.icon": ".ico",
        "image/x-icon": ".ico",
    }
    if content_type in by_content_type:
        return by_content_type[content_type]
    suffix = Path(urlparse(source).path).suffix.casefold()
    return suffix if suffix in {".svg", ".svgz", ".ico"} else ""


def source_identity(source):
    try:
        parsed = urlparse(source)
    except ValueError:
        return {"source": "[invalid remote URL]", "sourceFingerprint": sha256(source.encode())}
    if parsed.scheme in {"http", "https"}:
        return {"source": f"{parsed.scheme}://{parsed.hostname}", "sourceFingerprint": sha256(source.encode())}
    return {"source": source}


def optimize_one(
    row: dict[str, str],
    *,
    id_field: str,
    name_field: str,
    source_field: str,
    source_root: Path,
    output_dir: Path,
    temp_dir: Path,
    magick: str,
    max_dimension: int,
    quality: int,
    require_opaque: bool,
    meter=None,
) -> dict[str, Any]:
    stable_id = row[id_field]
    name = row.get(name_field, "").strip() or stable_id
    source = row[source_field].strip()
    original, content_type = source_bytes(source, source_root, meter)
    source_hash = sha256(original)
    source_suffix = unsupported_source_suffix(source, content_type)
    asset_key = f"{slugify(stable_id)}-{sha256(stable_id.encode())[:12]}"
    input_path = temp_dir / (
        f"{asset_key}-{source_hash[:12]}.source{source_suffix}"
    )
    input_path.write_bytes(original)
    svg_source = source_suffix in {".svg", ".svgz"} or content_type == "image/svg+xml"
    conversion_tool: str | None = None
    if svg_source:
        rasterized_svg = input_path.with_suffix(".rasterized.png")
        conversion_tool = rasterize_svg(input_path, rasterized_svg, max_dimension)
        source_format = "SVG"
        rasterized_info = identify(magick, rasterized_svg)
        original_info = {
            **rasterized_info,
            "format": "SVG",
            "rasterizedFormat": rasterized_info["format"],
        }
        source_selector = f"{rasterized_svg}[0]"
        source_frame = 0
    else:
        original_info = identify(magick, input_path)
        source_format = str(original_info["format"]).upper()
        source_frame = (
            select_ico_frame(magick, input_path, max_dimension)
            if source_format == "ICO"
            else 0
        )
        source_selector = f"{input_path}[{source_frame}]"
        if source_format == "ICO":
            conversion_tool = "ImageMagick"
            original_info = identify(magick, input_path, source_frame)
    conversion_required = source_format in {"SVG", "SVGZ", "ICO"} or content_type in {
        "image/svg+xml",
        "image/vnd.microsoft.icon",
        "image/x-icon",
    }
    filename = (
        f"{slugify(stable_id)}-{slugify(name)}-{source_hash[:12]}.webp"
    )
    output_path = output_dir / filename
    subprocess.run(
        [
            magick,
            source_selector,
            "-auto-orient",
            "-colorspace",
            "sRGB",
            "-resize",
            f"{max_dimension}x{max_dimension}>",
            "-strip",
            "-quality",
            str(quality),
            "-define",
            "webp:method=6",
            output_path,
        ],
        check=True,
        capture_output=True,
    )
    optimized = output_path.read_bytes()
    optimized_info = identify(magick, output_path)
    if optimized_info["format"].upper() != "WEBP":
        raise RuntimeError("ImageMagick output is not WebP")
    if max(optimized_info["width"], optimized_info["height"]) > max_dimension:
        raise RuntimeError("ImageMagick output exceeds the configured maximum")
    if require_opaque and not optimized_info["opaque"]:
        raise RuntimeError(
            "Optimized image is not fully opaque; composite the mark onto a "
            "contrast-safe background before publishing"
        )
    return {
        "id": stable_id,
        "name": name,
        **source_identity(source),
        "sourceContentType": content_type,
        "sourceConversion": {
            "required": conversion_required,
            "sourceFormat": source_format,
            "selectedFrame": source_frame,
            "outputFormat": "WEBP",
            "tool": conversion_tool,
        },
        "original": {
            **original_info,
            "bytes": len(original),
            "sha256": source_hash,
        },
        "optimized": {
            **optimized_info,
            "contentType": "image/webp",
            "bytes": len(optimized),
            "sha256": sha256(optimized),
            "filename": filename,
            "path": str(output_path.resolve()),
        },
        "savedBytes": len(original) - len(optimized),
        "compressionPercent": round(
            (1 - len(optimized) / len(original)) * 100,
            2,
        ),
    }


def prepare(args: argparse.Namespace, rows: list[dict[str, str]], reusable=None) -> dict[str, Any]:
    args.output_dir.mkdir(parents=True, exist_ok=True)
    results: list[dict[str, Any]] = list(reusable or [])
    reused_ids = {image["id"] for image in results}
    all_targets = [row for row in rows if row.get(args.source_field, "").strip()]
    targets = [row for row in all_targets if row[args.id_field] not in reused_ids]
    errors: list[dict[str, str]] = []
    with tempfile.TemporaryDirectory(prefix="ptah-images-") as temp_name:
        temp_dir = Path(temp_name)
        with ThreadPoolExecutor(max_workers=args.workers) as executor:
            futures = {
                executor.submit(
                    optimize_one,
                    row,
                    id_field=args.id_field,
                    name_field=args.name_field,
                    source_field=args.source_field,
                    source_root=args.source_root,
                    output_dir=args.output_dir,
                    temp_dir=temp_dir,
                    magick=args.magick,
                    max_dimension=args.max_dimension,
                    quality=args.quality,
                    require_opaque=args.require_opaque,
                    meter=getattr(args, "source_usage", None),
                ): row
                for row in targets
            }
            for index, future in enumerate(as_completed(futures), start=1):
                row = futures[future]
                try:
                    results.append(future.result())
                except Exception as error:  # noqa: BLE001
                    errors.append(
                        {
                            "id": row.get(args.id_field, ""),
                            "name": row.get(args.name_field, ""),
                            **source_identity(row[args.source_field].strip()),
                            "error": type(error).__name__ if row[args.source_field].strip().lower().startswith(("http:", "https:")) else str(error),
                        }
                    )
                if index % args.progress_every == 0 or index == len(targets):
                    print(f"Prepared {index}/{len(targets)} images", flush=True)
    results.sort(key=lambda item: item["id"])
    original_bytes = sum(item["original"]["bytes"] for item in results)
    optimized_bytes = sum(item["optimized"]["bytes"] for item in results)
    manifest = {
        "generatedAt": now_iso(),
        "input": str(args.input.resolve()),
        "imageMagick": subprocess.run(
            [args.magick, "-version"],
            check=True,
            capture_output=True,
            text=True,
        ).stdout.splitlines()[0],
        "policy": {
            "maximumWidth": args.max_dimension,
            "maximumHeight": args.max_dimension,
            "format": "WebP",
            "quality": args.quality,
            "autoOrient": True,
            "stripMetadata": True,
            "preserveAspectRatio": True,
            "upscale": False,
            "requireOpaque": args.require_opaque,
        },
        "sourceCount": len(all_targets),
        "reusedCount": len(reused_ids),
        "processedCount": len(results),
        "errorCount": len(errors),
        "errors": errors,
        "originalBytes": original_bytes,
        "optimizedBytes": optimized_bytes,
        "savedBytes": original_bytes - optimized_bytes,
        "compressionPercent": round(
            (1 - optimized_bytes / original_bytes) * 100,
            2,
        )
        if original_bytes
        else 0,
        "images": results,
    }
    args.manifest.parent.mkdir(parents=True, exist_ok=True)
    atomic_write_text(args.manifest, json.dumps(manifest, ensure_ascii=False, indent=2) + "\n")
    return manifest


def reuse_manifest(
    args: argparse.Namespace,
    rows: list[dict[str, str]],
) -> dict[str, Any]:
    manifest = json.loads(getattr(args, "reuse_from", args.manifest).read_text(encoding="utf-8"))
    images = manifest.get("images", [])
    by_id = {image["id"]: image for image in images}
    if len(by_id) != len(images):
        raise ValueError("Manifest contains duplicate ids")
    expected_policy = {"maximumWidth": args.max_dimension, "maximumHeight": args.max_dimension,
                       "quality": args.quality, "requireOpaque": args.require_opaque,
                       "format": "WebP", "autoOrient": True, "stripMetadata": True,
                       "preserveAspectRatio": True, "upscale": False}
    policy_matches = all(manifest.get("policy", {}).get(key) == value for key, value in expected_policy.items())
    reusable = []
    for row in rows:
        source = row.get(args.source_field, "").strip()
        image = by_id.get(row[args.id_field])
        if not source or not image or not policy_matches:
            continue
        identity = source_identity(source)
        if image.get("sourceFingerprint"):
            same_source = image["sourceFingerprint"] == identity.get("sourceFingerprint")
        else:
            same_source = image.get("source") == source
        if not same_source:
            continue
        if urlparse(source).scheme in {"http", "https"}:
            if args.refresh_remote_sources:
                continue
        else:
            local_path = Path(source)
            if not local_path.is_absolute():
                local_path = args.source_root / local_path
            if not local_path.is_file() or sha256(local_path.read_bytes()) != image.get("original", {}).get("sha256"):
                continue
        try:
            path = Path(image["optimized"]["path"])
            value = path.read_bytes()
            if len(value) != image["optimized"]["bytes"] or sha256(value) != image["optimized"]["sha256"]:
                continue
            info = identify(args.magick, path)
            if (info["format"].upper() != "WEBP" or max(info["width"], info["height"]) > args.max_dimension
                    or (args.require_opaque and not info["opaque"])):
                continue
        except (OSError, KeyError, RuntimeError, subprocess.SubprocessError):
            continue
        reusable.append({**image, **identity})
    return prepare(args, rows, reusable=reusable)
