"""Non-destructive media classifier and RAW_MEDIA organizer.

Never moves, renames, or deletes original camera footage. By default writes a
JSON manifest (plus optional copies under the project's `03_SELECTS/RAW_MEDIA/`).
"""

from __future__ import annotations

from datetime import datetime, timezone
import json
from pathlib import Path
import shutil


RAW_MEDIA_CATEGORIES = (
    "Main_Footage",
    "B_Roll",
    "Interviews",
    "Close_Ups",
    "Drone_Footage",
    "Slow_Motion",
    "Establishing_Shots",
    "Audio",
    "Music",
    "Voice_Over",
    "Images",
    "Logos_And_Branding",
    "Unclassified",
    "Needs_Review",
)

_REVIEW_FLAGS = {
    "needs_review",
    "unreadable_or_zero_duration",
    "mostly_black",
    "dark_or_underexposed",
    "overexposed_or_blown_out",
}


def classify_item(item: dict) -> dict:
    """Assign a conservative category, confidence score, and human-readable reason."""
    name = str(item.get("file_name", "")).casefold()
    source_str = str(item.get("source_path", "")).casefold()
    kind = item.get("media_type", "unknown")
    tags = set(item.get("tags", []) or [])
    qflags = set((item.get("quality") or {}).get("quality_flags", []) or [])
    ai = item.get("ai_analysis") or {}
    desc = str(ai.get("description", "")).casefold()
    shot_scale = str(ai.get("shot_scale", "")).casefold()
    people_present = bool(ai.get("people_present", False))
    duration = float(item.get("duration_seconds", 0) or 0)
    fps = float(item.get("frame_rate", 0) or 0)
    evidence = f"{name} {source_str} {desc}"

    if item.get("probe_error") or item.get("thumbnail_error") or (tags | qflags) & _REVIEW_FLAGS:
        return {
            "category": "Needs_Review",
            "confidence": 0.9,
            "reason": f"Flagged for review ({', '.join(sorted((tags | qflags) & _REVIEW_FLAGS)) or 'probe/thumbnail error'}).",
            "source": "auto",
        }

    # Images & Branding
    if kind == "image":
        if any(tok in evidence for tok in ("logo", "brand", "emblem", "seal", "badge", "watermark", "icon", "naac")):
            return {"category": "Logos_And_Branding", "confidence": 0.8, "reason": "Image filename or description indicates logo/branding.", "source": "auto"}
        return {"category": "Images", "confidence": 0.85, "reason": "Still image asset.", "source": "auto"}

    # Audio buckets
    if kind == "audio":
        if any(tok in name for tok in ("voice", "vo_", "vo-", "narration", "script", "speech", "dub")):
            return {"category": "Voice_Over", "confidence": 0.82, "reason": "Audio filename suggests voice-over or narration.", "source": "auto"}
        if any(tok in name for tok in ("music", "bgm", "track", "song", "instrumental", "theme", "score")) or duration >= 40:
            return {"category": "Music", "confidence": 0.72, "reason": "Audio name or length suggests background music.", "source": "auto"}
        return {"category": "Audio", "confidence": 0.65, "reason": "General audio/SFX recording.", "source": "auto"}

    # Video buckets
    if kind == "video":
        if any(tok in evidence for tok in ("drone", "aerial", "bird's eye", "bird eye", "top-down", "from above", "sky view")):
            return {"category": "Drone_Footage", "confidence": 0.78, "reason": "Metadata or description indicates aerial/drone shot.", "source": "auto"}
        if fps >= 48 or "slowmo" in name or "slow_mo" in name or "slow motion" in evidence:
            return {"category": "Slow_Motion", "confidence": 0.8, "reason": f"High frame rate ({fps:.1f} fps) or slow-motion tag.", "source": "auto"}
        if any(tok in evidence for tok in ("interview", "talking head", "speaking to camera", "podium", "microphone", "speech")):
            return {"category": "Interviews", "confidence": 0.72, "reason": "Description/name indicates interview or speech.", "source": "auto"}
        if shot_scale == "close" or any(tok in evidence for tok in ("close-up", "close up", "closeup", "macro")):
            return {"category": "Close_Ups", "confidence": 0.72, "reason": "Shot scale or description indicates a close-up.", "source": "auto"}
        if shot_scale == "wide" or any(tok in evidence for tok in ("establishing", "wide shot", "exterior", "campus view", "aerial view", "building facade")):
            return {"category": "Establishing_Shots", "confidence": 0.7, "reason": "Wide/exterior description suggests establishing shot.", "source": "auto"}
        if not desc:
            return {"category": "Needs_Review", "confidence": 0.35, "reason": "No AI visual description available yet; review manually.", "source": "auto"}
        if people_present and duration >= 6.0:
            return {"category": "Main_Footage", "confidence": 0.6, "reason": "Longer clip with people present.", "source": "auto"}
        if duration >= 2.0:
            return {"category": "B_Roll", "confidence": 0.58, "reason": "Usable supplemental visual clip.", "source": "auto"}
        return {"category": "Needs_Review", "confidence": 0.4, "reason": "Very short clip (<2s); confirm usability.", "source": "auto"}

    return {"category": "Unclassified", "confidence": 0.2, "reason": "Unsupported or unknown media type.", "source": "auto"}


def organize_report(
    report: dict,
    project_dir: Path,
    mode: str = "manifest",
    overrides: dict[str, str] | None = None,
) -> dict:
    """Build (and optionally copy into) a structured RAW_MEDIA organization inside `project_dir`.

    Original footage is NEVER moved or modified.
    `mode`: "manifest" (default, metadata only) or "copy" (copy files into `03_SELECTS/RAW_MEDIA/`).
    """
    if mode not in {"manifest", "copy"}:
        raise ValueError("mode must be 'manifest' or 'copy'")

    overrides_path = project_dir / "02_ANALYSIS" / "classification_overrides.json"
    saved_overrides: dict[str, str] = {}
    if overrides_path.is_file():
        try:
            saved_overrides = json.loads(overrides_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            saved_overrides = {}
    if overrides:
        for source_path, cat in overrides.items():
            if cat in RAW_MEDIA_CATEGORIES:
                saved_overrides[str(Path(source_path).resolve())] = cat
        overrides_path.parent.mkdir(parents=True, exist_ok=True)
        overrides_path.write_text(json.dumps(saved_overrides, indent=2), encoding="utf-8")

    raw_media_root = project_dir / "03_SELECTS" / "RAW_MEDIA"
    if mode == "copy":
        for cat in RAW_MEDIA_CATEGORIES:
            (raw_media_root / cat).mkdir(parents=True, exist_ok=True)

    counts = {cat: 0 for cat in RAW_MEDIA_CATEGORIES}
    entries: list[dict] = []

    for item in report.get("items", []):
        source = Path(item["source_path"]).resolve()
        info = classify_item(item)
        key = str(source)
        if key in saved_overrides and saved_overrides[key] in RAW_MEDIA_CATEGORIES:
            info = {
                "category": saved_overrides[key],
                "confidence": 1.0,
                "reason": "User-confirmed classification override.",
                "source": "user_override",
            }
        cat = info["category"]
        counts[cat] = counts.get(cat, 0) + 1
        copied_to = None
        copy_error = None
        if mode == "copy" and source.is_file():
            dest = raw_media_root / cat / source.name
            if not dest.exists():
                try:
                    shutil.copy2(source, dest)
                except OSError as exc:
                    copy_error = str(exc)
            if dest.is_file():
                copied_to = str(dest.resolve())

        entries.append({
            "file_name": item.get("file_name"),
            "source_path": str(source),
            "media_type": item.get("media_type"),
            "duration_seconds": item.get("duration_seconds", 0),
            "category": cat,
            "confidence": info["confidence"],
            "reason": info["reason"],
            "classification_source": info["source"],
            "copied_path": copied_to,
            **({"copy_error": copy_error} if copy_error else {}),
        })

    manifest = {
        "created_at": datetime.now(timezone.utc).isoformat(),
        "mode": mode,
        "raw_media_root": str(raw_media_root.resolve()) if mode == "copy" else None,
        "total_items": len(entries),
        "category_counts": counts,
        "items": entries,
        "note": "Original source files were NOT moved or modified.",
    }
    out_path = project_dir / "02_ANALYSIS" / "media_organization.json"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    manifest["manifest_path"] = str(out_path.resolve())
    return manifest
