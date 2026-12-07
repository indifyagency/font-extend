"""Map measured counters to editable paths and check the rebuilt variants."""

from collections import defaultdict
from itertools import pairwise

from fontTools.misc.transform import Transform
from fontTools.pens.boundsPen import BoundsPen
from fontTools.pens.pointInsidePen import PointInsidePen
from fontTools.pens.pointPen import PointToSegmentPen, SegmentToPointPen
from fontTools.pens.recordingPen import RecordingPointPen
from fontTools.pens.reverseContourPen import ReverseContourPen
from fontTools.pens.transformPen import TransformPen, TransformPointPen


def point_paths(drawing):
    paths = []
    for operation in drawing.value:
        if operation[0] in ("beginPath", "addComponent"):
            paths.append(RecordingPointPen())
        paths[-1].value.append(operation)
    return paths


def editable_counters(paths, mask):
    outlines = {}
    for index, path in enumerate(paths):
        if path.value[0][0] != "beginPath":
            continue
        bounds = BoundsPen(None)
        path.replay(PointToSegmentPen(bounds))
        if bounds.bounds:
            outlines[index] = bounds.bounds

    choices = {}
    for space in mask.measures():
        matched = []
        for index, bounds in outlines.items():
            if max(abs(x - y) for x, y in zip(bounds, space["bounds"], strict=True)) > 2 * mask.pixel + 1:
                continue
            inside = PointInsidePen(None, tuple(space["section_point"]), evenOdd=True)
            paths[index].replay(PointToSegmentPen(inside))
            if inside.getResult():
                matched.append(index)
        if len(matched) == 1:
            index, = matched
            choices[space["number"]] = index, outlines[index]
    return choices


def counter_transforms(choices, outer, scale_x, scale_y):
    transforms = {}
    for index, (left, bottom, right, top) in choices.items():
        cx, cy = (left + right) / 2, (bottom + top) / 2
        if not (outer[0] < cx + (left - cx) * scale_x < cx + (right - cx) * scale_x < outer[2]
                and outer[1] < cy + (bottom - cy) * scale_y < cy + (top - cy) * scale_y < outer[3]):
            raise ValueError("A resized counter would reach the exterior bounds.")
        transforms[index] = Transform(scale_x, 0, 0, scale_y, cx * (1 - scale_x), cy * (1 - scale_y))
    return transforms


def scale_counters(paths, choices, outer, scale_x, scale_y):
    transforms = counter_transforms(choices, outer, scale_x, scale_y)

    def draw(pen):
        for index, path in enumerate(paths):
            destination = TransformPointPen(pen, transforms[index]) if index in transforms else pen
            path.replay(destination)

    return draw


def overlap_outline(paths, mask):
    try:
        import pathops
    except ImportError as error:
        raise ValueError("Install requirements.txt to edit counters between overlapping strokes.") from error

    original = pathops.Path()
    pen = original.getPen(allow_open_paths=False)
    for path in paths:
        path.replay(PointToSegmentPen(pen))
    contours = RecordingPointPen()
    try:
        merged = pathops.simplify(original, clockwise=original.clockwise)
        merged.draw(SegmentToPointPen(contours))
    except pathops.PathOpsError as error:
        raise ValueError(f"Could not isolate counters between overlapping strokes: {error}") from error
    outlines = point_paths(contours)
    return original, outlines, editable_counters(outlines, mask)


def track_overlapping_counters(before, after):
    def centers(spaces):
        x, y = spaces.left, spaces.top
        width, height = len(spaces.bitmap[0]), len(spaces.bitmap)
        result = {}
        for row in spaces.measures():
            left, bottom, right, top = row["bounds"]
            cx, cy = (left + right) / (2 * spaces.pixel), (bottom + top) / (2 * spaces.pixel)
            result[row["number"]] = (cx - x) / width, (y - cy) / height
        return result

    def nearest(source, target):
        correspondence = {}
        for index, (x, y) in source.items():
            distances = sorted(((u-x)**2 + (v-y)**2, match) for match, (u, v) in target.items())
            if len(distances) > 1 and abs(distances[0][0] - distances[1][0]) <= 1e-8:
                raise ValueError("Counter positions do not identify a unique match across masters.")
            correspondence[index] = distances[0][1]
        return correspondence

    if len(before.spaces) != len(after.spaces):
        raise ValueError("The number of counters differs across masters.")
    source, target = centers(before), centers(after)
    forward, backward = nearest(source, target), nearest(target, source)
    if any(backward[match] != index for index, match in forward.items()):
        raise ValueError("Counter positions do not identify a unique match across masters.")
    return forward


def intermediate_counter_locations(locations, fractions=(0.5,)):
    base = locations[0]
    pairs = [(base, location) for location in locations[1:]]
    for axis in base:
        rows = defaultdict(list)
        others = [tag for tag in base if tag != axis]
        for location in locations:
            rows[tuple(location[tag] for tag in others)].append(location)
        for row in rows.values():
            pairs.extend(pairwise(sorted(row, key=lambda location: location[axis])))
    authored = {tuple(location[tag] for tag in base) for location in locations}
    between = dict.fromkeys(tuple(a[tag] + fraction * (b[tag] - a[tag]) for tag in base)
                            for a, b in pairs for fraction in fractions)
    return [dict(zip(base, point, strict=True)) for point in between if point not in authored]


def padded_counters(previous, outlines, choices, padding, method):
    import pathops

    if method == "scaled":
        # A small affine expansion uses the same segments as the source counter in every master.
        expanded = pathops.Path()
        pen = expanded.getPen()
        for index, (left, bottom, right, top) in choices.items():
            cx, cy = (left + right) / 2, (bottom + top) / 2
            sx, sy = 1 + 2 * padding / (right - left), 1 + 2 * padding / (top - bottom)
            transform = Transform(sx, 0, 0, sy, cx * (1 - sx), cy * (1 - sy))
            outlines[index].replay(PointToSegmentPen(TransformPen(pen, transform)))
        return expanded

    border = pathops.Path(previous)
    border.stroke(2 * padding, pathops.LineCap.ROUND_CAP, pathops.LineJoin.ROUND_JOIN, 4)
    border.convertConicsToQuads(padding / 10)
    return pathops.op(previous, border, pathops.PathOp.UNION, clockwise=previous.clockwise)


def scale_overlapping_counters(paths, original, outlines, choices, outer, padding, scale_x, scale_y,
                               padding_method="rounded", padding_multiplier=1):
    import pathops

    transforms = counter_transforms(choices, outer, scale_x, scale_y)
    previous, resized = pathops.Path(), pathops.Path()
    old_pen, new_pen = previous.getPen(), resized.getPen()
    for index, transform in transforms.items():
        outlines[index].replay(PointToSegmentPen(old_pen))
        outlines[index].replay(PointToSegmentPen(TransformPen(new_pen, transform)))
    try:
        fill = pathops.op(previous, resized, pathops.PathOp.DIFFERENCE, clockwise=original.clockwise)
        if fill.area:
            # Meet the original rim through a small overlap so rounding cannot leave pinholes.
            padded = padded_counters(previous, outlines, choices, padding * padding_multiplier, padding_method)
            fill = pathops.op(padded, resized, pathops.PathOp.DIFFERENCE, clockwise=original.clockwise)
        # Cancel each stroke's winding inside the resized space. Cancelling just one layer
        # would leave ink where two or more of the original strokes overlap.
        cutouts = [pathops.op(path, resized, pathops.PathOp.INTERSECTION, clockwise=path.clockwise)
                   for path in original.contours]
    except pathops.PathOpsError as error:
        raise ValueError(f"Could not resize the overlapping counter: {error}") from error

    def draw(pen):
        for path in paths:
            path.replay(pen)
        segments = SegmentToPointPen(pen)
        fill.draw(segments)
        for cutout in cutouts:
            cutout.draw(ReverseContourPen(segments))

    return draw


def verify_overlap_scale(before, after, requested, scale_x, scale_y):
    unchanged = {tuple(space) for index, space in enumerate(before.spaces, 1) if index not in requested}
    remaining = {row["number"]: row for space, row in zip(after.spaces, after.measures(), strict=True)
                 if tuple(space) not in unchanged}
    margin = 2 * before.pixel * max(1, scale_x, scale_y)
    for row in before.measures():
        if row["number"] not in requested:
            continue
        left, bottom, right, top = row["bounds"]
        cx, cy = (left + right) / 2, (bottom + top) / 2
        target = (cx + (left-cx)*scale_x, cy + (bottom-cy)*scale_y,
                  cx + (right-cx)*scale_x, cy + (top-cy)*scale_y)
        area = row["area"] * scale_x * scale_y
        edge_band = 2 * margin * (row["width"] * scale_x + row["height"] * scale_y)
        matches = [index for index, candidate in remaining.items()
                   if abs(candidate["area"] - area) <= edge_band
                   and all(abs(a-b) <= margin for a, b in zip(target, candidate["bounds"], strict=True))]
        if len(matches) != 1:
            raise ValueError("The rebuilt counter does not have the requested position and size.")
        del remaining[matches[0]]


def verify_counter_change(before, after, requested):
    if len(before.spaces) != len(after.spaces):
        raise ValueError("The number of closed counters changed after rebuilding.")
    if before.filled() != after.filled():
        raise ValueError("The exterior silhouette changed after rebuilding.")
    unaffected = {tuple(space) for index, space in enumerate(before.spaces, 1)
                  if index not in requested}
    remaining = {tuple(space) for space in after.spaces}
    if not unaffected <= remaining:
        raise ValueError("An unselected counter changed after rebuilding.")
    if any(tuple(before.spaces[index - 1]) in remaining for index in requested):
        raise ValueError("A selected counter's change is below the measurement resolution.")
