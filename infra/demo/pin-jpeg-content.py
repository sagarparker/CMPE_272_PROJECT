#!/usr/bin/env python3
"""Audit the seed collection and pin EXIF-independent hashes only from trusted bytes.

No Azure access. Downloads public source images locally. Unknown whole-file
checksums are reported, never automatically trusted. Default is a dry run.
"""

import argparse
import hashlib
import json
import re
import sys
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "ml-service/src"))
from mediamesh_ml.jpeg_integrity import jpeg_content_sha256  # noqa: E402


def audit(item, directory):
    path = directory / item["filename"]
    accepted = {item["sha256"], *item.get("sha256_alternates", [])}
    try:
        if path.exists() and hashlib.sha256(path.read_bytes()).hexdigest() in accepted:
            content = path.read_bytes()
        else:
            error = None
            for attempt in range(3):
                try:
                    request = urllib.request.Request(
                        item["download_url"],
                        headers={"User-Agent": "MediaMesh/0.1 (CMPE272 educational demo seed)"},
                    )
                    with urllib.request.urlopen(request, timeout=30) as response:
                        content = response.read(20_000_001)
                    if len(content) > 20_000_000:
                        raise ValueError("Image exceeds 20 MB")
                    if hashlib.sha256(content).hexdigest() not in accepted:
                        raise ValueError("Unknown source checksum; review required")
                    path.write_bytes(content)
                    break
                except OSError as exc:
                    error = exc
                    if attempt == 2:
                        raise
                    delay = 30 if getattr(exc, "code", None) == 429 else 2 * (attempt + 1)
                    time.sleep(delay)
            else:
                raise error
        digest = jpeg_content_sha256(content)
        if digest is None:
            raise ValueError("Unsupported or malformed JPEG/EXIF")
        return item["id"], digest, None
    except (OSError, ValueError) as exc:
        return item["id"], None, str(exc)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--manifest", type=Path, default=ROOT / "ml-service/evaluation/demo-manifest.json"
    )
    parser.add_argument("--cache", type=Path, required=True)
    parser.add_argument(
        "--write",
        action="store_true",
        help="Add verified content pins; refuses any incomplete audit",
    )
    args = parser.parse_args()
    args.cache.mkdir(parents=True, exist_ok=True)
    manifest = json.loads(args.manifest.read_text())
    items = [i for i in manifest["items"] if i.get("mediaType", "image") == "image"]
    results = []
    with ThreadPoolExecutor(max_workers=3) as pool:
        for index, result in enumerate(pool.map(lambda item: audit(item, args.cache), items), 1):
            results.append(result)
            print(f"[{index}/{len(items)}] {result[0]}: {result[2] or 'verified'}", flush=True)
    failures = [r for r in results if r[2]]
    Path(str(args.cache) + ".audit.json").write_text(json.dumps(results, indent=2))
    if failures:
        print(f"{len(failures)} images require review; manifest unchanged.", file=sys.stderr)
        return 1
    if args.write:
        pins = {identifier: digest for identifier, digest, _ in results}
        # Preserve canonical byte checksums, order, formatting and all existing asset IDs.
        source = args.manifest.read_text()
        for item in items:
            if item.get("jpeg_content_sha256"):
                if item["jpeg_content_sha256"] != pins[item["id"]]:
                    raise ValueError("Existing content pin changed; review required")
                continue
            pattern = re.compile(
                r'("id": "' + re.escape(item["id"]) + r'",.*?"sha256": "[0-9a-f]{64}")(,?)',
                re.DOTALL,
            )
            source, matched = pattern.subn(
                lambda match, identifier=item["id"]: (
                    match.group(1)
                    + ',\n      "jpeg_content_sha256": "'
                    + pins[identifier]
                    + '"'
                    + match.group(2)
                ),
                source,
                count=1,
            )
            if matched != 1:
                raise ValueError("Could not locate the manifest entry for " + item["id"])
        updated = json.loads(source)
        if any(
            not i.get("jpeg_content_sha256")
            for i in updated["items"]
            if i.get("mediaType", "image") == "image"
        ):
            raise ValueError("Content checksum coverage is incomplete; manifest unchanged")
        args.manifest.write_text(source)
    print(f"Verified {len(items)} images. Canonical checksums unchanged.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
