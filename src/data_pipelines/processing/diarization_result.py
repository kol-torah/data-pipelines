"""The stored shape of a diarization: what goes in `diarizations.result`. No model code
here, so readers (the admin app, state queries) can load it without torch or pyannote."""

from pydantic import BaseModel

from data_pipelines.processing.turns import DiarizationTurn


class DiarizationParams(BaseModel):
    # No clustering knobs: the checkpoint's own pipeline config pins them (design.md §3).
    model_id: str


class SpeakerEmbedding(BaseModel):
    speaker: str
    # pyannote's centroid for this speaker. None when it had none: a speaker counted in
    # some frames that clustering didn't produce gets a zero vector from pyannote, and a
    # zero vector would look like a real one to a similarity check.
    vector: list[float] | None


class DiarizationOutput(BaseModel):
    turns: list[DiarizationTurn]
    # Kept for the parent plan's attribution check (is this the rabbi's voice?):
    # regenerating them later would mean diarizing the archive again.
    embeddings: list[SpeakerEmbedding]
    decoded_duration_ms: int
    model_id: str
    params: DiarizationParams
    elapsed_s: float
    device: str
