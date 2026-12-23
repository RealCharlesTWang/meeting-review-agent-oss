from datetime import datetime
from typing import Annotated, Literal, Self
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

AudioType = Literal["audio/wav", "audio/mpeg", "audio/mp4"]
JobStatus = Literal["queued", "running", "succeeded", "failed"]


class RecordingCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    filename: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=255)]
    content_type: AudioType
    size_bytes: int = Field(strict=True, gt=0)


class RecordingCreated(BaseModel):
    recording_id: UUID
    upload_url: str
    upload_headers: dict[str, str]
    expires_in_seconds: int


class Recording(BaseModel):
    id: UUID
    filename: str
    content_type: AudioType
    size_bytes: int
    created_at: datetime


class Job(BaseModel):
    id: UUID
    recording_id: UUID
    status: JobStatus
    attempts: int
    error_code: str | None
    created_at: datetime
    updated_at: datetime


class RecordingDetail(Recording):
    job: Job | None


class RecordingSummary(Recording):
    job_status: JobStatus | None


class RecordingHistory(BaseModel):
    recordings: list[RecordingSummary]


class Segment(BaseModel):
    speaker: str = Field(pattern=r"^S[0-9]{2,}$")
    start: float = Field(ge=0, allow_inf_nan=False)
    end: float = Field(gt=0, allow_inf_nan=False)
    text: str = Field(min_length=1)

    @model_validator(mode="after")
    def check_interval(self) -> Self:
        if self.end <= self.start:
            raise ValueError("end must be after start")
        return self


class AsrTranscript(BaseModel):
    segments: list[Segment]


class StoredSegment(Segment):
    id: UUID
    position: int = Field(ge=0)


class StoredTranscript(BaseModel):
    recording_id: UUID
    segments: list[StoredSegment]


class ErrorDetail(BaseModel):
    code: str
    message: str


class ErrorResponse(BaseModel):
    error: ErrorDetail
