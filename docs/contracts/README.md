# Integrated MVP API contract

All browser application calls use Spring Boot under `/api`. Supply the
Keycloak access JWT as `Authorization: Bearer ...`. Validation checks signature,
issuer, audience, expiry, Google broker session, and verified email. Authorization uses current PostgreSQL roles.
New users have no roles. ADMIN does not imply UPLOADER or RESEARCHER.

Errors use `{"error":{"code":"...","message":"..."}}`. Anonymous/invalid/
expired sessions receive 401; missing permissions 403; missing resources 404;
invalid input 400; invalid lifecycle transitions 409; unavailable search 503.
Search dependency failures use `ML_SEARCH_UNAVAILABLE`; concurrency rejection
uses `ML_SEARCH_BUSY`, both HTTP 503. See the observability documents for the
99% SLO. Integrated and deployment Compose configure a 40-second ML deadline
and 30-second verification timeout; the Spring configuration fallback is 1.5 seconds.

## Identity and admin

| Route | Access | Response / behavior |
|---|---|---|
| GET `/api/me` | Authenticated | `{id,email,displayName,roles:[],primaryAdmin,requestedRoles:[],requestStatus}`; provisions Google identity on first request |
| POST `/api/logout` | Authenticated | Revokes current API session; frontend also ends Keycloak session |
| POST `/api/me/access-request` | Authenticated | `{roles:["UPLOADER","RESEARCHER"]}`; creates a pending request, returns profile with 201; no roles granted |
| GET `/api/admin/access-requests` | ADMIN | Pending requests as `{id,user,roles,status}` |
| POST `/api/admin/access-requests/{id}/decision` | ADMIN | `{approve:true}` approves all requested roles; `false` declines; 204; audited; repeat decision 409 |
| GET `/api/admin/users` | ADMIN | Array of provisioned user profiles |
| PUT `/api/admin/users/{id}/roles` | ADMIN | `{roles:["UPLOADER","RESEARCHER"]}` replaces complete role set; audited |

Only verified Google sign-in as the email configured by `ADMIN_EMAIL` receives ADMIN. Additional
administrators cannot be created or granted. The designated administrator cannot
be removed or deleted. `requestStatus` is `NONE`, `PENDING`, `APPROVED`, or
`REJECTED`. Only one request may be pending per user; rejected requests can be
resubmitted. Approval adds roles to existing access. `sid` identifies provider
sessions; API sessions expire after 30 minutes idle or 8 hours absolute.

DELETE `/api/admin/users/{id}` requires ADMIN and revokes sessions, removes roles,
closes pending requests, and retires the Keycloak identity. Uploaded media and
audit records remain. `POST /api/admin/users` account provisioning was removed.

## Catalog and transfers

| Route | Access | Behavior |
|---|---|---|
| POST `/api/assets/initiate` | UPLOADER | Creates UPLOADING; returns `{assetId,uploadUrl,status}` |
| POST `/api/assets/{id}/complete` | UPLOADER + owner | 202; verifies private storage, sets PROCESSING, creates one job; repeat-safe |
| GET `/api/assets?offset=0` | UPLOADER | Up to 50 owned assets, newest first |
| GET `/api/assets/{id}` | Owner with UPLOADER, or RESEARCHER for READY | Asset metadata; no storage key |
| PUT `/api/assets/{id}` | UPLOADER + owner | Replaces editable metadata |
| POST `/api/assets/{id}/access-url?download=false` | RESEARCHER + READY | `{url,expiresInSeconds:60}`; preview/download issuance audited |
| POST `/api/assets/{id}/similar` | RESEARCHER + READY | Ranked related READY assets, excluding source |

Initiation example:

```json
{"filename":"elephants.mp4","contentType":"video/mp4","title":"Elephants at sunset","description":"Herd by a watering hole","species":"African elephant","location":"Botswana","capturedAt":"2025-08-14","contributor":"Field crew","usageNote":"Verify rights before publication"}
```

`mediaType` is optional (`image|video`) and must agree with `contentType` if
supplied. Accepted types: `image/jpeg`, `image/png`, `video/mp4`,
`video/quicktime`. PUT the file to `uploadUrl` with exactly that Content-Type
and `If-None-Match: *`, then call complete. The condition prevents overwrites.
PUT expiry is 15 minutes. Completion checks nonzero length up to 100,000,000
bytes and the stored media category; the worker validates decoding/video limits.
A signed PUT itself does not enforce a storage quota.

Asset metadata shape:

```json
{"assetId":"uuid","ownerId":"uuid","mediaType":"video","title":"Elephants at sunset","description":"Herd by a watering hole","species":"African elephant","location":"Botswana","capturedAt":"2025-08-14","contributor":"Field crew","usageNote":"Verify rights before publication","processingStatus":"READY"}
```

PUT metadata accepts `title`, `description`, `species`, `location`,
`capturedAt`, `contributor`, `usageNote`; title is required. FAILED assets
return 409 on completion; processing retries are owned by the worker. On READY
Gemma assets, edits to title, description, species or location queue leased
text-only metadata refresh jobs. The asset remains READY; missing/stale text
vectors contribute zero until refreshed. Date, contributor and usage-note edits
do not change the embedded text.
Presigned GETs remain usable until expiry even if a role is revoked.

## Search

POST `/api/search` requires RESEARCHER:

```json
{"query":"elephants drinking at sunset","mediaType":"video","location":"Botswana","species":null,"capturedAfter":null,"limit":10}
```

Filters are optional. Location/species are case-insensitive substring matches;
`capturedAfter` is an inclusive date boundary. Limit defaults to 10, maximum
100. The query must also fit the selected embedding model's input limits.
The integrated stack uses EmbeddingGemma 2; standalone CLIP allows 77 tokens
and the SigLIP 2 trial allows 64, including special tokens.

```json
{"results":[{"assetId":"uuid","title":"Elephants at sunset","mediaType":"video","score":0.83,"frameTimestampSeconds":72.0,"species":"African elephant","location":"Botswana","processingStatus":"READY"}]}
```

Spring selects eligible READY catalog IDs using the requested filters. In the
integrated Gemma stack, text search ranks all eligible indexed assets using
`0.80 * image cosine similarity + 0.20 * metadata cosine similarity`, then applies
the requested result limit. Gemma embeds the query with its SearchQuery prompt
and catalog text (title, description, species, location, generated visual description)
with its Document prompt.
The worker generates metadata vectors before new uploads become READY. V408
queues text-only refreshes for relevant edits and missing/stale existing Gemma
vectors. Metadata vectors are matched by model version and the current text
fingerprint; missing/stale text contributes zero until background refresh completes.
Search embeds only the query. For video, the image component uses the best matching
sampled frame.

The integrated API uses OpenRouter to check up to 20 shortlisted candidates against
their generated visual descriptions, rejecting unsupported query requirements.
Verification results are cached by query and caption. A failed verification
dependency returns 503 instead of silently returning unchecked candidates.

The API includes combined scores at or above `0.67`
(`ML_SEARCH_MIN_SIMILARITY`); lower scores are hidden. Related-image search
continues to use visual cosine similarity with the same cutoff. Scores express
ranking, not probabilities. If no eligible asset meets the cutoff, the API
returns `{"results":[]}` with HTTP 200.

## Internal Python and database handoff

Python has no host-facing port in the integrated stack. Internal search
accepts `{query,limit,assetIds?}` and returns `{matches:[{assetId,score,
frameTimestampSeconds}]}`. Internal similar accepts `{assetId,limit,assetIds?}`.
Only Spring supplies the eligible set for public requests. Standalone ML
fixtures can omit it. For MVP, the set is sent as UUIDs; large archives should
move filtered ranking into a database query rather than sending large sets.

The worker invokes shared `IndexingService.prepare_image/prepare_video`
functions directly. This is the agreed co-located embedding handoff; no
`/internal/embed-media` HTTP route is needed. The integrated stack calls the
shared EmbeddingGemma 2 service for 768-dimensional vectors; the standalone
CLIP profile retains 512-dimensional vectors. The versioned representations
are not interchangeable. Timestamp validation remains part of video indexing.

Flyway creates `users`, `user_roles`, `audit_events`, `api_sessions` (V100),
`assets` and `index_jobs` (V200/V201), and `asset_vectors` (V300). Production
jobs use `media_reference=assets.s3_key`. Workers claim with `SKIP LOCKED`,
renew a token-bound lease, retry with bounded backoff, and atomically commit
visual/text vectors, caption and SUCCEEDED/READY. V408 adds media/metadata job
types, edit-triggered refreshes and an initial metadata backfill. Metadata-only
completion preserves READY and visual vectors and rechecks the source fingerprint.
Stale claims cannot finalize. Stop old workers before V408; see the
[rollout guide](../architecture/README.md#background-metadata-refresh).
The standalone `ml_dev`
schema remains isolated and is never used by the integrated backend.

### Provider-specific upload headers

`POST /api/assets/initiate` additionally returns `uploadHeaders`, a map the
browser includes in its PUT to `uploadUrl`. Azure requires
`x-ms-blob-type: BlockBlob`. Clients also send
`Content-Type` and `If-None-Match: *`. Azure upload SAS permits create only,
while preview/download SAS permits read only for 60 seconds. The API verifies
object size/type on completion; worker decoding limits still apply. Existing
`s3_key` database columns retain their historical names but hold opaque catalog
object keys, equally valid for a fresh Azure deployment. Do not switch providers
on a populated database without migrating its objects.


### Generated visual descriptions

The integrated upload worker generates a separate visual description during processing.
`GET /api/assets/{id}` includes nullable `generatedDescription` under the same
owner/researcher authorization as other metadata. Editable `description` remains
user-supplied; generated text is not accepted from metadata-edit requests.
Captions and vectors are committed with READY only by the current lease owner.
The text embedding fingerprint includes generatedDescription, so a new caption
invalidates any older metadata vector and queues a background text-only refresh.
Generation uses the configured OpenRouter vision model with a default 45-second
request timeout. A photo description uses one bounded image; a whole-video
description uses up to five ordered sampled frames. Grounding checks allow one
corrective retry; if both answers fail, indexing completes without a description,
and caption backfill leaves it unset. Transient provider failures use upload
retries. A missing caption can exclude an asset from caption-verified search.

Video previews start at the beginning in the portal; `frameTimestampSeconds`
remains an approximate match offset used by **Jump to moment**. Access URLs use
the playback copy when available for preview, while `download=true` returns the
original.
