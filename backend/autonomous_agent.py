"""Fully autonomous end-to-end AI Video Editing Agent orchestrator.

User provides only:
  - Raw footage folder
  - Short creative brief (e.g. "1 min admission ad")
  - Optional voice language/gender & auto-open Premiere flag

The agent autonomously handles analysis, organization, planning, script,
voice-over, music/SFX selection (or local royalty-free music synthesis),
rendering, color grading, After Effects FX JSX, Premiere auto-open JSX, and QC.
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
from typing import Callable
from uuid import uuid4

import edge_tts

from backend.after_effects import find_after_effects, write_after_effects_script, write_effects_comp_script
from backend.audio_engine import (
    build_music_mix_filter,
    build_sfx_mix_filter,
    build_voiceover_mix_filter,
    emotion_to_prosody,
    resolve_voice,
)
from backend.color_and_fx import build_color_filter, build_fade_filter
from backend.smart_reframe import compute_smart_crop_offset
from backend.creative_brief import parse_creative_brief
from backend.edit_planner import create_plan, save_plan
from backend.media_intelligence import AUDIO_EXTS, VIDEO_EXTS, analyze_folder
from backend.media_organizer import organize_report
from backend.music_library import auto_select_from_library, generate_local_music_bed, scan_library_folder
from backend.premiere_interchange import find_premiere, write_premiere_auto_open_jsx, write_premiere_xml
from backend.quality_control import run_export_qc


def _ffprobe(path: Path) -> dict:
    try:
        proc = subprocess.run(
            [
                "ffprobe", "-v", "error",
                "-show_entries", "format=duration,size:stream=codec_type,codec_name,width,height,r_frame_rate,avg_frame_rate,sample_rate,channels",
                "-of", "json", str(path),
            ],
            capture_output=True, text=True, timeout=30, errors="replace",
        )
        return json.loads(proc.stdout or "{}") if proc.returncode == 0 else {}
    except Exception:
        return {}


def _resolution_dims(resolution: str, aspect: str) -> tuple[int, int]:
    base_h = {"720": 720, "1080": 1080, "2k": 1440, "4k": 2160}.get(resolution, 1080)
    return {
        "landscape": (round(base_h * 16 / 9), base_h),
        "portrait": (base_h, round(base_h * 16 / 9)),
        "square": (base_h, base_h),
        "feed_4_5": (base_h, round(base_h * 5 / 4)),
    }.get(aspect, (1920, 1080))


def _auto_grade_for_mood(mood: str) -> str:
    return {
        "cinematic": "cinematic",
        "emotional": "warm",
        "energetic": "vibrant",
        "corporate": "none",
        "luxury": "moody",
        "documentary": "warm",
    }.get(mood, "cinematic")


def _auto_ae_fx_for_mood(mood: str) -> str:
    return {
        "cinematic": "cinematic",
        "emotional": "dreamy",
        "energetic": "action_zoom",
        "corporate": "sharpen_clean",
        "luxury": "glow_reveal",
        "documentary": "cinematic",
    }.get(mood, "cinematic")


def _synthesize_voiceover(script: str, voice_language: str, voice_gender: str, emotion: str, audio_dir: Path) -> dict | None:
    if not script.strip():
        return None
    audio_dir.mkdir(parents=True, exist_ok=True)
    voice = resolve_voice(voice_language, voice_gender)
    rate, pitch = emotion_to_prosody(emotion)
    stamp = f"{datetime.now().strftime('%Y%m%d_%H%M%S')}_{uuid4().hex[:6]}"
    out = audio_dir / f"voiceover_{voice_language.lower()}_{voice_gender}_{stamp}.mp3"
    meta = audio_dir / f"voiceover_{stamp}_timing.jsonl"

    async def _run() -> None:
        comm = edge_tts.Communicate(
            script.strip(), voice, rate=rate, pitch=pitch,
            boundary="SentenceBoundary", connect_timeout=20, receive_timeout=120,
        )
        await comm.save(str(out), str(meta))

    try:
        asyncio.run(_run())
    except Exception:
        out.unlink(missing_ok=True)
        meta.unlink(missing_ok=True)
        return None

    probe = _ffprobe(out)
    dur = float(probe.get("format", {}).get("duration", 0) or 0)
    if dur <= 0:
        return None
    return {"voiceover_path": str(out.resolve()), "duration_seconds": dur, "voice": voice, "probe": probe}


def run_autonomous_edit(
    source_folder: Path,
    project_dir: Path,
    project_name: str,
    creative_brief: str,
    voice_language: str = "Hindi",
    voice_gender: str = "male",
    resolution: str = "1080",
    frame_rate: int = 30,
    library_folder: Path | None = None,
    reuse_latest_analysis: bool = True,
    auto_open_premiere: bool = False,
    progress: Callable[[str, int, str], None] | None = None,
) -> dict:
    """Execute the full autonomous editing pipeline without manual shot/music picking."""

    def report_step(stage: str, pct: int, detail: str) -> None:
        if progress:
            progress(stage, pct, detail)

    source = source_folder.expanduser().resolve()
    if not source.is_dir():
        raise FileNotFoundError(f"Source folder not found: {source}")
    for folder in ("01_SOURCE_REFERENCES", "02_ANALYSIS", "03_SELECTS", "04_AUDIO", "05_PROJECT_FILES", "06_EXPORTS", "07_CACHE"):
        (project_dir / folder).mkdir(parents=True, exist_ok=True)

    # 1. Understand brief
    report_step("brief", 5, "Analyzing creative brief…")
    brief_info = parse_creative_brief(creative_brief)
    target_duration = int(brief_info["target_duration_seconds"])
    aspect = brief_info["aspect"]
    mood = brief_info["mood"]
    color_grade = _auto_grade_for_mood(mood)
    transition = "cut" if brief_info["editing_rhythm"] == "fast" else "fade"
    width, height = _resolution_dims(resolution, aspect)

    # 2. Reuse existing analysis or run full analysis
    reports = sorted(
        (project_dir / "02_ANALYSIS").glob("analysis_*/media_analysis.json"),
        key=lambda p: p.stat().st_mtime,
        reverse=True,
    )
    if reuse_latest_analysis and reports:
        report_step("analyze", 25, "Using latest media analysis report…")
        report_path = reports[0]
        analysis_report = json.loads(report_path.read_text(encoding="utf-8"))
    else:
        run_name = f"analysis_{datetime.now().strftime('%Y%m%d_%H%M%S')}_{uuid4().hex[:6]}"
        analysis_dir = project_dir / "02_ANALYSIS" / run_name
        thumb_dir = project_dir / "07_CACHE" / run_name / "thumbnails"

        def on_file(done: int, total: int, fname: str) -> None:
            pct = 10 + int(30 * (done / max(1, total)))
            report_step("analyze", pct, f"Analyzing {done}/{total}: {fname}")

        analysis_report = analyze_folder(source, analysis_dir, thumb_dir, progress=on_file, creative_brief=creative_brief)
        report_path = analysis_dir / "media_analysis.json"

    # 3. Non-destructive organization
    report_step("organize", 42, "Classifying footage into RAW_MEDIA bins…")
    org_manifest = organize_report(analysis_report, project_dir, mode="manifest")

    # 4. Creative plan & script
    report_step("plan", 52, "Selecting best shots & writing voice-over script…")
    plan = create_plan(analysis_report, creative_brief, target_duration, aspect, voice_language, voice_gender)
    plan_path = save_plan(project_dir, plan)

    # 5. Autonomous Music & SFX selection (zero user picking!)
    report_step("audio", 60, "Auto-selecting music & SFX (or generating royalty-free bed)…")
    selected_music_path: Path | None = None
    selected_music_source = "none"
    selected_sfx_path: Path | None = None

    search_roots = []
    if library_folder and library_folder.expanduser().is_dir():
        search_roots.append(library_folder.expanduser().resolve())
    search_roots.append(source)

    for root in search_roots:
        try:
            idx = scan_library_folder(root)
            auto_sel = auto_select_from_library(idx, mood=mood, target_duration_seconds=float(target_duration))
            if not selected_music_path and auto_sel.get("selected_music"):
                cand = Path(auto_sel["selected_music"]["source_path"])
                if cand.is_file():
                    selected_music_path = cand
                    selected_music_source = f"auto_library:{root.name}"
            if not selected_sfx_path and auto_sel.get("selected_sfx"):
                cand_sfx = Path(auto_sel["selected_sfx"]["source_path"])
                if cand_sfx.is_file():
                    selected_sfx_path = cand_sfx
        except Exception:
            continue

    if not selected_music_path and plan.get("music_path"):
        cand = Path(plan["music_path"])
        if cand.is_file():
            selected_music_path = cand
            selected_music_source = "auto_planner"

    if not selected_music_path:
        gen = generate_local_music_bed(project_dir / "04_AUDIO", duration_seconds=float(target_duration), mood=mood)
        selected_music_path = Path(gen["source_path"])
        selected_music_source = "auto_generated_local_synth"

    # 6. Neural voice-over
    report_step("voiceover", 68, f"Generating {voice_language} {voice_gender} voice-over…")
    vo_info = _synthesize_voiceover(
        plan.get("ad_script", ""), voice_language, voice_gender,
        plan.get("voiceover_emotion", "warm, confident, inspiring"),
        project_dir / "04_AUDIO",
    )

    # 7. Render final MP4
    report_step("render", 76, "Rendering MP4 with color grade, transitions, music, SFX & voice-over…")
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        raise RuntimeError("FFmpeg is not available.")

    export_dir = project_dir / "06_EXPORTS"
    export_dir.mkdir(parents=True, exist_ok=True)
    output_mp4 = export_dir / f"auto_edit_{datetime.now().strftime('%Y%m%d_%H%M%S')}_{uuid4().hex[:6]}.mp4"
    premiere_clips: list[dict] = []
    timeline_duration = 0.0

    with tempfile.TemporaryDirectory(prefix="charusat_agent_") as tmp_name:
        tmp = Path(tmp_name)
        concat_lines: list[str] = []
        for idx, clip in enumerate(plan.get("clips", []), start=1):
            cpath = Path(clip["source_path"]).resolve()
            if not cpath.is_file() or cpath.suffix.lower() not in VIDEO_EXTS:
                continue
            probe = _ffprobe(cpath)
            dur = float(probe.get("format", {}).get("duration", 0) or 0)
            start = max(0.0, float(clip.get("start_seconds", 0) or 0))
            end = min(dur, float(clip.get("end_seconds", dur) or dur)) if dur > 0 else float(clip.get("end_seconds", 0) or 0)
            if end <= start:
                continue
            remaining = target_duration - timeline_duration
            if remaining <= 0.4:
                break
            end = min(end, start + remaining)
            seg_dur = end - start
            timeline_duration += seg_dur
            has_audio = any(s.get("codec_type") == "audio" for s in probe.get("streams", []))
            vs = next((s for s in probe.get("streams", []) if s.get("codec_type") == "video"), {})
            rate = vs.get("avg_frame_rate") or vs.get("r_frame_rate") or "30/1"
            try:
                num, den = rate.split("/", 1)
                src_fps = float(num) / float(den)
            except (ValueError, ZeroDivisionError):
                src_fps = 30.0
            premiere_clips.append({
                "path": cpath, "start_seconds": start, "end_seconds": end,
                "reason": clip.get("reason", ""), "source_fps": src_fps,
                "source_duration": dur, "has_audio": has_audio, "probe": probe,
            })

            src_w = int(vs.get("width", 0) or 0)
            src_h = int(vs.get("height", 0) or 0)
            reframe = compute_smart_crop_offset(cpath, src_w, src_h, width, height, sample_time=start + seg_dur * 0.4)
            vf_parts = [f"{reframe['crop_filter']},fps={frame_rate}"]
            grade_vf = build_color_filter(color_grade)
            if grade_vf:
                vf_parts.append(grade_vf)
            if transition == "fade":
                fade_vf = build_fade_filter(seg_dur, fade_in=0.2, fade_out=0.2)
                if fade_vf:
                    vf_parts.append(fade_vf)
            vf_parts.append("format=yuv420p")

            inter = tmp / f"clip_{idx:03d}.mp4"
            cmd = [ffmpeg, "-hide_banner", "-loglevel", "error", "-y", "-ss", f"{start:.3f}", "-i", str(cpath)]
            if not has_audio:
                cmd += ["-f", "lavfi", "-t", f"{seg_dur:.3f}", "-i", "anullsrc=channel_layout=stereo:sample_rate=48000"]
            cmd += [
                "-t", f"{seg_dur:.3f}", "-map", "0:v:0", "-map", "0:a:0" if has_audio else "1:a:0",
                "-vf", ",".join(vf_parts), "-af", "aresample=48000,apad",
                "-c:v", "libx264", "-preset", "veryfast", "-crf", "21",
                "-c:a", "aac", "-b:a", "160k", "-movflags", "+faststart", str(inter),
            ]
            proc = subprocess.run(cmd, capture_output=True, text=True, timeout=max(180, int(seg_dur * 10)), errors="replace")
            if proc.returncode == 0 and inter.is_file():
                concat_lines.append(f"file '{inter.as_posix()}'")

        if not concat_lines:
            raise RuntimeError("No clips could be rendered.")
        concat_file = tmp / "clips.txt"
        concat_file.write_text("\n".join(concat_lines), encoding="utf-8")
        current = tmp / "base.mp4"
        proc = subprocess.run([ffmpeg, "-hide_banner", "-loglevel", "error", "-y", "-f", "concat", "-safe", "0", "-i", str(concat_file), "-c", "copy", "-movflags", "+faststart", str(current)], capture_output=True, text=True, timeout=600)
        if proc.returncode != 0:
            raise RuntimeError(f"Concat failed: {proc.stderr[-500:]}")

        # Music mix (audible!)
        if selected_music_path and selected_music_path.is_file():
            with_music = tmp / "with_music.mp4"
            mf = build_music_mix_filter(timeline_duration, music_volume=0.45)
            p = subprocess.run([ffmpeg, "-hide_banner", "-loglevel", "error", "-y", "-i", str(current), "-stream_loop", "-1", "-i", str(selected_music_path), "-filter_complex", mf, "-map", "0:v:0", "-map", "[a]", "-t", f"{timeline_duration:.3f}", "-c:v", "copy", "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", str(with_music)], capture_output=True, text=True, timeout=600)
            if p.returncode == 0:
                current = with_music

        # Voice-over mix (keeps music audible via normalize=0)
        if vo_info and Path(vo_info["voiceover_path"]).is_file():
            with_vo = tmp / "with_vo.mp4"
            vf = build_voiceover_mix_filter(timeline_duration, bed_volume=0.72, voice_volume=1.25)
            p = subprocess.run([ffmpeg, "-hide_banner", "-loglevel", "error", "-y", "-i", str(current), "-i", vo_info["voiceover_path"], "-filter_complex", vf, "-map", "0:v:0", "-map", "[a]", "-t", f"{timeline_duration:.3f}", "-c:v", "copy", "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", str(with_vo)], capture_output=True, text=True, timeout=600)
            if p.returncode == 0:
                current = with_vo

        # SFX overlay (optional)
        if selected_sfx_path and selected_sfx_path.is_file():
            with_sfx = tmp / "with_sfx.mp4"
            sf = build_sfx_mix_filter(timeline_duration, sfx_volume=0.48)
            p = subprocess.run([ffmpeg, "-hide_banner", "-loglevel", "error", "-y", "-i", str(current), "-i", str(selected_sfx_path), "-filter_complex", sf, "-map", "0:v:0", "-map", "[a]", "-t", f"{timeline_duration:.3f}", "-c:v", "copy", "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", str(with_sfx)], capture_output=True, text=True, timeout=600)
            if p.returncode == 0:
                current = with_sfx

        shutil.copy2(current, output_mp4)

    # 8. Project deliverables: Premiere XML + auto-open JSX + AE FX JSX + EDL
    report_step("adobe", 88, "Generating Premiere Pro & After Effects editable projects…")
    pf = project_dir / "05_PROJECT_FILES"
    stamp = f"{datetime.now().strftime('%Y%m%d_%H%M%S')}_{uuid4().hex[:6]}"
    xml_path = pf / f"premiere_sequence_{stamp}.xml"
    prproj_path = pf / f"premiere_project_{stamp}.prproj"
    pr_jsx_path = pf / f"open_premiere_{stamp}.jsx"
    pr_log_path = pf / f"open_premiere_{stamp}.log"

    music_item = {"path": selected_music_path, "duration": timeline_duration, "probe": _ffprobe(selected_music_path)} if selected_music_path else None
    vo_item = {"path": Path(vo_info["voiceover_path"]), "duration": timeline_duration, "probe": vo_info["probe"]} if vo_info else None
    markers = [{"time_seconds": 0.0, "name": "Hook", "comment": plan.get("concept", "")[:160]}]
    write_premiere_xml(xml_path, project_name, premiere_clips, width, height, frame_rate, music_item, vo_item, markers=markers)
    all_media_paths = [c["path"] for c in premiere_clips]
    if selected_music_path:
        all_media_paths.append(selected_music_path)
    if vo_info and vo_info.get("voiceover_path"):
        all_media_paths.append(Path(vo_info["voiceover_path"]))
    write_premiere_auto_open_jsx(pr_jsx_path, xml_path, prproj_path, pr_log_path, media_paths=all_media_paths)

    ae_preset = _auto_ae_fx_for_mood(mood)
    ae_fx_jsx = pf / f"ae_fx_{ae_preset}_{stamp}.jsx"
    write_effects_comp_script(
        jsx_path=ae_fx_jsx,
        project_name=project_name,
        rendered_video=output_mp4,
        aep_path=ae_fx_jsx.with_suffix(".aep"),
        log_path=ae_fx_jsx.with_suffix(".log"),
        effect_preset=ae_preset,
        title_text=(plan.get("on_screen_text") or [project_name])[0],
        width=width, height=height, frame_rate=frame_rate,
    )

    edl_path = pf / f"edit_decision_list_{stamp}.json"
    edl_path.write_text(json.dumps({
        "project_name": project_name,
        "sequence": {"width": width, "height": height, "frame_rate": frame_rate, "aspect": aspect, "target_duration_seconds": target_duration, "color_grade": color_grade, "transition": transition},
        "clips": [{"source_path": str(c["path"]), "start_seconds": c["start_seconds"], "end_seconds": c["end_seconds"], "reason": c["reason"], "has_audio": c["has_audio"]} for c in premiere_clips],
        "voiceover": {"source_path": vo_info["voiceover_path"], "voice": vo_info["voice"]} if vo_info else None,
        "music": {"source_path": str(selected_music_path), "source": selected_music_source} if selected_music_path else None,
        "sfx": {"source_path": str(selected_sfx_path)} if selected_sfx_path else None,
    }, indent=2), encoding="utf-8")

    # 9. Automated QC
    report_step("qc", 94, "Running automated quality control checks…")
    qc_result = run_export_qc(
        output_mp4,
        expected_width=width,
        expected_height=height,
        target_duration_seconds=timeline_duration,
        source_clips=[str(c["path"]) for c in premiere_clips],
    )
    qc_path = pf / f"qc_report_{stamp}.json"
    qc_path.write_text(json.dumps(qc_result, indent=2), encoding="utf-8")

    # 10. Optional Premiere auto-open directly onto timeline
    premiere_launched = False
    if auto_open_premiere:
        pr_exe = find_premiere()
        if pr_exe:
            flags = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
            try:
                subprocess.Popen([str(pr_exe), "/C", "es.processFile", str(pr_jsx_path)], cwd=str(pf), creationflags=flags)
                premiere_launched = True
            except OSError:
                premiere_launched = False

    report_step("complete", 100, "Autonomous AI edit complete!")
    return {
        "status": "complete",
        "created_at": datetime.now(timezone.utc).isoformat(),
        "project_name": project_name,
        "brief": brief_info,
        "output_path": str(output_mp4.resolve()),
        "preview_url": f"/projects/{project_dir.name}/exports/{output_mp4.name}",
        "clip_count": len(premiere_clips),
        "duration_seconds": round(timeline_duration, 3),
        "color_grade": color_grade,
        "transition": transition,
        "ae_effect_preset": ae_preset,
        "script": plan.get("ad_script", ""),
        "on_screen_text": plan.get("on_screen_text", []),
        "voiceover": {"voice": vo_info["voice"], "path": vo_info["voiceover_path"]} if vo_info else None,
        "music": {"path": str(selected_music_path), "source": selected_music_source} if selected_music_path else None,
        "sfx": {"path": str(selected_sfx_path)} if selected_sfx_path else None,
        "premiere_xml_path": str(xml_path.resolve()),
        "premiere_jsx_path": str(pr_jsx_path.resolve()),
        "premiere_launched": premiere_launched,
        "after_effects_fx_jsx_path": str(ae_fx_jsx.resolve()),
        "edl_path": str(edl_path.resolve()),
        "plan_path": str(plan_path.resolve()),
        "analysis_report_path": str(report_path.resolve()),
        "organization_manifest_path": org_manifest.get("manifest_path"),
        "qc": {"status": qc_result["status"], "warnings": qc_result["warnings"], "errors": qc_result["errors"], "report_path": str(qc_path.resolve())},
    }
