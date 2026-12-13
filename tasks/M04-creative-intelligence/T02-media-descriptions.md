# M04-T02/T03 Cached factual media descriptions (images + video keyframes)

**Status:** REVIEW (approved 2026-12-12)

## Objective
Each media file is inspected once by the vision model (`qwen3-vl:4b-instruct`), producing a factual description: visible text and copy, products, promotional claims, CTA and setting. Videos are described from keyframes. Case-specific marketing interpretation is left to the agent.

## Scope
- `agent/creative/media.py`: per-file sha256; video metadata and keyframes via `imageio-ffmpeg` 0.8.2 (bundled ffmpeg 9.0, verified on a dataset MP4). Frames are taken at evenly spaced times, plus video-segment boundaries when segment data exists. Audio presence is recorded, but audio is **not analysed** (no local speech model; stated, never invented).
- `describe_asset(...)`: a structured JSON schema and a cache key of content hash, model, digest, prompt version and inference options. A failed inspection is recorded as failed and never described.
- Agent context: the descriptions of the case's campaign ads are attached as citable facts (`ad_id` plus media file).

## Acceptance criteria
- [ ] Descriptions for the pilot cases' media; a cache hit on rerun; failures recorded honestly.
- [ ] `imageio-ffmpeg` added to requirements, ADR-006 updated, fresh-venv install verified.

## Validation results
- Pilot creative phase (`code/.work/agent/traces/20261212T214806Z-creative`): 17 files described live by qwen3-vl:4b-instruct, 0 failures. Videos (4 keyframes each): mean 78 s, about 4.5 k input tokens. Images: mean 24 s.
- Pass 2 reused the cache for all 18 pilot files (creative phase 0.0 s).
- Audio is detected (`has_audio`) and recorded as "not analysed (no local speech model)".
- **Quality caveat:** one video's `setting` ("parking lot") contradicts its own `summary` ("airport"). Facts are model output and are labelled as such.
- `tests/test_agent_pieces.py::test_video_keyframes_and_audio_probe` passes (part of the 208).
