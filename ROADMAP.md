# CHARUSAT AI Video Editor: Development Roadmap

## Phase 1: Foundation — verified with known gaps

- `backend/app.py`: FastAPI health, media scan, clip export, and local web entry point.
- `frontend/index.html`: browser workflow for scanning, selecting clips, rendering, and analysis status.
- `scripts/detect_adobe.ps1`: intended Adobe path detection; currently has a PowerShell parse error. Premiere Pro and After Effects paths were confirmed directly during setup.
- `.venv`: project-local dependencies installed with Python 3.15.3 because Python 3.11 is not installed on this PC.
- FFmpeg and FFprobe 9.1: installed and confirmed on the machine. The running app receives the FFmpeg path when launched.
- `/health`: returned `ok`; FFmpeg and FFprobe reported available.
- A temporary sample clip completed scan and MP4 export end to end.

## Phase 2: Media Intelligence — in progress

1. `backend/media_intelligence.py` — FFprobe inventory, thumbnails, FFmpeg visual scene-change timestamps, technical tags, JSON report, and contact sheet. Optional local vision descriptions now call the model adapter when available.
2. `backend/local_ai.py` — local-only Ollama status and image-description calls; configured for `qwen2.5vl:3b`. Model installation/download is still pending, so semantic analysis is not yet available on this PC.
3. `backend/edit_planner.py` and `backend/app.py` — validate a local model's proposed edit against scanned clips and save an EDL plan.
4. `frontend/index.html` — three-step workflow, brief field, optional AI plan controls, footage analysis, and export/Adobe controls.
5. Add proxy generation and review controls after the AI analysis workflow is verified with real footage.
6. Add local speech recognition after the vision model and Python runtime compatibility have been verified.
7. Add cautious media organization: label and copy/reference media into project folders only after preview and explicit user choice. Never move or modify source footage by default.

## Phase 3: Creative Intelligence

- `backend/creative_brief.py`: parse brief, duration, mood, audience, platform, and required assets.
- `backend/storyboard.py`: create a reviewable sequence outline and shot needs from the brief.
- `backend/shot_matching.py`: rank analyzed shots against storyboard needs; expose scores and reasons for user review.
- `frontend/index.html`: project brief, script, storyboard, and shot review screens.

## Phase 4: Automated Editing

- `backend/edit_decision.py`: produce a versioned edit decision list with clip references and in/out points.
- `backend/audio_plan.py`: place user-provided music/voice-over and apply safe mix levels; no unlicensed music downloads.
- `backend/render.py`: export preview and final MP4 from a validated edit plan.
- Add titles and simple transitions only after the edit plan is inspectable and repeatable.

## Phase 5: Adobe Integration

- `backend/premiere_interchange.py`: first Final Cut Pro 7 XML timeline generation from selected clips and trim points. MP4 export now also creates a Premiere timeline XML, and the UI can start the detected Premiere app with that file.
- Validation so far: generated XML parses and points to the selected source media. Actual import/open behavior inside Premiere Pro still needs confirmation on the installed version. Adobe documents importing supported FCP7 XML with File > Import.
- `backend/after_effects.py`: generates a JSX script to import the rendered MP4 into an editable composition and save an `.aep`. This ran in the installed After Effects 2026 on the Achivement export; the `.aep` and success log were created.
- Still outstanding: editable title/transition templates and compositions built from the source edit plan, plus richer Premiere tracks/effects. The current AE composition wraps the final MP4 as one layer.
- Premiere's installed version has not yet been used to confirm XML import. XML syntax and generated references have been checked.

## Phase 6: Rendering and Quality Control

- `backend/quality_control.py`: verify output file, duration, aspect, frame rate, black/silent sections, missing media, and audio peaks.
- `backend/revisions.py`: retain edit versions and translate user revision requests into explicit edit-plan changes.
- Add preview approval and export settings report.

## Current limits

- Scene-change timestamps are based on visual differences, not an understanding of people, objects, activities, or story.
- The current export is a selected-clip assembly with trim and aspect settings; it is not yet a professional multi-track editor.
- Local vision uses Ollama and no paid API. Speech-to-text is not installed.
- Large-footage performance and the added analysis workflow still need checks with the user's real footage before these features are considered production-ready.

## Achivement project run: 22 Dec 2026

- Analysed `C:\Users\Sandip Panchal\Desktop\charusat ad\achivment video`: 141 files (31 videos, 12 audio, 98 images). The local vision model returned usable descriptions for 122 visual files; the remaining visual files need manual review.
- Saved the report and contact sheet under `workspace/projects/Achivement/02_ANALYSIS/analysis_20261222_133527_e01fda/`.
- Created a 48.7-second, 1920x1080, 30 fps H.264 MP4 from seven selected source clips. The render report confirms file, duration, dimensions, codec, and clip count. Black-frame, audio clipping, synchronization, and semantic output checks were not performed.
- Generated a Premiere FCP7 XML timeline and opened Premiere Pro with that XML path. The XML parses and references the selected source clips, but the import result inside Premiere was not independently confirmed.
- Opened the generated After Effects JSX. After Effects saved an `.aep` project containing the rendered MP4 as one composition layer.
- The local vision model sometimes proposed clip reasons that did not match its own frame descriptions. The planner now rejects mismatches and uses a locally grounded sequence when priority coverage is missing. Its frame labels and timeline choices still need human review.
- `setup.ps1` now reuses the existing virtual environment and accepts Python 3.11 or later. `run.ps1` and `setup.ps1` locate the already installed WinGet FFmpeg binaries if they are not on the current PATH.
- Follow-up export `montage_20261222_144736_7507ac.mp4` includes source audio and `audio/2.mp3` mixed at 25%. Its Premiere XML has two audio tracks. The app now offers scanned audio tracks in the export screen.
- Follow-up After Effects project `after_effects_20261222_144738_38c3c2.aep` was created and logged successfully. Its edit comp contains seven original source clips and a separate music layer; a second comp holds the finished MP4 for reference.
- A native `.prproj` has not been created in the project folder. Premiere's CLI scripting switch needs a small configuration file inside its Program Files install; user approval is pending before that Adobe install change.

## Remaining work

- Add multi-frame and scene-level semantic review, speech transcription, music beat analysis, titles, transitions, and richer multi-track Adobe timelines.
- Confirm Premiere's imported timeline visually and add deeper final-render quality checks.
- Provide edit-plan review and revision controls before final export.
