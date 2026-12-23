"""Optional local vision analysis through Ollama; no cloud calls are made."""

import base64
import json
import os
import re
from pathlib import Path
from urllib.error import URLError, HTTPError
from urllib.request import Request, urlopen


OLLAMA_URL = os.environ.get("CHARUSAT_OLLAMA_URL", "http://127.0.0.1:11434").rstrip("/")
VISION_MODEL = os.environ.get("CHARUSAT_VISION_MODEL", "qwen2.5vl:3b")


def _get_json(url: str, timeout: int = 5) -> dict:
    with urlopen(url, timeout=timeout) as response:
        return json.loads(response.read().decode("utf-8"))


def local_model_status() -> dict:
    try:
        data = _get_json(f"{OLLAMA_URL}/api/tags")
        models = [model.get("name", "") for model in data.get("models", [])]
        installed = any(name == VISION_MODEL or name.startswith(VISION_MODEL + ":") for name in models)
        return {"ollama_available": True, "vision_model": VISION_MODEL, "vision_model_installed": installed, "models": models}
    except (URLError, HTTPError, TimeoutError, ValueError, OSError):
        return {"ollama_available": False, "vision_model": VISION_MODEL, "vision_model_installed": False, "models": []}


def describe_frame(image_path: Path, creative_brief: str = "") -> dict:
    """Ask the local VLM for visible evidence and cautious tags."""
    return describe_frames([image_path], creative_brief)


def describe_frames(image_paths: list[Path], creative_brief: str = "") -> dict:
    """Describe a few ordered samples from one clip without inventing unseen content."""
    images = [base64.b64encode(path.read_bytes()).decode("ascii") for path in image_paths]
    prompt = (
        "These are ordered sample frames from one video, spaced across its duration. Describe only what is visible in these samples. "
        "Summarize the visual subject and scene changes without claiming continuous action between samples. "
        "Return JSON with keys description (short), people_present (boolean), "
        "visible_objects (array of short strings), actions (array), environment (short), "
        "shot_scale (close/medium/wide/unknown), camera_motion (unknown unless a single frame supports it), "
        "review_flags (array), and confidence (number from 0 to 1, self-estimated and uncalibrated). "
        "Do not infer identity, exact location, or unseen events. Keep uncertain details unknown."
    )
    if creative_brief.strip():
        prompt += " Creative direction for context (do not let it change what is visibly present): " + creative_brief.strip()[:1200]
    payload = {
        "model": VISION_MODEL,
        "stream": False,
        "messages": [{"role": "user", "content": prompt, "images": images}],
        "options": {"temperature": 0.1},
    }
    request = Request(f"{OLLAMA_URL}/api/chat", data=json.dumps(payload).encode("utf-8"), headers={"Content-Type": "application/json"}, method="POST")
    try:
        with urlopen(request, timeout=180) as response:
            body = json.loads(response.read().decode("utf-8"))
        text = (body.get("message", {}).get("content", "") or "").strip()
        if text.startswith("```"):
            text = re.sub(r"^```(?:json)?\s*", "", text, flags=re.IGNORECASE)
            text = re.sub(r"\s*```$", "", text)
        try:
            result = json.loads(text)
        except json.JSONDecodeError:
            start, end = text.find("{"), text.rfind("}")
            if start != -1 and end > start:
                result = json.loads(text[start : end + 1])
            else:
                raise
        if not isinstance(result, dict):
            raise ValueError("Model response is not a JSON object.")
        result["model"] = VISION_MODEL
        result["confidence_note"] = "Model-estimated confidence; not calibrated. Review uncertain labels."
        return result
    except (URLError, HTTPError, TimeoutError, ValueError, OSError, json.JSONDecodeError) as exc:
        return {"error": str(exc), "model": VISION_MODEL}
