"""Reproduce the two controlled spacing problems in Exo 2 Italic."""

import argparse
import shutil
from pathlib import Path

from blind_trial import prepare_source
from matrix import fixture, run_json
from russo_spacing import original_adjustments, write_glyphs, write_pairs


def prepare(output):
    output.mkdir(parents=True, exist_ok=True)
    original = output / "original.ttf"
    base = output / "base.ttf"
    run_json("freeze", fixture("Exo2-Italic.ttf"), original, "--axis", "wght=500")
    prepare_source(original, base, "Rounded Italic Study")
    glyphs = output / "glyphs"
    rules = output / "reference-pairs.json"
    write_glyphs(original, glyphs)
    pairs = original_adjustments(original)
    write_pairs(rules, pairs)
    reference = output / "reference.ttf"
    run_json("build", base, glyphs, reference, "--family", "Rounded Italic Study", "--kerning", rules)

    field_glyphs = output / "field" / "glyphs"
    shutil.copytree(glyphs, field_glyphs, dirs_exist_ok=True)
    shutil.copyfile(rules, field_glyphs.parent / "kerning.json")
    normal = run_json("inspect", reference, "--chars", "Н")["glyphs"][0]
    run_json("bearings", base, field_glyphs, "Н", "--right", str(int(normal["right"]) - 120))
    run_json("build", base, field_glyphs, field_glyphs.parent / "before.ttf",
             "--family", "Rounded Italic Study", "--kerning", field_glyphs.parent / "kerning.json")

    pair_glyphs = output / "pair" / "glyphs"
    shutil.copytree(glyphs, pair_glyphs, dirs_exist_ok=True)
    paired = pair_glyphs.parent / "kerning.json"
    pairs["ТА"] = pairs.get("ТА", 0) - 115
    write_pairs(paired, pairs)
    run_json("build", base, pair_glyphs, pair_glyphs.parent / "before.ttf",
             "--family", "Rounded Italic Study", "--kerning", paired)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    prepare(parser.parse_args().output)
