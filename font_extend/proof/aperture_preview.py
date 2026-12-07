"""Draw measured passages on the same raster used for aperture geometry."""

import base64
import html
from io import BytesIO

from PIL import Image, ImageDraw, ImageFont

from font_extend.glyphs.counter_geometry import APERTURE_DEPTHS


_TILE = 256
_MARGIN = 14
_PASSAGE = "#237565"
_BLOCKED = "#a74b29"


def _diagrams(samples, depth):
    shapes = [(label, geometry, mask) for label, geometry, mask in samples if geometry["sections"]]
    if not shapes:
        return []
    left = min(mask.left * mask.pixel for _, _, mask in shapes)
    right = max((mask.left + len(mask.bitmap[0])) * mask.pixel for _, _, mask in shapes)
    top = max(mask.top * mask.pixel for _, _, mask in shapes)
    bottom = min((mask.top - len(mask.bitmap)) * mask.pixel for _, _, mask in shapes)
    scale = (_TILE - 2 * _MARGIN) / max(right - left, top - bottom)
    x_origin = (_TILE - (right - left) * scale) / 2 - left * scale
    y_origin = (_TILE - (top - bottom) * scale) / 2 + top * scale

    def point(x, y):
        return x_origin + x * scale, y_origin - y * scale

    diagrams = []
    for label, geometry, mask in shapes:
        section = geometry["sections"][APERTURE_DEPTHS.index(depth)]
        x_units = section["x"]
        width, height = len(mask.bitmap[0]), len(mask.bitmap)
        edge = .5 if geometry["side"] == "left" else width - .5
        edge_units = (mask.left + edge) * mask.pixel
        image = Image.new("RGB", (_TILE, _TILE), "#fff")
        draw = ImageDraw.Draw(image)
        draw.line((point(x_units, top), point(x_units, bottom)), fill="#bbc8c3", width=1)
        widths = []
        for gap in section["gaps"]:
            entry = gap["best_entry"]
            if entry is None:
                low, high = gap["y_range"]
                draw.line((point(x_units, low), point(x_units, high)), fill=_BLOCKED, width=3)
                widths.append("прямой проход не найден")
                continue
            start_low, start_high = entry["edge_y_range"]
            end_low, end_high = entry["y_range"]
            draw.polygon([point(edge_units, start_low), point(x_units, end_low), point(x_units, end_high),
                          point(edge_units, start_high)], fill="#b5ddd3")
            draw.line((point(edge_units, (start_low + start_high) / 2), point(x_units, (end_low + end_high) / 2)),
                      fill=_PASSAGE, width=2)
            widths.append(f'{entry["width"]:g} ед. при {entry["angle_degrees"]}°')
        ink = Image.frombytes("L", (width, height), b"".join(mask.bitmap)).point([0, 255] + [255] * 254)
        raster_scale = mask.pixel * scale
        ink = ink.resize((max(1, round(width * raster_scale)), max(1, round(height * raster_scale))),
                         Image.Resampling.LANCZOS)
        image.paste("#16201f", tuple(round(value) for value in point(mask.left * mask.pixel, mask.top * mask.pixel)), ink)
        diagrams.append((label, image, ", ".join(widths) or "ограниченный сверху и снизу просвет не найден"))
    return diagrams


def aperture_diagrams_html(samples):
    if not any(geometry["sections"] for _, geometry, _ in samples):
        return ""
    groups = []
    for depth in reversed(APERTURE_DEPTHS):
        cards = []
        for label, image, description in _diagrams(samples, depth):
            with BytesIO() as data:
                image.save(data, format="PNG")
                png = base64.b64encode(data.getvalue()).decode("ascii")
            cards.append(f'<figure><img src="data:image/png;base64,{png}" width="{_TILE}" height="{_TILE}" '
                         f'alt="{html.escape(f"Сечение {depth}%, {description}", quote=True)}">'
                         f'<figcaption>{html.escape(label)}</figcaption></figure>')
        opened = " open" if depth == APERTURE_DEPTHS[-1] else ""
        groups.append(f'<details class="aperture-depth"{opened}><summary>Глубина {depth}%</summary>'
                      f'<div class="aperture-cards">{"".join(cards)}</div></details>')
    return ('<p>Зелёный показывает проход. Оранжевый отмечает участок сечения, до которого прямой проход'
            ' среди проверенных углов не найден.</p>' + "".join(groups))


def save_aperture_card(output, samples):
    diagrams = _diagrams(samples, APERTURE_DEPTHS[-1])
    if not diagrams:
        raise ValueError("No matching outline is available for the aperture image.")
    columns = min(5, len(diagrams))
    tile = _TILE + 16
    header = 60
    image = Image.new("RGB", (columns * tile, ((len(diagrams) + columns - 1) // columns) * tile + header), "#fff")
    draw = ImageDraw.Draw(image)
    font = ImageFont.load_default(size=13)
    draw.text((8, 6), "50% from the contour edge", fill="#16201f", font=font)
    draw.text((8, 22), "Green: passage", fill=_PASSAGE, font=font)
    draw.text((8, 38), "Orange: no straight passage found", fill=_BLOCKED, font=font)
    for index, (char, diagram, _) in enumerate(diagrams):
        x, y = index % columns * tile + 8, index // columns * tile + header
        image.paste(diagram, (x, y))
        draw.text((x + 8, y), f"U+{ord(char):04X}", fill="#16201f", font=font)
    output.parent.mkdir(parents=True, exist_ok=True)
    image.save(output)
