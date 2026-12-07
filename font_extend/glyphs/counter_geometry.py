"""Measure closed spaces, adjacent strokes and side openings in an unhinted outline."""

import re
from collections import defaultdict
from math import cos, floor, radians, tan
from typing import NamedTuple

import freetype

from font_extend.glyphs.glyph_raster import glyph_bitmap_signature, open_face


COUNTER_PPEM = 768
COUNTER_DETAIL_PPEM = 2048
COUNTER_REFERENCES = {
    "Ф": "O", "ф": "o", "Ю": "O", "ю": "o",
    "Б": "P", "б": "o", "В": "B", "в": "B",
    "Я": "R", "я": "a", "Ь": "P", "ь": "b",
    "Ъ": "P", "ъ": "b", "Ы": "P", "ы": "b",
}
APERTURE_DEPTHS = (15, 25, 35, 50)
APERTURE_ANGLES = (0, *(angle for step in range(5, 61, 5) for angle in (step, -step)))
APERTURE_REFERENCES = dict(zip("СсЭэЗз", "CcCcCc"))
APERTURE_SIDES = {char: "right" for char in "CcСс"} | {char: "left" for char in "ЭэЗз"}
_INK = bytes(int(value >= 128) for value in range(256))
_CLEAR_RUN = re.compile(rb"\x00+")
_INK_RUN = re.compile(rb"\x01+")


class CounterMask(NamedTuple):
    left: int
    top: int
    bitmap: list
    spaces: list
    pixel: float

    def measures(self):
        return [
            {"number": index, **_measure_space(space, self.bitmap, self.left, self.top, self.pixel)}
            for index, space in enumerate(self.spaces, 1)
        ]

    def filled(self):
        rows = [bytearray(row) for row in self.bitmap]
        for space in self.spaces:
            for y, start, end in space:
                rows[y][start:end] = b"\1" * (end - start)
        return self.left, self.top, tuple(map(bytes, rows))

    def counter_at(self, point):
        x, y = floor(point[0] / self.pixel) - self.left, self.top + floor(-point[1] / self.pixel)
        return next((index for index, space in enumerate(self.spaces, 1)
                     if any(row == y and start <= x < end for row, start, end in space)), None)


def _closed_spaces(bitmap, width):
    parents = []
    runs = []
    previous = []

    def root(index):
        while parents[index] != index:
            parents[index] = parents[parents[index]]
            index = parents[index]
        return index

    # An opening of even one diagonal pixel connects the space with the outside.
    for y, row in enumerate(bitmap):
        current = [(match.start(), match.end(), len(runs) + index)
                   for index, match in enumerate(_CLEAR_RUN.finditer(row))]
        for start, end, index in current:
            parents.append(index)
            runs.append((y, start, end))
        first = 0
        for start, end, index in current:
            while first < len(previous) and previous[first][1] < start:
                first += 1
            for other_start, _, other_index in previous[first:]:
                if other_start > end:
                    break
                parents[root(index)] = root(other_index)
        previous = current

    spaces = defaultdict(list)
    exterior = set()
    for index, (y, start, end) in enumerate(runs):
        component = root(index)
        if y in (0, len(bitmap)-1) or start == 0 or end == width:
            exterior.add(component)
        spaces[component].append((y, start, end))
    return [space for component, space in spaces.items() if component not in exterior]


def _adjacent_ink(bitmap, x, y, dx, dy):
    width, height = len(bitmap[0]), len(bitmap)
    while 0 <= x < width and 0 <= y < height and not bitmap[y][x]:
        x, y = x + dx, y + dy
    thickness = 0
    while 0 <= x < width and 0 <= y < height and bitmap[y][x]:
        thickness += 1
        x, y = x + dx, y + dy
    return thickness


def _measure_space(space, bitmap, left, top, scale):
    x_min, x_max = min(start for _, start, _ in space), max(end for _, _, end in space)
    y_min, y_max = space[0][0], space[-1][0] + 1
    center_x, center_y = (x_min + x_max - 1) / 2, (y_min + y_max - 1) / 2
    x, y = min(((max(start, min(end - 1, floor(center_x + .5))), row) for row, start, end in space),
               key=lambda point: (point[0] - center_x)**2 + (point[1] - center_y)**2)
    rims = {"left": (-1, 0), "right": (1, 0), "top": (0, -1), "bottom": (0, 1)}
    return {
        "bounds": [round(value * scale, 2) for value in (left + x_min, top - y_max, left + x_max, top - y_min)],
        "width": round((x_max - x_min) * scale, 2),
        "height": round((y_max - y_min) * scale, 2),
        "area": round(sum(end - start for _, start, end in space) * scale**2, 2),
        "section_point": [round((left + x + .5) * scale, 2), round((top - y - .5) * scale, 2)],
        "rim": {name: round(_adjacent_ink(bitmap, x, y, dx, dy) * scale, 2)
                for name, (dx, dy) in rims.items()},
    }


def counter_masks(path, font, location, glyphs, *, ppem=COUNTER_PPEM):
    face = open_face(path)
    if location:
        face.set_var_design_coords(tuple(location.values()))
    face.set_pixel_sizes(0, ppem)
    scale = font["head"].unitsPerEm / ppem
    flags = freetype.FT_LOAD_NO_HINTING | freetype.FT_LOAD_NO_BITMAP
    results = {}
    for char, glyph in glyphs.items():
        if not glyph:
            continue
        _, _, left, top, width, height, pitch, mode, pixels = glyph_bitmap_signature(
            face, font.getGlyphID(glyph), flags)
        bitmap = []
        spaces = []
        if width and height:
            if mode != freetype.FT_PIXEL_MODE_GRAY or pitch < width:
                raise ValueError("Counter geometry requires a standard grayscale outline bitmap.")
            bitmap = [pixels[row:row+width].translate(_INK) for row in range(0, height*pitch, pitch)]
            spaces = sorted(_closed_spaces(bitmap, width),
                            key=lambda space: (min(start for _, start, _ in space), space[0][0]))
        results[char] = CounterMask(left, top, bitmap, spaces, scale)
    return results


def measure_counters(path, font, location, glyphs):
    return {char: mask.measures() for char, mask in counter_masks(path, font, location, glyphs).items()}


def _shift_column(column, bits):
    return column << bits if bits >= 0 else column >> -bits


def _side_entries(bitmap, sections):
    columns = [bytes(column) for column in zip(*bitmap)]
    height = len(columns[0])
    all_rows = int.from_bytes(b"\1" * height, "little")
    ink = [int.from_bytes(column, "little") for column in columns[:max(sections) + 1]]
    entries = {x: {} for x in sections}
    for angle in APERTURE_ANGLES:
        slope = tan(radians(angle))
        shadow = 0
        # One byte per row. Project the ink onto the entrance edge, then shift
        # the remaining clear rays back to the section as it is reached.
        for x, column in enumerate(ink):
            offset = round(x * slope)
            shadow |= _shift_column(column, offset * 8)
            if x in entries:
                visible = _shift_column(all_rows & ~shadow, -offset * 8) & all_rows
                entries[x][angle] = (visible.to_bytes(height, "little"), offset)
    return columns, entries


def _aperture_sections(mask, side):
    rows = mask.bitmap
    columns = range(len(rows[0]))
    if side == "right":
        rows = [row[::-1] for row in rows]
        columns = columns[::-1]
    width = len(columns)
    height = len(rows)
    samples = [(depth, round((width - 1) * depth / 100)) for depth in APERTURE_DEPTHS]
    raster_columns, entries = _side_entries(rows, [x for _, x in samples])

    def y_range(start, end):
        return [round((mask.top - y) * mask.pixel, 2) for y in (end, start)]

    sections = []
    for depth, x in samples:
        gaps = []
        for space in _CLEAR_RUN.finditer(raster_columns[x]):
            start, end = space.span()
            if start == 0 or end == height:
                continue
            straight, _ = entries[x][0]
            best = None
            for angle, (visible, offset) in entries[x].items():
                run = max(_INK_RUN.finditer(visible, start, end), key=lambda item: len(item[0]), default=None)
                if run is None:
                    continue
                span = round(len(run[0]) * cos(radians(angle)) * mask.pixel, 2)
                if best is None or span > best["width"]:
                    best = {
                        "angle_degrees": angle,
                        "width": span,
                        "y_range": y_range(run.start(), run.end()),
                        "edge_y_range": y_range(run.start() + offset, run.end() + offset),
                    }
            gaps.append({
                "y_range": y_range(start, end),
                "height": round((end - start) * mask.pixel, 2),
                "straight_entries": [
                    {"y_range": y_range(run.start(), run.end()), "height": round(len(run[0]) * mask.pixel, 2)}
                    for run in _INK_RUN.finditer(straight, start, end)
                ],
                "best_entry": best,
            })
        sections.append({
            "depth_percent": depth,
            "x": round((mask.left + columns[x] + .5) * mask.pixel, 2),
            "gaps": gaps,
        })
    return sections


def aperture_samples(path, font, location, glyphs):
    eligible = {char: name for char, name in glyphs.items() if char in APERTURE_SIDES}
    masks = counter_masks(path, font, location, eligible)
    return {
        char: ({"side": APERTURE_SIDES[char],
                "sections": _aperture_sections(mask, APERTURE_SIDES[char]) if mask.bitmap else []}, mask)
        for char, mask in masks.items()
    }
