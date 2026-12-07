"""Preserve original variation data when reusing an existing outline."""

import json
from copy import deepcopy

from fontTools.ttLib.tables.otTables import NO_VARIATION_INDEX, VarIdxMap


METRIC_MAPS = {
    "HVAR": ("AdvWidthMap", "LsbMap", "RsbMap"),
    "VVAR": ("AdvHeightMap", "TsbMap", "BsbMap", "VOrgMap"),
}


def optical_location(location, bounds, size):
    if bounds is None:
        return location
    minimum, maximum = bounds
    return {**location, "opsz": min(maximum, max(minimum, size))}


def css_axes(location):
    return ", ".join(f"{json.dumps(tag)} {value:g}" for tag, value in location.items()) or "normal"


def donor_name(font, target, recording):
    operations = recording.value
    if len(operations) != 1 or operations[0][0] != "addComponent" or tuple(operations[0][1][1]) != (1, 0, 0, 1, 0, 0):
        raise ValueError(f"{target}: variable builds currently require an untransformed copy of one source glyph. "
                         "Use freeze for newly drawn or transformed outlines.")
    if "glyf" not in font and "CFF2" not in font:
        raise ValueError("This variable build requires TrueType or CFF2 outlines.")
    source = operations[0][1][0]
    if "VARC" in font and source in font["VARC"].table.Coverage.glyphs:
        raise ValueError(f"{target}: the donor uses VARC. Use another donor or freeze the source.")
    return source


def reuse_variations(font, source, target):
    # Load the source maps before extending glyph order.
    order = font.getGlyphOrder()
    for tag, attributes in METRIC_MAPS.items():
        if tag not in font:
            continue
        table = font[tag].table
        for index, attribute in enumerate(attributes):
            mapping = metric_mapping(table, attribute, index == 0, order)
            if mapping is not None:
                mapping.mapping[target] = mapping.mapping[source]
    if "gvar" in font:
        variations = font["gvar"].variations
        if source in variations:
            variations[target] = deepcopy(variations[source])
    if "VORG" in font:
        records = font["VORG"].VOriginRecords
        if source in records:
            records[target] = records[source]


def metric_mapping(table, attribute, implicit, order):
    mapping = getattr(table, attribute, None)
    if mapping is None and implicit:
        mapping = VarIdxMap()
        mapping.mapping = {name: gid for gid, name in enumerate(order)}
        setattr(table, attribute, mapping)
    return mapping


def variation_locations(font):
    axes = font["fvar"].axes
    base = tuple(axis.defaultValue for axis in axes)
    ends = {}
    for attr in ("minValue", "maxValue"):
        joint = tuple(getattr(axis, attr) for axis in axes)
        if joint != base:
            ends[joint] = None
        for index, extreme in enumerate(joint):
            loc = (*base[:index], extreme, *base[index+1:])
            if loc != base:
                ends[loc] = None
    return list(ends)


def region_tuple(region):
    return tuple((axis.StartCoord, axis.PeakCoord, axis.EndCoord) for axis in region.VarRegionAxis)


def original_store_preserved(before, after):
    old_regions = before.VarRegionList
    new_regions = after.VarRegionList
    if before.Format != after.Format or old_regions.RegionAxisCount != new_regions.RegionAxisCount:
        return False
    if [region_tuple(region) for region in old_regions.Region] != [
        region_tuple(region) for region in new_regions.Region[:len(old_regions.Region)]
    ]:
        return False
    if len(before.VarData) > len(after.VarData):
        return False
    return all(old.VarRegionIndex == new.VarRegionIndex and old.Item == new.Item
               for old, new in zip(before.VarData, after.VarData))


def _map_value(table, attribute, glyph, gid, implicit):
    mapping = getattr(table, attribute, None)
    if mapping is None:
        return gid if implicit else None
    return mapping.mapping[glyph]


def check_variations(original, candidate, old_names):
    errors = []
    exact = ("fvar", "avar", "STAT", "MVAR", "cvar", "VARC")
    for tag in exact:
        if (tag in original) != (tag in candidate) or (
            tag in original and original.getTableData(tag) != candidate.getTableData(tag)
        ):
            errors.append(f"Original variation table changed: {tag}.")
    for tag, attributes in METRIC_MAPS.items():
        if tag in original and tag not in candidate:
            errors.append(f"Original metric variation table presence changed: {tag}.")
        elif tag not in original and tag in candidate:
            table = candidate[tag].table
            if any(_map_value(table, attribute, glyph, gid, index == 0) not in (None, NO_VARIATION_INDEX)
                   for index, attribute in enumerate(attributes) for gid, glyph in enumerate(old_names)):
                errors.append(f"New {tag} data changes an original glyph's metrics.")
        elif tag in original:
            before, after = original[tag].table, candidate[tag].table
            if not original_store_preserved(before.VarStore, after.VarStore):
                errors.append(f"Original metric variation store changed: {tag}.")
            for index, attribute in enumerate(attributes):
                if any(
                    _map_value(before, attribute, glyph, gid, index == 0)
                    != _map_value(after, attribute, glyph, gid, index == 0)
                    for gid, glyph in enumerate(old_names)
                ):
                    errors.append(f"Original metric variation mapping changed: {tag}.{attribute}.")
    if "gvar" in original and "gvar" not in candidate:
        errors.append("Original glyph variation table presence changed: gvar.")
    elif "gvar" in candidate:
        before = original["gvar"].variations if "gvar" in original else {}
        after = candidate["gvar"].variations
        for glyph in old_names:
            left = [(item.axes, item.coordinates) for item in before.get(glyph, ())]
            right = [(item.axes, item.coordinates) for item in after.get(glyph, ())]
            if left != right:
                errors.append(f"Original glyph variation data changed: {glyph}.")
                break
    if "CFF2" in original and "CFF2" in candidate:
        before, after = (
            getattr(font["CFF2"].cff.topDictIndex[0], "VarStore", None) for font in (original, candidate)
        )
        if before is not None and (
            after is None or not original_store_preserved(before.otVarStore, after.otVarStore)
        ):
            errors.append("Original CFF2 variation store changed.")
    if ("VORG" in original) != ("VORG" in candidate):
        errors.append("Original vertical origins table presence changed: VORG.")
    elif "VORG" in original:
        before, after = original["VORG"], candidate["VORG"]
        if before.defaultVertOriginY != after.defaultVertOriginY or any(
            before.VOriginRecords.get(glyph) != after.VOriginRecords.get(glyph) for glyph in old_names
        ):
            errors.append("Original vertical origins changed.")
    return errors
