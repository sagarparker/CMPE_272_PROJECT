"""Queue text-only backfill for existing Gemma assets; inference belongs to the worker."""

import argparse
from uuid import UUID

from mediamesh_ml.config import Settings
from mediamesh_ml.contracts import embedding_version
from mediamesh_ml.database import connection
from mediamesh_ml.gemma_embeddings import GEMMA_ID


def enqueue_backfill(settings: Settings, *, asset_ids=None) -> int:
    if not settings.production_mode or settings.embedding_model != "embeddinggemma2":
        raise ValueError("Metadata backfill requires the integrated EmbeddingGemma 2 profile")
    with connection(settings) as conn:
        result = conn.execute(
            """
            INSERT INTO index_jobs(id, asset_id, media_reference, media_type, job_type)
            SELECT gen_random_uuid(), a.id, a.s3_key, a.media_type, 'metadata'
            FROM assets a WHERE a.processing_status='READY'
                AND (%s::uuid[] IS NULL OR a.id=ANY(%s::uuid[]))
                AND EXISTS (SELECT 1 FROM asset_vectors v
                    WHERE v.asset_id=a.id AND v.model_version=%s)
                AND NOT EXISTS (SELECT 1 FROM asset_metadata_vectors m
                    WHERE m.asset_id=a.id AND m.model_version=%s AND m.metadata_hash=
                        md5(concat_ws(' ', a.title, a.description, a.species,
                            a.location, a.generated_description)))
            ON CONFLICT DO NOTHING
            """, (asset_ids, asset_ids, embedding_version(GEMMA_ID), embedding_version(GEMMA_ID)),
        )
        return result.rowcount


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--asset-id", type=UUID, action="append")
    args = parser.parse_args()
    count = enqueue_backfill(Settings(), asset_ids=args.asset_id)
    print(f"Queued {count} metadata embedding jobs; the indexing worker will process them.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
