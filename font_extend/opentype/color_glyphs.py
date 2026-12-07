"""Extend COLR base records while retaining the original paint and palette data."""

from copy import copy

from fontTools.ttLib.tables import otTables
from fontTools.ttLib.tables.otBase import OTTableReader, OTTableWriter
from fontTools.ttLib.tables.otTables import PaintFormat


def exact_component(recording):
    operations = recording.value
    if len(operations) == 1 and operations[0][0] == "addComponent":
        name, transform = operations[0][1]
        if tuple(transform) == (1, 0, 0, 1, 0, 0):
            return name
    return None


class ColorGlyphs:
    def __init__(self, font):
        # Use the native v0 records too, so shared layer ranges stay shared.
        table = self.table = otTables.COLR()
        table.decompile(OTTableReader(font.getTableData("COLR"), tableTag="COLR"), font)
        self.bases = getattr(table.BaseGlyphRecordArray, "BaseGlyphRecord", [])
        self.paints = getattr(getattr(table, "BaseGlyphList", None), "BaseGlyphPaintRecord", [])
        self.clips = getattr(getattr(table, "ClipList", None), "clips", {})
        self.layers = getattr(table.LayerRecordArray, "LayerRecord", [])
        self.paint_layers = getattr(getattr(table, "LayerList", None), "Paint", [])
        self.bases_by_name = {item.BaseGlyph: item for item in self.bases}
        self.paints_by_name = {item.BaseGlyph: item for item in self.paints}

    def copy(self, source, target):
        copied = False
        for records, by_name in ((self.bases, self.bases_by_name), (self.paints, self.paints_by_name)):
            if source in by_name:
                # This reuses the donor's layer index or paint root. It does not duplicate its graph.
                record = copy(by_name[source])
                record.BaseGlyph = target
                records.append(record)
                by_name[target] = record
                copied = True
        if copied and source in self.clips:
            self.clips[target] = self.clips[source]
        return copied

    def solid_layers(self, source):
        record = self.bases_by_name.get(source)
        if record is None:
            return []
        section = self.layers[record.FirstLayerIndex:record.FirstLayerIndex + record.NumLayers]
        return [(layer.LayerGlyph, layer.PaletteIndex) for layer in section]

    def direct_paint_layers(self, source):
        record = self.paints_by_name.get(source)
        if record is None:
            return []
        root = record.Paint
        if root.Format == PaintFormat.PaintColrLayers:
            start = root.FirstLayerIndex
            return self.paint_layers[start:start + root.NumLayers]
        return [root]

    def donor_fill(self, source, index):
        layers = self.direct_paint_layers(source)
        if not 0 <= index < len(layers):
            raise ValueError(f"{source}: choose one of the source's {len(layers)} COLRv1 layers.")
        node = layers[index]
        if node.Format != PaintFormat.PaintGlyph or not PaintFormat.PaintSolid <= node.Paint.Format <= PaintFormat.PaintVarSweepGradient:
            raise ValueError(f"{source} layer {index}: select a glyph filled directly with a solid paint or gradient.")
        return node.Paint

    def author_paints(self, glyph, layers):
        if len(layers) > 255:
            raise ValueError("A COLRv1 layer stack can contain at most 255 layers.")
        if self.table.BaseGlyphList is None:
            self.table.BaseGlyphList = otTables.BaseGlyphList()
            self.table.BaseGlyphList.BaseGlyphPaintRecord = self.paints
        nodes = []
        for name, fill in layers:
            if isinstance(fill, int):
                palette = fill
                fill = otTables.Paint()
                fill.Format = PaintFormat.PaintSolid
                fill.PaletteIndex, fill.Alpha = palette, 1
            node = otTables.Paint()
            node.Format, node.Glyph, node.Paint = PaintFormat.PaintGlyph, name, fill
            nodes.append(node)
        root = nodes[0]
        if len(nodes) > 1:
            if self.table.LayerList is None:
                self.table.LayerList = otTables.LayerList()
                self.table.LayerList.Paint = self.paint_layers
            root = otTables.Paint()
            root.Format = PaintFormat.PaintColrLayers
            root.FirstLayerIndex, root.NumLayers = len(self.paint_layers), len(nodes)
            self.paint_layers.extend(nodes)
        record = otTables.BaseGlyphPaintRecord()
        record.BaseGlyph, record.Paint = glyph, root
        self.paints.append(record)
        self.paints_by_name[glyph] = record

    def author(self, glyph, layers):
        if len(self.layers) + len(layers) > 65535:
            raise ValueError("Adding these shapes exceeds the COLR limit of 65535 layer records.")
        if self.table.BaseGlyphRecordArray is None:
            self.table.BaseGlyphRecordArray = otTables.BaseGlyphRecordArray()
            self.table.BaseGlyphRecordArray.BaseGlyphRecord = self.bases
        if self.table.LayerRecordArray is None:
            self.table.LayerRecordArray = otTables.LayerRecordArray()
            self.table.LayerRecordArray.LayerRecord = self.layers
        record = otTables.BaseGlyphRecord()
        record.BaseGlyph = glyph
        record.FirstLayerIndex = len(self.layers)
        record.NumLayers = len(layers)
        self.bases.append(record)
        self.bases_by_name[glyph] = record
        for layer_name, palette in layers:
            layer = otTables.LayerRecord()
            layer.LayerGlyph = layer_name
            layer.PaletteIndex = palette
            self.layers.append(layer)

    def remove_new_bases(self, original_names, layer_count, paint_layer_count):
        self.bases[:] = [item for item in self.bases if item.BaseGlyph in original_names]
        self.paints[:] = [item for item in self.paints if item.BaseGlyph in original_names]
        del self.layers[layer_count:]
        del self.paint_layers[paint_layer_count:]
        if not self.bases:
            self.table.BaseGlyphRecordArray = None
        if not self.layers:
            self.table.LayerRecordArray = None
        if self.table.Version >= 1:
            if not self.paints:
                self.table.BaseGlyphList = None
            if not self.paint_layers:
                self.table.LayerList = None
        for name in self.clips.keys() - original_names:
            del self.clips[name]

    def sort_bases(self, font):
        self.bases.sort(key=lambda item: font.getGlyphID(item.BaseGlyph))
        self.paints.sort(key=lambda item: font.getGlyphID(item.BaseGlyph))

    def compile(self, font):
        writer = OTTableWriter(tableTag="COLR")
        self.table.compile(writer, font)
        return writer.getAllData()


def check_color_glyphs(original, candidate, old_names, requested, authored):
    errors = []
    if ("CPAL" in original) != ("CPAL" in candidate) or (
        "CPAL" in original and original.getTableData("CPAL") != candidate.getTableData("CPAL")
    ):
        errors.append("Original color palettes changed.")
    if ("COLR" in original) != ("COLR" in candidate):
        errors.append("Original COLR table presence changed.")
    elif "COLR" in original:
        before = ColorGlyphs(original)
        after = ColorGlyphs(candidate)
        if requested is None:
            after.remove_new_bases(old_names, len(before.layers), len(before.paint_layers))
            if before.compile(original) != after.compile(candidate):
                errors.append("Original COLR layers, paints, clips or variations changed.")
        else:
            for name in candidate.getGlyphOrder()[len(old_names):]:
                if name in requested and name not in authored:
                    before.copy(requested[name], name)
            for name, layers in authored.items():
                before.author(name, layers)
            before.sort_bases(candidate)
            if before.compile(candidate) != after.compile(candidate):
                errors.append("COLR does not match the source plus the requested color glyph copies and layers.")
    return errors
