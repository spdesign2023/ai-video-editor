"""Structured natural-language creative brief parser (local-first)."""

from __future__ import annotations

import re


_MOOD_MAP = {
    "cinematic": ("cinematic", "dramatic", "epic", "grand", "film"),
    "emotional": ("emotional", "touching", "heartfelt", "inspiring", "inspirational", "warm", "pride", "proud"),
    "energetic": ("energetic", "fast", "dynamic", "hype", "exciting", "action", "sports", "vibrant", "youth"),
    "corporate": ("corporate", "professional", "clean", "modern", "formal", "trust", "academic"),
    "luxury": ("luxury", "premium", "elegant", "minimal", "sleek"),
    "documentary": ("documentary", "story", "authentic", "real", "journey", "behind the scenes"),
}

_PURPOSE_MAP = {
    "admission_ad": ("admission", "enroll", "apply", "join", "student"),
    "promotional_film": ("promo", "promotional", "university", "campus", "brand film", "showcase"),
    "event_recap": ("event", "recap", "highlight", "festival", "ceremony", "celebration", "sports"),
    "trailer": ("trailer", "teaser", "coming soon", "reveal", "launch"),
    "social_reel": ("reel", "short", "tiktok", "instagram", "vertical", "viral"),
    "advertisement": ("ad", "advertisement", "commercial", "campaign"),
    "documentary": ("documentary", "interview", "story"),
}

_AUDIENCE_MAP = {
    "prospective_students_and_parents": ("admission", "parent", "student", "university", "college", "campus"),
    "general_public": ("event", "festival", "launch", "public", "community"),
    "brand_customers": ("product", "brand", "customer", "luxury", "commercial"),
    "internal_team": ("corporate", "team", "annual", "internal", "employee"),
}

_PRIORITY_CATEGORIES = {
    "Establishing_Shots": ("campus", "university", "building", "exterior", "establishing", "aerial", "wide"),
    "Drone_Footage": ("drone", "aerial", "sky", "bird", "campus"),
    "Interviews": ("interview", "speech", "talk", "documentary", "testimonial", "quote", "faculty"),
    "Close_Ups": ("close", "detail", "macro", "product", "mascot", "logo", "face", "emotion"),
    "Slow_Motion": ("cinematic", "trailer", "slow", "epic", "sports", "action", "emotional"),
    "Main_Footage": ("student", "event", "activity", "main", "crowd", "people"),
    "B_Roll": ("b-roll", "broll", "highlight", "montage", "recap", "dynamic"),
    "Logos_And_Branding": ("logo", "brand", "admission", "ad", "outro", "cta"),
}


def _extract_duration(text: str, default: int | None) -> int:
    if default is not None:
        return default
    sec = re.search(r"\b(\d{1,4})[\s-]*(?:sec|secs|second|seconds|s)\b", text)
    if sec:
        return max(5, min(600, int(sec.group(1))))
    minute = re.search(r"\b(\d{1,2}(?:\.\d+)?)[\s-]*(?:min|mins|minute|minutes|m)\b", text)
    if minute:
        return max(5, min(600, round(float(minute.group(1)) * 60)))
    return 60


def _extract_aspect(text: str, default: str | None) -> tuple[str, str]:
    if any(tok in text for tok in ("reel", "short", "tiktok", "vertical", "9:16", "story")):
        return default or "portrait", "instagram_reels_or_shorts"
    if any(tok in text for tok in ("square", "1:1")):
        return default or "square", "social_square"
    if any(tok in text for tok in ("4:5", "instagram feed")):
        return default or "feed_4_5", "instagram_feed"
    return default or "landscape", "youtube_or_landscape"


def parse_creative_brief(
    brief: str,
    target_duration_seconds: int | None = None,
    aspect: str | None = None,
) -> dict:
    """Convert a natural-language creative brief into a structured editing direction."""
    cleaned = brief.strip()
    text = cleaned.casefold()

    detected_mood = "cinematic"
    best_mood_score = 0
    for mood, terms in _MOOD_MAP.items():
        score = sum(1 for term in terms if term in text)
        if score > best_mood_score:
            best_mood_score = score
            detected_mood = mood

    detected_purpose = "promotional_film"
    best_purpose_score = 0
    for purpose, terms in _PURPOSE_MAP.items():
        score = sum(1 for term in terms if term in text)
        if score > best_purpose_score:
            best_purpose_score = score
            detected_purpose = purpose

    audience = "general_public"
    best_aud_score = 0
    for key, terms in _AUDIENCE_MAP.items():
        score = sum(1 for term in terms if term in text)
        if score > best_aud_score:
            best_aud_score = score
            audience = key

    duration = _extract_duration(text, target_duration_seconds)
    resolved_aspect, platform = _extract_aspect(text, aspect)

    rhythm = (
        "fast" if detected_mood in {"energetic"} or duration <= 25 or detected_purpose == "social_reel"
        else "slow" if detected_mood in {"emotional", "documentary", "luxury"}
        else "dynamic" if detected_purpose == "trailer"
        else "balanced"
    )
    avg_shot_seconds = {"fast": 2.1, "dynamic": 2.6, "balanced": 3.5, "slow": 4.8}[rhythm]
    music_direction = {
        "cinematic": "cinematic orchestral build with subtle impacts",
        "emotional": "warm piano/strings emotional build",
        "energetic": "upbeat electronic/percussive rhythmic track",
        "corporate": "clean modern uplifting corporate instrumental",
        "luxury": "minimal atmospheric ambient luxury score",
        "documentary": "authentic understated acoustic/ambient bed",
    }[detected_mood]

    stopwords = {
        "the", "and", "for", "with", "from", "this", "that", "into", "your", "our",
        "create", "make", "video", "edit", "using", "about", "need", "want", "please",
        "sec", "secs", "second", "seconds", "min", "mins", "minute", "minutes",
    }
    keywords = []
    seen = set()
    for word in re.findall(r"[a-z0-9]{3,}", text):
        if word not in stopwords and word not in seen and not word.isdigit():
            seen.add(word)
            keywords.append(word)

    priorities = []
    for cat, terms in _PRIORITY_CATEGORIES.items():
        if any(term in text for term in terms):
            priorities.append(cat)
    if not priorities:
        priorities = ["Establishing_Shots", "Main_Footage", "Close_Ups", "B_Roll"]

    return {
        "raw_brief": cleaned,
        "purpose": detected_purpose,
        "target_audience": audience,
        "mood": detected_mood,
        "editing_rhythm": rhythm,
        "avg_shot_seconds": avg_shot_seconds,
        "visual_style": f"{detected_mood} {detected_purpose.replace('_', ' ')}",
        "music_direction": music_direction,
        "platform": platform,
        "aspect": resolved_aspect,
        "target_duration_seconds": duration,
        "keywords": keywords[:20],
        "priority_categories": priorities,
        "analysis_method": "local_rule_parser",
    }
