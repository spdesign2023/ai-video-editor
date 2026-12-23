"""Local, media-safe technical analysis built on FFmpeg and FFprobe."""

from datetime import datetime, timezone
from html import escape
import json
from pathlib import Path
import re
import subprocess
from typing import Callable
from backend.local_ai import describe_frame, describe_frames, local_model_status
from backend.media_organizer import classify_item
from backend.media_quality import analyze_audio_quality, analyze_video_quality


VIDEO_EXTS = {".mp4", ".mov", ".mxf", ".avi", ".mkv", ".mts", ".m2ts", ".webm"}
AUDIO_EXTS = {".wav", ".mp3", ".m4a", ".aac", ".flac", ".ogg"}
IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".webp", ".tif", ".tiff", ".bmp"}
SUPPORTED_EXTS = VIDEO_EXTS | AUDIO_EXTS | IMAGE_EXTS


def _run(command: list[str], timeout: int = 60) -> subprocess.CompletedProcess:
    return subprocess.run(command, capture_output=True, text=True, timeout=timeout, errors="replace")


def probe_media(path: Path) -> dict:
    result = _run([
        "ffprobe", "-v", "error", "-show_entries",
        "format=duration,size,format_name:stream=codec_type,codec_name,width,height,r_frame_rate,avg_frame_rate,sample_rate,channels",
        "-of", "json", str(path),
    ])
    if result.returncode:
        return {"probe_error": result.stderr[-500:]}
    try:
        return json.loads(result.stdout or "{}")
    except json.JSONDecodeError:
        return {"probe_error": "FFprobe returned invalid JSON."}


def _safe_stem(name: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]+", "_", Path(name).stem)[:72] or "media"


def _thumbnail(path: Path, output: Path, duration: float, is_image: bool) -> tuple[bool, str | None]:
    output.parent.mkdir(parents=True, exist_ok=True)
    command = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y"]
    if not is_image:
        command += ["-ss", str(max(0.0, duration * 0.35))]
    command += ["-i", str(path), "-frames:v", "1", "-vf", "scale=480:270:force_original_aspect_ratio=decrease,pad=480:270:(ow-iw)/2:(oh-ih)/2", "-q:v", "3", str(output)]
    try:
        result = _run(command, timeout=120)
        if result.returncode == 0 and output.exists():
            return True, None
        return False, result.stderr[-500:] or "FFmpeg did not create a thumbnail."
    except (OSError, subprocess.TimeoutExpired) as exc:
        return False, str(exc)


def _video_samples(path: Path, output_dir: Path, duration: float, stem: str) -> tuple[list[Path], list[float]]:
    sample_times = sorted({round(max(0.0, min(duration - 0.05, duration * fraction)), 3) for fraction in (0.15, 0.5, 0.85)})
    samples = []
    for sample_index, timestamp in enumerate(sample_times, start=1):
        output = output_dir / f"{stem}_sample_{sample_index}.jpg"
        command = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-ss", str(timestamp), "-i", str(path), "-frames:v", "1", "-vf", "scale=480:270:force_original_aspect_ratio=decrease,pad=480:270:(ow-iw)/2:(oh-ih)/2", "-q:v", "3", str(output)]
        try:
            result = _run(command, timeout=120)
            if result.returncode == 0 and output.exists() and output.stat().st_size:
                samples.append(output)
        except (OSError, subprocess.TimeoutExpired):
            continue
    return samples, sample_times


def _scene_cuts(path: Path, duration: float) -> tuple[list[float], str | None]:
    # This is a visual-change detector, not semantic scene understanding.
    command = ["ffmpeg", "-hide_banner", "-loglevel", "info", "-i", str(path), "-vf", "select='gt(scene,0.38)',showinfo", "-an", "-f", "null", "-"]
    try:
        result = _run(command, timeout=max(300, min(7200, int(max(duration, 1) * 5))))
        if result.returncode:
            return [], result.stderr[-500:]
        cuts = []
        for match in re.finditer(r"pts_time:\s*([-+]?[0-9]*\.?[0-9]+)", result.stderr):
            value = float(match.group(1))
            if value > 0 and (not cuts or value - cuts[-1] > 0.5):
                cuts.append(round(value, 3))
        return cuts, None
    except (OSError, subprocess.TimeoutExpired) as exc:
        return [], str(exc)


def analyze_folder(
    source: Path,
    analysis_dir: Path,
    thumbnail_dir: Path,
    progress: Callable[[int, int, str], None] | None = None,
    thumbnail_url: Callable[[str], str] | None = None,
    creative_brief: str = "",
) -> dict:
    source = source.resolve()
    files = sorted((p for p in source.rglob("*") if p.is_file() and p.suffix.lower() in SUPPORTED_EXTS), key=lambda p: str(p).casefold())
    analysis_dir.mkdir(parents=True, exist_ok=True)
    thumbnail_dir.mkdir(parents=True, exist_ok=True)
    ai_status = local_model_status()
    items = []

    for index, path in enumerate(files, start=1):
        kind = "video" if path.suffix.lower() in VIDEO_EXTS else "audio" if path.suffix.lower() in AUDIO_EXTS else "image"
        info = probe_media(path)
        fmt = info.get("format", {})
        streams = info.get("streams", [])
        duration = float(fmt.get("duration", 0) or 0)
        video_stream = next((stream for stream in streams if stream.get("codec_type") == "video"), {})
        audio_stream = next((stream for stream in streams if stream.get("codec_type") == "audio"), {})
        width, height = int(video_stream.get("width", 0) or 0), int(video_stream.get("height", 0) or 0)
        frame_rate = video_stream.get("avg_frame_rate") or video_stream.get("r_frame_rate")
        fps = None
        if frame_rate and "/" in frame_rate:
            numerator, denominator = frame_rate.split("/", 1)
            try:
                fps = round(float(numerator) / float(denominator), 3) if float(denominator) else None
            except (ValueError, ZeroDivisionError):
                fps = None
        tags = []
        if width and height:
            tags.append("portrait" if height > width else "square" if height == width else "landscape")
        if kind == "video" and fps is not None and fps >= 48:
            tags.append("high_frame_rate_possible_slow_motion")
        if audio_stream:
            tags.append("has_audio_track")
        if info.get("probe_error") or (kind == "video" and not duration):
            tags.append("needs_review")

        item = {
            "file_name": path.name,
            "source_path": str(path.resolve()),
            "media_type": kind,
            "duration_seconds": round(duration, 3),
            "width": width or None,
            "height": height or None,
            "frame_rate": fps,
            "video_codec": video_stream.get("codec_name"),
            "audio_codec": audio_stream.get("codec_name"),
            "audio_channels": audio_stream.get("channels"),
            "audio_sample_rate": audio_stream.get("sample_rate"),
            "size_bytes": path.stat().st_size,
            "tags": tags,
            "analysis_method": "local_technical_rules",
        }
        if info.get("probe_error"):
            item["probe_error"] = info["probe_error"]

        thumb_name = f"{index:04d}_{_safe_stem(path.name)}.jpg"
        if kind in {"video", "image"}:
            thumbnail_path = thumbnail_dir / thumb_name
            ok, error = _thumbnail(path, thumbnail_path, duration, kind == "image")
            if ok:
                item["thumbnail_url"] = thumbnail_url(thumb_name) if thumbnail_url else None
                if ai_status["vision_model_installed"]:
                    if kind == "video":
                        frame_paths, sample_times = _video_samples(path, thumbnail_dir, duration, Path(thumb_name).stem)
                        item["frame_sample_seconds"] = sample_times
                        item["ai_analysis"] = describe_frames(frame_paths, creative_brief) if frame_paths else describe_frame(thumbnail_path, creative_brief)
                    else:
                        item["ai_analysis"] = describe_frame(thumbnail_path, creative_brief)
            else:
                item["thumbnail_error"] = error
                if "needs_review" not in tags:
                    tags.append("needs_review")
        if kind == "video":
            cuts, error = _scene_cuts(path, duration)
            item["scene_cut_seconds"] = cuts
            if error:
                item["scene_detection_error"] = error
            vqual = analyze_video_quality(path, duration)
            if audio_stream:
                aqual = analyze_audio_quality(path, duration)
                vqual["audio"] = aqual
                vqual["quality_flags"].extend(aqual.get("audio_flags", []))
            item["quality"] = vqual
            for flag in vqual.get("quality_flags", []):
                if flag not in tags:
                    tags.append(flag)
        elif kind == "audio":
            aqual = analyze_audio_quality(path, duration)
            item["quality"] = {"audio": aqual, "quality_flags": aqual.get("audio_flags", [])}
            for flag in aqual.get("audio_flags", []):
                if flag not in tags:
                    tags.append(flag)
        item["classification"] = classify_item(item)
        items.append(item)
        if progress:
            progress(index, len(files), path.name)

    report = {
        "created_at": datetime.now(timezone.utc).isoformat(),
        "source_folder": str(source),
        "media_count": len(items),
        "video_count": sum(item["media_type"] == "video" for item in items),
        "audio_count": sum(item["media_type"] == "audio" for item in items),
        "image_count": sum(item["media_type"] == "image" for item in items),
        "ai_model": ai_status["vision_model"] if ai_status["vision_model_installed"] else None,
        "ai_analyzed_count": sum("ai_analysis" in item and "error" not in item["ai_analysis"] for item in items),
        "local_ai_available": ai_status["ollama_available"],
        "items": items,
        "limitations": [
            "Scene cuts are detected from visual changes; they are not semantic scene descriptions.",
            "Video AI describes three sampled frames, not every frame or the audio track. It cannot verify speech or unseen actions; confidence is uncalibrated." if ai_status["vision_model_installed"] else "No local vision model was installed at analysis time, so people, objects, and actions are not AI-classified.",
            "Original source files were read only. No media was moved or modified.",
        ],
    }
    report_path = analysis_dir / "media_analysis.json"
    report_path.write_text(json.dumps(report, indent=2), encoding="utf-8")
    cards = []
    for item in items:
        title = escape(item["file_name"])
        thumb = item.get("thumbnail_url")
        image = f'<img src="{escape(thumb, quote=True)}" alt="">' if thumb else "<div class=missing>No preview</div>"
        facts = f'{escape(item["media_type"])} · {item["duration_seconds"]:.1f}s · {item.get("width") or "?"}×{item.get("height") or "?"}'
        ai_description = item.get("ai_analysis", {}).get("description", "")
        detail = escape(ai_description or ", ".join(item["tags"]) or "no technical tags")
        cards.append(f'<article>{image}<strong>{title}</strong><small>{facts}</small><small>{detail}</small></article>')
    sheet_note = f"Local model descriptions: {report['ai_analyzed_count']} files using {report['ai_model']}. Review AI labels." if report["ai_model"] else "Technical analysis only. Semantic AI classification is not included."
    sheet = "<!doctype html><html><meta charset='utf-8'><title>Media Contact Sheet</title><style>body{font:14px Segoe UI,Arial;background:#111827;color:#f8fafc;margin:24px}main{display:grid;grid-template-columns:repeat(auto-fill,minmax(220px,1fr));gap:16px}article{background:#1f2937;padding:12px;border-radius:10px;display:grid;gap:8px}img{width:100%;aspect-ratio:16/9;object-fit:contain;background:#05080e}small{color:#cbd5e1}.missing{aspect-ratio:16/9;background:#05080e;display:grid;place-items:center}</style><h1>Media contact sheet</h1><p>" + escape(sheet_note) + "</p><main>" + "".join(cards) + "</main></html>"
    (analysis_dir / "contact_sheet.html").write_text(sheet, encoding="utf-8")
    return report
