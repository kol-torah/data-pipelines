"""A named transcription configuration (documents/pipelines/audio.md). One entry
under `[audio.transcription_configs.<name>]` in config.toml, stored whole in
`stage_runs.params` and in `transcriptions.result`.

Its own module, without the model code, so config.py can load it without importing
transformers.
"""

from pydantic import BaseModel

from data_pipelines.processing.windows import WindowingParams


class TranscriptionConfig(BaseModel):
    model_id: str
    beam_size: int
    initial_prompt: str | None = None
    # Windows transcribed per forward pass.
    batch_size: int = 16
    # How the turns are cut into windows. Part of the configuration because it changes
    # what the model hears; `[audio.transcription_configs.<name>.windowing]` in TOML.
    windowing: WindowingParams = WindowingParams()
