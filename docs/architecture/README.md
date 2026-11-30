# How MediaMesh works

This guide describes the current integrated application in `compose.yaml`.
The current Mermaid diagrams are embedded in the [root README](../../README.md#system-architecture).
The existing SVG/PNG are historical deployment illustrations; use the README as
the current source of truth. The separate
[Azure deployment illustration](azure-deployment-architecture.html) is historical;
use the [deployment runbook](../../infra/deploy/README.md#search-parity-with-the-integrated-stack)
for current Gemma search parity and migration steps.

## Responsibilities

| Component | Responsibility |
|---|---|
| React + nginx | Login redirects, upload forms, Explore phrases, search and media previews |
| Keycloak | OIDC authorization code + PKCE, login sessions; production realm adds password rotation/TOTP |
| Spring Boot | JWT signature/issuer/audience/expiry validation, current DB roles, catalog, jobs, signed media access |
| Blob Storage / Azurite | Private original files and derived browser-compatible video playback copies |
| PostgreSQL + pgvector | Assets, users, roles, sessions, jobs, captions, image/frame vectors and cached text vectors |
| ML worker | Lease jobs, index media and metadata text before READY, process text-only refreshes |
| Shared EmbeddingGemma 2 | Create 768-dimensional image, frame, query and document embeddings locally |
| ML API | Embed the query, rank stored visual/text vectors, verify shortlisted captions |
| OpenRouter Gemma 4 | Generate captions from pixels on upload; check saved text captions during search |
| Prometheus | Scrape backend metrics; it is not part of ranking or model inference |

## Upload to searchable asset

1. The browser requests an upload from Spring Boot with an access JWT. The API
   checks UPLOADER and creates an `UPLOADING` record containing the owner,
   metadata and object key.
2. The API returns a short-lived create-only Blob SAS. The browser uploads the
   bytes directly to private storage, then calls the completion endpoint.
3. The API checks ownership and the stored object's size/type. In one database
   transaction it marks the asset `PROCESSING` and creates a retryable job.
4. The worker claims a job and renews its lease while processing. For an image it
   creates one visual embedding; for a video FFmpeg samples bounded frames and
   each frame receives a vector plus its timestamp. A playback copy is optional;
   failure to create it can fall back to the original for preview.
5. The worker sends a bounded JPEG, or up to five ordered sampled frames, to OpenRouter
   for a factual description of the photo or whole clip. Grounding checks allow
   one corrective retry; two invalid answers leave the description unset while
   indexing continues. Provider errors use job retries, with a default 45-second
   caption request timeout. Authored metadata is kept separately.
6. The worker embeds the combined title, authored description, species, location
   and accepted generated caption. The current lease owner atomically saves the
   visual vectors, metadata text vector, generated caption, caption model and
   `READY` status. Transient failures retry; exhausted or invalid
   jobs become `FAILED`. Browser login expiry does not stop an already queued job.

Indexing means creating these searchable representations, not merely uploading
bytes. It does not train or fine-tune either model. Video search understands
sampled frames; it does not transcribe audio or observe every video moment.

## Query to ranked results

The backend checks RESEARCHER and applies media-type, species, location and date
filters to READY assets. It sends the query and eligible IDs to the private ML
API; the browser cannot call that service directly.

EmbeddingGemma 2 encodes the query. The ML API does not encode catalog text on
the search request. It ranks using the vectors prepared by the worker from:

```text
title + authored description + species + location + generated visual description
```

The fingerprint is a change detector, not a semantic score. A metadata edit
queues a background text-only job without reprocessing pixels or regenerating
captions. The SQL join excludes any outdated text vector while that job waits;
its text contribution is zero until a current vector is available. READY media
remains available for visual retrieval during refresh or backfill.

For each asset, pgvector computes:

```text
V = cosine(query vector, image vector)
    or the highest cosine score among the video's sampled frames
T = cosine(query vector, metadata-text vector)
S = 0.80 × V + 0.20 × T
```

Vectors must use the same embedding model/version and compatible preprocessing.
All three vector types use the same EmbeddingGemma 2 space. The SQL cosine
operator returns distance, so the implementation uses `1 - (embedding <=> query)`.
The metadata join checks both model version and the current text fingerprint;
missing valid metadata contributes zero. The database picks the best visual
frame before applying the 80/20 asset score, then sorts and limits the candidates.

An image score of 0.80 and text score of 0.60 give `S = 0.76`. The displayed 76
similarity is not a confidence percentage. The integrated default threshold is
0.67, checked by the verifier and again by Spring Boot. Related-media search is
visual-only and does not use the 80/20 combination or caption verifier.

## Final caption verification

OpenRouter receives the query and the saved descriptions of shortlisted assets
above the cutoff, in a bounded batch of at most 20. It returns supported indexes.
It does not receive image pixels in this step. Accepted results retain their
scores/order; rejected candidates disappear. The final stage is a filter, not a
third cosine score or an extra score weight.

The existing check asks for all explicit requirements, with a prerequisite for
positive color words. It can reject a true match if its caption omits a detail.
It can also make model mistakes. It is not proof of the contents of an image.
Results below the cosine cutoff never reach it. A large result count is not
ensured: the collection, filters, cutoff and final verification all affect recall.

Decisions are cached in memory by normalized query and full caption. Identical
repeats reuse those decisions; changing a caption or restarting the API causes a
new check. Only uncached candidates are sent, so batch composition can vary.
Timeouts or malformed output return search-unavailable; unchecked results are
not substituted. The local stack allows 30 seconds for verification, 40 seconds
for the backend ML request and 45 seconds for the browser search request.

## Preview, identity and credentials

The backend rechecks access before issuing a short-lived read SAS. The browser
fetches media directly from Blob Storage. Video results carry an approximate
best-frame timestamp. The portal plays the clip from the beginning and provides
an explicit **Jump to moment** button. Preview uses the derived playback copy
when available; downloads use the original. Signed URLs expire independently of
later role changes.

Keycloak authenticates people; Spring Boot authorizes actions using current DB
roles. Tokens stay in browser memory. The frontend inactivity timer is separate
from backend request activity: periodic `/me` polling counts as backend activity,
so it is not independent proof of human inactivity.

The OpenRouter key is server-side, in ignored local `.env` or private deployment
configuration. It goes only to ML API/worker containers. `.env.example` contains
placeholders. Azure Blob access uses managed identity in the cloud; Azurite uses
public emulator fixtures locally. OpenRouter receives media samples for captions
and caption/query text for verification; embeddings are not sent to OpenRouter.

## Startup, seed and persistence

`./infra/manage.sh start` starts services and initializes schema and the
identity-provider realm; it does not upload the demo media. The administrator's **Seed** tab asks the
backend to download the pinned demo images, write them to the configured storage
and queue normal indexing jobs; reruns resume and skip existing images. Existing
captions are retained across model changes.

Postgres, blob files and model weights persist in Docker volumes across normal
restarts. Search only embeds the query; it never regenerates stored media or
metadata vectors.

## Background metadata refresh

The integrated EmbeddingGemma 2 worker generates text vectors after obtaining
the caption and before committing a new upload as READY. Inference runs outside
database transactions. Completion locks the asset and rechecks the source-text
fingerprint and job lease. A concurrent edit prevents stale vectors from being
committed and retries the job using the latest text.

Migration `V408__background_metadata_embeddings.sql` adds `job_type` to the
existing durable `index_jobs` queue. Media indexing and text-only refreshes have
separate active-job uniqueness, and both use lease renewal, bounded retries and
stale-claim fencing. A database trigger queues text-only work for READY Gemma
assets when title, description, species, location or generated caption changes.
This covers API edits and caption backfills without adding an embedding call to
the editing HTTP request. Refresh failures leave the original asset READY and
never replace its visual vectors. The existing fingerprint check prevents stale
text from contributing to ranking while a refresh is pending or failed.

The migration also queues existing READY Gemma assets with missing/stale text
vectors. To explicitly enqueue another scoped or resumable backfill:

```bash
docker compose exec ml-worker python -m mediamesh_ml.metadata
# Optional: repeat --asset-id to restrict the backfill.
docker compose exec ml-worker python -m mediamesh_ml.metadata --asset-id ASSET_UUID
```

These commands enqueue only; the worker performs inference. They do not download
media, regenerate visual vectors or call the caption provider. Repeated commands
deduplicate active jobs and skip current text vectors. After a terminal failure,
fix the dependency and rerun the command to request a new attempt.

For an existing deployment, drain/stop the old `ml-worker` before applying V408,
then recreate the worker and ML API from this release. Old worker versions do
not understand text-only jobs. Apply the Flyway migration through the backend
before starting the new worker. For the local integrated stack:

```bash
docker compose stop ml-worker
docker compose up -d --build --wait backend
docker compose up -d --build ml-api ml-worker
```

For Azure use `sudo ./infra/deploy/compose.sh stop ml-worker` before deploying
this release, then allow the normal deployment to recreate all services. Backfill
runtime depends on catalog size and model throughput. The shared encoder can
still experience contention between indexing and queries; moving document
generation out of HTTP search does not itself guarantee the two-second SLO.

## Runtime profiles and deployment parity

| Profile | Embeddings | Captions | Search verification |
|---|---|---|---|
| Root `compose.yaml` | Shared EmbeddingGemma 2, 768 dimensions | OpenRouter Gemma 4 by default | 80/20 hybrid + batch caption filter |
| Standalone `ml-service/compose.yaml` | CLIP by default | Disabled by default | Visual cosine baseline/dev harness |
| Current `compose.deploy.yaml` | Shared EmbeddingGemma 2, 768 dimensions | OpenRouter captions for new uploads | 80/20 hybrid + batch caption filter |

The deployment manifest is a separate profile with Azure Blob Storage and HTTPS.
It now uses the same search model and verification path as the integrated stack.
Existing CLIP catalogs need `./deploy reindex` after deploying the new configuration;
Gemma queries cannot match CLIP-only vectors. Live Azure startup, model access,
resource usage and retrieval still require acceptance testing.

Sources: [retrieval SQL](../../ml-service/src/mediamesh_ml/vectors.py),
[search orchestration](../../ml-service/src/mediamesh_ml/search.py),
[worker](../../ml-service/src/mediamesh_ml/worker.py),
[verifier](../../ml-service/src/mediamesh_ml/verification.py),
[hosted client](../../ml-service/src/mediamesh_ml/openrouter.py).
