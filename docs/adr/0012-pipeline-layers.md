# 0012. pipeline.py passes --layers to render.py and reports the manifest

2026-11-28. A caller (video-production-agent, which reaches this skill only through `pipeline.py`) needs the per-group transparent layers and their manifest without calling `render.py` itself.

## Context

`render.py --layers` exists since 0.19.0 (ADR 0010) but `pipeline.py` had no such flag and its result had no place for the manifest.

## Decision

- `pipeline.py --layers` appends `--layers` to the arguments of the `draw` step (render.py). Everything about the layers stays render.py's: which compositions allow it, the refusals (`--fast`, an unsupported composition, existing files without `--overwrite`), the files, the probe checks and the `layers@1` manifest.
- The result gains `layers`: `null`, or render.py's `{manifest, files}` unchanged. A run without `--layers` carries `"layers": null` and nothing else changes: the same render.py command line, so the same files.
- The layers sit next to the render: `<out-dir>/<stem>_<comp>.layers/` and `<out-dir>/<stem>_<comp>.layers.json`.
- The `deliver` step still takes the composite. The layers are not delivered or checked against a platform template: they are material for an editor, not a deliverable.

## Consequences

- The contract changes additively: `pipeline` gains the `layers` option and the `layers` result key. No existing string is edited.
- Measured: see the pull request (pipeline.py against analyze.py then render.py: the composite's per-frame md5 and each layer's per-frame md5, and the manifests).
