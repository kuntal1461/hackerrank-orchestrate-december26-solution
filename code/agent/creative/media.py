"""Cached factual media descriptions (M04-T02/T03). Case-independent: one inspection per file, keyed by content hash,
model + digest, prompt version and inference options. Marketing interpretation per case is the agent's job.

Videos: metadata and evenly spaced keyframes via the bundled ffmpeg of ``imageio-ffmpeg`` (ADR-006). Audio is
detected but NOT analysed (no local speech model) - recorded as such, never described. A failed inspection is
stored as failed and never turned into a description.
"""

from __future__ import annotations

import hashlib
import json
import re
import subprocess
from pathlib import Path

from pydantic import BaseModel, ConfigDict

from agent.config import CODE_DIR, ModelRole
from agent.llm.gateway import ModelGateway
from agent.llm.types import Message, ModelRequest
from agent.tracing.run import RunContext

MEDIA_PROMPT = "describe_media.v1"
FRAMES = (0.1, 0.35, 0.6, 0.85)
MAX_SIDE = 768


class MediaFacts(BaseModel):
    model_config = ConfigDict(extra="forbid")
    visible_text: list[str]
    products: list[str]
    people: str | None
    setting: str
    promotional_claims: list[str]
    call_to_action: str | None
    brand_visible: bool
    summary: str


class MediaDescription(BaseModel):
    model_config = ConfigDict(extra="forbid")
    path: str  # relative to the dataset dir
    sha256: str
    kind: str  # image | video
    status: str  # described | failed
    duration_s: float | None = None
    has_audio: bool | None = None
    audio: str = "not analysed (no local speech model)"
    frames_s: list[float] = []
    facts: MediaFacts | None = None
    error: str | None = None
    model: str | None = None
    model_digest: str | None = None
    prompt_version: str = MEDIA_PROMPT


def _ffmpeg() -> str:
    import imageio_ffmpeg
    return imageio_ffmpeg.get_ffmpeg_exe()


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def probe(path: Path) -> tuple[float | None, bool]:
    err = subprocess.run([_ffmpeg(), "-hide_banner", "-i", str(path)], capture_output=True, text=True).stderr
    m = re.search(r"Duration: (\d+):(\d+):([\d.]+)", err)
    dur = int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3)) if m else None
    return dur, bool(re.search(r"Stream #.*Audio:", err))


def _frame(src: Path, out: Path, at_s: float | None) -> Path:
    cmd = [_ffmpeg(), "-hide_banner", "-loglevel", "error", "-y"]
    if at_s is not None:
        cmd += ["-ss", f"{at_s:.2f}"]
    cmd += ["-i", str(src), "-frames:v", "1", "-vf",
            f"scale='if(gt(iw,ih),min({MAX_SIDE},iw),-2)':'if(gt(iw,ih),-2,min({MAX_SIDE},ih))'", "-q:v", "3", str(out)]
    subprocess.run(cmd, check=True, capture_output=True)
    if not out.exists() or out.stat().st_size == 0:
        raise RuntimeError(f"ffmpeg produced no frame for {src.name}")
    return out


def describe(path: Path, dataset_dir: Path, run: RunContext, gw: ModelGateway, cache_dir: Path) -> MediaDescription:
    digest = sha256(path)
    cfg = gw.cfg
    key = hashlib.sha256(json.dumps([digest, gw.provider.model, getattr(gw.provider, "digest", None), MEDIA_PROMPT,
                                     cfg.temperature, cfg.num_ctx, FRAMES, MAX_SIDE]).encode()).hexdigest()
    cached = cache_dir / "descriptions" / f"{key}.json"
    if cached.exists():
        return MediaDescription.model_validate_json(cached.read_text(encoding="utf-8"))
    rel = str(path.relative_to(dataset_dir))
    kind = "video" if path.suffix.lower() in (".mp4", ".mov", ".webm") else "image"
    desc = MediaDescription(path=rel, sha256=digest, kind=kind, status="failed", model=gw.provider.model,
                            model_digest=getattr(gw.provider, "digest", None))
    case = run.start_case(f"media_{digest[:12]}", None, media=rel)
    try:
        frames_dir = cache_dir / "frames"
        frames_dir.mkdir(parents=True, exist_ok=True)
        if kind == "video":
            dur, audio = probe(path)
            desc.duration_s, desc.has_audio = dur, audio
            times = [round((dur or 1) * f, 2) for f in FRAMES]
            imgs = [_frame(path, frames_dir / f"{digest[:16]}_{i}.jpg", t) for i, t in enumerate(times)]
            desc.frames_s = times
            ask = (f"These {len(imgs)} frames come from one video ad ({dur:.0f} s), in time order at {times} seconds. "
                   "Describe only what is visible.")
        else:
            imgs = [_frame(path, frames_dir / f"{digest[:16]}_img.jpg", None)]
            ask = "This is one image ad. Describe only what is visible."
        req = ModelRequest(role=ModelRole.CREATIVE, messages=(
            Message(role="system", content=(CODE_DIR / "prompts" / f"{MEDIA_PROMPT}.md").read_text(encoding="utf-8")),
            Message(role="user", content=ask, images=tuple(str(i) for i in imgs))),
            json_schema=MediaFacts.model_json_schema(), max_output_tokens=500, purpose="describe_media",
            prompt_version=MEDIA_PROMPT, case_id=None)
        desc.facts = MediaFacts.model_validate_json(gw.complete(case, req).text)
        desc.status = "described"
        case.end("ok")
    except Exception as exc:  # recorded as failed; never invented
        desc.error = f"{type(exc).__name__}: {exc}"[:300]
        case.event("error", where="describe_media", error=desc.error)
        case.end("error")
    cached.parent.mkdir(parents=True, exist_ok=True)
    if desc.status == "described":  # failures are retried next time, not cached
        cached.write_text(desc.model_dump_json(indent=1), encoding="utf-8")
    return desc


def load_descriptions(cache_dir: Path) -> dict[str, MediaDescription]:
    """path (relative to the dataset dir) -> description, from the cache only."""
    out = {}
    for f in (cache_dir / "descriptions").glob("*.json"):
        d = MediaDescription.model_validate_json(f.read_text(encoding="utf-8"))
        out[d.path] = d
    return out
