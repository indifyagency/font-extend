"""Self-contained specimens and file output for comparisons of font builds."""

import base64
import html
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unicodedata import normalize

import uharfbuzz as hb

from font_extend.proof.spacing_proof import JOIN_CONTROLS
from font_extend.opentype.variable_glyphs import css_axes, optical_location


def specimen_text(line, unavailable):
    return "".join(
        f'<span class="missing" title="Нет в шрифте">{html.escape(char)}</span>'
        if char in unavailable else html.escape(char)
        for char in line
    )


def font_covers(face, char):
    if face.get_nominal_glyph(ord(char)):
        return True
    parts = normalize("NFD", char)
    return parts != char and all(face.get_nominal_glyph(ord(part)) for part in parts)


def specimen_page(heading, body, fonts, faces, palettes, locations, lines, sizes, optics=None):
    styles, columns = [], []
    for index, (label, path) in enumerate(fonts):
        name = f"variant{index}"
        subtype = "otf" if path.suffix == ".otf" else "ttf"
        data = base64.b64encode(path.read_bytes()).decode("ascii")
        styles.append(f"@font-face{{font-family:{name};src:url(data:font/{subtype};base64,{data})}}")
        style = css_axes(locations[index])
        styles.append(f".{name}{{font-family:{name};font-optical-sizing:none;font-variation-settings:{style}}}")
        if index in palettes:
            styles.append(f"@font-palette-values --{name}{{font-family:{name};base-palette:{palettes[index]}}}")
            styles.append(f".{name}{{font-palette:--{name}}}")
        face = hb.Font(faces[index])
        unavailable = {char for char in set("".join(lines)) - JOIN_CONTROLS - {"\u034f"}
                       if not font_covers(face, char)}
        columns.append((name, html.escape(label), unavailable))
    previews = []
    for size in sizes:
        headings = "".join(f"<span>{label}</span>" for _, label, _ in columns)
        settings = []
        for location in locations:
            style = f"font-size:{size}px"
            if optics:
                axes = css_axes(optical_location(location, optics, size))
                style += f";font-variation-settings:{html.escape(axes, quote=True)};font-kerning:normal"
            settings.append(style)
        texts = []
        for line in lines:
            for (name, _, unavailable), style in zip(columns, settings, strict=True):
                texts.append(f'<bdi class="{name}" style="{style}">{specimen_text(line, unavailable)}</bdi>')
        if texts:
            previews.append(f'<section><h2>{size} px</h2><div class="samples" style="--columns:{len(columns)}">'
                            f'{headings}{"".join(texts)}</div></section>')
    return f"""<!doctype html>
<html lang="ru"><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>{heading}</title>
<style>
{''.join(styles)}
body{{max-width:90rem;margin:2rem auto;padding:0 1rem;font:16px/1.5 system-ui;color:#16201f;background:#fbfcf9}}
table{{border-collapse:collapse;font-variant-numeric:tabular-nums}}
tr{{border-bottom:1px solid #cad6cc}}td,th{{text-align:left;padding:.35rem .65rem}}
.scroll,.phase-change-table{{overflow-x:auto}}
.samples{{display:grid;grid-template-columns:repeat(var(--columns),minmax(12rem,1fr));gap:.5rem 1rem}}
.samples bdi{{overflow-wrap:anywhere}}section,details{{margin-top:1.75rem}}details.pairs,details.phase-size-detail{{margin:0}}
.phase-size-detail small{{display:block;white-space:nowrap}}
.contact-map{{image-rendering:pixelated;max-width:100%;border:1px solid #cad6cc}}
.aperture-depth{{margin:.75rem 0}}
.aperture-cards{{display:flex;flex-wrap:wrap;gap:.75rem;margin:.5rem 0 1rem}}
.aperture-cards figure{{width:11rem;margin:0}}
.aperture-cards img{{display:block;width:100%;height:auto;border:1px solid #cad6cc}}
.aperture-cards figcaption{{margin-top:.25rem;overflow-wrap:anywhere}}
summary{{cursor:pointer}}
.missing{{font-family:system-ui;color:#8f2f25;background:#fff0eb}}
</style>
<h1>{heading}</h1>
{body}
<div class="scroll" id="specimens">{''.join(previews)}</div>
</html>"""


def save_trial_report(output, content, report):
    companion = output.with_suffix(".json")
    if output.is_dir() or companion.is_dir():
        raise ValueError("Both report paths must be files.")
    output.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=output.parent) as work:
        page, data = Path(work) / "trial.html", Path(work) / "trial.json"
        page.write_text(content, encoding="utf-8")
        data.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        data.replace(companion)
        page.replace(output)
    return companion
