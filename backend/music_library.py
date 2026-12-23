"""Local Envato / royalty-free music & SFX library scanner + procedural FFmpeg music generator.

Note: Envato Elements does not provide a public API for automated downloads; users should
download licensed tracks into a local folder on disk (e.g. D:\\Envato_Library) and point this
module at that folder. Zero copyrighted audio is ever fetched from the internet.
"""

from __future__ import annotations

from datetime import datetime, timezone
import json
from pathlib import Path
import subprocess
from uuid import uuid4


AUDIO_EXTS = {".wav", ".mp3", ".m4a", ".aac", ".flac", ".ogg"}

_MOOD_KEYWORDS: dict[str, tuple[str, ...]] = {
    "cinematic": ("cinematic", "epic", "trailer", "orchestral", "hero", "film", "dramatic", "build"),
    "emotional": ("emotional", "piano", "strings", "heart", "inspiring", "inspirational", "warm", "sad", "touching"),
    "energetic": ("energetic", "upbeat", "electronic", "edm", "sport", "action", "fast", "hype", "beat", "trap", "rock"),
    "corporate": ("corporate", "business", "presentation", "modern", "tech", "clean", "uplifting", "positive"),
    "luxury": ("luxury", "elegant", "minimal", "fashion", "ambient", "chill", "lounge"),
    "documentary": ("documentary", "acoustic", "story", "folk", "soft", "gentle", "nature"),
}

_SFX_KEYWORDS = ("sfx", "whoosh", "riser", "impact", "hit", "boom", "transition", "swoosh", "click", "pop", "braam")


def _probe_duration(path: Path) -> float:
    try:
        proc = subprocess.run(
            ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "json", str(path)],
            capture_output=True, text=True, timeout=20, errors="replace",
        )
        if proc.returncode != 0:
            return 0.0
        return float((json.loads(proc.stdout or "{}").get("format") or {}).get("duration", 0) or 0)
    except Exception:
        return 0.0


def scan_library_folder(library_folder: Path, limit: int = 500) -> dict:
    """Scan a local Envato / royalty-free audio folder into music & SFX lists."""
    root = library_folder.expanduser().resolve()
    if not root.is_dir():
        raise FileNotFoundError(f"Library folder not found: {root}")

    music: list[dict] = []
    sfx: list[dict] = []
    count = 0
    for path in sorted(root.rglob("*"), key=lambda p: str(p).casefold()):
        if not path.is_file() or path.suffix.lower() not in AUDIO_EXTS:
            continue
        count += 1
        if count > limit:
            break
        rel = str(path.relative_to(root))
        lower = f"{path.name} {rel}".casefold()
        duration = round(_probe_duration(path), 2)
        entry = {
            "file_name": path.name,
            "relative_path": rel,
            "source_path": str(path),
            "duration_seconds": duration,
            "tags": [
                mood for mood, words in _MOOD_KEYWORDS.items()
                if any(w in lower for w in words)
            ],
        }
        if any(k in lower for k in _SFX_KEYWORDS) or (0 < duration <= 8.5):
            sfx.append(entry)
        else:
            music.append(entry)

    return {
        "scanned_at": datetime.now(timezone.utc).isoformat(),
        "library_folder": str(root),
        "total_audio_files": len(music) + len(sfx),
        "music_count": len(music),
        "sfx_count": len(sfx),
        "music": music,
        "sfx": sfx,
    }


def auto_select_from_library(
    library_index: dict,
    mood: str = "cinematic",
    target_duration_seconds: float = 60.0,
) -> dict:
    """Pick the best-matching music track and optional SFX from a scanned local library."""
    mood_key = (mood or "cinematic").casefold()
    music_list = library_index.get("music") or []
    sfx_list = library_index.get("sfx") or []

    def score_music(item: dict) -> float:
        score = 0.0
        if mood_key in (item.get("tags") or []):
            score += 6.0
        dur = float(item.get("duration_seconds", 0) or 0)
        if dur >= target_duration_seconds:
            score += 3.0 - min(2.0, (dur - target_duration_seconds) / 120.0)
        elif dur >= target_duration_seconds * 0.5:
            score += 1.0
        return score

    best_music = max(music_list, key=score_music) if music_list else None
    best_sfx = next(
        (s for s in sfx_list if any(k in s["file_name"].casefold() for k in ("whoosh", "riser", "impact", "swoosh"))),
        sfx_list[0] if sfx_list else None,
    )
    return {
        "mood": mood_key,
        "selected_music": best_music,
        "selected_sfx": best_sfx,
        "reason": (
            f"Matched mood '{mood_key}' and duration (~{target_duration_seconds:.0f}s) from local library."
            if best_music else "No suitable music track found in the scanned library folder."
        ),
    }


def generate_local_music_bed(
    output_dir: Path,
    duration_seconds: float = 30.0,
    mood: str = "cinematic",
) -> dict:
    """Generate a clean, royalty-free stereo ambient music bed locally via FFmpeg synthesis."""
    output_dir.mkdir(parents=True, exist_ok=True)
    dur = max(5.0, min(300.0, float(duration_seconds)))
    mood_key = (mood or "cinematic").casefold()

    # Musical chord frequencies per mood (warm, non-harsh harmonic pads)
    chords = {
        "cinematic": (110.0, 164.81, 220.0, 261.63),   # A minor epic pad
        "emotional": (130.81, 164.81, 196.0, 246.94),  # Cmaj7 warm pad
        "energetic": (146.83, 220.0, 293.66, 369.99),  # D bright pulse
        "corporate": (174.61, 220.0, 261.63, 329.63),  # Fmaj7 clean bed
        "luxury": (123.47, 185.0, 246.94, 293.66),     # B minor minimal
        "documentary": (130.81, 196.0, 261.63, 329.63),# C5 soft ambient
    }
    f1, f2, f3, f4 = chords.get(mood_key, chords["cinematic"])
    fade_out = max(0.5, dur - 2.5)
    stamp = f"{datetime.now().strftime('%Y%m%d_%H%M%S')}_{uuid4().hex[:6]}"
    out_path = output_dir / f"ai_music_{mood_key}_{stamp}.wav"

    # Layered harmonic pad with gentle lowpass + subtle vibrato/tremolo + fades
    expr = (
        f"(0.28*sin(2*PI*{f1}*t)+0.22*sin(2*PI*{f2}*t)"
        f"+0.18*sin(2*PI*{f3}*t)+0.12*sin(2*PI*{f4}*t))"
        f"*(0.82+0.18*sin(2*PI*0.35*t))"
    )
    if mood_key == "energetic":
        expr += f"*(0.75+0.25*sin(2*PI*2.0*t))"

    cmd = [
        "ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
        "-f", "lavfi",
        "-i", f"aevalsrc={expr}:s=48000:c=stereo:d={dur:.2f}",
        "-af", f"lowpass=f=1400,afade=t=in:st=0:d=1.5,afade=t=out:st={fade_out:.2f}:d=2.5,volume=0.55",
        str(out_path),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=90, errors="replace")
    if proc.returncode != 0 or not out_path.is_file():
        raise RuntimeError(f"Local music synthesis failed: {(proc.stderr or '')[-400:]}")

    return {
        "status": "generated",
        "source_path": str(out_path.resolve()),
        "file_name": out_path.name,
        "mood": mood_key,
        "duration_seconds": round(dur, 2),
        "license_note": "Procedurally synthesized locally via FFmpeg — 100% royalty-free.",
    }
