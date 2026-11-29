"""Exercise the real catalog queue, snapshots and commits without downloading model weights."""

from uuid import UUID

import pytest
from test_production_jobs import enqueue, state
from test_production_jobs import settings as settings
from test_production_jobs import store as store

from mediamesh_ml.contracts import GeneratedDescription, VectorRecord, embedding_version
from mediamesh_ml.database import connection
from mediamesh_ml.gemma_embeddings import GEMMA_ID
from mediamesh_ml.indexing import IndexingService
from mediamesh_ml.jobs import MetadataChanged, PostgresJobStore, StaleClaim
from mediamesh_ml.metadata import enqueue_backfill
from mediamesh_ml.vectors import PgVectorRepository
from mediamesh_ml.worker import Worker

pytestmark = pytest.mark.database
VERSION = embedding_version(GEMMA_ID)
VECTOR = (1.0,) + (0.0,) * 767


@pytest.fixture
def catalog(store, settings):
    return settings.model_copy(update={"embedding_model": "embeddinggemma2"})


class Engine:
    identity = GEMMA_ID

    def __init__(self):
        self.documents = []

    def encode_document(self, text):
        self.documents.append(text)
        return VECTOR


def ready_asset(settings, media_type="image"):
    aid, jid = enqueue(settings, media_type)
    jobs = PostgresJobStore(settings)
    job = jobs.claim()
    repo = PgVectorRepository(settings)
    metadata = repo.prepare_metadata_vector(aid, VERSION, lambda _: VECTOR)
    rows = [VectorRecord(aid, VECTOR, VERSION, 1.5 if media_type == "video" else None)]
    jobs.complete(job, rows, metadata_vector=metadata)
    return aid, jid


@pytest.mark.parametrize("media_type", ["image", "video"])
def test_worker_commits_both_embeddings_and_new_caption_before_ready(catalog, media_type):
    aid, jid = enqueue(catalog, media_type)
    with connection(catalog) as conn:
        conn.execute(
            "UPDATE assets SET title='Safari',description='User notes',species='Elephant', "
            "location='Botswana' WHERE id=%s", (aid,),
        )
    engine = Engine()
    indexer = IndexingService(engine, None, PgVectorRepository(catalog))
    visual = [VectorRecord(aid, VECTOR, VERSION, 1.5 if media_type == "video" else None)]
    indexer.prepare_image = lambda *_: visual
    indexer.prepare_video_job = lambda *_: (visual, None)
    indexer.prepare_description = lambda *_: GeneratedDescription("Elephants near water", "vision")
    jobs = PostgresJobStore(catalog)
    assert Worker(jobs, indexer, catalog).run_once()
    assert engine.documents == ["Safari User notes Elephant Botswana Elephants near water"]
    with connection(catalog) as conn:
        assert conn.execute(
            "SELECT a.processing_status,a.generated_description,vector_dims(m.embedding), "
            "m.metadata_hash=md5(concat_ws(' ',a.title,a.description,a.species,a.location, "
            "a.generated_description)) FROM assets a JOIN asset_metadata_vectors m "
            "ON m.asset_id=a.id WHERE a.id=%s", (aid,),
        ).fetchone() == ("READY", "Elephants near water", 768, True)
        assert conn.execute(
            "SELECT count(*) FROM index_jobs WHERE asset_id=%s AND job_type='metadata'", (aid,),
        ).fetchone() == (0,)  # No redundant follow-up refresh after an atomic media commit.
    assert jobs.status(jid)["status"] == "SUCCEEDED"


def test_invalid_text_embedding_rolls_back_visual_caption_and_ready(catalog):
    aid, jid = enqueue(catalog)
    jobs = PostgresJobStore(catalog)
    job = jobs.claim()
    repo = PgVectorRepository(catalog)
    metadata = repo.prepare_metadata_vector(
        aid, VERSION, lambda _: (0.0,) * 768, "New caption"
    )
    with pytest.raises(ValueError, match="unit-normalized"):
        jobs.complete(job, [VectorRecord(aid, VECTOR, VERSION)], metadata_vector=metadata,
                      generated_description=GeneratedDescription("New caption", "vision"))
    assert state(catalog, aid) == "PROCESSING"
    assert jobs.status(jid)["status"] == "PROCESSING"
    with connection(catalog) as conn:
        assert conn.execute("SELECT count(*) FROM asset_vectors").fetchone() == (0,)
        assert conn.execute("SELECT count(*) FROM asset_metadata_vectors").fetchone() == (0,)
        assert conn.execute("SELECT generated_description FROM assets").fetchone() == (None,)


def test_metadata_edit_during_initial_inference_cannot_commit_stale_text(catalog):
    aid, _ = enqueue(catalog)
    jobs = PostgresJobStore(catalog)
    job = jobs.claim()
    record = PgVectorRepository(catalog).prepare_metadata_vector(aid, VERSION, lambda _: VECTOR)
    with connection(catalog) as conn:
        conn.execute("UPDATE assets SET title='Edited during inference' WHERE id=%s", (aid,))
    with pytest.raises(MetadataChanged):
        jobs.complete(job, [VectorRecord(aid, VECTOR, VERSION)], metadata_vector=record)
    assert state(catalog, aid) == "PROCESSING"
    with connection(catalog) as conn:
        assert conn.execute("SELECT count(*) FROM asset_vectors").fetchone() == (0,)


@pytest.mark.parametrize("field", ["title", "description", "species", "location",
                                   "generated_description"])
def test_catalog_edits_queue_coalesced_text_only_jobs(catalog, field):
    from psycopg import sql

    aid, _ = ready_asset(catalog)
    jobs = PostgresJobStore(catalog)
    assert jobs.claim() is None
    with connection(catalog) as conn:
        for value in ("first edit", "latest edit"):
            conn.execute(sql.SQL("UPDATE assets SET {}=%s WHERE id=%s").format(
                sql.Identifier(field)), (value, aid))
    job = jobs.claim()
    assert job.job_type == "metadata"
    assert jobs.claim() is None
    engine = Engine()
    record = PgVectorRepository(catalog).prepare_metadata_vector(
        aid, VERSION, engine.encode_document
    )
    jobs.complete_metadata(job, record)
    assert "latest edit" in engine.documents[0]
    assert state(catalog, aid) == "READY"
    with connection(catalog) as conn:
        assert conn.execute("SELECT count(*) FROM asset_vectors").fetchone() == (1,)
        assert conn.execute("SELECT count(*) FROM asset_metadata_vectors").fetchone() == (1,)


def test_worker_backfills_existing_media_without_visual_or_caption_calls(catalog):
    aid, _ = ready_asset(catalog, "video")
    with connection(catalog) as conn:
        conn.execute("DELETE FROM asset_metadata_vectors WHERE asset_id=%s", (aid,))
        original = conn.execute("SELECT * FROM asset_vectors").fetchall()
    assert enqueue_backfill(catalog) == 1
    assert enqueue_backfill(catalog) == 0
    assert enqueue_backfill(catalog, asset_ids=[UUID(int=1)]) == 0
    engine = Engine()
    indexer = IndexingService(engine, None, PgVectorRepository(catalog))

    def forbidden(*_):
        pytest.fail("Text-only jobs must not download, decode, embed pixels or caption media")

    indexer.prepare_image = forbidden
    indexer.prepare_video_job = forbidden
    indexer.prepare_description = forbidden
    assert Worker(PostgresJobStore(catalog), indexer, catalog).run_once()
    assert engine.documents == ["Photo"]
    assert enqueue_backfill(catalog) == 0
    with connection(catalog) as conn:
        assert conn.execute("SELECT * FROM asset_vectors").fetchall() == original


def test_refresh_race_retries_latest_snapshot_without_hiding_ready_asset(catalog):
    aid, _ = ready_asset(catalog)
    with connection(catalog) as conn:
        conn.execute("UPDATE assets SET title='First edit' WHERE id=%s", (aid,))
    jobs = PostgresJobStore(catalog)
    job = jobs.claim()
    repo = PgVectorRepository(catalog)
    first = repo.prepare_metadata_vector(aid, VERSION, lambda _: VECTOR)
    with connection(catalog) as conn:
        conn.execute("UPDATE assets SET title='Latest edit' WHERE id=%s", (aid,))
    with pytest.raises(MetadataChanged):
        jobs.complete_metadata(job, first)
    jobs.fail(job, "MetadataChanged", retryable=True)
    assert state(catalog, aid) == "READY"
    next_job = jobs.claim()
    assert next_job.job_id == job.job_id and next_job.attempt == 2
    latest = repo.prepare_metadata_vector(aid, VERSION, lambda _: VECTOR)
    jobs.complete_metadata(next_job, latest)
    with connection(catalog) as conn:
        assert conn.execute("SELECT metadata_hash=md5('Latest edit') "
                            "FROM asset_metadata_vectors WHERE asset_id=%s", (aid,)
                            ).fetchone() == (True,)


def test_expired_refresh_is_fenced_and_failed_refresh_preserves_ready(catalog):
    aid, _ = ready_asset(catalog)
    with connection(catalog) as conn:
        conn.execute("UPDATE assets SET title='Edit' WHERE id=%s", (aid,))
    jobs = PostgresJobStore(catalog)
    old = jobs.claim()
    record = PgVectorRepository(catalog).prepare_metadata_vector(aid, VERSION, lambda _: VECTOR)
    with connection(catalog) as conn:
        conn.execute("UPDATE index_jobs SET lease_expires_at=clock_timestamp()-interval '1 second' "
                     "WHERE id=%s", (old.job_id,))
    replacement = jobs.claim()
    assert state(catalog, aid) == "READY"
    with pytest.raises(StaleClaim):
        jobs.complete_metadata(old, record)
    jobs.fail(replacement, "EmbeddingUnavailable", retryable=False)
    assert jobs.status(replacement.job_id)["status"] == "FAILED"
    assert state(catalog, aid) == "READY"


def test_migration_backfill_enqueues_existing_ready_gemma_assets(catalog):
    from pathlib import Path

    aid, _ = ready_asset(catalog)
    migration = Path("/catalog-migrations/V408__background_metadata_embeddings.sql").read_text()
    backfill_sql = migration.split("-- Existing READY media", 1)[1].split("\n", 1)[1]
    with connection(catalog) as conn:
        conn.execute("DELETE FROM asset_metadata_vectors WHERE asset_id=%s", (aid,))
        conn.execute(backfill_sql, prepare=False)
        conn.execute(backfill_sql, prepare=False)
        assert conn.execute("SELECT count(*) FROM index_jobs WHERE job_type='metadata' "
                            "AND asset_id=%s", (aid,)).fetchone() == (1,)


def test_unrelated_metadata_fields_do_not_queue_text_embedding(catalog):
    aid, _ = ready_asset(catalog)
    with connection(catalog) as conn:
        conn.execute("UPDATE assets SET contributor='New credit' WHERE id=%s", (aid,))
    assert PostgresJobStore(catalog).claim() is None
