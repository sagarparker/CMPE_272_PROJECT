"""Pin JPEG image data while ignoring EXIF fields except display orientation.

Quantization/Huffman tables, compressed scans, ICC profiles and non-EXIF metadata
remain byte-pinned. This is not a perceptual hash and never accepts changed pixels.
"""

import hashlib

DOMAIN = b"mediamesh-jpeg-exif-v1\0"


def _orientation(exif: bytes) -> int:
    tiff = exif[6:]
    if tiff[:2] not in (b"II", b"MM"):
        raise ValueError("Invalid TIFF byte order")
    order = "little" if tiff[:2] == b"II" else "big"

    def number(offset, length):
        if offset < 0 or offset + length > len(tiff):
            raise ValueError("Truncated EXIF")
        return int.from_bytes(tiff[offset : offset + length], order)

    if number(2, 2) != 42:
        raise ValueError("Invalid TIFF header")
    offset = number(4, 4)
    if offset < 8:
        raise ValueError("Invalid EXIF directory")
    count = number(offset, 2)
    if offset + 2 + count * 12 > len(tiff):
        raise ValueError("Truncated EXIF directory")
    orientation = 1
    found = False
    for index in range(count):
        entry = offset + 2 + index * 12
        if number(entry, 2) == 0x112:
            if found or number(entry + 2, 2) != 3 or number(entry + 4, 4) != 1:
                raise ValueError("Invalid orientation entry")
            orientation = number(entry + 8, 2)
            if not 1 <= orientation <= 8:
                raise ValueError("Invalid orientation")
            found = True
    return orientation


def jpeg_content_sha256(content: bytes) -> str | None:
    if not content.startswith(b"\xff\xd8") or not content.endswith(b"\xff\xd9"):
        return None
    retained = bytearray(content[:2])
    position = 2
    orientation = 1
    seen_exif = False
    try:
        while position < len(content):
            start = position
            if content[position] != 0xFF:
                return None
            while position < len(content) and content[position] == 0xFF:
                position += 1
            if position + 3 > len(content):
                return None
            marker = content[position]
            position += 1
            if marker in (0, 1, 0xD8, 0xD9) or 0xD0 <= marker <= 0xD7:
                return None
            size = int.from_bytes(content[position : position + 2], "big")
            end = position + size
            if size < 2 or end > len(content):
                return None
            if marker == 0xDA:
                retained.extend(content[start:])
                return hashlib.sha256(DOMAIN + bytes([orientation]) + retained).hexdigest()
            payload = content[position + 2 : end]
            if marker == 0xE1 and payload.startswith(b"Exif\0\0"):
                current = _orientation(payload)
                if seen_exif and current != orientation:
                    return None
                orientation = current
                seen_exif = True
            else:
                retained.extend(content[start:end])
            position = end
    except (IndexError, ValueError):
        return None
    return None
