"""Natural-language EDL revision engine creating versioned edit plans."""

from __future__ import annotations

import copy
from datetime import datetime, timezone
import json
from pathlib import Path
import re
from uuid import uuid4

from backend.media_organizer import classify_item


def _extract_seconds(text: str) -> int | None:
    sec = re.search(r"\b(\d{1,4})[\s-]*(?:sec|secs|second|seconds|s)\b", text)
    if sec:
        return max(5, min(600, int(sec.group(1))))
    minute = re.search(r"\b(\d{1,2}(?:\.\d+)?)[\s-]*(?:min|mins|minute|minutes|m)\b", text)
    if minute:
        return max(5, min(600, round(float(minute.group(1)) * 60)))
    return None


def apply_revision(
    edl: dict,
    instruction: str,
    report: dict | None = None,
) -> dict:
    """Apply natural-language revision rules to an EDL and return a new versioned copy."""
    updated = copy.deepcopy(edl)
    seq = updated.setdefault("sequence", {})
    clips: list[dict] = list(updated.get("clips") or [])
    text = instruction.strip().casefold()
    changes: list[str] = []

    # 1. Transition adjustments
    if any(tok in text for tok in ("reduce transition", "no transition", "clean cut", "remove transition", "less transition")):
        seq["transition"] = "cut"
        changes.append("Set transition style to 'cut' (removed fade transitions).")
    elif any(tok in text for tok in ("smooth transition", "add fade", "fade transition", "softer transition")):
        seq["transition"] = "fade"
        changes.append("Set transition style to 'fade'.")

    # 2. Color grade / mood adjustments
    for preset in ("cinematic", "warm", "cool", "vibrant", "moody", "high_contrast"):
        label = preset.replace("_", " ")
        if label in text or preset in text:
            seq["color_grade"] = preset
            changes.append(f"Set color grade preset to '{preset}'.")
            break
    if "emotional" in text and "color_grade" not in seq:
        seq["color_grade"] = "warm"
        changes.append("Adjusted color grade to 'warm' for a more emotional feel.")

    # 3. Shot preference injection (close-up / slow-motion / drone / establishing)
    if report and any(tok in text for tok in ("more close-up", "more closeup", "close up", "close-up")):
        existing_paths = {c.get("source_path") for c in clips}
        candidates = [
            item for item in report.get("items", [])
            if item.get("media_type") == "video"
            and item.get("source_path") not in existing_paths
            and (item.get("classification") or classify_item(item)).get("category") == "Close_Ups"
            and float(item.get("duration_seconds", 0) or 0) >= 2.0
        ]
        if candidates:
            pick = candidates[0]
            dur = min(3.5, float(pick["duration_seconds"]))
            insert_at = min(len(clips), max(1, len(clips) // 2))
            clips.insert(insert_at, {
                "source_path": pick["source_path"],
                "start_seconds": 0.0,
                "end_seconds": round(dur, 3),
                "reason": "Added via revision: more close-up shots.",
                "has_audio": "has_audio_track" in (pick.get("tags") or []),
            })
            changes.append(f"Inserted close-up clip '{pick['file_name']}' at position {insert_at + 1}.")

    if report and any(tok in text for tok in ("slow motion", "slow-motion", "slowmo")):
        existing_paths = {c.get("source_path") for c in clips}
        candidates = [
            item for item in report.get("items", [])
            if item.get("media_type") == "video"
            and item.get("source_path") not in existing_paths
            and (item.get("classification") or classify_item(item)).get("category") == "Slow_Motion"
            and float(item.get("duration_seconds", 0) or 0) >= 2.0
        ]
        if candidates:
            pick = candidates[0]
            dur = min(4.0, float(pick["duration_seconds"]))
            clips.insert(0, {
                "source_path": pick["source_path"],
                "start_seconds": 0.0,
                "end_seconds": round(dur, 3),
                "reason": "Added via revision: stronger slow-motion opening.",
                "has_audio": "has_audio_track" in (pick.get("tags") or []),
            })
            changes.append(f"Placed slow-motion hero shot '{pick['file_name']}' at the opening.")

    # 4. Duration adjustment (scale clips proportionally while keeping >= 1.0s each)
    new_duration = _extract_seconds(text)
    if new_duration is not None and clips:
        seq["target_duration_seconds"] = new_duration
        current_total = sum(max(0.0, float(c["end_seconds"]) - float(c["start_seconds"])) for c in clips)
        if current_total > 0 and current_total > new_duration:
            scale = new_duration / current_total
            trimmed: list[dict] = []
            running = 0.0
            for clip in clips:
                remaining = new_duration - running
                if remaining <= 0.5:
                    break
                seg = max(0.8, (float(clip["end_seconds"]) - float(clip["start_seconds"])) * scale)
                seg = min(seg, remaining)
                start = float(clip["start_seconds"])
                new_clip = dict(clip)
                new_clip["end_seconds"] = round(start + seg, 3)
                trimmed.append(new_clip)
                running += seg
            clips = trimmed
            changes.append(f"Trimmed timeline from {current_total:.1f}s to {running:.1f}s (target {new_duration}s).")
        else:
            changes.append(f"Updated target_duration_seconds to {new_duration}s.")

    # 5. Ending preference
    if any(tok in text for tok in ("ending stronger", "stronger ending", "better ending")) and len(clips) > 1:
        seq["ending_style"] = "strong_hold_with_logo"
        changes.append("Marked ending_style='strong_hold_with_logo' for stronger outro.")

    updated["clips"] = clips
    updated["revision"] = {
        "created_at": datetime.now(timezone.utc).isoformat(),
        "instruction": instruction.strip(),
        "changes_applied": changes or ["No automatic rule matched this instruction; recorded for manual review."],
        "planned_duration_seconds": round(
            sum(max(0.0, float(c["end_seconds"]) - float(c["start_seconds"])) for c in clips), 3
        ),
    }
    return updated


def save_revision_edl(project_dir: Path, revised_edl: dict) -> Path:
    dest = project_dir / "05_PROJECT_FILES"
    dest.mkdir(parents=True, exist_ok=True)
    stamp = f"{datetime.now().strftime('%Y%m%d_%H%M%S')}_{uuid4().hex[:6]}"
    out = dest / f"edit_decision_list_rev_{stamp}.json"
    out.write_text(json.dumps(revised_edl, ensure_ascii=False, indent=2), encoding="utf-8")
    return out
