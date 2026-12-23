"""Generate and launch a small editable After Effects composition from a rendered MP4."""

import json
from pathlib import Path


def list_after_effects_installs() -> list[dict]:
    """Return all detected Adobe After Effects installations, newest first."""
    roots = [Path(r"C:\Program Files\Adobe"), Path(r"C:\Program Files (x86)\Adobe")]
    candidates: list[Path] = []
    for root in roots:
        if root.exists():
            for folder in root.glob("Adobe After Effects*"):
                for relative in (Path("Support Files/AfterFX.exe"), Path("AfterFX.exe")):
                    candidate = folder / relative
                    if candidate.is_file():
                        candidates.append(candidate)
    ordered = sorted(candidates, key=lambda path: path.parent.parent.name.casefold(), reverse=True)
    return [
        {"name": path.parent.parent.name if path.parent.name.casefold() == "support files" else path.parent.name, "path": str(path.resolve())}
        for path in ordered
    ]


def find_after_effects(preferred_version: str | None = None) -> Path | None:
    installs = list_after_effects_installs()
    if not installs:
        return None
    if preferred_version:
        for item in installs:
            if preferred_version.casefold() in item["name"].casefold():
                return Path(item["path"])
    return Path(installs[0]["path"])


def write_after_effects_script(
    jsx_path: Path,
    project_name: str,
    rendered_video: Path,
    aep_path: Path,
    log_path: Path,
    width: int,
    height: int,
    frame_rate: int,
    source_clips: list[dict] | None = None,
    music_path: Path | None = None,
) -> Path:
    """Create an editable source comp and rendered reference comp."""
    safe_name = "".join(char if char.isalnum() or char in " _-" else "_" for char in project_name).strip() or "CHARUSAT_Edit"
    source_layers = []
    timeline_time = 0.0
    for index, item in enumerate(source_clips or [], start=1):
        source_path = Path(item["path"]).resolve()
        source_start = float(item.get("start_seconds", 0) or 0)
        source_end = float(item.get("end_seconds", source_start) or source_start)
        clip_duration = max(0.0, source_end - source_start)
        source_layers.append(
            f'''        var sourceFile{index} = new File({json.dumps(str(source_path))});
        if (!sourceFile{index}.exists) throw new Error("Source clip not found: " + sourceFile{index}.fsName);
        var sourceFootage{index} = app.project.importFile(new ImportOptions(sourceFile{index}));
        var sourceLayer{index} = editComp.layers.add(sourceFootage{index});
        sourceLayer{index}.startTime = {timeline_time - source_start:.6f};
        sourceLayer{index}.inPoint = {timeline_time:.6f};
        sourceLayer{index}.outPoint = {timeline_time + clip_duration:.6f};
'''
        )
        timeline_time += clip_duration
    music_layer = ""
    if music_path:
        music_layer = f'''        var musicFile = new File({json.dumps(str(Path(music_path).resolve()))});
        if (!musicFile.exists) throw new Error("Music file not found: " + musicFile.fsName);
        var musicFootage = app.project.importFile(new ImportOptions(musicFile));
        var musicLayer = editComp.layers.add(musicFootage);
        musicLayer.startTime = 0;
        musicLayer.inPoint = 0;
        musicLayer.outPoint = {timeline_time:.6f};
        try {{ musicLayer.audio.audioLevels.setValue([-12, -12]); }} catch (audioLevelError) {{}}
'''
    if source_clips:
        edit_comp_body = f'''        var editComp = app.project.items.addComp({json.dumps(safe_name + " Edit")}, {width}, {height}, 1.0, {timeline_time:.6f}, {frame_rate});
{''.join(source_layers)}{music_layer}'''
    else:
        edit_comp_body = f'''        var editComp = app.project.items.addComp({json.dumps(safe_name + " Edit")}, {width}, {height}, 1.0, finalFootage.duration, {frame_rate});
        editComp.layers.add(finalFootage);
'''
    jsx = f'''(function () {{
    var logFile = new File({json.dumps(str(log_path.resolve()))});
    function writeLog(message) {{
        try {{ logFile.encoding = "UTF-8"; logFile.open("w"); logFile.writeln(message); logFile.close(); }} catch (e) {{}}
    }}
    try {{
        var videoFile = new File({json.dumps(str(rendered_video.resolve()))});
        var projectFile = new File({json.dumps(str(aep_path.resolve()))});
        if (!videoFile.exists) throw new Error("Rendered video not found: " + videoFile.fsName);
        if (!app.project) app.newProject();
        var finalFootage = app.project.importFile(new ImportOptions(videoFile));
        var referenceComp = app.project.items.addComp({json.dumps(safe_name + " Final Reference")}, {width}, {height}, 1.0, finalFootage.duration, {frame_rate});
        referenceComp.layers.add(finalFootage);
{edit_comp_body}
        app.project.save(projectFile);
        writeLog("OK|" + projectFile.fsName + "|" + editComp.name);
    }} catch (error) {{
        writeLog("ERROR|" + error.toString());
        alert("CHARUSAT AI EDITOR could not create the After Effects project: " + error.toString());
    }}
}})();
'''
    jsx_path.parent.mkdir(parents=True, exist_ok=True)
    jsx_path.write_text(jsx, encoding="utf-8-sig")
    return jsx_path


def write_title_template_script(
    jsx_path: Path,
    project_name: str,
    aep_path: Path,
    log_path: Path,
    title_text: str,
    subtitle_text: str = "",
    lower_third_name: str = "",
    lower_third_role: str = "",
    logo_path: Path | None = None,
    width: int = 1920,
    height: int = 1080,
    frame_rate: int = 30,
    duration_seconds: float = 5.0,
) -> Path:
    """Create reusable editable After Effects comps for Title Card, Lower Third, and Logo Outro."""
    safe_name = "".join(char if char.isalnum() or char in " _-" else "_" for char in project_name).strip() or "CHARUSAT_GFX"
    logo_block = ""
    if logo_path is not None:
        resolved_logo = Path(logo_path).resolve()
        logo_block = f'''        var logoFile = new File({json.dumps(str(resolved_logo))});
        if (logoFile.exists) {{
            var logoComp = app.project.items.addComp({json.dumps(safe_name + " Logo Outro")}, {width}, {height}, 1.0, {duration_seconds:.2f}, {frame_rate});
            var logoItem = app.project.importFile(new ImportOptions(logoFile));
            var logoLayer = logoComp.layers.add(logoItem);
            logoLayer.property("Position").setValue([{width / 2:.1f}, {height / 2:.1f}]);
            var logoOpacity = logoLayer.property("Opacity");
            logoOpacity.setValueAtTime(0, 0);
            logoOpacity.setValueAtTime(0.6, 100);
            logoOpacity.setValueAtTime({max(0.8, duration_seconds - 0.6):.2f}, 100);
            logoOpacity.setValueAtTime({duration_seconds:.2f}, 0);
            var logoScale = logoLayer.property("Scale");
            logoScale.setValueAtTime(0, [85, 85]);
            logoScale.setValueAtTime(0.8, [100, 100]);
        }}
'''
    lower_third_block = ""
    if lower_third_name.strip():
        lower_third_block = f'''        var ltComp = app.project.items.addComp({json.dumps(safe_name + " Lower Third")}, {width}, {height}, 1.0, {duration_seconds:.2f}, {frame_rate});
        var bar = ltComp.layers.addSolid([0.08, 0.35, 0.85], "Accent Bar", 12, 110, 1.0, {duration_seconds:.2f});
        bar.property("Position").setValue([120, {height - 170:.1f}]);
        var ltName = ltComp.layers.addText({json.dumps(lower_third_name.strip())});
        var ltNameProp = ltName.property("Source Text");
        var ltNameDoc = ltNameProp.value;
        ltNameDoc.fontSize = 48;
        ltNameDoc.fillColor = [1, 1, 1];
        ltNameProp.setValue(ltNameDoc);
        ltName.property("Position").setValue([150, {height - 180:.1f}]);
        var ltRole = ltComp.layers.addText({json.dumps(lower_third_role.strip())});
        var ltRoleProp = ltRole.property("Source Text");
        var ltRoleDoc = ltRoleProp.value;
        ltRoleDoc.fontSize = 30;
        ltRoleDoc.fillColor = [0.85, 0.90, 1.0];
        ltRoleProp.setValue(ltRoleDoc);
        ltRole.property("Position").setValue([150, {height - 135:.1f}]);
'''

    jsx = f'''(function () {{
    var logFile = new File({json.dumps(str(log_path.resolve()))});
    function writeLog(message) {{
        try {{ logFile.encoding = "UTF-8"; logFile.open("w"); logFile.writeln(message); logFile.close(); }} catch (e) {{}}
    }}
    try {{
        var projectFile = new File({json.dumps(str(aep_path.resolve()))});
        if (!app.project) app.newProject();
        var titleComp = app.project.items.addComp({json.dumps(safe_name + " Title Card")}, {width}, {height}, 1.0, {duration_seconds:.2f}, {frame_rate});
        var titleLayer = titleComp.layers.addText({json.dumps(title_text.strip() or safe_name)});
        var tProp = titleLayer.property("Source Text");
        var tDoc = tProp.value;
        tDoc.fontSize = 86;
        tDoc.fillColor = [1, 1, 1];
        tDoc.justification = ParagraphJustification.CENTER_JUSTIFY;
        tProp.setValue(tDoc);
        var pos = titleLayer.property("Position");
        pos.setValueAtTime(0, [{width / 2:.1f}, {height / 2 + 40:.1f}]);
        pos.setValueAtTime(0.7, [{width / 2:.1f}, {height / 2 - 15:.1f}]);
        var op = titleLayer.property("Opacity");
        op.setValueAtTime(0, 0);
        op.setValueAtTime(0.6, 100);
        op.setValueAtTime({max(0.8, duration_seconds - 0.6):.2f}, 100);
        op.setValueAtTime({duration_seconds:.2f}, 0);
        if ({json.dumps(bool(subtitle_text.strip()))}) {{
            var subLayer = titleComp.layers.addText({json.dumps(subtitle_text.strip())});
            var sProp = subLayer.property("Source Text");
            var sDoc = sProp.value;
            sDoc.fontSize = 38;
            sDoc.fillColor = [0.85, 0.9, 1.0];
            sDoc.justification = ParagraphJustification.CENTER_JUSTIFY;
            sProp.setValue(sDoc);
            subLayer.property("Position").setValue([{width / 2:.1f}, {height / 2 + 65:.1f}]);
            var sOp = subLayer.property("Opacity");
            sOp.setValueAtTime(0.25, 0);
            sOp.setValueAtTime(0.85, 100);
            sOp.setValueAtTime({max(1.0, duration_seconds - 0.5):.2f}, 100);
            sOp.setValueAtTime({duration_seconds:.2f}, 0);
        }}
{lower_third_block}{logo_block}
        app.project.save(projectFile);
        writeLog("OK|" + projectFile.fsName + "|" + titleComp.name);
    }} catch (error) {{
        writeLog("ERROR|" + error.toString());
        alert("CHARUSAT AI EDITOR graphics script error: " + error.toString());
    }}
}})();
'''
    jsx_path.parent.mkdir(parents=True, exist_ok=True)
    jsx_path.write_text(jsx, encoding="utf-8-sig")
    return jsx_path


AE_EFFECT_PRESETS = (
    "cinematic",
    "glow_reveal",
    "dreamy",
    "sharpen_clean",
    "vintage",
    "action_zoom",
)


def write_effects_comp_script(
    jsx_path: Path,
    project_name: str,
    rendered_video: Path,
    aep_path: Path,
    log_path: Path,
    effect_preset: str = "cinematic",
    title_text: str = "",
    width: int = 1920,
    height: int = 1080,
    frame_rate: int = 30,
) -> Path:
    """Create an editable After Effects comp applying real built-in AE effects on an Adjustment Layer."""
    safe_name = "".join(char if char.isalnum() or char in " _-" else "_" for char in project_name).strip() or "CHARUSAT_FX"
    preset = effect_preset if effect_preset in AE_EFFECT_PRESETS else "cinematic"

    effect_lines = {
        "cinematic": '''
        var bc = fxLayer.Effects.addProperty("ADBE Brightness & Contrast 2");
        if (bc) { bc.property("Contrast").setValue(18); bc.property("Brightness").setValue(-4); }
        var glow = fxLayer.Effects.addProperty("ADBE Glo2");
        if (glow) { glow.property("Glow Threshold").setValue(195); glow.property("Glow Radius").setValue(35); glow.property("Glow Intensity").setValue(0.35); }
        var hs = fxLayer.Effects.addProperty("ADBE HUE SATURATION");
        if (hs) { hs.property("Master Saturation").setValue(12); }
''',
        "glow_reveal": '''
        var glow = fxLayer.Effects.addProperty("ADBE Glo2");
        if (glow) { glow.property("Glow Threshold").setValue(140); glow.property("Glow Radius").setValue(65); glow.property("Glow Intensity").setValue(0.85); }
        var bc = fxLayer.Effects.addProperty("ADBE Brightness & Contrast 2");
        if (bc) { bc.property("Contrast").setValue(12); }
''',
        "dreamy": '''
        var blur = fxLayer.Effects.addProperty("ADBE Gaussian Blur 2");
        if (blur) { blur.property("Blurriness").setValue(4.5); }
        var glow = fxLayer.Effects.addProperty("ADBE Glo2");
        if (glow) { glow.property("Glow Threshold").setValue(150); glow.property("Glow Radius").setValue(50); glow.property("Glow Intensity").setValue(0.6); }
''',
        "sharpen_clean": '''
        var sharp = fxLayer.Effects.addProperty("ADBE Sharpen");
        if (sharp) { sharp.property("Sharpen Amount").setValue(22); }
        var bc = fxLayer.Effects.addProperty("ADBE Brightness & Contrast 2");
        if (bc) { bc.property("Contrast").setValue(10); }
''',
        "vintage": '''
        var hs = fxLayer.Effects.addProperty("ADBE HUE SATURATION");
        if (hs) { hs.property("Master Saturation").setValue(-28); }
        var bc = fxLayer.Effects.addProperty("ADBE Brightness & Contrast 2");
        if (bc) { bc.property("Contrast").setValue(14); bc.property("Brightness").setValue(4); }
        var noise = fxLayer.Effects.addProperty("ADBE Noise");
        if (noise) { noise.property("Amount of Noise").setValue(4.0); }
''',
        "action_zoom": '''
        var vScale = videoLayer.property("Scale");
        vScale.setValueAtTime(0, [100, 100]);
        vScale.setValueAtTime(Math.min(3.0, footage.duration), [110, 110]);
        var bc = fxLayer.Effects.addProperty("ADBE Brightness & Contrast 2");
        if (bc) { bc.property("Contrast").setValue(20); }
''',
    }[preset]

    title_block = ""
    if title_text.strip():
        title_block = f'''        var titleLayer = fxComp.layers.addText({json.dumps(title_text.strip())});
        var tp = titleLayer.property("Source Text");
        var td = tp.value;
        td.fontSize = 84;
        td.fillColor = [1, 1, 1];
        td.justification = ParagraphJustification.CENTER_JUSTIFY;
        tp.setValue(td);
        titleLayer.property("Position").setValue([{width / 2:.1f}, {height / 2:.1f}]);
        var tOp = titleLayer.property("Opacity");
        tOp.setValueAtTime(0, 0);
        tOp.setValueAtTime(0.6, 100);
        tOp.setValueAtTime(Math.min(3.5, footage.duration), 100);
        tOp.setValueAtTime(Math.min(4.2, footage.duration), 0);
'''

    jsx = f'''(function () {{
    var logFile = new File({json.dumps(str(log_path.resolve()))});
    function writeLog(message) {{
        try {{ logFile.encoding = "UTF-8"; logFile.open("w"); logFile.writeln(message); logFile.close(); }} catch (e) {{}}
    }}
    try {{
        var videoFile = new File({json.dumps(str(rendered_video.resolve()))});
        var projectFile = new File({json.dumps(str(aep_path.resolve()))});
        if (!videoFile.exists) throw new Error("Video not found: " + videoFile.fsName);
        if (!app.project) app.newProject();
        var footage = app.project.importFile(new ImportOptions(videoFile));
        var fxComp = app.project.items.addComp({json.dumps(f"{safe_name} AE FX ({preset})")}, {width}, {height}, 1.0, footage.duration, {frame_rate});
        var videoLayer = fxComp.layers.add(footage);
        var fxLayer = fxComp.layers.addSolid([1, 1, 1], "AI Effects ({preset})", {width}, {height}, 1.0, footage.duration);
        fxLayer.adjustmentLayer = true;
{effect_lines}
{title_block}
        app.project.save(projectFile);
        writeLog("OK|" + projectFile.fsName + "|" + fxComp.name + "|{preset}");
    }} catch (error) {{
        writeLog("ERROR|" + error.toString());
        alert("CHARUSAT AI EDITOR AE Effects error: " + error.toString());
    }}
}})();
'''
    jsx_path.parent.mkdir(parents=True, exist_ok=True)
    jsx_path.write_text(jsx, encoding="utf-8-sig")
    return jsx_path
