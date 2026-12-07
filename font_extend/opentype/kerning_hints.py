"""Recover a starting kern recipe from the shaping of exact Latin copies."""

from itertools import combinations, product

import uharfbuzz as hb
from fontTools.varLib.models import piecewiseLinearMap

from font_extend.opentype.axis_alternates import variation_records
from font_extend.opentype.variable_masters import normalized_master


def unique_locations(font, locations):
    seen = set()
    for location in locations:
        key = tuple(sorted(normalized_master(font, location).items()))
        if key not in seen:
            seen.add(key)
            yield location


def kerning_locations(font):
    if "fvar" not in font:
        return [{}], []
    axes = font["fvar"].axes
    defaults = {axis.axisTag: axis.defaultValue for axis in axes}
    extremes = {
        axis.axisTag: [(axis.axisTag, value) for value in (axis.minValue, axis.maxValue)
                      if value != axis.defaultValue]
        for axis in axes
    }
    masters = [{}, *(dict([item]) for endpoints in extremes.values() for item in endpoints)]
    store = getattr(font["GDEF"].table, "VarStore", None) if "GDEF" in font else None
    avar = font["avar"] if "avar" in font else None
    conditional = []
    if avar is None or avar.majorVersion == 1:
        # Layout regions use post-avar coordinates, while recipes use design units.
        inverse = {tag: {b: a for a, b in sorted(mapping.items(), key=lambda item: -abs(item[0]))}
                   for tag, mapping in avar.segments.items()} if avar is not None else {}

        def user_location(coords):
            location = {}
            for index, value in coords:
                axis = axes[index]
                coord = piecewiseLinearMap(value, inverse.get(axis.axisTag, {}))
                span = axis.maxValue - axis.defaultValue if coord > 0 else axis.defaultValue - axis.minValue
                location[axis.axisTag] = axis.defaultValue + coord * span
            return location

        if store is not None:
            for region in store.VarRegionList.Region:
                masters.append(user_location((index, support.PeakCoord)
                                             for index, support in enumerate(region.VarRegionAxis)
                                             if support.PeakCoord))
        for tag in ("GSUB", "GPOS"):
            if tag not in font:
                continue
            for record in variation_records(font[tag].table):
                bounds = {}
                for condition in getattr(record.ConditionSet, "ConditionTable", []):
                    if condition.Format != 1:
                        continue
                    low, high = bounds.get(condition.AxisIndex, (-1, 1))
                    bounds[condition.AxisIndex] = (max(low, condition.FilterRangeMinValue),
                                                   min(high, condition.FilterRangeMaxValue))
                if all(low <= high for low, high in bounds.values()):
                    conditional.append(user_location((index, (low + high) / 2)
                                                     for index, (low, high) in bounds.items()))
    masters = list(unique_locations(font, masters))

    checks = [
        *({tag: (defaults[tag] + value) / 2 for tag, value in location.items()} for location in masters[1:]),
        *(dict(points) for pair in combinations(extremes.values(), 2) for points in product(*pair)),
        *({axis.axisTag: getattr(axis, bound) for axis in axes} for bound in ("minValue", "maxValue")),
        *(instance.coordinates for instance in font["fvar"].instances),
        *conditional,
    ]
    return masters, list(unique_locations(font, [*masters, *checks]))[len(masters):]


def pair_positions(face, text, kerning):
    buffer = hb.Buffer()
    buffer.add_str(text)
    buffer.guess_segment_properties()
    hb.shape(face, buffer, {"kern": kerning})
    glyphs = tuple((glyph.codepoint, glyph.cluster) for glyph in buffer.glyph_infos)
    cursor = 0
    origins = []
    for position in buffer.glyph_positions:
        origins.append((cursor + position.x_offset, position.y_offset, position.y_advance))
        cursor += position.x_advance
    return glyphs, (tuple(origins), cursor)


def pair_adjustment(before, after):
    (left, right), width = before
    (new_left, new_right), new_width = after
    change = new_width - width
    if new_left == left and new_right == (right[0] + change, *right[1:]):
        return change
    return None


def sample_pairs(source, baseline, donors, locations):
    values = {pair: [] for pair in donors}
    rejected = {}
    source_face, baseline_face = (hb.Font(hb.Face(path.read_bytes())) for path in (source, baseline))
    for location in locations:
        source_face.set_variations(location)
        baseline_face.set_variations(location)
        for pair in list(values):
            latin = donors[pair]
            source_ids = tuple((source_face.get_nominal_glyph(ord(char)), index) for index, char in enumerate(latin))
            target_ids = tuple((baseline_face.get_nominal_glyph(ord(char)), index) for index, char in enumerate(pair))
            donor_before, before = pair_positions(source_face, latin, False)
            donor_after, after = pair_positions(source_face, latin, True)
            target_before, target = pair_positions(baseline_face, pair, False)
            if donor_before != source_ids or donor_after != source_ids:
                reason = "donor_substitution"
            elif target_before != target_ids:
                reason = "target_substitution"
            elif (amount := pair_adjustment(before, after)) is None:
                reason = "complex_donor_positioning"
            elif before != target:
                reason = "different_unspaced_metrics"
            elif pair_positions(baseline_face, pair, True) != (target_ids, target):
                reason = "existing_cyrillic_positioning"
            elif not -32768 <= amount <= 32767:
                reason = "adjustment_out_of_range"
            else:
                values[pair].append(amount)
                continue
            rejected[pair] = reason
            del values[pair]
    return values, rejected


def proposed_rules(values, masters):
    recipes = {}
    count = len(masters)
    for pair, adjustments in values.items():
        authored = adjustments[:count]
        if len(set(adjustments)) == 1:
            if authored[0]:
                recipes[pair] = authored[0]
        elif any(authored):
            recipes[pair] = {
                "default": authored[0],
                "masters": [{"location": location, "adjustment": value}
                            for location, value in zip(masters[1:], authored[1:], strict=True)],
            }
    return recipes


def verified_rules(candidate, recipes, measurements, masters, checks):
    face = hb.Font(hb.Face(candidate.read_bytes()))
    accepted = dict(recipes)
    for index, location in enumerate([*masters, *checks]):
        face.set_variations(location)
        for pair in list(accepted):
            expected = measurements[pair][index]
            source_ids, before = pair_positions(face, pair, False)
            target_ids, after = pair_positions(face, pair, True)
            amount = pair_adjustment(before, after) if source_ids == target_ids and len(source_ids) == 2 else None
            tolerance = int(index >= len(masters))
            if amount is None or abs(amount - expected) > tolerance:
                del accepted[pair]
    return accepted
