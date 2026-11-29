"""Internal Python boundaries, not a new HTTP or production job schema."""

from collections.abc import Sequence
from contextlib import AbstractContextManager
from dataclasses import dataclass
from pathlib import Path
from typing import Literal, Protocol
from uuid import UUID

Embedding = tuple[float, ...]


class InvalidQuery(ValueError):
    """A query exceeds the supported input constraints."""


@dataclass(frozen=True)
class ModelIdentity:
    name: str
    revision: str
    dimensions: int
    preprocessing: str = "rgb-l2-v1"


def embedding_version(identity: ModelIdentity) -> str:
    return f"{identity.name}@{identity.revision}:{identity.preprocessing}"


@dataclass(frozen=True)
class GeneratedDescription:
    text: str
    model: str


@dataclass(frozen=True)
class VectorRecord:
    asset_id: UUID
    embedding: Embedding
    model_version: str
    frame_timestamp_seconds: float | None = None


@dataclass(frozen=True)
class MetadataVector:
    asset_id: UUID
    model_version: str
    metadata_hash: str
    embedding: Embedding


@dataclass(frozen=True)
class Match:
    asset_id: UUID
    score: float
    frame_timestamp_seconds: float | None = None


@dataclass(frozen=True)
class ClaimedJob:
    job_id: UUID
    asset_id: UUID
    media_reference: str
    media_type: Literal["image", "video"]
    claim_token: str
    attempt: int
    job_type: Literal["media", "metadata"] = "media"


class EmbeddingEngine(Protocol):
    def load(self) -> None: ...

    @property
    def identity(self) -> ModelIdentity: ...

    def encode_text(self, text: str) -> Embedding: ...

    def encode_images(self, paths: Sequence[Path]) -> Sequence[Embedding]: ...


class MediaSource(Protocol):
    def materialize(self, reference: str) -> AbstractContextManager[Path]:
        """Provide a local file and clean up adapter-owned temporary downloads."""
        ...


class VectorRepository(Protocol):
    def is_ready(self) -> bool: ...

    def search_assets(
        self, embedding: Embedding, model_version: str, limit: int
    ) -> Sequence[Match]:
        """Return one best frame per asset, then apply the result limit."""
        ...

    def replace(self, asset_id: UUID, model_version: str, records: Sequence[VectorRecord]) -> None:
        """Atomically replace the asset/model vector set."""
        ...

    def delete(self, asset_id: UUID) -> None: ...

    def search(self, embedding: Embedding, model_version: str, limit: int) -> Sequence[Match]: ...


class JobStore(Protocol):
    def renew(self, job: ClaimedJob) -> bool: ...

    def claim(self) -> ClaimedJob | None: ...

    def complete(
        self, job: ClaimedJob, records: Sequence[VectorRecord], *, playback_key: str | None = None,
        generated_description: GeneratedDescription | None = None,
        metadata_vector: MetadataVector | None = None,
    ) -> None:
        """Fence stale claims; commit vectors and job/asset success atomically."""
        ...

    def complete_metadata(self, job: ClaimedJob, record: MetadataVector) -> None: ...

    def fail(self, job: ClaimedJob, error: str, *, retryable: bool) -> None: ...
