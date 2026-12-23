from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel

from .review import ReviewReport


class AnalysisJob(BaseModel):
    id: UUID
    recording_id: UUID
    transcription_job_id: UUID
    model: str
    template_version: str
    status: Literal["queued", "running", "succeeded", "failed"]
    attempts: int
    error_code: str | None
    created_at: datetime
    updated_at: datetime


class StoredReview(BaseModel):
    id: UUID
    analysis_job_id: UUID
    recording_id: UUID
    transcription_job_id: UUID
    model: str
    template_version: str
    result: ReviewReport
    created_at: datetime


class AnalysisDetail(BaseModel):
    job: AnalysisJob
    report: StoredReview | None
