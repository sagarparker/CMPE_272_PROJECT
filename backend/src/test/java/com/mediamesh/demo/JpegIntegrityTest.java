package com.mediamesh.demo;

import static org.junit.jupiter.api.Assertions.*;

import com.fasterxml.jackson.databind.ObjectMapper;
import java.io.ByteArrayOutputStream;
import java.nio.ByteBuffer;
import java.nio.ByteOrder;
import java.nio.charset.StandardCharsets;
import java.util.HexFormat;
import org.junit.jupiter.api.Test;

class JpegIntegrityTest {
    private static byte[] bytes(String value) { return value.getBytes(StandardCharsets.UTF_8); }
    private static void segment(ByteArrayOutputStream out, int marker, byte[] payload) {
        out.write(255); out.write(marker);
        out.write((payload.length + 2) >> 8); out.write((payload.length + 2) & 255);
        out.writeBytes(payload);
    }
    private static byte[] image(String metadata, int orientation, String pixels, String icc) {
        var tiff = ByteBuffer.allocate(26).order(ByteOrder.LITTLE_ENDIAN);
        tiff.put((byte) 'I').put((byte) 'I').putShort((short) 42).putInt(8).putShort((short) 1);
        tiff.putShort((short) 0x112).putShort((short) 3).putInt(1).putShort((short) orientation).putShort((short) 0).putInt(0);
        var exif = new ByteArrayOutputStream();
        exif.writeBytes(bytes("Exif\0\0")); exif.writeBytes(tiff.array()); exif.writeBytes(bytes(metadata));
        var out = new ByteArrayOutputStream();
        out.write(255); out.write(216);
        segment(out, 225, exif.toByteArray()); segment(out, 226, bytes(icc)); segment(out, 219, bytes("table"));
        segment(out, 218, new byte[]{1, 1, 0, 0, 63, 0}); out.writeBytes(bytes(pixels)); out.write(255); out.write(217);
        return out.toByteArray();
    }
    private static byte[] canonical() { return image("producer-a", 1, "encoded-pixels", "ICC_PROFILE\0profile"); }

    @Test void matchesPythonDigestAndIgnoresOnlyNonDisplayExif() {
        byte[] variant = image("a-different-producer-and-size", 1, "encoded-pixels", "ICC_PROFILE\0profile");
        assertNotEquals(JpegIntegrity.sha256(canonical()), JpegIntegrity.sha256(variant));
        assertEquals("bfcc18864bb61a8bea03682739b9685a81aede80a1e264755b7445a8a0845a12",
                JpegIntegrity.contentSha256(canonical()).orElseThrow());
        assertEquals(JpegIntegrity.contentSha256(canonical()), JpegIntegrity.contentSha256(variant));
    }

    @Test void rejectsChangedPixelsOrientationAndColorProfile() {
        var expected = JpegIntegrity.contentSha256(canonical());
        assertNotEquals(expected, JpegIntegrity.contentSha256(image("producer-a", 6, "encoded-pixels", "ICC_PROFILE\0profile")));
        assertNotEquals(expected, JpegIntegrity.contentSha256(image("producer-a", 1, "other-pixels", "ICC_PROFILE\0profile")));
        assertNotEquals(expected, JpegIntegrity.contentSha256(image("producer-a", 1, "encoded-pixels", "ICC_PROFILE\0other")));
        assertTrue(JpegIntegrity.contentSha256(image("producer-a", 9, "encoded-pixels", "ICC_PROFILE\0profile")).isEmpty());
    }

    @Test void malformedImageCannotUseFallback() {
        for (String value : new String[]{"ffd8ffd9", "ffd8ffe1ffffffd9", "ffd8ffe10001ffd9"})
            assertTrue(JpegIntegrity.contentSha256(HexFormat.of().parseHex(value)).isEmpty());
    }

    @Test void manifestAcceptsMetadataVariantButKeepsCanonicalIdentityAndRejectsOtherImage() {
        var node = new ObjectMapper().createObjectNode();
        node.put("id", "image"); node.put("filename", "image.jpg"); node.put("sha256", JpegIntegrity.sha256(canonical()));
        node.put("download_url", "https://thumb.wikimedia.org/test.jpg");
        node.put("creator", "Creator"); node.put("license", "CC BY-SA 4.0"); node.put("source_page", "https://commons.wikimedia.org/wiki/File:Test.jpg");
        var original = DemoManifest.item(node);
        byte[] variant = image("different", 1, "encoded-pixels", "ICC_PROFILE\0profile");
        assertFalse(original.acceptsContent(variant));
        node.put("jpeg_content_sha256", JpegIntegrity.contentSha256(canonical()).orElseThrow());
        var updated = DemoManifest.item(node);
        assertTrue(updated.acceptsContent(canonical()));
        assertTrue(updated.acceptsContent(variant));
        assertFalse(updated.acceptsContent(image("different", 1, "changed", "ICC_PROFILE\0profile")));
        assertEquals(original.assetId(), updated.assetId());
        node.put("jpeg_content_sha256", "invalid");
        assertThrows(IllegalStateException.class, () -> DemoManifest.item(node));
    }
}
