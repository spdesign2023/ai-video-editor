"""FFmpeg silence/dead-air removal, auto-caption SRT generation, and optional whisper.cpp bridge.

Zero extra Python dependencies required:
- Dead-air removal uses FFmpeg `silencedetect`.
- Voice-over captions convert `edge-tts` timing `.jsonl` files into exact `.srt` subtitles.
- Local speech-to-text checks for a standalone `whisper-cli.exe` / `whisper-cpp` binary if installed.
"""

from __future__ import annotations

from datetime import datetime, timezone
import json
from pathlib import Path
import re
import shutil
import subprocess
from uuid import uuid4


def _format_srt_time(seconds: float) -> str:
    ms_total = max(0, round(seconds * 1000))
    hours, rem = divmod(ms_total, 3_600_000)
    minutes, rem = divmod(rem, 60_000)
    secs, ms = divmod(rem, 1000)
    return f"{hours:02d}:{minutes:02d}:{secs:02d},{ms:03d}"


def _probe_duration(path: Path) -> float:
    try:
        proc = subprocess.run(
            ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "json", str(path)],
            capture_output=True, text=True, timeout=30, errors="replace",
        )
        return float((json.loads(proc.stdout or "{}").get("format") or {}).get("duration", 0) or 0)
    except Exception:
        return 0.0


def detect_silences(
    media_path: Path,
    noise_db: float = -35.0,
    min_silence_seconds: float = 0.6,
) -> dict:
    """Detect silent spans and return complementary speech/kept segments."""
    src = media_path.resolve()
    if not src.is_file():
        raise FileNotFoundError(f"Media file not found: {src}")
    duration = _probe_duration(src)
    if duration <= 0:
        raise ValueError("Could not read media duration.")

    proc = subprocess.run(
        [
            "ffmpeg", "-hide_banner", "-loglevel", "info",
            "-i", str(src),
            "-af", f"silencedetect=noise={noise_db:.1f}dB:d={min_silence_seconds:.2f}",
            "-vn", "-f", "null", "-",
        ],
        capture_output=True, text=True, timeout=max(90, int(duration * 3)), errors="replace",
    )
    stderr = proc.stderr or ""
    silences: list[dict] = []
    cur_start: float | None = None
    for line in stderr.splitlines():
        m_start = re.search(r"silence_start:\s*([0-9.]+)", line)
        if m_start:
            cur_start = float(m_start.group(1))
            continue
        m_end = re.search(r"silence_end:\s*([0-9.]+)", line)
        if m_end and cur_start is not None:
            end_t = float(m_end.group(1))
            if end_t > cur_start:
                silences.append({"start": round(cur_start, 3), "end": round(end_t, 3), "duration": round(end_t - cur_start, 3)})
            cur_start = None
    if cur_start is not None and duration > cur_start:
        silences.append({"start": round(cur_start, 3), "end": round(duration, 3), "duration": round(duration - cur_start, 3)})

    kept: list[dict] = []
    cursor = 0.0
    for s in silences:
        if s["start"] - cursor >= 0.25:
            kept.append({"start": round(cursor, 3), "end": round(s["start"], 3)})
        cursor = max(cursor, s["end"])
    if duration - cursor >= 0.25:
        kept.append({"start": round(cursor, 3), "end": round(duration, 3)})

    removed_total = round(sum(s["duration"] for s in silences), 3)
    return {
        "source_path": str(src),
        "original_duration_seconds": round(duration, 3),
        "noise_db": noise_db,
        "min_silence_seconds": min_silence_seconds,
        "silence_count": len(silences),
        "removed_seconds_estimate": removed_total,
        "silences": silences,
        "kept_segments": kept,
    }


def remove_silence_to_mp4(
    media_path: Path,
    output_path: Path,
    noise_db: float = -35.0,
    min_silence_seconds: float = 0.6,
) -> dict:
    """Create a tightened MP4 with detected dead-air silences removed (original untouched)."""
    analysis = detect_silences(media_path, noise_db=noise_db, min_silence_seconds=min_silence_seconds)
    kept = analysis["kept_segments"]
    if not kept:
        raise ValueError("No non-silent segments found to keep.")
    output_path.parent.mkdir(parents=True, exist_ok=True)

    # Use trim/atrim + concat filter for frame-accurate jump cuts
    v_parts, a_parts, labels = [], [], []
    for i, seg in enumerate(kept):
        s, e = seg["start"], seg["end"]
        v_parts.append(f"[0:v]trim=start={s:.3f}:end={e:.3f},setpts=PTS-STARTPTS[v{i}]")
        a_parts.append(f"[0:a]atrim=start={s:.3f}:end={e:.3f},asetpts=PTS-STARTPTS[a{i}]")
        labels.append(f"[v{i}][a{i}]")
    filter_complex = ";".join(v_parts + a_parts) + f";{''.join(labels)}concat=n={len(kept)}:v=1:a=1[outv][outa]"

    cmd = [
        "ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
        "-i", str(media_path.resolve()),
        "-filter_complex", filter_complex,
        "-map", "[outv]", "-map", "[outa]",
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "21",
        "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart",
        str(output_path),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=600, errors="replace")
    if proc.returncode != 0 or not output_path.is_file():
        raise RuntimeError(f"Silence removal render failed: {(proc.stderr or '')[-500:]}")

    new_dur = round(_probe_duration(output_path), 3)
    return {
        **analysis,
        "output_path": str(output_path.resolve()),
        "new_duration_seconds": new_dur,
        "saved_seconds": round(max(0.0, analysis["original_duration_seconds"] - new_dur), 3),
    }


def generate_srt_from_voiceover_timing(timing_jsonl: Path, srt_output: Path) -> dict:
    """Convert an edge-tts `*_timing.jsonl` boundary file into a timed SRT caption file."""
    src = timing_jsonl.resolve()
    if not src.is_file():
        raise FileNotFoundError(f"Timing metadata file not found: {src}")

    cues: list[tuple[float, float, str]] = []
    for raw_line in src.read_text(encoding="utf-8").splitlines():
        raw_line = raw_line.strip()
        if not raw_line:
            continue
        try:
            obj = json.loads(raw_line)
        except json.JSONDecodeError:
            continue
        if obj.get("type") not in ("SentenceBoundary", "WordBoundary"):
            continue
        text = str(obj.get("text", "")).strip()
        if not text:
            continue
        # edge-tts offset/duration are in 100-nanosecond ticks
        start_s = float(obj.get("offset", 0)) / 10_000_000.0
        dur_s = max(0.3, float(obj.get("duration", 0)) / 10_000_000.0)
        cues.append((start_s, start_s + dur_s, text))

    if not cues:
        raise ValueError("No valid caption boundaries found in timing JSONL.")

    srt_lines = []
    for idx, (s, e, text) in enumerate(cues, start=1):
        srt_lines.append(f"{idx}\n{_format_srt_time(s)} --> {_format_srt_time(e)}\n{text}\n")
    srt_output.parent.mkdir(parents=True, exist_ok=True)
    srt_output.write_text("\n".join(srt_lines), encoding="utf-8")
    return {
        "srt_path": str(srt_output.resolve()),
        "cue_count": len(cues),
        "created_at": datetime.now(timezone.utc).isoformat(),
    }


def whisper_cpp_status() -> dict:
    """Check if standalone whisper.cpp binary is installed locally."""
    for name in ("whisper-cli.exe", "whisper-cli", "whisper-cpp", "main.exe"):
        found = shutil.which(name)
        if found:
            return {"available": True, "binary": found}
    return {
        "available": False,
        "binary": None,
        "note": "Optional standalone whisper.cpp binary not found on PATH. Voice-over SRT captions work immediately from edge-tts timing metadata.",
    }


def burn_captions_safe_zone(
    video_path: Path,
    srt_path: Path,
    output_path: Path,
    position: str = "bottom_safe",
) -> dict:
    """Burn SRT subtitles into a video using safe-zone alignment (bottom_safe or top_safe)."""
    if not video_path.is_file() or not srt_path.is_file():
        raise FileNotFoundError("Video or SRT file not found.")
    alignment = 8 if position == "top_safe" else 2
    margin_v = 72
    escaped_srt = str(srt_path.resolve()).replace("\\", "/").replace(":", "\\:")
    style = f"Fontsize=20,PrimaryColour=&H00FFFFFF,OutlineColour=&H00000000,BorderStyle=3,Outline=2,Alignment={alignment},MarginV={margin_v}"
    output_path.parent.mkdir(parents=True, exist_ok=True)
    cmd = [
        "ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
        "-i", str(video_path.resolve()),
        "-vf", f"subtitles='{escaped_srt}':force_style='{style}'",
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "21",
        "-c:a", "copy", "-movflags", "+faststart",
        str(output_path),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=600, errors="replace")
    if proc.returncode != 0 or not output_path.is_file():
        raise RuntimeError(f"Caption burn failed: {(proc.stderr or '')[-500:]}")
    return {
        "output_path": str(output_path.resolve()),
        "position": position,
        "srt_path": str(srt_path.resolve()),
    }
