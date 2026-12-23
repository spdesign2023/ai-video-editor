# CHARUSAT AI Video Editor

**Local-First Autonomous AI Video Editing Agent for Windows 11**  
Integrates **FFmpeg (GPU NVENC)**, **Local Ollama Vision (`qwen2.5vl:3b`)**, **Adobe Premiere Pro (2026/2027)**, **Adobe After Effects (2026)**, and a built-in **MCP Server**.

> Turn raw shoot footage + a short creative brief (e.g., *"1 min energetic admission ad"*) into a graded MP4 video, voice-over, music & SFX mix, editable Premiere Pro `.prproj` timeline, After Effects `.jsx` motion graphics, SRT captions, and an automated QC report — all locally on your PC.

---

## Screenshots

> Add your screenshots to `docs/screenshots/` and they will render automatically here:

- **Step 1 — Import, Brand Presets & One-Click Autonomous Mode:** `docs/screenshots/step1-dashboard.png`
- **Step 3 — Editable Voice-Over Script & Title Cards:** `docs/screenshots/step3-script.png`
- **Step 5 — Preview, Auto-Captions, QC, History & Adobe Launch:** `docs/screenshots/step5-preview-adobe.png`
- **Premiere Pro Auto-Opened Timeline:** `docs/screenshots/premiere-timeline.png`

---

## Key Features

### 1. Fully Autonomous AI Director (Hands-Free Mode)
- Select a raw footage folder + enter a short brief (e.g. `1 min admission ad`).
- Automatically analyzes footage, organizes bins, writes a script, generates neural voice-over, picks music & SFX (or synthesizes a royalty-free stereo music bed locally), renders MP4, generates Premiere XML/auto-open JSX & After Effects FX JSX, and runs automated QC.

### 2. Local Media Intelligence & Safe Organization
- **Zero destructive edits:** Originals are never moved, renamed, or deleted.
- FFprobe metadata, thumbnails, scene-cut detection, sampled exposure/black-frame/loudness checks (`backend/media_quality.py`).
- **GPU NVENC editing proxies** with resume support (`backend/proxy_manager.py`).
- Non-destructive classification into 14 `RAW_MEDIA/` bins with manual overrides (`backend/media_organizer.py`).
- Persistent disk-backed job tracking (`backend/job_store.py`).

### 3. Creative Intelligence (Mode A & Mode B)
- **Mode A (Script-Based):** Matches user-provided script lines scene by scene.
- **Mode B (Autonomous):** Parses mood, rhythm, aspect ratio, duration, and story arc from a brief (`backend/creative_brief.py`, `backend/storyboard.py`, `backend/shot_matching.py`).
- **CHARUSAT Brand Presets** (`backend/brand_presets.py`): One-click profiles for *Admission Ad*, *Instagram Reel (9:16)*, *Event Recap*, and *Brand Film*.

### 4. Audio, Music, SFX & Smart Reframing
- **Multi-language Neural Voice-Over (`edge-tts`):** **Hindi**, **Gujarati**, and **English** (male & female voices) with emotion-based prosody (`backend/audio_engine.py`).
- **Local Music Library + Procedural Synth:** Scan any local downloaded royalty-free/Envato folder and auto-select mood-matched music & SFX, or generate a 100% royalty-free stereo `.wav` bed locally via FFmpeg (`backend/music_library.py`).
- **Proper Audio Mix:** Fixed `amix normalize=0` ducking so background music stays clearly audible under voice-over, plus optional SFX overlay.
- **Silence / Dead-Air Removal & Auto-Captions (SRT):** Detect & cut dead air and generate timed `.srt` subtitles with optional safe-zone burn (`backend/silence_and_captions.py`).
- **Smart Subject-Aware Reframing:** Edge/detail energy-based horizontal smart crop for `16:9` → `9:16` Reels / `4:5` / `1:1` (`backend/smart_reframe.py`).

### 5. Adobe Premiere Pro & After Effects Integration
- **Premiere Pro (`backend/premiere_interchange.py`):**
  - Multi-version auto-detection (2026 & 2027).
  - Generates FCP7 XML with `file://localhost/` URIs, timeline markers, and **Basic Motion auto-scale**.
  - ExtendScript auto-open via `/C es.processFile` converts XML to a native `.prproj`, **auto-relinks media**, auto-scales clips to fill the frame, and opens the sequence directly on the timeline.
- **After Effects (`backend/after_effects.py`):**
  - Generates editable JSX scripts for **animated Title Cards, Lower Thirds, and Logo Outros**.
  - Generates Adjustment Layer FX comps (`cinematic`, `glow_reveal`, `dreamy`, `sharpen_clean`, `vintage`, `action_zoom`).

### 6. Automated QC, Version History & Rollback
- **Automated QC (`backend/quality_control.py`):** Checks missing media, resolution, duration, video/audio codecs, black frames, silent gaps, and audio peak clipping.
- **Revision Engine & Rollback (`backend/revisions.py`, `backend/version_history.py`):** Natural-language edits (e.g. *"Reduce to 30 seconds and make it warm"*) produce versioned EDLs with **before/after diffs** and one-click rollback.

### 7. Built-in Local MCP Server
Zero-dependency stdio JSON-RPC **Model Context Protocol (MCP)** server (`backend/mcp_server.py`) so AI agents (Claude Desktop, Antigravity, Codex) can control the editor locally.

---

## Project Architecture

```text
CHARUSAT_AI_EDITOR_Starter/
├── backend/
│   ├── app.py                  # FastAPI server & REST endpoints
│   ├── autonomous_agent.py     # One-click end-to-end AI Director
│   ├── media_intelligence.py   # FFprobe, thumbnails, scene cuts, AI descriptions
│   ├── media_quality.py        # Exposure, black-frame, silence & peak checks
│   ├── media_organizer.py      # Non-destructive 14-bin RAW_MEDIA classifier
│   ├── proxy_manager.py        # GPU NVENC proxy generator (resume-safe)
│   ├── job_store.py            # Persistent disk-backed job store
│   ├── local_ai.py             # Local Ollama vision adapter (qwen2.5vl:3b)
│   ├── creative_brief.py       # Natural-language brief parser
│   ├── storyboard.py           # Mode A (script) & Mode B (auto) storyboards
│   ├── shot_matching.py        # Explainable shot ranking engine
│   ├── edit_planner.py         # Validated edit planner with safe fallback
│   ├── audio_engine.py         # Hindi/Gujarati/English voices & mix filters
│   ├── music_library.py        # Local library scanner & FFmpeg synth music bed
│   ├── silence_and_captions.py # Dead-air removal, SRT captions, whisper.cpp hook
│   ├── color_and_fx.py         # Color-grade presets, .cube LUT & fades
│   ├── smart_reframe.py        # Subject-aware edge-energy smart crop (9:16)
│   ├── brand_presets.py        # Reusable brand editing profiles
│   ├── premiere_interchange.py # FCP7 XML + auto-open/relink/scale ExtendScript
│   ├── after_effects.py        # AE title/lower-third/logo & real FX JSX builder
│   ├── quality_control.py      # Automated post-render QC engine
│   ├── revisions.py            # Natural-language EDL revision rules
│   ├── version_history.py      # Append-only EDL history, diff & rollback
│   └── mcp_server.py           # Zero-dependency stdio MCP server
├── frontend/
│   └── index.html              # Dark 5-step studio web UI
├── scripts/
│   ├── choose_folder.ps1       # Native Windows folder picker
│   └── detect_adobe.ps1        # Premiere Pro & After Effects detector
├── run.bat                     # Double-click launcher (starts server + browser)
├── run.ps1                     # PowerShell launcher
├── setup.ps1                   # Environment setup script
└── requirements.txt
```

---

## Requirements

- **OS:** Windows 11 (64-bit)
- **Python:** 3.11+
- **FFmpeg / FFprobe:** Installed and available on `PATH` (or via WinGet `Gyan.FFmpeg`)
- **Ollama (Optional but recommended):** With `qwen2.5vl:3b` pulled for local frame descriptions
- **Adobe Premiere Pro & After Effects (Optional):** Auto-detected if installed in standard Adobe folders

---

## Quick Start

```powershell
# 1. Setup virtual environment & dependencies
Set-ExecutionPolicy -Scope Process Bypass
.\setup.ps1

# 2. Launch the studio (or simply double-click run.bat)
.\run.bat
```

Then open:
- **Studio UI:** `http://127.0.0.1:8787`
- **Interactive API Docs:** `http://127.0.0.1:8787/docs`

---

## Running the MCP Server

```powershell
.venv\Scripts\python.exe -m backend.mcp_server
```

**Exposed MCP tools:** `list_projects`, `system_status`, `list_brand_presets`, `analyze_creative_brief`, `generate_storyboard`, `run_project_qc`, `detect_media_silences`.

---

## Privacy & Notes

- Raw footage, projects, exports, and thumbnails stay **100% local** in `workspace/` (excluded by `.gitignore`).
- Voice-over synthesis via `edge-tts` sends **only narration text** to Microsoft Edge's online speech service.
- Copyrighted audio is never downloaded automatically; use your own licensed tracks (e.g., downloaded Envato folder) or the built-in local royalty-free music synthesizer.

---

## Verification

Tested on an isolated synthetic demo project across **21 HTTP endpoints** (`21 PASSED, 0 FAILED`): scanning, AI analysis, contact sheet, organization + overrides, GPU NVENC proxies + resume, Mode A/B storyboards, music synthesis & library scan, AE title/FX JSX, `16:9` & `9:16` smart-crop exports with Premiere XML validation, automated QC, silence removal, SRT captions, brand presets, MCP JSON-RPC, and EDL revision/rollback.
