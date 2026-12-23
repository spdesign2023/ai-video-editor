"""Non-destructive SSD editing proxy generator with resume support."""

from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import subprocess
from typing import Callable


_NVENC_AVAILABLE: bool | None = None


def has_nvenc() -> bool:
    """Check once whether FFmpeg reports h264_nvenc support on this machine."""
    global _NVENC_AVAILABLE
    if _NVENC_AVAILABLE is not None:
        return _NVENC_AVAILABLE
    try:
        proc = subprocess.run(
            ["ffmpeg", "-hide_banner", "-encoders"],
            capture_output=True,
            text=True,
            timeout=15,
            errors="replace",
        )
        _NVENC_AVAILABLE = proc.returncode == 0 and "h264_nvenc" in (proc.stdout or "")
    except (OSError, subprocess.TimeoutExpired):
        _NVENC_AVAILABLE = False
    return _NVENC_AVAILABLE


def _proxy_filename(source_path: Path) -> str:
    digest = hashlib.sha1(str(source_path.resolve()).encode("utf-8")).hexdigest()[:10]
    safe_stem = "".join(ch if ch.isalnum() or ch in "._-" else "_" for ch in source_path.stem)[:48] or "clip"
    return f"{safe_stem}_{digest}_proxy.mp4"


def create_proxy(
    source_path: Path,
    proxy_dir: Path,
    max_width: int = 1280,
    prefer_nvenc: bool = True,
    overwrite: bool = False,
) -> dict:
    """Create a lightweight MP4 editing proxy without touching the original file."""
    source = source_path.resolve()
    if not source.is_file():
        return {"source_path": str(source), "status": "missing", "error": "Source file not found."}

    proxy_dir.mkdir(parents=True, exist_ok=True)
    target = proxy_dir / _proxy_filename(source)
    if target.is_file() and target.stat().st_size > 0 and not overwrite:
        return {
            "source_path": str(source),
            "proxy_path": str(target.resolve()),
            "status": "skipped_existing",
            "size_bytes": target.stat().st_size,
        }

    use_nvenc = bool(prefer_nvenc and has_nvenc())
    vf = f"scale='min({max_width},iw)':-2,format=yuv420p"
    cmd = [
        "ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
        "-i", str(source),
        "-vf", vf,
    ]
    if use_nvenc:
        cmd += ["-c:v", "h264_nvenc", "-preset", "p4", "-cq", "26"]
    else:
        cmd += ["-c:v", "libx264", "-preset", "ultrafast", "-crf", "26"]
    cmd += ["-c:a", "aac", "-b:a", "128k", "-movflags", "+faststart", str(target)]

    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=600, errors="replace")
        # If NVENC fails at runtime (e.g. driver/session limit), fall back safely to libx264.
        if proc.returncode != 0 and use_nvenc:
            use_nvenc = False
            fallback_cmd = [
                "ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
                "-i", str(source),
                "-vf", vf,
                "-c:v", "libx264", "-preset", "ultrafast", "-crf", "26",
                "-c:a", "aac", "-b:a", "128k", "-movflags", "+faststart", str(target),
            ]
            proc = subprocess.run(fallback_cmd, capture_output=True, text=True, timeout=600, errors="replace")

        if proc.returncode != 0 or not target.is_file() or target.stat().st_size == 0:
            target.unlink(missing_ok=True)
            return {
                "source_path": str(source),
                "status": "failed",
                "error": (proc.stderr or "FFmpeg proxy creation failed.")[-500:],
            }
        return {
            "source_path": str(source),
            "proxy_path": str(target.resolve()),
            "status": "created",
            "encoder": "h264_nvenc" if use_nvenc else "libx264",
            "size_bytes": target.stat().st_size,
        }
    except (OSError, subprocess.TimeoutExpired) as exc:
        target.unlink(missing_ok=True)
        return {"source_path": str(source), "status": "failed", "error": str(exc)}


def generate_proxies_for_report(
    report: dict,
    proxy_dir: Path,
    max_width: int = 1280,
    prefer_nvenc: bool = True,
    overwrite: bool = False,
    progress: Callable[[int, int, str], None] | None = None,
) -> dict:
    """Generate/resume proxies for all video items in an analysis report."""
    videos = [item for item in report.get("items", []) if item.get("media_type") == "video"]
    results: list[dict] = []
    for index, item in enumerate(videos, start=1):
        source = Path(item["source_path"])
        entry = create_proxy(source, proxy_dir, max_width=max_width, prefer_nvenc=prefer_nvenc, overwrite=overwrite)
        results.append(entry)
        if progress:
            progress(index, len(videos), source.name)

    manifest = {
        "created_at": datetime.now(timezone.utc).isoformat(),
        "proxy_dir": str(proxy_dir.resolve()),
        "max_width": max_width,
        "video_count": len(videos),
        "created_count": sum(r["status"] == "created" for r in results),
        "skipped_count": sum(r["status"] == "skipped_existing" for r in results),
        "failed_count": sum(r["status"] == "failed" for r in results),
        "missing_count": sum(r["status"] == "missing" for r in results),
        "items": results,
    }
    proxy_dir.mkdir(parents=True, exist_ok=True)
    (proxy_dir / "proxy_manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    return manifest
