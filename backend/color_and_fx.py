"""FFmpeg color-grading presets, optional LUT support, and safe clip transition filters."""

from __future__ import annotations

from pathlib import Path


COLOR_PRESETS: dict[str, str] = {
    "none": "",
    "cinematic": "eq=contrast=1.08:brightness=-0.02:saturation=1.10,colorbalance=rs=-0.03:bs=0.04:rh=0.03:bh=-0.02",
    "warm": "eq=contrast=1.04:saturation=1.08,colorbalance=rm=0.05:gm=0.01:bm=-0.05",
    "cool": "eq=contrast=1.05:saturation=0.96,colorbalance=rm=-0.04:gm=0.00:bm=0.06",
    "vibrant": "eq=contrast=1.06:saturation=1.22:brightness=0.01",
    "moody": "eq=contrast=1.14:brightness=-0.04:saturation=0.88,colorbalance=rs=-0.02:bs=0.03",
    "high_contrast": "eq=contrast=1.18:brightness=-0.01:saturation=1.04",
}


def build_color_filter(preset: str = "none", lut_path: Path | None = None) -> str:
    """Return an FFmpeg video filter fragment for the requested color grade preset or LUT."""
    parts: list[str] = []
    if lut_path is not None:
        resolved = lut_path.resolve()
        if not resolved.is_file() or resolved.suffix.lower() not in {".cube", ".3dl"}:
            raise ValueError("LUT file must be an existing .cube or .3dl file.")
        escaped = str(resolved).replace("\\", "/").replace(":", "\\:")
        parts.append(f"lut3d=file='{escaped}'")
    grade = COLOR_PRESETS.get(preset, "")
    if grade:
        parts.append(grade)
    return ",".join(parts)


def build_fade_filter(segment_duration: float, fade_in: float = 0.0, fade_out: float = 0.0) -> str:
    """Return optional fade-in/fade-out video filter fragment for a clip."""
    parts: list[str] = []
    if fade_in > 0 and segment_duration > fade_in:
        parts.append(f"fade=t=in:st=0:d={fade_in:.3f}")
    if fade_out > 0 and segment_duration > fade_out:
        start = max(0.0, segment_duration - fade_out)
        parts.append(f"fade=t=out:st={start:.3f}:d={fade_out:.3f}")
    return ",".join(parts)
