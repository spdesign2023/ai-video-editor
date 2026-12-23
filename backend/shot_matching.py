"""Explainable shot matching engine connecting storyboard scenes to analyzed footage."""

from __future__ import annotations

from datetime import datetime, timezone
import json
from pathlib import Path
import re
from uuid import uuid4

from backend.media_organizer import classify_item


def _item_text(item: dict) -> str:
    ai = item.get("ai_analysis") or {}
    parts = [
        str(item.get("file_name", "")),
        str(ai.get("description", "")),
        " ".join(str(x) for x in (ai.get("visible_objects") or [])),
        " ".join(str(x) for x in (ai.get("actions") or [])),
        str(ai.get("environment", "")),
        " ".join(str(x) for x in (item.get("tags") or [])),
    ]
    return " ".join(parts).casefold()


def _score_candidate(item: dict, scene: dict, used_count: int) -> tuple[float, list[str]]:
    reasons: list[str] = []
    score = 0.0
    classification = item.get("classification") or classify_item(item)
    cat = classification.get("category", "Unclassified")
    qflags = set((item.get("quality") or {}).get("quality_flags", []) or [])
    tags = set(item.get("tags") or [])
    duration = float(item.get("duration_seconds", 0) or 0)

    if item.get("media_type") != "video" or duration < 1.0:
        return -100.0, ["Not a usable video clip (>=1s)."]

    if "mostly_black" in qflags or "unreadable_or_zero_duration" in qflags:
        return -50.0, ["Rejected due to mostly black or unreadable frames."]

    if cat in (scene.get("preferred_categories") or []):
        score += 4.0
        reasons.append(f"Matches preferred category {cat}.")
    elif cat == "Needs_Review":
        score -= 2.0
        reasons.append("Flagged as Needs_Review.")

    text = _item_text(item)
    tokens = set(re.findall(r"[a-z0-9]{3,}", text))
    matched = [kw for kw in (scene.get("keywords") or []) if kw in tokens or kw in text]
    if matched:
        kw_bonus = min(6.0, len(matched) * 1.5)
        score += kw_bonus
        reasons.append(f"Keyword match: {', '.join(matched[:5])}.")

    if "dark_or_underexposed" in qflags or "overexposed_or_blown_out" in qflags:
        score -= 1.8
        reasons.append("Exposure warning in technical quality check.")

    target_dur = float(scene.get("target_duration_seconds", 3.0) or 3.0)
    if duration >= target_dur:
        score += 1.5
        reasons.append("Clip length comfortably covers scene duration.")
    elif duration >= target_dur * 0.6:
        score += 0.6

    if "high_frame_rate_possible_slow_motion" in tags and "Slow_Motion" in (scene.get("preferred_categories") or []):
        score += 1.5
        reasons.append("High frame rate suitable for slow motion.")

    if used_count > 0:
        score -= used_count * 2.5
        reasons.append(f"Diversity penalty (already used {used_count}x).")

    return round(score, 2), reasons or ["General usable footage fallback."]


def match_storyboard_to_media(storyboard: dict, report: dict, top_k: int = 3) -> dict:
    """Rank analyzed videos per scene and assemble a proposed timeline clip list."""
    videos = [item for item in report.get("items", []) if item.get("media_type") == "video"]
    used_counts: dict[str, int] = {}
    matched_scenes: list[dict] = []
    timeline_clips: list[dict] = []

    for scene in storyboard.get("scenes", []):
        ranked = []
        for item in videos:
            src = item["source_path"]
            score, reasons = _score_candidate(item, scene, used_counts.get(src, 0))
            if score <= -40:
                continue
            ranked.append({
                "file_name": item.get("file_name"),
                "source_path": src,
                "duration_seconds": item.get("duration_seconds", 0),
                "category": (item.get("classification") or classify_item(item)).get("category"),
                "score": score,
                "reasons": reasons,
            })
        ranked.sort(key=lambda c: c["score"], reverse=True)
        top = ranked[: max(1, top_k)]

        chosen = top[0] if top else None
        if chosen:
            src = chosen["source_path"]
            used_counts[src] = used_counts.get(src, 0) + 1
            clip_dur = float(chosen["duration_seconds"] or 0)
            target_dur = float(scene.get("target_duration_seconds", 3.0) or 3.0)
            seg_len = min(clip_dur, max(1.0, target_dur))
            start = max(0.0, round((clip_dur - seg_len) * 0.35, 3))
            end = round(min(clip_dur, start + seg_len), 3)
            timeline_clips.append({
                "scene_number": scene["scene_number"],
                "scene_label": scene["label"],
                "source_path": src,
                "file_name": chosen["file_name"],
                "start_seconds": start,
                "end_seconds": end,
                "score": chosen["score"],
                "reason": "; ".join(chosen["reasons"]),
            })

        matched_scenes.append({
            **scene,
            "selected": chosen,
            "candidates": top,
        })

    total_planned = round(sum(c["end_seconds"] - c["start_seconds"] for c in timeline_clips), 3)
    return {
        "created_at": datetime.now(timezone.utc).isoformat(),
        "mode": storyboard.get("mode", "autonomous"),
        "brief": storyboard.get("brief"),
        "scene_count": len(matched_scenes),
        "planned_duration_seconds": total_planned,
        "scenes": matched_scenes,
        "clips": timeline_clips,
        "note": "Scores and reasons are transparent heuristics over local metadata/AI descriptions; review before final render.",
    }


def save_storyboard_package(project_dir: Path, package: dict) -> Path:
    dest = project_dir / "03_SELECTS"
    dest.mkdir(parents=True, exist_ok=True)
    stamp = f"{datetime.now().strftime('%Y%m%d_%H%M%S')}_{uuid4().hex[:6]}"
    out = dest / f"storyboard_{package.get('mode', 'auto')}_{stamp}.json"
    out.write_text(json.dumps(package, ensure_ascii=False, indent=2), encoding="utf-8")
    return out
