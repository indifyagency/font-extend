"""Reuse existing rvrn conditions for new glyph drawings."""

from fontTools.otlLib.builder import buildLookup, buildSingleSubstSubtable
from fontTools.ttLib.tables import otTables
from fontTools.unicodedata import ot_tags_from_script, script
from fontTools.varLib.featureVars import buildFeatureTableSubstitutionRecord, sortFeatureList


def effective_script(scripts, number):
    tags = [*ot_tags_from_script(script(number)), "DFLT", "dflt", "latn"]
    return next((scripts[tag] for tag in tags if tag in scripts), None)


def rvrn_index(table, language):
    if language is None:
        return None
    features = table.FeatureList.FeatureRecord
    indices = {index for index in (*language.FeatureIndex, language.ReqFeatureIndex)
               if index != 0xFFFF and features[index].FeatureTag == "rvrn"}
    if len(indices) > 1:
        raise ValueError("A script language has several rvrn features.")
    return next(iter(indices), None)


def variation_records(table):
    return getattr(getattr(table, "FeatureVariations", None), "FeatureVariationRecord", ())


def rvrn_mappings(table, feature_index):
    features = table.FeatureList.FeatureRecord
    lookup_indices = set(features[feature_index].Feature.LookupListIndex)
    shared = {index for feature in features if feature.FeatureTag != "rvrn"
              for index in feature.Feature.LookupListIndex}
    has_variations = False
    for variation in variation_records(table):
        for replacement in getattr(variation.FeatureTableSubstitution, "SubstitutionRecord", ()):
            if replacement.FeatureIndex == feature_index:
                has_variations = True
                lookup_indices.update(replacement.Feature.LookupListIndex)
            elif features[replacement.FeatureIndex].FeatureTag != "rvrn":
                shared.update(replacement.Feature.LookupListIndex)
    if not has_variations:
        raise ValueError("The selected rvrn feature has no axis-dependent substitutions.")
    mappings = {}
    for index in sorted(lookup_indices):
        lookup = table.LookupList.Lookup[index]
        if lookup.LookupType not in (1, 7) or lookup.LookupFlag:
            raise ValueError("Only unfiltered single-glyph rvrn substitutions can be inherited.")
        mappings[index] = []
        for subtable in lookup.SubTable:
            if lookup.LookupType == 7:
                if subtable.ExtensionLookupType != 1:
                    raise ValueError("Only unfiltered single-glyph rvrn substitutions can be inherited.")
                subtable = subtable.ExtSubTable
            mappings[index].append(subtable.mapping)
    return mappings, bool(shared & lookup_indices)


def script_languages(table, scripts, number, selected):
    if selected is None:
        selected = otTables.Script()
        selected.DefaultLangSys = None
        selected.LangSysRecord = []
        record = otTables.ScriptRecord()
        record.ScriptTag = ot_tags_from_script(script(number))[0]
        record.Script = selected
        scripts[record.ScriptTag] = selected
        table.ScriptList.ScriptRecord.append(record)
        table.ScriptList.ScriptRecord.sort(key=lambda item: item.ScriptTag)
    if selected.DefaultLangSys is None:
        language = otTables.LangSys()
        language.LookupOrder = None
        language.ReqFeatureIndex = 0xFFFF
        language.FeatureIndex = []
        selected.DefaultLangSys = language
    return [selected.DefaultLangSys, *(record.LangSys for record in selected.LangSysRecord)]


def register_rvrn(table, languages):
    features = table.FeatureList.FeatureRecord
    record = otTables.FeatureRecord()
    record.FeatureTag = "rvrn"
    record.Feature = otTables.Feature()
    record.Feature.FeatureParams = None
    record.Feature.LookupListIndex = []
    for language in languages:
        language.FeatureIndex.append(len(features))
    features.append(record)
    sortFeatureList(table)


def extend_feature(table, source_index, dest_index, groups, names):
    """Clone just the new-glyph rules and follow the source's feature at every condition."""
    features = table.FeatureList.FeatureRecord
    lookups = table.LookupList.Lookup
    indices = {}
    for index, mappings in groups.items():
        subtables = [buildSingleSubstSubtable({names[old]: names[new] for old, new in row.items() if old in names})
                     for row in mappings]
        if any(subtables):
            indices[index] = len(lookups)
            lookups.append(buildLookup(subtables, table="GSUB", extension=True))

    def transferred(feature):
        return [indices[index] for index in feature.LookupListIndex if index in indices]

    source = features[source_index].Feature
    dest = features[dest_index].Feature
    default = [*dest.LookupListIndex, *transferred(source)]
    for variation in variation_records(table):
        if variation.FeatureTableSubstitution is None:
            continue
        records = variation.FeatureTableSubstitution.SubstitutionRecord
        by_feature = {record.FeatureIndex: record.Feature for record in records}
        inherited = by_feature.get(source_index, source)
        target = by_feature.get(dest_index, dest)
        combined = [*target.LookupListIndex, *transferred(inherited)]
        if dest_index in by_feature:
            target.LookupListIndex = combined
        elif combined != default:
            replacement = buildFeatureTableSubstitutionRecord(dest_index, combined)
            replacement.Feature.FeatureParams = target.FeatureParams
            records.append(replacement)
            records.sort(key=lambda record: record.FeatureIndex)
    dest.LookupListIndex = default


def extend_axis_alternates(font, source_mapping, target_mapping, donors, authored, append_alternate):
    if "fvar" not in font or "GSUB" not in font or any(tag in font for tag in ("COLR", "SVG ", "sbix", "CBDT", "EBDT")):
        raise ValueError("Inheriting axis alternates requires a monochrome variable font with GSUB.")
    table = font["GSUB"].table
    if not table.ScriptList or not table.FeatureList or not table.LookupList:
        raise ValueError("The source GSUB has no usable script, feature or lookup list.")
    scripts = {record.ScriptTag: record.Script for record in table.ScriptList.ScriptRecord}
    occupied = set(font.getGlyphOrder())
    varc = set(font["VARC"].table.Coverage.glyphs) if "VARC" in font else set()
    copies = {}
    for number, donor in donors.items():
        target = target_mapping[number]
        selected = effective_script(scripts, number)
        bindings = {rvrn_index(table, getattr(effective_script(scripts, char), "DefaultLangSys", None))
                    for char, glyph in source_mapping.items() if glyph == donor}
        if len(bindings) != 1 or None in bindings:
            raise ValueError(f"{chr(number)}: the donor must have a single rvrn feature across its default script languages.")
        source_index = next(iter(bindings))
        groups, shared = rvrn_mappings(table, source_index)
        mappings = [row for group in groups.values() for row in group]
        names = {donor: target}
        pending = [donor]
        for source in pending:
            for mapping in mappings:
                alternate = mapping.get(source)
                if alternate is None or alternate in names:
                    continue
                index = len(names)
                name = f"{target}.rvrn{index}"
                while name in occupied:
                    name += ".added"
                if len(occupied) >= 65535:
                    raise ValueError("Adding axis alternates exceeds the OpenType glyph limit.")
                if number not in authored and alternate in varc:
                    raise ValueError(f"{chr(number)}: alternate {alternate!r} uses unsupported VARC data.")
                names[alternate] = name
                pending.append(alternate)
                occupied.add(name)
        if len(names) == 1:
            raise ValueError(f"{chr(number)}: donor {donor!r} has no supported rvrn alternate.")
        expected = names.keys() - {donor}
        if number in authored:
            given = authored[number].keys()
            absent = ", ".join(sorted(expected - given)) or "none"
            extra = ", ".join(sorted(given - expected)) or "none"
            if expected != given:
                raise ValueError(f"{chr(number)}: wrong rvrn drawings (missing {absent}, unexpected {extra}).")
        for alternate in pending[1:]:
            append_alternate(number, names[alternate], alternate)
        languages = script_languages(table, scripts, number, selected)
        unbound = [language for language in languages if rvrn_index(table, language) is None]
        if unbound:
            record = table.FeatureList.FeatureRecord[source_index]
            register_rvrn(table, unbound)
            source_index = next(index for index, item in enumerate(table.FeatureList.FeatureRecord) if item is record)
        for feature in sorted({rvrn_index(table, language) for language in languages}):
            if feature == source_index and not shared:
                for mapping in mappings:
                    for source, name in names.items():
                        if source in mapping:
                            mapping[name] = names[mapping[source]]
            else:
                extend_feature(table, source_index, feature, groups, names)
        copies[number] = tuple(names.values())
    font.setGlyphOrder(font.getGlyphOrder())
    return copies
