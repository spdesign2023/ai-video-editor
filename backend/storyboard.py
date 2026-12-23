"""Storyboard builder for Mode A (script-based) and Mode B (autonomous)."""

from __future__ import annotations

from datetime import datetime, timezone
import re


def _split_script_lines(script: str) -> list[str]:
    """Split a user script into ordered visual beats/sentences."""
    raw_lines = [line.strip() for line in re.split(r"[\r\n]+", script.strip()) if line.strip()]
    beats: list[str] = []
    for line in raw_lines:
        # Further split long paragraphs into sentences while keeping short headers intact.
        if len(line) > 140:
            parts = [p.strip() for p in re.split(r"(?<=[.!?।])\s+", line) if p.strip()]
            beats.extend(parts)
        else:
            beats.append(line)
    return beats[:24]


def _keywords(text: str) -> list[str]:
    stop = {
        "the", "and", "for", "with", "that", "this", "from", "your", "our", "are", "was",
        "were", "have", "has", "will", "about", "into", "over", "then", "than", "very",
    }
    words = []
    seen = set()
    for w in re.findall(r"[a-z0-9]{3,}", text.casefold()):
        if w not in stop and w not in seen:
            seen.add(w)
            words.append(w)
    return words[:12]


def build_script_storyboard(brief_info: dict, user_script: str) -> dict:
    """Mode A: turn a user-provided script into a timed visual storyboard."""
    beats = _split_script_lines(user_script)
    if not beats:
        raise ValueError("Script is empty; provide at least one line or switch to autonomous mode.")
    total_duration = float(brief_info["target_duration_seconds"])
    weights = [max(4, len(b.split())) for b in beats]
    weight_sum = sum(weights)

    scenes: list[dict] = []
    cursor = 0.0
    for idx, (line, weight) in enumerate(zip(beats, weights), start=1):
        dur = round(total_duration * (weight / weight_sum), 2)
        if idx == len(beats):
            dur = round(max(1.5, total_duration - cursor), 2)
        preferred = ["Establishing_Shots", "Drone_Footage"] if idx == 1 else (
            ["Logos_And_Branding", "Close_Ups"] if idx == len(beats)
            else ["Main_Footage", "B_Roll", "Close_Ups", "Interviews"]
        )
        scenes.append({
            "scene_number": idx,
            "label": f"Scene {idx}",
            "role": "opening" if idx == 1 else ("closing" if idx == len(beats) else "body"),
            "narration_line": line,
            "visual_direction": line[:180],
            "keywords": _keywords(line + " " + " ".join(brief_info.get("keywords", []))),
            "preferred_categories": preferred,
            "target_start_seconds": round(cursor, 2),
            "target_duration_seconds": dur,
        })
        cursor += dur

    return {
        "created_at": datetime.now(timezone.utc).isoformat(),
        "mode": "script",
        "brief": brief_info,
        "scene_count": len(scenes),
        "target_duration_seconds": total_duration,
        "scenes": scenes,
    }


def build_autonomous_storyboard(brief_info: dict) -> dict:
    """Mode B: create a structured creative story arc from the brief alone."""
    total_duration = float(brief_info["target_duration_seconds"])
    mood = brief_info.get("mood", "cinematic")
    purpose = brief_info.get("purpose", "promotional_film")
    brief_keywords = list(brief_info.get("keywords", []))

    arc = [
        ("Hook / Opening Impact", "opening", 0.14, ["Establishing_Shots", "Drone_Footage", "Slow_Motion"], "Strong attention-grabbing opening shot setting mood and scale."),
        ("Environment & Context", "establish", 0.18, ["Establishing_Shots", "B_Roll", "Drone_Footage"], "Show the setting, location, and atmosphere."),
        ("Core Subject & Action", "showcase", 0.24, ["Main_Footage", "B_Roll", "Interviews"], "Highlight people, activities, and key story moments."),
        ("Details & Emotion", "detail", 0.20, ["Close_Ups", "Slow_Motion", "B_Roll"], "Intimate close-ups and expressive details to build connection."),
        ("Climax / Peak Energy", "climax", 0.14, ["Slow_Motion", "Main_Footage", "B_Roll"], "Highest-energy or most memorable visual sequence."),
        ("Closing & Brand Card", "closing", 0.10, ["Logos_And_Branding", "Establishing_Shots", "Close_Ups"], "Clean resolving shot with logo/brand sign-off."),
    ]
    if total_duration <= 20:
        # Compact 4-beat arc for short Reels/ads.
        arc = [
            ("Hook", "opening", 0.22, ["Establishing_Shots", "Close_Ups", "Slow_Motion"], "Instant visual hook in the first 3 seconds."),
            ("Action", "showcase", 0.32, ["Main_Footage", "B_Roll"], "Core visual message with brisk pacing."),
            ("Highlight", "climax", 0.26, ["Close_Ups", "Slow_Motion", "B_Roll"], "Best hero shot / emotional peak."),
            ("Outro / CTA", "closing", 0.20, ["Logos_And_Branding", "Close_Ups"], "Strong ending with brand identity."),
        ]

    scenes: list[dict] = []
    cursor = 0.0
    for idx, (label, role, share, preferred, direction) in enumerate(arc, start=1):
        dur = round(total_duration * share, 2)
        if idx == len(arc):
            dur = round(max(1.5, total_duration - cursor), 2)
        scenes.append({
            "scene_number": idx,
            "label": label,
            "role": role,
            "narration_line": "",
            "visual_direction": f"[{mood} {purpose.replace('_', ' ')}] {direction}",
            "keywords": _keywords(f"{label} {direction} {' '.join(brief_keywords)}"),
            "preferred_categories": preferred,
            "target_start_seconds": round(cursor, 2),
            "target_duration_seconds": dur,
        })
        cursor += dur

    return {
        "created_at": datetime.now(timezone.utc).isoformat(),
        "mode": "autonomous",
        "brief": brief_info,
        "scene_count": len(scenes),
        "target_duration_seconds": total_duration,
        "scenes": scenes,
    }
