"""Rasterize OpenType SVG art at a glyph origin for spacing proof."""

import ctypes
import math
import sys
from ctypes.util import find_library
from functools import lru_cache

from fontTools.ttLib import TTFont

from font_extend.glyphs.glyph_raster import occupied_row
from font_extend.opentype.svg_export import isolate_svg, svg_canvas
from font_extend.opentype.svg_glyphs import SVGGlyphs


class Rectangle(ctypes.Structure):
    _fields_ = [(name, ctypes.c_double) for name in ("x", "y", "width", "height")]


def bind(library, name, result, *arguments):
    call = getattr(library, name)
    call.restype = result
    call.argtypes = arguments
    return call


def load_library(name):
    filename = find_library(name)
    if filename is None:
        raise OSError(f"{name} not found")
    return ctypes.CDLL(filename)


class CairoSVG:
    def __init__(self):
        pointer = ctypes.c_void_p
        integer = ctypes.c_int
        real = ctypes.c_double
        string = ctypes.c_char_p
        rectangle = ctypes.POINTER(Rectangle)
        try:
            rsvg = load_library("rsvg-2")
            cairo = load_library("cairo")
            self.open_svg = bind(rsvg, "rsvg_handle_new_from_data", pointer, string, ctypes.c_size_t, pointer)
            self.draw_svg = bind(rsvg, "rsvg_handle_render_document", integer, pointer, pointer, rectangle, pointer)
            self.close_svg = bind(load_library("gobject-2.0"), "g_object_unref", None, pointer)
            self.new_recording = bind(cairo, "cairo_recording_surface_create", pointer, integer, rectangle)
            self.recorded_bounds = bind(cairo, "cairo_recording_surface_ink_extents", None,
                                        pointer, *([ctypes.POINTER(real)] * 4))
            self.new_surface = bind(cairo, "cairo_image_surface_create", pointer, integer, integer, integer)
            self.surface_status = bind(cairo, "cairo_surface_status", integer, pointer)
            self.close_surface = bind(cairo, "cairo_surface_destroy", None, pointer)
            self.flush = bind(cairo, "cairo_surface_flush", None, pointer)
            self.pixels = bind(cairo, "cairo_image_surface_get_data", pointer, pointer)
            self.stride = bind(cairo, "cairo_image_surface_get_stride", integer, pointer)
            self.new_context = bind(cairo, "cairo_create", pointer, pointer)
            self.close_context = bind(cairo, "cairo_destroy", None, pointer)
            self.context_status = bind(cairo, "cairo_status", integer, pointer)
            self.scale = bind(cairo, "cairo_scale", None, pointer, real, real)
            self.set_source = bind(cairo, "cairo_set_source_surface", None, pointer, pointer, real, real)
            self.paint = bind(cairo, "cairo_paint", None, pointer)
            self.version = ".".join(str(ctypes.c_uint.in_dll(rsvg, f"rsvg_{part}_version").value)
                                    for part in ("major", "minor", "micro"))
        except (AttributeError, OSError, ValueError) as error:
            raise ValueError("Install librsvg 2.46 or newer and Cairo to measure OpenType SVG art.") from error

    def rasterize(self, svg, upm, size, viewport=None):
        scale = size / upm
        viewport = viewport or (0, 0, upm, upm)
        viewport_width, viewport_height = (math.ceil(value * scale) for value in viewport[2:])
        if max(viewport_width, viewport_height) > 4096 or viewport_width * viewport_height > 4_000_000:
            raise ValueError("The SVG viewport is too large for a spacing proof.")
        data = svg.encode("utf-8")
        handle = self.open_svg(data, len(data), None)
        if not handle:
            raise ValueError("librsvg could not read the glyph artwork.")
        recording = self.new_recording(0x3000, None)  # CAIRO_CONTENT_COLOR_ALPHA
        try:
            self.record(handle, recording, viewport, scale)
            # The painted region includes filter effects that can go outside the outline.
            bounds = [ctypes.c_double() for _ in range(4)]
            self.recorded_bounds(recording, *(ctypes.byref(value) for value in bounds))
            x, y, wide, high = (value.value for value in bounds)
            if wide <= 0 or high <= 0:
                return {}
            if not all(math.isfinite(value) for value in (x, y, wide, high)):
                raise ValueError("The SVG glyph has non-finite bounds.")
            left, top = math.floor(x), math.floor(y)
            width, height = math.ceil(x + wide) - left, math.ceil(y + high) - top
            if max(width, height, abs(left), abs(top)) > 4096 or width * height > 4_000_000:
                raise ValueError("The SVG glyph raster is too large for a spacing proof.")
            pixels, stride = self.bitmap(recording, left, top, width, height)
        finally:
            self.close_surface(recording)
            self.close_svg(handle)
        # Cairo ARGB32 uses native byte order, unlike FreeType BGRA.
        alpha = 3 if sys.byteorder == "little" else 0
        rows = {}
        for row in range(height):
            start = row * stride + alpha
            ink = [x for x, opacity in enumerate(pixels[start:start + width*4:4]) if opacity >= 128]
            if ink:
                rows[top + row] = occupied_row(ink, left)
        return rows

    def record(self, handle, surface, viewport, scale):
        if self.surface_status(surface):
            raise ValueError("Cairo could not allocate the glyph drawing.")
        context = self.new_context(surface)
        try:
            self.scale(context, scale, scale)
            rectangle = Rectangle(*viewport)
            if self.context_status(context) or not self.draw_svg(handle, context, ctypes.byref(rectangle), None):
                raise ValueError("librsvg could not render the glyph artwork.")
        finally:
            self.close_context(context)

    def bitmap(self, recording, left, top, width, height):
        surface = self.new_surface(0, width, height)  # CAIRO_FORMAT_ARGB32
        try:
            if self.surface_status(surface):
                raise ValueError("Cairo could not allocate the glyph bitmap.")
            context = self.new_context(surface)
            try:
                self.set_source(context, recording, -left, -top)
                self.paint(context)
                if self.context_status(context):
                    raise ValueError("Cairo could not paint the glyph bitmap.")
            finally:
                self.close_context(context)
            self.flush(surface)
            stride = self.stride(surface)
            return ctypes.string_at(self.pixels(surface), stride * height), stride
        finally:
            self.close_surface(surface)


@lru_cache(maxsize=1)
def svg_engine():
    return CairoSVG()


def svg_masks(path, palette):
    with TTFont(path) as font:
        glyphs = SVGGlyphs(font["SVG "].docList)
        head = font["head"]
        upm = head.unitsPerEm
        colors = font["CPAL"].palettes[palette] if palette is not None else None
        # Isolated effects in librsvg use the document viewport. Include the
        # typographic bounds above the baseline and room for overflowing art.
        left, top = min(0, head.xMin) - upm, min(-upm, -head.yMax) - upm
        right, bottom = max(upm, head.xMax) + upm, max(0, -head.yMin) + upm
        viewport = (left, top, right - left, bottom - top)

    @lru_cache(maxsize=4096)
    def drawing(glyph):
        document = glyphs.document(glyph)
        if document is None:
            return None
        return svg_canvas(isolate_svg(document.data, glyph), upm, viewport, colors)

    @lru_cache(maxsize=8192)
    def rows(glyph, size):
        svg = drawing(glyph)
        if svg is None:
            return None
        return svg_engine().rasterize(svg, upm, size, viewport)

    return rows
