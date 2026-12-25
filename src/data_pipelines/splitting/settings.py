"""`[splitting]` in config.toml: what is read, and the models compared."""

from enum import StrEnum
from typing import Self

from pydantic import BaseModel, model_validator


class Form(StrEnum):
    """How a window is written for the model (plan §2)."""

    # The combined lines, then each transcription in full.
    FULL = "full"
    # The combined lines, with the second transcription's wording where it differs.
    DIFFERENCES = "differences"


class ModelSetting(BaseModel):
    # As LiteLLM names it.
    model: str
    # A server on this machine; None for a hosted model.
    api_base: str | None = None
    reasoning_effort: str | None = None
    temperature: float | None = None
    form: Form = Form.DIFFERENCES
    # None: the whole lesson at once.
    window_minutes: int | None = 15
    # Windows asked at the same time.
    parallel: int = 1


class SplittingSettings(BaseModel):
    # Names of [audio.transcription_configs].
    main: str
    second: str | None
    settings: dict[str, ModelSetting]

    @model_validator(mode="after")
    def _two_different(self) -> Self:
        if self.main == self.second:
            raise ValueError("[splitting] main and second are the same transcription")
        return self
