"""Image inspection and transport shared by attachment preparation and verification."""
import hashlib
from datetime import datetime, timezone
from pathlib import Path
import subprocess
import time
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

USER_AGENT = "PtahAttachmentOptimizer/1.0"


def now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def sha256(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def request_bytes(url: str, attempts: int = 4, meter=None) -> tuple[bytes, str]:
    last_error: Exception | None = None
    for attempt in range(attempts):
        try:
            if meter:
                meter.request(attempt > 0)
            request = Request(url, headers={"User-Agent": USER_AGENT})
            with urlopen(request, timeout=60) as response:
                value = response.read()
                if not value:
                    raise RuntimeError("empty response")
                if meter:
                    meter.add(downloaded_bytes=len(value))
                return value, response.headers.get_content_type()
        except (HTTPError, URLError, TimeoutError, RuntimeError) as error:
            last_error = error
            if attempt + 1 < attempts:
                time.sleep(1.5 * (attempt + 1))
    raise RuntimeError(f"Image fetch failed after {attempts} attempts ({type(last_error).__name__})")


def identify(magick: str, path: Path, frame: int = 0) -> dict[str, Any]:
    result = subprocess.run(
        [
            magick,
            "identify",
            "-format",
            "%m|%w|%h|%[opaque]|%[channels]",
            f"{path}[{frame}]",
        ],
        check=True,
        capture_output=True,
        text=True,
    )
    image_format, width, height, opaque, channels = result.stdout.strip().split("|")
    return {
        "format": image_format,
        "width": int(width),
        "height": int(height),
        "opaque": opaque.casefold() == "true",
        "channels": channels.strip(),
    }
