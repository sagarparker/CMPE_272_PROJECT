"""Checksum-verified download of the curated evaluation manifest."""

import argparse
import hashlib
import json
import re
import time
import urllib.request
from pathlib import Path
from urllib.parse import urlparse

from mediamesh_ml.jpeg_integrity import jpeg_content_sha256

USER_AGENT = "MediaMesh/0.1 (CMPE272 educational local retrieval evaluation)"


def read_manifest(path: Path) -> list[dict]:
    items = json.loads(path.read_text())["items"]
    if len({item["id"] for item in items}) != len(items):
        raise ValueError("Duplicate sample IDs")
    for item in items:
        if Path(item["filename"]).name != item["filename"]:
            raise ValueError("Sample filenames must be basenames")
        url = urlparse(item["download_url"])
        wikimedia = url.hostname in {"upload.wikimedia.org", "thumb.wikimedia.org"}
        nps = url.hostname == "www.nps.gov" and url.path.startswith("/nps-audiovideo/")
        if url.scheme != "https" or not (wikimedia or nps):
            raise ValueError("Expected an approved Wikimedia or NPS HTTPS media URL")
    return items


IMAGE_COUNTS = (20, 50, 100, 500)


def select_images(items: list[dict], count: int) -> list[dict]:
    """Stable, nested subsets spread across domains, without demo videos."""
    if count not in IMAGE_COUNTS:
        raise ValueError("Image count must be 20, 50, 100 or 500")
    groups = {}
    for item in items:
        if item.get("mediaType", "image") == "image":
            groups.setdefault(item["domain"], []).append(item)
    ordered = []
    for index in range(max((len(group) for group in groups.values()), default=0)):
        ordered.extend(group[index] for group in groups.values() if index < len(group))
    if len(ordered) < count:
        raise ValueError(f"Manifest has only {len(ordered)} images; requested {count}")
    return ordered[:count]


def download(item: dict, directory: Path) -> Path:
    expected = item.get("sha256")
    alternates = item.get("sha256_alternates", [])
    if not isinstance(alternates, list):
        raise ValueError("SHA-256 alternates must be an array")
    accepted = [expected, *alternates]
    if any(
        not isinstance(value, str) or not re.fullmatch(r"[0-9a-f]{64}", value) for value in accepted
    ):
        raise ValueError("Manifest must contain pinned SHA-256 values")
    jpeg_pin = item.get("jpeg_content_sha256")
    if jpeg_pin is not None and (
        not isinstance(jpeg_pin, str) or not re.fullmatch(r"[0-9a-f]{64}", jpeg_pin)
    ):
        raise ValueError("Manifest must contain a pinned JPEG content SHA-256")

    def verified(content):
        return hashlib.sha256(content).hexdigest() in accepted or (
            jpeg_pin is not None and jpeg_content_sha256(content) == jpeg_pin
        )

    path = directory / item["filename"]
    if path.exists() and verified(path.read_bytes()):
        return path
    request = urllib.request.Request(item["download_url"], headers={"User-Agent": USER_AGENT})
    for attempt in range(3):
        try:
            with urllib.request.urlopen(request, timeout=45) as response:
                content = response.read(20_000_001)
            if len(content) > 20_000_000:
                raise ValueError("Sample exceeds 20 MB download bound")
            if not verified(content):
                raise ValueError(f"Checksum mismatch for {item['id']}; do not silently refresh")
            temporary = path.with_suffix(".part")
            temporary.write_bytes(content)
            temporary.replace(path)
            return path
        except OSError:
            if attempt == 2:
                raise
            time.sleep(5 * (attempt + 1))
    raise RuntimeError("Unreachable")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", type=Path, default=Path("evaluation/manifest.json"))
    parser.add_argument("--directory", type=Path, default=Path("/data/media"))
    parser.add_argument("--images", type=int, choices=IMAGE_COUNTS)
    args = parser.parse_args()
    args.directory.mkdir(parents=True, exist_ok=True)
    items = read_manifest(args.manifest)
    if args.images is not None:
        items = select_images(items, args.images)
    for item in items:
        print(download(item, args.directory), flush=True)


if __name__ == "__main__":
    main()
