from pathlib import Path
from datetime import datetime, timezone
import json
import re
import shutil
import subprocess
import tempfile
import time
from uuid import uuid4
from typing import Literal
import asyncio

import edge_tts

from fastapi import BackgroundTasks, FastAPI, HTTPException
from fastapi.responses import FileResponse, HTMLResponse
from pydantic import BaseModel, Field
from backend.media_intelligence import AUDIO_EXTS, IMAGE_EXTS, VIDEO_EXTS, analyze_folder
from backend.media_organizer import RAW_MEDIA_CATEGORIES, organize_report
from backend.proxy_manager import generate_proxies_for_report, has_nvenc
from backend.job_store import JobStore
from backend.creative_brief import parse_creative_brief
from backend.storyboard import build_autonomous_storyboard, build_script_storyboard
from backend.shot_matching import match_storyboard_to_media, save_storyboard_package
from backend.audio_engine import (
    VOICE_CATALOG,
    build_music_mix_filter,
    build_sfx_mix_filter,
    build_voiceover_mix_filter,
    emotion_to_prosody,
    resolve_voice,
)
from backend.color_and_fx import COLOR_PRESETS, build_color_filter, build_fade_filter
from backend.smart_reframe import compute_smart_crop_offset
from backend.quality_control import run_export_qc
from backend.revisions import apply_revision, save_revision_edl
from backend.autonomous_agent import run_autonomous_edit
from backend.brand_presets import get_preset, list_presets, save_custom_preset
from backend.silence_and_captions import (
    burn_captions_safe_zone,
    detect_silences,
    generate_srt_from_voiceover_timing,
    remove_silence_to_mp4,
    whisper_cpp_status,
)
from backend.version_history import compute_edl_diff, load_history, record_snapshot, rollback_to_version

PRESETS_DIR = Path(__file__).resolve().parents[1] / "workspace" / "presets"
from backend.premiere_interchange import find_premiere, list_premiere_installs, write_premiere_auto_open_jsx, write_premiere_xml
from backend.after_effects import (
    AE_EFFECT_PRESETS,
    find_after_effects,
    list_after_effects_installs,
    write_after_effects_script,
    write_effects_comp_script,
    write_title_template_script,
)
from backend.music_library import auto_select_from_library, generate_local_music_bed, scan_library_folder
from backend.local_ai import local_model_status
from backend.edit_planner import create_plan, save_plan

ROOT = Path(__file__).resolve().parents[1]
WORKSPACE = ROOT / "workspace"
PROJECTS = WORKSPACE / "projects"

JOB_STORE = JobStore(WORKSPACE / "cache" / "jobs")
ANALYSIS_JOBS: dict[str, dict] = {}

app = FastAPI(title="CHARUSAT AI EDITOR", version="0.2.0")


@app.get("/", response_class=HTMLResponse)
def home():
    return HTMLResponse((ROOT / "frontend" / "index.html").read_text(encoding="utf-8"))


@app.get("/choose-folder")
def choose_folder():
    powershell = shutil.which("powershell.exe") or shutil.which("powershell")
    if not powershell:
        raise HTTPException(status_code=503, detail="Windows PowerShell is not available.")
    script = ROOT / "scripts" / "choose_folder.ps1"
    try:
        result = subprocess.run(
            [powershell, "-NoProfile", "-STA", "-ExecutionPolicy", "Bypass", "-File", str(script)],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=300,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except subprocess.TimeoutExpired:
        raise HTTPException(status_code=408, detail="Folder selection timed out.")
    if result.returncode != 0:
        raise HTTPException(status_code=500, detail=result.stderr.strip() or "Could not open the folder picker.")
    selected = result.stdout.strip()
    return {"selected": bool(selected), "path": selected}


class ScanRequest(BaseModel):
    source_folder: str = Field(..., description="Absolute path to the raw shoot folder")
    project_name: str = Field(..., min_length=1, max_length=100)


class ClipChoice(BaseModel):
    source_path: str
    start_seconds: float = Field(default=0, ge=0)
    end_seconds: float | None = Field(default=None, gt=0)
    reason: str | None = Field(default=None, max_length=400)


class ExportRequest(BaseModel):
    project_name: str = Field(..., min_length=1, max_length=100)
    source_folder: str
    clips: list[ClipChoice] = Field(..., min_length=1, max_length=100)
    music_path: str | None = None
    sfx_path: str | None = None
    voiceover_path: str | None = None
    music_volume: float = Field(default=0.42, ge=0.0, le=1.0)
    sfx_volume: float = Field(default=0.55, ge=0.0, le=1.0)
    aspect: str = Field(default="landscape", pattern="^(landscape|portrait|square|feed_4_5)$")
    resolution: str = Field(default="1080", pattern="^(720|1080|2k|4k|custom)$")
    frame_rate: Literal[24, 25, 30, 50, 60] = 30
    custom_width: int | None = Field(default=None, ge=240, le=7680)
    custom_height: int | None = Field(default=None, ge=240, le=7680)
    target_duration_seconds: int | None = Field(default=None, ge=5, le=1800)
    color_grade: Literal["none", "cinematic", "warm", "cool", "vibrant", "moody", "high_contrast"] = "none"
    transition: Literal["cut", "fade"] = "cut"


class OpenPremiereRequest(BaseModel):
    xml_path: str
    preferred_version: str | None = None


class OpenAfterEffectsRequest(BaseModel):
    jsx_path: str


class PlanRequest(BaseModel):
    project_name: str = Field(..., min_length=1, max_length=100)
    creative_brief: str = Field(..., min_length=5, max_length=3000)
    target_duration_seconds: int = Field(default=60, ge=5, le=600)
    aspect: str = Field(default="landscape", pattern="^(landscape|portrait|square|feed_4_5)$")
    voice_language: Literal["Hindi", "Gujarati", "English"] = "Hindi"
    voice_gender: Literal["female", "male"] = "female"


class VoiceoverRequest(BaseModel):
    project_name: str = Field(..., min_length=1, max_length=100)
    script: str = Field(..., min_length=10, max_length=12000)
    voice_language: Literal["Hindi", "Gujarati", "English"] = "Hindi"
    voice_gender: Literal["female", "male"] = "female"
    emotion: str = Field(default="warm, confident, inspiring", max_length=300)


def safe_name(value: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "_", value.strip())
    return cleaned.strip("._") or "untitled_project"


def ffprobe(path: Path) -> dict:
    command = [
        "ffprobe", "-v", "error",
        "-show_entries", "format=duration,size:stream=codec_type,codec_name,width,height,r_frame_rate",
        "-of", "json", str(path)
    ]
    try:
        result = subprocess.run(command, capture_output=True, text=True, timeout=30)
        if result.returncode != 0:
            return {"probe_error": result.stderr[-500:]}
        return json.loads(result.stdout or "{}")
    except Exception as exc:
        return {"probe_error": str(exc)}


@app.get("/catalog/voices-and-grades")
def catalog_voices_and_grades():
    return {
        "voices": [
            {"language": lang, "gender": gender, "voice_id": vid}
            for (lang, gender), vid in VOICE_CATALOG.items()
        ],
        "color_grades": list(COLOR_PRESETS.keys()),
        "transitions": ["cut", "fade"],
    }


@app.get("/adobe/status")
def adobe_status():
    return {
        "premiere_installs": list_premiere_installs(),
        "after_effects_installs": list_after_effects_installs(),
    }


@app.get("/health")
def health():
    ai = local_model_status()
    return {
        "status": "ok",
        "service": "CHARUSAT AI EDITOR",
        "version": app.version,
        "ffmpeg_available": _command_exists("ffmpeg"),
        "ffprobe_available": _command_exists("ffprobe"),
        "nvenc_available": has_nvenc(),
        "local_ai_available": ai["ollama_available"],
        "vision_model": ai["vision_model"],
        "vision_model_installed": ai["vision_model_installed"],
    }


def _command_exists(command: str) -> bool:
    try:
        subprocess.run([command, "-version"], capture_output=True, timeout=5)
        return True
    except Exception:
        return False


def _media_duration(path: Path) -> float:
    info = ffprobe(path)
    try:
        return float(info.get("format", {}).get("duration", 0))
    except (TypeError, ValueError, AttributeError):
        return 0.0


@app.post("/scan")
def scan_folder(request: ScanRequest):
    source = Path(request.source_folder).expanduser()
    if not source.exists() or not source.is_dir():
        raise HTTPException(status_code=400, detail="Source folder does not exist or is not a directory.")

    project_id = safe_name(request.project_name)
    project = PROJECTS / project_id
    for folder in ["01_SOURCE_REFERENCES", "02_ANALYSIS", "03_SELECTS", "04_AUDIO", "05_PROJECT_FILES", "06_EXPORTS", "07_CACHE"]:
        (project / folder).mkdir(parents=True, exist_ok=True)

    media = []
    for path in source.rglob("*"):
        if not path.is_file():
            continue
        ext = path.suffix.lower()
        if ext not in VIDEO_EXTS and ext not in AUDIO_EXTS and ext not in IMAGE_EXTS:
            continue
        entry = {
            "file_name": path.name,
            "source_path": str(path.resolve()),
            "extension": ext,
            "media_type": "video" if ext in VIDEO_EXTS else "audio" if ext in AUDIO_EXTS else "image",
            "size_bytes": path.stat().st_size,
        }
        if ext in VIDEO_EXTS or ext in IMAGE_EXTS:
            entry["technical_metadata"] = ffprobe(path)
        media.append(entry)

    manifest = {
        "project_name": request.project_name,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "source_folder": str(source.resolve()),
        "media_count": len(media),
        "media": media,
        "note": "Technical inventory only. Semantic AI classification is a later phase."
    }
    output = project / "02_ANALYSIS" / f"media_manifest_{datetime.now().strftime('%Y%m%d_%H%M%S')}.json"
    output.write_text(json.dumps(manifest, indent=2), encoding="utf-8")

    return {
        "project_name": request.project_name,
        "media_count": len(media),
        "manifest_path": str(output.resolve()),
        "project_folder": str(project.resolve()),
        "source_folder": str(source.resolve()),
        "media": media,
        "next_phase": "Scene detection, thumbnails and AI semantic classification."
    }


class AnalyzeRequest(BaseModel):
    source_folder: str
    project_name: str = Field(..., min_length=1, max_length=100)
    creative_brief: str = Field(default="", max_length=3000)


def _run_analysis_job(job_id: str, source: Path, analysis_dir: Path, thumbnail_dir: Path, creative_brief: str) -> None:
    job = ANALYSIS_JOBS[job_id]
    try:
        def update(done: int, total: int, file_name: str) -> None:
            patch = {"status": "running", "completed_files": done, "total_files": total, "current_file": file_name}
            job.update(patch)
            JOB_STORE.update(job_id, patch)

        report = analyze_folder(
            source,
            analysis_dir,
            thumbnail_dir,
            progress=update,
            thumbnail_url=lambda name: f"/analysis/{job_id}/thumbnails/{name}",
            creative_brief=creative_brief,
        )
        done_patch = {
            "status": "complete",
            "completed_files": report["media_count"],
            "total_files": report["media_count"],
            "report": report,
            "report_path": str(analysis_dir / "media_analysis.json"),
            "contact_sheet_path": str(analysis_dir / "contact_sheet.html"),
            "contact_sheet_url": f"/analysis/{job_id}/contact-sheet",
        }
        job.update(done_patch)
        JOB_STORE.update(job_id, done_patch)
    except Exception as exc:
        err_patch = {"status": "failed", "error": str(exc)}
        job.update(err_patch)
        JOB_STORE.update(job_id, err_patch)


@app.post("/analyze", status_code=202)
def start_analysis(request: AnalyzeRequest, background_tasks: BackgroundTasks):
    source = Path(request.source_folder).expanduser().resolve()
    if not source.is_dir():
        raise HTTPException(status_code=400, detail="The source folder does not exist.")
    project = PROJECTS / safe_name(request.project_name)
    job_id = uuid4().hex
    run_dir_name = f"analysis_{datetime.now().strftime('%Y%m%d_%H%M%S')}_{job_id[:6]}"
    analysis_dir = project / "02_ANALYSIS" / run_dir_name
    thumbnail_dir = project / "07_CACHE" / run_dir_name / "thumbnails"
    initial = {"job_id": job_id, "project_name": request.project_name, "run_dir_name": run_dir_name, "status": "queued", "completed_files": 0, "total_files": 0}
    ANALYSIS_JOBS[job_id] = initial
    JOB_STORE.save(job_id, initial)
    background_tasks.add_task(_run_analysis_job, job_id, source, analysis_dir, thumbnail_dir, request.creative_brief)
    return {"job_id": job_id, "status": "queued"}


def _get_job(job_id: str) -> dict | None:
    return ANALYSIS_JOBS.get(job_id) or JOB_STORE.get(job_id)


@app.get("/jobs")
def list_jobs(project_name: str | None = None, limit: int = 50):
    return {"jobs": JOB_STORE.list_jobs(limit=min(max(limit, 1), 200), project_name=project_name)}


@app.get("/analysis/{job_id}")
def analysis_status(job_id: str):
    job = _get_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Analysis job not found.")
    return job


@app.get("/analysis/{job_id}/thumbnails/{filename}")
def analysis_thumbnail(job_id: str, filename: str):
    job = _get_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Analysis job not found.")
    project = PROJECTS / safe_name(job.get("project_name", ""))
    path = (project / "07_CACHE" / job["run_dir_name"] / "thumbnails" / Path(filename).name).resolve()
    try:
        path.relative_to((project / "07_CACHE" / job["run_dir_name"] / "thumbnails").resolve())
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid thumbnail path.")
    if not path.is_file():
        raise HTTPException(status_code=404, detail="Thumbnail not found.")
    return FileResponse(path, media_type="image/jpeg")


@app.get("/analysis/{job_id}/contact-sheet")
def analysis_contact_sheet(job_id: str):
    job = _get_job(job_id)
    if not job or not job.get("contact_sheet_path"):
        raise HTTPException(status_code=404, detail="Contact sheet is not ready.")
    path = Path(job["contact_sheet_path"])
    if not path.is_file():
        raise HTTPException(status_code=404, detail="Contact sheet not found.")
    return FileResponse(path, media_type="text/html")


def _latest_report(project: Path) -> tuple[dict, Path]:
    reports = sorted((project / "02_ANALYSIS").glob("analysis_*/media_analysis.json"), key=lambda item: item.stat().st_mtime, reverse=True)
    if not reports:
        raise HTTPException(status_code=400, detail="Run footage analysis for this project first.")
    return json.loads(reports[0].read_text(encoding="utf-8")), reports[0]


class OrganizeRequest(BaseModel):
    mode: Literal["manifest", "copy"] = "manifest"


class ClassificationUpdateRequest(BaseModel):
    overrides: dict[str, str] = Field(..., description="Map of absolute source_path to RAW_MEDIA category name")
    mode: Literal["manifest", "copy"] = "manifest"


class ProxyRequest(BaseModel):
    max_width: int = Field(default=1280, ge=320, le=1920)
    prefer_nvenc: bool = True
    overwrite: bool = False


@app.post("/projects/{project_name}/organize")
def organize_project_media(project_name: str, request: OrganizeRequest):
    project = PROJECTS / safe_name(project_name)
    report, _ = _latest_report(project)
    manifest = organize_report(report, project, mode=request.mode)
    return manifest


@app.patch("/projects/{project_name}/classifications")
def update_project_classifications(project_name: str, request: ClassificationUpdateRequest):
    invalid = sorted({cat for cat in request.overrides.values() if cat not in RAW_MEDIA_CATEGORIES})
    if invalid:
        raise HTTPException(status_code=400, detail=f"Invalid categories: {', '.join(invalid)}. Allowed: {', '.join(RAW_MEDIA_CATEGORIES)}")
    project = PROJECTS / safe_name(project_name)
    report, _ = _latest_report(project)
    return organize_report(report, project, mode=request.mode, overrides=request.overrides)


@app.post("/projects/{project_name}/proxies")
def generate_project_proxies(project_name: str, request: ProxyRequest):
    project = PROJECTS / safe_name(project_name)
    report, _ = _latest_report(project)
    proxy_dir = project / "07_CACHE" / "proxies"
    return generate_proxies_for_report(
        report,
        proxy_dir,
        max_width=request.max_width,
        prefer_nvenc=request.prefer_nvenc,
        overwrite=request.overwrite,
    )


class BriefAnalyzeRequest(BaseModel):
    creative_brief: str = Field(..., min_length=3, max_length=3000)
    target_duration_seconds: int | None = Field(default=None, ge=5, le=600)
    aspect: str | None = Field(default=None, pattern="^(landscape|portrait|square|feed_4_5)$")


class StoryboardRequest(BaseModel):
    creative_brief: str = Field(..., min_length=3, max_length=3000)
    mode: Literal["autonomous", "script"] = "autonomous"
    user_script: str | None = Field(default=None, max_length=12000)
    target_duration_seconds: int | None = Field(default=None, ge=5, le=600)
    aspect: str | None = Field(default=None, pattern="^(landscape|portrait|square|feed_4_5)$")
    top_k: int = Field(default=3, ge=1, le=8)


@app.post("/projects/{project_name}/brief/analyze")
def analyze_project_brief(project_name: str, request: BriefAnalyzeRequest):
    return parse_creative_brief(request.creative_brief, request.target_duration_seconds, request.aspect)


@app.post("/projects/{project_name}/storyboard")
def create_project_storyboard(project_name: str, request: StoryboardRequest):
    brief_info = parse_creative_brief(request.creative_brief, request.target_duration_seconds, request.aspect)
    if request.mode == "script":
        if not (request.user_script and request.user_script.strip()):
            raise HTTPException(status_code=400, detail="Mode A (script) requires a non-empty user_script.")
        return build_script_storyboard(brief_info, request.user_script)
    return build_autonomous_storyboard(brief_info)


@app.post("/projects/{project_name}/storyboard/match")
def match_project_storyboard(project_name: str, request: StoryboardRequest):
    project = PROJECTS / safe_name(project_name)
    report, _ = _latest_report(project)
    brief_info = parse_creative_brief(request.creative_brief, request.target_duration_seconds, request.aspect)
    if request.mode == "script":
        if not (request.user_script and request.user_script.strip()):
            raise HTTPException(status_code=400, detail="Mode A (script) requires a non-empty user_script.")
        board = build_script_storyboard(brief_info, request.user_script)
    else:
        board = build_autonomous_storyboard(brief_info)
    matched = match_storyboard_to_media(board, report, top_k=request.top_k)
    saved = save_storyboard_package(project, matched)
    matched["storyboard_path"] = str(saved.resolve())
    return matched


@app.post("/export")
def export_montage(request: ExportRequest):
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        raise HTTPException(status_code=503, detail="FFmpeg is not available to the running app. Restart the app after installing FFmpeg.")

    source = Path(request.source_folder).expanduser().resolve()
    if not source.is_dir():
        raise HTTPException(status_code=400, detail="The source folder does not exist.")
    music_file = None
    music_probe = None
    if request.music_path:
        music_file = Path(request.music_path).expanduser().resolve()
        try:
            music_file.relative_to(source)
        except ValueError:
            raise HTTPException(status_code=400, detail="The background music file must be inside the scanned source folder.")
        if not music_file.is_file() or music_file.suffix.lower() not in AUDIO_EXTS:
            raise HTTPException(status_code=400, detail="The selected background music file was not found or is not a supported audio file.")
        music_probe = ffprobe(music_file)
        if not any(stream.get("codec_type") == "audio" for stream in music_probe.get("streams", [])):
            raise HTTPException(status_code=400, detail="The selected background music file has no readable audio stream.")
    sfx_file = None
    if request.sfx_path:
        sfx_file = Path(request.sfx_path).expanduser().resolve()
        try:
            sfx_file.relative_to(source)
        except ValueError:
            raise HTTPException(status_code=400, detail="The SFX file must be inside the scanned source folder.")
        if not sfx_file.is_file() or sfx_file.suffix.lower() not in AUDIO_EXTS:
            raise HTTPException(status_code=400, detail="Selected SFX file was not found or is unsupported.")
    project = PROJECTS / safe_name(request.project_name)
    export_dir = project / "06_EXPORTS"
    export_dir.mkdir(parents=True, exist_ok=True)
    voiceover_file = None
    voiceover_probe = None
    if request.voiceover_path:
        voiceover_file = Path(request.voiceover_path).expanduser().resolve()
        try:
            voiceover_file.relative_to((project / "04_AUDIO").resolve())
        except ValueError:
            raise HTTPException(status_code=400, detail="Generated voice-over must be inside this project's audio folder.")
        if not voiceover_file.is_file() or voiceover_file.suffix.lower() not in AUDIO_EXTS:
            raise HTTPException(status_code=400, detail="Generated voice-over audio was not found or is unsupported.")
        voiceover_probe = ffprobe(voiceover_file)
        if not any(stream.get("codec_type") == "audio" for stream in voiceover_probe.get("streams", [])):
            raise HTTPException(status_code=400, detail="Generated voice-over file has no readable audio stream.")
    if request.resolution == "custom":
        if not request.custom_width or not request.custom_height:
            raise HTTPException(status_code=400, detail="Custom resolution requires both width and height.")
        width, height = request.custom_width, request.custom_height
        if width % 2 or height % 2:
            raise HTTPException(status_code=400, detail="Custom width and height must be even numbers for MP4 encoding.")
    else:
        base_height = {"720": 720, "1080": 1080, "2k": 1440, "4k": 2160}[request.resolution]
        width, height = {
            "landscape": (round(base_height * 16 / 9), base_height),
            "portrait": (base_height, round(base_height * 16 / 9)),
            "square": (base_height, base_height),
            "feed_4_5": (base_height, round(base_height * 5 / 4)),
        }[request.aspect]
    rendered = []
    premiere_clips = []
    timeline_duration = 0.0

    try:
        with tempfile.TemporaryDirectory(prefix="charusat_render_") as temp_name:
            temp_dir = Path(temp_name)
            concat_file = temp_dir / "clips.txt"
            concat_lines = []
            for index, choice in enumerate(request.clips, start=1):
                clip = Path(choice.source_path).expanduser().resolve()
                try:
                    clip.relative_to(source)
                except ValueError:
                    raise HTTPException(status_code=400, detail="A selected clip is outside the scanned source folder.")
                if not clip.is_file() or clip.suffix.lower() not in VIDEO_EXTS:
                    raise HTTPException(status_code=400, detail=f"Selected video was not found: {clip.name}")
                duration = _media_duration(clip)
                end = min(choice.end_seconds or duration, duration) if duration > 0 else choice.end_seconds
                if end is None or end <= choice.start_seconds:
                    raise HTTPException(status_code=400, detail=f"Invalid trim range for {clip.name}.")
                if request.target_duration_seconds is not None:
                    remaining = request.target_duration_seconds - timeline_duration
                    if remaining <= 0:
                        break
                    end = min(end, choice.start_seconds + remaining)
                segment_duration = end - choice.start_seconds
                timeline_duration += segment_duration
                probe = ffprobe(clip)
                has_audio = any(s.get("codec_type") == "audio" for s in probe.get("streams", []))
                video_stream = next((s for s in probe.get("streams", []) if s.get("codec_type") == "video"), {})
                rate = video_stream.get("avg_frame_rate") or video_stream.get("r_frame_rate") or "30/1"
                try:
                    numerator, denominator = rate.split("/", 1)
                    source_fps = float(numerator) / float(denominator)
                except (ValueError, ZeroDivisionError):
                    source_fps = 30.0
                premiere_clips.append({"path": clip, "start_seconds": choice.start_seconds, "end_seconds": end, "reason": choice.reason, "source_fps": source_fps, "source_duration": duration, "has_audio": has_audio, "probe": probe})
                intermediate = temp_dir / f"clip_{index:03d}.mp4"
                command = [ffmpeg, "-hide_banner", "-loglevel", "error", "-y", "-ss", str(choice.start_seconds), "-i", str(clip)]
                if not has_audio:
                    command += ["-f", "lavfi", "-t", str(segment_duration), "-i", "anullsrc=channel_layout=stereo:sample_rate=48000"]
                src_w = int(video_stream.get("width", 0) or 0)
                src_h = int(video_stream.get("height", 0) or 0)
                reframe = compute_smart_crop_offset(clip, src_w, src_h, width, height, sample_time=choice.start_seconds + segment_duration * 0.4)
                vf_parts = [f"{reframe['crop_filter']},fps={request.frame_rate}"]
                grade_vf = build_color_filter(request.color_grade)
                if grade_vf:
                    vf_parts.append(grade_vf)
                if request.transition == "fade":
                    fade_vf = build_fade_filter(segment_duration, fade_in=0.25, fade_out=0.25)
                    if fade_vf:
                        vf_parts.append(fade_vf)
                vf_parts.append("format=yuv420p")
                command += ["-t", str(segment_duration), "-map", "0:v:0", "-map", "0:a:0" if has_audio else "1:a:0", "-vf", ",".join(vf_parts), "-af", "aresample=48000,apad", "-c:v", "libx264", "-preset", "veryfast", "-crf", "21", "-c:a", "aac", "-b:a", "160k", "-movflags", "+faststart", str(intermediate)]
                result = subprocess.run(command, capture_output=True, text=True, timeout=max(180, int(segment_duration * 10)))
                if result.returncode != 0:
                    raise HTTPException(status_code=422, detail=f"Could not process {clip.name}: {result.stderr[-600:]}")
                rendered.append(intermediate)
                concat_lines.append(f"file '{intermediate.as_posix()}'")
            concat_file.write_text("\n".join(concat_lines), encoding="utf-8")
            output = export_dir / f"montage_{datetime.now().strftime('%Y%m%d_%H%M%S')}_{uuid4().hex[:6]}.mp4"
            assembled_output = temp_dir / "assembled_without_music.mp4" if music_file else output
            result = subprocess.run([ffmpeg, "-hide_banner", "-loglevel", "error", "-f", "concat", "-safe", "0", "-i", str(concat_file), "-c", "copy", "-movflags", "+faststart", str(assembled_output)], capture_output=True, text=True, timeout=600)
            if result.returncode != 0:
                raise HTTPException(status_code=422, detail=f"Could not join the selected clips: {result.stderr[-600:]}")
            if music_file:
                filter_graph = build_music_mix_filter(timeline_duration, request.music_volume)
                result = subprocess.run([ffmpeg, "-hide_banner", "-loglevel", "error", "-i", str(assembled_output), "-stream_loop", "-1", "-i", str(music_file), "-filter_complex", filter_graph, "-map", "0:v:0", "-map", "[a]", "-t", f"{timeline_duration:.3f}", "-c:v", "copy", "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", str(output)], capture_output=True, text=True, timeout=600)
                if result.returncode != 0:
                    raise HTTPException(status_code=422, detail=f"Could not mix the selected background music: {result.stderr[-600:]}")
            if voiceover_file:
                voice_output = temp_dir / "assembled_with_voiceover.mp4"
                voice_filter = build_voiceover_mix_filter(timeline_duration)
                result = subprocess.run([ffmpeg, "-hide_banner", "-loglevel", "error", "-i", str(output), "-i", str(voiceover_file), "-filter_complex", voice_filter, "-map", "0:v:0", "-map", "[a]", "-t", f"{timeline_duration:.3f}", "-c:v", "copy", "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", str(voice_output)], capture_output=True, text=True, timeout=600)
                if result.returncode != 0:
                    raise HTTPException(status_code=422, detail=f"Could not mix the voice-over: {result.stderr[-600:]}")
                shutil.copy2(voice_output, output)
            if sfx_file:
                sfx_output = temp_dir / "assembled_with_sfx.mp4"
                sfx_filter = build_sfx_mix_filter(timeline_duration, request.sfx_volume)
                result = subprocess.run([ffmpeg, "-hide_banner", "-loglevel", "error", "-i", str(output), "-i", str(sfx_file), "-filter_complex", sfx_filter, "-map", "0:v:0", "-map", "[a]", "-t", f"{timeline_duration:.3f}", "-c:v", "copy", "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", str(sfx_output)], capture_output=True, text=True, timeout=600)
                if result.returncode != 0:
                    raise HTTPException(status_code=422, detail=f"Could not mix the sound effect: {result.stderr[-600:]}")
                shutil.copy2(sfx_output, output)
            project_files = project / "05_PROJECT_FILES"
            xml_output = project_files / f"premiere_sequence_{datetime.now().strftime('%Y%m%d_%H%M%S')}_{uuid4().hex[:6]}.xml"
            music_item = {"path": music_file, "duration": timeline_duration, "probe": music_probe} if music_file else None
            voiceover_item = {"path": voiceover_file, "duration": timeline_duration, "probe": voiceover_probe} if voiceover_file else None
            write_premiere_xml(xml_output, request.project_name, premiere_clips, width, height, request.frame_rate, music_item, voiceover_item)
            edl_output = project_files / f"edit_decision_list_{datetime.now().strftime('%Y%m%d_%H%M%S')}_{uuid4().hex[:6]}.json"
            edl_output.write_text(json.dumps({"project_name": request.project_name, "sequence": {"width": width, "height": height, "frame_rate": request.frame_rate, "aspect": request.aspect, "target_duration_seconds": request.target_duration_seconds}, "clips": [{"source_path": str(item["path"]), "start_seconds": item["start_seconds"], "end_seconds": item["end_seconds"], "reason": item.get("reason"), "has_audio": item["has_audio"]} for item in premiere_clips], "voiceover": {"source_path": str(voiceover_file), "duration_seconds": timeline_duration} if voiceover_file else None, "music": {"source_path": str(music_file), "volume": request.music_volume, "duration_seconds": timeline_duration} if music_file else None}, indent=2), encoding="utf-8")
            output_probe = ffprobe(output)
            output_stream = next((s for s in output_probe.get("streams", []) if s.get("codec_type") == "video"), {})
            if not output.is_file() or output.stat().st_size == 0 or not output_stream:
                raise HTTPException(status_code=422, detail="The rendered file failed output validation.")
            qc_output = project_files / f"export_report_{datetime.now().strftime('%Y%m%d_%H%M%S')}_{uuid4().hex[:6]}.json"
            qc_output.write_text(json.dumps({"status": "passed", "output_path": str(output.resolve()), "duration_seconds": float(output_probe.get("format", {}).get("duration", 0) or 0), "width": output_stream.get("width"), "height": output_stream.get("height"), "frame_rate": request.frame_rate, "codec": output_stream.get("codec_name"), "expected_width": width, "expected_height": height, "clip_count": len(premiere_clips), "voiceover_path": str(voiceover_file) if voiceover_file else None, "music_path": str(music_file) if music_file else None, "music_volume": request.music_volume if music_file else None, "premiere_xml_path": str(xml_output.resolve()), "note": "Basic file/stream validation only; black-frame, audio clipping, sync, and semantic checks are not included."}, indent=2), encoding="utf-8")
            ae_base = f"after_effects_{datetime.now().strftime('%Y%m%d_%H%M%S')}_{uuid4().hex[:6]}"
            ae_project = project_files / f"{ae_base}.aep"
            ae_script = project_files / f"{ae_base}.jsx"
            ae_log = project_files / f"{ae_base}.log"
            write_after_effects_script(ae_script, request.project_name, output, ae_project, ae_log, width, height, request.frame_rate, premiere_clips, music_file)
    except subprocess.TimeoutExpired:
        raise HTTPException(status_code=408, detail="Rendering took too long and was stopped. Try fewer or shorter clips.")

    premiere_path = find_premiere()
    after_effects_path = find_after_effects()
    return {"status": "complete", "output_path": str(output.resolve()), "preview_url": f"/projects/{safe_name(request.project_name)}/exports/{output.name}", "premiere_xml_path": str(xml_output.resolve()), "edit_decision_list_path": str(edl_output.resolve()), "quality_report_path": str(qc_output.resolve()), "after_effects_jsx_path": str(ae_script.resolve()), "after_effects_project_path": str(ae_project.resolve()) if ae_project.is_file() else None, "voiceover_path": str(voiceover_file.resolve()) if voiceover_file else None, "music_path": str(music_file.resolve()) if music_file else None, "sfx_path": str(sfx_file.resolve()) if sfx_file else None, "premiere_available": bool(premiere_path), "after_effects_available": bool(after_effects_path), "clip_count": len(premiere_clips), "aspect": request.aspect, "resolution": f"{width}x{height}", "frame_rate": request.frame_rate, "target_duration_seconds": request.target_duration_seconds}


@app.get("/projects/{project_name}/exports/{filename}")
def serve_project_export(project_name: str, filename: str):
    export_dir = (PROJECTS / safe_name(project_name) / "06_EXPORTS").resolve()
    target = (export_dir / Path(filename).name).resolve()
    try:
        target.relative_to(export_dir)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid export filename.")
    if not target.is_file():
        raise HTTPException(status_code=404, detail="Export video not found.")
    return FileResponse(target, media_type="video/mp4")


@app.post("/open-premiere")
def open_premiere(request: OpenPremiereRequest):
    xml_path = Path(request.xml_path).expanduser().resolve()
    try:
        xml_path.relative_to(PROJECTS.resolve())
    except ValueError:
        raise HTTPException(status_code=400, detail="The Premiere XML must be inside this project's folder.")
    if xml_path.suffix.lower() != ".xml" or not xml_path.is_file():
        raise HTTPException(status_code=404, detail="Premiere XML file not found.")
    premiere = find_premiere(request.preferred_version)
    if not premiere:
        raise HTTPException(status_code=404, detail="Adobe Premiere Pro was not found in the standard Adobe install folders.")
    prproj_path = xml_path.with_name(f"{xml_path.stem}.prproj")
    jsx_path = xml_path.with_name(f"open_{xml_path.stem}.jsx")
    log_path = xml_path.with_name(f"open_{xml_path.stem}.log")
    import xml.etree.ElementTree as _ET
    from urllib.parse import unquote as _unquote
    xml_media_paths: list[Path] = []
    try:
        tree = _ET.parse(xml_path)
        for node in tree.findall(".//pathurl"):
            raw = (node.text or "").strip()
            for prefix in ("file://localhost/", "file:///"):
                if raw.startswith(prefix):
                    xml_media_paths.append(Path(_unquote(raw[len(prefix):])))
                    break
    except Exception:
        xml_media_paths = []
    write_premiere_auto_open_jsx(jsx_path, xml_path, prproj_path, log_path, media_paths=xml_media_paths)
    flags = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    try:
        subprocess.Popen([str(premiere), "/C", "es.processFile", str(jsx_path)], cwd=str(xml_path.parent), creationflags=flags)
    except OSError as exc:
        raise HTTPException(status_code=500, detail=f"Could not start Premiere Pro: {exc}")
    return {
        "status": "started",
        "premiere_path": str(premiere),
        "xml_path": str(xml_path),
        "prproj_path": str(prproj_path),
        "jsx_path": str(jsx_path),
        "log_path": str(log_path),
        "note": "Premiere Pro launched with ExtendScript auto-import (app.openFCPXML). It will create the .prproj and open the sequence directly on the timeline.",
    }


@app.post("/open-after-effects")
def open_after_effects(request: OpenAfterEffectsRequest):
    jsx_path = Path(request.jsx_path).expanduser().resolve()
    try:
        jsx_path.relative_to(PROJECTS.resolve())
    except ValueError:
        raise HTTPException(status_code=400, detail="The After Effects script must be inside this project's folder.")
    if jsx_path.suffix.lower() != ".jsx" or not jsx_path.is_file():
        raise HTTPException(status_code=404, detail="After Effects script not found.")
    after_effects = find_after_effects()
    if not after_effects:
        raise HTTPException(status_code=404, detail="Adobe After Effects was not found in the standard Adobe install folders.")
    flags = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    try:
        subprocess.Popen([str(after_effects), "-r", str(jsx_path)], cwd=str(jsx_path.parent), creationflags=flags)
    except OSError as exc:
        raise HTTPException(status_code=500, detail=f"Could not run the After Effects script: {exc}")
    return {"status": "started", "after_effects_path": str(after_effects), "jsx_path": str(jsx_path), "note": "After Effects will create a composition from the rendered MP4. If saving is blocked, enable Allow Scripts to Write Files and Access Network in Edit > Preferences > Scripting & Expressions."}


class AfterEffectsGraphicsRequest(BaseModel):
    title_text: str = Field(..., min_length=1, max_length=160)
    subtitle_text: str = Field(default="", max_length=200)
    lower_third_name: str = Field(default="", max_length=120)
    lower_third_role: str = Field(default="", max_length=160)
    logo_path: str | None = None
    width: int = Field(default=1920, ge=240, le=7680)
    height: int = Field(default=1080, ge=240, le=7680)
    frame_rate: Literal[24, 25, 30, 50, 60] = 30
    duration_seconds: float = Field(default=5.0, ge=1.0, le=30.0)


@app.post("/projects/{project_name}/after-effects/graphics")
def generate_ae_graphics(project_name: str, request: AfterEffectsGraphicsRequest):
    project = PROJECTS / safe_name(project_name)
    project_files = project / "05_PROJECT_FILES"
    project_files.mkdir(parents=True, exist_ok=True)
    stamp = f"{datetime.now().strftime('%Y%m%d_%H%M%S')}_{uuid4().hex[:6]}"
    base = f"ae_graphics_{stamp}"
    jsx_path = project_files / f"{base}.jsx"
    aep_path = project_files / f"{base}.aep"
    log_path = project_files / f"{base}.log"
    logo = Path(request.logo_path).expanduser().resolve() if request.logo_path else None
    if logo is not None and not logo.is_file():
        raise HTTPException(status_code=400, detail="Logo file not found.")
    write_title_template_script(
        jsx_path=jsx_path,
        project_name=request.project_name if hasattr(request, "project_name") else project_name,
        aep_path=aep_path,
        log_path=log_path,
        title_text=request.title_text,
        subtitle_text=request.subtitle_text,
        lower_third_name=request.lower_third_name,
        lower_third_role=request.lower_third_role,
        logo_path=logo,
        width=request.width,
        height=request.height,
        frame_rate=request.frame_rate,
        duration_seconds=request.duration_seconds,
    )
    return {
        "status": "generated",
        "jsx_path": str(jsx_path.resolve()),
        "expected_aep_path": str(aep_path.resolve()),
        "log_path": str(log_path.resolve()),
        "after_effects_available": bool(find_after_effects()),
    }


class MusicLibraryScanRequest(BaseModel):
    library_folder: str = Field(..., min_length=2, max_length=500)
    mood: str = Field(default="cinematic", max_length=60)
    target_duration_seconds: float = Field(default=60.0, ge=5, le=1800)


class GenerateMusicRequest(BaseModel):
    mood: Literal["cinematic", "emotional", "energetic", "corporate", "luxury", "documentary"] = "cinematic"
    duration_seconds: float = Field(default=30.0, ge=5, le=300)


class AfterEffectsEffectsRequest(BaseModel):
    effect_preset: Literal["cinematic", "glow_reveal", "dreamy", "sharpen_clean", "vintage", "action_zoom"] = "cinematic"
    title_text: str = Field(default="", max_length=160)
    rendered_video_path: str | None = None
    width: int = Field(default=1920, ge=240, le=7680)
    height: int = Field(default=1080, ge=240, le=7680)
    frame_rate: Literal[24, 25, 30, 50, 60] = 30


@app.post("/music-library/scan")
def scan_envato_or_local_library(request: MusicLibraryScanRequest):
    try:
        index = scan_library_folder(Path(request.library_folder))
    except FileNotFoundError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    selection = auto_select_from_library(index, mood=request.mood, target_duration_seconds=request.target_duration_seconds)
    return {"index": index, "auto_selection": selection}


@app.post("/projects/{project_name}/music/generate")
def generate_project_music(project_name: str, request: GenerateMusicRequest):
    project = PROJECTS / safe_name(project_name)
    audio_dir = project / "04_AUDIO"
    try:
        return generate_local_music_bed(audio_dir, duration_seconds=request.duration_seconds, mood=request.mood)
    except RuntimeError as exc:
        raise HTTPException(status_code=500, detail=str(exc))


@app.post("/projects/{project_name}/after-effects/effects")
def generate_ae_effects_comp(project_name: str, request: AfterEffectsEffectsRequest):
    project = PROJECTS / safe_name(project_name)
    if request.rendered_video_path:
        video = Path(request.rendered_video_path).expanduser().resolve()
        try:
            video.relative_to(PROJECTS.resolve())
        except ValueError:
            raise HTTPException(status_code=400, detail="Video path must be inside the workspace projects folder.")
        if not video.is_file():
            raise HTTPException(status_code=404, detail="Rendered video not found.")
    else:
        exports = sorted((project / "06_EXPORTS").glob("*.mp4"), key=lambda p: p.stat().st_mtime, reverse=True)
        if not exports:
            raise HTTPException(status_code=404, detail="No rendered MP4 found for this project.")
        video = exports[0]

    project_files = project / "05_PROJECT_FILES"
    project_files.mkdir(parents=True, exist_ok=True)
    stamp = f"{datetime.now().strftime('%Y%m%d_%H%M%S')}_{uuid4().hex[:6]}"
    base = f"ae_fx_{request.effect_preset}_{stamp}"
    jsx_path = project_files / f"{base}.jsx"
    aep_path = project_files / f"{base}.aep"
    log_path = project_files / f"{base}.log"
    write_effects_comp_script(
        jsx_path=jsx_path,
        project_name=project_name,
        rendered_video=video,
        aep_path=aep_path,
        log_path=log_path,
        effect_preset=request.effect_preset,
        title_text=request.title_text,
        width=request.width,
        height=request.height,
        frame_rate=request.frame_rate,
    )
    return {
        "status": "generated",
        "effect_preset": request.effect_preset,
        "available_presets": list(AE_EFFECT_PRESETS),
        "video_used": str(video.resolve()),
        "jsx_path": str(jsx_path.resolve()),
        "expected_aep_path": str(aep_path.resolve()),
        "log_path": str(log_path.resolve()),
        "after_effects_available": bool(find_after_effects()),
    }


class QCRequest(BaseModel):
    output_path: str | None = None
    expected_width: int | None = None
    expected_height: int | None = None
    target_duration_seconds: float | None = Field(default=None, ge=1, le=1800)


class RevisionRequest(BaseModel):
    instruction: str = Field(..., min_length=3, max_length=1000)
    edl_path: str | None = None


@app.post("/projects/{project_name}/qc")
def qc_project_export(project_name: str, request: QCRequest):
    project = PROJECTS / safe_name(project_name)
    if request.output_path:
        target = Path(request.output_path).expanduser().resolve()
        try:
            target.relative_to(PROJECTS.resolve())
        except ValueError:
            raise HTTPException(status_code=400, detail="QC video must be inside the workspace projects folder.")
    else:
        exports = sorted((project / "06_EXPORTS").glob("*.mp4"), key=lambda p: p.stat().st_mtime, reverse=True)
        if not exports:
            raise HTTPException(status_code=404, detail="No rendered MP4 export found for this project.")
        target = exports[0]

    # Collect referenced source clips from latest EDL if present
    source_clips: list[str] = []
    edls = sorted((project / "05_PROJECT_FILES").glob("edit_decision_list_*.json"), key=lambda p: p.stat().st_mtime, reverse=True)
    if edls:
        try:
            edl_data = json.loads(edls[0].read_text(encoding="utf-8"))
            source_clips = [c["source_path"] for c in edl_data.get("clips", []) if c.get("source_path")]
        except (OSError, json.JSONDecodeError):
            source_clips = []

    qc_result = run_export_qc(
        target,
        expected_width=request.expected_width,
        expected_height=request.expected_height,
        target_duration_seconds=request.target_duration_seconds,
        source_clips=source_clips,
    )
    qc_dir = project / "05_PROJECT_FILES"
    qc_dir.mkdir(parents=True, exist_ok=True)
    qc_path = qc_dir / f"qc_report_{datetime.now().strftime('%Y%m%d_%H%M%S')}_{uuid4().hex[:6]}.json"
    qc_path.write_text(json.dumps(qc_result, indent=2), encoding="utf-8")
    qc_result["qc_report_path"] = str(qc_path.resolve())
    return qc_result


@app.post("/projects/{project_name}/revisions")
def revise_project_edl(project_name: str, request: RevisionRequest):
    project = PROJECTS / safe_name(project_name)
    if request.edl_path:
        edl_file = Path(request.edl_path).expanduser().resolve()
        try:
            edl_file.relative_to(PROJECTS.resolve())
        except ValueError:
            raise HTTPException(status_code=400, detail="EDL path must be inside the workspace projects folder.")
        if not edl_file.is_file():
            raise HTTPException(status_code=404, detail="EDL file not found.")
    else:
        edls = sorted((project / "05_PROJECT_FILES").glob("edit_decision_list_*.json"), key=lambda p: p.stat().st_mtime, reverse=True)
        if not edls:
            raise HTTPException(status_code=404, detail="No EDL found for this project yet.")
        edl_file = edls[0]

    edl_data = json.loads(edl_file.read_text(encoding="utf-8"))
    report = None
    reports = sorted((project / "02_ANALYSIS").glob("analysis_*/media_analysis.json"), key=lambda p: p.stat().st_mtime, reverse=True)
    if reports:
        try:
            report = json.loads(reports[0].read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            report = None

    revised = apply_revision(edl_data, request.instruction, report=report)
    diff = compute_edl_diff(edl_data, revised)
    out = save_revision_edl(project, revised)
    entry = record_snapshot(project, out, f"Revision: {request.instruction.strip()[:60]}", diff=diff)
    revised["revision_edl_path"] = str(out.resolve())
    revised["based_on_edl_path"] = str(edl_file.resolve())
    revised["before_after_diff"] = diff
    revised["history_entry"] = entry
    return revised


@app.get("/presets")
def get_brand_presets():
    return {"presets": list_presets(PRESETS_DIR)}


@app.post("/presets")
def create_brand_preset(preset: dict):
    try:
        return save_custom_preset(PRESETS_DIR, preset)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.get("/projects/{project_name}/history")
def get_project_history(project_name: str):
    project = PROJECTS / safe_name(project_name)
    return {"project_name": project_name, "history": load_history(project)}


class RollbackRequest(BaseModel):
    version: int = Field(..., ge=1)


@app.post("/projects/{project_name}/rollback")
def rollback_project_edl(project_name: str, request: RollbackRequest):
    project = PROJECTS / safe_name(project_name)
    try:
        return rollback_to_version(project, request.version)
    except (ValueError, FileNotFoundError) as exc:
        raise HTTPException(status_code=404, detail=str(exc))


class SilenceRequest(BaseModel):
    media_path: str
    noise_db: float = Field(default=-35.0, ge=-80.0, le=-10.0)
    min_silence_seconds: float = Field(default=0.6, ge=0.2, le=10.0)
    render_cleaned: bool = False


@app.post("/projects/{project_name}/silence-remove")
def silence_remove_endpoint(project_name: str, request: SilenceRequest):
    src = Path(request.media_path).expanduser().resolve()
    if not src.is_file():
        raise HTTPException(status_code=404, detail="Media file not found.")
    if not request.render_cleaned:
        return detect_silences(src, noise_db=request.noise_db, min_silence_seconds=request.min_silence_seconds)
    project = PROJECTS / safe_name(project_name)
    out = project / "06_EXPORTS" / f"cleaned_nosilence_{datetime.now().strftime('%Y%m%d_%H%M%S')}_{uuid4().hex[:6]}.mp4"
    try:
        return remove_silence_to_mp4(src, out, noise_db=request.noise_db, min_silence_seconds=request.min_silence_seconds)
    except (ValueError, RuntimeError) as exc:
        raise HTTPException(status_code=422, detail=str(exc))


class CaptionsRequest(BaseModel):
    timing_jsonl_path: str | None = None
    burn_into_latest_export: bool = False
    position: Literal["bottom_safe", "top_safe"] = "bottom_safe"


@app.post("/projects/{project_name}/captions")
def captions_endpoint(project_name: str, request: CaptionsRequest):
    project = PROJECTS / safe_name(project_name)
    if request.timing_jsonl_path:
        timing = Path(request.timing_jsonl_path).expanduser().resolve()
    else:
        timings = sorted((project / "04_AUDIO").glob("*_timing.jsonl"), key=lambda p: p.stat().st_mtime, reverse=True)
        if not timings:
            raise HTTPException(status_code=404, detail="No voice-over timing file found for this project yet.")
        timing = timings[0]
    srt_out = project / "04_AUDIO" / f"{timing.stem}.srt"
    try:
        res = generate_srt_from_voiceover_timing(timing, srt_out)
    except (FileNotFoundError, ValueError) as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    if request.burn_into_latest_export:
        exports = sorted((project / "06_EXPORTS").glob("*.mp4"), key=lambda p: p.stat().st_mtime, reverse=True)
        if not exports:
            raise HTTPException(status_code=404, detail="No rendered MP4 found to burn captions into.")
        captioned = project / "06_EXPORTS" / f"captioned_{datetime.now().strftime('%Y%m%d_%H%M%S')}_{uuid4().hex[:6]}.mp4"
        burn_res = burn_captions_safe_zone(exports[0], srt_out, captioned, position=request.position)
        res["captioned_video_path"] = burn_res["output_path"]
        res["position"] = request.position
    res["whisper_cpp"] = whisper_cpp_status()
    return res


class AutoEditRequest(BaseModel):
    source_folder: str = Field(..., min_length=2, max_length=600)
    project_name: str = Field(..., min_length=1, max_length=100)
    creative_brief: str = Field(..., min_length=3, max_length=3000)
    voice_language: Literal["Hindi", "Gujarati", "English"] = "Hindi"
    voice_gender: Literal["female", "male"] = "male"
    resolution: Literal["720", "1080", "2k", "4k"] = "1080"
    frame_rate: Literal[24, 25, 30, 50, 60] = 30
    library_folder: str | None = None
    reuse_latest_analysis: bool = True
    auto_open_premiere: bool = False


def _run_auto_edit_job(job_id: str, request: AutoEditRequest) -> None:
    project = PROJECTS / safe_name(request.project_name)
    job = ANALYSIS_JOBS[job_id]
    try:
        def on_progress(stage: str, pct: int, detail: str) -> None:
            patch = {"status": "running", "stage": stage, "progress_pct": pct, "current_file": detail}
            job.update(patch)
            JOB_STORE.update(job_id, patch)

        result = run_autonomous_edit(
            source_folder=Path(request.source_folder),
            project_dir=project,
            project_name=request.project_name,
            creative_brief=request.creative_brief,
            voice_language=request.voice_language,
            voice_gender=request.voice_gender,
            resolution=request.resolution,
            frame_rate=request.frame_rate,
            library_folder=Path(request.library_folder) if request.library_folder else None,
            reuse_latest_analysis=request.reuse_latest_analysis,
            auto_open_premiere=request.auto_open_premiere,
            progress=on_progress,
        )
        done_patch = {"status": "complete", "progress_pct": 100, "stage": "complete", "result": result}
        job.update(done_patch)
        JOB_STORE.update(job_id, done_patch)
    except Exception as exc:
        err_patch = {"status": "failed", "error": str(exc)}
        job.update(err_patch)
        JOB_STORE.update(job_id, err_patch)


@app.post("/agent/auto-edit", status_code=202)
def start_autonomous_edit(request: AutoEditRequest, background_tasks: BackgroundTasks):
    source = Path(request.source_folder).expanduser().resolve()
    if not source.is_dir():
        raise HTTPException(status_code=400, detail="The source folder does not exist.")
    job_id = uuid4().hex
    initial = {
        "job_id": job_id,
        "type": "auto_edit",
        "project_name": request.project_name,
        "status": "queued",
        "progress_pct": 0,
        "stage": "queued",
        "current_file": "Queued…",
    }
    ANALYSIS_JOBS[job_id] = initial
    JOB_STORE.save(job_id, initial)
    background_tasks.add_task(_run_auto_edit_job, job_id, request)
    return {"job_id": job_id, "status": "queued"}


@app.post("/plan")
def make_edit_plan(request: PlanRequest):
    ai = local_model_status()
    if not ai["vision_model_installed"]:
        raise HTTPException(status_code=503, detail=f"Local AI model {ai['vision_model']} is not installed yet.")
    project = PROJECTS / safe_name(request.project_name)
    reports = sorted((project / "02_ANALYSIS").glob("analysis_*/media_analysis.json"), key=lambda item: item.stat().st_mtime, reverse=True)
    if not reports:
        raise HTTPException(status_code=400, detail="Run footage analysis before making an edit plan.")
    try:
        report = json.loads(reports[0].read_text(encoding="utf-8"))
        plan = create_plan(report, request.creative_brief, request.target_duration_seconds, request.aspect, request.voice_language, request.voice_gender)
        output = save_plan(project, plan)
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as exc:
        raise HTTPException(status_code=422, detail=f"Could not create a validated edit plan: {exc}")
    plan["plan_path"] = str(output.resolve())
    return plan


@app.post("/voiceover")
async def create_voiceover(request: VoiceoverRequest):
    project = PROJECTS / safe_name(request.project_name)
    audio_dir = project / "04_AUDIO"
    audio_dir.mkdir(parents=True, exist_ok=True)
    voice = resolve_voice(request.voice_language, request.voice_gender)
    rate, pitch = emotion_to_prosody(request.emotion)
    stamp = f"{datetime.now().strftime('%Y%m%d_%H%M%S')}_{uuid4().hex[:6]}"
    output = audio_dir / f"voiceover_{request.voice_language.lower()}_{request.voice_gender}_{stamp}.mp3"
    metadata = audio_dir / f"voiceover_{stamp}_timing.jsonl"
    if output.exists() or metadata.exists():
        raise HTTPException(status_code=409, detail="A generated voice file already uses this unique name. Please retry.")
    try:
        communicator = edge_tts.Communicate(request.script.strip(), voice, rate=rate, pitch=pitch, boundary="SentenceBoundary", connect_timeout=20, receive_timeout=120)
        await communicator.save(str(output), str(metadata))
    except Exception as exc:
        output.unlink(missing_ok=True)
        metadata.unlink(missing_ok=True)
        raise HTTPException(status_code=502, detail=f"Online voice generation failed: {exc}")
    probe = ffprobe(output)
    duration = float(probe.get("format", {}).get("duration", 0) or 0)
    if not duration or not any(stream.get("codec_type") == "audio" for stream in probe.get("streams", [])):
        raise HTTPException(status_code=502, detail="Online voice generation returned an unreadable audio file.")
    return {"status": "complete", "voiceover_path": str(output.resolve()), "timing_path": str(metadata.resolve()), "duration_seconds": duration, "voice": voice, "voice_language": request.voice_language, "voice_gender": request.voice_gender, "emotion_direction": request.emotion}
