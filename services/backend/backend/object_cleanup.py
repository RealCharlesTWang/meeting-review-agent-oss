import logging
from uuid import UUID

from .repository import Repository
from .storage import S3Storage, StorageUnavailable

logger = logging.getLogger(__name__)
_MAX_RETRY_DELAY_SECONDS = 300


def process_object_cleanup(
    repository: Repository,
    storage: S3Storage,
    retry_base_seconds: float,
    recording_id: UUID | None = None,
) -> None:
    cleanup = repository.get_due_cleanup(recording_id)
    if cleanup is None:
        return

    try:
        storage.delete_audio(cleanup["object_key"])
    except StorageUnavailable:
        repository.retry_cleanup(
            cleanup["recording_id"],
            cleanup["due_at"],
            min(retry_base_seconds, _MAX_RETRY_DELAY_SECONDS),
        )
        logger.warning("Recording audio cleanup deferred recording_id=%s", cleanup["recording_id"])
    else:
        repository.finish_cleanup(cleanup["recording_id"], cleanup["due_at"], cleanup["final_pass"])
