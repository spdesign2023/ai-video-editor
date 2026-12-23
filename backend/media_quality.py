"""Local FFmpeg-based technical quality inspection for video and audio clips."""

from __future__ import annotations

from pathlib import Path
import re
import subprocess


def _run(command: list[str], timeout: int = 90) -> subprocess.CompletedProcess:
    return subprocess.run(command, capture_output=True, text=True, timeout=timeout, errors="replace")


def analyze_video_quality(path: Path, duration: float, sample_limit_seconds: float = 12.0) -> dict:
    """Measure exposure/luma, black frames, and basic audio presence on a sampled window.

    Keeps processing fast for large shoot folders by inspecting up to `sample_limit_seconds`
    for heavy pixel filters while remaining non-destructive.
    """
    result: dict = {
        "luma_avg": None,
        "black_seconds": 0.0,
        "black_ratio": 0.0,
        "quality_flags": [],
        "quality_note": "FFmpeg sampled technical check; not a full human/semantic QC pass.",
    }
    if duration <= 0:
        result["quality_flags"].append("unreadable_or_zero_duration")
        return result

    window = min(duration, max(1.0, sample_limit_seconds))
    start = max(0.0, (duration - window) / 2.0) if duration > window else 0.0

    # 1. Sampled exposure / black-frame check
    command = [
        "ffmpeg", "-hide_banner", "-loglevel", "info",
        "-ss", f"{start:.3f}", "-t", f"{window:.3f}",
        "-i", str(path),
        "-vf", "fps=2,blackdetect=d=0.4:pix_th=0.10,signalstats,metadata=print:key=lavfi.signalstats.YAVG",
        "-an", "-f", "null", "-",
    ]
    try:
        proc = _run(command, timeout=max(60, int(window * 8)))
        text = proc.stderr or ""
        lumas = [float(m.group(1)) for m in re.finditer(r"lavfi\.signalstats\.YAVG=([0-9]+(?:\.[0-9]+)?)", text)]
        if lumas:
            avg = round(sum(lumas) / len(lumas), 2)
            result["luma_avg"] = avg
            if avg < 24.0:
                result["quality_flags"].append("dark_or_underexposed")
            elif avg > 232.0:
                result["quality_flags"].append("overexposed_or_blown_out")
        black_total = sum(
            float(m.group(1))
            for m in re.finditer(r"black_duration:([0-9]+(?:\.[0-9]+)?)", text)
        )
        result["black_seconds"] = round(black_total, 3)
        ratio = round(min(1.0, black_total / window), 3) if window > 0 else 0.0
        result["black_ratio"] = ratio
        if ratio >= 0.7:
            result["quality_flags"].append("mostly_black")
        elif ratio >= 0.25:
            result["quality_flags"].append("contains_black_frames")
    except (OSError, subprocess.TimeoutExpired) as exc:
        result["video_quality_error"] = str(exc)

    return result


def analyze_audio_quality(path: Path, duration: float, sample_limit_seconds: float = 20.0) -> dict:
    """Measure peak level, RMS level, and silence ratio using FFmpeg astats/silencedetect."""
    result: dict = {
        "peak_db": None,
        "rms_db": None,
        "silence_ratio": None,
        "audio_flags": [],
    }
    if duration <= 0:
        return result

    window = min(duration, max(1.0, sample_limit_seconds))
    command = [
        "ffmpeg", "-hide_banner", "-loglevel", "info",
        "-t", f"{window:.3f}",
        "-i", str(path),
        "-af", "silencedetect=noise=-42dB:d=0.6,astats=metadata=0:reset=0",
        "-vn", "-f", "null", "-",
    ]
    try:
        proc = _run(command, timeout=max(60, int(window * 5)))
        text = proc.stderr or ""
        peak_matches = re.findall(r"Peak level dB:\s*(-?[0-9]+(?:\.[0-9]+)?|-inf)", text)
        rms_matches = re.findall(r"RMS level dB:\s*(-?[0-9]+(?:\.[0-9]+)?|-inf)", text)
        if peak_matches:
            raw_peak = peak_matches[-1]
            result["peak_db"] = -120.0 if raw_peak == "-inf" else round(float(raw_peak), 2)
        if rms_matches:
            raw_rms = rms_matches[-1]
            result["rms_db"] = -120.0 if raw_rms == "-inf" else round(float(raw_rms), 2)
        silence_total = sum(
            float(m.group(1))
            for m in re.finditer(r"silence_duration:\s*([0-9]+(?:\.[0-9]+)?)", text)
        )
        ratio = round(min(1.0, silence_total / window), 3) if window > 0 else 0.0
        result["silence_ratio"] = ratio
        if result["peak_db"] is not None and result["peak_db"] >= -0.3:
            result["audio_flags"].append("possible_clipping")
        if ratio >= 0.85 or (result["rms_db"] is not None and result["rms_db"] <= -55.0):
            result["audio_flags"].append("silent_or_very_quiet")
    except (OSError, subprocess.TimeoutExpired) as exc:
        result["audio_quality_error"] = str(exc)

    return result
