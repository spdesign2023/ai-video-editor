"""Reusable brand editing presets (similar to Adobe AI Assistant SKILL.md profiles)."""

from __future__ import annotations

import json
from pathlib import Path


DEFAULT_PRESETS: dict[str, dict] = {
    "charusat_admission_ad": {
        "id": "charusat_admission_ad",
        "name": "CHARUSAT Admission Ad",
        "description": "Energetic 60s admission campaign with bold color, vibrant pacing, and clear CTA.",
        "aspect": "landscape",
        "resolution": "1080",
        "frame_rate": 30,
        "target_duration_seconds": 60,
        "mood": "energetic",
        "color_grade": "vibrant",
        "transition": "cut",
        "ae_effect_preset": "action_zoom",
        "music_mood": "energetic",
        "voice_language": "Hindi",
        "voice_gender": "male",
        "brief_template": "Create a 60-second energetic university admission ad highlighting campus life, labs, achievements, and a strong call to action.",
    },
    "charusat_instagram_reel": {
        "id": "charusat_instagram_reel",
        "name": "CHARUSAT Instagram Reel (9:16)",
        "description": "Punchy 30s vertical Reel with smart subject-aware reframing and fast hook.",
        "aspect": "portrait",
        "resolution": "1080",
        "frame_rate": 30,
        "target_duration_seconds": 30,
        "mood": "cinematic",
        "color_grade": "cinematic",
        "transition": "cut",
        "ae_effect_preset": "glow_reveal",
        "music_mood": "energetic",
        "voice_language": "Gujarati",
        "voice_gender": "male",
        "brief_template": "Create a 30-second high-energy cinematic Instagram Reel with a strong visual hook and dynamic pacing.",
    },
    "charusat_event_recap": {
        "id": "charusat_event_recap",
        "name": "CHARUSAT Event Recap",
        "description": "Warm 90s event highlight reel with smooth fades and emotional storytelling.",
        "aspect": "landscape",
        "resolution": "1080",
        "frame_rate": 30,
        "target_duration_seconds": 90,
        "mood": "emotional",
        "color_grade": "warm",
        "transition": "fade",
        "ae_effect_preset": "dreamy",
        "music_mood": "emotional",
        "voice_language": "English",
        "voice_gender": "female",
        "brief_template": "Create a 90-second warm emotional event recap showcasing highlights, community moments, and memorable closing shots.",
    },
    "charusat_university_promo": {
        "id": "charusat_university_promo",
        "name": "CHARUSAT Brand Film",
        "description": "Premium 2-minute cinematic university showcase.",
        "aspect": "landscape",
        "resolution": "1080",
        "frame_rate": 24,
        "target_duration_seconds": 120,
        "mood": "cinematic",
        "color_grade": "cinematic",
        "transition": "fade",
        "ae_effect_preset": "cinematic",
        "music_mood": "cinematic",
        "voice_language": "English",
        "voice_gender": "male",
        "brief_template": "Create a 2-minute cinematic university brand film highlighting excellence, innovation, campus, and global vision.",
    },
}


def list_presets(presets_dir: Path | None = None) -> list[dict]:
    items = dict(DEFAULT_PRESETS)
    if presets_dir and presets_dir.is_dir():
        for file in sorted(presets_dir.glob("*.json")):
            try:
                data = json.loads(file.read_text(encoding="utf-8"))
                if isinstance(data, dict) and data.get("id"):
                    items[data["id"]] = data
            except (OSError, json.JSONDecodeError):
                continue
    return list(items.values())


def get_preset(preset_id: str, presets_dir: Path | None = None) -> dict | None:
    for item in list_presets(presets_dir):
        if item.get("id") == preset_id:
            return item
    return None


def save_custom_preset(presets_dir: Path, preset: dict) -> dict:
    pid = "".join(c if c.isalnum() or c in "_-" else "_" for c in str(preset.get("id", "")).strip().lower())
    if not pid:
        raise ValueError("Preset 'id' is required.")
    payload = dict(preset)
    payload["id"] = pid
    presets_dir.mkdir(parents=True, exist_ok=True)
    target = presets_dir / f"{pid}.json"
    target.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return {**payload, "preset_path": str(target.resolve())}
