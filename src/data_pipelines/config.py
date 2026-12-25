from functools import lru_cache
from pathlib import Path
from typing import Self

from pydantic import BaseModel, Field, SecretStr, field_validator, model_validator
from pydantic_settings import (
    BaseSettings,
    PydanticBaseSettingsSource,
    SettingsConfigDict,
    TomlConfigSettingsSource,
)

from data_pipelines.processing.transcript_checks import CheckThresholds
from data_pipelines.processing.transcription_config import TranscriptionConfig
from data_pipelines.splitting.settings import SplittingSettings

REPO_ROOT = Path(__file__).resolve().parents[2]


class AudioSettings(BaseModel):
    """`[audio]` in config.toml: the audio stages 4–6 (m1-transcripts-plan.md §6)."""

    # The series the audio stages run on. An explicit list, so a new series doesn't
    # enter by accident.
    series: list[str]
    diarization_model: str
    # Names of entries in transcription_configs, by effort: the first transcribes whole
    # lessons, each next one only the sections the one before didn't do well enough
    # (m1-transcripts-plan.md §5.6).
    transcription_efforts: list[str] = Field(min_length=1)
    transcription_configs: dict[str, TranscriptionConfig]
    # Shorter lessons are held (`short`). Per-series overrides by slug.
    min_duration_s: float = 600
    series_min_duration_s: dict[str, float] = {}
    # Integrity check thresholds, `[audio.checks]`; guesses until the pilot sets them.
    checks: CheckThresholds = CheckThresholds()

    @model_validator(mode="after")
    def _names_exist(self) -> Self:
        for name in self.transcription_efforts:
            if name not in self.transcription_configs:
                raise ValueError(f"[audio] names transcription config {name!r}, which isn't defined")
        if len(set(self.transcription_efforts)) != len(self.transcription_efforts):
            raise ValueError("[audio] transcription_efforts names a configuration twice")
        unknown = set(self.series_min_duration_s) - set(self.series)
        if unknown:
            raise ValueError(f"[audio] series_min_duration_s names series not in [audio] series: {sorted(unknown)}")
        return self

    def efforts_for(self, config_name: str) -> list[str]:
        """The configurations by effort when whole lessons are done with this one."""
        return [config_name, *(name for name in self.transcription_efforts[1:] if name != config_name)]

    def min_duration_for(self, series_slug: str) -> float:
        return self.series_min_duration_s.get(series_slug, self.min_duration_s)


class Settings(BaseSettings):
    """Secrets come from .env (gitignored); non-secret values come from config.toml
    (committed). See .env.example and config.toml for what belongs where."""

    model_config = SettingsConfigDict(
        env_file=REPO_ROOT / ".env",
        toml_file=REPO_ROOT / "config.toml",
        extra="ignore",
    )

    postgres_user: str = "kol_torah"
    postgres_password: SecretStr
    postgres_host: str = "localhost"
    postgres_port: int = 5432
    postgres_db: str = "kol_torah"

    s3_bucket_name: str
    aws_region: str = "us-east-1"
    aws_user_name: str
    aws_access_key_id: SecretStr
    aws_secret_access_key: SecretStr

    # Root for both the download-staging area and the post-store local cache, keyed
    # by audio_files.storage_key (database-schema.md §4.2). Relative paths resolve
    # against REPO_ROOT, matching POSTGRES_DATA_DIR's convention.
    local_cache_dir: Path = Path("data/audio-cache")

    youtube_api_key: SecretStr

    # Required for diarization — pyannote.audio 4.x unconditionally loads a gated
    # component at pipeline init regardless of clustering method (design.md §3).
    hf_token: SecretStr

    # Only for hosted models (splitting).
    openai_api_key: SecretStr | None = None

    audio: AudioSettings
    splitting: SplittingSettings

    @model_validator(mode="after")
    def _splitting_reads_known_transcriptions(self) -> Self:
        for name in (self.splitting.main, self.splitting.second):
            if name is not None and name not in self.audio.transcription_configs:
                raise ValueError(f"[splitting] reads {name!r}, which isn't in [audio.transcription_configs]")
        return self

    @field_validator("local_cache_dir")
    @classmethod
    def _resolve_local_cache_dir(cls, value: Path) -> Path:
        return value if value.is_absolute() else REPO_ROOT / value

    @classmethod
    def settings_customise_sources(
        cls,
        settings_cls: type[BaseSettings],
        init_settings: PydanticBaseSettingsSource,
        env_settings: PydanticBaseSettingsSource,
        dotenv_settings: PydanticBaseSettingsSource,
        file_secret_settings: PydanticBaseSettingsSource,
    ) -> tuple[PydanticBaseSettingsSource, ...]:
        return (
            init_settings,
            env_settings,
            dotenv_settings,
            TomlConfigSettingsSource(settings_cls),
            file_secret_settings,
        )

    def database_url(self) -> str:
        password = self.postgres_password.get_secret_value()
        return (
            f"postgresql+psycopg://{self.postgres_user}:{password}"
            f"@{self.postgres_host}:{self.postgres_port}/{self.postgres_db}"
        )


@lru_cache
def get_settings() -> Settings:
    # Required fields are populated from env/.env/config.toml at runtime, not
    # passed here; the type checker can't see that, hence the ignore.
    return Settings()  # type: ignore[call-arg]
