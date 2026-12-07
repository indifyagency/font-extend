"""List and move explicit points in an editable GLIF."""

import json
import math
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from xml.etree import ElementTree as ET

from fontTools.pens.recordingPen import RecordingPointPen
from fontTools.ufoLib.glifLib import readGlyphFromString


def _pair(value):
    return isinstance(value, list) and len(value) == 2


def _finite(value):
    return type(value) in (float, int) and (type(value) is int or math.isfinite(value))


def _positions(root):
    contours = [contour.findall("point") for contour in root.findall("outline/contour")]
    if root.get("format") == "1":
        # A named single move was an anchor in GLIF 1.
        contours = [points for points in contours
                    if not (len(points) == 1 and points[0].get("type") == "move" and points[0].get("name"))]
    return contours


def _coordinates(node):
    values = []
    for axis in ("x", "y"):
        value = node.get(axis)
        try:
            values.append(int(value))
        except ValueError:
            values.append(float(value))
    if not all(_finite(value) for value in values):
        raise ValueError("GLIF point coordinates must be finite.")
    return values


def _move_points(root, moves, label):
    contours = _positions(root)
    seen = set()
    changes = []
    for move in moves:
        if (not isinstance(move, dict) or set(move) != {"at", "from", "by"}
                or not all(_pair(points) for points in move.values())
                or not all(type(index) is int for index in move["at"])
                or not all(_finite(value) for key in ("from", "by") for value in move[key])):
            raise ValueError(f"{label}: each move needs at=[contour, point], from=[x, y] and by=[dx, dy].")
        contour, point = move["at"]
        if not (0 <= contour < len(contours) and 0 <= point < len(contours[contour])):
            raise ValueError(f"{label}: point {move['at']} does not exist in this GLIF.")
        if (contour, point) in seen:
            raise ValueError(f"{label}: point {move['at']} is listed twice.")
        seen.add((contour, point))
        node = contours[contour][point]
        before = _coordinates(node)
        if before != move["from"]:
            raise ValueError(f"{label}: point {move['at']} is at {before}, expected {move['from']}.")
        try:
            after = [original + delta for original, delta in zip(before, move["by"], strict=True)]
        except OverflowError as error:
            raise ValueError(f"{label}: point {move['at']} must end at finite coordinates.") from error
        if not all(_finite(value) for value in after):
            raise ValueError(f"{label}: point {move['at']} must end at finite coordinates.")
        for axis, original, value in zip(("x", "y"), before, after, strict=True):
            if value != original:
                node.set(axis, str(value))
        changes.append({"at": move["at"], "from": before, "to": after})
    return changes


def outline_variants(args):
    if bool(args.recipe) != bool(args.output):
        raise ValueError("Use --recipe and --output together to create variants.")
    data = SimpleNamespace(width=0)
    text = args.glif.read_text(encoding="utf-8")
    readGlyphFromString(text, data, RecordingPointPen())
    parser = ET.XMLParser(target=ET.TreeBuilder(insert_comments=True, insert_pis=True))
    try:
        root = ET.fromstring(text, parser=parser)
    except ET.ParseError as error:
        raise ValueError(f"{args.glif}: {error}") from error
    report = {
        "glyph": data.name, "width": data.width,
        "unicodes": [f"U+{value:04X}" for value in getattr(data, "unicodes", ())],
        "components": [dict(node.attrib) for node in root.findall("outline/component")],
        "contours": [
            {"index": contour, "points": [
                {"index": index, "position": _coordinates(node), "type": node.get("type", "offcurve"),
                 "smooth": node.get("smooth") == "yes"}
                for index, node in enumerate(points)
            ]}
            for contour, points in enumerate(_positions(root))
        ],
    }
    if args.recipe:
        variants = json.loads(args.recipe.read_text(encoding="utf-8"))
        if not isinstance(variants, list) or not variants:
            raise ValueError("The recipe must be a nonempty list of named variants.")
        labels = set()
        outputs = []
        for index, variant in enumerate(variants, 1):
            if (not isinstance(variant, dict) or set(variant) != {"name", "moves"}
                    or not isinstance(variant["name"], str) or not variant["name"].strip()
                    or not isinstance(variant["moves"], list) or not variant["moves"]):
                raise ValueError("Each variant needs a name and a nonempty list of point moves.")
            label = variant["name"].strip()
            if label in labels or label == "Исходный" or "=" in label:
                raise ValueError(f"{label!r}: use a distinct name that can be passed to glyph-trial.")
            labels.add(label)
            outline = deepcopy(root)
            changes = _move_points(outline, variant["moves"], label)
            path = args.output / f"variant-{index:02}.glif"
            if path.is_dir() or path.resolve() in {args.glif.resolve(), args.recipe.resolve()}:
                raise ValueError("Use variant output paths distinct from the original drawing and recipe.")
            outputs.append(({"name": label, "glif": str(path), "moves": changes}, path, outline))
        args.output.mkdir(parents=True, exist_ok=True)
        with TemporaryDirectory(dir=args.output) as work:
            for _, path, outline in outputs:
                ET.ElementTree(outline).write(Path(work) / path.name, encoding="utf-8", xml_declaration=True)
            for _, path, _ in outputs:
                (Path(work) / path.name).replace(path)
        report["variants"] = [entry for entry, _, _ in outputs]
    print(json.dumps(report, ensure_ascii=False, indent=2))
