"""Subject-aware smart reframing using FFmpeg edge/detail energy (zero extra dependencies).

When reframing landscape footage (e.g. 16:9) into vertical Reels (9:16), square (1:1),
or 4:5 feed, blind center-cropping can cut off off-center subjects. This module samples
frames, scores visual detail/edge density across horizontal candidate windows, and picks
the crop X-offset that best preserves the active subject.
"""

from __future__ import annotations

from pathlib import Path
import re
import subprocess


def compute_smart_crop_offset(
    video_path: Path,
    src_w: int,
    src_h: int,
    target_w: int,
    target_h: int,
    sample_time: float = 1.0,
) -> dict:
    """Return normalized crop anchor (`x_ratio` in [0..1]) and FFmpeg crop expression."""
    default = {
        "x_ratio": 0.5,
        "y_ratio": 0.5,
        "method": "center_default",
        "crop_filter": f"scale={target_w}:{target_h}:force_original_aspect_ratio=increase,crop={target_w}:{target_h}",
    }
    if src_w <= 0 or src_h <= 0 or target_w <= 0 or target_h <= 0:
        return default

    src_aspect = src_w / src_h
    tgt_aspect = target_w / target_h

    # Only need horizontal smart-crop when source is noticeably wider than target (e.g. 16:9 -> 9:16 / 1:1 / 4:5)
    if src_aspect <= tgt_aspect * 1.12:
        return default

    # Compute scaled dimensions that fill target frame
    scale = max(target_w / src_w, target_h / src_h)
    scaled_w = max(target_w, round(src_w * scale))
    slack_x = scaled_w - target_w
    if slack_x < 16:
        return default

    # Score 5 candidate horizontal windows using edge/detail energy via FFmpeg edgedetect + YAVG
    candidates = [0.0, 0.25, 0.5, 0.75, 1.0]
    scores: list[tuple[float, float]] = []
    probe_w = 320
    probe_h = max(64, round(probe_w / src_aspect))
    win_w = max(48, round(probe_h * tgt_aspect))
    win_slack = max(0, probe_w - win_w)

    for ratio in candidates:
        x_pos = round(win_slack * ratio)
        vf = f"scale={probe_w}:{probe_h},crop={win_w}:{probe_h}:{x_pos}:0,edgedetect=low=0.08:high=0.22,signalstats,metadata=print:key=lavfi.signalstats.YAVG"
        cmd = [
            "ffmpeg", "-hide_banner", "-loglevel", "info",
            "-ss", f"{max(0.0, sample_time):.3f}",
            "-i", str(video_path),
            "-frames:v", "1",
            "-vf", vf,
            "-an", "-f", "null", "-",
        ]
        try:
            proc = subprocess.run(cmd, capture_output=True, text=True, timeout=20, errors="replace")
            matches = re.findall(r"lavfi\.signalstats\.YAVG=([0-9]+(?:\.[0-9]+)?)", proc.stderr or "")
            energy = float(matches[-1]) if matches else 0.0
        except Exception:
            energy = 0.0
        # Slight center prior (5% bonus) so ties stay nicely balanced.
        prior = 1.05 if ratio == 0.5 else (1.02 if ratio in (0.25, 0.75) else 1.0)
        scores.append((energy * prior, ratio))

    best_score, best_ratio = max(scores, key=lambda pair: pair[0])
    if best_score <= 0.0:
        return default

    crop_x_px = round(slack_x * best_ratio)
    return {
        "x_ratio": best_ratio,
        "y_ratio": 0.5,
        "crop_x_px": crop_x_px,
        "method": "edge_energy_smart_crop",
        "crop_filter": f"scale={target_w}:{target_h}:force_original_aspect_ratio=increase,crop={target_w}:{target_h}:{crop_x_px}:(ih-{target_h})/2",
        "scores": {str(r): round(s, 3) for s, r in scores},
    }
