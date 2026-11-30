# Standalone ML database fixtures

`bootstrap_assets.sql` and the other SQL files here support the isolated
`ml-service/compose.yaml` developer environment and tests. The integrated Spring
Boot `assets` schema is implemented and managed by Flyway; these fixtures must
never initialize or modify that shared catalog.

Start the standalone environment from the repository root:

```bash
./ml-service/manage.sh start
```

The script applies the standalone vector migrations and guarded local fixtures
explicitly. Do not attach these files to PostgreSQL's automatic init directory;
migration history and existing data must survive container restarts. Standalone
jobs use `ml_dev`; integrated media and text-only jobs use public `index_jobs`.
V408 and the metadata backfill command belong to the integrated Gemma profile.

See the [ML guide](../README.md) for local fixture commands and the
[background metadata workflow](../../docs/architecture/README.md#background-metadata-refresh)
for integrated migrations, worker rollout and backfills.
