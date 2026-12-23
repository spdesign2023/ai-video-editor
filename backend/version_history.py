"""Append-only edit history, before/after EDL diff, and one-click rollback."""

from __future__ import annotations

from datetime import datetime, timezone
import json
from pathlib import Path


def _history_file(project_dir: Path) -> Path:
    return project_dir / "05_PROJECT_FILES" / "edl_history.json"


def load_history(project_dir: Path) -> list[dict]:
    path = _history_file(project_dir)
    if not path.is_file():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, list) else []
    except (OSError, json.JSONDecodeError):
        return []


def compute_edl_diff(before: dict, after: dict) -> dict:
    """Compute a human-readable before/after summary between two EDL snapshots."""
    b_seq = before.get("sequence") or {}
    a_seq = after.get("sequence") or {}
    b_clips = before.get("clips") or []
    a_clips = after.get("clips") or []

    def _dur(clips: list[dict]) -> float:
        return round(sum(max(0.0, float(c.get("end_seconds", 0)) - float(c.get("start_seconds", 0))) for c in clips), 2)

    seq_changes: dict[str, dict] = {}
    for key in sorted(set(b_seq) | set(a_seq)):
        if b_seq.get(key) != a_seq.get(key):
            seq_changes[key] = {"before": b_seq.get(key), "after": a_seq.get(key)}

    return {
        "duration_before": _dur(b_clips),
        "duration_after": _dur(a_clips),
        "clip_count_before": len(b_clips),
        "clip_count_after": len(a_clips),
        "sequence_changes": seq_changes,
    }


def record_snapshot(
    project_dir: Path,
    edl_path: Path,
    label: str,
    diff: dict | None = None,
) -> dict:
    """Append a version entry to the project's EDL history."""
    history = load_history(project_dir)
    version = len(history) + 1
    entry = {
        "version": version,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "label": label,
        "edl_path": str(edl_path.resolve()),
        "diff": diff or {},
    }
    history.append(entry)
    hfile = _history_file(project_dir)
    hfile.parent.mkdir(parents=True, exist_ok=True)
    hfile.write_text(json.dumps(history, ensure_ascii=False, indent=2), encoding="utf-8")
    return entry


def rollback_to_version(project_dir: Path, version: int) -> dict:
    """Restore a previous EDL version as the newest active EDL without deleting history."""
    history = load_history(project_dir)
    target = next((h for h in history if h.get("version") == version), None)
    if not target:
        raise ValueError(f"Version {version} not found in project history.")
    src = Path(target["edl_path"])
    if not src.is_file():
        raise FileNotFoundError(f"Snapshot EDL file missing: {src}")
    data = json.loads(src.read_text(encoding="utf-8"))
    pf = project_dir / "05_PROJECT_FILES"
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    restored_path = pf / f"edit_decision_list_rollback_v{version}_{stamp}.json"
    restored_path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    entry = record_snapshot(project_dir, restored_path, f"Rollback to v{version}")
    return {"status": "rolled_back", "restored_from_version": version, "active_edl_path": str(restored_path.resolve()), "history_entry": entry, "edl": data}
