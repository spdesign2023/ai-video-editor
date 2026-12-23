"""Validate a local model's proposed video edit plan against scanned source media."""

from datetime import datetime, timezone
import json
import re
from pathlib import Path
from uuid import uuid4

from backend.local_ai import VISION_MODEL, local_model_status
from backend.local_ai import _get_json
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen


def _extract_json_object(text: str) -> dict:
    """Safely parse a JSON object from model output, handling optional markdown fences."""
    cleaned = (text or "").strip()
    if cleaned.startswith("```"):
        cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned, flags=re.IGNORECASE)
        cleaned = re.sub(r"\s*```$", "", cleaned)
    try:
        parsed = json.loads(cleaned)
        if isinstance(parsed, dict):
            return parsed
    except json.JSONDecodeError:
        pass
    start = cleaned.find("{")
    end = cleaned.rfind("}")
    if start != -1 and end > start:
        try:
            parsed = json.loads(cleaned[start : end + 1])
            if isinstance(parsed, dict):
                return parsed
        except json.JSONDecodeError:
            pass
    return {}


def _fallback_clips(items: list[dict], target_duration: int, brief: str = "") -> tuple[list[dict], list[str]]:
    """Build a varied, short-shot sequence from all locally analysed videos."""
    beats = [
        ("CHARUSAT identity", ("charusat", "naac", "logo", "signboard")),
        ("Campus and facilities", ("campus", "building", "balcony", "staircase", "outdoors", "facility")),
        ("Students learning", ("student", "classroom", "laptop", "computer", "tablet", "learning")),
        ("Research and practical learning", ("laboratory", "scientific", "lab coat", "test tube", "equipment", "research")),
        ("Honours and achievements", ("honor", "honour", "plaque", "award", "achievement", "officials", "microphone")),
        ("University community", ("group of people", "officials", "community", "event", "microphone")),
        ("Academic programs", ("college", "pharmacy", "engineering", "education", "program")),
    ]
    brief_words = set(re.findall(r"[a-z0-9]+", brief.casefold()))
    desired = max(6, min(28, round(target_duration / 3.6)))
    shot_length = max(2.4, min(4.2, target_duration / desired))
    candidates: list[dict] = []
    for item in items:
        duration = float(item.get("duration_seconds", 0) or 0)
        ai = item.get("ai_analysis", {})
        description = str(ai.get("description", "")).strip()
        if duration < 1.8 or not description or any(word in description.casefold() for word in ("completely black", "black frame", "blank screen")):
            continue
        evidence = f"{item['file_name']} {description}".casefold()
        beat, terms = max(beats, key=lambda pair: sum(term in evidence for term in pair[1]))
        semantic_score = sum(term in evidence for term in terms)
        brief_score = sum(word in evidence for word in brief_words if len(word) > 3)
        cuts = sorted({float(value) for value in item.get("scene_cut_seconds", []) if 0 < float(value) < duration})
        boundaries = [0.0, *cuts, duration]
        windows = []
        for left, right in zip(boundaries, boundaries[1:]):
            available = right - left
            if available < 1.8:
                continue
            length = min(shot_length, available)
            start = left + max(0.05, (available - length) / 2)
            start = min(start, max(0.0, duration - length))
            windows.append((start, length))
        if not windows:
            length = min(shot_length, duration)
            windows = [(max(0.0, min(duration - length, duration * 0.35 - length / 2)), length)]
        if len(windows) > 3:
            stride = (len(windows) - 1) / 2
            windows = [windows[round(index * stride)] for index in range(3)]
        for start, length in windows:
            candidates.append({
                "source_path": item["source_path"],
                "file_name": item["file_name"],
                "start_seconds": start,
                "end_seconds": start + length,
                "reason": beat,
                "_beat": next(index for index, value in enumerate(beats) if value[0] == beat),
                "_score": semantic_score * 3 + brief_score + float(ai.get("confidence", 0) or 0),
            })

    selected: list[dict] = []
    per_source: dict[str, int] = {}
    used_windows: set[tuple[str, int]] = set()
    # Establish a story arc first, then use the remaining time for varied b-roll.
    for beat_index in range(len(beats)):
        options = sorted((item for item in candidates if item["_beat"] == beat_index), key=lambda item: item["_score"], reverse=True)
        candidate = next((item for item in options if per_source.get(item["source_path"], 0) < 2), None)
        if candidate is not None and len(selected) < desired:
            selected.append(candidate)
            per_source[candidate["source_path"]] = per_source.get(candidate["source_path"], 0) + 1
            used_windows.add((candidate["source_path"], round(candidate["start_seconds"] * 2)))
    for candidate in sorted(candidates, key=lambda item: item["_score"], reverse=True):
        if len(selected) >= desired:
            break
        key = (candidate["source_path"], round(candidate["start_seconds"] * 2))
        if key in used_windows or per_source.get(candidate["source_path"], 0) >= 3:
            continue
        selected.append(candidate)
        used_windows.add(key)
        per_source[candidate["source_path"]] = per_source.get(candidate["source_path"], 0) + 1
    selected.sort(key=lambda item: (item["_beat"], item["_score"] * -1))

    result = []
    remaining = float(target_duration)
    for item in selected:
        if remaining <= 0:
            break
        length = min(item["end_seconds"] - item["start_seconds"], remaining)
        if length < 1.0:
            break
        result.append({
            "source_path": item["source_path"],
            "file_name": item["file_name"],
            "start_seconds": round(item["start_seconds"], 3),
            "end_seconds": round(item["start_seconds"] + length, 3),
            "reason": item["reason"],
        })
        remaining -= length
    return result, ["The local vision model returned too few usable shots, so the editor filled the cut with varied scene-based shots from the analysed footage."]


def _fallback_script(brief: str, voice_language: str) -> tuple[str, str, list[str]]:
    """Build a safe, non-fabricating narration draft when local Ollama returns no script."""
    topic = (brief or "featured campus story").strip()[:120]
    if voice_language == "Hindi":
        concept = f"Local draft edit for: {topic}"
        script = (
            "पेश है एक खास झलक, जो ऊर्जा, उत्साह और पहचान को एक नए अंदाज में सामने लाती है। "
            "हर फ्रेम में है ताजगी, आत्मविश्वास और आगे बढ़ने की प्रेरणा। "
            "यह सिर्फ एक शुरुआत है—आइए, इस शानदार सफर का हिस्सा बनें और हर पल को खास बनाएं।"
        )
        cards = [topic.title()[:40], "ऊर्जा • पहचान • प्रेरणा", "सफर की नई शुरुआत"]
    elif voice_language == "Gujarati":
        concept = f"Local draft edit for: {topic}"
        script = (
            "રજૂ છે એક ખાસ ઝલક, જે ઊર્જા, ઉત્સાહ અને ઓળખને નવા અંદાજમાં રજૂ કરે છે. "
            "દરેક દૃશ્યમાં છે તાજગી, આત્મવિશ્વાસ અને આગળ વધવાની પ્રેરણા. "
            "આ તો માત્ર શરૂઆત છે—આવો, આ સુંદર સફરનો ભાગ બનીએ."
        )
        cards = [topic.title()[:40], "ઊર્જા • ઓળખ • પ્રેરણા", "નવી શરૂઆત"]
    else:
        concept = f"Local draft edit for: {topic}"
        script = (
            f"Introducing {topic}. "
            "Every frame brings fresh energy, confidence, and a bold sense of identity. "
            "This is just the beginning—step forward and be part of the moment."
        )
        cards = [topic.title()[:40], "Energy. Identity. Vision.", "The Journey Begins"]
    return concept, script, cards


def create_plan(report: dict, brief: str, target_duration: int, aspect: str, voice_language: str = "Hindi", voice_gender: str = "female") -> dict:
    status = local_model_status()
    if not status["vision_model_installed"]:
        raise RuntimeError(f"Local vision model {VISION_MODEL} is not installed yet.")
    source_items = [item for item in report.get("items", []) if item.get("media_type") == "video"]
    if not source_items:
        raise RuntimeError("No video clips were found in the analysis report.")
    compact = []
    usable_items = []
    for item in source_items:
        ai = item.get("ai_analysis", {})
        description = str(ai.get("description", "")).strip()
        if not description or any(word in description.casefold() for word in ("completely black", "black frame", "blank screen")):
            continue
        index = len(usable_items)
        usable_items.append(item)
        compact.append({
            "id": index,
            "name": item["file_name"],
            "duration": round(float(item.get("duration_seconds", 0) or 0), 1),
            "description": description[:240],
        })
    if not usable_items:
        raise RuntimeError("No video clips have a usable local AI description.")
    desired_shots = max(6, min(28, round(target_duration / 3.6)))
    prompt = (
        "Return JSON only. Make a complete short advertisement package and practical shot order using only available footage. "
        f"Write the spoken narration in {voice_language} only, for a {voice_gender} neural voice. "
        "Write a polished, natural ad script with a clear hook, benefits supported by the brief, and a call to action. "
        "Do not invent university facts, phone numbers, claims, or audible dialogue. Label this as voice-over, not words spoken on camera. "
        "Keep spoken length close to the target at a natural pace. Add 3 to 6 concise on-screen title cards. "
        "Do not invent footage. Do not select black or irrelevant clips. Total duration must not exceed the target. "
        f"Use about {desired_shots} shots, usually 2 to 5 seconds each, and create a lively professional pace. "
        "Use varied clips and distinct scene ranges; avoid one long shot per file. Each clip must use the supplied id and valid in/out seconds within that clip's duration. "
        "Use this schema exactly: {\"concept\":\"short concept\",\"ad_script\":\"spoken narration\",\"voiceover_emotion\":\"delivery direction\",\"on_screen_text\":[\"short card\"],\"story_beats\":[\"short beat\"],"
        "\"clips\":[{\"id\":0,\"in_seconds\":0,\"out_seconds\":5,\"reason\":\"short reason\"}],\"cautions\":[]}. "
        f"Target: {target_duration} seconds; aspect: {aspect}; brief: {brief.strip()[:1200]}\n"
        f"Clips: {json.dumps(compact, ensure_ascii=False, separators=(',', ':'))}"
    )
    payload = {
        "model": VISION_MODEL,
        "stream": False,
        "messages": [{"role": "user", "content": prompt}],
        "options": {"temperature": 0.1, "num_predict": 2400},
    }
    body: dict = {}
    try:
        request = Request(
            "http://127.0.0.1:11434/api/chat",
            data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urlopen(request, timeout=240) as response:
            body = json.loads(response.read().decode("utf-8"))
    except (HTTPError, URLError, TimeoutError, OSError, json.JSONDecodeError):
        body = {}
    plan = _extract_json_object(body.get("message", {}).get("content", ""))
    validated = []
    total = 0.0
    for item in plan.get("clips", []):
        try:
            index = int(item["id"])
            source = usable_items[index]
            duration = float(source.get("duration_seconds", 0))
            start = max(0.0, float(item.get("in_seconds", 0)))
            end = min(duration, float(item.get("out_seconds", duration)))
        except (ValueError, TypeError, KeyError, IndexError):
            continue
        if end <= start:
            continue
        evidence_words = set(re.findall(r"[a-z0-9]+", str(source.get("ai_analysis", {}).get("description", "")).casefold()))
        reason_words = set(re.findall(r"[a-z0-9]+", str(item.get("reason", "")).casefold()))
        if not evidence_words.intersection(reason_words - {"a", "an", "and", "the", "of", "to", "with", "in", "on", "for"}):
            continue
        remaining = max(0.0, target_duration - total)
        if remaining <= 0:
            break
        end = min(end, start + remaining)
        validated.append({
            "source_path": source["source_path"],
            "file_name": source["file_name"],
            "start_seconds": round(start, 3),
            "end_seconds": round(end, 3),
            "reason": str(item.get("reason", ""))[:400],
        })
        total += end - start
    brief_text = brief.casefold()
    selected_evidence = " ".join(
        f"{clip['file_name']} {next((source.get('ai_analysis', {}).get('description', '') for source in usable_items if source['source_path'] == clip['source_path']), '')}"
        for clip in validated
    ).casefold()
    requested_categories = {
        "campus": (("campus", "facility", "facilities", "building"), ("campus", "facility", "building", "lush green")),
        "students": (("student", "learner"), ("student", "classroom", "laptop", "computer", "tablet")),
        "awards": (("award", "achievement", "honour", "honor", "recognition"), ("award", "achievement", "honour", "honor", "plaque", "officials")),
        "events": (("event", "ceremony", "celebration"), ("event", "ceremony", "celebrat", "group of people", "officials", "microphone")),
    }
    missing_priority = any(
        any(word in brief_text for word in request_terms)
        and not any(word in selected_evidence for word in evidence_terms)
        for request_terms, evidence_terms in requested_categories.values()
    )
    fallback_cautions = []
    used_fallback = len(validated) < max(6, desired_shots // 2) or total < target_duration * 0.62 or missing_priority
    if used_fallback:
        validated, fallback_cautions = _fallback_clips(usable_items, target_duration, brief)
        total = sum(clip["end_seconds"] - clip["start_seconds"] for clip in validated)
    if not validated:
        raise RuntimeError("No locally analysed footage matched the brief well enough for a safe edit plan.")
    audio_items = [
        item for item in report.get("items", [])
        if item.get("media_type") == "audio"
        and float(item.get("duration_seconds", 0) or 0) >= min(24, target_duration * 0.45)
        and not any(token in item.get("file_name", "").casefold() for token in ("sfx", "sound_effect", "voice", "narration", "interview"))
    ]
    named_music = [item for item in audio_items if any(token in item.get("file_name", "").casefold() for token in ("music", "track", "song", "instrumental", "theme"))]
    music_candidates = named_music or audio_items
    music_item = min(music_candidates, key=lambda item: abs(float(item.get("duration_seconds", 0) or 0) - target_duration)) if music_candidates else None
    concept_text = str(plan.get("concept", "")).strip()[:1200]
    script_text = str(plan.get("ad_script", "")).strip()[:12000]
    cards_list = [str(value)[:120] for value in plan.get("on_screen_text", [])[:8]] if isinstance(plan.get("on_screen_text", []), list) else []
    script_fallback_note = None
    if not script_text:
        fb_concept, fb_script, fb_cards = _fallback_script(brief, voice_language)
        concept_text = concept_text or fb_concept
        script_text = fb_script
        cards_list = cards_list or fb_cards
        script_fallback_note = "Local Ollama did not return a narration script (repeat-limit/error), so a grounded fallback voice-over draft was generated. Review or edit the script if desired."

    cautions = list(fallback_cautions or ([str(value)[:400] for value in plan.get("cautions", [])[:20]] if isinstance(plan.get("cautions", []), list) else []))
    if script_fallback_note:
        cautions.append(script_fallback_note)

    result = {
        "created_at": datetime.now(timezone.utc).isoformat(),
        "model": VISION_MODEL,
        "creative_brief": brief,
        "target_duration_seconds": target_duration,
        "planned_duration_seconds": round(total, 3),
        "aspect": aspect,
        "voice_language": voice_language,
        "voice_gender": voice_gender,
        "concept": concept_text,
        "ad_script": script_text,
        "voiceover_emotion": str(plan.get("voiceover_emotion", "warm, confident, inspiring") or "warm, confident, inspiring")[:300],
        "on_screen_text": cards_list,
        "story_beats": ([clip["reason"] for clip in validated] if used_fallback else [str(value)[:400] for value in plan.get("story_beats", [])[:20]]),
        "clips": validated,
        "music_path": music_item.get("source_path") if music_item else None,
        "music_selection_reason": "Automatically selected an available user-provided audio track whose length best fits the requested video." if music_item else "No long background music track was detected; source clip audio will be used.",
        "cautions": cautions,
        "note": "Review this AI-generated plan before export. The model may misinterpret frames; no speech transcript or user instruction was verified by the model.",
    }
    return result


def save_plan(project: Path, plan: dict) -> Path:
    destination = project / "03_SELECTS"
    destination.mkdir(parents=True, exist_ok=True)
    stamp = f"{datetime.now().strftime('%Y%m%d_%H%M%S')}_{uuid4().hex[:6]}"
    output = destination / f"edit_plan_{stamp}.json"
    if plan.get("ad_script"):
        script_path = destination / f"ad_script_{stamp}.txt"
        script_path.write_text(
            f"{plan.get('concept', '')}\n\nVOICEOVER ({plan.get('voiceover_emotion', '')})\n{plan['ad_script']}\n\nON-SCREEN TEXT\n"
            + "\n".join(f"- {text}" for text in plan.get("on_screen_text", [])),
            encoding="utf-8",
        )
        plan["ad_script_path"] = str(script_path.resolve())
    output.write_text(json.dumps(plan, ensure_ascii=False, indent=2), encoding="utf-8")
    return output
