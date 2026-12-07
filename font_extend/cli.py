import argparse
import base64
import html
import json
import math
import re
import sys
import unicodedata
from bisect import bisect_right
from copy import copy, deepcopy
from io import BytesIO
from itertools import product
from pathlib import Path
from shutil import copyfile
from tempfile import TemporaryDirectory
from types import SimpleNamespace

from fontTools.otlLib.builder import buildAnchor, buildLookup, buildMarkBasePosSubtable, buildPairPosGlyphsSubtable, buildValue
from fontTools.pens.boundsPen import BoundsPen
from fontTools.misc.roundTools import otRound
from fontTools.misc.transform import Transform
from fontTools.pens.cu2quPen import Cu2QuPointPen
from fontTools.pens.pointPen import PointToSegmentPen, SegmentToPointPen
from fontTools.pens.recordingPen import DecomposingRecordingPen, DecomposingRecordingPointPen, RecordingPen, RecordingPointPen
from fontTools.pens.reverseContourPen import ReverseContourPen
from fontTools.pens.svgPathPen import SVGPathPen
from fontTools.pens.t2CharStringPen import T2CharStringPen
from fontTools.pens.transformPen import TransformPen, TransformPointPen
from fontTools.pens.ttGlyphPen import TTGlyphPointPen
from fontTools.svgLib.path import parse_path
from fontTools.ttLib import TTCollection, TTFont, TTLibError, newTable
from fontTools.ttLib.tables import otTables
from fontTools.ufoLib.errors import GlifLibError
from fontTools.ufoLib.glifLib import readGlyphFromString, writeGlyphToString
from fontTools.unicodedata import script
from fontTools.varLib.builder import buildVarDevTable
from fontTools.varLib.instancer import instantiateVariableFont
from fontTools.varLib.models import VariationModel
from PIL import Image, ImageChops, ImageDraw, ImageFont, features

from font_extend.glyphs.letter_references import (
    STARTER_DONORS, STEM_CANDIDATES, STEM_REFERENCE_CHARS, outline_review, outline_zones, reference_hint,
    slant_references, slant_review, stem_profiles, thickness_references, thickness_review,
)
from font_extend.glyphs.outline_variants import outline_variants
from font_extend.opentype.axis_alternates import effective_script, extend_axis_alternates, variation_records
from font_extend.opentype.color_glyphs import ColorGlyphs, check_color_glyphs, exact_component
from font_extend.opentype.device_metrics import DEVICE_TABLES, check_device_metrics, device_properties
from font_extend.opentype.mark_positions import (
    has_composed_mark, matching_mark_position, shape_mark, shift_mark_positions,
)
from font_extend.opentype.marked_kerning import kerning_mark_policy, marked_pair_lookup
from font_extend.opentype.svg_export import export_svg
from font_extend.opentype.svg_glyphs import SVGArtwork, SVGGlyphs, check_svg_glyphs, new_svg_documents
from font_extend.opentype.variable_glyphs import (
    check_variations, css_axes, donor_name, optical_location, reuse_variations, variation_locations,
)
from font_extend.opentype.variable_masters import (
    append_master_glyph, append_metric_delta, cff2_master_glyph, empty_store, master_coverage, normalized_master,
)

RUSSIAN = "АБВГДЕЁЖЗИЙКЛМНОПРСТУФХЦЧШЩЪЫЬЭЮЯ"
RUSSIAN += RUSSIAN.lower()
LATIN_CONTROL = [
    "AVATAR  To WA Yo  fi ffi office Affinity",
    "Studio 007 — Allo. Bright quick fox!",
    "Café déjà vu. Ångström naïve. Hello, world!",
]


def codepoint(value):
    if re.fullmatch(r"U\+[0-9a-fA-F]{1,6}", value, re.I):
        number = int(value[2:], 16)
    elif len(value) == 1:
        number = ord(value)
    else:
        raise ValueError(f"Expected one character or U+XXXX: {value}")
    if number > 0x10FFFF or 0xD800 <= number <= 0xDFFF:
        raise ValueError(f"Invalid Unicode scalar: {value}")
    return number


def glyph_name(number):
    return f"uni{number:04X}" if number < 0x10000 else f"u{number:X}"


def cmap(font):
    missing = font.getGlyphName(0)
    return {number: name for number, name in (font.getBestCmap() or {}).items() if name != missing}


def unicode_tables(font):
    return {
        (table.platformID, table.platEncID, table.format): table.cmap
        for table in font["cmap"].tables
        if table.isUnicode() and table.format != 14
    }


def open_font(path):
    if collection_path(path):
        raise ValueError("Use faces and repack --face to select a member of this font collection.")
    font = TTFont(path, recalcTimestamp=False)
    if not any(tag in font for tag in ("glyf", "CFF ", "CFF2")) or font.flavor:
        web_font = font.flavor in ("woff", "woff2")
        font.close()
        if web_font:
            raise ValueError("Use repack to unpack the webfont into its native .ttf or .otf container.")
        raise ValueError("Expected an uncompressed OpenType font with glyf, CFF or CFF2 outlines.")
    return font


def write_font(font, output, source):
    if output.resolve() == source.resolve():
        raise ValueError("Choose an output path distinct from the source font.")
    output.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=output.parent) as directory:
        temporary = Path(directory) / "font.ttf"
        font.save(temporary)
        temporary.replace(output)


def collection_path(path):
    with path.open("rb") as stream:
        return stream.read(4) == b"ttcf"


def faces(args):
    if not collection_path(args.font):
        raise ValueError("Expected a .ttc or .otc font collection.")
    with TTCollection(args.font, lazy=True) as collection:
        report = []
        for index, font in enumerate(collection.fonts):
            names = font["name"]
            report.append({
                "face": index,
                "family": names.getBestFamilyName(),
                "style": names.getBestSubFamilyName(),
                "native_extension": ".otf" if font.sfntVersion == "OTTO" else ".ttf",
                "axes": [axis.axisTag for axis in font["fvar"].axes] if "fvar" in font else [],
            })
    print(json.dumps(report, ensure_ascii=False, indent=2))


def packed_face(path, face, collection):
    if collection and face is None:
        raise ValueError("Select a collection member with --face. Run faces to see the indices.")
    if face is not None and (not collection or face < 0):
        raise ValueError("--face is a zero-based index for a .ttc or .otc collection.")
    return TTFont(path, recalcBBoxes=False, recalcTimestamp=False, fontNumber=face if face is not None else -1)


def repack(args):
    with packed_face(args.font, args.face, collection_path(args.font)) as font:
        suffix = args.output.suffix.lower()
        native = ".otf" if font.sfntVersion == "OTTO" else ".ttf"
        if suffix not in (native, ".woff", ".woff2"):
            raise ValueError(f"Choose {native}, .woff or .woff2 for these outlines.")
        output_flavor = None if suffix == native else suffix[1:]
        if font.flavor != output_flavor:
            font.flavorData = None
        font.flavor = output_flavor
        write_font(font, args.output, args.font)
    print(json.dumps({"output": str(args.output), "native_extension": native, "flavor": output_flavor,
                      "face": args.face}))


def prepare(args):
    collection = collection_path(args.font)
    with packed_face(args.font, args.face, collection) as font:
        if not any(tag in font for tag in ("glyf", "CFF ", "CFF2")):
            raise ValueError("Expected OpenType outlines (glyf, CFF or CFF2).")
        input_format = "collection" if collection else font.flavor or "native"
        suffix = ".otf" if font.sfntVersion == "OTTO" else ".ttf"
        name = f"base{suffix}"
        if args.work.exists():
            raise ValueError("Choose a new work directory, or reuse the base font in your existing work directory.")
        args.work.parent.mkdir(parents=True, exist_ok=True)
        with TemporaryDirectory(dir=args.work.parent) as temp:
            staged = Path(temp) / "work"
            staged.mkdir()
            if input_format == "native":
                copyfile(args.font, staged / name)
            else:
                font.flavor = font.flavorData = None
                write_font(font, staged / name, args.font)
            staged.rename(args.work)
    print(json.dumps({"base": str(args.work / name), "input_format": input_format, "face": args.face}))


def axis_location(font, settings):
    axes = {axis.axisTag: axis for axis in font["fvar"].axes} if "fvar" in font else {}
    location = {tag: axis.defaultValue for tag, axis in axes.items()}
    for setting in settings:
        tag, separator, value = setting.partition("=")
        if not separator or tag not in axes:
            raise ValueError(f"Unknown axis setting: {setting}")
        axis = axes[tag]
        value = float(value)
        if not axis.minValue <= value <= axis.maxValue:
            raise ValueError(f"{tag} must be between {axis.minValue} and {axis.maxValue}.")
        location[tag] = value
    return axes, location


def optical_bounds(axes, enabled):
    axis = axes.get("opsz") if enabled else None
    return (axis.minValue, axis.maxValue) if axis else None


def validate_optical_size(enabled, axis, axis_grid=()):
    if enabled and any(setting.partition("=")[0] == "opsz" for setting in (*axis, *axis_grid)):
        raise ValueError("--optical-size cannot be combined with --axis opsz or --axis-grid opsz.")


def freeze(args):
    with open_font(args.font) as font:
        if "glyf" not in font and "CFF2" not in font:
            raise ValueError("freeze accepts variable TrueType or CFF2 outlines.")
        if "fvar" not in font:
            raise ValueError("The source is already static.")
        axes, location = axis_location(font, args.axis)
        style = args.style or instance_style(font, axes, location)
        static = instantiateVariableFont(font, location, inplace=True)
        if style:
            rename(static, static["name"].getBestFamilyName(), style=style)
        write_font(static, args.output, args.font)
    print(json.dumps({"output": str(args.output), "axes": location}))


def instance_style(font, axes, location):
    if all(value == axes[tag].defaultValue for tag, value in location.items()):
        return None
    for instance in font["fvar"].instances:
        if instance.coordinates == location:
            return font["name"].getDebugName(instance.subfamilyNameID)
    if "wght" not in axes or axes["wght"].defaultValue == location["wght"]:
        return None
    weight = location["wght"]
    standard_weights = {
        100: "Thin", 200: "ExtraLight", 300: "Light", 400: "Regular", 500: "Medium",
        600: "SemiBold", 700: "Bold", 800: "ExtraBold", 900: "Black",
    }
    style = standard_weights.get(weight, f"Weight {weight:g}")
    return f"{style} Italic" if font["OS/2"].fsSelection & 1 else style


def glyph_recording(glyphs, name):
    recording = DecomposingRecordingPen(glyphs)
    glyphs[name].draw(recording)
    return recording


def split_contours(recording):
    start = 0
    for index, (operation, _) in enumerate(recording.value):
        if operation in ("closePath", "endPath"):
            contour = RecordingPen()
            contour.value = recording.value[start:index+1]
            yield contour
            start = index + 1


def glyph_data(font, number, contours=False, location=None, glyph=None):
    name = glyph if glyph is not None else cmap(font).get(number)
    result = {"char": chr(number), "code": f"U+{number:04X}", "glyph": name}
    if name is None:
        return result
    glyphs = font.getGlyphSet(location=location)
    recording = glyph_recording(glyphs, name)
    outline = SVGPathPen(glyphs)
    bounds = BoundsPen(glyphs)
    recording.replay(outline)
    recording.replay(bounds)
    width, left = font["hmtx"][name]
    if location:
        width = otRound(glyphs[name].width)
        if bounds.bounds:
            left = otRound(bounds.bounds[0])
    right = width - left - (bounds.bounds[2] - bounds.bounds[0]) if bounds.bounds else None
    result |= {
        "width": width, "left": left, "right": right,
        "bounds": bounds.bounds, "path_y_up": outline.getCommands(),
    }
    if contours:
        result["contours"] = []
        for index, contour in enumerate(split_contours(recording)):
            path = SVGPathPen(glyphs)
            box = BoundsPen(glyphs)
            contour.replay(path)
            contour.replay(box)
            result["contours"].append({"index": index, "bounds": box.bounds, "path_y_up": path.getCommands()})
    return result


def inspect_font(args):
    if not args.svg_out and (args.svg_font_coordinates or args.svg_palette is not None or args.svg_viewbox):
        raise ValueError("SVG export options require --svg-out.")
    if args.svg_font_coordinates and (args.svg_palette is not None or args.svg_viewbox):
        raise ValueError("SVG palette and viewBox overrides apply to standalone previews only.")
    if args.svg_viewbox and (not all(math.isfinite(value) for value in args.svg_viewbox)
                            or min(args.svg_viewbox[2:]) <= 0):
        raise ValueError("--svg-viewbox requires finite coordinates and positive width and height.")
    with open_font(args.font) as font:
        axes, coordinates = axis_location(font, args.axis)
        location = coordinates if args.axis else None
        system = font["OS/2"]
        result = {
            "family": font["name"].getBestFamilyName(),
            "upm": font["head"].unitsPerEm,
            "cap_height": getattr(system, "sCapHeight", None),
            "x_height": getattr(system, "sxHeight", None),
            "italic_angle": font["post"].italicAngle if "post" in font else None,
            "missing_ru": "".join(ch for ch in RUSSIAN if ord(ch) not in cmap(font)),
        }
        if "COLR" in font:
            result["color"] = {
                "colr_version": font["COLR"].version,
                "palettes": len(font["CPAL"].palettes) if "CPAL" in font else 0,
            }
        svg_artwork = SVGGlyphs(font["SVG "].docList) if "SVG " in font else None
        if svg_artwork:
            result.setdefault("color", {})["svg_records"] = len(svg_artwork.documents)
        if args.color:
            if "color" not in result:
                raise ValueError("--color requires an OpenType COLR or SVG font.")
            if "CPAL" in font:
                result["color"]["entries"] = [[str(color) for color in palette] for palette in font["CPAL"].palettes]
        if "fvar" in font:
            result["axes"] = [
                {"tag": axis.axisTag, "min": axis.minValue, "default": axis.defaultValue, "max": axis.maxValue}
                for axis in font["fvar"].axes
            ]
        if location:
            result["axis_location"] = location
            for key, reference in (("cap_height", "H"), ("x_height", "x")):
                bounds = glyph_data(font, ord(reference), location=location).get("bounds")
                if bounds:
                    result[key] = otRound(bounds[3])
        if args.target:
            target = chr(codepoint(args.target))
            result["hint"] = reference_hint(target, cmap(font), italic=italic_style(font, coordinates))
            references = result["hint"]["references"]
        if args.axis_review:
            from font_extend.opentype.axis_review import review_axes

            chars = args.chars or (references if args.target else "HOnob")
            result["axis_review"] = review_axes(args.font, axes, coordinates, chars, cmap(font), font.getGlyphOrder())
        if args.shape_review:
            mapping = cmap(font)
            chars = "".join(dict.fromkeys(args.chars or (target if args.target else RUSSIAN)))
            zones = outline_zones(font.getGlyphSet(location=location), mapping, result["upm"])
            italic = italic_style(font, coordinates)
            candidates = "".join(char for char in chars if char in STEM_CANDIDATES)
            profiles = stem_profiles(args.font, font, mapping, location, zones, STEM_REFERENCE_CHARS + candidates)
            stem_checks = {}
            reviewed = []
            unmeasured = []
            follow_up = set()
            for kind, review, refs in (
                ("slant", slant_review, slant_references(profiles)),
                ("thickness", thickness_review, thickness_references(profiles, result["upm"])),
            ):
                checks = [check for char in candidates if (check := review(char, profiles, refs)) is not None]
                measured = {check["char"] for check in checks}
                follow_up.update(check["char"] for check in checks if check["status"] == "review")
                stem_checks[kind] = {"references": refs, "glyphs": checks,
                                     "unmeasured": "".join(char for char in candidates if char not in measured)}
            for char in chars:
                if ord(char) not in mapping:
                    unmeasured.append(char)
                    continue
                bounds = glyph_data(font, ord(char), location=location)["bounds"]
                checks = outline_review(char, bounds, zones, italic)
                if checks:
                    reviewed.append({"char": char, "checks": checks})
                    if any(check["status"] != "aligned" for check in checks):
                        follow_up.add(char)
                else:
                    unmeasured.append(char)
            result["shape_review"] = {
                "zones": zones, "glyphs": reviewed, "unmeasured": "".join(unmeasured),
                **stem_checks,
                "follow_up": "".join(char for char in chars if char in follow_up),
            }
        if args.counter_geometry:
            from font_extend.glyphs.counter_geometry import COUNTER_PPEM, COUNTER_REFERENCES, measure_counters

            mapping = cmap(font)
            chars = args.chars or (target if args.target else "OoФфЮюВвБбЯя")
            guides = {char: COUNTER_REFERENCES[char] for char in chars
                      if char in COUNTER_REFERENCES and ord(COUNTER_REFERENCES[char]) in mapping}
            requested = dict.fromkeys((*chars, *guides.values()))
            result["counter_geometry"] = {
                "resolution_ppem": COUNTER_PPEM,
                "references": guides,
                "glyphs": measure_counters(args.font, font, location, {char: mapping.get(ord(char)) for char in requested}),
                "missing": "".join(char for char in requested if ord(char) not in mapping),
            }
        if args.aperture_geometry:
            from font_extend.glyphs.counter_geometry import APERTURE_REFERENCES, APERTURE_SIDES, COUNTER_PPEM, aperture_samples

            mapping = cmap(font)
            chars = args.chars or (target if args.target else "CcСсЭэЗз")
            guides = {char: APERTURE_REFERENCES[char] for char in chars
                      if char in APERTURE_REFERENCES and ord(APERTURE_REFERENCES[char]) in mapping}
            requested = dict.fromkeys(char for char in (*chars, *guides.values()) if char in APERTURE_SIDES)
            samples = aperture_samples(args.font, font, location, {char: mapping.get(ord(char)) for char in requested})
            result["aperture_geometry"] = {
                "resolution_ppem": COUNTER_PPEM,
                "references": guides,
                "glyphs": {char: geometry for char, (geometry, _) in samples.items()},
                "missing": "".join(char for char in requested if ord(char) not in mapping),
                "unsupported": "".join(dict.fromkeys(char for char in chars if char not in APERTURE_SIDES)),
            }
        if args.chars or args.target or args.contours or args.counters or args.color or args.svg_out or args.section:
            chars = args.chars or (references if args.target else "HOnob")
            result["glyphs"] = [glyph_data(font, ord(char), args.contours, location) for char in dict.fromkeys(chars)]
            if args.section:
                from font_extend.glyphs.glyph_raster import add_outline_sections

                add_outline_sections(args.font, font, result["glyphs"], location, args.section)
            if args.counters:
                axis_values = tuple(location.values()) if location else None
                for entry in result["glyphs"]:
                    if entry["glyph"] is not None:
                        entry["closed_counters"] = {
                            size: count_counters(render_line(args.font, size, entry["char"], axis_values)[0])
                            for size in (24, 64)
                        }
            if args.color and svg_artwork:
                for entry in result["glyphs"]:
                    name = entry["glyph"]
                    entry["svg_color"] = name is not None and svg_artwork.document(font.getGlyphID(name)) is not None
            if args.color and "COLR" in font:
                colors = ColorGlyphs(font)
                outlines = font.getGlyphSet(location=location)
                for entry in result["glyphs"]:
                    name = entry["glyph"]
                    layers = []
                    for layer, palette in colors.solid_layers(name):
                        recording = glyph_recording(outlines, layer)
                        bounds = BoundsPen(outlines)
                        svg = SVGPathPen(outlines)
                        recording.replay(bounds)
                        recording.replay(svg)
                        layers.append({"glyph": layer, "palette": palette, "bounds": bounds.bounds,
                                       "path_y_up": svg.getCommands()})
                    if layers:
                        entry["solid_color_layers"] = layers
                    if name in colors.paints_by_name:
                        root = colors.paints_by_name[name].Paint
                        entry["paint_format"] = otTables.PaintFormat(root.Format).name
                        entry["paint_layers"] = [
                            describe_color_layer(index, node, outlines)
                            for index, node in enumerate(colors.direct_paint_layers(name))
                        ]
            if args.svg_out:
                result["svg_exports"] = export_svg_glyphs(args, font, svg_artwork, result["glyphs"])
        if args.png and args.aperture_geometry and any(geometry["sections"] for geometry, _ in samples.values()):
            from font_extend.proof.aperture_preview import save_aperture_card

            save_aperture_card(args.png, [(char, geometry, mask) for char, (geometry, mask) in samples.items()])
            result["aperture_image"] = str(args.png)
        elif args.png:
            chars = args.chars or "".join(
                char for char in (references if args.target else "HOnob") if ord(char) in cmap(font)
            )
            reference_card(args.font, args.png, font, chars, location,
                           (result["cap_height"] or 0, result["x_height"] or 0),
                           {item["char"]: item.get("sections", ()) for item in result.get("glyphs", ())})
    print(json.dumps(result, ensure_ascii=False, indent=2))


def export_svg_glyphs(args, font, artwork, glyphs):
    if artwork is None:
        raise ValueError("The source font has no OpenType SVG table.")
    palette = None
    upm = font["head"].unitsPerEm
    if not args.svg_font_coordinates and "CPAL" in font:
        index = args.svg_palette if args.svg_palette is not None else 0
        if not 0 <= index < len(font["CPAL"].palettes):
            raise ValueError("Choose an existing zero-based CPAL palette index.")
        palette = font["CPAL"].palettes[index]
    elif args.svg_palette is not None:
        raise ValueError("Choosing a palette requires a CPAL table.")
    drawings = {}
    for entry in glyphs:
        name, char = entry["glyph"], entry["char"]
        gid = font.getGlyphID(name) if name is not None else None
        doc = artwork.document(gid) if gid is not None else None
        if doc is None:
            raise ValueError(f"{char!r} has no SVG artwork in this font.")
        bounds = None
        if not args.svg_font_coordinates:
            if args.axis:
                entry = glyph_data(font, ord(char))
            bounds = entry["bounds"] or (0, -upm / 4, max(entry["width"], upm / 4), upm * 3 / 4)
        path = args.svg_out / f'{entry["code"]}.svg'
        drawings[char] = (path, export_svg(doc.data, gid, upm, bounds, palette, args.svg_viewbox))
    args.svg_out.mkdir(parents=True, exist_ok=True)
    for path, data in drawings.values():
        path.write_text(data, encoding="utf-8")
    return {char: str(path) for char, (path, _) in drawings.items()}


def describe_color_layer(index, node, outlines):
    description = {"index": index, "format": otTables.PaintFormat(node.Format).name}
    if node.Format == otTables.PaintFormat.PaintGlyph:
        recording = glyph_recording(outlines, node.Glyph)
        path, bounds = SVGPathPen(outlines), BoundsPen(outlines)
        recording.replay(path)
        recording.replay(bounds)
        fill = node.Paint
        description.update(glyph=node.Glyph, path_y_up=path.getCommands(), bounds=bounds.bounds,
                           fill=otTables.PaintFormat(fill.Format).name)
        if hasattr(fill, "PaletteIndex"):
            description["palette"] = fill.PaletteIndex
        if hasattr(fill, "ColorLine"):
            coordinates = ("x0", "y0", "x1", "y1", "x2", "y2", "r0", "r1",
                           "centerX", "centerY", "startAngle", "endAngle")
            description["geometry"] = {key: getattr(fill, key) for key in coordinates if hasattr(fill, key)}
            description["extend"] = fill.ColorLine.Extend
            description["stops"] = [
                {"offset": stop.StopOffset, "palette": stop.PaletteIndex, "alpha": stop.Alpha}
                for stop in fill.ColorLine.ColorStop
            ]
    return description


def italic_style(font, location):
    if "ital" in location:
        return bool(location["ital"])
    return bool(location.get("slnt") or font["OS/2"].fsSelection & 1
                or ("post" in font and font["post"].italicAngle))


def glif_text(number, width, draw):
    if not 0 <= width <= 65535:
        raise ValueError("Width must be between 0 and 65535 font units.")
    return writeGlyphToString(glyph_name(number), SimpleNamespace(width=width, unicodes=[number]), draw)


def save_glif(directory, number, width, draw):
    path = directory / f"U+{number:04X}.glif"
    directory.mkdir(parents=True, exist_ok=True)
    path.write_text(glif_text(number, width, draw), encoding="utf-8")
    print(path)


def outline_part(glyphs, source, indices, values):
    if not isinstance(values, (tuple, list)) or len(values) != 6 or not all(
        type(value) in (float, int) and math.isfinite(value) for value in values
    ):
        raise ValueError(f"{source}: transform must have six finite numeric values.")
    transform = Transform(*values)
    determinant = transform.xx * transform.yy - transform.xy * transform.yx
    if not math.isfinite(determinant) or not determinant:
        raise ValueError(f"{source}: outline transform must be invertible.")
    contours = list(split_contours(glyph_recording(glyphs, source)))
    if not isinstance(indices, (list, tuple)) or any(
        type(index) is not int or not 0 <= index < len(contours) for index in indices
    ):
        raise ValueError(f"{source} has {len(contours)} contours. Indices start at 0.")
    selected = [contours[index] for index in dict.fromkeys(indices)] if indices else contours
    if not selected:
        raise ValueError(f"{source}: no contours to copy.")
    return selected, transform, determinant < 0


def draw_parts(pen, parts):
    segments = SegmentToPointPen(pen)
    for selected, transform, reversed_contours in parts:
        output = ReverseContourPen(segments) if reversed_contours else segments
        transformed = TransformPen(output, transform)
        for contour in selected:
            contour.replay(transformed)


def copy_glyph(args):
    number = codepoint(args.char)
    with open_font(args.font) as font:
        source = cmap(font).get(codepoint(args.reference))
        if source is None or number in cmap(font):
            raise ValueError("The source character must exist and the target must be missing.")
        source_width = font["hmtx"][source][0]
        width = source_width if args.width is None else args.width
        if not (args.transform or args.mirror_x or args.contour):
            save_glif(args.glyphs, number, width, lambda pen: pen.addComponent(source, (1, 0, 0, 1, 0, 0)))
            return
        transform = args.transform or ((-1, 0, 0, 1, source_width, 0) if args.mirror_x else (1, 0, 0, 1, 0, 0))
        part = outline_part(font.getGlyphSet(), source, args.contour or [], transform)
        save_glif(args.glyphs, number, width, lambda pen: draw_parts(pen, [part]))


def custom_accent_base(char, font, mapping, edits):
    base = {"Ё": "Е", "ё": "е"}.get(char)
    if base is None:
        return False
    number = ord(base)
    latin = mapping.get(ord(STARTER_DONORS[base]))
    if number in edits:
        data, recording = edits[number]
        return not latin or exact_component(recording) != latin or data.width != font["hmtx"][latin][0]
    return number in mapping and mapping[number] != latin


def seed_glyphs(args):
    chars = "".join(dict.fromkeys(unicodedata.normalize("NFC", args.chars)))
    if not chars or any(char not in RUSSIAN for char in chars):
        raise ValueError("Choose Russian letters for --chars.")
    copied, existing_edits, remaining = [], [], []
    with open_font(args.font) as font:
        mapping = cmap(font)
        occupied = set().union(*(table.keys() for table in unicode_tables(font).values()))
        edited = read_patches(args.glyphs, font) if any(args.glyphs.glob("*.glif")) else {}
        _, defaults = axis_location(font, [])
        italic = italic_style(font, defaults)
        for char in chars:
            number = ord(char)
            if number in occupied:
                continue
            if number in edited:
                existing_edits.append(char)
                continue
            donor = STARTER_DONORS.get(char)
            if donor is None or ord(donor) not in mapping or custom_accent_base(char, font, mapping, edited):
                remaining.append(char)
                continue
            source = mapping[ord(donor)]
            width = font["hmtx"][source][0]
            drawing = glif_text(number, width, lambda pen: pen.addComponent(source, (1, 0, 0, 1, 0, 0)))
            path = args.glyphs / f"U+{number:04X}.glif"
            args.glyphs.mkdir(parents=True, exist_ok=True)
            try:
                with TemporaryDirectory(dir=args.glyphs) as work:
                    staged = Path(work) / path.name
                    staged.write_text(drawing, encoding="utf-8")
                    # Windows rename refuses to overwrite an edit and also works on FAT and exFAT.
                    if sys.platform == "win32":
                        staged.rename(path)
                    else:
                        path.hardlink_to(staged)
            except FileExistsError:
                existing_edits.append(char)
                continue
            copied.append({"char": char, "donor": donor, "path": str(path), "width": width})
        available = set(mapping) | edited.keys() | {ord(row["char"]) for row in copied}
        system = font["OS/2"]
        report = {"upm": font["head"].unitsPerEm, "italic": italic,
                  "italic_angle": font["post"].italicAngle if "post" in font else None,
                  "cap_height": getattr(system, "sCapHeight", None), "x_height": getattr(system, "sxHeight", None),
                  "present": "".join(char for char in chars if ord(char) in occupied),
                  "preserved_edits": "".join(existing_edits), "copied": copied,
                  "remaining": "".join(remaining),
                  "hints": [reference_hint(char, available, italic=italic) for char in remaining]}
    print(json.dumps(report, ensure_ascii=False))


class ClosedOutline(RecordingPen):
    def endPath(self):
        raise ValueError("Close every outline with Z.")


def path_recording(path):
    outline = ClosedOutline()
    parse_path(path, outline)
    if not outline.value:
        raise ValueError("The path must contain at least one contour.")
    points = RecordingPointPen()
    outline.replay(SegmentToPointPen(points))
    return points


def draw_glyph(args):
    path = args.path if args.path_file is None else args.path_file.read_text(encoding="utf-8").strip()
    save_glif(args.glyphs, codepoint(args.char), args.width, path_recording(path).replay)


def outline_layer_masters(font, char, drawing, masters):
    if not isinstance(masters, list) or (masters and (drawing is None or "fvar" not in font)):
        raise ValueError(f"{char}: color layer masters require a variable font and a default layer path.")
    seen = {()}
    result = []
    for spec in masters:
        if (not isinstance(spec, dict) or set(spec) != {"location", "path"} or not isinstance(spec["path"], str)
                or not isinstance(spec["location"], dict)
                or not all(type(value) in (float, int) for value in spec["location"].values())):
            raise ValueError(f"{char}: a layer master needs a numeric axis location and a closed path.")
        _, values = axis_location(font, [f"{tag}={value}" for tag, value in spec["location"].items()])
        location = normalized_master(font, values)
        key = tuple(sorted(location.items()))
        if key in seen:
            raise ValueError(f"{char}: duplicate or default layer master location {spec['location']}.")
        seen.add(key)
        result.append((location, path_recording(spec["path"])))
    return result


def read_color_layers(path, font, targets):
    if "COLR" not in font or "CPAL" not in font:
        raise ValueError("Authoring color layers requires source COLR and CPAL tables.")
    colors = ColorGlyphs(font)
    if "fvar" in font and colors.table.Version < 1:
        raise ValueError("Variable colored outlines require COLRv1.")
    if "CFF " in font and hasattr(cff_top(font), "ROS"):
        raise ValueError("Drawn color layers do not yet support CID-keyed outlines.")
    recipes = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(recipes, dict) or not recipes:
        raise ValueError(f"{path}: expected an object mapping new characters to ordered layers.")
    result = {}
    entries = font["CPAL"].numPaletteEntries
    names = cmap(font)
    for char, layers in recipes.items():
        number = codepoint(char)
        if number not in targets or number in result or not isinstance(layers, list) or not layers:
            raise ValueError(f"{char}: expected one nonempty list of layers for a newly added character.")
        compiled = []
        for layer in layers:
            if (not isinstance(layer, dict) or layer.keys() - {"palette", "paint_from", "path", "masters"}
                    or ("palette" in layer) == ("paint_from" in layer)):
                raise ValueError(f"{char}: each layer needs one of palette or paint_from.")
            if "palette" in layer:
                fill = layer["palette"]
                if type(fill) is not int or (not 0 <= fill < entries and fill != 65535):
                    raise ValueError(f"{char}: choose a palette entry from 0 to {entries-1} or 65535 for foreground.")
            else:
                ref = layer["paint_from"]
                if (colors.table.Version < 1 or not isinstance(ref, dict) or set(ref) != {"glyph", "layer"}
                        or not isinstance(ref["glyph"], str) or type(ref["layer"]) is not int):
                    raise ValueError(f"{char}: paint_from needs a COLRv1 source character and a zero-based layer.")
                source = names.get(codepoint(ref["glyph"]))
                if source is None:
                    raise ValueError(f"{char}: paint donor {ref['glyph']!r} is missing from the source.")
                fill = colors.donor_fill(source, ref["layer"])
            if "path" in layer and not isinstance(layer["path"], str):
                raise ValueError(f"{char}: the layer path must be a closed SVG path string.")
            drawing = path_recording(layer["path"]) if "path" in layer else None
            masters = outline_layer_masters(font, char, drawing, layer.get("masters", []))
            compiled.append((fill, drawing, masters))
        result[number] = compiled
    return result


def read_patches(directory, font):
    patches = {}
    mapped = set().union(*(table.keys() for table in unicode_tables(font).values()))
    for path in sorted(directory.glob("*.glif")):
        data = SimpleNamespace(width=0, source_path=path)
        pen = RecordingPointPen()
        readGlyphFromString(path.read_text(encoding="utf-8"), data, pen)
        if len(getattr(data, "unicodes", [])) != 1:
            raise ValueError(f"{path}: expected exactly one Unicode character.")
        number = codepoint(f"U+{data.unicodes[0]:X}")
        if number in mapped or number in patches:
            raise ValueError(f"{path}: existing character or duplicate patch.")
        if data.name != glyph_name(number):
            raise ValueError(f"{path}: expected glyph name {glyph_name(number)}.")
        if not 0 <= data.width <= 65535 or data.width != int(data.width):
            raise ValueError(f"{path}: invalid advance width.")
        if any(op == "addPoint" and args[1] == "move" for op, args, _ in pen.value):
            raise ValueError(f"{path}: open contours are unsupported.")
        patches[number] = (data, pen)
    if not patches:
        raise ValueError(f"No GLIF files in {directory}.")
    return patches


def read_svg_glyphs(directory, targets):
    drawings = {}
    for path in sorted(directory.glob("*.svg")):
        try:
            target = codepoint(path.stem)
            if target not in targets or target in drawings:
                raise ValueError("An SVG file must name a unique new glyph with a matching GLIF.")
            drawings[target] = SVGArtwork(path.read_text(encoding="utf-8"))
        except ValueError as error:
            raise ValueError(f"{path}: {error}") from error
    if not drawings:
        raise ValueError(f"No SVG drawings in {directory}.")
    return drawings


def outline_tag(font):
    return next(tag for tag in ("glyf", "CFF ", "CFF2") if tag in font)


def cff_top(font):
    return font[outline_tag(font)].cff.topDictIndex[0]


def cff_private_for_glyph(font, top, number, recording):
    dictionaries = getattr(top, "FDArray", None)
    if dictionaries is None:
        return top.Private, None
    if len({tuple(getattr(item, "FontMatrix", None) or ()) for item in dictionaries}) != 1:
        raise ValueError("Editing this CFF font requires matching FontMatrix values across font dictionaries.")
    selector = getattr(top, "FDSelect", None)
    if selector is None:
        if len(dictionaries) != 1:
            raise ValueError("Multiple font dictionaries require FDSelect.")
        return dictionaries[0].Private, None
    names = [args[0] for op, args, _ in recording.value if op == "addComponent"]
    reference = "H" if chr(number).isupper() else "n"
    fallback = cmap(font).get(ord(reference))
    if fallback:
        names.append(fallback)
    index = selector[font.getGlyphID(names[0])] if names else 0
    return dictionaries[index].Private, index


def true_type_outline(font, name, recording):
    pen = TTGlyphPointPen(font.getGlyphSet())
    contains_cubics = any(op == "addPoint" and args[1] == "curve" for op, args, _ in recording.value)
    recording.replay(Cu2QuPointPen(pen, max_err=1) if contains_cubics else pen)
    glyph = pen.glyph()
    if glyph.numberOfContours == 0:
        raise ValueError(f"{name}: empty outline.")
    glyf = font["glyf"]
    if glyph.isComposite():
        # The normal fast path may recalculate the source components too.
        coordinates, _, _ = glyph.getCoordinates(glyf, round=otRound)
        glyph.xMin, glyph.yMin, glyph.xMax, glyph.yMax = coordinates.calcIntBounds()
    else:
        glyph.recalcBounds(glyf)
    return glyph


def append_outline(font, number, name, width, recording):
    if "glyf" in font:
        glyph = true_type_outline(font, name, recording)
        font["glyf"][name] = glyph
        return glyph.xMin, glyph.yMax
    outline, selection, bounds = cff_outline(font, number, name, width, recording)
    append_charstring(font, name, outline, selection)
    return otRound(bounds[0]), otRound(bounds[3])


def cff_outline(font, number, name, width, recording):
    glyph_set = font.getGlyphSet()
    top = cff_top(font)
    is_cff2 = "CFF2" in font
    private, selection = cff_private_for_glyph(font, top, number, recording)
    cff_width = None if is_cff2 or width == private.defaultWidthX else width - private.nominalWidthX
    pen = T2CharStringPen(cff_width, glyph_set, roundTolerance=0, CFF2=is_cff2)
    recording.replay(PointToSegmentPen(pen))
    charstrings = top.CharStrings
    outline = pen.getCharString(private, charstrings.globalSubrs)
    bounds = outline.calcBounds(glyph_set)
    if bounds is None:
        raise ValueError(f"{name}: empty outline.")
    return outline, selection, bounds


def append_charstring(font, name, outline, selection):
    top = cff_top(font)
    charstrings = top.CharStrings
    order = [*font.getGlyphOrder(), name]
    if charstrings.charStringsAreIndexed:
        index = charstrings.charStringsIndex
        charstrings.charStrings[name] = len(index)
        index.append(outline)
    else:
        charstrings.charStrings[name] = outline
    if selection is not None:
        outline.fdSelectIndex = selection
        top.FDSelect.gidArray.append(selection)
    top.charset = order
    font.setGlyphOrder(order)


def append_variable_copy(font, name, width, reference):
    advance, left = font["hmtx"][reference]
    if width == advance:
        # A true duplicate retains hint instructions and component topology.
        span = None
    elif "glyf" in font:
        source = font["glyf"][reference]
        span = source.xMax - source.xMin if source.numberOfContours else None
    else:
        glyphs = font.getGlyphSet()
        pen = BoundsPen(glyphs)
        glyphs[reference].draw(pen)
        span = math.ceil(pen.bounds[2]) - math.floor(pen.bounds[0]) if pen.bounds else None
    reuse_variations(font, reference, name)
    if "glyf" in font:
        font["glyf"][name] = deepcopy(font["glyf"][reference])
    else:
        top = cff_top(font)
        selector = getattr(top, "FDSelect", None)
        selection = selector[font.getGlyphID(reference)] if selector is not None else None
        append_charstring(font, name, copy(top.CharStrings[reference]), selection)
    font["hmtx"][name] = (width, left)
    if "vmtx" in font:
        font["vmtx"][name] = font["vmtx"][reference]
    header = font["hhea"]
    header.advanceWidthMax = max(header.advanceWidthMax, width)
    if span is not None:
        header.minRightSideBearing = min(header.minRightSideBearing, width - left - span)


def vertical_templates(font):
    if "vmtx" not in font:
        return {}
    glyphs = font.getGlyphSet()
    mapping = cmap(font)
    inherited_origin = font["VORG"].defaultVertOriginY if "VORG" in font else None
    result = {}
    for reference in ("H", "n"):
        name = mapping.get(ord(reference))
        advance = font["head"].unitsPerEm
        origin = font["hhea"].ascent
        if name:
            pen = BoundsPen(glyphs)
            glyphs[name].draw(pen)
            if pen.bounds:
                advance, top_bearing = font["vmtx"][name]
                origin = otRound(pen.bounds[3]) + top_bearing
        result[reference] = (advance, origin if inherited_origin is None else inherited_origin)
    return result


def cff_storage_names(font, patches):
    if "CFF " not in font:
        return {}
    top = cff_top(font)
    if not hasattr(top, "ROS"):
        return {}
    occupied = {int(name[3:]) for name in font.getGlyphOrder() if name.startswith("cid") and name[3:].isdigit()}
    free = (number for number in range(1, 65536) if number not in occupied)
    indices = {data.name: next(free) for data, _ in patches.values()}
    top.CIDCount = max(top.CIDCount, max(indices.values()) + 1)
    return {name: f"cid{number:05d}" for name, number in indices.items()}


def storage_names(font, patches, existing):
    aliases = cff_storage_names(font, patches)
    if aliases:
        return aliases
    for data, _ in patches.values():
        if data.name in existing:
            name = data.name + ".added"
            index = 2
            while name in existing:
                name = f"{data.name}.added{index}"
                index += 1
            aliases[data.name] = name
    return aliases


def stored_components(recording, aliases):
    if not aliases:
        return recording
    result = RecordingPointPen()
    result.value = [
        (op, (aliases.get(args[0], args[0]), *args[1:]) if op == "addComponent" else args, kwargs)
        for op, args, kwargs in recording.value
    ]
    return result


def read_masters(font, path, defaults):
    if "fvar" not in font or ("glyf" not in font and "CFF2" not in font):
        raise ValueError("Drawn masters require a variable TrueType or CFF2 source.")
    entries = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(entries, list) or not entries:
        raise ValueError("Provide a nonempty JSON list of {location, glyphs} masters.")
    result = {}
    seen = {()}
    for spec in entries:
        if not isinstance(spec, dict) or set(spec) != {"location", "glyphs"} or not isinstance(spec["location"], dict):
            raise ValueError("Each master needs a location object and a glyphs path.")
        if not isinstance(spec["glyphs"], str) or not all(type(value) in (int, float) for value in spec["location"].values()):
            raise ValueError("Master locations use numeric axis values and glyphs uses a path string.")
        _, values = axis_location(font, [f"{tag}={value}" for tag, value in spec["location"].items()])
        location = normalized_master(font, values)
        key = tuple(sorted(location.items()))
        if key in seen:
            raise ValueError(f"Duplicate or default normalized master location: {spec['location']}.")
        seen.add(key)
        directory = path.parent / spec["glyphs"]
        for number, (data, drawing) in read_patches(directory, font).items():
            if number not in defaults:
                raise ValueError(f"{directory}: {chr(number)!r} needs a default GLIF.")
            data.master_location = values
            result.setdefault(number, []).append((location, data, drawing))
    return result


def append_master_patch(font, number, name, patch, masters, vertical):
    rows = [({}, *patch), *masters]
    if any(op == "addComponent" for _, _, draw in rows for op, _, _ in draw.value):
        raise ValueError(f"{name}: drawn masters must contain contours. Use copy for single-source reuse.")
    locations = [location for location, _, _ in rows]
    widths = [int(glyph.width) for _, glyph, _ in rows]
    drawings = [drawing for _, _, drawing in rows]
    template = vertical.get("H" if chr(number).isupper() else "n")
    append_drawn_masters(font, number, name, locations, drawings, widths, template)


def add_patches(font, patches, masters=None, authored_colors=None, authored_svg=None):
    available = set(font.getGlyphOrder())
    if len(available) + len(patches) > 65535:
        raise ValueError("Adding these glyphs exceeds the OpenType limit of 65535 glyphs.")
    aliases = storage_names(font, patches, available)
    # A component whose name already exists continues to refer to the source.
    component_aliases = {source: name for source, name in aliases.items() if source not in available}
    colors = ColorGlyphs(font) if "COLR" in font else None
    authored_svg = authored_svg or {}
    has_svg = "SVG " in font or bool(authored_svg)
    color_copies = {}
    svg_requests = {}
    variable = "fvar" in font
    authored = masters or {}
    vertical = vertical_templates(font) if not variable or authored else {}
    while patches:
        ready = [
            number for number, (_, recording) in patches.items()
            if all(op != "addComponent" or args[0] in available for op, args, _ in recording.value)
        ]
        if not ready:
            raise ValueError("Unresolved or circular GLIF components: " + "".join(map(chr, patches)))
        for number in ready:
            data, recording = patches.pop(number)
            width = int(data.width)
            name = aliases.get(data.name, data.name)
            if number in authored:
                append_master_patch(font, number, name, (data, recording), authored[number], vertical)
            elif variable:
                append_variable_copy(font, name, width, donor_name(font, data.name, recording))
            else:
                left, top = append_outline(font, number, name, width, stored_components(recording, component_aliases))
                font["hmtx"][name] = (width, left)
                if vertical:
                    advance, origin = vertical["H" if chr(number).isupper() else "n"]
                    font["vmtx"][name] = (advance, origin - top)
            if (colors or has_svg) and number not in (authored_colors or {}):
                source = exact_component(recording)
                source = component_aliases.get(source, source)
                if colors and colors.copy(source, name):
                    color_copies[chr(number)] = source
                if has_svg and source and number not in authored_svg:
                    svg_requests[name] = (number, source)
            tables = [
                table for table in font["cmap"].tables
                if table.isUnicode() and (table.format in (12, 13) or table.format == 4 and number < 0xFFFF)
            ]
            if not tables or any(table.format == 13 for table in tables):
                raise ValueError(f"{data.name}: no supported Unicode cmap for this character.")
            for table in tables:
                table.cmap[number] = name
            available.add(name)
            available.add(data.name)
    if "glyf" in font:
        # glyf appends to the order in place. Invalidate TTFont's reverse map.
        font.setGlyphOrder(font.getGlyphOrder())
    if color_copies:
        font["COLR"].table = colors.table
    if svg_requests or authored_svg:
        color_copies.update(add_svg_drawings(font, svg_requests, authored_svg))
    return color_copies


def add_svg_drawings(font, requests, drawings):
    original = font["SVG "].docList if "SVG " in font else []
    requests = {font.getGlyphID(name): (number, source) for name, (number, source) in requests.items()}
    copied = {gid: font.getGlyphID(source) for gid, (_, source) in requests.items()}
    mapping = cmap(font)
    authored = {font.getGlyphID(mapping[number]): artwork for number, artwork in drawings.items()}
    documents = new_svg_documents(original, copied, authored)
    if documents:
        if "SVG " not in font:
            font["SVG "] = newTable("SVG ")
        font["SVG "].docList = [*original, *documents]
    return {chr(requests[gid][0]): requests[gid][1]
            for doc in documents for gid in range(doc.startGlyphID, doc.endGlyphID + 1) if gid in requests}


def append_drawn_masters(font, number, name, locations, drawings, widths, vertical):
    if "glyf" in font:
        shapes = [true_type_outline(font, name, drawing) for drawing in drawings]
        append_master_glyph(font, name, locations, shapes, widths, vertical)
    else:
        top = cff_top(font)
        private, selection = cff_private_for_glyph(font, top, number, drawings[0])
        outline = cff2_master_glyph(font, top, private, name, locations, drawings, widths, vertical)
        append_charstring(font, name, outline, selection)


def append_authored_layers(font, recipes):
    count = sum(recording is not None for layers in recipes.values() for _, recording, _ in layers)
    if len(font.getGlyphOrder()) + count > 65535:
        raise ValueError("Adding these shapes exceeds the OpenType limit of 65535 glyphs.")
    colors = ColorGlyphs(font)
    mapping = cmap(font)
    names = set(font.getGlyphOrder())
    vertical = vertical_templates(font)
    variable = "fvar" in font
    for number, layers in recipes.items():
        base = mapping[number]
        width = font["hmtx"][base][0]
        records = []
        template = vertical.get("H" if chr(number).isupper() else "n")
        for index, (fill, recording, masters) in enumerate(layers):
            name = base
            if recording is not None:
                name = f"{base}.colr{index}"
                while name in names:
                    name += ".layer"
                names.add(name)
                if variable:
                    locations, drawings = zip(({}, recording), *masters)
                    append_drawn_masters(font, number, name, locations, drawings, [width] * len(locations), template)
                else:
                    left, top = append_outline(font, number, name, width, recording)
                    font["hmtx"][name] = (width, left)
                    if template:
                        advance, origin = template
                        font["vmtx"][name] = (advance, origin-top)
            records.append((name, fill))
        if variable or any(not isinstance(fill, int) for _, fill in records):
            colors.author_paints(base, records)
        else:
            colors.author(base, records)
    font.setGlyphOrder(font.getGlyphOrder())
    colors.sort_bases(font)
    font["COLR"].table = colors.table


def device_glyphs(font, added, old_names):
    entries = list(added.items())
    if "COLR" in font:
        colors = ColorGlyphs(font)
        used = set(added.values()) | set(old_names)
        for number, name in added.items():
            for layer, _ in colors.solid_layers(name):
                if layer not in used:
                    entries.append((number, layer))
                    used.add(layer)
    return entries


def matches_layer_outline(font, number, name, width, recording):
    if "glyf" in font:
        glyf = font["glyf"]
        expected = true_type_outline(font, name, recording)
        same = expected.compile(glyf, recalcBBoxes=False) == glyf[name].compile(glyf, recalcBBoxes=False)
        left = expected.xMin
    else:
        expected, _, bounds = cff_outline(font, number, name, width, recording)
        expected.compile(isCFF2="CFF2" in font)
        same = expected.bytecode == cff_top(font).CharStrings[name].bytecode
        left = otRound(bounds[0])
    return same and font["hmtx"][name] == (width, left)


def verify_authored_layers(candidate, recipes, original_names, patches, errors):
    authored = {}
    if "COLR" not in candidate:
        return authored
    colors = ColorGlyphs(candidate)
    mapping = cmap(candidate)
    encoded = {name for table in unicode_tables(candidate).values() for name in table.values()}
    for number, layers in recipes.items():
        base = mapping[number]
        patch = patches.get(number)
        width = int(patch[0].width) if patch else candidate["hmtx"][base][0]
        if base in colors.paints_by_name:
            errors.append(f"{chr(number)}: a COLRv1 paint overrides the requested solid layers.")
        actual = colors.solid_layers(base)
        if len(actual) != len(layers):
            errors.append(f"{chr(number)}: expected {len(layers)} authored COLR layers, got {len(actual)}.")
            continue
        authored[base] = []
        for index, ((palette, recording, _), (name, actual_palette)) in enumerate(zip(layers, actual)):
            described = f"{chr(number)} layer {index+1}"
            authored[base].append((name, palette))
            if palette != actual_palette:
                errors.append(f"{described}: expected palette entry {palette}, got {actual_palette}.")
            if recording is None:
                if name != base:
                    errors.append(f"{described}: expected the base outline.")
                    continue
                if not patch:
                    continue
                recording = patch[1]
            elif name in original_names or name in encoded:
                errors.append(f"{described}: expected its own unencoded outline.")
                continue
            if not matches_layer_outline(candidate, number, name, width, recording):
                errors.append(f"{described}: outline or placement differs from the requested path.")
    return authored


def compose(args):
    number = codepoint(args.char)
    entries = json.loads(args.parts.read_text(encoding="utf-8"))
    if not isinstance(entries, list) or not entries:
        raise ValueError("Provide a nonempty JSON list of glyph parts.")
    requested = []
    for entry in entries:
        if not isinstance(entry, dict) or set(entry) - {"glyph", "contours", "transform"} or not isinstance(
            entry.get("glyph"), str
        ):
            raise ValueError("Each part needs glyph and may have contours and transform.")
        reference = codepoint(entry["glyph"])
        if reference == number:
            raise ValueError("A composed glyph cannot reference itself.")
        requested.append(reference)
    with open_font(args.font) as font:
        if "fvar" in font:
            raise ValueError("Freeze the source before composing glyphs.")
        mapping = cmap(font)
        if number in mapping:
            raise ValueError("Composition can only create or update a new glyph.")
        if any(reference not in mapping for reference in requested):
            add_patches(font, read_patches(args.glyphs, font))
            mapping = cmap(font)
        glyphs = font.getGlyphSet()
        parts = []
        for reference, entry in zip(requested, entries):
            name = mapping.get(reference)
            if name is None:
                raise ValueError(f"Unknown source glyph {chr(reference)!r}.")
            parts.append(outline_part(
                glyphs, name, entry.get("contours", []), entry.get("transform", (1, 0, 0, 1, 0, 0)),
            ))
        save_glif(args.glyphs, number, args.width, lambda pen: draw_parts(pen, parts))


def edit_bearings(args):
    number = codepoint(args.char)
    with open_font(args.font) as font:
        if "fvar" in font:
            raise ValueError("Freeze the source before measuring sidebearings.")
        patches = read_patches(args.glyphs, font)
        if number not in patches:
            raise ValueError(f"{chr(number)!r} must have an editable GLIF in {args.glyphs}.")
        data, recording = patches[number]
        add_patches(font, patches)
        name = cmap(font)[number]
        glyphs = font.getGlyphSet()
        pen = BoundsPen(glyphs)
        glyphs[name].draw(pen)
        if pen.bounds is None:
            raise ValueError(f"{data.name}: empty outline.")
        width, left = font["hmtx"][name]
        span = otRound(pen.bounds[2]) - otRound(pen.bounds[0])
        right = width - left - span
        was = {"left": left, "right": right, "width": width}
        left = left if args.left is None else args.left
        right = right if args.right is None else args.right
        width = left + span + right
        if not -32768 <= left <= 32767 or not 0 <= width <= 65535:
            raise ValueError("The desired bearings produce invalid OpenType metrics.")
        if "glyf" in font and left + span > 32767:
            raise ValueError("The shifted outline exceeds TrueType coordinate limits.")
    desired = {"left": left, "right": right, "width": width}
    if desired != was:
        delta = left - was["left"]
        for item in [*getattr(data, "anchors", []), *getattr(data, "guidelines", [])]:
            if "x" in item:
                item["x"] += delta
        data.width = width
        transformation = (1, 0, 0, 1, delta, 0)

        def draw(output):
            recording.replay(TransformPointPen(output, transformation))

        path = data.source_path
        with TemporaryDirectory(dir=path.parent) as temp:
            temporary = Path(temp) / path.name
            temporary.write_text(writeGlyphToString(data.name, data, draw), encoding="utf-8")
            temporary.replace(path)
    return {"glyph": chr(number), "glif": str(data.source_path), "before": was, "after": desired}


def bearings(args):
    print(json.dumps(edit_bearings(args), ensure_ascii=False))


def bearing_trial(args):
    from font_extend.proof.bearing_trial import BearingVariant, compare_variants, trial_specimens

    char = chr(codepoint(args.char))
    specimens, sizes, lines = trial_specimens(args, char)
    alternatives = list(dict.fromkeys(unicodedata.normalize("NFC", pair) for pair in args.compare_pair))
    deltas = [delta for delta in dict.fromkeys(args.delta) if delta]
    if args.output.suffix.lower() != ".html":
        raise ValueError("The bearing trial output must be an .html path.")
    if alternatives and not deltas:
        raise ValueError("Provide a nonzero delta to compare bearings with kerning.")
    inputs = (args.font, args.kerning, args.color_layers, args.text_file)
    output_paths = (args.output.resolve(), args.output.with_suffix(".json").resolve())
    if any(path and path.resolve() in output_paths for path in inputs):
        raise ValueError("Use trial report paths distinct from the input files.")
    with open_font(args.font) as font:
        suffix = ".otf" if font.sfntVersion == "OTTO" else ".ttf"
        if alternatives:
            patches = read_patches(args.glyphs, font)
            available = cmap(font).keys() | patches.keys()
            direction = 0 if args.side == "right" else 1
            alphabet = set(specimens["pairs"][1].alphabet)
            for pair in alternatives:
                validate_kerning_pair(pair, available, patches, "--compare-pair")
                if pair[direction] != char or not set(pair) <= alphabet:
                    raise ValueError(f"{pair!r}: use the chosen side of {char!r} and letters from --alphabet.")
            baseline = read_kerning(args.kerning, font, patches) if args.kerning else {}
    recipe_by_delta = {delta: trial_kerning_rules(baseline, alternatives, delta) for delta in deltas} if alternatives else {}
    initial = edit_bearings(SimpleNamespace(font=args.font, glyphs=args.glyphs, char=char, left=None, right=None))["before"]
    trials = [("baseline", 0)]
    for delta in deltas:
        trials.append(("bearing", delta))
        if alternatives:
            trials.append(("kerning", delta))
    variants = []
    with TemporaryDirectory(prefix="font-extend-bearing-") as work:
        work = Path(work)
        paths = sorted(args.glyphs.glob("*.glif"))
        for index, (kind, delta) in enumerate(trials):
            root = work / str(index)
            root.mkdir()
            metrics, glyphs, kerning, rules = initial, args.glyphs, args.kerning, None
            if kind == "bearing":
                glyphs = root
                for source in paths:
                    copyfile(source, root / source.name)
                fields = {"left": None, "right": None}
                fields[args.side] = initial[args.side] + delta
                metrics = edit_bearings(SimpleNamespace(font=args.font, glyphs=glyphs, char=char, **fields))["after"]
            elif kind == "kerning":
                rules = recipe_by_delta[delta]
                kerning = root / "kerning.json" if rules else None
                if kerning:
                    kerning.write_text(json.dumps(rules, ensure_ascii=False), encoding="utf-8")
            output = root / f"specimen{suffix}"
            build_font(SimpleNamespace(font=args.font, glyphs=glyphs, output=output, family=args.family,
                                       masters=None, kerning=kerning, color_layers=args.color_layers,
                                       svg_glyphs=args.svg_glyphs))
            variants.append(BearingVariant(kind, delta, metrics, output, rules))
        compare_variants(args.output, char, args.side, variants, specimens, sizes, lines, args.palette, args.svg, alternatives)


def trial_drawings(requests, number):
    choices = {"Исходный": None}
    for request in requests:
        label, separator, path = request.partition("=")
        label = label.strip()
        if label == "Исходный":
            raise ValueError("The label 'Исходный' is reserved for the drawing in the GLIF directory.")
        if not separator or not label or not path or label in choices:
            raise ValueError("Each --variant must use a distinct name and a GLIF path, as NAME=FILE.")
        data = SimpleNamespace()
        drawing = Path(path).read_text(encoding="utf-8")
        readGlyphFromString(drawing, data)
        if getattr(data, "unicodes", []) != [number] or data.name != glyph_name(number):
            raise ValueError(f"{path}: variant GLIF must use {glyph_name(number)} for {chr(number)!r}.")
        choices[label] = drawing
    return choices


def counter_variants(args):
    from functools import partial

    from font_extend.glyphs.counter_geometry import COUNTER_DETAIL_PPEM, counter_masks
    from font_extend.glyphs.counter_variants import (
        editable_counters, intermediate_counter_locations, overlap_outline, point_paths, scale_counters,
        scale_overlapping_counters, track_overlapping_counters, verify_counter_change, verify_overlap_scale,
    )

    number = codepoint(args.char)
    char = chr(number)
    requested = set(args.counter)
    scales = {}
    for spec in args.scale:
        try:
            horizontal, vertical = map(float, spec.split(","))
        except ValueError:
            raise ValueError(f"{spec!r}: use two factors as X,Y.") from None
        if not all(math.isfinite(factor) and factor > 0 for factor in (horizontal, vertical)):
            raise ValueError("Counter scales must be finite and positive.")
        if (horizontal, vertical) == (1, 1):
            raise ValueError("At least one scale factor must differ from 1.")
        scales[horizontal, vertical] = None
    if args.output.exists() or args.output.is_symlink():
        raise ValueError("Choose a new directory for the counter variants.")

    with open_font(args.font) as font:
        patches = read_patches(args.glyphs, font)
        if number not in patches:
            raise ValueError(f"{char!r} must have an editable GLIF in {args.glyphs}.")
        masters = read_masters(font, args.masters, patches) if args.masters else {}
        variable = "fvar" in font
        if variable and number not in masters:
            raise ValueError("Provide authored drawing masters for this glyph or freeze the source.")
        suffix = ".otf" if font.sfntVersion == "OTTO" else ".ttf"
        _, defaults = axis_location(font, [])
        drawings = [(defaults, *patches[number]),
                    *((data.master_location, data, pen) for _, data, pen in masters.get(number, []))]

    args.output.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix="font-extend-counter-", dir=args.output.parent) as work:
        root = Path(work)
        stage = root / "variants"
        stage.mkdir()
        baseline = root / f"baseline{suffix}"
        options = SimpleNamespace(font=args.font, glyphs=args.glyphs, output=baseline, family="Counter Variants",
                                  masters=args.masters, kerning=None, color_layers=None, svg_glyphs=None)
        build_font(options)
        probes = []
        with open_font(baseline) as font:
            glyph = cmap(font)[number]

            def sample(location, drawing=None):
                glyphs = font.getGlyphSet(location=location or None)
                bounds = BoundsPen(glyphs)
                glyphs[glyph].draw(bounds)
                mask = counter_masks(baseline, font, location, {char: glyph})[char]
                if drawing is None:
                    drawing = DecomposingRecordingPointPen(glyphs)
                    glyphs[glyph].drawPoints(drawing)
                paths = point_paths(drawing)
                return paths, bounds.bounds, mask, editable_counters(paths, mask)

            first = sample(defaults, drawings[0][2])
            default_paths, _, default_mask, matches = first
            decomposed = False
            if not default_mask.spaces:
                raise ValueError(f"{char!r} has no closed counters in the default drawing.")
            if not all(1 <= index <= len(default_mask.spaces) for index in requested):
                raise ValueError(f"Choose counters from 1 to {len(default_mask.spaces)}.")
            if not requested <= matches.keys() and not variable and any(
                path.value[0][0] == "addComponent" for path in default_paths
            ):
                first = sample(defaults)
                matches = first[3]
                decomposed = True
            indices = {matches[index][0] for index in requested if index in matches}
            locations = [location for location, _, _ in drawings]
            samples = [(defaults, first),
                       *((location, sample(location, pen)) for location, _, pen in drawings[1:]),
                       *((location, sample(location)) for location in intermediate_counter_locations(locations))]
            # Authored contour indices stay stable even when counters change their visual order.
            mapped = [{space: entry for space, entry in result[3].items() if entry[0] in indices}
                      for _, result in samples]
            overlaps = len(indices) != len(requested) or any(
                len(selected) != len(requested) or {i for i, _ in selected.values()} != indices for selected in mapped
            )
            extra_points = overlaps and variable and suffix == ".ttf"
            if extra_points:
                checked = [location for location, _ in samples]
                for location in intermediate_counter_locations(locations, (0.25, 0.75)):
                    if location not in checked:
                        samples.append((location, sample(location)))
                        mapped.append({})
            for (location, (paths, bounds, mask, _)), selected in zip(samples, mapped, strict=True):
                if overlaps:
                    original, outlines, matches = overlap_outline(paths, mask)
                    correspondence = track_overlapping_counters(default_mask, mask)
                    counters = {correspondence[index] for index in requested}
                    if not counters <= matches.keys():
                        raise ValueError(f"At {location or 'default'}, a selected counter could not be isolated.")
                    choices = dict(matches[index] for index in sorted(counters))
                    if len(choices) != len(requested):
                        raise ValueError("Selected counters must have separate contours after isolating overlaps.")
                    draw = partial(scale_overlapping_counters, paths, original, outlines, choices, bounds, mask.pixel / 2)
                else:
                    counters = set(selected)
                    draw = partial(scale_counters, paths, dict(selected.values()), bounds)
                probes.append((location, mask, counters, draw))

        trial_glyphs = root / "glyphs"
        trial_glyphs.mkdir()
        for path in sorted(args.glyphs.glob("*.glif")):
            copyfile(path, trial_glyphs / path.name)
        options.glyphs, options.output = trial_glyphs, root / f"check{suffix}"
        detail_probes = []

        def verify_variant(variant, horizontal, vertical, padding_method, padding_multiplier):
            subdivided = padding_multiplier > 1
            recordings = []
            for _, _, _, draw_variant in probes[:len(drawings)]:
                outline = RecordingPointPen()
                if overlaps:
                    draw = draw_variant(horizontal, vertical, padding_method=padding_method,
                                        padding_multiplier=padding_multiplier)
                else:
                    draw = draw_variant(horizontal, vertical)
                draw(outline)
                recordings.append(outline)
            if subdivided:
                from font_extend.glyphs.counter_curves import subdivide_overlays

                recordings = subdivide_overlays(recordings, len(point_paths(drawings[0][2])))

            entries = []
            for row, ((location, data, _), recording) in enumerate(zip(drawings, recordings, strict=True)):
                directory = variant if row == 0 else variant / f"master-{row}"
                directory.mkdir(exist_ok=True)
                path = directory / data.source_path.name
                path.write_text(writeGlyphToString(data.name, data, recording.replay), encoding="utf-8")
                if row:
                    entries.append({"location": location, "glyphs": directory.name})
                else:
                    copyfile(path, trial_glyphs / path.name)
            manifest = variant / "masters.json" if entries else None
            if manifest:
                manifest.write_text(json.dumps(entries, indent=2) + "\n", encoding="utf-8")
            build_font(options, (number, manifest) if manifest else None)
            with open_font(options.output) as font:
                glyph = cmap(font)[number]
                for location, before, counters, _ in probes:
                    after = counter_masks(options.output, font, location, {char: glyph})[char]
                    try:
                        verify_counter_change(before, after, counters)
                        if overlaps:
                            verify_overlap_scale(before, after, counters, horizontal, vertical)
                    except ValueError as error:
                        raise ValueError(f"At {location or 'default'}: {error}") from error
                if subdivided:
                    if not detail_probes:
                        detailed_locations = []
                        with open_font(baseline) as original:
                            native = cmap(original)[number]
                            for location, before, counters, _ in probes:
                                detail = counter_masks(baseline, original, location, {char: native},
                                                       ppem=COUNTER_DETAIL_PPEM)[char]
                                selected = {detail.counter_at(row["section_point"]) for row in before.measures()
                                            if row["number"] in counters}
                                if None in selected or len(selected) != len(counters):
                                    raise ValueError(f"Could not identify the selected counters at {location} "
                                                     f"and {COUNTER_DETAIL_PPEM} px.")
                                detailed_locations.append((location, detail, selected))
                        detail_probes.extend(detailed_locations)
                    for location, before, counters in detail_probes:
                        after = counter_masks(options.output, font, location, {char: glyph},
                                              ppem=COUNTER_DETAIL_PPEM)[char]
                        try:
                            verify_counter_change(before, after, counters)
                        except ValueError as error:
                            raise ValueError(f"At {location} and {COUNTER_DETAIL_PPEM} px: {error}") from error
            return manifest

        methods = [("rounded", 1)]
        if overlaps and variable:
            methods.insert(0, ("scaled", 1))
            if extra_points:
                # Whole-unit rounding during TrueType interpolation can leave pinholes in the
                # old rim. Try widening the overlap from two to four probe pixels.
                methods.extend((method, padding) for padding in (4, 6, 8) for method in ("scaled", "rounded"))
        variants = []
        for index, (horizontal, vertical) in enumerate(scales, 1):
            label = f"{horizontal:g}×{vertical:g}"
            result = {"label": label, "scale": [horizontal, vertical]}
            with TemporaryDirectory(dir=root) as work_variant:
                variant = Path(work_variant) / f"variant-{index:02d}"
                variant.mkdir()
                failures = []
                for method, padding in methods:
                    subdivided = padding > 1
                    try:
                        manifest = verify_variant(variant, horizontal, vertical, method, padding)
                    except (ValueError, TTLibError) as error:
                        failure = {"method": method, "reason": str(error)}
                        if subdivided:
                            failure["master_subdivision"] = True
                            failure["padding_px"] = padding / 2
                        failures.append(failure)
                        continue
                    destination = args.output.resolve() / variant.name
                    result.update(status="ready", glif=str(destination / drawings[0][1].source_path.name))
                    if manifest:
                        result["masters"] = str(destination / manifest.name)
                    if len(methods) > 1:
                        result["padding_method"] = method
                    if subdivided:
                        result["master_subdivision"] = True
                        result["padding_px"] = padding / 2
                        result["detail_ppem"] = COUNTER_DETAIL_PPEM
                    variant.replace(stage / variant.name)
                    break
                else:
                    result.update(status="rejected", reason=failures[-1]["reason"])
                    if len(failures) > 1:
                        result["attempts"] = failures
            variants.append(result)
        report = {"glyph": char, "counters": default_mask.measures(), "selected": sorted(requested),
                  "decomposed_components": decomposed, "overlapping_strokes": overlaps,
                  "verified_locations": [location for location, *_ in probes], "variants": variants}
        (stage / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        stage.replace(args.output)
    print(json.dumps(report, ensure_ascii=False))


def glyph_trial(args):
    import uharfbuzz as hb

    from font_extend.glyphs.counter_geometry import (
        APERTURE_REFERENCES, COUNTER_REFERENCES, aperture_samples, measure_counters,
    )
    from font_extend.proof.glyph_trial import active_glyph, compare_drawings, specimen_inputs

    validate_optical_size(args.optical_size, args.axis)
    number = codepoint(args.char)
    char = chr(number)
    counter_donor = COUNTER_REFERENCES.get(char)
    aperture_donor = APERTURE_REFERENCES.get(char)
    sizes, lines = specimen_inputs(args, char)
    if args.output.suffix.lower() != ".html":
        raise ValueError("The glyph trial output must be an .html path.")
    choices = trial_drawings(args.variant, number)
    master_paths = {}
    for request in args.variant_masters:
        label, separator, path = request.partition("=")
        label = label.strip()
        if not separator or not path or label == "Исходный" or label not in choices or label in master_paths:
            raise ValueError("Each --variant-masters needs a distinct NAME=JSON for an existing --variant.")
        master_paths[label] = Path(path)
    inputs = (args.font, args.masters, args.axis_drawings, args.kerning, args.color_layers, args.text_file,
              *master_paths.values())
    report_paths = (args.output.resolve(), args.output.with_suffix(".json").resolve())
    if any(path and path.resolve() in report_paths for path in inputs):
        raise ValueError("Use trial report paths distinct from the input files.")
    with open_font(args.font) as font:
        patches = read_patches(args.glyphs, font)
        if number not in patches:
            raise ValueError(f"{char!r} must have an editable GLIF in {args.glyphs}.")
        source_name = patches[number][0].source_path.name
        suffix = ".otf" if font.sfntVersion == "OTTO" else ".ttf"
        axes, fixed = axis_location(font, args.axis)
        optics = optical_bounds(axes, args.optical_size)
        groups = {}
        for size in sizes:
            coordinates = optical_location(fixed, optics, size)
            groups.setdefault(tuple(coordinates.items()), []).append(size)
        mapping = cmap(font)
        samples = []
        for items, sample_sizes in groups.items():
            location = dict(items)
            upm = font["head"].unitsPerEm
            zones = outline_zones(font.getGlyphSet(location=location or None), mapping, upm)
            references = {"slant": {}, "thickness": {}}
            if char in STEM_CANDIDATES:
                profiles = stem_profiles(args.font, font, mapping, location or None, zones, STEM_REFERENCE_CHARS)
                references = {"slant": slant_references(profiles), "thickness": thickness_references(profiles, upm)}
            if counter_donor and ord(counter_donor) in mapping:
                spaces = measure_counters(args.font, font, location or None, {counter_donor: mapping[ord(counter_donor)]})
                references["counter"] = {"char": counter_donor, "spaces": spaces[counter_donor]}
            if aperture_donor and ord(aperture_donor) in mapping:
                geometry, mask = aperture_samples(args.font, font, location or None,
                                                  {aperture_donor: mapping[ord(aperture_donor)]})[aperture_donor]
                references["aperture"] = {"char": aperture_donor, **geometry}
                references["aperture_mask"] = mask
            samples.append((sample_sizes, location, zones, references, italic_style(font, location)))
    variants = []
    with TemporaryDirectory(prefix="font-extend-glyph-") as work:
        paths = sorted(args.glyphs.glob("*.glif"))
        for index, (label, drawing) in enumerate(choices.items()):
            root = Path(work) / str(index)
            root.mkdir()
            for source in paths:
                copyfile(source, root / source.name)
            if drawing is not None:
                (root / source_name).write_text(drawing, encoding="utf-8")
            output = root / f"specimen{suffix}"
            master_override = (number, master_paths[label]) if label in master_paths else None
            build_info = build_font(SimpleNamespace(font=args.font, glyphs=root, output=output, family=args.family,
                                                    masters=args.masters, kerning=args.kerning,
                                                    color_layers=args.color_layers, svg_glyphs=args.svg_glyphs,
                                                    axis_alternates=args.axis_alternates, axis_drawings=args.axis_drawings),
                                    master_override=master_override)
            outlines = []
            shaping = hb.Font(hb.Face(output.read_bytes())) if char in build_info.get("axis_alternates", {}) else None
            with open_font(output) as font:
                for sample_sizes, location, zones, references, italic in samples:
                    glyph = font.getGlyphName(active_glyph(shaping, char, location)) if shaping is not None else None
                    outline = glyph_data(font, number, location=location or None, glyph=glyph)
                    outline.pop("path_y_up")
                    outline["shape_review"] = outline_review(char, outline["bounds"], zones, italic)
                    if references["slant"] or references["thickness"]:
                        profiles = stem_profiles(output, font, {number: outline["glyph"]}, location or None, zones, char)
                        outline["slant"] = slant_review(char, profiles, references["slant"])
                        outline["thickness"] = thickness_review(char, profiles, references["thickness"])
                    if counter_donor:
                        outline["counter_geometry"] = measure_counters(
                            output, font, location or None, {char: outline["glyph"]}
                        )[char]
                    aperture_mask = None
                    if aperture_donor:
                        outline["aperture_geometry"], aperture_mask = aperture_samples(
                            output, font, location or None, {char: outline["glyph"]}
                        )[char]
                    if args.section:
                        from font_extend.glyphs.glyph_raster import add_outline_sections

                        add_outline_sections(output, font, [outline], location or None, args.section)
                    values = tuple(location.values()) or None
                    outline["closed_counters"] = {
                        size: count_counters(render_line(output, size, char, values)[0]) for size in sample_sizes
                    }
                    outlines.append((outline, aperture_mask))
                alternate_coverage = {font.getGlyphName(item["glyph_id"]): item
                                      for item in build_info.get("axis_master_coverage", {}).get(char, {}).values()}
            coverage = build_info.get("master_coverage", {}).get(char)
            variants.append((label, output, outlines, coverage, alternate_coverage))
        compare_drawings(args.output, char, variants, sizes, lines, args.palette, args.svg, samples, fixed, optics)


def kerning_amount(value):
    return type(value) is int and -32768 <= value <= 32767


def validate_kerning_pair(pair, available, new_numbers, source):
    if not isinstance(pair, str) or len(pair) != 2 or not all(
        char in RUSSIAN and ord(char) in available for char in pair
    ):
        raise ValueError(f"{source}: {pair!r} must contain two available Russian letters.")
    if not any(ord(char) in new_numbers for char in pair):
        raise ValueError(f"{source}: {pair!r} must include a newly added letter.")


def read_kerning(path, font, new_numbers):
    rules = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(rules, list) or not rules:
        raise ValueError(f"{path}: expected a nonempty list of [pair, adjustment] entries.")
    available = cmap(font).keys() | new_numbers
    pairs = {}
    for rule in rules:
        if not isinstance(rule, list) or len(rule) != 2:
            raise ValueError(f"{path}: expected [pair, adjustment], got {rule!r}.")
        pair, amount = rule
        validate_kerning_pair(pair, available, new_numbers, path)
        if pair in pairs:
            raise ValueError(f"{path}: duplicate kerning pair {pair!r}.")
        if kerning_amount(amount) and amount:
            pairs[pair] = [({}, amount)]
            continue
        if ("fvar" not in font or not isinstance(amount, dict) or set(amount) != {"default", "masters"}
                or not kerning_amount(amount["default"]) or not isinstance(amount["masters"], list)
                or not amount["masters"]):
            raise ValueError(f"{path}: {pair!r} needs a nonzero adjustment or variable default and masters.")
        values = [({}, amount["default"])]
        seen = {()}
        for master in amount["masters"]:
            if (not isinstance(master, dict) or set(master) != {"location", "adjustment"}
                    or not isinstance(master["location"], dict) or not kerning_amount(master["adjustment"])
                    or not all(type(value) in (float, int) for value in master["location"].values())):
                raise ValueError(f"{path}: {pair!r} masters need numeric axis values and an integer adjustment.")
            _, location = axis_location(font, [f"{tag}={value}" for tag, value in master["location"].items()])
            key = tuple(sorted(normalized_master(font, location).items()))
            if key in seen:
                raise ValueError(f"{path}: {pair!r} has a duplicate or default master location.")
            seen.add(key)
            values.append((location, master["adjustment"]))
        if not any(value for _, value in values):
            raise ValueError(f"{path}: {pair!r} needs at least one nonzero adjustment.")
        pairs[pair] = values
    return pairs


def kerning_hint(args):
    from font_extend.opentype.kerning_hints import kerning_locations, proposed_rules, sample_pairs, verified_rules

    output = args.output.resolve()
    if output.suffix.lower() != ".json" or output in {
        path.resolve() for path in (args.font, args.masters, args.axis_drawings) if path
    }:
        raise ValueError("Choose a recipe .json path distinct from the input files.")
    pairs = list(dict.fromkeys(args.pair))
    with open_font(args.font) as font:
        names = cmap(font)
        patches = read_patches(args.glyphs, font)
        masters = read_masters(font, args.masters, patches) if args.masters else {}
        available = names.keys() | patches.keys()
        for pair in pairs:
            validate_kerning_pair(pair, available, patches, "--pair")
        latin = {}
        for number in sorted(names, key=lambda number: (number >= 128, number)):
            if script(number) == "Latn":
                latin.setdefault(names[number], chr(number))
        donors = {}
        for char in RUSSIAN:
            number = ord(char)
            donor = names.get(number)
            if number in patches and number not in masters:
                data, recording = patches[number]
                component = exact_component(recording)
                if component in latin and data.width == font["hmtx"][component][0]:
                    donor = component
            if donor in latin:
                donors[char] = latin[donor]
        if not pairs:
            pairs = [left + right for left, right in product(donors, repeat=2)
                     if ord(left) in patches or ord(right) in patches]
        references = {pair: "".join(donors[char] for char in pair)
                      for pair in pairs if all(char in donors for char in pair)}
        fit, checks = kerning_locations(font) if references else ([], [])
        suffix = ".otf" if font.sfntVersion == "OTTO" else ".ttf"

    results = {pair: {"status": "no_exact_latin_copy"} for pair in pairs if pair not in references}
    accepted = {}
    if references:
        with TemporaryDirectory(prefix="font-extend-kern-hint-") as work:
            root = Path(work)
            build_options = SimpleNamespace(
                font=args.font, glyphs=args.glyphs, output=root / f"baseline{suffix}", family="Kerning Hint",
                masters=args.masters, kerning=None, color_layers=None, svg_glyphs=None,
                axis_alternates=args.axis_alternates, axis_drawings=args.axis_drawings,
            )
            build_font(build_options)
            values, rejected = sample_pairs(args.font, build_options.output, references, [*fit, *checks])
            proposed = proposed_rules(values, fit)
            if proposed:
                recipe = root / "pairs.json"
                recipe.write_text(json.dumps(list(proposed.items()), ensure_ascii=False), encoding="utf-8")
                build_options.kerning = recipe
                build_options.output = root / f"candidate{suffix}"
                build_font(build_options)
                accepted = verified_rules(build_options.output, proposed, values, fit, checks)
        for pair, donor in references.items():
            if pair in accepted:
                status = "suggested"
            elif pair in rejected:
                status = rejected[pair]
            else:
                status = "model_mismatch" if any(values[pair]) else "no_donor_kerning"
            results[pair] = {"donor": donor, "status": status}

    args.output.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=args.output.parent) as work:
        recipe = Path(work) / "pairs.json"
        recipe.write_text(json.dumps(list(accepted.items()), ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        recipe.replace(args.output)
    print(json.dumps({
        "output": str(args.output), "suggested": len(accepted), "fit_locations": len(fit),
        "verification_locations": len(checks), "latin_references": donors,
        "new_letters_without_exact_reference": "".join(char for char in RUSSIAN
                                                       if ord(char) in patches and char not in donors),
        "pairs": results,
    }, ensure_ascii=False))


def mark_hint(args):
    number, donor, mark = map(codepoint, (args.char, args.donor, args.mark))
    mark_donor = codepoint(args.mark_donor) if args.mark_donor else mark
    mark_text = chr(mark)
    if script(number) != "Cyrl" or not chr(number).isalpha() or not unicodedata.category(mark_text).startswith("M"):
        raise ValueError("Choose a Cyrillic letter and a combining mark.")
    reference = unicodedata.normalize("NFC", chr(donor) + mark_text)
    with open_font(args.font) as font:
        names = cmap(font)
        if number in names:
            raise ValueError(f"{chr(number)}: choose a character to add.")
        if len(reference) != 1 or not {donor, ord(reference), mark_donor} <= names.keys():
            raise ValueError("The source needs a donor, its precomposed accented letter and a separate mark donor.")
        _, location = axis_location(font, args.axis)
        glyphs = font.getGlyphSet(location=location)
        position = matching_mark_position(glyphs, names[donor], names[ord(reference)], names[mark_donor])
        if position is None:
            raise ValueError(f"{reference}: the contours do not give a unique translation of the separate mark.")
    print(json.dumps({chr(number): {f"U+{mark:04X}": list(map(otRound, position))}},
                     ensure_ascii=False, indent=2))


def copied_mark_references(font, patches, targets):
    names = cmap(font)
    glyphs = font.getGlyphSet()
    references = {}
    for base, mark in targets:
        donor = exact_component(patches[base][1])
        if donor is None or mark not in names:
            continue
        positions = set()
        for number, name in names.items():
            if name != donor or script(number) != "Latn":
                continue
            composed = unicodedata.normalize("NFC", chr(number) + chr(mark))
            if len(composed) != 1 or ord(composed) not in names:
                continue
            point = matching_mark_position(glyphs, donor, names[ord(composed)], names[mark])
            if point is not None:
                positions.add(tuple(map(otRound, point)))
        if len(positions) == 1:
            references[base, mark] = positions.pop()
    return references


def read_mark_positions(path, font, new_numbers):
    rules = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(rules, dict) or not rules:
        raise ValueError(f"{path}: expected an object assigning positions to new Cyrillic letters.")

    def valid_point(point):
        return isinstance(point, list) and len(point) == 2 and all(map(kerning_amount, point))

    available = cmap(font).keys() | new_numbers
    positions = {}
    for base, marks in rules.items():
        number = codepoint(base)
        if number not in new_numbers or script(number) != "Cyrl" or not chr(number).isalpha():
            raise ValueError(f"{path}: {base!r} must be a new Cyrillic letter.")
        if not isinstance(marks, dict) or not marks or number in positions:
            raise ValueError(f"{path}: {base!r} needs one nonempty object mapping marks to positions.")
        entries = positions[number] = {}
        for mark, placement in marks.items():
            mark_number = codepoint(mark)
            if mark_number not in available or not unicodedata.category(chr(mark_number)).startswith("M"):
                raise ValueError(f"{path}: {mark!r} must be a combining mark in the source font or GLIF directory.")
            if mark_number in entries:
                raise ValueError(f"{path}: duplicate mark {mark!r} for {base!r}.")
            if valid_point(placement):
                entries[mark_number] = [({}, placement)]
                continue
            if ("fvar" not in font or not isinstance(placement, dict) or set(placement) != {"default", "masters"}
                    or not valid_point(placement["default"]) or not isinstance(placement["masters"], list)
                    or not placement["masters"]):
                raise ValueError(f"{path}: {base!r} + {mark!r} needs an integer [x, y] or variable default and masters.")
            values = [({}, placement["default"])]
            seen = {()}
            for master in placement["masters"]:
                if (not isinstance(master, dict) or set(master) != {"location", "position"}
                        or not valid_point(master["position"]) or not isinstance(master["location"], dict)
                        or not all(type(value) in (float, int) for value in master["location"].values())):
                    raise ValueError(f"{path}: mark masters need numeric axis values and an integer [x, y].")
                _, location = axis_location(font, [f"{tag}={value}" for tag, value in master["location"].items()])
                key = tuple(sorted(normalized_master(font, location).items()))
                if key in seen:
                    raise ValueError(f"{path}: {base!r} + {mark!r} has a duplicate or default master location.")
                seen.add(key)
                values.append((location, master["position"]))
            entries[mark_number] = values
    return positions


def mark_trial(args):
    from font_extend.proof.mark_trial import compare_marks, mark_recipe
    from font_extend.proof.spacing_proof import input_lines

    validate_optical_size(args.optical_size, args.axis)
    if args.output.suffix.lower() != ".html":
        raise ValueError("The mark trial report must use an .html path.")
    if args.recipes is not None and args.recipes.exists() and not args.recipes.is_dir():
        raise ValueError("--recipes needs a directory.")
    sizes = list(dict.fromkeys(args.size or [18, 32, 72]))
    if not all(8 <= size <= 192 for size in sizes):
        raise ValueError("Use sizes between 8 and 192 px.")
    lines = input_lines(args) if args.text or args.text_file else []
    holdout = input_lines(SimpleNamespace(text=args.holdout_text, text_file=None)) if args.holdout_text else []
    targets = list(dict.fromkeys((codepoint(base), codepoint(mark)) for base, mark in args.target))
    deltas = [delta for delta in dict.fromkeys(map(tuple, args.delta)) if delta != (0, 0)]
    labels = ["Исходное", *(f"x {dx:+d}, y {dy:+d}" for dx, dy in deltas)]
    choices = {}
    for request in args.variant:
        label, separator, path = request.partition("=")
        label = label.strip()
        if not separator or not label or not path or label in labels or label in choices:
            raise ValueError("Each --variant must use a distinct name and mark recipe path, as NAME=JSON.")
        choices[label] = Path(path)
    if args.suggest:
        if deltas or choices or not lines:
            raise ValueError("--suggest requires --text or --text-file and runs separately from --delta and --variant.")
    elif not deltas and not choices:
        raise ValueError("Provide at least one nonzero --delta, one --variant, or --suggest.")
    if not args.suggest and (args.suggest_radius is not None or holdout):
        raise ValueError("--suggest-radius and --holdout-text require --suggest.")
    labels.extend(choices)
    names = ["original.json"]
    names.extend(["suggested.json"] if args.suggest else
                 [f"variant-{index}.json" for index in range(1, len(labels))])
    recipe_paths = [args.recipes / name for name in names] if args.recipes is not None else []
    output_paths = [args.output, args.output.with_suffix(".json"), *recipe_paths]
    outputs = {path.resolve() for path in output_paths}
    inputs = (args.font, args.mark_positions, args.kerning, args.masters, args.axis_drawings, args.color_layers,
              args.text_file, *choices.values(), *args.glyphs.glob("*.glif"),
              *(args.svg_glyphs.glob("*.svg") if args.svg_glyphs else ()))
    if len(outputs) != len(output_paths) or any(path and path.resolve() in outputs for path in inputs):
        raise ValueError("Use distinct output paths that do not replace the input files.")
    if any(path.is_dir() for path in output_paths):
        raise ValueError("The chosen report and recipe paths must be files.")
    with open_font(args.font) as font:
        patches = read_patches(args.glyphs, font)
        baseline = read_mark_positions(args.mark_positions, font, patches)
        for base, mark in targets:
            if mark not in baseline.get(base, {}):
                raise ValueError(f"{chr(base) + chr(mark)}: add a baseline position to --mark-positions.")
        axes, location = axis_location(font, args.axis)
        defaults = {tag: axis.defaultValue for tag, axis in axes.items()}
        optics = optical_bounds(axes, args.optical_size)
        suffix = ".otf" if font.sfntVersion == "OTTO" else ".ttf"
        units = font["head"].unitsPerEm
        radius = args.suggest_radius if args.suggest_radius is not None else (round(.40 * units), round(.075 * units))
        if min(radius) < 0 or max(radius) == 0:
            raise ValueError("Choose nonnegative horizontal and vertical radii with at least one positive value.")
        references = (copied_mark_references(font, patches, targets)
                      if args.suggest and not (args.masters or args.axis_drawings) else {})
        variants = [baseline, *(shift_mark_positions(baseline, targets, dx, dy) for dx, dy in deltas)]
        for path in choices.values():
            override = read_mark_positions(path, font, patches)
            if any((base, mark) not in targets for base, marks in override.items() for mark in marks):
                raise ValueError(f"{path}: variant positions must be listed in --target.")
            variants.append({base: {**marks, **override.get(base, {})} for base, marks in baseline.items()})

    with TemporaryDirectory(prefix="font-extend-mark-") as work:
        root = Path(work)

        def build_variant(variant, stem):
            path, recipe_path = root / f"{stem}{suffix}", root / f"{stem}.json"
            recipe = mark_recipe(variant, defaults)
            recipe_path.write_text(json.dumps(recipe, ensure_ascii=False), encoding="utf-8")
            build_font(SimpleNamespace(**(vars(args) | {"output": path, "mark_positions": recipe_path})))
            return path, recipe

        builds = [(label, *build_variant(variant, f"specimen-{index}"))
                  for index, (label, variant) in enumerate(zip(labels, variants, strict=True))]
        suggestion = None
        if args.suggest:
            from font_extend.proof.mark_suggestions import suggest_mark_shifts

            selected, suggestion = suggest_mark_shifts(
                baseline, builds[0][1], lambda variant: build_variant(variant, "candidate")[0],
                targets, lines, holdout, sizes, location, optics, args.palette, radius, references, defaults,
            )
            if selected is not None:
                builds.append(("Подобранное положение", *build_variant(selected, "suggested")))
                if recipe_paths:
                    suggestion["recipe"] = str(recipe_paths[1])
        compare_marks(args.output, builds, targets, [*lines, *holdout], sizes, location, optics, args.palette,
                      recipe_paths[:len(builds)], suggestion=suggestion)


def trial_kerning_rules(baseline, targets, delta):
    pairs = dict(baseline)
    if delta:
        for pair in targets:
            values = [(location, amount + delta) for location, amount in pairs.get(pair, [({}, 0)])]
            if not all(kerning_amount(amount) for _, amount in values):
                raise ValueError(f"{pair}: delta {delta:+d} exceeds the signed kerning range.")
            if any(amount for _, amount in values):
                pairs[pair] = values
            else:
                pairs.pop(pair, None)
    rules = []
    for pair, values in pairs.items():
        amount = values[0][1]
        if len(values) > 1:
            amount = {"default": amount, "masters": [{"location": location, "adjustment": value}
                                                       for location, value in values[1:]]}
        rules.append([pair, amount])
    return rules


def kerning_trial(args):
    from font_extend.proof.kerning_trial import compare_variants, trial_inputs

    validate_optical_size(args.optical_size, args.axis)
    targets = list(dict.fromkeys(unicodedata.normalize("NFC", pair) for pair in args.pair))
    deltas = list(dict.fromkeys((0, *args.delta)))
    sizes, lines = trial_inputs(args, targets)
    if len(deltas) < 2:
        raise ValueError("Provide at least one nonzero kerning delta.")
    if args.output.suffix.lower() != ".html":
        raise ValueError("The kerning trial output must be an .html path.")
    inputs = (args.font, args.kerning, args.masters, args.axis_drawings, args.color_layers, args.text_file)
    report_paths = (args.output.resolve(), args.output.with_suffix(".json").resolve())
    recipe_paths = kerning_trial_recipe_paths(args.recipes, deltas)
    output_paths = {*report_paths, *(path.resolve() for path in recipe_paths.values())}
    if len(output_paths) != len(report_paths) + len(recipe_paths) or any(
        path and path.resolve() in output_paths for path in inputs
    ):
        raise ValueError("Use distinct output paths that do not replace the input files.")
    if any(path.is_dir() for path in recipe_paths.values()):
        raise ValueError("The chosen recipe paths must be files.")
    with open_font(args.font) as font:
        patches = read_patches(args.glyphs, font)
        available = cmap(font).keys() | patches.keys()
        for pair in targets:
            validate_kerning_pair(pair, available, patches, "--pair")
        baseline = read_kerning(args.kerning, font, patches) if args.kerning else {}
        axes, location = axis_location(font, args.axis)
        optics = optical_bounds(axes, args.optical_size)
        suffix = ".otf" if font.sfntVersion == "OTTO" else ".ttf"
    trials = [(delta, trial_kerning_rules(baseline, targets, delta)) for delta in deltas]
    with TemporaryDirectory(prefix="font-extend-kerning-") as work:
        root = Path(work)
        variants = []
        for index, (delta, rules) in enumerate(trials):
            output, recipe = root / f"specimen-{index}{suffix}", root / f"kerning-{index}.json"
            if rules:
                recipe.write_text(json.dumps(rules, ensure_ascii=False), encoding="utf-8")
            build_font(SimpleNamespace(font=args.font, glyphs=args.glyphs, output=output, family=args.family,
                                       masters=args.masters, kerning=recipe if rules else None,
                                       color_layers=args.color_layers, svg_glyphs=args.svg_glyphs,
                                       axis_alternates=args.axis_alternates, axis_drawings=args.axis_drawings))
            variants.append((delta, output, rules))
        compare_variants(args.output, targets, variants, sizes, lines, args.palette, args.svg, kerned_advance,
                         recipe_paths, location, optics)


def kerning_trial_recipe_paths(directory, deltas):
    if directory is None:
        return {}
    return {
        delta: directory / ("original.json" if not delta else f"delta-{'minus' if delta < 0 else 'plus'}-{abs(delta)}.json")
        for delta in deltas
    }


def kerning_gdef(source, axis_tags):
    if "GDEF" in source:
        gdef = deepcopy(source["GDEF"])
    else:
        gdef = newTable("GDEF")
        gdef.table = otTables.GDEF()
        for field in ("GlyphClassDef", "AttachList", "LigCaretList", "MarkAttachClassDef"):
            setattr(gdef.table, field, None)
    if not hasattr(gdef.table, "MarkGlyphSetsDef"):
        gdef.table.MarkGlyphSetsDef = None
    gdef.table.Version = max(getattr(gdef.table, "Version", 0), 0x00010003)
    if getattr(gdef.table, "VarStore", None) is None:
        gdef.table.VarStore = empty_store(axis_tags)
    return gdef


def feature_indices(features, language, tag):
    if language is None:
        return set()
    indices = [*language.FeatureIndex]
    if language.ReqFeatureIndex != 0xFFFF:
        indices.append(language.ReqFeatureIndex)
    return {index for index in indices if features[index].FeatureTag == tag}


def language_systems(script):
    return ([script.DefaultLangSys] if script.DefaultLangSys else []) + [
        record.LangSys for record in script.LangSysRecord
    ]


def gpos_table(source):
    if "GPOS" in source:
        gpos = deepcopy(source["GPOS"])
    else:
        gpos = newTable("GPOS")
        gpos.table = otTables.GPOS()
        gpos.table.Version = 0x00010000
    table = gpos.table
    for kind, array in (("ScriptList", "ScriptRecord"), ("FeatureList", "FeatureRecord"), ("LookupList", "Lookup")):
        if getattr(table, kind, None) is None:
            data = getattr(otTables, kind)()
            setattr(data, array, [])
            setattr(table, kind, data)
    return gpos


def add_position_feature(table, languages, lookup_index, tag):
    features = table.FeatureList.FeatureRecord
    # Feature records are sorted by tag. Every existing reference must follow the insertion.
    index = bisect_right([feature.FeatureTag for feature in features], tag)
    for record in table.ScriptList.ScriptRecord:
        for language in language_systems(record.Script):
            language.FeatureIndex = [n + (n >= index) for n in language.FeatureIndex]
            if index <= language.ReqFeatureIndex < 0xFFFF:
                language.ReqFeatureIndex += 1
    variations = getattr(table, "FeatureVariations", None)
    for variation in getattr(variations, "FeatureVariationRecord", []):
        for substitution in variation.FeatureTableSubstitution.SubstitutionRecord:
            if substitution.FeatureIndex >= index:
                substitution.FeatureIndex += 1
    feature = otTables.FeatureRecord()
    feature.FeatureTag = tag
    feature.Feature = otTables.Feature()
    feature.Feature.FeatureParams = None
    feature.Feature.LookupListIndex = [lookup_index]
    features.insert(index, feature)
    for language in languages:
        language.FeatureIndex = sorted([*language.FeatureIndex, index])


def append_position_lookup(table, languages, lookup, tag, add_missing):
    features = table.FeatureList.FeatureRecord
    existing = [feature_indices(features, language, tag) for language in languages]
    indices = set().union(*existing)
    lookups = table.LookupList.Lookup
    lookup_index = len(lookups)
    lookups.append(lookup)
    # Existing features retain their lookups. Every added rule includes a new glyph.
    for index in sorted(indices):
        features[index].Feature.LookupListIndex.append(lookup_index)
    for variation in variation_records(table):
        for substitution in variation.FeatureTableSubstitution.SubstitutionRecord:
            if substitution.FeatureIndex in indices and lookup_index not in substitution.Feature.LookupListIndex:
                substitution.Feature.LookupListIndex.append(lookup_index)
    missing = [language for language, indices in zip(languages, existing) if not indices]
    if add_missing and missing:
        add_position_feature(table, missing, lookup_index, tag)


def kerning_languages(table):
    records = table.ScriptList.ScriptRecord
    scripts = {record.ScriptTag: record.Script for record in records}
    features = table.FeatureList.FeatureRecord
    fallback = getattr(scripts.get("DFLT"), "DefaultLangSys", None)
    if "cyrl" not in scripts and feature_indices(features, fallback, "kern"):
        return language_systems(scripts["DFLT"]), False
    selected = scripts.get("cyrl")
    if selected is None:
        record = otTables.ScriptRecord()
        record.ScriptTag = "cyrl"
        record.Script = selected = otTables.Script()
        selected.DefaultLangSys = None
        selected.LangSysRecord = []
        records.append(record)
        records.sort(key=lambda item: item.ScriptTag)
    if selected.DefaultLangSys is None:
        if fallback:
            selected.DefaultLangSys = deepcopy(fallback)
        else:
            language = otTables.LangSys()
            language.LookupOrder = None
            language.ReqFeatureIndex = 0xFFFF
            language.FeatureIndex = []
            selected.DefaultLangSys = language
    return language_systems(selected), True


def gpos_with_kerning(source, candidate, pairs, alternates=None):
    gpos = gpos_table(source)
    table = gpos.table
    languages, use_cyrillic = kerning_languages(table)

    mapping = cmap(candidate)
    gdef = None
    axis_tags = [axis.axisTag for axis in source["fvar"].axes] if "fvar" in source else []
    adjustments = {}
    alternates = alternates or {}
    for pair, masters in pairs.items():
        locations, values = zip(*masters)
        value = {"XAdvance": values[0]}
        if len(set(values)) > 1:
            model = VariationModel([normalized_master(source, location) for location in locations], axisOrder=axis_tags)
            deltas = model.getDeltas(values, round=otRound)
            if gdef is None:
                gdef = kerning_gdef(source, axis_tags)
            index = append_metric_delta(gdef.table.VarStore, axis_tags, model.supports[1:], deltas[1:])
            value["XAdvDevice"] = buildVarDevTable(index)
        glyphs = [alternates.get(ord(char), (mapping[ord(char)],)) for char in pair]
        adjustment = buildValue(value), None
        for glyph_pair in product(*glyphs):
            adjustments[glyph_pair] = adjustment
    glyph_map = candidate.getReverseGlyphMap()
    flags, unclassified = kerning_mark_policy(source, mapping)
    subtable = buildPairPosGlyphsSubtable(adjustments, glyph_map)
    lookup = buildLookup([subtable], flags=flags, table="GPOS", extension=True)
    append_position_lookup(table, languages, lookup, "kern", use_cyrillic)
    marked = marked_pair_lookup(table, adjustments, glyph_map, flags, unclassified)
    if marked is not None:
        append_position_lookup(table, languages, marked, "kern", use_cyrillic)
    return gpos, gdef


def inherit_mark_anchors(candidate, gpos, donors, alternates):
    table = gpos.table
    scripts = {record.ScriptTag: record.Script for record in table.ScriptList.ScriptRecord}
    features = table.FeatureList.FeatureRecord
    mapping = cmap(candidate)
    inherited = {}
    for number, donor in donors.items():
        if number in alternates:
            raise ValueError(f"{chr(number)}: mark inheritance for axis-substituted copies is not supported.")
        selected = effective_script(scripts, number)
        languages = language_systems(selected) if selected else []
        indices = set().union(*(feature_indices(features, language, "mark") for language in languages))
        lookups = {lookup for index in indices for lookup in features[index].Feature.LookupListIndex}
        for variation in variation_records(table):
            for record in variation.FeatureTableSubstitution.SubstitutionRecord:
                if record.FeatureIndex in indices:
                    lookups.update(record.Feature.LookupListIndex)
        target = mapping[number]
        count = 0
        for index in sorted(lookups):
            lookup = table.LookupList.Lookup[index]
            if lookup.LookupFlag or lookup.LookupType not in (4, 9):
                continue
            for subtable in lookup.SubTable:
                if lookup.LookupType == 9:
                    if subtable.ExtensionLookupType != 4:
                        continue
                    subtable = subtable.ExtSubTable
                base_names = subtable.BaseCoverage.glyphs
                if donor not in base_names:
                    continue
                rows = subtable.BaseArray.BaseRecord
                row = rows[base_names.index(donor)]
                if not any(row.BaseAnchor):
                    continue
                # All original glyphs precede new ones; new rows must also follow glyph ID order.
                position = bisect_right(base_names, candidate.getGlyphID(target), key=candidate.getGlyphID)
                base_names.insert(position, target)
                rows.insert(position, deepcopy(row))
                count += 1
        if not count:
            raise ValueError(f"{chr(number)}: no usable native MarkToBase anchors for {donor!r} in the target script.")
        inherited[chr(number)] = count
    return inherited


def mark_languages(table):
    records = table.ScriptList.ScriptRecord
    scripts = {record.ScriptTag: record.Script for record in records}
    selected = scripts.get("cyrl")
    if selected is None:
        # Keep the lookups that a Cyrillic run would previously receive from script fallback.
        fallback = effective_script(scripts, ord("а"))
        if fallback is None:
            selected = otTables.Script()
            selected.DefaultLangSys = None
            selected.LangSysRecord = []
        else:
            selected = deepcopy(fallback)
        record = otTables.ScriptRecord()
        record.ScriptTag = "cyrl"
        record.Script = selected
        records.append(record)
        records.sort(key=lambda item: item.ScriptTag)
    if selected.DefaultLangSys is None:
        language = otTables.LangSys()
        language.LookupOrder = None
        language.ReqFeatureIndex = 0xFFFF
        language.FeatureIndex = []
        selected.DefaultLangSys = language
    return language_systems(selected)


def append_mark_positions(source, candidate, gpos, gdef, positions, alternates):
    names = cmap(candidate)
    axis_tags = [axis.axisTag for axis in source["fvar"].axes] if "fvar" in source else []
    by_mark = {}
    for number, marks in positions.items():
        bases = alternates.get(number, (names[number],))
        for mark, masters in marks.items():
            locations, values = zip(*masters)
            devices = [None, None]
            if any(point != values[0] for point in values):
                model = VariationModel([normalized_master(source, location) for location in locations],
                                       axisOrder=axis_tags)
                if gdef is None:
                    gdef = kerning_gdef(source, axis_tags)
                for dim, coordinates in enumerate(zip(*values)):
                    if len(set(coordinates)) > 1:
                        deltas = model.getDeltas(coordinates, round=otRound)
                        index = append_metric_delta(gdef.table.VarStore, axis_tags, model.supports[1:], deltas[1:])
                        devices[dim] = buildVarDevTable(index)
            anchor = buildAnchor(*values[0], deviceX=devices[0], deviceY=devices[1])
            rows = by_mark.setdefault(names[mark], {})
            for name in bases:
                if name in rows:
                    raise ValueError(f"{chr(number)}: multiple source mark characters map to {names[mark]!r}.")
                rows[name] = {0: anchor}
    glyph_map = candidate.getReverseGlyphMap()
    subtables = [buildMarkBasePosSubtable({mark: (0, buildAnchor(0, 0))}, rows, glyph_map)
                 for mark, rows in sorted(by_mark.items())]
    lookup = buildLookup(subtables, table="GPOS", extension=True)
    append_position_lookup(gpos.table, mark_languages(gpos.table), lookup, "mark", True)
    return gdef


def rename(font, family, style=None):
    names = font["name"]
    style = style or names.getBestSubFamilyName() or "Regular"
    ps_family = re.sub(r"[^A-Za-z0-9-]", "", family)
    ps_style = re.sub(r"[^A-Za-z0-9-]", "", style) or "Regular"
    postscript = f"{ps_family}-{ps_style}"
    if not ps_family or len(postscript) > 63:
        raise ValueError("Choose a short family name with ASCII letters or numbers.")
    new_names = {
        1: family, 2: style, 3: f"{postscript};font-extend",
        4: f"{family} {style}", 6: postscript,
        16: family, 17: style, 18: f"{family} {style}", 21: family, 22: style,
    }
    if "fvar" in font:
        new_names[25] = ps_family
        for instance in font["fvar"].instances:
            name_id = instance.postscriptNameID
            if name_id >= 256 and name_id != 0xFFFF:
                suffix = f"-{name_id}"
                new_names[name_id] = ps_family[:63-len(suffix)] + suffix
    names.names = [record for record in names.names if record.nameID not in new_names]
    for name_id, value in new_names.items():
        names.setName(value, name_id, 3, 1, 0x409)
        names.setName(value, name_id, 0, 4, 0)
    if "CFF " in font:
        font["CFF "].cff.fontNames[0] = postscript


def update_font_bounds(font):
    head = font["head"]
    if "glyf" in font:
        # New outlines already have bounds. Recalculating every glyf record can
        # change legacy bounds used by the source font's hinting programs.
        original_flags = head.flags
        font["maxp"].recalc(font)
        head.flags = original_flags
    else:
        top = cff_top(font)
        top.recalcFontBBox()
        head.xMin, head.yMin, head.xMax, head.yMax = top.FontBBox
    font["hhea"].recalc(font)
    if "vhea" in font:
        font["vhea"].recalc(font)
    font.recalcBBoxes = False


def exact_copy_donors(font, patches, masters, characters, purpose):
    donors = {}
    for char in dict.fromkeys(unicodedata.normalize("NFC", characters)):
        number = ord(char)
        patch = patches.get(number)
        if patch is None or number in masters:
            raise ValueError(f"{char}: {purpose} require a new GLIF copied from one donor.")
        data, recording = patch
        donor = exact_component(recording)
        if donor not in font["hmtx"].metrics or data.width != font["hmtx"][donor][0]:
            raise ValueError(f"{char}: {purpose} require an exact copy of the donor with its original width.")
        donors[number] = donor
    return donors


def read_axis_drawings(font, manifest, patches, donors):
    authored = {}
    if manifest is None:
        return authored
    entries = json.loads(manifest.read_text(encoding="utf-8"))
    if not isinstance(entries, dict) or not entries:
        raise ValueError(f"{manifest}: expected an object assigning axis drawings to new characters.")
    for char, entry in entries.items():
        number = codepoint(char)
        if number not in patches or number in donors:
            raise ValueError(f"{manifest}: {char!r} must have one base GLIF and one axis recipe.")
        if (not isinstance(entry, dict) or set(entry) != {"donor", "alternates"}
                or not isinstance(entry["donor"], str) or entry["donor"] not in font["hmtx"].metrics
                or not isinstance(entry["alternates"], dict) or not entry["alternates"]):
            raise ValueError(f"{manifest}: {char!r} needs a donor glyph name and alternate drawings.")
        donors[number] = entry["donor"]
        states = {}
        for glyph, paths in entry["alternates"].items():
            if (not isinstance(paths, dict) or set(paths) != {"glyphs", "masters"}
                    or not all(isinstance(value, str) and value for value in paths.values())):
                raise ValueError(f"{manifest}: {glyph!r} needs paths to glyphs and masters.")
            drawings = read_patches(manifest.parent / paths["glyphs"], font)
            masters = read_masters(font, manifest.parent / paths["masters"], drawings)
            if number not in drawings or number not in masters:
                raise ValueError(f"{manifest}: {glyph!r} needs a default drawing and masters for {chr(number)!r}.")
            states[glyph] = (drawings[number], masters[number])
        authored[number] = states
    return authored


def add_patches_with_axis_alternates(font, patches, masters, colors, svg, exact, manifest):
    donors = exact_copy_donors(font, patches, masters, exact, "axis alternates")
    authored = read_axis_drawings(font, manifest, patches, donors)
    source_mapping = cmap(font) if donors else None
    vertical = vertical_templates(font) if authored else {}
    copies = add_patches(font, patches, masters, colors, svg)
    coverage = {}

    def append_alternate(number, name, donor):
        if number not in authored:
            append_variable_copy(font, name, font["hmtx"][donor][0], donor)
            return
        patch, masters = authored[number][donor]
        append_master_patch(font, number, name, patch, masters, vertical)
        coverage.setdefault(chr(number), {})[name] = master_coverage(font, {number: masters})[chr(number)]

    alternates = extend_axis_alternates(font, source_mapping, cmap(font), donors, authored,
                                        append_alternate) if donors else {}
    for states in coverage.values():
        for name, item in states.items():
            item["glyph_id"] = font.getGlyphID(name)
    return copies, alternates, coverage


def build_font(args, master_override=None):
    with open_font(args.font) as font:
        device_tables = {tag: font[tag] for tag in DEVICE_TABLES if tag in font}
        if device_tables and ("glyf" not in font or "fvar" in font):
            raise ValueError("Legacy device metrics require static TrueType outlines.")
        patches = read_patches(args.glyphs, font)
        masters = read_masters(font, args.masters, patches) if args.masters else {}
        if master_override is not None:
            number, manifest = master_override
            alternative = read_masters(font, manifest, patches)
            if alternative.keys() != {number}:
                raise ValueError(f"{manifest}: the variant masters must contain only {chr(number)!r}.")
            masters.update(alternative)
        coverage = master_coverage(font, masters) if masters else {}
        added = "".join(map(chr, patches))
        pairs = read_kerning(args.kerning, font, patches) if args.kerning else {}
        mark_donors = exact_copy_donors(font, patches, masters, getattr(args, "mark_anchors", ""), "mark anchors")
        mark_recipe = getattr(args, "mark_positions", None)
        positions = read_mark_positions(mark_recipe, font, patches) if mark_recipe else {}
        if positions.keys() & mark_donors.keys():
            raise ValueError("Choose authored positions or inherited mark anchors for each letter.")
        recipes = read_color_layers(args.color_layers, font, patches) if args.color_layers else {}
        svg_drawings = read_svg_glyphs(args.svg_glyphs, patches) if args.svg_glyphs else {}
        old_names = font.getGlyphOrder()[:] if device_tables else ()
        color_copies, alternates, alternate_coverage = add_patches_with_axis_alternates(
            font, patches, masters, recipes, svg_drawings, getattr(args, "axis_alternates", ""),
            getattr(args, "axis_drawings", None),
        )
        if recipes:
            append_authored_layers(font, recipes)
        if device_tables:
            mapping = cmap(font)
            new_glyphs = device_glyphs(font, {ord(char): mapping[ord(char)] for char in added}, old_names)
            for tag, field, value in device_properties(device_tables, font, new_glyphs):
                setattr(device_tables[tag], field, value)
        mark_anchors = {}
        if pairs or mark_donors or positions:
            gpos, gdef = (gpos_with_kerning(font, font, pairs, alternates) if pairs else (gpos_table(font), None))
            if mark_donors:
                mark_anchors = inherit_mark_anchors(font, gpos, mark_donors, alternates)
            if positions:
                gdef = append_mark_positions(font, font, gpos, gdef, positions, alternates)
            font["GPOS"] = gpos
            if gdef is not None:
                font["GDEF"] = gdef
        font["OS/2"].recalcUnicodeRanges(font)
        font["OS/2"].recalcCodePageRanges(font)
        rename(font, args.family)
        if "DSIG" in font:
            del font["DSIG"]
        if "fvar" in font:
            font.recalcBBoxes = False
        else:
            update_font_bounds(font)
        write_font(font, args.output, args.font)
    result = {"output": str(args.output), "added": added}
    if color_copies:
        result["color_copies"] = color_copies
    if recipes:
        result["authored_color_layers"] = {chr(number): len(layers) for number, layers in recipes.items()}
    if svg_drawings:
        result["authored_svg_glyphs"] = "".join(map(chr, svg_drawings))
    if masters:
        result["drawn_variable_glyphs"] = "".join(map(chr, masters))
        result["master_coverage"] = coverage
    if alternates:
        result["axis_alternates"] = {chr(number): len(names) - 1 for number, names in alternates.items()}
    if alternate_coverage:
        result["axis_master_coverage"] = alternate_coverage
    if mark_anchors:
        result["mark_anchors"] = mark_anchors
    if positions:
        result["mark_positions"] = {chr(number): len(marks) for number, marks in positions.items()}
    return result


def build(args):
    print(json.dumps(build_font(args), ensure_ascii=False))


def pillow_font(path, size):
    if not features.check("raqm"):
        raise ValueError("Pillow with RAQM is required for OpenType-aware rendering.")
    return ImageFont.truetype(str(path), size, layout_engine=ImageFont.Layout.RAQM)


def reference_card(source, output, font, chars, location, heights, sections):
    if not chars:
        raise ValueError("No matching reference characters are available.")
    absent = [char for char in chars if ord(char) not in cmap(font)]
    if absent:
        raise ValueError(f"Reference card lacks these characters: {''.join(absent)}")
    if len(chars) > 30:
        raise ValueError("Show up to 30 references at a time.")
    tile = 200
    columns = min(5, len(chars))
    image = Image.new("RGB", (columns * tile, ((len(chars) + columns - 1) // columns) * tile), "#fff")
    draw = ImageDraw.Draw(image)
    glyph_font = pillow_font(source, 100)
    if location:
        glyph_font.set_variation_by_axes(list(location.values()))
    units = font["head"].unitsPerEm
    for index, char in enumerate(chars):
        x, y = index % columns * tile, index // columns * tile
        base = y + 131
        metrics = glyph_data(font, ord(char), location=location)
        for height in (0, *heights):
            position = base - round(height * 100 / units)
            draw.line((x + 12, position, x + tile - 12, position), fill="#a9bbc6")
        for section in sections.get(char, ()):
            position = round(section["at"] * 100 / units)
            if section["axis"] == "y" and y + 8 <= base-position <= y + 148:
                draw.line((x + 12, base-position, x + tile - 12, base-position), fill="#b0754b")
            elif section["axis"] == "x" and x + 12 <= x + 46+position <= x + tile - 12:
                draw.line((x + 46+position, y + 8, x + 46+position, y + 148), fill="#b0754b")
        draw.text((x + 46, base), char, font=glyph_font, anchor="ls", fill="#171c26")
        draw.text((x + 12, y + 157), f"{metrics['code']}  width {metrics['width']}", fill="#333")
        draw.text((x + 12, y + 177), f"left {metrics['left']}  right {round(metrics['right'] or 0)}", fill="#333")
    output.parent.mkdir(parents=True, exist_ok=True)
    image.save(output)


def render_line(path, size, text, location=None):
    face = pillow_font(path, size)
    if location is not None:
        face.set_variation_by_axes(list(location))
    left, top, right, bottom = face.getbbox(text, anchor="ls")
    image = Image.new("L", (max(1, right - left + 24), max(1, bottom - top + 24)))
    ImageDraw.Draw(image).text((12-left, 12-top), text, font=face, anchor="ls", fill=255)
    return image, face.getlength(text), (left, top, right, bottom)


def identical_lines(before, after):
    image_before, advance_before, bounds_before = before
    image_after, advance_after, bounds_after = after
    return (advance_before, bounds_before) == (advance_after, bounds_after) and not ImageChops.difference(
        image_before, image_after
    ).getbbox()


def ink_components(image):
    pixels = {
        (index % image.width, index // image.width)
        for index, value in enumerate(image.get_flattened_data())
        if value >= 128
    }
    count = 0
    while pixels:
        count += 1
        pending = [pixels.pop()]
        while pending:
            x, y = pending.pop()
            for neighbor in ((x - 1, y), (x + 1, y), (x, y - 1), (x, y + 1)):
                if neighbor in pixels:
                    pixels.remove(neighbor)
                    pending.append(neighbor)
    return count


def count_counters(image):
    width, height = image.size
    clear = {
        (index % width, index // width)
        for index, value in enumerate(image.get_flattened_data())
        if value < 128
    }
    counters = 0
    while clear:
        pending = [clear.pop()]
        touches_border = False
        while pending:
            x, y = pending.pop()
            if x in (0, width-1) or y in (0, height-1):
                touches_border = True
            for dx in (-1, 0, 1):
                for dy in (-1, 0, 1):
                    neighbor = (x+dx, y+dy)
                    if neighbor in clear:
                        clear.remove(neighbor)
                        pending.append(neighbor)
        if not touches_border:
            counters += 1
    return counters


def tight_pairs(path, pairs, location=None):
    warnings = []
    characters = set("".join(pairs))
    for size in (14, 18, 24):
        separate_counts = {
            char: ink_components(render_line(path, size, char, location)[0])
            for char in characters
        }
        for pair in pairs:
            separate = sum(separate_counts[char] for char in pair)
            together = ink_components(render_line(path, size, pair, location)[0])
            if together < separate:
                warnings.append({"pair": pair, "size_px": size})
    return warnings


def kerned_advance(face, pair):
    import uharfbuzz as hb

    def advance(enabled):
        buffer = hb.Buffer()
        buffer.add_str(pair)
        buffer.guess_segment_properties()
        hb.shape(face, buffer, {"kern": enabled})
        return sum(item.x_advance for item in buffer.glyph_positions)

    return advance(True) - advance(False)


def check_kerning(path, pairs):
    import uharfbuzz as hb

    face = hb.Font(hb.Face(path.read_bytes()))
    errors = []
    for pair, masters in pairs.items():
        for location, amount in masters:
            face.set_variations(location)
            delta = kerned_advance(face, pair)
            if delta != amount:
                details = f" at {location}" if location else ""
                errors.append(f"{pair}{details}: expected kerning {amount}, got {delta}.")
    return errors


def check_mark_positions(path, candidate, positions, alternates):
    import uharfbuzz as hb

    face = hb.Font(hb.Face(path.read_bytes()))
    names = cmap(candidate)
    errors = []
    for number, marks in positions.items():
        bases = {candidate.getGlyphID(name) for name in alternates.get(number, (names[number],))}
        for mark, masters in marks.items():
            base, sign = chr(number), chr(mark)
            separate = has_composed_mark(face, number, mark)
            for location, expected in masters:
                face.set_variations(location)
                shaped = shape_mark(face, number, mark, separate=separate)
                if shaped is None or shaped.base_id not in bases:
                    errors.append(f"{base + sign} at {location}: the requested base and mark did not shape separately.")
                    continue
                if list(shaped.position) != expected or any(shaped.advance):
                    errors.append(f"{base + sign} at {location}: expected mark at {expected} with zero advance, "
                                  f"got {list(shaped.position)} and advances {list(shaped.advance)}.")
    return errors


def changed_outlines(original, candidate, old_order, errors):
    source_tag = outline_tag(original)
    if source_tag != outline_tag(candidate):
        errors.append("Source outline format changed.")
        return []
    if source_tag == "glyf":
        old = original["glyf"]
        new = candidate["glyf"]
        return [name for name in old_order if name not in new
                or old[name].compile(old, recalcBBoxes=False) != new[name].compile(new, recalcBBoxes=False)]

    old_top = cff_top(original)
    new_top = cff_top(candidate)
    old = old_top.CharStrings
    new = new_top.CharStrings
    if getattr(old_top, "ROS", None) != getattr(new_top, "ROS", None):
        errors.append("Original CFF character registry changed.")
    if getattr(old_top, "FontMatrix", None) != getattr(new_top, "FontMatrix", None):
        errors.append("Original CFF top font matrix changed.")
    if subroutine_bytes(old.globalSubrs) != subroutine_bytes(new.globalSubrs):
        errors.append("Original global CFF subroutines changed.")
    old_selection = list(getattr(getattr(old_top, "FDSelect", None), "gidArray", []))
    new_selection = list(getattr(getattr(new_top, "FDSelect", None), "gidArray", []))
    if old_selection != new_selection[:len(old_order)]:
        errors.append("Original CFF font dictionary assignments changed.")
    if cff_dictionary_content(old_top) != cff_dictionary_content(new_top):
        errors.append("Original CFF font matrices, private dictionaries or local subroutines changed.")
    return [name for name in old_order if name not in new.charStrings or old[name].bytecode != new[name].bytecode]


def subroutine_bytes(subroutines):
    return [item.bytecode for item in subroutines]


def private_content(private):
    values = {key: value for key, value in private.rawDict.items() if key != "Subrs"}
    return values, subroutine_bytes(getattr(private, "Subrs", ()))


def cff_dictionary_content(top):
    dictionaries = getattr(top, "FDArray", None)
    if dictionaries is None:
        return [(None, private_content(top.Private))]
    return [(getattr(item, "FontMatrix", None), private_content(item.Private)) for item in dictionaries]


def source_control_text(mapping, extra):
    latin = [line for line in LATIN_CONTROL if all(ord(char) in mapping for char in line)]
    invalid = ["".join(dict.fromkeys(char for char in line if ord(char) not in mapping)) for line in extra]
    if any(invalid):
        raise ValueError(f"Source control text contains unmapped characters: {''.join(filter(None, invalid))!r}.")
    lines = list(dict.fromkeys([*latin, *extra]))
    if not lines:
        sample = "".join(
            chr(number) for number in sorted(mapping)
            if not chr(number).isspace() and unicodedata.category(chr(number)) not in {"Cc", "Cf", "Cs", "Cn"}
        )[:24]
        if sample:
            lines.append(sample)
    return latin, lines


def check_rebuilt_outlines(args, candidate):
    if not args.glyphs:
        raise ValueError("Checking masters, axis alternates or authored color drawings requires --glyphs.")
    buffer = BytesIO()
    with open_font(args.font) as prepared:
        patches = read_patches(args.glyphs, prepared)
        masters = read_masters(prepared, args.masters, patches) if args.masters else {}
        colors = read_color_layers(args.color_layers, prepared, patches) if args.color_layers else {}
        svg_drawings = read_svg_glyphs(args.svg_glyphs, patches) if args.svg_glyphs else {}
        _, alternates, _ = add_patches_with_axis_alternates(
            prepared, patches, masters, colors, svg_drawings, args.axis_alternates, args.axis_drawings,
        )
        if colors:
            append_authored_layers(prepared, colors)
        for tag in DEVICE_TABLES:
            if tag in prepared:
                del prepared[tag]  # The source device records are checked independently.
        if "fvar" in prepared:
            prepared.recalcBBoxes = False
        else:
            update_font_bounds(prepared)
        prepared.save(buffer)
    buffer.seek(0)
    errors = []
    with TTFont(buffer) as expected:
        order = expected.getGlyphOrder()
        if candidate.getGlyphOrder() != order or cmap(expected) != cmap(candidate):
            return ["Glyphs or Unicode mapping differ from the requested drawings."], alternates
        changed = changed_outlines(expected, candidate, order, errors)
        for tag in ("hmtx", "vmtx"):
            if (tag in expected) != (tag in candidate) or (
                tag in expected and expected[tag].metrics != candidate[tag].metrics
            ):
                errors.append(f"{tag} differs from the requested drawings.")
        if changed:
            errors.append("Outlines differ from the requested drawings: " + ", ".join(changed[:10]))
        for tag in ("gvar", "HVAR", "VVAR", "CFF2"):
            if (tag in expected) != (tag in candidate) or (
                tag in expected and expected.getTableData(tag) != candidate.getTableData(tag)
            ):
                errors.append(f"{tag} differs from the requested masters.")
        if (args.axis_alternates or args.axis_drawings) and (
            "GSUB" not in candidate or candidate.getTableData("GSUB") != expected.getTableData("GSUB")
        ):
            errors.append("GSUB does not match the source plus the requested axis alternates.")
        if "COLR" in expected and "COLR" in candidate and (
            ColorGlyphs(expected).compile(expected) != ColorGlyphs(candidate).compile(candidate)
        ):
            errors.append("COLR paints differ from the requested color layers.")
    return errors, alternates


def check(args):
    if args.svg_glyphs and not args.glyphs:
        raise ValueError("Checking authored SVG drawings requires --glyphs with the matching GLIF directory.")
    has_axis_alternates = bool(args.axis_alternates or args.axis_drawings)
    if has_axis_alternates and not args.glyphs:
        raise ValueError("Checking axis alternates requires --glyphs with the matching GLIF directory.")
    has_marks = bool(args.mark_anchors or args.mark_positions)
    if has_marks and not args.glyphs:
        raise ValueError("Checking marks requires --glyphs with the matching GLIF directory.")
    errors = []
    raster_differences = []
    raster_diagnostics = []
    mark_anchors = {}
    with open_font(args.font) as original, open_font(args.candidate) as candidate:
        old_order = original.getGlyphOrder()
        order_preserved = candidate.getGlyphOrder()[:len(old_order)] == old_order
        if not order_preserved:
            errors.append("Original glyph order changed.")
        old_tables = unicode_tables(original)
        new_tables = unicode_tables(candidate)
        for key, mapping in old_tables.items():
            current = new_tables.get(key, {})
            if any(current.get(number) != name for number, name in mapping.items()):
                errors.append(f"Original Unicode mapping changed: {key}.")
        layout_tables = ("fpgm", "prep", "cvt ", "gasp")
        if not has_axis_alternates:
            layout_tables += ("GSUB",)
        if not args.kerning:
            if not has_marks:
                layout_tables += ("GPOS",)
            if not args.mark_positions:
                layout_tables += ("GDEF",)
        for table in layout_tables:
            if (table in original) != (table in candidate) or (
                table in original and original.getTableData(table) != candidate.getTableData(table)
            ):
                errors.append(f"Original layout or hinting table changed: {table}.")
        differing_metrics = []
        for tag in ("hmtx", "vmtx"):
            if (tag in original) != (tag in candidate):
                errors.append(f"Original metrics table presence changed: {tag}.")
            elif tag in original:
                old_metrics = original[tag].metrics
                new_metrics = candidate[tag].metrics
                differing_metrics.extend(name for name in old_order if new_metrics.get(name) != old_metrics[name])
        differing = sorted(set(differing_metrics + changed_outlines(original, candidate, old_order, errors)))
        if differing:
            errors.append("Original glyphs changed: " + ", ".join(differing[:10]))
        if order_preserved:
            errors.extend(check_variations(original, candidate, old_order))
        present = cmap(candidate)
        source_mapping = cmap(original)
        old_names = set(old_order)
        new_numbers = {number for number, name in present.items() if number not in source_mapping and name not in old_names}
        alternates = {}
        if order_preserved:
            if any(tag in original or tag in candidate for tag in DEVICE_TABLES):
                new_glyphs = device_glyphs(candidate, {number: present[number] for number in new_numbers}, old_names)
                errors.extend(check_device_metrics(original, candidate, new_glyphs))
            requested_colors = None
            patches = {}
            check_drawings = "COLR" in original or "SVG " in original or args.svg_glyphs
            if args.glyphs and (check_drawings or args.mark_anchors):
                patches = read_patches(args.glyphs, original)
            if args.glyphs and check_drawings:
                missing_patches = patches.keys() - new_numbers
                if missing_patches:
                    errors.append("Missing glyphs from color patches: " + "".join(chr(n) for n in sorted(missing_patches)))
                aliases = {data.name: present[number] for number, (data, _) in patches.items() if number in new_numbers}
                requested_colors = {aliases[data.name]: source if source in old_names else aliases.get(source, source)
                                    for data, recording in patches.values()
                                    if data.name in aliases and (source := exact_component(recording)) is not None}
            recipes = read_color_layers(args.color_layers, original, new_numbers) if args.color_layers else {}
            svg_drawings = read_svg_glyphs(args.svg_glyphs, new_numbers) if args.svg_glyphs else {}
            svg_requested = requested_colors
            if svg_requested is not None and (recipes or svg_drawings):
                authored_names = {present[number] for number in recipes.keys() | svg_drawings.keys()}
                svg_requested = {target: source for target, source in svg_requested.items()
                                 if target not in authored_names}
            errors.extend(check_svg_glyphs(original, candidate, svg_requested,
                                           {candidate.getGlyphID(present[number]): drawing
                                            for number, drawing in svg_drawings.items()}))
            rebuild = args.masters or has_axis_alternates or has_marks or svg_drawings or (recipes and (
                "fvar" in original or any(not isinstance(fill, int) for layers in recipes.values() for fill, _, _ in layers)
            ))
            authored = {}
            if rebuild:
                rebuild_errors, alternates = check_rebuilt_outlines(args, candidate)
                errors.extend(rebuild_errors)
                requested_colors = None
            elif recipes:
                authored = verify_authored_layers(candidate, recipes, old_names, patches, errors)
            errors.extend(check_color_glyphs(original, candidate, old_names, requested_colors, authored))
        pairs = read_kerning(args.kerning, original, new_numbers) if args.kerning else {}
        positions = read_mark_positions(args.mark_positions, original, new_numbers) if args.mark_positions else {}
        if (pairs or has_marks) and order_preserved and not ((has_axis_alternates or has_marks) and errors):
            expected, gdef = (gpos_with_kerning(original, candidate, pairs, alternates)
                              if pairs else (gpos_table(original), None))
            if args.mark_anchors:
                masters = read_masters(original, args.masters, patches) if args.masters else {}
                donors = exact_copy_donors(original, patches, masters, args.mark_anchors, "mark anchors")
                if positions.keys() & donors.keys():
                    raise ValueError("Choose authored positions or inherited mark anchors for each letter.")
                mark_anchors = inherit_mark_anchors(candidate, expected, donors, alternates)
            if positions:
                gdef = append_mark_positions(original, candidate, expected, gdef, positions, alternates)
            if "GPOS" not in candidate or candidate.getTableData("GPOS") != expected.compile(candidate):
                features = " and ".join(label for rules, label in (
                    (pairs, "kerning pairs"), (mark_anchors, "mark anchors"), (positions, "mark positions"),
                ) if rules)
                errors.append(f"GPOS does not match the source plus the requested {features}.")
            expected_gdef = gdef.compile(candidate) if gdef else (
                original.getTableData("GDEF") if "GDEF" in original else None
            )
            current_gdef = candidate.getTableData("GDEF") if "GDEF" in candidate else None
            if expected_gdef != current_gdef:
                errors.append("GDEF does not match the source plus the requested positioning variations.")
            if pairs and not errors:
                errors.extend(check_kerning(args.candidate, pairs))
            if positions and not errors:
                errors.extend(check_mark_positions(args.candidate, candidate, positions, alternates))
        missing = "".join(ch for ch in args.chars if ord(ch) not in present)
        if missing:
            errors.append("Missing characters: " + missing)
        canonical_equivalents = []
        for char in dict.fromkeys(args.chars):
            if ord(char) not in present:
                continue
            rendered = render_line(args.candidate, 64, char)
            if not rendered[0].getbbox():
                errors.append(f"No visible outline for {char!r}.")
            decomposed = unicodedata.normalize("NFD", char)
            if decomposed != char and ord(decomposed[0]) in present:
                canonical_equivalents.append(char)
                if not identical_lines(rendered, render_line(args.candidate, 64, decomposed)):
                    errors.append(f"{char}: decomposed input renders differently.")
        added = "".join(ch for ch in RUSSIAN if ord(ch) in present and ord(ch) not in source_mapping)
        missing_ru = "".join(ch for ch in RUSSIAN if ord(ch) not in present)
        latin, corpus = source_control_text(source_mapping, args.control_text)
        if not corpus:
            errors.append("Source has no printable glyphs for a control sample.")
        samples = [(size, text, None) for text in corpus for size in (14, 24, 48, 96)]
        axes = [axis.axisTag for axis in original["fvar"].axes] if "fvar" in original else []
        sampled = []
        if not errors and "fvar" in original:
            sampled = variation_locations(original)
            for location in sampled:
                samples.extend((36, text, location) for text in corpus)
        affected_scripts = {script(number) for number in new_numbers} - {"Zinh", "Zyyy", "Zzzz"}
        raster_probe = None
        for size, text, location in samples:
            before = render_line(args.font, size, text, location)
            after = render_line(args.candidate, size, text, location)
            if identical_lines(before, after):
                continue
            coords = dict(zip(axes, location)) if location else {}
            if raster_probe is None:
                from font_extend.proof.source_raster import SourceRasterComparison

                raster_probe = SourceRasterComparison(args.font, args.candidate, old_order, source_mapping)
            sample = {"text": text, "size_px": size, "axes": coords}
            diagnosis = raster_probe.compare(text, size, coords)
            raster_diagnostics.append({**sample, **diagnosis})
            text_scripts = {script(ord(char)) for char in text} - {"Zinh", "Zyyy", "Zzzz"}
            if (not errors and diagnosis["cause"] == "auto_hinting"
                    and text_scripts and text_scripts <= affected_scripts):
                raster_differences.append(sample)
            else:
                details = f" at axes {coords}" if coords else ""
                errors.append(f"Source raster changed at {size}px{details}: {text}")
        spacing_warnings = tight_pairs(args.candidate, pairs) if pairs and not errors else []
        if pairs and not errors:
            pairs_by_location = {}
            for pair, masters in pairs.items():
                for location, _ in masters[1:]:
                    pairs_by_location.setdefault(tuple(location.items()), []).append(pair)
            for values, variants in pairs_by_location.items():
                for warning in tight_pairs(args.candidate, variants, tuple(value for _, value in values)):
                    spacing_warnings.append({**warning, "axes": dict(values)})
    inherited = {"mark_anchors": mark_anchors} if args.mark_anchors else {}
    if args.mark_positions:
        inherited["mark_positions"] = {chr(number): len(marks) for number, marks in positions.items()}
    print(json.dumps({"pass": not errors, "original_glyphs": len(old_order), "latin_lines": len(latin),
                      "control_lines": len(corpus), "axis_samples": len(sampled),
                      "added_ru": added, "missing_ru": missing_ru, "kerning_pairs": len(pairs),
                      "possible_touches": spacing_warnings, "source_raster_differences": raster_differences,
                      "source_raster_diagnostics": raster_diagnostics,
                      "canonical_equivalents": "".join(canonical_equivalents), **inherited,
                      "errors": errors}, ensure_ascii=False, indent=2))
    return bool(errors)


def axis_grid_locations(font, settings, fixed, location):
    if "fvar" not in font or len(settings) > 2:
        raise ValueError("--axis-grid accepts one or two axes of a variable font.")
    grid = {}
    fixed_tags = {setting.partition("=")[0] for setting in fixed}
    for setting in settings:
        tag, separator, values = setting.partition("=")
        if not separator or tag in grid:
            raise ValueError(f"Expected a different TAG=VALUE,VALUE axis for each --axis-grid: {setting}")
        if tag in fixed_tags:
            raise ValueError("Use either --axis or --axis-grid for each axis.")
        positions = [axis_location(font, [f"{tag}={value}"])[1][tag] for value in values.split(",")]
        if len(positions) != len(set(positions)) or len(positions) < 2:
            raise ValueError(f"Give at least two distinct values for {tag}.")
        grid[tag] = positions
    columns = len(next(iter(grid.values())))
    rows = math.prod(len(values) for values in grid.values()) // columns
    if rows * columns > 25:
        raise ValueError("Use up to 25 grid cells.")
    tags = tuple(reversed(grid))
    locations = [
        {**location, **dict(zip(tags, values))}
        for values in product(*(grid[tag] for tag in tags))
    ]
    return columns, locations


def save_preview_grid(path, output, texts, sizes, columns, locations, optics):
    label_font = ImageFont.load_default(size=16)
    panels = []
    for location in locations:
        label = " / ".join("opsz follows size" if optics and tag == "opsz" else f"{tag} {value:g}"
                           for tag, value in location.items())
        lines = [render_line(path, size, text, tuple(optical_location(location, optics, size).values()))[0]
                 for size in sizes for text in texts]
        panels.append((label, lines))
    width = max(
        max(math.ceil(label_font.getlength(label)) + 32, *(line.width + 12 for line in lines))
        for label, lines in panels
    )
    height = max(sum(line.height for line in lines) + 35 for _, lines in panels)
    rows = len(locations) // columns
    if width * columns * height * rows > 30_000_000:
        raise ValueError("The PNG grid is too large. Use shorter lines or smaller sizes.")
    canvas = Image.new("L", (width * columns, height * rows), 255)
    draw = ImageDraw.Draw(canvas)
    for index, (label, lines) in enumerate(panels):
        x, y = index % columns * width, index // columns * height
        draw.rectangle((x, y, x + width - 1, y + height - 1), outline=215)
        draw.text((x + 16, y + 9), label, font=label_font, fill=80)
        y += 30
        for line in lines:
            canvas.paste(0, (x + 6, y, x + 6 + line.width, y + line.height), line)
            y += line.height
    canvas.save(output)


def save_preview_comparison(args, samples, columns):
    rows = []
    for size in args.size:
        coordinates = [tuple(optical_location(location, optics, size).values()) or None
                       for _, location, _, optics in columns]
        for text, missing in samples:
            rendered = [
                None if absent else render_line(path, size, text, axes)
                for (path, _, _, _), axes, absent in zip(columns, coordinates, (missing, ""))
            ]
            bounds = [line[2] for line in rendered if line is not None]
            left = min(0, *(box[0] for box in bounds))
            top = min(0, *(box[1] for box in bounds))
            right = max(0, *(box[2] for box in bounds))
            bottom = max(0, *(box[3] for box in bounds))
            rows.append((size, missing, rendered, left, top, max(240, right-left+48), bottom-top+32))
    width = max(row[-2] for row in rows)
    height = sum(row[-1] for row in rows) + 35 * len(args.size)
    if 2 * width * height > 30_000_000:
        raise ValueError("The PNG comparison is too large. Use shorter lines or smaller sizes.")
    canvas = Image.new("L", (2 * width, height), 255)
    draw = ImageDraw.Draw(canvas)
    label = ImageFont.load_default(size=14)
    y = 0
    for row_index, (size, missing, rendered, left, top, _, row_height) in enumerate(rows):
        if row_index % len(samples) == 0:
            for index, title in enumerate(("Before", "After")):
                _, location, _, optics = columns[index]
                optical_label = f" · opsz {optical_location(location, optics, size)['opsz']:g}" if optics else ""
                draw.text((index * width + 16, y + 10), f"{title} · {size} px{optical_label}", font=label, fill=80)
            y += 35
        for index, line in enumerate(rendered):
            x = index * width + 12
            if line is None:
                codes = " ".join(f"U+{ord(char):04X}" for char in missing)
                draw.text((x+12, y+10), f"Missing {codes}", font=label, fill=100)
                continue
            mask, _, (ink_left, ink_top, _, _) = line
            offset = (x + ink_left-left, y + ink_top-top)
            canvas.paste(0, (*offset, offset[0]+mask.width, offset[1]+mask.height), mask)
        y += row_height
    draw.line((width, 0, width, height), fill=220)
    canvas.save(args.output)


def preview_comparison(args, texts, location, family, optics):
    with open_font(args.before) as source:
        before_axes, before_location = axis_location(source, args.axis if "fvar" in source else [])
        before_optics = optical_bounds(before_axes, args.optical_size)
        before_mapping = cmap(source)
        before_family = source["name"].getBestFamilyName()
        before_palette = None
        if args.palette is not None and "CPAL" in source and args.palette < len(source["CPAL"].palettes):
            before_palette = args.palette
    samples = [(text, "".join(dict.fromkeys(char for char in text if ord(char) not in before_mapping)))
               for text in texts]
    columns = [(args.before, before_location, before_palette, before_optics), (args.font, location, args.palette, optics)]
    if args.output.suffix.lower() == ".png":
        save_preview_comparison(args, samples, columns)
        return
    styles = []
    for label, (path, axes, palette, _) in zip(("before", "after"), columns):
        data = base64.b64encode(path.read_bytes()).decode("ascii")
        subtype = "otf" if path.suffix.lower() == ".otf" else "ttf"
        styles.extend((
            f"@font-face{{font-family:{label};src:url(data:font/{subtype};base64,{data})}}",
            f".{label}{{font-family:{label};font-variation-settings:{css_axes(axes)}}}",
        ))
        if palette is not None:
            styles.extend((
                f"@font-palette-values --{label}{{font-family:{label};base-palette:{palette}}}",
                f".{label}{{font-palette:--{label}}}",
            ))
    sections = []
    for size in args.size:
        before_settings = optical_css(before_location, before_optics, size)
        after_settings = optical_css(location, optics, size)
        before_style = f' style="{before_settings}"' if before_settings else ""
        after_style = f' style="{after_settings}"' if after_settings else ""
        paragraphs = []
        for text, missing in samples:
            sample = html.escape(text) or "&nbsp;"
            before = (f'<p class="missing">Нет букв · {html.escape(missing)}</p>' if missing
                      else f'<p class="before sample"{before_style}>{sample}</p>')
            paragraphs.append(f'{before}<p class="after sample"{after_style}>{sample}</p>')
        sections.append(
            f'<section><h2>{size} px</h2><div class="columns" style="--size:{size}px">'
            f'<h3>До · {html.escape(before_family)}</h3><h3>После · {html.escape(family)}</h3>'
            f'{"".join(paragraphs)}</div></section>'
        )
    args.output.write_text(f"""<!doctype html>
<html lang="ru"><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Сравнение текста</title>
<style>
{''.join(styles)}
body{{max-width:94rem;margin:2rem auto;padding:0 1rem;font:16px/1.5 system-ui;color:#16201f;background:#fbfcf9}}
section{{padding:1rem 0;border-top:1px solid #cad6cc}}
h2,h3{{font:inherit;margin:0;color:#526459}}
.columns{{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));column-gap:1.75rem}}
.sample{{font-optical-sizing:none;font-size:var(--size);overflow-wrap:anywhere;line-height:1.25}}
p{{margin:.45em 0}}.missing{{color:#526459;align-self:center}}
</style>
<h1>Сравнение текста</h1>
<main>{''.join(sections)}</main></html>""", encoding="utf-8")


def optical_css(location, optics, size):
    if not optics:
        return ""
    settings = css_axes(optical_location(location, optics, size))
    return f"font-variation-settings:{html.escape(settings, quote=True)};"


def preview(args):
    validate_optical_size(args.optical_size, args.axis, args.axis_grid)
    content = [*args.text]
    if args.text_file:
        content.extend(args.text_file.read_text(encoding="utf-8").splitlines())
    if not content:
        raise ValueError("Provide --text or --text-file.")
    texts = [
        unicodedata.normalize("NFC", line)
        for text in content for line in text.replace("\r\n", "\n").split("\n")
    ]
    grid = None
    suffix = args.output.suffix.lower()
    if suffix not in (".png", ".html"):
        raise ValueError("Specify a .png or .html preview.")
    if args.before and args.axis_grid:
        raise ValueError("Use either --before or --axis-grid for a preview.")
    with open_font(args.font) as font:
        axes, location = axis_location(font, args.axis)
        optics = optical_bounds(axes, args.optical_size)
        mapping = cmap(font)
        family = font["name"].getBestFamilyName()
        missing = "".join(dict.fromkeys(ch for text in texts for ch in text if ord(ch) not in mapping))
        if missing:
            raise ValueError("Preview cannot use fallback. Missing characters: " + missing)
        coverage = sum(ord(ch) in mapping for ch in RUSSIAN)
        if args.palette is not None:
            if suffix != ".html":
                raise ValueError("--palette requires an HTML output.")
            if "CPAL" not in font or not 0 <= args.palette < len(font["CPAL"].palettes):
                raise ValueError("Choose an existing zero-based CPAL palette index.")
        if args.axis_grid:
            if suffix != ".png":
                raise ValueError("--axis-grid requires a .png output.")
            grid = axis_grid_locations(font, args.axis_grid, args.axis, location)
            if len(grid[1]) * len(texts) * len(args.size) > 200:
                raise ValueError("Use up to 200 rendered lines.")
    args.output.parent.mkdir(parents=True, exist_ok=True)
    if args.before:
        preview_comparison(args, texts, location, family, optics)
    elif grid:
        save_preview_grid(args.font, args.output, texts, args.size, *grid, optics)
    elif suffix == ".png":
        lines = [render_line(args.font, size, text, tuple(optical_location(location, optics, size).values()) or None)[0]
                 for size in args.size for text in texts]
        canvas = Image.new("L", (max(line.width for line in lines) + 32, sum(line.height for line in lines) + 32), 255)
        y = 16
        for line in lines:
            canvas.paste(0, (16, y, 16 + line.width, y + line.height), line)
            y += line.height
        canvas.save(args.output)
    else:
        data = base64.b64encode(args.font.read_bytes()).decode("ascii")
        style = css_axes(location)
        axis_text = " · ".join("opsz по кеглю" if optics and tag == "opsz" else f"{tag} {value:g}"
                               for tag, value in location.items())
        palette_css = ""
        if args.palette is not None:
            palette_css = (f"@font-palette-values --specimen-palette {{font-family:specimen;base-palette:{args.palette}}}"
                           "\n.sample {font-palette:--specimen-palette}")
            axis_text = " · ".join(filter(None, (axis_text, f"Палитра {args.palette}")))
        specimens = []
        for size in args.size:
            sample_style = f"font-size:{size}px"
            if optics:
                sample_style += f";{optical_css(location, optics, size)}"
            paragraphs = "".join(f'<p class="sample" style="{sample_style}">{html.escape(text) or "&nbsp;"}</p>'
                                 for text in texts)
            specimens.append(f'<section><h2>{size} px</h2>{paragraphs}</section>')
        args.output.write_text(f"""<!doctype html>
<html lang="ru"><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>{html.escape(family)}</title>
<style>
@font-face {{font-family:specimen;src:url(data:font/{"otf" if args.font.suffix.lower() == ".otf" else "ttf"};base64,{data})}}
body {{max-width:76rem;margin:3rem auto;padding:0 1.5rem;font:16px/1.5 system-ui;color:#16201f;background:#fbfcf9}}
header {{padding-bottom:1.75rem}} h1 {{font-size:clamp(2rem,6vw,4rem);line-height:1;margin:0 0 .75rem}}
section {{padding:1.25rem 0;border-top:1px solid #cad6cc}} h2 {{font:inherit;color:#526459;margin:0 0 1rem}}
.sample {{font-family:specimen;font-optical-sizing:none;font-variation-settings:{style};overflow-wrap:anywhere;line-height:1.2;margin:.4em 0}}
{palette_css}
</style>
<header><h1>{html.escape(family)}</h1><p>Русские буквы · {coverage} из {len(RUSSIAN)}</p></header>
{f'<p>{html.escape(axis_text)}</p>' if axis_text else ''}
<main>{''.join(specimens)}</main></html>""", encoding="utf-8")
    print(args.output)


def select_specimen(args):
    from font_extend.proof.spacing_proof import input_lines
    from font_extend.proof.specimen_selection import RUSSIAN_TEXT, proof_overlap_pairs, select_words

    alphabet = "".join(dict.fromkeys(unicodedata.normalize("NFC", args.alphabet)))
    focus = "".join(dict.fromkeys(unicodedata.normalize("NFC", args.focus)))
    if args.text or args.text_file:
        lines = input_lines(args)
    else:
        lines = (*RUSSIAN_TEXT, *(line.upper() for line in RUSSIAN_TEXT))
    with open_font(args.font) as font:
        covered = {chr(number) for number in cmap(font)}
    excluded = [line for path in args.exclude_file for line in path.read_text(encoding="utf-8").splitlines()]
    targets = proof_overlap_pairs(json.loads(args.from_proof.read_text(encoding="utf-8"))) if args.from_proof else None
    report = select_words(covered, alphabet, focus, lines, args.limit, excluded, targets)
    if args.write_text:
        inputs = (args.font, args.text_file, args.from_proof, *args.exclude_file)
        occupied = [path.resolve() for path in inputs if path]
        if args.write_text.resolve() in occupied:
            raise ValueError("Choose a specimen output path distinct from the input files.")
        args.write_text.parent.mkdir(parents=True, exist_ok=True)
        args.write_text.write_text("".join(word + "\n" for word in report["words"]), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False))


def spacing_proof(args):
    validate_optical_size(args.optical_size, args.axis, args.axis_grid)
    try:
        from font_extend.proof.spacing_proof import proof
    except ModuleNotFoundError as error:
        if error.name not in {"uharfbuzz", "freetype"}:
            raise
        raise ValueError("Install the dependencies from requirements.txt to run proof.") from error
    with open_font(args.font) as font:
        axes, after = axis_location(font, args.axis)
        args.optical_bounds = {"after": optical_bounds(axes, args.optical_size)}
        columns, locations = axis_grid_locations(font, args.axis_grid, args.axis, after) if args.axis_grid else (1, [after])
    args.columns = columns
    args.locations = [{"after": location} for location in locations]
    if args.before:
        with open_font(args.before) as font:
            chosen = [setting.partition("=")[0] for setting in args.axis_grid]
            for record in args.locations:
                settings = [*args.axis, *(f"{tag}={record['after'][tag]}" for tag in chosen)]
                axes, record["before"] = axis_location(font, settings if "fvar" in font else [])
            args.optical_bounds["before"] = optical_bounds(axes, args.optical_size)
    return proof(args)


def cli():
    parser = argparse.ArgumentParser(description="Extend an OpenType font with editable glyphs.")
    commands = parser.add_subparsers(dest="command", required=True)

    def raster_sizes(command):
        command.add_argument("--size", type=int, action="append", help="Render at this size in pixels. Repeat for more sizes.")
        command.add_argument("--size-range", type=int, nargs=2, action="append", metavar=("FIRST", "LAST"),
                             help="Render at every integer size in this inclusive range. Repeat or combine with --size.")

    def axis_alternates_option(command):
        command.add_argument("--inherit-axis-alternates", dest="axis_alternates", default="", metavar="CHARS",
                             help="Inherit the source rvrn substitutions for the named exact GLIF copies.")
        command.add_argument("--axis-drawings", type=Path, metavar="JSON",
                             help="Use the source rvrn conditions with separately drawn alternate GLIFs and masters.")

    def mark_anchors_option(command, required=False):
        command.add_argument("--inherit-mark-anchors", dest="mark_anchors", default="", metavar="CHARS",
                             help="Inherit the source MarkToBase anchors for the named exact GLIF copies.")
        command.add_argument("--mark-positions", type=Path, metavar="JSON", required=required,
                             help="Place combining marks on new Cyrillic glyphs using a position recipe.")

    seed_cmd = commands.add_parser("seed", help="Create a starter set from close Latin counterparts.")
    seed_cmd.add_argument("font", type=Path)
    seed_cmd.add_argument("glyphs", type=Path, help="Editable GLIF directory. Existing files are preserved.")
    seed_cmd.add_argument("--chars", default=RUSSIAN, help="Russian letters to start, defaulting to all 66.")
    seed_cmd.set_defaults(run=seed_glyphs)

    counter_cmd = commands.add_parser("counter-variants", help="Make editable variants of a glyph's closed counters.")
    counter_cmd.add_argument("font", type=Path)
    counter_cmd.add_argument("glyphs", type=Path)
    counter_cmd.add_argument("char")
    counter_cmd.add_argument("output", type=Path, help="New directory for the report and accepted GLIF variants.")
    counter_cmd.add_argument("--counter", type=int, action="append", required=True,
                             help="Counter number shown by inspect --counter-geometry. Repeat to select more.")
    counter_cmd.add_argument("--scale", action="append", required=True, metavar="X,Y",
                             help="Scale around each counter's own center. Repeat to try several values.")
    counter_cmd.add_argument("--masters", type=Path, help="Use the same drawing masters as build.")
    counter_cmd.set_defaults(run=counter_variants)

    kern_hint_cmd = commands.add_parser("kern-hint", help="Suggest a starting kern recipe for exact Latin copies.")
    kern_hint_cmd.add_argument("font", type=Path)
    kern_hint_cmd.add_argument("glyphs", type=Path, help="Editable GLIF directory.")
    kern_hint_cmd.add_argument("output", type=Path, help="JSON recipe to use with build --kerning if suggestions exist.")
    kern_hint_cmd.add_argument("--pair", action="append", default=[], metavar="LETTERS",
                               help="Review only this pair. Repeat to select more pairs.")
    kern_hint_cmd.add_argument("--masters", type=Path, help="Use the same drawing masters as build.")
    axis_alternates_option(kern_hint_cmd)
    kern_hint_cmd.set_defaults(run=kerning_hint)

    hint_cmd = commands.add_parser("mark-hint", help="Recover an editable mark position from a precomposed donor.")
    hint_cmd.add_argument("font", type=Path)
    hint_cmd.add_argument("char", help="New Cyrillic letter to receive the mark.")
    hint_cmd.add_argument("donor", help="Source letter with a precomposed accented counterpart.")
    hint_cmd.add_argument("mark", help="Combining character or U+XXXX.")
    hint_cmd.add_argument("--mark-donor", help="Use another source glyph for the mark, such as U+00B4.")
    hint_cmd.add_argument("--axis", action="append", default=[], metavar="TAG=VALUE")
    hint_cmd.set_defaults(run=mark_hint)

    specimen_cmd = commands.add_parser("specimen", help="Find words for the letters already in a font.")
    specimen_cmd.add_argument("font", type=Path)
    specimen_cmd.add_argument("--focus", default="", help="Choose words and neighboring pairs for these letters.")
    specimen_cmd.add_argument("--alphabet", default=RUSSIAN, help="Letters allowed in the selected words.")
    specimen_cmd.add_argument("--limit", type=int, default=16, help="Maximum number of selected words.")
    specimen_cmd.add_argument("--text", action="append", default=[], help="Use this text instead of the built-in Russian sample.")
    specimen_cmd.add_argument("--text-file", type=Path)
    specimen_cmd.add_argument("--exclude-file", action="append", default=[], type=Path,
                              help="Skip words already seen in this text. Repeat for more files.")
    specimen_cmd.add_argument("--from-proof", type=Path,
                              help="Find words for overlapping pairs from a proof --pixel-phase JSON report.")
    specimen_cmd.add_argument("--write-text", type=Path, help="Write one selected word per line for preview or proof.")
    specimen_cmd.set_defaults(run=select_specimen)

    faces_cmd = commands.add_parser("faces", help="List the faces in an OpenType font collection.")
    faces_cmd.add_argument("font", type=Path)
    faces_cmd.set_defaults(run=faces)

    repack_cmd = commands.add_parser("repack", help="Extract a face or change its WOFF packaging without converting outlines.")
    repack_cmd.add_argument("font", type=Path)
    repack_cmd.add_argument("output", type=Path, help="Native .ttf or .otf, or a .woff/.woff2 package.")
    repack_cmd.add_argument("--face", type=int, help="Zero-based collection face index.")
    repack_cmd.set_defaults(run=repack)

    prepare_cmd = commands.add_parser("prepare", help="Stage a .ttf, .otf, webfont or collection face in a new job folder.")
    prepare_cmd.add_argument("font", type=Path)
    prepare_cmd.add_argument("work", type=Path)
    prepare_cmd.add_argument("--face", type=int, help="Zero-based collection face index from faces.")
    prepare_cmd.set_defaults(run=prepare)

    freeze_cmd = commands.add_parser("freeze", help="Make one static instance of a variable TrueType or CFF2 font.")
    freeze_cmd.add_argument("font", type=Path)
    freeze_cmd.add_argument("output", type=Path)
    freeze_cmd.add_argument("--axis", action="append", default=[], metavar="TAG=VALUE")
    freeze_cmd.add_argument("--style", help="Override the static instance's style name.")
    freeze_cmd.set_defaults(run=freeze)

    inspect_cmd = commands.add_parser("inspect", help="Show measurements, paths and design hints.")
    inspect_cmd.add_argument("font", type=Path)
    inspect_cmd.add_argument("--chars", help="Characters to measure, e.g. HIKO.")
    inspect_cmd.add_argument("--target", help="New character to suggest references for.")
    inspect_cmd.add_argument("--section", action="append", default=[], metavar="AXIS=UNITS",
                             help="Measure the outline along x= or y= in font units. Repeat for more sections.")
    inspect_cmd.add_argument("--counters", action="store_true", help="Count enclosed open areas in outlines at 24 and 64 px.")
    inspect_cmd.add_argument("--counter-geometry", action="store_true",
                             help="Measure the size and position of closed spaces and strokes surrounding them.")
    inspect_cmd.add_argument("--aperture-geometry", action="store_true",
                             help="Measure side openings in Cc, Cyrillic СсЭэЗз and related Latin references.")
    inspect_cmd.add_argument("--shape-review", action="store_true",
                             help="Compare Cyrillic outline heights, stem angles and thickness to Latin references.")
    inspect_cmd.add_argument("--png", type=Path, help="Render reference glyphs with guide lines.")
    inspect_cmd.add_argument("--axis", action="append", default=[], metavar="TAG=VALUE")
    inspect_cmd.add_argument("--axis-review", action="store_true",
                             help="Sample which axes affect the selected characters or target references.")
    inspect_cmd.add_argument("--contours", action="store_true", help="List individual contours with their indices.")
    inspect_cmd.add_argument("--color", action="store_true", help="Show CPAL entries, COLR layers and SVG coverage.")
    inspect_cmd.add_argument("--svg-out", type=Path, help="Export SVG reference drawings to this directory.")
    inspect_cmd.add_argument("--svg-font-coordinates", action="store_true",
                             help="Export SVGs in their original font viewport for reuse in build.")
    inspect_cmd.add_argument("--svg-palette", type=int, help="Choose the CPAL palette for standalone SVG references.")
    inspect_cmd.add_argument("--svg-viewbox", nargs=4, type=float, metavar=("X", "Y", "WIDTH", "HEIGHT"),
                             help="Set the viewBox for standalone SVG references in Y-down units.")
    inspect_cmd.set_defaults(run=inspect_font)

    copy_cmd = commands.add_parser("copy", help="Create a GLIF using an existing glyph as a component.")
    copy_cmd.add_argument("font", type=Path)
    copy_cmd.add_argument("glyphs", type=Path)
    copy_cmd.add_argument("char")
    copy_cmd.add_argument("reference")
    copy_cmd.add_argument("--width", type=int)
    transform = copy_cmd.add_mutually_exclusive_group()
    transform.add_argument("--mirror-x", action="store_true", help="Reflect around half the source advance.")
    transform.add_argument("--transform", type=float, nargs=6, metavar=("XX", "XY", "YX", "YY", "DX", "DY"))
    copy_cmd.add_argument("--contour", action="append", type=int, help="Copy only this zero-based contour index.")
    copy_cmd.set_defaults(run=copy_glyph)

    draw_cmd = commands.add_parser("draw", help="Create a GLIF from a closed SVG path in Y-up font coordinates.")
    draw_cmd.add_argument("glyphs", type=Path)
    draw_cmd.add_argument("char")
    path_input = draw_cmd.add_mutually_exclusive_group(required=True)
    path_input.add_argument("--path")
    path_input.add_argument("--path-file", type=Path, help="Text file containing the SVG d attribute.")
    draw_cmd.add_argument("--width", required=True, type=int)
    draw_cmd.set_defaults(run=draw_glyph)

    outline_cmd = commands.add_parser("outline-variants", help="List or move individual points in an editable GLIF.")
    outline_cmd.add_argument("glif", type=Path)
    outline_cmd.add_argument("--recipe", type=Path, help="JSON list of named point moves.")
    outline_cmd.add_argument("--output", type=Path, help="Directory for generated GLIF variants.")
    outline_cmd.set_defaults(run=outline_variants)

    compose_cmd = commands.add_parser("compose", help="Create one glyph from multiple selected and transformed outlines.")
    compose_cmd.add_argument("font", type=Path)
    compose_cmd.add_argument("glyphs", type=Path)
    compose_cmd.add_argument("char")
    compose_cmd.add_argument("--width", required=True, type=int)
    compose_cmd.add_argument("--parts", required=True, type=Path,
                             help="JSON list of {glyph, contours?, transform?} entries.")
    compose_cmd.set_defaults(run=compose)

    bearings_cmd = commands.add_parser("bearings", help="Measure or set sidebearings of an editable new glyph.")
    bearings_cmd.add_argument("font", type=Path, help="Static source font.")
    bearings_cmd.add_argument("glyphs", type=Path)
    bearings_cmd.add_argument("char")
    bearings_cmd.add_argument("--left", type=int, help="Left sidebearing in font units.")
    bearings_cmd.add_argument("--right", type=int, help="Right sidebearing in font units.")
    bearings_cmd.set_defaults(run=bearings)

    trial_cmd = commands.add_parser("bearing-trial", help="Compare rebuilt variants of one sidebearing.")
    trial_cmd.add_argument("font", type=Path, help="Static source font.")
    trial_cmd.add_argument("glyphs", type=Path)
    trial_cmd.add_argument("char")
    trial_cmd.add_argument("output", type=Path, help="HTML report path with a JSON companion.")
    trial_cmd.add_argument("--side", required=True, choices=("left", "right"))
    trial_cmd.add_argument("--delta", required=True, type=int, action="append", help="Repeat for each change in font units.")
    trial_cmd.add_argument("--compare-pair", action="append", default=[], metavar="LETTERS",
                           help="Try each delta as kerning on these pairs as well as a sidebearing change.")
    trial_cmd.add_argument("--alphabet", default=RUSSIAN)
    trial_cmd.add_argument("--pair-context", action="append", default=[], metavar="TEMPLATE")
    raster_sizes(trial_cmd)
    trial_cmd.add_argument("--text", action="append", default=[], help="Preview and measure this text as a separate sample.")
    trial_cmd.add_argument("--text-file", type=Path)
    trial_cmd.add_argument("--family", default="Bearing Trial")
    trial_cmd.add_argument("--kerning", type=Path)
    trial_cmd.add_argument("--color-layers", type=Path)
    trial_cmd.add_argument("--svg-glyphs", type=Path)
    trial_cmd.add_argument("--palette", type=int)
    trial_cmd.add_argument("--svg", choices=("auto", "prefer", "ignore"), default="auto")
    trial_cmd.set_defaults(run=bearing_trial)

    glyph_trial_cmd = commands.add_parser("glyph-trial", help="Compare rebuilt outline variants of one new glyph.")
    glyph_trial_cmd.add_argument("font", type=Path)
    glyph_trial_cmd.add_argument("glyphs", type=Path, help="GLIF directory with the drawing used as the baseline.")
    glyph_trial_cmd.add_argument("char")
    glyph_trial_cmd.add_argument("output", type=Path, help="HTML report path with a JSON companion.")
    glyph_trial_cmd.add_argument("--variant", required=True, action="append", metavar="NAME=GLIF",
                                 help="Repeat to compare more drawings against the baseline.")
    glyph_trial_cmd.add_argument("--section", action="append", default=[], metavar="AXIS=UNITS")
    raster_sizes(glyph_trial_cmd)
    glyph_trial_cmd.add_argument("--text", action="append", default=[])
    glyph_trial_cmd.add_argument("--text-file", type=Path)
    glyph_trial_cmd.add_argument("--family", default="Glyph Trial")
    glyph_trial_cmd.add_argument("--axis", action="append", default=[], metavar="TAG=VALUE")
    glyph_trial_cmd.add_argument("--optical-size", action="store_true", help="Measure each size at its corresponding opsz.")
    glyph_trial_cmd.add_argument("--masters", type=Path)
    glyph_trial_cmd.add_argument("--variant-masters", action="append", default=[], metavar="NAME=JSON",
                                 help="Replace the tested glyph's masters for an existing --variant.")
    axis_alternates_option(glyph_trial_cmd)
    glyph_trial_cmd.add_argument("--kerning", type=Path)
    glyph_trial_cmd.add_argument("--color-layers", type=Path)
    glyph_trial_cmd.add_argument("--svg-glyphs", type=Path)
    glyph_trial_cmd.add_argument("--palette", type=int)
    glyph_trial_cmd.add_argument("--svg", choices=("auto", "prefer", "ignore"), default="auto")
    glyph_trial_cmd.set_defaults(run=glyph_trial)

    kerning_trial_cmd = commands.add_parser("kerning-trial", help="Compare rebuilt kerning values in the same words.")
    kerning_trial_cmd.add_argument("font", type=Path)
    kerning_trial_cmd.add_argument("glyphs", type=Path)
    kerning_trial_cmd.add_argument("output", type=Path, help="HTML report path with a JSON companion.")
    kerning_trial_cmd.add_argument("--pair", required=True, action="append", metavar="LETTERS",
                                   help="Repeat to try each delta on several pairs together.")
    kerning_trial_cmd.add_argument("--delta", required=True, type=int, action="append",
                                   help="Repeat for each change from the original adjustment in font units.")
    raster_sizes(kerning_trial_cmd)
    kerning_trial_cmd.add_argument("--text", action="append", default=[])
    kerning_trial_cmd.add_argument("--text-file", type=Path)
    kerning_trial_cmd.add_argument("--family", default="Kerning Trial")
    kerning_trial_cmd.add_argument("--axis", action="append", default=[], metavar="TAG=VALUE")
    kerning_trial_cmd.add_argument("--optical-size", action="store_true", help="Measure each size at its corresponding opsz.")
    axis_alternates_option(kerning_trial_cmd)
    kerning_trial_cmd.add_argument("--masters", type=Path)
    kerning_trial_cmd.add_argument("--kerning", type=Path)
    kerning_trial_cmd.add_argument("--recipes", type=Path, metavar="DIR",
                                   help="Write complete build recipes for the compared values.")
    kerning_trial_cmd.add_argument("--color-layers", type=Path)
    kerning_trial_cmd.add_argument("--svg-glyphs", type=Path)
    kerning_trial_cmd.add_argument("--palette", type=int)
    kerning_trial_cmd.add_argument("--svg", choices=("auto", "prefer", "ignore"), default="auto")
    kerning_trial_cmd.set_defaults(run=kerning_trial)

    mark_trial_cmd = commands.add_parser("mark-trial", help="Compare rebuilt mark placements in the same words.")
    mark_trial_cmd.add_argument("font", type=Path)
    mark_trial_cmd.add_argument("glyphs", type=Path)
    mark_trial_cmd.add_argument("output", type=Path, help="HTML report path with a JSON companion.")
    mark_trial_cmd.add_argument("--target", nargs=2, required=True, action="append", metavar=("LETTER", "MARK"))
    mark_trial_cmd.add_argument("--delta", nargs=2, type=int, action="append", default=[], metavar=("DX", "DY"),
                                help="Shift every selected mark by this amount at its default and all masters.")
    mark_trial_cmd.add_argument("--variant", action="append", default=[], metavar="NAME=JSON",
                                help="Override selected positions from this recipe, including their masters.")
    mark_trial_cmd.add_argument("--suggest", action="store_true", help="Search for shifts that reduce raster overlaps.")
    mark_trial_cmd.add_argument("--suggest-radius", nargs=2, type=int, metavar=("X", "Y"),
                                help="Set the horizontal and vertical search radii in font units.")
    mark_trial_cmd.add_argument("--holdout-text", action="append", default=[],
                                help="Check suggested changes against distinct words. Repeat for more lines.")
    mark_trial_cmd.add_argument("--recipes", type=Path, metavar="DIR", help="Save a complete recipe for each variant.")
    raster_sizes(mark_trial_cmd)
    mark_trial_cmd.add_argument("--text", action="append", default=[])
    mark_trial_cmd.add_argument("--text-file", type=Path)
    mark_trial_cmd.add_argument("--family", default="Mark Trial")
    mark_trial_cmd.add_argument("--axis", action="append", default=[], metavar="TAG=VALUE")
    mark_trial_cmd.add_argument("--optical-size", action="store_true", help="Measure each size at its corresponding opsz.")
    mark_trial_cmd.add_argument("--masters", type=Path)
    mark_trial_cmd.add_argument("--kerning", type=Path)
    mark_trial_cmd.add_argument("--color-layers", type=Path)
    mark_trial_cmd.add_argument("--svg-glyphs", type=Path)
    mark_trial_cmd.add_argument("--palette", type=int)
    axis_alternates_option(mark_trial_cmd)
    mark_anchors_option(mark_trial_cmd, required=True)
    mark_trial_cmd.set_defaults(run=mark_trial)

    build_cmd = commands.add_parser("build", help="Append static drawings, variable copies or drawn masters.")
    build_cmd.add_argument("font", type=Path)
    build_cmd.add_argument("glyphs", type=Path)
    build_cmd.add_argument("output", type=Path)
    build_cmd.add_argument("--family", required=True)
    build_cmd.add_argument("--masters", type=Path, help="JSON file describing extra drawn masters.")
    build_cmd.add_argument("--color-layers", type=Path, help="JSON file defining ordered COLR layers for new glyphs.")
    build_cmd.add_argument("--svg-glyphs", type=Path, help="Directory of SVG drawings named after their new GLIFs.")
    axis_alternates_option(build_cmd)
    mark_anchors_option(build_cmd)
    build_cmd.add_argument(
        "--kerning", type=Path,
        help="Apply JSON [[pair, adjustment], ...] for new Russian letters. Adjustment is in font units; negative tightens spacing.",
    )
    build_cmd.set_defaults(run=build)

    check_cmd = commands.add_parser("check", help="Verify original glyphs, rendering and requested coverage.")
    check_cmd.add_argument("font", type=Path)
    check_cmd.add_argument("candidate", type=Path)
    check_cmd.add_argument("--chars", default=RUSSIAN)
    check_cmd.add_argument("--glyphs", type=Path, help="Verify the requested changes from this GLIF directory.")
    check_cmd.add_argument("--masters", type=Path, help="Verify the reconstructed outlines and variation masters.")
    check_cmd.add_argument("--color-layers", type=Path, help="Verify authored COLR layers against the JSON file.")
    check_cmd.add_argument("--svg-glyphs", type=Path, help="Verify SVG drawings and their matching GLIF outlines.")
    axis_alternates_option(check_cmd)
    mark_anchors_option(check_cmd)
    check_cmd.add_argument("--control-text", action="append", default=[], help="Additional original text to compare.")
    check_cmd.add_argument(
        "--kerning", type=Path,
        help="Verify the specified JSON pair adjustments and report possible touching glyphs at small sizes.",
    )
    check_cmd.set_defaults(run=check)

    preview_cmd = commands.add_parser("preview", help="Render text to PNG or self-contained HTML without fallback.")
    preview_cmd.add_argument("font", type=Path)
    preview_cmd.add_argument("output", type=Path)
    preview_cmd.add_argument("--before", type=Path, help="Compare the same lines with an earlier or reference font.")
    preview_cmd.add_argument("--text", action="append", default=[])
    preview_cmd.add_argument("--text-file", type=Path, help="UTF-8 specimen text.")
    raster_sizes(preview_cmd)
    preview_cmd.add_argument("--axis", action="append", default=[], metavar="TAG=VALUE")
    preview_cmd.add_argument("--optical-size", action="store_true", help="Set opsz from each size in pixels.")
    preview_cmd.add_argument("--palette", type=int, help="Zero-based CPAL palette index for HTML previews.")
    preview_cmd.add_argument("--axis-grid", action="append", default=[], metavar="TAG=VALUE,VALUE",
                             help="PNG grid. Give columns first and optional rows second, up to 25 cells.")
    preview_cmd.set_defaults(run=preview)

    proof_cmd = commands.add_parser("proof", help="Measure word spacing and write HTML and JSON proof.")
    proof_cmd.add_argument("font", type=Path)
    proof_cmd.add_argument("output", type=Path, help="HTML report path; JSON is written alongside.")
    proof_cmd.add_argument("--before", type=Path, help="Optional earlier build to compare using the same text.")
    proof_cmd.add_argument("--text", action="append", default=[])
    proof_cmd.add_argument("--text-file", type=Path, help="UTF-8 specimen text.")
    proof_cmd.add_argument("--all-pairs", nargs="?", const=RUSSIAN, metavar="LETTERS",
                           help="Measure every ordered pair in a supplied alphabet (Russian by default).")
    proof_cmd.add_argument("--pair-context", action="append", default=[], metavar="TEMPLATE",
                           help="With --all-pairs, put letters around {pair}. Repeat to compare contexts.")
    proof_cmd.add_argument("--pixel-phase", action="store_true",
                           help="Measure overlap throughout a common horizontal shift of up to one pixel.")
    proof_cmd.add_argument("--latin-reference", action="store_true",
                           help="Compare Cyrillic gaps with similar facing edges in the font's Latin pairs.")
    raster_sizes(proof_cmd)
    proof_cmd.add_argument("--pair", action="append", default=[], metavar="LETTERS",
                          help="Show measurements for this pair only. Repeat for more pairs.")
    proof_cmd.add_argument("--axis", action="append", default=[], metavar="TAG=VALUE")
    proof_cmd.add_argument("--optical-size", action="store_true", help="Measure each size at its corresponding opsz.")
    proof_cmd.add_argument("--palette", type=int, help="Zero-based CPAL palette index for measuring color glyphs.")
    proof_cmd.add_argument("--svg", choices=("auto", "prefer", "ignore"), default="auto",
                           help="Measure SVG when needed, prefer it over COLR, or use only COLR and outlines.")
    proof_cmd.add_argument("--axis-grid", action="append", default=[], metavar="TAG=VALUE,VALUE",
                          help="Measure the same text across up to 25 positions, on one or two axes.")
    proof_cmd.add_argument("--limit", type=int, default=20, help="Maximum number of pairs shown in HTML.")
    proof_cmd.set_defaults(run=spacing_proof)

    args = parser.parse_args()
    if getattr(args, "size_range", None):
        sizes = set(args.size or ())
        for first, last in args.size_range:
            if not 8 <= first <= last <= 192:
                parser.error("--size-range needs 8 <= FIRST <= LAST <= 192.")
            sizes.update(range(first, last + 1))
        args.size = sorted(sizes)
    if args.command == "preview":
        args.size = args.size or [18, 36, 72]
        if not all(8 <= size <= 192 for size in args.size):
            parser.error("--size must be between 8 and 192 px.")
    try:
        return args.run(args) or 0
    except (OSError, ValueError, TTLibError, GlifLibError) as error:
        print(f"font-extend: {error}", file=sys.stderr)
        return 2
