"""Measure combining marks in source outlines and shaped text."""

from collections import Counter
from dataclasses import dataclass
from unicodedata import normalize

from fontTools.pens.recordingPen import DecomposingRecordingPen


@dataclass(frozen=True)
class ShapedMark:
    base_id: int
    mark_id: int
    position: tuple[int, int]
    advance: tuple[int, int]


def shape_mark(font, base, mark, separate=False):
    import uharfbuzz as hb

    buffer = hb.Buffer()
    buffer.add_codepoints([base, 0x034F, mark] if separate else [base, mark])
    buffer.guess_segment_properties()
    hb.shape(font, buffer)
    glyphs = buffer.glyph_infos
    placed = buffer.glyph_positions
    if len(glyphs) < 2 or not glyphs[0].codepoint or glyphs[-1].codepoint != font.get_nominal_glyph(mark):
        return None
    x = sum(item.x_advance for item in placed[:-1]) + placed[-1].x_offset - placed[0].x_offset
    y = sum(item.y_advance for item in placed[:-1]) + placed[-1].y_offset - placed[0].y_offset
    return ShapedMark(glyphs[0].codepoint, glyphs[-1].codepoint, (x, y),
                      (placed[-1].x_advance, placed[-1].y_advance))


def has_composed_mark(font, base, mark):
    composed = normalize("NFC", chr(base) + chr(mark))
    return len(composed) == 1 and bool(font.get_nominal_glyph(ord(composed)))


def shift_mark_positions(positions, targets, dx, dy):
    variant = {base: dict(marks) for base, marks in positions.items()}
    for base, mark in targets:
        shifted = [(where, [x + dx, y + dy]) for where, (x, y) in positions[base][mark]]
        if not all(-32768 <= value <= 32767 for _, point in shifted for value in point):
            raise ValueError(f"{chr(base) + chr(mark)}: shift exceeds the signed position range.")
        variant[base][mark] = shifted
    return variant


def contours(glyphs, name):
    pen = DecomposingRecordingPen(glyphs)
    glyphs[name].draw(pen)
    result = []
    start = 0
    for index, (operation, _) in enumerate(pen.value):
        if operation in ("closePath", "endPath"):
            result.append(tuple(pen.value[start:index + 1]))
            start = index + 1
    return Counter(result)


def first_point(contour):
    return next(point for _, points in contour for point in points if point is not None)


def contour_error(mark, target, dx, dy):
    if len(mark) != len(target):
        return None
    error = 0
    for (operation, points), (other, targets) in zip(mark, target):
        if operation != other or len(points) != len(targets):
            return None
        for point, position in zip(points, targets):
            if point is None or position is None:
                if point != position:
                    return None
                continue
            x_error = abs(point[0] + dx - position[0])
            y_error = abs(point[1] + dy - position[1])
            if x_error > 1 or y_error > 1:
                return None
            error += x_error + y_error
    return error


def translation_error(mark, extra, dx, dy):
    remaining = list(extra.elements())
    error = 0
    for contour in mark.elements():
        matches = [(cost, index) for index, target in enumerate(remaining)
                   if (cost := contour_error(contour, target, dx, dy)) is not None]
        if not matches:
            return None
        cost, index = min(matches)
        remaining.pop(index)
        error += cost
    return error


def matching_mark_position(glyphs, donor, composed, mark):
    base = contours(glyphs, donor)
    full = contours(glyphs, composed)
    drawn_mark = contours(glyphs, mark)
    if not base or not drawn_mark or base - full:
        return None
    extra = full - base
    if extra.total() != drawn_mark.total():
        return None
    first = next(iter(drawn_mark))
    x, y = first_point(first)
    options = {}
    for contour in extra:
        if len(contour) != len(first):
            continue
        tx, ty = first_point(contour)
        dx, dy = tx - x, ty - y
        cost = translation_error(drawn_mark, extra, dx, dy)
        if cost is not None:
            options[(dx, dy)] = cost
    if not options:
        return None
    lowest = min(options.values())
    best = [point for point, error in options.items() if error == lowest]
    return best[0] if len(best) == 1 else None
