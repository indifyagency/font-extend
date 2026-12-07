"""Position pairs across marks while keeping the source glyph classes intact."""

import unicodedata

from fontTools.otlLib.builder import LOOKUP_FLAG_IGNORE_MARKS, buildCoverage, buildLookup, buildSinglePos
from fontTools.ttLib.tables import otTables


MAX_UNCLASSIFIED_MARKS = 8
PAIRS_PER_SUBTABLE = 160
NONSPACING = {"Mn", "Me"}


def kerning_mark_policy(source, mapping):
    gdef = source["GDEF"].table if "GDEF" in source else None
    classes = getattr(getattr(gdef, "GlyphClassDef", None), "classDefs", {})
    classified = any(value == 3 for value in classes.values())
    marks, others = set(), set()
    for number, name in mapping.items():
        if unicodedata.category(chr(number)) in NONSPACING:
            marks.add(name)
        else:
            others.add(name)
    # A spacing character can share a glyph with a combining mark. Preserve its
    # behavior unless the source explicitly set the shared glyph's mark class.
    unclassified = {name for name in marks - others if not classes.get(name)}
    return LOOKUP_FLAG_IGNORE_MARKS if classified else 0, unclassified


def mark_pair_rule(right_class, count, lookup_index):
    rule = otTables.ChainPosClassRule()
    rule.Backtrack = []
    rule.InputGlyphCount = 1
    rule.Input = []
    rule.LookAhead = [1] * count + [right_class]
    record = otTables.PosLookupRecord()
    record.SequenceIndex = 0
    record.LookupListIndex = lookup_index
    rule.PosLookupRecord = [record]
    return rule


def class_definition(classes):
    result = otTables.ClassDef()
    result.classDefs = classes
    return result


def mark_pair_context(pairs, marks, glyph_map):
    by_left = {}
    last_glyphs = dict.fromkeys(last for _, last, _ in pairs)
    right_classes = {name: index for index, name in enumerate(last_glyphs, 2)}
    for first, last, lookup_index in pairs:
        rules = by_left.setdefault(first, [])
        rules.extend(mark_pair_rule(right_classes[last], count, lookup_index)
                     for count in range(1, MAX_UNCLASSIFIED_MARKS + 1))
    context = otTables.ChainContextPos()
    context.Format = 2
    context.Coverage = buildCoverage(by_left, glyph_map)
    context.BacktrackClassDef = class_definition({})
    context.InputClassDef = class_definition({name: index for index, name in enumerate(by_left, 1)})
    context.LookAheadClassDef = class_definition(dict.fromkeys(marks, 1) | right_classes)
    context.ChainPosClassSet = [None]
    for rules in by_left.values():
        class_set = otTables.ChainPosClassSet()
        class_set.ChainPosClassRule = rules
        context.ChainPosClassSet.append(class_set)
    return context


def marked_pair_lookup(table, adjustments, glyph_map, flags, marks):
    if not marks:
        return None
    by_value = {}
    for (first, last), (value, _) in adjustments.items():
        _, sides = by_value.setdefault(id(value), (value, {}))
        sides.setdefault(first, set()).add(last)
    lookups = table.LookupList.Lookup
    pairs = []
    for value, sides in by_value.values():
        lookup_index = len(lookups)
        # The nested lookup is triggered only after the outer rule matches the pair.
        lookups.append(buildLookup(buildSinglePos(dict.fromkeys(sides, value), glyph_map),
                                   table="GPOS", extension=True))
        pairs.extend((first, last, lookup_index) for first, rights in sides.items()
                     for last in sorted(rights, key=glyph_map.__getitem__))
    # Keep the 16-bit class-set and rule offsets local even for dense pair lists.
    contexts = [mark_pair_context(pairs[index:index + PAIRS_PER_SUBTABLE], marks, glyph_map)
                for index in range(0, len(pairs), PAIRS_PER_SUBTABLE)]
    return buildLookup(contexts, flags=flags, table="GPOS", extension=True)
