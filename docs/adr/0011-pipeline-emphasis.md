# 0011. pipeline.py passes the word and emphasis inputs to analyze.py

2026-11-28. A caller (video-production-agent, which reaches this skill only through `pipeline.py`) needs the Emphasis composition without calling `analyze.py` and `render.py` itself.

## Context

`analyze.py --words / --emphasis / --emphasis-auto` and the `Emphasis` composition exist since 0.19.0, but `pipeline.py` had none of the three flags, so the one-call route could not draw emphasis captions. `--emphasis` needs `--words`, which `pipeline.py` lacked as well.

## Decision

- `pipeline.py` gains `--words`, `--emphasis FILE` and `--emphasis-auto KINDS`. Each is appended to the arguments of the `measure` step (analyze.py) only when given, and means exactly what it means there. The look options (`emphasisStyle`, `bubbles`, `comments`) already travel through `--options`.
- pipeline.py validates nothing of its own: the refusals (`--emphasis` without `--words`, a word that is not a whole timed word of its cue) are analyze.py's, and arrive as a failed `measure` step with `kind: input`.
- A call that gives none of the three flags builds the same analyze.py and render.py command lines as before, so its outputs do not change.

## Consequences

- The contract changes additively: `pipeline` gains the three options. No existing string is edited.
- Measured: see the pull request (pipeline.py against analyze.py then render.py, per-frame md5 of the video and md5 of the audio).
