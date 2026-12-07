"""Extend the device metrics of an existing hinted TrueType font."""

import math

from fontTools.misc.roundTools import otRound


DEVICE_TABLES = ("hdmx", "LTSH", "VDMX")


def hdmx_widths(table, font, added):
    units = font["head"].unitsPerEm
    records = {}
    for size, widths in table.hdmx.items():
        record = dict(widths)
        for _, name in added:
            # TrueType scales phantom points to 26.6 before rounding to pixels.
            width = otRound(otRound(size * font["hmtx"][name][0] * 64 / units) / 64)
            if not 0 <= width <= 255:
                raise ValueError(f"{name}: width {width}px at {size}ppem exceeds the hdmx range.")
            record[name] = width
        records[size] = record
    return records


def ansi_character(number):
    try:
        chr(number).encode("cp1252")
    except UnicodeEncodeError:
        return False
    return True


def vdmx_groups(table, font, added):
    all_glyphs = {
        ratio["groupIndex"] for ratio in table.ratRanges
        if table.version != 0 or ratio["bCharSet"] != 1
    }
    glyf = font["glyf"]
    outlines = [(number, glyf[name]) for number, name in added if glyf[name].numberOfContours]
    units = font["head"].unitsPerEm
    groups = []
    for index, group in enumerate(table.groups):
        bounds = [glyph for number, glyph in outlines if index in all_glyphs or ansi_character(number)]
        if not bounds:
            groups.append(group)
            continue
        top = max(glyph.yMax for glyph in bounds)
        bottom = min(glyph.yMin for glyph in bounds)
        groups.append({
            size: (max(y_max, math.ceil(top * size / units)), min(y_min, math.floor(bottom * size / units)))
            for size, (y_max, y_min) in group.items()
        })
    return groups


def device_properties(source, font, added):
    if "hdmx" in source:
        yield "hdmx", "hdmx", hdmx_widths(source["hdmx"], font, added)
    if "LTSH" in source:
        # New outlines have no sidebearing instructions.
        yield "LTSH", "yPels", {**source["LTSH"].yPels, **dict.fromkeys((name for _, name in added), 1)}
    if "VDMX" in source:
        table = source["VDMX"]
        yield "VDMX", "groups", vdmx_groups(table, font, added)
        yield "VDMX", "version", table.version
        yield "VDMX", "ratRanges", table.ratRanges


def check_device_metrics(original, candidate, added):
    errors = [
        f"Device metric table presence changed: {tag}."
        for tag in DEVICE_TABLES if (tag in original) != (tag in candidate)
    ]
    if not errors:
        mismatch = {
            tag for tag, field, expected in device_properties(original, candidate, added)
            if getattr(candidate[tag], field) != expected
        }
        errors.extend(f"Device metrics differ from the source plus new glyphs: {tag}." for tag in sorted(mismatch))
    return errors
