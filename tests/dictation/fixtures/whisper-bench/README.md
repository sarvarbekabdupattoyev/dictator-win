# Whisper benchmark clips

Nine clips for `scripts/bench_whisper.py` (the native Whisper engine against faster-whisper, T09): Uzbek, Russian and
English, about 5, 15 and 60 seconds each. `clips.json` lists each clip's language, length, reference transcript,
source utterances and SHA-256 (the script refuses a clip whose hash differs).

- Source: **FLEURS** (Google), the `dev` split of `uz_uz`, `ru_ru` and `en_us`, from
  <https://huggingface.co/datasets/google/fleurs> — read speech by consenting volunteers; no personal recordings.
  Conneau et al., "FLEURS: Few-shot Learning Evaluation of Universal Representations of Speech", 2022.
- License: **CC BY 4.0** (<https://creativecommons.org/licenses/by/4.0/>). Changes: utterances chosen by length, the
  60-second clips joined from several utterances with 0.4 s of silence between them, re-encoded as Opus
  (24 kbit/s, 16 kHz mono). The reference text is FLEURS' raw transcription, unchanged.
- Made with `uv run python scripts/bench_whisper.py clips --fleurs <dir>`, where `<dir>` holds `en_us/`, `ru_ru/`,
  `uz_uz/`, each with FLEURS' `dev.tsv` and the WAV files of the start of `audio/dev.tar.gz`.
