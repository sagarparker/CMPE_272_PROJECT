# Nature showcase dataset

The manifest contains 500 photographs across six nature domains, plus two legacy
wildlife videos. The Seed tab loads **images only**, owned by the Google
administrator who starts it. It creates no dummy users or password-based logins.

## Seed tab (local and deployed)

Set `ADMIN_EMAIL` to your Google email (root `.env` locally, `runtime/deploy.env`
in deployment), sign in with Google as that account and open the **Seed** tab.
Choose 20, 50, 100 or 500 images and select **Load**. The backend downloads the
manifest-listed images from Wikimedia, writes them to the storage it is configured
with (Azurite locally, the Azure Blob container in deployment), and queues normal
indexing jobs. The tab shows how many are stored, indexing and ready, and updates
every few seconds; you can leave the page while it runs.

The subsets cover all six domains and are nested: increasing from 20 to 50 keeps
the first 20 and adds 30. One run happens at a time. Starting again resumes an
interrupted run and skips images already in the library. Choosing a smaller size
does not delete images. Images that failed indexing are counted but not retried;
check the ML worker logs.

Captions use OpenRouter credit when `ML_CAPTION_ENABLED` is on and
`ML_OPENROUTER_API_KEY` is set. In deployment, the VM needs outbound HTTPS to
Wikimedia, and its managed identity needs the **Storage Blob Data Contributor**
role on the container (already required for uploads). ADMIN does not include
upload or search access; to browse the images in Search, enable the Researcher
role for yourself on the Admin tab.

The backend bundles `ml-service/evaluation/demo-manifest.json` at build time
(Maven resource plus the `evaluation` Docker build context), so rebuild the
backend after changing the manifest.

## Legacy dummy users

Fresh realm imports contain only the Keycloak provisioner service account. Older
stacks may still have the previous password-based demo logins; the API no longer
accepts them. Remove any that remain from the Admin tab; their uploads stay in
the library.

## Sources and limits

[`demo-manifest.json`](../../ml-service/evaluation/demo-manifest.json) records
creator, source, license, domain and SHA-256. See the
[attribution guide](../../ml-service/evaluation/DEMO_ATTRIBUTION.md). Retain
credits and applicable license terms, including CC BY-SA requirements.

Image embeddings stay local to the ML service. Source URLs can disappear or
change; the backend logs checksum mismatches and accepts JPEG variants as
explained below. Review changed sources and their rights when maintaining pins.
Keep Compose volumes to preserve users, media and indexing state.

New media jobs prepare visual vectors, a grounded description when available,
and metadata text vectors before READY. If two caption answers fail grounding
checks, the image can become READY without a generated description. Provider
errors use normal indexing retries. Caption-based search verification can exclude
images lacking descriptions. Metadata edits and accepted caption backfills queue
text-only refreshes through V408; they do not reprocess the original pixels.

### Wikimedia thumbnail checksums

The backend compares each download with the canonical `sha256`, explicit
`sha256_alternates`, or pinned `jpeg_content_sha256`. A mismatch now logs a warning
and continues to tolerate regional Wikimedia thumbnail variants; checksum pins
are informational for the Seed tab. Downloads must still pass the JPEG signature
check and 20 MB bound; the worker validates decoding. The standalone dataset
downloader and the pin-maintenance script retain strict verification.

The content checksum recognizes metadata-only variations of the same image.
It uses `mediamesh-jpeg-exif-v1`: it omits non-display EXIF fields
before the first scan but retains EXIF orientation, ICC color profiles, XMP,
quantization/Huffman tables and the complete compressed scan stream. It is not a
perceptual hash; changed image data, rotation or color profiles do not match.
Unknown or malformed JPEG/EXIF data cannot match this fallback. A failed match
does not block the current backend Seed tab; it produces the warning above.
Uploaded/stored files aren't rewritten; the comparison normalizes bytes only for verification.

The canonical whole-file hash still determines the asset ID, so existing images
remain recognized. Seed retries resume without clearing the database or Blob
Storage. License and attribution fields are unchanged.

Maintainers can audit and pin the complete collection locally:

```sh
python3 infra/demo/pin-jpeg-content.py --cache /tmp/mediamesh-seed-audit --write
```

This downloads public source images, first verifies their bytes against existing
trusted whole-file pins, and derives the image-content pins only from those trusted
files. It refuses to update the manifest if any source is unavailable, unknown or
malformed. Omit `--write` for a dry run. It does not contact Azure, seed a catalog,
change the UI, or automatically trust new source images. Respect Wikimedia rate
limits; verified files are cached for subsequent runs.
