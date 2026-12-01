# Integrated development and acceptance runbook

## Start

Install Docker Desktop/Compose. Allocate at least 8 GB of Docker memory and
allow several GB for images/model cache. Configure `ML_OPENROUTER_API_KEY` in
the ignored root `.env` (see `.env.example`) before starting. From the repository root:

```bash
./infra/start.sh
```

Open http://localhost:8080. First start downloads Docker images and EmbeddingGemma 2.
Captions and batch verification use OpenRouter's paid Gemma model. Embeddings
remain local; later starts reuse `model-cache`. Follow readiness with
`./infra/manage.sh logs gemma-embed ml-api ml-worker` or
`./infra/manage.sh status` (the ML API reports healthy only after model/schema load).

Configure `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET` and `ADMIN_EMAIL` in `.env`
using [account setup](../docs/ACCOUNT_SETUP.md). Fresh realms contain the
provisioner service account; application access requires verified Google sign-in.
Legacy local password fixtures are no longer accepted by the API. The local
Keycloak management account is `local-admin` / `local-development-only`; those
public credentials are for the localhost identity-provider console only.

1. Sign in with Google as the designated administrator to bootstrap ADMIN.
2. Other Google users request uploader, researcher, or both; approve them in Admin.
3. Upload JPEG/PNG or an MP4/QuickTime clip (up to 100 MB and 180 seconds).
4. Wait for READY, search, preview, and download as researcher. Videos start at the
   beginning; use **Jump to moment** to seek to the search timestamp.
5. Revoke the researcher role as admin; the next protected request is denied.

Use browser profiles for simultaneous accounts. A new employee has no roles.
An admin requires explicit uploader/researcher assignments for those actions.

## Verify

Host checks require Java 17+, Maven 3.9+, and Node 24+:

```bash
./infra/check.sh
```

This runs Java tests against isolated PostgreSQL containers, frontend checks,
and the complete Python suite inside an image with FFmpeg. The test database
is separate from the app database. Real-model benchmark tests require their
existing explicit opt-ins; browser acceptance below uses the real model.

With the application running and the ML API healthy:

```bash
cd frontend
npx playwright install chromium
npm run test:e2e
```

Browser component tests stub authentication and API requests and run without
Google sessions. Full-stack acceptance requires `GOOGLE_AUTH_STATE_DIR` with
private, pre-authenticated account states and skips when they are absent; see the
[frontend test setup](../frontend/README.md). That test grants roles, uploads/edits
an image, indexes a video, checks filters/timestamps and previews/downloads, finds
related media, and verifies revocation. It leaves synthetic assets in the catalog
and restores uploader/researcher to unassigned roles.

GitHub Actions runs checks, the security gate and browser tests with a CLIP smoke
stack and captions/verification disabled. It does not prove integrated Gemma or
hosted inference behavior, and full-stack Google tests need the session opt-in.
`Jenkinsfile` provides the course alternative for checks/container builds on an
agent with Java, Maven, Node, and Docker installed.

## Azure Blob Storage

Local development uses Azurite on localhost:10000 with a private `mediamesh`
container. `blob-init` configures that container and browser CORS before Spring
starts. Java and Python both use the Azure Blob SDK; production uses managed
identity and the emulator uses Microsoft's public development-only credential.

For a real account on the Azure VM, use the standalone deployment described in
[the Azure runbook](deploy/README.md). It contains no emulator credentials or
endpoints. The migration copied existing local media into Azure Blob Storage and verified
its checksums. The original volume and an ignored export remain as recovery copies. See
[the migration notes](../docs/AZURE_BLOB_MIGRATION.md) before upgrading an older
checkout that still has media only in the previous object store.

## Manage the local stack

```bash
./infra/manage.sh stop
./infra/manage.sh restart
./infra/manage.sh restart --with-ui
./infra/manage.sh restart --without-ui
./infra/manage.sh status
./infra/manage.sh logs
./infra/manage.sh logs ml-worker
./infra/manage.sh logs frontend
./infra/manage.sh help
```

`./infra/start.sh` starts the full stack and also accepts the management
commands above. The integrated React portal runs as `frontend` and is enabled
by default. Both `start` and `restart` accept `--without-ui` to run the other
services without the portal. Pass a service name to `start`, `stop`, or
`restart` to manage it individually, for example `./infra/manage.sh restart ml-worker`.
See the [local Compose service list](../README.md#local-compose-services) for
all service names and their roles.

`stop` keeps containers available for `status` and `logs` and preserves all
data volumes. To remove containers and the Compose network while retaining
volumes, run `docker compose down`. To delete all local demo data deliberately,
use `docker compose --profile test down -v`.
Never point destructive test fixtures at an application database. The original
standalone ML environment remains available under `ml-service/compose.yaml`.

The local stack uses Azurite; cloud deployment uses **Azure VM + Blob Storage**.
Use the [Azure deployment runbook](deploy/README.md) and standalone
`compose.deploy.yaml` rather than exposing the local fixtures publicly.


## What startup and seeding do

Startup initializes services, schema and the local identity-provider realm. It
does not upload demo media. The administrator's **Seed** tab loads 20, 50, 100 or
500 images, owned by that administrator, and queues normal indexing jobs. It
creates no dummy users. Reruns resume and skip existing images; existing captions
are preserved. See [seeding and checksum behavior](demo/README.md).
Normal stop/restart keeps Postgres, blob and embedding-model volumes.

The root stack uses local EmbeddingGemma 2 and hosted OpenRouter captions and
batch verification. The [architecture guide](../docs/architecture/README.md)
explains the 80/20 cosine split and background metadata jobs. New uploads receive
visual and text vectors before READY. Catalog edits queue text-only refreshes;
search embeds only the query and ignores stale text vectors. Stop old workers
before the V408 migration and follow the
[rollout/backfill steps](../docs/architecture/README.md#background-metadata-refresh).
The cloud manifest now configures the same Gemma/hybrid/verification path; use its
[runbook](deploy/README.md#search-parity-with-the-integrated-stack) for existing
CLIP catalogs and live acceptance.
Never print resolved Compose configuration containing credentials; validate with
`docker compose config --quiet`. Keep `.env` and deployment runtime files private.
