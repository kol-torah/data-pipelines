# Lesson 13 (r-ariel-q-a): timing regression fixtures

Exported 2026-12-21 (m1-transcripts-plan.md §10), before the old lab was removed.

- `lab_diarization.json.gz`: the old lab's diarization (`lab.lab_jobs` 8, 2026-10-07),
  a `DiarizationResult` with 1,393 turns.
- `lab_longform_transcript.json.gz`: the old lab's long-form transcript (`lab.lab_jobs` 7),
  ivrit-ai whisper-large-v3-turbo, beam 5, one pass over the whole file. About 29.5 s
  early throughout: the shift that led to windowed transcription.
- `windowed_transcript.json.gz`: the M1 windowed transcript (`transcripts` 2,
  `turbo_greedy`, fallback `large_v3_beam5`), a `WindowedTranscript`. Window 0 (the
  intro) is a repetition loop the fallback couldn't fix; window 77 was a held
  character, fixed by the fallback.
