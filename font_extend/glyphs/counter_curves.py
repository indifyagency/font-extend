"""Subdivide generated TrueType overlays at corresponding points in the masters."""

from itertools import accumulate
from math import isfinite

from fontTools.misc.bezierTools import calcQuadraticArcLength, splitQuadraticAtT
from fontTools.pens.basePen import BasePen
from fontTools.pens.cu2quPen import Cu2QuPen
from fontTools.pens.pointPen import PointToSegmentPen, SegmentToPointPen
from fontTools.pens.recordingPen import RecordingPointPen

from font_extend.glyphs.counter_variants import point_paths


class QuadraticSegments(BasePen):
    def __init__(self):
        super().__init__(None)
        self.curves = []

    def _moveTo(self, point):
        pass

    def _lineTo(self, point):
        start = self._getCurrentPoint()
        midpoint = tuple((a + b) / 2 for a, b in zip(start, point, strict=True))
        self.curves.append((start, midpoint, point))

    def _qCurveToOne(self, control, end):
        self.curves.append((self._getCurrentPoint(), control, end))

    def _closePath(self):
        pass


def _ordered_segments(path):
    segments = QuadraticSegments()
    path.replay(PointToSegmentPen(Cu2QuPen(segments, max_err=0.25), outputImpliedClosingLine=True))
    curves = []
    for curve in segments.curves:
        start, control, end = (point[0] for point in curve)
        denominator = start - 2 * control + end
        extreme = (start - control) / denominator if denominator else 0
        if 1e-8 < extreme < 1 - 1e-8:
            curves.extend(splitQuadraticAtT(*curve, extreme))
        elif any(point != curve[0] for point in curve[1:]):
            curves.append(curve)
    if not curves:
        raise ValueError("An overlay contour has no measurable length in one master.")
    # Give each closed contour the same geometric starting point before matching distances.
    anchor = min(range(len(curves)), key=lambda index: (round(curves[index][0][0], 5), curves[index][0][1]))
    return curves[anchor:] + curves[:anchor]


def _parameter_at_distance(curve, distance):
    low, high = 0.0, 1.0
    for _ in range(24):
        middle = (low + high) / 2
        left, _ = splitQuadraticAtT(*curve, middle)
        if calcQuadraticArcLength(*left) < distance:
            low = middle
        else:
            high = middle
    return (low + high) / 2


def _subdivide_contours(paths):
    masters = [_ordered_segments(path) for path in paths]
    distances = [list(accumulate(calcQuadraticArcLength(*curve) for curve in curves)) for curves in masters]
    if any(not isfinite(row[-1]) or row[-1] <= 0 for row in distances):
        raise ValueError("An overlay contour has no finite arc length.")
    positions = [[0, *(distance / row[-1] for distance in row)] for row in distances]
    common = sorted({round(position, 10) for row in positions for position in row[1:-1]})
    result = []
    for curves, row, offsets in zip(masters, positions, distances, strict=True):
        refined = []
        for curve, start, end in zip(curves, row[:-1], row[1:], strict=True):
            parameters = [_parameter_at_distance(curve, (position - start) * offsets[-1])
                          for position in common if start + 1e-8 < position < end - 1e-8]
            refined.extend(splitQuadraticAtT(*curve, *parameters) if parameters else [curve])
        result.append(refined)
    if len({len(curves) for curves in result}) != 1:
        raise ValueError("Overlay segment positions could not be matched across masters.")
    return result


def subdivide_overlays(drawings, original_count):
    paths = [point_paths(drawing) for drawing in drawings]
    if len({len(master) for master in paths}) != 1:
        raise ValueError("Overlay contour counts differ across masters.")
    added = [_subdivide_contours(column) for column in zip(*(row[original_count:] for row in paths), strict=True)]
    if not added:
        return drawings
    result = []
    for master, outlines in zip(paths, zip(*added, strict=True), strict=True):
        drawing = RecordingPointPen()
        for contour in master[:original_count]:
            contour.replay(drawing)
        pen = SegmentToPointPen(drawing)
        for curves in outlines:
            start = curves[0][0]
            pen.moveTo(start)
            for _, control, end in curves[:-1]:
                pen.qCurveTo(control, end)
            pen.qCurveTo(curves[-1][1], start)
            pen.closePath()
        result.append(drawing)
    return result
