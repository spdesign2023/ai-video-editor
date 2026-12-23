"""Generate a conservative Final Cut Pro 7 XML interchange sequence for Premiere Pro."""

from pathlib import Path
import xml.etree.ElementTree as ET


def _add(parent: ET.Element, tag: str, value: str | int | None = None) -> ET.Element:
    node = ET.SubElement(parent, tag)
    if value is not None:
        node.text = str(value)
    return node


def _rate(parent: ET.Element, fps: float) -> None:
    if abs(fps - 23.976) < 0.03:
        timebase, ntsc = 24, "TRUE"
    elif abs(fps - 29.97) < 0.03:
        timebase, ntsc = 30, "TRUE"
    elif abs(fps - 59.94) < 0.03:
        timebase, ntsc = 60, "TRUE"
    else:
        timebase, ntsc = max(1, round(fps)), "FALSE"
    node = ET.SubElement(parent, "rate")
    _add(node, "timebase", timebase)
    _add(node, "ntsc", ntsc)


def _premiere_pathurl(path: Path) -> str:
    """Return an FCP7 XML-compatible file://localhost/ URI for Windows Premiere Pro."""
    uri = path.resolve().as_uri()
    if uri.startswith("file:///"):
        return "file://localhost/" + uri[len("file:///"):]
    return uri


def write_premiere_xml(
    output: Path,
    sequence_name: str,
    clips: list[dict],
    width: int,
    height: int,
    sequence_fps: int = 30,
    music_item: dict | None = None,
    voiceover_item: dict | None = None,
    markers: list[dict] | None = None,
) -> Path:
    """Write an FCP7 XML sequence referencing originals with requested in/out points."""
    root = ET.Element("xmeml", {"version": "5"})
    sequence = ET.SubElement(root, "sequence", {"id": "sequence-1"})
    _add(sequence, "name", sequence_name)
    total_frames = sum(round((item["end_seconds"] - item["start_seconds"]) * sequence_fps) for item in clips)
    _add(sequence, "duration", total_frames)
    _rate(sequence, sequence_fps)
    timecode = ET.SubElement(sequence, "timecode")
    _rate(timecode, sequence_fps)
    _add(timecode, "string", "00:00:00:00")
    _add(timecode, "frame", 0)
    _add(timecode, "displayformat", "NDF")

    media = ET.SubElement(sequence, "media")
    video = ET.SubElement(media, "video")
    fmt = ET.SubElement(video, "format")
    characteristics = ET.SubElement(fmt, "samplecharacteristics")
    _rate(characteristics, sequence_fps)
    _add(characteristics, "width", width)
    _add(characteristics, "height", height)
    _add(characteristics, "anamorphic", "FALSE")
    _add(characteristics, "pixelaspectratio", "square")
    _add(characteristics, "fielddominance", "none")
    video_track = ET.SubElement(video, "track")

    audio = ET.SubElement(media, "audio")
    _add(audio, "numOutputChannels", 2)
    any_clip_audio = any(item.get("has_audio") for item in clips)
    audio_track = None
    if any_clip_audio:
        audio_track = ET.SubElement(audio, "track")
        _add(audio_track, "enabled", "TRUE")
        _add(audio_track, "locked", "FALSE")
    voiceover_track = None
    if voiceover_item:
        voiceover_track = ET.SubElement(audio, "track")
        _add(voiceover_track, "enabled", "TRUE")
        _add(voiceover_track, "locked", "FALSE")
    music_track = None
    if music_item:
        music_track = ET.SubElement(audio, "track")
        _add(music_track, "enabled", "TRUE")
        _add(music_track, "locked", "FALSE")

    timeline_frame = 0
    for index, item in enumerate(clips, start=1):
        source = Path(item["path"]).resolve()
        probe = item.get("probe", {})
        stream = next((s for s in probe.get("streams", []) if s.get("codec_type") == "video"), {})
        source_rate = item.get("source_fps") or sequence_fps
        source_duration = item.get("source_duration") or item["end_seconds"]
        in_frame = round(item["start_seconds"] * source_rate)
        out_frame = round(item["end_seconds"] * source_rate)
        clip_frames = round((item["end_seconds"] - item["start_seconds"]) * sequence_fps)
        timeline_end = timeline_frame + clip_frames
        file_id = f"file-{index}"

        def make_clip(track: ET.Element, media_type: str) -> None:
            clip = ET.SubElement(track, "clipitem", {"id": f"clipitem-{index}-{media_type}"})
            _add(clip, "name", source.name)
            _add(clip, "duration", round(source_duration * source_rate))
            _rate(clip, source_rate)
            _add(clip, "start", timeline_frame)
            _add(clip, "end", timeline_end)
            _add(clip, "in", in_frame)
            _add(clip, "out", out_frame)
            _add(clip, "enabled", "TRUE")
            file_node = ET.SubElement(clip, "file", {"id": file_id})
            _add(file_node, "name", source.name)
            _add(file_node, "pathurl", _premiere_pathurl(source))
            _rate(file_node, source_rate)
            _add(file_node, "duration", round(source_duration * source_rate))
            file_media = ET.SubElement(file_node, "media")
            file_video = ET.SubElement(file_media, "video")
            sample = ET.SubElement(file_video, "samplecharacteristics")
            _rate(sample, source_rate)
            _add(sample, "width", int(stream.get("width", 0) or width))
            _add(sample, "height", int(stream.get("height", 0) or height))
            file_audio = ET.SubElement(file_media, "audio")
            audio_sample = ET.SubElement(file_audio, "samplecharacteristics")
            _add(audio_sample, "depth", 16)
            _add(audio_sample, "samplerate", 48000)
            _add(file_audio, "channelcount", int(next((s.get("channels", 2) for s in probe.get("streams", []) if s.get("codec_type") == "audio"), 2) or 2))
            source_track = ET.SubElement(clip, "sourcetrack")
            _add(source_track, "mediatype", media_type)
            _add(source_track, "trackindex", 1)
            if media_type == "video":
                src_w = int(stream.get("width", 0) or width)
                src_h = int(stream.get("height", 0) or height)
                if src_w > 0 and src_h > 0 and (src_w != width or src_h != height):
                    scale_pct = round(max(width / src_w, height / src_h) * 100.0, 2)
                    flt = ET.SubElement(clip, "filter")
                    eff = ET.SubElement(flt, "effect")
                    _add(eff, "name", "Basic Motion")
                    _add(eff, "effectid", "basic")
                    _add(eff, "effectcategory", "motion")
                    _add(eff, "effecttype", "motion")
                    _add(eff, "mediatype", "video")
                    param = ET.SubElement(eff, "parameter")
                    _add(param, "parameterid", "scale")
                    _add(param, "name", "Scale")
                    _add(param, "value", scale_pct)

        make_clip(video_track, "video")
        if item.get("has_audio") and audio_track is not None:
            make_clip(audio_track, "audio")
        timeline_frame = timeline_end

    def add_audio_clip(track: ET.Element, item: dict, clip_id: str, source_track_index: int = 1) -> ET.Element:
        audio_path = Path(item["path"]).resolve()
        audio_probe = item.get("probe", {})
        audio_stream = next((s for s in audio_probe.get("streams", []) if s.get("codec_type") == "audio"), {})
        clip_duration = min(float(item.get("duration", 0) or 0), timeline_frame / sequence_fps)
        source_duration = float(audio_probe.get("format", {}).get("duration", clip_duration) or clip_duration)
        clip = ET.SubElement(track, "clipitem", {"id": clip_id})
        _add(clip, "name", audio_path.name)
        _add(clip, "duration", round(clip_duration * sequence_fps))
        _rate(clip, sequence_fps)
        _add(clip, "start", 0)
        _add(clip, "end", round(clip_duration * sequence_fps))
        _add(clip, "in", 0)
        _add(clip, "out", round(clip_duration * sequence_fps))
        _add(clip, "enabled", "TRUE")
        file_node = ET.SubElement(clip, "file", {"id": f"file-{clip_id}"})
        _add(file_node, "name", audio_path.name)
        _add(file_node, "pathurl", _premiere_pathurl(audio_path))
        _rate(file_node, sequence_fps)
        _add(file_node, "duration", round(source_duration * sequence_fps))
        file_media = ET.SubElement(file_node, "media")
        file_audio = ET.SubElement(file_media, "audio")
        audio_sample = ET.SubElement(file_audio, "samplecharacteristics")
        _add(audio_sample, "depth", 16)
        _add(audio_sample, "samplerate", int(audio_stream.get("sample_rate", 48000) or 48000))
        _add(file_audio, "channelcount", int(audio_stream.get("channels", 2) or 2))
        source_track = ET.SubElement(clip, "sourcetrack")
        _add(source_track, "mediatype", "audio")
        _add(source_track, "trackindex", source_track_index)
        return clip

    if voiceover_item and voiceover_track is not None:
        add_audio_clip(voiceover_track, voiceover_item, "clipitem-voiceover")
    if music_item and music_track is not None:
        music_clip = add_audio_clip(music_track, music_item, "clipitem-music")
        audio_filter = ET.SubElement(music_clip, "filter")
        effect = ET.SubElement(audio_filter, "effect")
        _add(effect, "name", "Audio Levels")
        _add(effect, "effectid", "audiolevels")
        _add(effect, "effectcategory", "audiolevels")
        _add(effect, "effecttype", "audio")
        _add(effect, "mediatype", "audio")
        parameter = ET.SubElement(effect, "parameter")
        _add(parameter, "parameterid", "level")
        _add(parameter, "value", -15)

    for marker in markers or []:
        t_sec = max(0.0, float(marker.get("time_seconds", 0) or 0))
        frame = round(t_sec * sequence_fps)
        m_node = ET.SubElement(sequence, "marker")
        _add(m_node, "name", str(marker.get("name", "Beat"))[:80])
        _add(m_node, "comment", str(marker.get("comment", ""))[:300])
        _add(m_node, "in", frame)
        _add(m_node, "out", -1)

    output.parent.mkdir(parents=True, exist_ok=True)
    ET.indent(root, space="  ")
    tree = ET.ElementTree(root)
    tree.write(output, encoding="utf-8", xml_declaration=True)
    ET.parse(output)
    return output


def list_premiere_installs() -> list[dict]:
    """Return all detected Adobe Premiere Pro installations, newest first."""
    roots = [Path(r"C:\Program Files\Adobe"), Path(r"C:\Program Files (x86)\Adobe")]
    candidates: list[Path] = []
    for root in roots:
        if root.exists():
            candidates.extend(root.glob("Adobe Premiere Pro*/Adobe Premiere Pro.exe"))
    ordered = sorted(candidates, key=lambda path: path.parent.name.casefold(), reverse=True)
    return [
        {"name": path.parent.name, "path": str(path.resolve())}
        for path in ordered
    ]


def write_premiere_auto_open_jsx(
    jsx_path: Path,
    xml_path: Path,
    prproj_path: Path,
    log_path: Path,
    media_paths: list[Path] | None = None,
) -> Path:
    """Create an ExtendScript JSX that converts FCP7 XML into a native .prproj, auto-relinks media, and opens its timeline."""
    import json as _json
    path_map = {str(Path(p).name): str(Path(p).resolve()) for p in (media_paths or [])}
    jsx = f'''(function () {{
    var log = new File({_json.dumps(str(log_path.resolve()))});
    function done(value) {{ try {{ log.encoding = "UTF-8"; log.open("w"); log.writeln(value); log.close(); }} catch (e) {{}} }}
    function relinkBin(bin, map) {{
        var count = 0;
        if (!bin || !bin.children) return 0;
        for (var i = 0; i < bin.children.numItems; i++) {{
            var item = bin.children[i];
            try {{
                if (item.type === ProjectItemType.BIN) {{
                    count += relinkBin(item, map);
                }} else if (map[item.name] && item.canChangeMediaPath()) {{
                    item.changeMediaPath(map[item.name], true);
                    count++;
                }}
            }} catch (relinkErr) {{}}
        }}
        return count;
    }}
    try {{
        var xmlPath = {_json.dumps(str(xml_path.resolve()))};
        var projectPath = {_json.dumps(str(prproj_path.resolve()))};
        var pathMap = {_json.dumps(path_map)};
        if (!File(xmlPath).exists) throw new Error("XML not found: " + xmlPath);
        var opened = app.openFCPXML(xmlPath, projectPath);
        var relinked = 0;
        if (app.project && app.project.rootItem) {{
            relinked = relinkBin(app.project.rootItem, pathMap);
        }}
        if (app.project && app.project.sequences && app.project.sequences.numSequences > 0) {{
            try {{
                var seq = app.project.sequences[0];
                app.project.openSequence(seq.sequenceID);
                // Auto-scale every video clip to completely fill the sequence frame
                var seqW = seq.frameSizeHorizontal;
                var seqH = seq.frameSizeVertical;
                if (seq.videoTracks && seq.videoTracks.numTracks > 0 && seqW > 0 && seqH > 0) {{
                    var vClips = seq.videoTracks[0].clips;
                    for (var c = 0; c < vClips.numItems; c++) {{
                        try {{
                            var tr = vClips[c];
                            var pi = tr.projectItem;
                            if (!pi) continue;
                            // Enable "Set to Frame Size" / Scale via QE/Motion fallback
                            var comps = tr.components;
                            for (var k = 0; k < comps.numItems; k++) {{
                                if (comps[k].displayName === "Motion") {{
                                    var props = comps[k].properties;
                                    for (var p = 0; p < props.numItems; p++) {{
                                        if (props[p].displayName === "Scale") {{
                                            // If Scale is still 100%, let Premiere fit via scale metadata
                                            var cur = props[p].getValue();
                                            if (cur === 100 && pi.getProjectMetadata) {{
                                                var meta = pi.getProjectMetadata();
                                                var m = meta.match(/(\\d+)\\s*x\\s*(\\d+)/);
                                                if (m) {{
                                                    var sw = parseInt(m[1], 10), sh = parseInt(m[2], 10);
                                                    if (sw > 0 && sh > 0) {{
                                                        var pct = Math.max(seqW / sw, seqH / sh) * 100.0;
                                                        if (Math.abs(pct - 100) > 1.0) props[p].setValue(pct, true);
                                                    }}
                                                }}
                                            }}
                                        }}
                                    }}
                                }}
                            }}
                        }} catch (scaleErr) {{}}
                    }}
                }}
            }} catch (seqErr) {{}}
            try {{ app.project.saveAs(projectPath); }} catch (saveErr) {{}}
        }}
        done("OPEN_FCPXML=" + opened + "|RELINKED=" + relinked + "|PROJECT=" + (app.project ? app.project.path : "none") + "|SEQUENCES=" + (app.project && app.project.sequences ? app.project.sequences.numSequences : 0));
    }} catch (e) {{
        done("ERROR|" + e.toString());
    }}
}})();
'''
    jsx_path.parent.mkdir(parents=True, exist_ok=True)
    jsx_path.write_text(jsx, encoding="utf-8")
    return jsx_path


def find_premiere(preferred_version: str | None = None) -> Path | None:
    installs = list_premiere_installs()
    if not installs:
        return None
    if preferred_version:
        for item in installs:
            if preferred_version.casefold() in item["name"].casefold():
                return Path(item["path"])
    return Path(installs[0]["path"])
