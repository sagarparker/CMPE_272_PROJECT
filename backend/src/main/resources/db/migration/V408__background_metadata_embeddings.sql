-- Reuse the durable, leased queue for text-only refreshes without reprocessing media.
ALTER TABLE index_jobs ADD COLUMN job_type text NOT NULL DEFAULT 'media'
    CHECK (job_type IN ('media', 'metadata'));
DROP INDEX one_active_job_per_asset;
CREATE UNIQUE INDEX one_active_job_per_asset
    ON index_jobs(asset_id, job_type) WHERE status IN ('PENDING', 'PROCESSING');

CREATE FUNCTION queue_metadata_embedding() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE fingerprint text;
BEGIN
    IF NEW.processing_status <> 'READY' THEN RETURN NEW; END IF;
    fingerprint := md5(concat_ws(' ', NEW.title, NEW.description, NEW.species,
        NEW.location, NEW.generated_description));
    -- Other model profiles retain their visual-only behavior. Match the model version too.
    IF EXISTS (
        SELECT 1 FROM asset_vectors v WHERE v.asset_id=NEW.id
            AND starts_with(v.model_version, 'google/embeddinggemma-2@')
            AND NOT EXISTS (
                SELECT 1 FROM asset_metadata_vectors m WHERE m.asset_id=v.asset_id
                    AND m.model_version=v.model_version AND m.metadata_hash=fingerprint
            )
    ) THEN
        INSERT INTO index_jobs(id, asset_id, media_reference, media_type, job_type)
        VALUES (gen_random_uuid(), NEW.id, NEW.s3_key, NEW.media_type, 'metadata')
        ON CONFLICT DO NOTHING;
    END IF;
    RETURN NEW;
END $$;

CREATE TRIGGER refresh_asset_metadata_embedding
AFTER INSERT OR UPDATE OF title, description, species, location, generated_description,
    processing_status ON assets
FOR EACH ROW EXECUTE FUNCTION queue_metadata_embedding();

-- Existing READY media gets text-only backfill, without downloading media or calling captions.
INSERT INTO index_jobs(id, asset_id, media_reference, media_type, job_type)
SELECT gen_random_uuid(), a.id, a.s3_key, a.media_type, 'metadata'
FROM assets a WHERE a.processing_status='READY' AND EXISTS (
    SELECT 1 FROM asset_vectors v WHERE v.asset_id=a.id
        AND starts_with(v.model_version, 'google/embeddinggemma-2@')
        AND NOT EXISTS (
            SELECT 1 FROM asset_metadata_vectors m WHERE m.asset_id=a.id
                AND m.model_version=v.model_version AND m.metadata_hash=
                    md5(concat_ws(' ', a.title, a.description, a.species,
                        a.location, a.generated_description))
        )
) ON CONFLICT DO NOTHING;
