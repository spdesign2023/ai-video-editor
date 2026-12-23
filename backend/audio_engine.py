"""Audio engine: voice catalog (Hindi/Gujarati/English), music selection, and mix helpers."""

from __future__ import annotations

VOICE_CATALOG: dict[tuple[str, str], str] = {
    ("Hindi", "female"): "hi-IN-SwaraNeural",
    ("Hindi", "male"): "hi-IN-MadhurNeural",
    ("Gujarati", "female"): "gu-IN-DhwaniNeural",
    ("Gujarati", "male"): "gu-IN-NiranjanNeural",
    ("English", "female"): "en-IN-NeerjaNeural",
    ("English", "male"): "en-IN-PrabhatNeural",
}


def resolve_voice(language: str, gender: str) -> str:
    """Return the Edge neural voice name for the requested language and gender."""
    key = (language, gender)
    if key not in VOICE_CATALOG:
        raise ValueError(f"Unsupported voice selection: {language} / {gender}")
    return VOICE_CATALOG[key]


def emotion_to_prosody(emotion: str) -> tuple[str, str]:
    """Map natural-language delivery direction to Edge TTS rate and pitch adjustments."""
    text = (emotion or "").casefold()
    if any(word in text for word in ("energetic", "excited", "bold", "urgent", "hype")):
        return "+7%", "+2Hz"
    if any(word in text for word in ("calm", "gentle", "soothing", "reflective", "emotional")):
        return "-5%", "-2Hz"
    if any(word in text for word in ("warm", "confident", "inspiring", "hopeful", "joyful", "proud")):
        return "+3%", "+1Hz"
    return "+0%", "+0Hz"


def select_background_music(report: dict, target_duration_seconds: float) -> dict | None:
    """Select the best-fitting user-provided music track from an analysis report.

    Never assumes or downloads copyrighted commercial music.
    """
    audio_items = [
        item for item in report.get("items", [])
        if item.get("media_type") == "audio"
        and float(item.get("duration_seconds", 0) or 0) >= min(20.0, target_duration_seconds * 0.45)
        and not any(
            token in str(item.get("file_name", "")).casefold()
            for token in ("sfx", "sound_effect", "voice", "narration", "interview", "vo_", "vo-")
        )
    ]
    if not audio_items:
        return None
    named_music = [
        item for item in audio_items
        if any(
            token in str(item.get("file_name", "")).casefold()
            for token in ("music", "bgm", "track", "song", "instrumental", "theme", "score")
        )
    ]
    candidates = named_music or audio_items
    best = min(
        candidates,
        key=lambda item: abs(float(item.get("duration_seconds", 0) or 0) - target_duration_seconds),
    )
    return {
        "source_path": best.get("source_path"),
        "file_name": best.get("file_name"),
        "duration_seconds": best.get("duration_seconds", 0),
        "reason": "Matched user-provided audio track closest to the target video duration.",
    }


def build_music_mix_filter(timeline_duration: float, music_volume: float, original_volume: float = 0.80) -> str:
    """Build FFmpeg filter_complex string for mixing source audio + music with fades and limiter."""
    fade_out_start = max(0.0, timeline_duration - 2.0)
    # Use normalize=0 so amix doesn't silently halve every track's volume!
    return (
        f"[0:a]volume={original_volume:.3f}[original];"
        f"[1:a]volume={music_volume:.3f},atrim=duration={timeline_duration:.3f},"
        f"afade=t=in:st=0:d=1,afade=t=out:st={fade_out_start:.3f}:d=2[music];"
        f"[original][music]amix=inputs=2:duration=first:dropout_transition=2:normalize=0,alimiter=limit=0.95[a]"
    )


def build_voiceover_mix_filter(timeline_duration: float, bed_volume: float = 0.72, voice_volume: float = 1.25) -> str:
    """Build FFmpeg filter_complex string that keeps music audible beneath voice-over."""
    fade_out_start = max(0.0, timeline_duration - 0.5)
    # Previous code used default amix normalize=1 + bed_volume=0.32, compounding with
    # music_volume=0.22 to make music ~3.5-7% audible! normalize=0 fixes that cleanly.
    return (
        f"[0:a]volume={bed_volume:.3f}[bed];"
        f"[1:a]volume={voice_volume:.3f},apad,atrim=duration={timeline_duration:.3f},"
        f"afade=t=out:st={fade_out_start:.3f}:d=0.5[voice];"
        f"[bed][voice]amix=inputs=2:duration=first:dropout_transition=0:normalize=0,alimiter=limit=0.95[a]"
    )


def build_sfx_mix_filter(timeline_duration: float, sfx_volume: float = 0.55) -> str:
    """Overlay an optional sound-effect track cleanly without attenuating the main mix."""
    return (
        f"[1:a]volume={sfx_volume:.3f},apad,atrim=duration={timeline_duration:.3f}[sfx];"
        f"[0:a][sfx]amix=inputs=2:duration=first:dropout_transition=0:normalize=0,alimiter=limit=0.95[a]"
    )
