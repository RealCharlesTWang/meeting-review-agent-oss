import os
from typing import Self

from pydantic import BaseModel, ConfigDict, Field, PositiveInt, SecretStr, model_validator


class Settings(BaseModel):
    model_config = ConfigDict(frozen=True, hide_input_in_errors=True)

    database_url: str = "postgresql://meeting_review:meeting_review_dev@127.0.0.1:15432/meeting_review"
    s3_endpoint_url: str = "http://127.0.0.1:19000"
    s3_region: str = "us-east-1"
    s3_access_key: str = "meeting-review-dev"
    s3_secret_key: str = "meeting-review-dev-secret"
    s3_bucket: str = "meeting-review-audio"
    asr_base_url: str = "http://127.0.0.1:8001"
    max_upload_bytes: PositiveInt = 128 * 1024 * 1024
    upload_expires_seconds: int = Field(default=900, gt=0, le=604800)
    asr_timeout_seconds: float = Field(default=660, gt=0, allow_inf_nan=False)
    lease_seconds: float = Field(default=900, gt=0, allow_inf_nan=False)
    max_attempts: PositiveInt = 3
    poll_seconds: float = Field(default=1, gt=0, allow_inf_nan=False)
    retry_base_seconds: float = Field(default=5, gt=0, allow_inf_nan=False)
    deepseek_base_url: str = "https://api.deepseek.com"
    deepseek_api_key: SecretStr | None = None
    deepseek_model: str = Field(default="deepseek-flash", min_length=1, max_length=128)
    deepseek_timeout_seconds: float = Field(default=90, gt=0, allow_inf_nan=False)
    deepseek_max_tokens: PositiveInt = 4096
    analysis_lease_seconds: float = Field(default=180, gt=0, allow_inf_nan=False)

    @model_validator(mode="after")
    def check_lease(self) -> Self:
        if self.lease_seconds <= self.asr_timeout_seconds:
            raise ValueError("BACKEND_LEASE_SECONDS must exceed BACKEND_ASR_TIMEOUT_SECONDS")
        if self.analysis_lease_seconds <= self.deepseek_timeout_seconds:
            raise ValueError("BACKEND_ANALYSIS_LEASE_SECONDS must exceed BACKEND_DEEPSEEK_TIMEOUT_SECONDS")
        return self

    @classmethod
    def from_env(cls) -> Self:
        values = {}
        for field in cls.model_fields:
            env_key = f"BACKEND_{field.upper()}"
            if env_key in os.environ:
                values[field] = os.environ[env_key]
        if "deepseek_api_key" not in values and "DEEPSEEK_API_KEY" in os.environ:
            values["deepseek_api_key"] = os.environ["DEEPSEEK_API_KEY"]
        return cls.model_validate(values)
