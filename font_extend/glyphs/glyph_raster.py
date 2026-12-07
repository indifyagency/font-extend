"""Threshold glyph bitmaps into rows of occupied pixels."""

import sys
from fractions import Fraction
from math import floor, isfinite

import freetype


def open_face(path):
    filename = str(path)
    if sys.platform == "win32" and not filename.isascii():
        # FreeType opens narrow filenames on Windows. Python can open the Unicode path.
        with open(path, "rb") as stream:
            return freetype.Face(stream)
    return freetype.Face(filename)


def occupied_row(ink, left):
    first = ink[0]
    return left + first, left + ink[-1], sum(1 << (x-first) for x in ink)


def bitmap_rows(bitmap, left, top):
    if not bitmap.width or not bitmap.rows:
        return {}
    if bitmap.pitch < 0:
        raise ValueError("This font returned an unsupported bitmap row order.")
    mode = bitmap.pixel_mode
    depth = {
        freetype.FT_PIXEL_MODE_MONO: 1,
        freetype.FT_PIXEL_MODE_GRAY2: 2,
        freetype.FT_PIXEL_MODE_GRAY4: 4,
        freetype.FT_PIXEL_MODE_GRAY: 8,
        freetype.FT_PIXEL_MODE_BGRA: 32,
    }.get(mode)
    if depth is None:
        raise ValueError(f"Unsupported glyph bitmap pixel mode: {mode}.")
    pixels = bytes(bitmap.buffer)
    rows = {}
    for row in range(bitmap.rows):
        offset = row * bitmap.pitch
        if depth == 32:
            ink = [x for x in range(bitmap.width) if pixels[offset+4*x+3] >= 128]
        else:
            ink = [
                x for x in range(bitmap.width)
                if pixels[offset+x*depth//8] & (0x80 >> (x*depth % 8))
            ]
        if ink:
            rows[top+row] = occupied_row(ink, left)
    return rows


def glyph_rows(face, glyph_id):
    face.load_glyph(glyph_id, freetype.FT_LOAD_RENDER)
    glyph = face.glyph
    return bitmap_rows(glyph.bitmap, glyph.bitmap_left, -glyph.bitmap_top)


def glyph_bitmap_signature(face, glyph_id, flags=0):
    face.load_glyph(glyph_id, flags | freetype.FT_LOAD_RENDER)
    glyph = face.glyph
    bitmap = glyph.bitmap
    return (glyph.advance.x, glyph.advance.y, glyph.bitmap_left, glyph.bitmap_top, bitmap.width,
            bitmap.rows, bitmap.pitch, bitmap.pixel_mode, bytes(bitmap.buffer))


def outline_section(bitmap, pixels, left, top, axis, coordinate, units, ppem):
    line = floor(coordinate * ppem / units if axis == "x" else -coordinate * ppem / units)
    if axis == "y":
        row = line + top
        samples = pixels[row * bitmap.pitch:row * bitmap.pitch + bitmap.width] if 0 <= row < bitmap.rows else ()
        origin = left
    else:
        column = line - left
        samples = (pixels[row * bitmap.pitch + column] for row in range(bitmap.rows - 1, -1, -1)) if (
            0 <= column < bitmap.width
        ) else ()
        origin = top - bitmap.rows
    spans = []
    start = None
    end = origin
    for position, value in enumerate(samples, origin):
        if value >= 128:
            if start is None:
                start = position
        elif start is not None:
            spans.append((start, position))
            start = None
        end = position + 1
    if start is not None:
        spans.append((start, end))
    factor = units / ppem
    ordinate = (line + .5) * factor
    return {
        "axis": axis, "requested": coordinate,
        "at": round(ordinate if axis == "x" else -ordinate, 3),
        "ink": [[round(a * factor, 3), round(b * factor, 3)] for a, b in spans],
        "widths": [round((b-a) * factor, 3) for a, b in spans],
        "gaps": [round((b-a) * factor, 3) for (_, a), (b, _) in zip(spans, spans[1:])],
    }


def add_outline_sections(path, font, glyphs, location, requests, *, ppem=2048):
    positions = []
    for request in requests:
        axis, _, value = request.partition("=")
        try:
            coordinate = float(value)
        except ValueError:
            raise ValueError(f"{request!r}: use x= or y= followed by a coordinate in font units.") from None
        if axis not in ("x", "y") or not isfinite(coordinate) or abs(coordinate) >= 2**31:
            raise ValueError(f"{request!r}: invalid outline section.")
        positions.append((axis, coordinate))
    face = open_face(path)
    if location:
        face.set_var_design_coords(tuple(location.values()))
    face.set_pixel_sizes(0, ppem)
    units = font["head"].unitsPerEm
    flags = freetype.FT_LOAD_NO_HINTING | freetype.FT_LOAD_NO_BITMAP | freetype.FT_LOAD_RENDER
    for item in glyphs:
        if item["glyph"] is None:
            continue
        face.load_glyph(font.getGlyphID(item["glyph"]), flags)
        glyph = face.glyph
        bitmap = glyph.bitmap
        if bitmap.width and bitmap.rows and (bitmap.pixel_mode != freetype.FT_PIXEL_MODE_GRAY or bitmap.pitch < 0):
            raise ValueError("Outline sections require a standard grayscale bitmap.")
        pixels = bytes(bitmap.buffer)
        item["sections"] = [
            outline_section(bitmap, pixels, glyph.bitmap_left, glyph.bitmap_top, axis, coordinate, units, ppem)
            for axis, coordinate in positions
        ]


def painted_rows(painter, font, glyph_id):
    if not painter.paint_glyph_or_fail(font, glyph_id):
        raise ValueError(f"Cannot paint COLR glyph {glyph_id}.")
    image = painter.render()
    if image is None:
        raise ValueError(f"Cannot rasterize COLR glyph {glyph_id}.")
    extents = image.extents
    pixels = image.buffer
    rows = {}
    # HarfBuzz stores BGRA alpha coverage in bottom-up rows. Proof uses y down.
    for row in range(extents.height):
        start = row * extents.stride + 3
        alpha = pixels[start:start + 4*extents.width:4]
        ink = [x for x, opacity in enumerate(alpha) if opacity >= 128]
        if ink:
            rows[-extents.y_origin - row - 1] = occupied_row(ink, extents.x_origin)
    return rows


def horizontal_phase_intervals(placements, size, units):
    # The origin in place_cluster advances when its 26.6 value rounds up to
    # 32 within the next pixel. The tie at 31.5 rounds to that same even value.
    jump = Fraction(63, 128)
    starts = {Fraction(0), Fraction(1)}
    starts.update((jump - Fraction(x * size, units)) % 1 for _, x, _ in placements)
    ordered = sorted(starts)
    for left, right in zip(ordered, ordered[1:]):
        yield left, right - left


def place_cluster(placements, rows, size, units):
    cluster = {}
    for glyph_id, x, y in placements:
        # Round HarfBuzz positions to the same pixel origins as Pillow/FreeType.
        left = (round(x * size * 64 / units) + 32) // 64
        top = -((round(y * size * 64 / units) + 32) // 64)
        for line, (first, last, bits) in rows(glyph_id).items():
            y_pixel = line + top
            start = left + first
            end = left + last
            previous = cluster.get(y_pixel)
            if previous:
                old_start, old_end, old_bits = previous
                origin = min(start, old_start)
                bits = (bits << (start-origin)) | (old_bits << (old_start-origin))
                start = origin
                end = max(end, old_end)
            cluster[y_pixel] = (start, end, bits)
    return cluster
