import hashlib
import struct

import pytest

from mediamesh_ml.jpeg_integrity import jpeg_content_sha256


def jpeg(
    metadata=b"producer-a", orientation=1, pixels=b"encoded-pixels", icc=b"ICC_PROFILE\0profile"
):
    def segment(marker, payload):
        return bytes([255, marker]) + struct.pack(">H", len(payload) + 2) + payload

    tiff = b"II*\0" + struct.pack("<I", 8) + struct.pack("<H", 1)
    tiff += struct.pack("<HHI", 0x112, 3, 1) + struct.pack("<H", orientation) + b"\0\0" + b"\0" * 4
    exif = segment(0xE1, b"Exif\0\0" + tiff + metadata)
    return (
        b"\xff\xd8"
        + exif
        + segment(0xE2, icc)
        + segment(0xDB, b"table")
        + segment(0xDA, b"\x01\x01\x00\x00\x3f\x00")
        + pixels
        + b"\xff\xd9"
    )


def test_exif_metadata_changes_do_not_change_image_content_pin():
    first, second = jpeg(), jpeg(metadata=b"a-different-producer-and-size")
    assert hashlib.sha256(first).digest() != hashlib.sha256(second).digest()
    assert jpeg_content_sha256(first) == jpeg_content_sha256(second)
    assert jpeg_content_sha256(first) is not None


@pytest.mark.parametrize(
    "change", [{"orientation": 6}, {"pixels": b"changed-pixels"}, {"icc": b"ICC_PROFILE\0changed"}]
)
def test_image_orientation_and_color_profile_remain_pinned(change):
    assert jpeg_content_sha256(jpeg()) != jpeg_content_sha256(jpeg(**change))


@pytest.mark.parametrize(
    "content",
    [
        b"not jpeg",
        b"\xff\xd8\xff\xe1\xff\xff\xff\xd9",
        b"\xff\xd8\xff\xd9",
        b"\xff\xd8\xff\xe1\x00\x01\xff\xd9",
    ],
)
def test_malformed_jpeg_is_rejected(content):
    assert jpeg_content_sha256(content) is None


def test_invalid_exif_orientation_fails_closed():
    assert jpeg_content_sha256(jpeg(orientation=9)) is None
