#!/usr/bin/env python3
"""Inspect a saved viewer response and preview its first frame on white and black."""
import argparse
import hashlib
import json
from pathlib import Path
import subprocess

from build_contrast_logo_card import build_qa


def inspect_served_logo(source: Path, preview: Path, thumbnail: int) -> dict:
    if thumbnail <= 0:
        raise ValueError("Thumbnail size must be positive")
    if preview.resolve() == source.resolve() or (preview.exists() and source.exists() and preview.samefile(source)):
        raise ValueError("Choose a preview path distinct from the captured image")
    if preview.suffix.lower() != ".png":
        raise ValueError("The preview must have a .png extension")
    report = {"qaOutput": None}
    try:
        captured = source.read_bytes()
    except OSError:
        return {**report, "status": "unverified"}
    report.update(bytes=len(captured), sha256=hashlib.sha256(captured).hexdigest())
    if not captured:
        return {**report, "status": "empty-response"}
    frame = f"{source.resolve()}[0]"
    # Decode the alpha plane, including an opaque plane for inputs without alpha.
    result = subprocess.run(
        ["magick", frame, "-alpha", "set", "-alpha", "extract", "-format",
         "%w %h %[fx:maxima>0]", "info:"], capture_output=True, text=True,
    )
    if result.returncode:
        return {**report, "status": "decode-failure"}
    width, height, visible = map(int, result.stdout.split())
    report.update(width=width, height=height, hasVisiblePixels=bool(visible))
    if (width, height) == (1, 1):
        return {**report, "status": "one-pixel-placeholder"}
    if not visible:
        return {**report, "status": "fully-transparent"}
    build_qa("magick", source.resolve(), preview, max(thumbnail, min(320, max(width, height))), thumbnail)
    return {**report, "status": "visual-review", "thumbnailSize": thumbnail, "qaOutput": str(preview)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, required=True)
    parser.add_argument("--qa-output", type=Path, required=True)
    parser.add_argument("--thumbnail-size", type=int, default=36)
    args = parser.parse_args()
    try:
        report = inspect_served_logo(args.input, args.qa_output, args.thumbnail_size)
    except (ValueError, OSError, subprocess.CalledProcessError) as error:
        parser.exit(1, f"{error}\n")
    print(json.dumps(report))


if __name__ == "__main__":
    main()
