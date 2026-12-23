"""Zero-dependency local MCP (Model Context Protocol) stdio server for CHARUSAT AI EDITOR.

Allows MCP-compatible AI agents (Claude Desktop, Antigravity, Codex, etc.) to inspect projects,
run brief analysis, apply brand presets, run QC, and trigger autonomous edits locally.

Run with:
    .venv\\Scripts\\python.exe -m backend.mcp_server
"""

from __future__ import annotations

import json
from pathlib import Path
import sys

from backend.brand_presets import list_presets
from backend.creative_brief import parse_creative_brief
from backend.local_ai import local_model_status
from backend.quality_control import run_export_qc
from backend.silence_and_captions import detect_silences, whisper_cpp_status
from backend.storyboard import build_autonomous_storyboard

ROOT = Path(__file__).resolve().parents[1]
PROJECTS = ROOT / "workspace" / "projects"
PRESETS_DIR = ROOT / "workspace" / "presets"

TOOLS = [
    {
        "name": "list_projects",
        "description": "List all CHARUSAT AI EDITOR projects in the local workspace.",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "system_status",
        "description": "Check local Ollama vision model and whisper.cpp availability.",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "list_brand_presets",
        "description": "List reusable CHARUSAT brand editing presets (Admission Ad, Reel, Event Recap, Brand Film).",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "analyze_creative_brief",
        "description": "Parse a natural-language video brief into mood, rhythm, duration, aspect, and music direction.",
        "inputSchema": {
            "type": "object",
            "properties": {"brief": {"type": "string"}},
            "required": ["brief"],
        },
    },
    {
        "name": "generate_storyboard",
        "description": "Generate an autonomous scene-by-scene storyboard from a creative brief.",
        "inputSchema": {
            "type": "object",
            "properties": {"brief": {"type": "string"}},
            "required": ["brief"],
        },
    },
    {
        "name": "run_project_qc",
        "description": "Run automated FFmpeg/FFprobe QC on the latest MP4 export of a project.",
        "inputSchema": {
            "type": "object",
            "properties": {"project_name": {"type": "string"}},
            "required": ["project_name"],
        },
    },
    {
        "name": "detect_media_silences",
        "description": "Detect dead-air/silent spans in a local video or audio file.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "media_path": {"type": "string"},
                "noise_db": {"type": "number"},
                "min_silence_seconds": {"type": "number"},
            },
            "required": ["media_path"],
        },
    },
]


def _handle_tool(name: str, args: dict) -> dict:
    if name == "list_projects":
        if not PROJECTS.is_dir():
            return {"projects": []}
        return {"projects": sorted(p.name for p in PROJECTS.iterdir() if p.is_dir())}
    if name == "system_status":
        return {"local_ai": local_model_status(), "whisper_cpp": whisper_cpp_status()}
    if name == "list_brand_presets":
        return {"presets": list_presets(PRESETS_DIR)}
    if name == "analyze_creative_brief":
        return parse_creative_brief(str(args.get("brief", "")))
    if name == "generate_storyboard":
        info = parse_creative_brief(str(args.get("brief", "")))
        return build_autonomous_storyboard(info)
    if name == "run_project_qc":
        proj = PROJECTS / str(args.get("project_name", ""))
        exports = sorted((proj / "06_EXPORTS").glob("*.mp4"), key=lambda p: p.stat().st_mtime, reverse=True)
        if not exports:
            return {"error": f"No MP4 export found for project '{args.get('project_name')}'."}
        return run_export_qc(exports[0])
    if name == "detect_media_silences":
        return detect_silences(
            Path(args["media_path"]),
            noise_db=float(args.get("noise_db", -35.0)),
            min_silence_seconds=float(args.get("min_silence_seconds", 0.6)),
        )
    raise ValueError(f"Unknown tool: {name}")


def handle_jsonrpc(message: dict) -> dict | None:
    method = message.get("method")
    msg_id = message.get("id")
    params = message.get("params") or {}

    if method == "initialize":
        return {
            "jsonrpc": "2.0",
            "id": msg_id,
            "result": {
                "protocolVersion": "2024-11-05",
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "charusat-ai-editor-mcp", "version": "0.3.0"},
            },
        }
    if method == "notifications/initialized":
        return None
    if method == "tools/list":
        return {"jsonrpc": "2.0", "id": msg_id, "result": {"tools": TOOLS}}
    if method == "tools/call":
        try:
            payload = _handle_tool(str(params.get("name", "")), params.get("arguments") or {})
            return {
                "jsonrpc": "2.0",
                "id": msg_id,
                "result": {"content": [{"type": "text", "text": json.dumps(payload, ensure_ascii=False, indent=2)}]},
            }
        except Exception as exc:
            return {
                "jsonrpc": "2.0",
                "id": msg_id,
                "result": {"isError": True, "content": [{"type": "text", "text": str(exc)}]},
            }
    if msg_id is not None:
        return {"jsonrpc": "2.0", "id": msg_id, "error": {"code": -32601, "message": f"Method not found: {method}"}}
    return None


def main() -> None:
    for raw in sys.stdin:
        line = raw.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except json.JSONDecodeError:
            continue
        resp = handle_jsonrpc(msg)
        if resp is not None:
            sys.stdout.write(json.dumps(resp, ensure_ascii=False) + "\n")
            sys.stdout.flush()


if __name__ == "__main__":
    main()
