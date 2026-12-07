"""Prepare and review a Latin-only trial with a held-out Cyrillic reference."""

import argparse
import json
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

import uharfbuzz as hb
from fontTools import subset
from fontTools.ttLib import TTFont
from PIL import ImageFont

from matrix import fixture, run_json, source_text
from run import run

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from font_extend.cli import RUSSIAN, codepoint, glyph_recording, rename


REFERENCE = "SourceSerif4-Regular.otf"
CONTROL = ("Typography is the craft of giving language a visible form.",
           "AVATAR, official office, Affluent fjords.", "Les façades éclairées d'un café.")
LATIN_RANGES = ((0x20, 0x7E), (0xA0, 0x24F), (0x300, 0x36F), (0x1E00, 0x1EFF),
                (0x2000, 0x206F), (0x20A0, 0x20CF), (0x2100, 0x214F))
HOLDOUT = (
    "У старой пристани пахло мокрой доской и горьким дымом. Чуть свет Егор поднялся на чердак, "
    "снял с крюка рюкзак и вынул из него свёрток с хлебом.",
    "За рекой ещё держался туман. Из кустов выскочил щенок, чихнул и бросился догонять Юлю. "
    "Пёс перепрыгнул через лужу и угодил прямо в мягкий снег.",
    "На рейсе «Север — Юг» объявили посадку. Вера спрятала ключи в большой ящик, "
    "а Фёдор спросил, успеют ли они до конца экскурсии.",
    "В афише обещали джаз и живой эфир. Режиссёр вытер пыль с объектива, щёлкнул выключателем "
    "и вместе с ведущим пошёл искать свободный стул.",
    "ПОДЪЁМ · ЖЁЛТЫЙ ФЛАГ · ВЬЮГА · ЩУКА · ЦЕХ · ЭФИР · ШИРОКИЙ БЕРЕГ · ЯКОРЬ",
)


def control_shape(face, text):
    buffer = hb.Buffer()
    buffer.add_str(text)
    buffer.guess_segment_properties()
    hb.shape(face, buffer)
    return [(glyph.codepoint, (glyph.cluster, pos.x_advance, pos.y_advance, pos.x_offset, pos.y_offset))
            for glyph, pos in zip(buffer.glyph_infos, buffer.glyph_positions)]


def verify_raster_differences(source, candidate, differences):
    import freetype

    from font_extend.glyphs.glyph_raster import glyph_bitmap_signature, open_face

    original_shape, candidate_shape = (hb.Font(hb.Face(path.read_bytes())) for path in (source, candidate))
    original_raster, candidate_raster = (open_face(path) for path in (source, candidate))
    with TTFont(source) as original, TTFont(candidate) as prepared:
        original_glyphs, prepared_glyphs = original.getGlyphSet(), prepared.getGlyphSet()
        if original_shape.face.upem != candidate_shape.face.upem:
            raise ValueError("The Latin reference changed its units per em.")
        for line, sizes in differences.items():
            before, after = control_shape(original_shape, line), control_shape(candidate_shape, line)
            if [pos for _, pos in before] != [pos for _, pos in after]:
                raise ValueError(f"Latin shaping changed after subsetting: {line!r}.")
            pairs = {(old_id, new_id) for (old_id, _), (new_id, _) in zip(before, after, strict=True)}
            for old_id, new_id in pairs:
                old_name, new_name = original.getGlyphName(old_id), prepared.getGlyphName(new_id)
                if glyph_recording(original_glyphs, old_name).value != glyph_recording(prepared_glyphs, new_name).value:
                    raise ValueError(f"Latin outline changed after subsetting: {old_name!r} in {line!r}.")
            for size in sizes:
                original_raster.set_pixel_sizes(0, size)
                candidate_raster.set_pixel_sizes(0, size)
                if any(glyph_bitmap_signature(original_raster, a, freetype.FT_LOAD_NO_AUTOHINT)
                       != glyph_bitmap_signature(candidate_raster, b, freetype.FT_LOAD_NO_AUTOHINT)
                       for a, b in pairs):
                    raise ValueError(f"Latin raster changed with auto-hinting disabled at {size}px in {line!r}.")


def write_latin_subset(source, output, family, excluded):
    options = subset.Options()
    options.layout_features = ["*"]
    options.layout_scripts = ["DFLT", "latn"]
    options.name_IDs = [0, 1, 2, 13, 14]
    options.glyph_names = True
    with TTFont(source, recalcTimestamp=False) as font:
        requested = {cp for cp in font.getBestCmap()
                     if any(first <= cp <= last for first, last in LATIN_RANGES)}
        requested.difference_update(excluded)
        job = subset.Subsetter(options=options)
        job.populate(unicodes=requested)
        job.subset(font)
        rename(font, family)
        if "CFF " in font:
            for top in font["CFF "].cff.topDictIndex:
                if "Notice" in top.rawDict:
                    del top.rawDict["Notice"]
        font.save(output)
    with TTFont(output) as font, TTFont(source) as original:
        mapping = font.getBestCmap()
        source_mapping = original.getBestCmap()
        withheld_glyphs = {source_mapping[ord(char)] for char in RUSSIAN if ord(char) in source_mapping}
        if set(mapping) != requested or withheld_glyphs.intersection(font.getGlyphOrder()):
            raise ValueError("The Latin reference must omit Cyrillic characters and their glyphs.")


def prepare_source(source, output, family, excluded=()):
    if source.resolve() == output.resolve():
        raise ValueError("Choose a Latin reference output distinct from the original font.")
    output.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix=".latin-reference-", dir=output.parent) as work:
        prepared = Path(work) / output.name
        write_latin_subset(source, prepared, family, excluded)
        differences = {}
        for line in CONTROL:
            sizes = [size for size in (14, 24, 48, 96)
                     if source_text(source, size, line) != source_text(prepared, size, line)]
            if sizes:
                differences[line] = sizes
        if differences:
            verify_raster_differences(source, prepared, differences)
        prepared.replace(output)
    if differences:
        for line, sizes in differences.items():
            pixels = ", ".join(map(str, sizes))
            print(f"Latin auto-hinted raster differs at {pixels} px in {line!r}. "
                  "Shaping, outlines and raster with auto-hinting disabled match.", file=sys.stderr)
    print(output)


def compare_advances(reference, candidate):
    with TTFont(reference) as original, TTFont(candidate) as trial:
        original_mapping = original.getBestCmap()
        trial_mapping = trial.getBestCmap()
        original_upm = original["head"].unitsPerEm
        trial_upm = trial["head"].unitsPerEm
        glyphs = []
        for letter in RUSSIAN:
            original_width = original["hmtx"][original_mapping[ord(letter)]][0] / original_upm
            trial_width = trial["hmtx"][trial_mapping[ord(letter)]][0] / trial_upm
            glyphs.append({"letter": letter, "difference_em": round(trial_width - original_width, 4)})
    original_face, trial_face = (
        ImageFont.truetype(path, 128, layout_engine=ImageFont.Layout.RAQM) for path in (reference, candidate)
    )
    lines = []
    for line in HOLDOUT:
        reference_width = original_face.getlength(line, language="ru")
        trial_width = trial_face.getlength(line, language="ru")
        lines.append({"text": line, "difference_pct": round(100 * (trial_width / reference_width - 1), 2)})
    return {
        "letter_advance_differences": sorted(glyphs, key=lambda row: -abs(row["difference_em"])),
        "line_advance_differences": lines,
    }


def review(base, candidate, output, glyphs, kerning, reference):
    output.mkdir(parents=True, exist_ok=True)
    options = ["--glyphs", glyphs]
    if kerning:
        options.extend(("--kerning", kerning))
    for line in CONTROL:
        options.extend(("--control-text", line))
    check = run_json("check", base, candidate, *options)
    if not check["pass"] or check["missing_ru"] or set(check["added_ru"]) != set(RUSSIAN):
        raise ValueError("The candidate must add a complete Russian alphabet and preserve its Latin input.")

    text = output / "holdout.txt"
    text.write_text("\n".join(HOLDOUT) + "\n", encoding="utf-8")
    report = {"check": check, **compare_advances(reference, candidate)}
    numbers = output / "comparison.json"
    numbers.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    run("preview", candidate, output / "comparison.html", "--before", reference, "--text-file", text,
        "--size", "16", "--size", "24", "--size", "44")
    run("proof", candidate, output / "spacing.html", "--before", reference, "--text-file", text,
        "--size", "16", "--size", "24", "--size", "44")
    print(numbers)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    create = commands.add_parser("prepare")
    create.add_argument("output", type=Path)
    create.add_argument("--source", type=Path, help="Static OpenType reference font.")
    create.add_argument("--family", default="Field Notes Serif")
    create.add_argument("--exclude-char", action="append", default=[], metavar="CHAR",
                        help="Omit a Latin character that uses a held-out Cyrillic glyph as a component.")
    compare = commands.add_parser("review")
    compare.add_argument("base", type=Path)
    compare.add_argument("candidate", type=Path)
    compare.add_argument("output", type=Path)
    compare.add_argument("--glyphs", type=Path, required=True)
    compare.add_argument("--kerning", type=Path)
    compare.add_argument("--reference", type=Path, help="Original font with held-out Cyrillic.")
    args = parser.parse_args()
    if args.command == "prepare":
        prepare_source(args.source or fixture(REFERENCE), args.output, args.family, map(codepoint, args.exclude_char))
    else:
        review(args.base, args.candidate, args.output, args.glyphs, args.kerning, args.reference or fixture(REFERENCE))


if __name__ == "__main__":
    main()
