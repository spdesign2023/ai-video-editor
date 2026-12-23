"""Automated post-render quality control engine (FFmpeg/FFprobe based)."""

from __future__ import annotations

from datetime import datetime, timezone
import json
from pathlib import Path
import re
import subprocess


def _run(command: list[str], timeout: int = 180) -> subprocess.CompletedProcess:
    return subprocess.run(command, capture_output=True, text=True, timeout=timeout, errors="replace")


def _probe(path: Path) -> dict:
    proc = _run([
        "ffprobe", "-v", "error",
        "-show_entries", "format=duration,size:stream=codec_type,codec_name,width,height,r_frame_rate,avg_frame_rate,sample_rate,channels",
        "-of", "json", str(path),
    ], timeout=45)
    if proc.returncode != 0:
        return {"probe_error": proc.stderr[-500:]}
    try:
        return json.loads(proc.stdout or "{}")
    except json.JSONDecodeError:
        return {"probe_error": "Invalid FFprobe JSON output."}


def run_export_qc(
    output_path: Path,
    expected_width: int | None = None,
    expected_height: int | None = None,
    target_duration_seconds: float | None = None,
    source_clips: list[str] | None = None,
) -> dict:
    """Run automated technical QC on a rendered video file."""
    path = Path(output_path).resolve()
    errors: list[str] = []
    warnings: list[str] = []
    checks: dict = {}

    if not path.is_file() or path.stat().st_size == 0:
        return {
            "checked_at": datetime.now(timezone.utc).isoformat(),
            "output_path": str(path),
            "status": "failed",
            "errors": ["Output video file is missing or empty."],
            "warnings": [],
            "checks": {},
        }

    # 1. Missing source media check
    missing_sources: list[str] = []
    for src in source_clips or []:
        if not Path(src).is_file():
            missing_sources.append(src)
    checks["missing_media"] = missing_sources
    if missing_sources:
        warnings.append(f"{len(missing_sources)} referenced source file(s) are missing.")

    # 2. Stream / resolution / duration check
    probe = _probe(path)
    if probe.get("probe_error"):
        errors.append(f"FFprobe failed: {probe['probe_error']}")
        return {
            "checked_at": datetime.now(timezone.utc).isoformat(),
            "output_path": str(path),
            "status": "failed",
            "errors": errors,
            "warnings": warnings,
            "checks": checks,
        }

    streams = probe.get("streams", [])
    vstream = next((s for s in streams if s.get("codec_type") == "video"), {})
    astream = next((s for s in streams if s.get("codec_type") == "audio"), {})
    duration = float(probe.get("format", {}).get("duration", 0) or 0)
    width = int(vstream.get("width", 0) or 0)
    height = int(vstream.get("height", 0) or 0)

    checks["duration_seconds"] = round(duration, 3)
    checks["width"] = width
    checks["height"] = height
    checks["video_codec"] = vstream.get("codec_name")
    checks["has_audio"] = bool(astream)
    checks["audio_codec"] = astream.get("codec_name")

    if not vstream:
        errors.append("Output has no video stream.")
    if not astream:
        warnings.append("Output has no audio stream.")
    if expected_width and width != expected_width:
        warnings.append(f"Width mismatch: expected {expected_width}, got {width}.")
    if expected_height and height != expected_height:
        warnings.append(f"Height mismatch: expected {expected_height}, got {height}.")
    if target_duration_seconds is not None and abs(duration - target_duration_seconds) > max(1.5, target_duration_seconds * 0.08):
        warnings.append(f"Duration mismatch: target {target_duration_seconds:.1f}s, got {duration:.1f}s.")

    # 3. Black-frame detection
    black_segments: list[dict] = []
    if vstream and duration > 0:
        bproc = _run([
            "ffmpeg", "-hide_banner", "-loglevel", "info",
            "-i", str(path),
            "-vf", "blackdetect=d=0.4:pix_th=0.10",
            "-an", "-f", "null", "-",
        ], timeout=max(90, int(duration * 3)))
        for match in re.finditer(
            r"black_start:([0-9.]+)\s+black_end:([0-9.]+)\s+black_duration:([0-9.]+)",
            bproc.stderr or "",
        ):
            black_segments.append({
                "start": round(float(match.group(1)), 3),
                "end": round(float(match.group(2)), 3),
                "duration": round(float(match.group(3)), 3),
            })
        black_total = round(sum(s["duration"] for s in black_segments), 3)
        checks["black_segments"] = black_segments
        checks["black_seconds_total"] = black_total
        if black_total >= max(1.0, duration * 0.15):
            warnings.append(f"Detected {black_total:.2f}s of black frames ({len(black_segments)} segment(s)).")

    # 4. Audio silence & clipping check
    silence_segments: list[dict] = []
    peak_db = None
    if astream and duration > 0:
        aproc = _run([
            "ffmpeg", "-hide_banner", "-loglevel", "info",
            "-i", str(path),
            "-af", "silencedetect=noise=-45dB:d=1.0,astats=metadata=0:reset=0",
            "-vn", "-f", "null", "-",
        ], timeout=max(90, int(duration * 3)))
        stderr = aproc.stderr or ""
        peaks = re.findall(r"Peak level dB:\s*(-?[0-9]+(?:\.[0-9]+)?|-inf)", stderr)
        if peaks:
            peak_db = -120.0 if peaks[-1] == "-inf" else round(float(peaks[-1]), 2)
        for match in re.finditer(r"silence_end:\s*([0-9.]+)\s*\|\s*silence_duration:\s*([0-9.]+)", stderr):
            end_t = float(match.group(1))
            dur_t = float(match.group(2))
            silence_segments.append({
                "start": round(max(0.0, end_t - dur_t), 3),
                "end": round(end_t, 3),
                "duration": round(dur_t, 3),
            })
        checks["peak_db"] = peak_db
        checks["silence_segments"] = silence_segments
        if peak_db is not None and peak_db >= -0.2:
            warnings.append(f"Possible audio clipping detected (peak {peak_db:.2f} dB).")
        if silence_segments:
            warnings.append(f"Detected {len(silence_segments)} silent section(s) >= 1.0s.")

    status = "failed" if errors else ("passed_with_warnings" if warnings else "passed")
    return {
        "checked_at": datetime.now(timezone.utc).isoformat(),
        "output_path": str(path),
        "status": status,
        "errors": errors,
        "warnings": warnings,
        "checks": checks,
        "note": "Automated technical QC only; review pacing, spelling, and creative aesthetics visually.",
    }
