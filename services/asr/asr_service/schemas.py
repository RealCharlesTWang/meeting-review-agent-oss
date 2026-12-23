from typing import Self

from pydantic import BaseModel, ConfigDict, Field, model_validator


class Segment(BaseModel):
    model_config = ConfigDict(extra="forbid")

    speaker: str = Field(pattern=r"^S[0-9]{2,}$")
    start: float = Field(ge=0, allow_inf_nan=False, description="Start time in seconds")
    end: float = Field(gt=0, allow_inf_nan=False, description="End time in seconds")
    text: str = Field(min_length=1)

    @model_validator(mode="after")
    def check_interval(self) -> Self:
        if self.end <= self.start:
            raise ValueError("end must be after start")
        return self


class Transcript(BaseModel):
    segments: list[Segment]


class ErrorDetail(BaseModel):
    code: str
    message: str


class ErrorResponse(BaseModel):
    error: ErrorDetail
