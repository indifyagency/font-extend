"""Reproduce the blind spacing control based on Russo One."""

import argparse
import json
import sys
from itertools import product
from pathlib import Path

import uharfbuzz as hb
from fontTools.pens.pointPen import SegmentToPointPen
from fontTools.ttLib import TTFont

from blind_trial import prepare_source
from matrix import fixture
from run import run

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from font_extend.cli import RUSSIAN, glyph_recording, save_glif
from font_extend.proof.spacing_proof import word_boundaries


WITHHELD = {"ТА", "АТ", "УА"}


def original_adjustments(source):
    face = hb.Face(source.read_bytes())
    font = hb.Font(face)
    font.scale = (face.upem, face.upem)
    pairs = {}
    for letters in product(RUSSIAN, repeat=2):
        pair = "".join(letters)
        boundaries, _, _ = word_boundaries(font, pair)
        if len(boundaries) != 1 or boundaries[0].shape:
            continue
        boundary = boundaries[0]
        (gid, x, _), = boundary.left
        (_, right, _), = boundary.right
        adjustment = right - x - font.get_glyph_h_advance(gid)
        if adjustment:
            pairs[pair] = adjustment
    return pairs


def write_pairs(path, pairs):
    path.write_text(json.dumps(list(pairs.items()), ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def write_glyphs(source, glyphs):
    with TTFont(source) as font:
        glyph_set = font.getGlyphSet()
        mapping = font.getBestCmap()
        for char in RUSSIAN:
            name = mapping[ord(char)]
            width = font["hmtx"][name][0]
            outline = glyph_recording(glyph_set, name)
            save_glif(glyphs, ord(char), width, lambda pen: outline.replay(SegmentToPointPen(pen)))


def prepare(output, additions=None):
    source = fixture("RussoOne-Regular.ttf")
    base = output / "base.ttf"
    glyphs = output / "glyphs"
    prepare_source(source, base, "Square Display Study")
    write_glyphs(source, glyphs)
    professional = original_adjustments(source)
    if not WITHHELD <= professional.keys():
        raise ValueError("The reference must contain all the held-out kerning pairs.")
    captured = {pair: value for pair, value in professional.items() if pair not in WITHHELD}
    for name, pairs in (("current", captured), ("reference", professional)):
        recipe = output / f"{name}-pairs.json"
        write_pairs(recipe, pairs)
        run("build", base, glyphs, output / f"{name}.ttf", "--family", "Square Display Study", "--kerning", recipe)
    if additions:
        patched = dict(captured)
        patched.update(json.loads(additions.read_text(encoding="utf-8")))
        recipe = output / "adjusted-pairs.json"
        write_pairs(recipe, patched)
        run("build", base, glyphs, output / "adjusted.ttf", "--family", "Square Display Study", "--kerning", recipe)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--additions", type=Path, help="List of pairs and adjustments chosen during the trial.")
    args = parser.parse_args()
    prepare(args.output, args.additions)
