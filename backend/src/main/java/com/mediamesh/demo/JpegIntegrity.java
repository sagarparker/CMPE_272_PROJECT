package com.mediamesh.demo;

import java.io.ByteArrayOutputStream;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.security.NoSuchAlgorithmException;
import java.util.HexFormat;
import java.util.Optional;

/** Byte-pin JPEG data, retaining ICC/XMP and EXIF orientation, ignoring other EXIF fields. */
final class JpegIntegrity {
    private JpegIntegrity() {}
    private static final byte[] DOMAIN = "mediamesh-jpeg-exif-v1\0".getBytes(StandardCharsets.UTF_8);

    static String sha256(byte[] content) {
        try {
            return HexFormat.of().formatHex(MessageDigest.getInstance("SHA-256").digest(content));
        } catch (NoSuchAlgorithmException e) {
            throw new IllegalStateException(e);
        }
    }

    static Optional<String> contentSha256(byte[] data) {
        if (data.length < 4 || u(data[0]) != 255 || u(data[1]) != 216
                || u(data[data.length - 2]) != 255 || u(data[data.length - 1]) != 217) return Optional.empty();
        var retained = new ByteArrayOutputStream();
        retained.write(data, 0, 2);
        int position = 2, orientation = 1;
        boolean seenExif = false;
        try {
            while (position < data.length) {
                int start = position;
                if (u(data[position]) != 255) return Optional.empty();
                while (position < data.length && u(data[position]) == 255) position++;
                if (position + 3 > data.length) return Optional.empty();
                int marker = u(data[position++]);
                if (marker == 0 || marker == 1 || marker == 216 || marker == 217
                        || (marker >= 208 && marker <= 215)) return Optional.empty();
                int size = (u(data[position]) << 8) | u(data[position + 1]);
                int end = position + size;
                if (size < 2 || end > data.length) return Optional.empty();
                if (marker == 218) {
                    retained.write(data, start, data.length - start);
                    var normalized = new ByteArrayOutputStream();
                    normalized.writeBytes(DOMAIN);
                    normalized.write(orientation);
                    normalized.writeBytes(retained.toByteArray());
                    return Optional.of(sha256(normalized.toByteArray()));
                }
                int payload = position + 2;
                boolean exif = marker == 225 && size >= 8 && data[payload] == 'E'
                        && data[payload + 1] == 'x' && data[payload + 2] == 'i'
                        && data[payload + 3] == 'f' && data[payload + 4] == 0 && data[payload + 5] == 0;
                if (exif) {
                    int current = orientation(data, payload + 6, end);
                    if (seenExif && current != orientation) return Optional.empty();
                    orientation = current;
                    seenExif = true;
                } else retained.write(data, start, end - start);
                position = end;
            }
        } catch (IllegalArgumentException | IndexOutOfBoundsException e) {
            return Optional.empty();
        }
        return Optional.empty();
    }

    private static int orientation(byte[] data, int tiff, int end) {
        if (tiff + 8 > end) throw new IllegalArgumentException();
        boolean little = data[tiff] == 'I' && data[tiff + 1] == 'I';
        if (!little && !(data[tiff] == 'M' && data[tiff + 1] == 'M')) throw new IllegalArgumentException();
        if (number(data, tiff + 2, 2, little, end) != 42) throw new IllegalArgumentException();
        long offset = number(data, tiff + 4, 4, little, end);
        if (offset < 8 || offset > end - tiff - 2) throw new IllegalArgumentException();
        int directory = tiff + (int) offset;
        int count = (int) number(data, directory, 2, little, end);
        if (directory + 2L + count * 12L > end) throw new IllegalArgumentException();
        int result = 1;
        boolean found = false;
        for (int i = 0; i < count; i++) {
            int entry = directory + 2 + i * 12;
            if (number(data, entry, 2, little, end) == 0x112) {
                if (found || number(data, entry + 2, 2, little, end) != 3
                        || number(data, entry + 4, 4, little, end) != 1) throw new IllegalArgumentException();
                result = (int) number(data, entry + 8, 2, little, end);
                if (result < 1 || result > 8) throw new IllegalArgumentException();
                found = true;
            }
        }
        return result;
    }

    private static long number(byte[] data, int offset, int size, boolean little, int end) {
        if (offset < 0 || offset + size > end) throw new IllegalArgumentException();
        long value = 0;
        for (int i = 0; i < size; i++) value |= (long) u(data[offset + i]) << (8 * (little ? i : size - i - 1));
        return value;
    }
    private static int u(byte value) { return Byte.toUnsignedInt(value); }
}
