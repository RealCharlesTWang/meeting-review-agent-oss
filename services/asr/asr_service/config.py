import os
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field, PositiveInt


class Settings(BaseModel):
    model_config = ConfigDict(frozen=True)

    model_dir: Path
    max_upload_bytes: PositiveInt = 128 * 1024 * 1024
    max_audio_seconds: float = Field(default=1800, gt=0, allow_inf_nan=False)
    upload_timeout_seconds: float = Field(default=60, gt=0, allow_inf_nan=False)
    inference_timeout_seconds: float = Field(default=600, gt=0, allow_inf_nan=False)
    max_tokens: PositiveInt = 16384

    @classmethod
    def from_env(cls) -> "Settings":
        values = {}
        for field in cls.model_fields:
            env_key = f"ASR_{field.upper()}"
            if env_key in os.environ:
                values[field] = os.environ[env_key]
        if not values.get("model_dir", "").strip():
            raise ValueError("ASR_MODEL_DIR must point to a local MOSS MLX checkpoint")
        return cls.model_validate(values)
