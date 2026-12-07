"""Localize source raster differences with shaping and independent FreeType modes."""

from collections import defaultdict

import freetype
import uharfbuzz as hb
from fontTools.unicodedata import script

from font_extend.glyphs.glyph_raster import glyph_bitmap_signature, open_face


RASTER_FLAGS = {
    "default": 0,
    "forced_auto_hint": freetype.FT_LOAD_FORCE_AUTOHINT,
    "no_auto_hint": freetype.FT_LOAD_NO_AUTOHINT,
    "unhinted": freetype.FT_LOAD_NO_HINTING,
}


class SourceRasterComparison:
    def __init__(self, source, candidate, glyph_order, mapping):
        paths = (source, candidate)
        self.shaping = tuple(hb.Font(hb.Face(path.read_bytes())) for path in paths)
        self.raster = tuple(open_face(path) for path in paths)
        self.glyph_order = glyph_order
        self.characters = defaultdict(list)
        for number, name in sorted(mapping.items()):
            self.characters[name].append(number)

    def compare(self, text, size, axes):
        runs = [shape_run(font, text, axes) for font in self.shaping]
        if runs[0] != runs[1]:
            return {"cause": "shaping"}
        units, placements = runs[0]
        if not placements:
            return {"cause": "unlocalized"}
        differences = {}
        identity = freetype.Matrix(0x10000, 0, 0, 0x10000)
        positions = {(glyph_id, round(x * size * 64 / units) % 64, round(y * size * 64 / units) % 64)
                     for glyph_id, _, _, _, x, y in placements}
        try:
            for face in self.raster:
                if face.has_multiple_masters:
                    face.set_var_design_coords(tuple(axes.values()), reset=not axes)
                face.set_pixel_sizes(0, size)
            for mode, flags in RASTER_FLAGS.items():
                different = {}
                for glyph_id, dx, dy in positions:
                    bitmaps = []
                    for face in self.raster:
                        face.set_transform(identity, freetype.Vector(dx, dy))
                        bitmaps.append(glyph_bitmap_signature(face, glyph_id, flags))
                    if bitmaps[0] != bitmaps[1]:
                        different[glyph_id, dx, dy] = bitmaps
                differences[mode] = different
        except freetype.FT_Exception as error:
            return {"cause": "unlocalized", "diagnostic_error": str(error)}

        if differences["unhinted"]:
            cause = "unhinted"
        elif differences["no_auto_hint"]:
            cause = "native_hinting"
        elif differences["default"] and all(
            bitmaps == differences["forced_auto_hint"].get(position)
            for position, bitmaps in differences["default"].items()
        ):
            cause = "auto_hinting"
        else:
            cause = "unlocalized"
        changed = {mode: [self.glyph_order[glyph_id] for glyph_id in sorted({item[0] for item in rows})]
                   for mode, rows in differences.items()}
        aliases = {}
        for name in sorted({name for names in changed.values() for name in names}):
            numbers = self.characters[name]
            scripts = sorted({script(number) for number in numbers} - {"Zinh", "Zyyy", "Zzzz"})
            if len(scripts) > 1:
                aliases[name] = {"characters": "".join(map(chr, numbers)), "scripts": scripts}
        return {"cause": cause, "freetype_glyphs": changed, "shared_script_glyphs": aliases}


def shape_run(font, text, axes):
    font.set_variations(axes)
    buffer = hb.Buffer()
    buffer.add_str(text)
    buffer.guess_segment_properties()
    hb.shape(font, buffer)
    x, y = 0, 0
    positions = []
    for glyph, offset in zip(buffer.glyph_infos, buffer.glyph_positions, strict=True):
        positions.append((glyph.codepoint, glyph.cluster, offset.x_advance, offset.y_advance,
                          x + offset.x_offset, y + offset.y_offset))
        x += offset.x_advance
        y += offset.y_advance
    return font.face.upem, positions
