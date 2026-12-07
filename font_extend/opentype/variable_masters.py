"""Interpolate newly drawn TrueType and CFF2 outlines without rebuilding the source font."""

from itertools import combinations, product

from fontTools.cffLib import VarStoreData
from fontTools.misc.arrayTools import intRect
from fontTools.misc.fixedTools import floatToFixedToFloat
from fontTools.misc.roundTools import otRound
from fontTools.pens.areaPen import AreaPen
from fontTools.pens.boundsPen import BoundsPen
from fontTools.pens.pointPen import PointToSegmentPen
from fontTools.ttLib import newTable
from fontTools.ttLib.tables import otTables
from fontTools.ttLib.tables._g_l_y_f import GlyphCoordinates, flagCubic, flagOnCurve
from fontTools.ttLib.tables.otTables import NO_VARIATION_INDEX
from fontTools.ttLib.tables.TupleVariation import TupleVariation
from fontTools.varLib.builder import buildVarData, buildVarRegion, buildVarRegionList, buildVarStore
from fontTools.varLib.cff import CFF2CharStringMergePen
from fontTools.varLib.models import VariationModel

from font_extend.opentype.variable_glyphs import METRIC_MAPS, metric_mapping, region_tuple


def normalized_master(font, location):
    normalized = font.normalizeLocation(location)
    return {tag: rounded for tag, value in normalized.items()
            if (rounded := floatToFixedToFloat(value, 14))}


def master_coverage(font, masters):
    axes = font["fvar"].axes
    defaults = {axis.axisTag: axis.defaultValue for axis in axes}
    report = {}
    for number, rows in masters.items():
        authored = {tuple(sorted(location.items())) for location, _, _ in rows}
        ranges = {}
        for tag, default in defaults.items():
            values = [default, *(data.master_location[tag] for _, data, _ in rows)]
            ranges[tag] = [min(values), max(values)]
        active = [axis for axis in axes if ranges[axis.axisTag][0] != ranges[axis.axisTag][1]]
        extremes = [[(axis.axisTag, value) for value in (axis.minValue, axis.maxValue)
                     if value != axis.defaultValue] for axis in active]

        def unauthored(probes):
            return [dict(probe) for probe in probes
                    if tuple(sorted(normalized_master(font, defaults | dict(probe)).items())) not in authored]

        report[chr(number)] = {
            "authored_locations": len(rows) + 1,
            "authored_ranges": ranges,
            "unmodeled_axes": [axis.axisTag for axis in axes if axis not in active],
            "missing_endpoints": unauthored((point,) for axis in extremes for point in axis),
            "missing_pair_corners": unauthored(point for pair in combinations(extremes, 2) for point in product(*pair)),
        }
    return report


class ContourAreas(AreaPen):
    def __init__(self):
        super().__init__()
        self.areas = []

    def _closePath(self):
        super()._closePath()
        self.areas.append(self.value)
        self.value = 0


def verify_winding(name, outlines):
    winding = []
    for outline in outlines:
        pen = ContourAreas()
        outline(pen)
        winding.append(pen.areas)
    if any(len({area > 0 for area in contour if area}) > 1 for contour in zip(*winding)):
        raise ValueError(f"{name}: matching master contours must keep the same winding direction.")


def topology(glyph):
    return glyph.endPtsOfContours, tuple(flag & (flagOnCurve | flagCubic) for flag in glyph.flags)


def coordinates(glyph, width, vertical):
    values = GlyphCoordinates(glyph.coordinates)
    advance, origin = vertical or (0, 0)
    # The default left phantom is zero because lsb equals xMin.
    values.extend(((0, 0), (width, 0), (0, origin), (0, origin - advance)))
    return values


def append_store_data(store, axis_tags, supports, rows):
    regions = store.VarRegionList.Region
    index_by_region = {region_tuple(region): index for index, region in enumerate(regions)}
    indices = []
    for support in supports:
        region = buildVarRegion(support, axis_tags)
        key = region_tuple(region)
        if key not in index_by_region:
            if len(regions) == 65535:
                raise ValueError("The metric variation store has no free regions.")
            index_by_region[key] = len(regions)
            regions.append(region)
        indices.append(index_by_region[key])
    store.VarRegionList.RegionCount = len(regions)
    index = len(store.VarData)
    if index == 65535:
        raise ValueError("The metric variation store has no free outer indices.")
    store.VarData.append(buildVarData(indices, rows, optimize=bool(rows)))
    store.VarDataCount = len(store.VarData)
    return index


def append_metric_delta(store, axis_tags, supports, deltas):
    active = [(support, delta) for support, delta in zip(supports, deltas) if delta]
    if not active:
        return NO_VARIATION_INDEX
    regions, values = zip(*active)
    return append_store_data(store, axis_tags, regions, [values]) << 16


def empty_store(axis_tags):
    return buildVarStore(buildVarRegionList([], axis_tags), [])


def add_master_metrics(font, name, model, bounds, widths):
    order = font.getGlyphOrder()
    if "CFF2" in font and "HVAR" not in font and len(set(widths)) > 1:
        hvar = font["HVAR"] = newTable("HVAR")
        hvar.table = otTables.HVAR()
        hvar.table.Version = 0x00010000
        hvar.table.VarStore = empty_store(model.axisOrder)
        hvar.table.AdvWidthMap = otTables.VarIdxMap()
        hvar.table.AdvWidthMap.mapping = dict.fromkeys(order, NO_VARIATION_INDEX)
        hvar.table.LsbMap = hvar.table.RsbMap = None
    if "HVAR" in font:
        hvar = font["HVAR"].table
        metrics = (
            widths,
            [box[0] for box in bounds],
            [width - box[2] for box, width in zip(bounds, widths)],
        )
        for index, (attribute, values) in enumerate(zip(METRIC_MAPS["HVAR"], metrics)):
            mapping = metric_mapping(hvar, attribute, index == 0, order)
            if mapping is not None:
                deltas = model.getDeltas(values, round=otRound)
                mapping.mapping[name] = append_metric_delta(
                    hvar.VarStore, model.axisOrder, model.supports[1:], deltas[1:],
                )
    if "VVAR" in font:
        vvar = font["VVAR"].table
        for index, attribute in enumerate(METRIC_MAPS["VVAR"]):
            mapping = metric_mapping(vvar, attribute, index == 0, order)
            if mapping is not None:
                mapping.mapping[name] = NO_VARIATION_INDEX


def glyph_bounds(glyph):
    return glyph.xMin, glyph.yMin, glyph.xMax, glyph.yMax


def update_headers(font, bounds, width, vertical):
    x_min, y_min, x_max, y_max = bounds[0]
    head = font["head"]
    for index, field in enumerate(("xMin", "yMin", "xMax", "yMax")):
        bound = min if field.endswith("Min") else max
        setattr(head, field, bound(getattr(head, field), *(box[index] for box in bounds)))
    horizontal = font["hhea"]
    horizontal.advanceWidthMax = max(horizontal.advanceWidthMax, width)
    horizontal.minLeftSideBearing = min(horizontal.minLeftSideBearing, x_min)
    horizontal.minRightSideBearing = min(horizontal.minRightSideBearing, width - x_max)
    horizontal.xMaxExtent = max(horizontal.xMaxExtent, x_max)
    if vertical:
        advance, origin = vertical
        top = origin - y_max
        extent = origin - y_min
        header = font["vhea"]
        header.advanceHeightMax = max(header.advanceHeightMax, advance)
        header.minTopSideBearing = min(header.minTopSideBearing, top)
        header.minBottomSideBearing = min(header.minBottomSideBearing, advance - extent)
        header.yMaxExtent = max(header.yMaxExtent, extent)


def append_master_glyph(font, name, locations, glyphs, widths, vertical):
    if any(glyph.numberOfContours <= 0 for glyph in glyphs):
        raise ValueError(f"{name}: masters require closed, non-component outlines.")
    reference = topology(glyphs[0])
    if any(topology(glyph) != reference for glyph in glyphs[1:]):
        raise ValueError(f"{name}: master contour counts, point counts and point types must match.")
    if any(flag & flagCubic for flag in glyphs[0].flags):
        raise ValueError(f"{name}: master outlines must compile to quadratic TrueType curves.")
    verify_winding(name, [lambda pen, glyph=glyph: glyph.draw(pen, font["glyf"]) for glyph in glyphs])
    axis_tags = [axis.axisTag for axis in font["fvar"].axes]
    model = VariationModel(locations, axisOrder=axis_tags)
    deltas = model.getDeltas([coordinates(glyph, width, vertical) for glyph, width in zip(glyphs, widths)])

    if "gvar" not in font:
        table = font["gvar"] = newTable("gvar")
        table.version = 1
        table.reserved = 0
        table.variations = {}
    variations = font["gvar"].variations
    tuples = []
    for support, values in zip(model.supports[1:], deltas[1:]):
        points = [(otRound(x), otRound(y)) for x, y in values]
        if any(x or y for x, y in points):
            tuples.append(TupleVariation(support, points))
    variations[name] = tuples
    bounds = [glyph_bounds(glyph) for glyph in glyphs]
    add_master_metrics(font, name, model, bounds, widths)
    font["glyf"][name] = glyphs[0]
    font["hmtx"][name] = (widths[0], glyphs[0].xMin)
    if vertical:
        advance, origin = vertical
        font["vmtx"][name] = (advance, origin - glyphs[0].yMax)
    maxp = font["maxp"]
    maxp.maxPoints = max(maxp.maxPoints, len(glyphs[0].coordinates))
    maxp.maxContours = max(maxp.maxContours, glyphs[0].numberOfContours)
    update_headers(font, bounds, widths[0], vertical)


def cff2_master_glyph(font, top, private, name, locations, drawings, widths, vertical):
    signatures = [
        tuple((op, args[1] if op == "addPoint" else None) for op, args, _ in drawing.value)
        for drawing in drawings
    ]
    if any(signature != signatures[0] for signature in signatures[1:]):
        raise ValueError(f"{name}: master contour counts, point counts and point types must match.")

    def replay(drawing, pen):
        drawing.replay(PointToSegmentPen(pen))

    verify_winding(name, [lambda pen, drawing=drawing: replay(drawing, pen) for drawing in drawings])
    model = VariationModel(locations, axisOrder=[axis.axisTag for axis in font["fvar"].axes])
    pen = CFF2CharStringMergePen([], name, len(drawings), 0, roundTolerance=0)
    bounds = []
    for index, drawing in enumerate(drawings):
        pen.restart(index)
        replay(drawing, pen)
        bounds_pen = BoundsPen(None)
        replay(drawing, bounds_pen)
        if bounds_pen.bounds is None:
            raise ValueError(f"{name}: empty master outline.")
        bounds.append(intRect(bounds_pen.bounds))
    outline = pen.getCharString(private, top.CharStrings.globalSubrs, var_model=model)
    if "blend" in outline.program:
        store = getattr(top, "VarStore", None)
        if store is None:
            store = top.VarStore = VarStoreData(otVarStore=empty_store(model.axisOrder))
            for dictionary in top.FDArray:
                dictionary.Private.vstore = store
            private.vstore = store
        index = append_store_data(store.otVarStore, model.axisOrder, model.supports[1:], [])
        outline.program[:0] = [index, "vsindex"]
    add_master_metrics(font, name, model, bounds, widths)
    font["hmtx"][name] = (widths[0], bounds[0][0])
    if vertical:
        advance, origin = vertical
        font["vmtx"][name] = (advance, origin - bounds[0][3])
    update_headers(font, bounds, widths[0], vertical)
    return outline
