"""Sample how variation axes affect single-character OpenType shaping and outlines."""

from functools import lru_cache

import uharfbuzz as hb
from fontTools.pens.recordingPen import RecordingPen


def glyph_profile(font, char):
    buffer = hb.Buffer()
    buffer.add_str(char)
    buffer.guess_segment_properties()
    hb.shape(font, buffer)
    glyphs = tuple(info.codepoint for info in buffer.glyph_infos)
    outlines = []
    for glyph in glyphs:
        pen = RecordingPen()
        font.draw_glyph_with_pen(glyph, pen)
        outlines.append(pen.value)
    return {
        "substitution": glyphs,
        "outline": outlines,
        "advance": tuple((p.x_advance, p.y_advance) for p in buffer.glyph_positions),
        "offset": tuple((p.x_offset, p.y_offset) for p in buffer.glyph_positions),
    }


def review_axes(path, axes, anchor, characters, mapping, glyph_names):
    chars = list(dict.fromkeys(characters))
    available = [char for char in chars if ord(char) in mapping]
    result = {
        "characters": "".join(available),
        "missing_characters": "".join(char for char in chars if ord(char) not in mapping),
        "anchor": anchor,
        "axes": {},
    }
    if not axes or not available:
        return result
    instance = hb.Font(hb.Face(path.read_bytes()))

    @lru_cache(maxsize=256)
    def profiles(position):
        instance.set_variations(dict(position))
        return {char: glyph_profile(instance, char) for char in available}

    for tag, axis in axes.items():
        minimum, maximum = axis.minValue, axis.maxValue
        values = sorted({minimum, maximum, axis.defaultValue, anchor[tag],
                         *(minimum + (maximum - minimum) * fraction for fraction in (.25, .5, .75))})
        base = {key: value for key, value in anchor.items() if key != tag}
        backgrounds = [base]
        for key, other in axes.items():
            if key != tag:
                backgrounds.extend({**base, key: extreme} for extreme in dict.fromkeys((other.minValue, other.maxValue))
                                   if extreme != base[key])
        effects = {char: {} for char in available}
        for background in backgrounds:
            before = profiles(tuple(sorted({**background, tag: values[0]}.items())))
            for value in values[1:]:
                after = profiles(tuple(sorted({**background, tag: value}.items())))
                for char, row in effects.items():
                    for kind, original in before[char].items():
                        if kind not in row and original != after[char][kind]:
                            row[kind] = {"values": [values[0], value], "other_axes": background}
                            if kind == "substitution":
                                ids = [original, after[char][kind]]
                                row[kind]["glyph_ids"] = ids
                                row[kind]["glyph_names"] = [[glyph_names[index] for index in names] for names in ids]
        result["axes"][tag] = {
            "values": values,
            "backgrounds_tested": len(backgrounds),
            "changed": {char: changes for char, changes in effects.items() if changes},
            "no_change_observed": "".join(char for char, changes in effects.items() if not changes),
        }
    return result
