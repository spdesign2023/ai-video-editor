"""Persistent disk-backed job store so analysis jobs survive server restarts."""

from __future__ import annotations

from datetime import datetime, timezone
import json
from pathlib import Path
from threading import Lock


_LOCK = Lock()


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


class JobStore:
    """Thread-safe JSON file store for background job states."""

    def __init__(self, jobs_dir: Path) -> None:
        self.jobs_dir = jobs_dir
        self.jobs_dir.mkdir(parents=True, exist_ok=True)

    def _job_path(self, job_id: str) -> Path:
        safe = "".join(ch for ch in job_id if ch.isalnum() or ch in "-_")
        if not safe:
            raise ValueError("Invalid job_id")
        return self.jobs_dir / f"{safe}.json"

    def save(self, job_id: str, data: dict) -> dict:
        payload = dict(data)
        payload["job_id"] = job_id
        payload.setdefault("created_at", _now_iso())
        payload["updated_at"] = _now_iso()
        target = self._job_path(job_id)
        tmp = target.with_suffix(".json.tmp")
        with _LOCK:
            tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
            tmp.replace(target)
        return payload

    def get(self, job_id: str) -> dict | None:
        try:
            target = self._job_path(job_id)
        except ValueError:
            return None
        if not target.is_file():
            return None
        with _LOCK:
            try:
                return json.loads(target.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                return None

    def update(self, job_id: str, patch: dict) -> dict | None:
        with _LOCK:
            try:
                target = self._job_path(job_id)
            except ValueError:
                return None
            current: dict = {}
            if target.is_file():
                try:
                    current = json.loads(target.read_text(encoding="utf-8"))
                except (OSError, json.JSONDecodeError):
                    current = {}
            current.update(patch)
            current["job_id"] = job_id
            current.setdefault("created_at", _now_iso())
            current["updated_at"] = _now_iso()
            tmp = target.with_suffix(".json.tmp")
            tmp.write_text(json.dumps(current, ensure_ascii=False, indent=2), encoding="utf-8")
            tmp.replace(target)
            return current

    def list_jobs(self, limit: int = 50, project_name: str | None = None) -> list[dict]:
        jobs: list[dict] = []
        with _LOCK:
            files = sorted(
                self.jobs_dir.glob("*.json"),
                key=lambda p: p.stat().st_mtime,
                reverse=True,
            )
            for path in files:
                try:
                    data = json.loads(path.read_text(encoding="utf-8"))
                except (OSError, json.JSONDecodeError):
                    continue
                if project_name and data.get("project_name") != project_name:
                    continue
                jobs.append(data)
                if len(jobs) >= limit:
                    break
        return jobs
