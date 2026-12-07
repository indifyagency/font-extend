"""Reproduce font-format and agent-workflow checks against pinned upstream fonts."""

import argparse
import base64
import hashlib
import json
import shutil
import subprocess
import sys
import urllib.request
from copy import copy
from itertools import product
from pathlib import Path
from tempfile import TemporaryDirectory
from xml.etree import ElementTree

import uharfbuzz as hb
from fontTools import subset
from fontTools.feaLib.builder import addOpenTypeFeaturesFromString
from fontTools.misc.roundTools import otRound
from fontTools.otlLib.builder import buildLookup, buildSingleSubstSubtable
from fontTools.pens.recordingPen import RecordingPen, RecordingPointPen
from fontTools.pens.svgPathPen import SVGPathPen
from fontTools.pens.transformPen import TransformPen
from fontTools.svgLib.path import parse_path
from fontTools.ttLib import TTCollection, TTFont
from fontTools.ttLib.tables import otTables
from fontTools.unicodedata import script
from fontTools.varLib.featureVars import addFeatureVariations, buildFeatureTableSubstitutionRecord, sortFeatureList
from PIL import Image, ImageFont

from run import CLI, HERE, run, source_font


GOOGLE = "https://raw.githubusercontent.com/google/fonts/3be84ecb1cb6f259e6766badc72d86fcb28f5232/ofl"
FRAUNCES = "https://raw.githubusercontent.com/undercasetype/Fraunces/7ccdec31c6028118dce3e47fe864e3744460371d"
SOURCE_SERIF = "https://raw.githubusercontent.com/adobe-fonts/source-serif/80d3f8894c09c937bebfa9011247d2e1c79fd6f4"
NOTO = "https://raw.githubusercontent.com/notofonts/noto-cjk/f8d157532fbfaeda587e826d4cd5b21a49186f7c"
SOURCE_HAN = "https://raw.githubusercontent.com/adobe-fonts/source-han-sans/a4f7cf94edfb9d7ffbdfc4841de276358bd7e0f2"
BUNGEE = "https://raw.githubusercontent.com/djrrb/Bungee/6a84e31474807a67f1495fd1e86f4f099c9cba0f"
FIXTURES = {
    "BodoniModa-Italic.ttf": (
        f"{GOOGLE}/bodonimoda/BodoniModa-Italic%5Bopsz%2Cwght%5D.ttf",
        "dfff1619f8f6871c6372f8855b67211f9a73b4e93d45aca868cd8f46a48622de",
    ),
    "Fraunces.ttf": (
        f"{GOOGLE}/fraunces/Fraunces%5BSOFT%2CWONK%2Copsz%2Cwght%5D.ttf",
        "177ff6c0f14e5550a3c624247cd1189611d4eb65d000b14944c63d967958abbb",
    ),
    "Recursive.ttf": (
        f"{GOOGLE}/recursive/Recursive%5BCASL%2CCRSV%2CMONO%2Cslnt%2Cwght%5D.ttf",
        "653221ca467f4732fe6856ac493f6c409e9f56a7674abe36b2364acc89796f7c",
    ),
    "Fraunces72ptSoft-Regular.otf": (
        f"{FRAUNCES}/fonts/otf/Fraunces72ptSoft-Regular.otf",
        "27bd0b60552d6923087adbf8dddf7161fcd96aa88b57d937bf896dbf9118a82b",
    ),
    "Fraunces72ptSoft-Regular.woff2": (
        f"{FRAUNCES}/fonts/webfonts/Fraunces72ptSoft-Regular.woff2",
        "687180d468629ad210794ccdb3e9fecd5f6de55f20ef73bf34442ed1c77a6713",
    ),
    "GowunBatang-Regular.ttf": (
        f"{GOOGLE}/gowunbatang/GowunBatang-Regular.ttf",
        "466c593e7147412e748af4856d5ad14709b5a860bdf62b9c2546f2c5874e9849",
    ),
    "EBGaramond.ttf": (
        f"{GOOGLE}/ebgaramond/EBGaramond%5Bwght%5D.ttf",
        "ef9512f92f6d579e5dc75af59a5a4b1b8b47d2eda89e00b954d44520e5369027",
    ),
    "EBGaramond-Italic.ttf": (
        f"{GOOGLE}/ebgaramond/EBGaramond-Italic%5Bwght%5D.ttf",
        "bba2c4499c93c9612b90b9825d32b07da52fce2fe57562a1eb6b833553f93c4e",
    ),
    "Caveat.ttf": (
        f"{GOOGLE}/caveat/Caveat%5Bwght%5D.ttf",
        "0bdb6b660482d31531b3945849fba5916b3ef8695da7024a9e6b9ee3c4157988",
    ),
    "Vollkorn.ttf": (
        f"{GOOGLE}/vollkorn/Vollkorn%5Bwght%5D.ttf",
        "4ebef434f76f80286204840354a84db79a0dc3c87deeeb791e015b70b2ade49d",
    ),
    "Literata-Italic.ttf": (
        f"{GOOGLE}/literata/Literata-Italic%5Bopsz%2Cwght%5D.ttf",
        "d483dfaeba9cbf4ce71d32a52ee65df82f7e35b15fff8d1011cdb242d1fcd465",
    ),
    "GolosText.ttf": (
        f"{GOOGLE}/golostext/GolosText%5Bwght%5D.ttf",
        "7beaf350d662e9304e61f0781d90ff340ed013c04b2e56607a160db444be2a4c",
    ),
    "Unbounded.ttf": (
        f"{GOOGLE}/unbounded/Unbounded%5Bwght%5D.ttf",
        "323b511be380c8d474ef030686b71aedde501f8d9cd46da558b7c40454372c3f",
    ),
    "DMSerifText-Regular.ttf": (
        f"{GOOGLE}/dmseriftext/DMSerifText-Regular.ttf",
        "94b5fa7bac0f406cb3149512037f37ea21b55cecd732c3fd3a076260441399cd",
    ),
    "YoungSerif-Regular.ttf": (
        f"{GOOGLE}/youngserif/YoungSerif-Regular.ttf",
        "42bb2602364b28569fdce5eeb6ab3d81cf8090ba81b211f1229ed69f33155523",
    ),
    "Onest.ttf": (
        f"{GOOGLE}/onest/Onest%5Bwght%5D.ttf",
        "966c5c29b4755da84b6854d5c21dd4eaa2420225d0e9874de602de176d4a9f31",
    ),
    "Comfortaa.ttf": (
        f"{GOOGLE}/comfortaa/Comfortaa%5Bwght%5D.ttf",
        "0fc3f45dc48b614db9c39181502544b37217ecbf8bee2fb35886992bc96c5bd3",
    ),
    "Commissioner.ttf": (
        f"{GOOGLE}/commissioner/Commissioner%5BFLAR%2CVOLM%2Cslnt%2Cwght%5D.ttf",
        "866b403dd8ab4168858e1e8fca6485eea5c3ea7b99f7342039d083f28d561912",
    ),
    "Lora.ttf": (
        f"{GOOGLE}/lora/Lora%5Bwght%5D.ttf",
        "822a6621ccbe8d97d20ac88c1c41f5615c9c2c202eaa75f272cd452aac6475a7",
    ),
    "Oswald.ttf": (
        f"{GOOGLE}/oswald/Oswald%5Bwght%5D.ttf",
        "5b38c246e255a12f5712d640d56bcced0472466fc68983d2d0410ec0457c2817",
    ),
    "PoiretOne-Regular.ttf": (
        f"{GOOGLE}/poiretone/PoiretOne-Regular.ttf",
        "457f2d03263f58e5a6dbcc1b607b10dff6581e7cf9c4ebdf330ec3e6772a3558",
    ),
    "PTSerif-Italic.ttf": (
        f"{GOOGLE}/ptserif/PT_Serif-Web-Italic.ttf",
        "f57e95ff9dc85691a3b2e193f2028db36f6663939a46c0fc4f286d618b80b7ce",
    ),
    "Exo2-Italic.ttf": (
        f"{GOOGLE}/exo2/Exo2-Italic%5Bwght%5D.ttf",
        "bad568cea9ed23d6ae4aea41ad3f7747752952aabdd85d7f01474af392a21b32",
    ),
    "RussoOne-Regular.ttf": (
        f"{GOOGLE}/russoone/RussoOne-Regular.ttf",
        "bc0abcc660bd8b7ad3000ecb2898a27c58a29a50f7ec81652fa12e75148d09df",
    ),
    "SourceSerif4-Regular.otf": (
        f"{SOURCE_SERIF}/OTF/SourceSerif4-Regular.otf",
        "edf160d0d584deee8a3bb2c3371b2a7624ca63580fbe02c57c1f4c91e84d8787",
    ),
    "SourceSerif4Variable-Roman.otf": (
        f"{SOURCE_SERIF}/VAR/SourceSerif4Variable-Roman.otf",
        "867b73c6a954a4a64616906d179f94572a748790a1d022ebeeff07f56ea0221a",
    ),
    "Kalam-Regular.ttf": (
        f"{GOOGLE}/kalam/Kalam-Regular.ttf",
        "57cecb63d4608019371954274ae1d8c397764debd5b19d4a33c1efa4dc923c0b",
    ),
    "LilitaOne-Regular.ttf": (
        f"{GOOGLE}/lilitaone/LilitaOne-Regular.ttf",
        "f5b641c45c69d772ee4eda687bc9fda411d5cad6b0b45371491da4580cbc8d59",
    ),
    "LobsterTwo-Regular.ttf": (
        f"{GOOGLE}/lobstertwo/LobsterTwo-Regular.ttf",
        "be3d8ce18188bc559de37e4355f5f902b4960a7b65a99efb78c03bb65bb782e6",
    ),
    "Pacifico-Regular.ttf": (
        f"{GOOGLE}/pacifico/Pacifico-Regular.ttf",
        "5b6c0d5334a7bf77dea52b975c5a0c408878c0f7115ed5b6fb151f634b7bf701",
    ),
    "NotoNaskhArabic.ttf": (
        f"{GOOGLE}/notonaskharabic/NotoNaskhArabic%5Bwght%5D.ttf",
        "67b5a525a661b607971fbd3f96a81b89d3a768e74534fca84f18ac97e6fab72f",
    ),
    "Nabla.ttf": (
        f"{GOOGLE}/nabla/Nabla%5BEDPT%2CEHLT%5D.ttf",
        "e45cec60eb2099b4b4ffee8ebe005d1d3060771071ede1caeeeb12e37a2c00ae",
    ),
    "BungeeColor-Regular.ttf": (
        f"{GOOGLE}/bungeecolor/BungeeColor-Regular.ttf",
        "cf21a786e54f43694f4edbb51a38f81331a4c3414217c524c8cb2d091aa7fd63",
    ),
    "BungeeColor-SVG.ttf": (
        f"{BUNGEE}/fonts/Bungee_Color_Fonts/svg/BungeeColor-Regular_svg.ttf",
        "361ed53dc2d7ac336eb7ca60f3944dc4e218f1c857888f34eeca54a3210ab6c4",
    ),
    "BungeeSpice-Regular.ttf": (
        f"{GOOGLE}/bungeespice/BungeeSpice-Regular.ttf",
        "ccf8e3f7eb1ac87ed217097332856f9007484362a00ae3b42a03c6ef851158d0",
    ),
    "NotoSansCJK-Regular.ttc": (
        f"{NOTO}/Sans/OTC/NotoSansCJK-Regular.ttc",
        "b76b0433203017ca80401b2ee0dd69350349871c4b19d504c34dbdd80541690a",
    ),
    "SourceHanSansJP-Regular.otf": (
        f"{SOURCE_HAN}/SubsetOTF/JP/SourceHanSansJP-Regular.otf",
        "40d1b760d1135539f6b6e0ee2b9f415de6d97576f7676840b06306c7c190c074",
    ),
}
FRAUNCES_CHARS = "АБДЖМОПРЯабеёжилорфя"
COMPONENTS = ("АA", "ЕE", "КK", "ОO", "РP", "ТT")


def fixture(name):
    path = HERE / "input" / "matrix" / name
    url, expected = FIXTURES[name]
    if path.exists():
        data = path.read_bytes()
    else:
        with urllib.request.urlopen(url, timeout=60) as response:
            data = response.read()
    if hashlib.sha256(data).hexdigest() != expected:
        raise ValueError(f"{path}: fixture checksum mismatch.")
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    return path


def run_json(*args):
    result = run(*args, capture=True)
    if result.returncode:
        print(result.stdout)
        result.check_returncode()
    return json.loads(result.stdout)


def verify_cyrillic(base, after, output, chars, *options):
    result = run_json("check", base, after, "--chars", chars, *options)
    if not set(chars) <= set(result["added_ru"]):
        raise ValueError(f"Expected new coverage {chars!r}, got {result['added_ru']!r}.")
    output.write_text(json.dumps(result, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return result


def fraunces_ttf(output):
    base = output / "Fraunces-Regular.ttf"
    after = output / "Fraunces-Agent-Regular.ttf"
    before = output / "Fraunces-Agent-Unspaced.ttf"
    project = HERE / "fraunces"
    run("freeze", fixture("Fraunces.ttf"), base,
        "--axis", "opsz=36", "--axis", "wght=400", "--axis", "SOFT=25", "--axis", "WONK=0")
    run("build", base, project / "glyphs", before, "--family", "Fraunces Cyrillic Agent")
    run("build", base, project / "glyphs", after, "--family", "Fraunces Cyrillic Agent",
        "--kerning", project / "kerning.json")
    result = verify_cyrillic(base, after, output / "fraunces-ttf-check.json", FRAUNCES_CHARS,
                             "--kerning", project / "kerning.json")
    if result["kerning_pairs"] != 4 or result["possible_touches"] or "ё" not in result["canonical_equivalents"]:
        raise ValueError("The Fraunces trial did not meet its measured spacing and mark checks.")
    run("preview", after, output / "fraunces-agent.png", "--text-file", project / "specimen.txt",
        "--size", "56", "--size", "24")
    run("proof", after, output / "fraunces-agent.html", "--before", before,
        "--text-file", project / "specimen.txt")
    report = json.loads((output / "fraunces-agent.json").read_text(encoding="utf-8"))
    pairs = {entry["pair"]: entry for entry in report["pairs"]}
    if report["unmeasured_adjacencies"] or not all(
        pairs[pair]["after"]["sizes"]["24"]["minimum_px"] > pairs[pair]["before"]["sizes"]["24"]["minimum_px"]
        for pair in ("ЖА", "МА", "ДЯ")
    ):
        raise ValueError("The report did not reproduce the agent's interval corrections.")


def fraunces_otf(output):
    base = fixture("Fraunces72ptSoft-Regular.otf")
    after = output / "Fraunces-CFF-Trial.otf"
    with TemporaryDirectory() as work:
        patches = Path(work)
        for new, old in COMPONENTS:
            run("copy", base, patches, new, old)
        reference = run_json("inspect", base, "--chars", "C", "--contours")["glyphs"][0]
        if not reference["contours"] or "C" not in reference["path_y_up"]:
            raise ValueError("Expected at least one native cubic contour.")
        run("draw", patches, "С", "--width", str(reference["width"]), "--path", reference["path_y_up"])
        run("copy", base, patches, "Я", "R", "--mirror-x")
        run("bearings", base, patches, "Я", "--left", "95", "--right", "110")
        e, i = run_json("inspect", base, "--chars", "ei", "--contours")["glyphs"]
        dot = max(i["contours"], key=lambda contour: contour["bounds"][1])
        left, bottom, right, _ = dot["bounds"]
        scale = .8
        top = e["bounds"][3] + 150
        parts = [{"glyph": "е"}]
        for proportion in (.38, .62):
            x = e["width"] * proportion - (left + right) * scale / 2
            parts.append({"glyph": "i", "contours": [dot["index"]],
                          "transform": [scale, 0, 0, scale, x, top - bottom * scale]})
        recipe = patches / "parts.json"
        recipe.write_text(json.dumps(parts, ensure_ascii=False), encoding="utf-8")
        run("copy", base, patches, "е", "e")
        run("compose", base, patches, "ё", "--width", str(e["width"]), "--parts", recipe)
        run("build", base, patches, after, "--family", "Fraunces CFF Trial")
        verified = verify_cyrillic(base, after, output / "fraunces-otf-check.json", "АЕКОРСТЯеё")
        if "ё" not in verified["canonical_equivalents"]:
            raise ValueError("The composed CFF glyph failed the normalization check.")
        run("preview", after, output / "fraunces-cff.html", "--text", "ТЕАТР · ТОК · РОСТ · Я · её")
        bearings = run_json("bearings", base, patches, "Я")
        if bearings["before"]["left"] != 95 or bearings["before"]["right"] != 110:
            raise ValueError("CFF bearings did not round-trip.")


def source_text(font, size, text, direction="ltr", index=0):
    face = ImageFont.truetype(str(font), size, index=index, layout_engine=ImageFont.Layout.RAQM)
    mask, offset = face.getmask2(text, mode="L", direction=direction)
    return face.getlength(text, direction=direction), mask.size, offset, bytes(mask)


def fraunces_web(output):
    base = output / "Fraunces-From-Web.ttf"
    edited = output / "Fraunces-Web-Cyrillic.ttf"
    result = output / "Fraunces-Web-Cyrillic.woff2"
    run("repack", fixture("Fraunces72ptSoft-Regular.woff2"), base)
    with TemporaryDirectory() as work:
        patches = Path(work)
        for new, old in (*COMPONENTS, "СC"):
            run("copy", base, patches, new, old)
        run("build", base, patches, edited, "--family", "Fraunces Web Cyrillic Trial")
        verify_cyrillic(base, edited, output / "fraunces-web-check.json", "АЕКОРСТ")
        run("repack", edited, result)
        restored = patches / "roundtrip.ttf"
        run("repack", result, restored)
        run_json("check", edited, restored, "--chars", "АЕКОРСТ")


def work_directory_inputs(output):
    with TemporaryDirectory(prefix="font extend ") as work:
        root = Path(work)
        ttf = fixture("DMSerifText-Regular.ttf")
        otf = fixture("Fraunces72ptSoft-Regular.otf")
        native_job = root / "native job"
        prepared = run_json("prepare", ttf, native_job)
        if prepared["input_format"] != "native" or Path(prepared["base"]).read_bytes() != ttf.read_bytes():
            raise ValueError("A native input must stage a byte-identical working copy.")
        rejected = run("prepare", otf, native_job, capture=True)
        if rejected.returncode != 2 or (native_job / "base.ttf").read_bytes() != ttf.read_bytes():
            raise ValueError("Preparing a font must preserve any existing job.")

        web = root / "CFF web font.woff2"
        run("repack", otf, web)
        web_job = root / "Веб-шрифт"
        prepared = run_json("prepare", web, web_job)
        if prepared["input_format"] != "woff2" or Path(prepared["base"]).suffix != ".otf":
            raise ValueError("The web container must preserve its native outline format.")
        run_json("check", otf, prepared["base"], "--chars", "A")
        proof = run_json("proof", prepared["base"], web_job / "proof.html", "--text", "AVATAR", "--size", "24")
        if not proof["measured_pairs"] or not (web_job / "proof.html").is_file():
            raise ValueError("A font in a Unicode work directory must produce a spacing proof.")

        collection = root / "faces.ttc"
        with TTFont(ttf) as first, TTFont(otf) as second:
            fonts = TTCollection()
            fonts.fonts = [first, second]
            fonts.save(collection)
        faces = run_json("faces", collection)
        rejected = root / "unselected"
        if run("prepare", collection, rejected, capture=True).returncode != 2 or rejected.exists():
            raise ValueError("The intake must wait for an explicit collection face.")
        prepared = run_json("prepare", collection, root / "collection job", "--face", "1")
        if prepared["face"] != 1 or Path(prepared["base"]).suffix != faces[1]["native_extension"]:
            raise ValueError("The requested collection member must keep its native format.")
        run_json("check", otf, prepared["base"], "--chars", "A")


def gowun_batang(output):
    base = fixture("GowunBatang-Regular.ttf")
    after = output / "GowunBatang-Cyrillic-Trial.ttf"
    korean = "한글 글꼴 테스트"
    with TemporaryDirectory() as work:
        patches = Path(work)
        for new, old in (*COMPONENTS, "СC"):
            run("copy", base, patches, new, old)
        run("build", base, patches, after, "--family", "Gowun Batang Cyrillic Trial")
        verify_cyrillic(base, after, output / "gowun-ttf-check.json", "АЕКОРСТ", "--control-text", korean)
    if any(source_text(base, size, korean, "ttb") != source_text(after, size, korean, "ttb") for size in (18, 36)):
        raise ValueError("The Korean vertical specimen changed.")
    run("preview", after, output / "gowun-ttf.png", "--text", korean, "--text", "ТЕАТР · ТОК · РОСТ")


def first_kerning(output):
    kalam = fixture("Kalam-Regular.ttf")
    lilita = fixture("LilitaOne-Regular.ttf")
    with TemporaryDirectory() as work:
        root = Path(work)
        without_gpos = root / "no-gpos.ttf"
        with TTFont(lilita, recalcBBoxes=False, recalcTimestamp=False) as font:
            del font["GPOS"]
            font.save(without_gpos)
        rules = root / "kerning.json"
        rules.write_text('[["ТА", -75], ["АТ", -65]]', encoding="utf-8")
        for base, label, options in [
            (kalam, "kalam", ("--control-text", "देवनागरी परीक्षण")),
            (lilita, "lilita", ()),
            (without_gpos, "no-gpos", ()),
        ]:
            patches = root / label
            trial = output / f"{label}-kern-probe.ttf"
            run("copy", base, patches, "А", "A")
            run("copy", base, patches, "Т", "T")
            run("build", base, patches, trial, "--family", f"{label} Kerning Probe", "--kerning", rules)
            verified = verify_cyrillic(base, trial, output / f"{label}-kern-check.json", "АТ",
                                      "--kerning", rules, *options)
            if verified["kerning_pairs"] != 2:
                raise ValueError(f"{label}: expected two effective new kerning pairs.")


def source_serif_cff2(output):
    base = output / "SourceSerif-CFF2-Frozen.otf"
    trial = output / "SourceSerif-CFF2-Probe.otf"
    run("freeze", fixture("SourceSerif4Variable-Roman.otf"), base, "--axis", "wght=450", "--axis", "opsz=24")
    with TemporaryDirectory() as work:
        patches = Path(work)
        run("copy", base, patches, "U+E010", "H")
        run("copy", base, patches, "U+E011", "n")
        run("build", base, patches, trial, "--family", "Source Serif CFF2 Probe")
    report = run_json("check", base, trial, "--chars", "\uE010\uE011",
                      "--control-text", "Съешь ещё этих мягких французских булок.",
                      "--control-text", "Ελληνικά γράμματα")
    (output / "source-serif-cff2-check.json").write_text(
        json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8",
    )
    with TTFont(base) as old, TTFont(trial) as new:
        before = old["CFF2"].cff.topDictIndex[0].FDSelect.gidArray
        after = new["CFF2"].cff.topDictIndex[0].FDSelect.gidArray
        expected = [before[old.getGlyphID(old.getBestCmap()[ord(char)])] for char in "Hn"]
        if after != [*before, *expected]:
            raise ValueError("New CFF2 outlines did not inherit their sources' font dictionaries.")


def variable_copy(output, base, label, pairs, *controls):
    extension = base.suffix
    result = output / f"{label}-Variable-Trial{extension}"
    with TemporaryDirectory() as work:
        patches = Path(work)
        for target, reference in pairs:
            run("copy", base, patches, target, reference)
        run("build", base, patches, result, "--family", f"{label} Variable Trial")
    chars = "".join(target for target, _ in pairs)
    verified = run_json("check", base, result, "--chars", chars, *controls)
    if not verified["axis_samples"]:
        raise ValueError(f"{label}: no non-default axis locations were checked.")
    source = hb.Font(hb.Face(base.read_bytes()))
    built = hb.Font(hb.Face(result.read_bytes()))
    with TTFont(base) as font:
        axes = font["fvar"].axes
        values = [list(dict.fromkeys((axis.minValue, axis.defaultValue, axis.maxValue))) for axis in axes]
    samples = 0
    for location in product(*values):
        settings = {axis.axisTag: value for axis, value in zip(axes, location)}
        source.set_variations(settings)
        built.set_variations(settings)
        for target, reference in pairs:
            src_id = source.get_nominal_glyph(ord(reference))
            dest_id = built.get_nominal_glyph(ord(target))
            if not src_id or not dest_id or src_id == dest_id:
                raise ValueError(f"{label}: expected a separate glyph for {target}.")
            before, after = RecordingPen(), RecordingPen()
            source.draw_glyph_with_pen(src_id, before)
            built.draw_glyph_with_pen(dest_id, after)
            if before.value != after.value or source.get_glyph_h_advance(src_id) != built.get_glyph_h_advance(dest_id):
                raise ValueError(f"{label}: the donor and {target} differ at {settings}.")
            samples += 1
    verified["donor_samples"] = samples
    (output / f"{label.lower()}-variable-check.json").write_text(
        json.dumps(verified, ensure_ascii=False, indent=2) + "\n", encoding="utf-8",
    )
    return result


def variable_cases(output):
    allo = variable_copy(output, source_font(), "Allo", (*COMPONENTS, "СC", "ЁË"))
    variable_copy(output, fixture("Fraunces.ttf"), "Fraunces", ("АA", "ОO", "СC"))
    variable_copy(output, fixture("SourceSerif4Variable-Roman.otf"), "SourceSerif",
                  ("\uE012H", "\uE013n"), "--control-text", "Съешь ещё этих мягких французских булок.")
    run("preview", allo, output / "allo-variable-heavy.html", "--axis", "wght=850", "--axis", "ROND=90",
        "--text", "ТЕАТР · ТОК")
    run("proof", allo, output / "allo-variable-proof.html", "--axis", "wght=850", "--axis", "ROND=90",
        "--text", "ТЕАТР ТОК ТАЕТ")
    proof = json.loads((output / "allo-variable-proof.json").read_text(encoding="utf-8"))
    if proof["axis_locations"]["after"] != {"opsz": 14.0, "wght": 850.0, "ROND": 90.0} or not proof["pairs"]:
        raise ValueError("The variable proof did not report the requested location.")


def drawn_variable_ttf(output):
    base = source_font()
    trial = output / "Allo-Drawn-Variable-Probe.ttf"
    samples = (
        ("default", {}, 1430, 168, 158, 1470),
        ("light", {"wght": 100}, 1340, 54, 166, 1460),
        ("bold", {"wght": 900}, 1550, 380, 142, 1480),
        ("round", {"ROND": 100}, 1460, 173, 153, 1480),
        ("joint", {"wght": 900, "ROND": 100}, 1590, 386, 138, 1500),
        ("inside", {"wght": 650}, 1480, 245, 156, 1476),
    )
    with TemporaryDirectory() as work:
        root = Path(work)
        manifest = root / "masters.json"
        manifest.write_text(json.dumps([
            {"location": location, "glyphs": label} for label, location, *_ in samples if location
        ]), encoding="utf-8")
        for label, _, width, stem, left, height in samples:
            right = width - left
            path = f"M{left} 0V{height}H{right}V0H{right-stem}V{height-stem}H{left+stem}V0Z"
            run("draw", root / label, "П", "--width", str(width), "--path", path)
        report = run_json("build", base, root / "default", trial, "--family", "Allo Drawn Variable Probe",
                          "--masters", manifest)
        run_json("check", base, trial, "--chars", "П", "--glyphs", root / "default", "--masters", manifest)
        coverage = report["master_coverage"]["П"]
        if coverage["missing_endpoints"] != [{"ROND": 0.0}] or (
            {"wght": 100.0, "ROND": 100.0} not in coverage["missing_pair_corners"]
        ):
            raise ValueError("The variable coverage report did not disclose the omitted masters.")
        expected = trial.read_bytes()
        run("draw", root / "inside", "П", "--width", "900", "--path", "M90 0H810V1000H90Z")
        failure = subprocess.run(
            [sys.executable, CLI, "build", base, root / "default", trial, "--family", "Allo Drawn Variable Probe",
             "--masters", manifest], capture_output=True, text=True, encoding="utf-8",
        )
        if failure.returncode != 2 or "point counts" not in failure.stderr or trial.read_bytes() != expected:
            raise ValueError("An incompatible master must leave the previous output intact.")
    run_json("check", base, trial, "--chars", "П")
    font = hb.Font(hb.Face(trial.read_bytes()))
    glyph = font.get_nominal_glyph(ord("П"))
    for _, position, width, stem, left, height in samples:
        font.set_variations(position)
        pen = RecordingPen()
        font.draw_glyph_with_pen(glyph, pen)
        points = {point for _, values in pen.value for point in values}
        if (font.get_glyph_h_advance(glyph) != width or (left, height) not in points
                or (left+stem, height-stem) not in points):
            raise ValueError(f"The drawn master differs at {position}.")


def drawn_variable_cff2(output):
    base = fixture("SourceSerif4Variable-Roman.otf")
    trial = output / "SourceSerif-Drawn-Variable-Probe.otf"
    samples = (
        ("default", {}, 620, 170, 100, 650),
        ("light", {"wght": 200}, 570, 82, 110, 650),
        ("heavy", {"wght": 900}, 710, 240, 92, 655),
        ("display", {"opsz": 60}, 590, 150, 115, 685),
        ("joint", {"wght": 900, "opsz": 60}, 740, 252, 95, 680),
    )
    with TemporaryDirectory() as work:
        root = Path(work)
        manifest = root / "masters.json"
        manifest.write_text(json.dumps([
            {"location": position, "glyphs": label} for label, position, *_ in samples if position
        ]), encoding="utf-8")
        for label, _, width, stem, left, height in samples:
            right = width - left
            path = (f"M{left} 0V{height-50}C{left} {height-20} {left+20} {height} {left+50} {height}"
                    f"H{right}V0H{right-stem}V{height-stem}H{left+stem}V0Z")
            run("draw", root / label, "U+E012", "--width", str(width), "--path", path)
        run("build", base, root / "default", trial, "--masters", manifest,
            "--family", "Source Serif Drawn Probe")
        run_json("check", base, trial, "--chars", "\uE012", "--control-text", "Однажды ночью шёл дождь.",
                 "--glyphs", root / "default", "--masters", manifest)
    font = hb.Font(hb.Face(trial.read_bytes()))
    glyph = font.get_nominal_glyph(0xE012)
    for _, position, width, stem, left, height in samples:
        font.set_variations(position)
        pen = RecordingPen()
        font.draw_glyph_with_pen(glyph, pen)
        points = {point for _, values in pen.value for point in values}
        if (font.get_glyph_h_advance(glyph) != width or (left+50, height) not in points
                or (left+stem, height-stem) not in points):
            raise ValueError(f"The cubic master differs at {position}.")


def allo_variable_agent(output):
    base = source_font()
    project = HERE / "allo-variable"
    defaults = project / "masters" / "default"
    manifest = project / "masters.json"
    trial = output / "Allo-Variable-Agent.ttf"
    grid = output / "allo-variable-agent.png"
    result = run_json("build", base, defaults, trial, "--masters", manifest,
                      "--family", "Allo Variable Agent")
    if result["master_coverage"]["П"] != {
        "authored_locations": 9, "unmodeled_axes": ["opsz"],
        "authored_ranges": {"wght": [100, 900], "ROND": [0, 100], "opsz": [14, 14]},
        "missing_endpoints": [], "missing_pair_corners": [],
    }:
        raise ValueError("The Allo agent trial did not cover all corners of wght and ROND.")
    verified = run_json("check", base, trial, "--chars", "АОПРСТ")
    (output / "allo-variable-agent-check.json").write_text(
        json.dumps(verified, ensure_ascii=False, indent=2) + "\n", encoding="utf-8",
    )
    hb_font = hb.Font(hb.Face(trial.read_bytes()))
    gid = hb_font.get_nominal_glyph(ord("П"))
    masters = [{"location": {}, "glyphs": str(defaults)}, *json.loads(manifest.read_text(encoding="utf-8"))]
    with TTFont(trial) as font:
        for master in masters:
            position = master["location"]
            authored = ElementTree.parse(project / master["glyphs"] / "U+041F.glif")
            glyphs = font.getGlyphSet(location=position)
            pen = RecordingPointPen()
            glyphs[font.getGlyphName(gid)].drawPoints(pen)
            coordinates = [params[0] for operation, params, _ in pen.value if operation == "addPoint"]
            expected = [
                (otRound(float(point.get("x"))), otRound(float(point.get("y"))))
                for point in authored.findall(".//point")
            ]
            hb_font.set_variations(position)
            if coordinates != expected or hb_font.get_glyph_h_advance(gid) != int(authored.find("advance").get("width")):
                raise ValueError(f"The Allo agent master differs at {position}.")
    run("preview", trial, grid, "--axis", "opsz=14", "--axis-grid", "wght=100,250,400,650,900",
        "--axis-grid", "ROND=0,25,50,75,100", "--text", "ПАПА ПОРТ", "--text", "ПОСТ ТРОПА",
        "--size", "24", "--size", "42")
    with Image.open(grid) as image:
        width, height = image.width // 5, image.height // 5
        samples = {
            image.crop((x * width + 1, y * height + 32, (x + 1) * width - 1, (y + 1) * height - 1)).tobytes()
            for x, y in product(range(5), repeat=2)
        }
        if len(samples) != 25 or any(min(sample) >= 128 for sample in samples):
            raise ValueError("Some grid positions did not produce visible, distinct ink.")


def allo_variable_kerning(output):
    base = source_font()
    project = HERE / "allo-variable"
    trial = output / "Allo-Native-Kerning-Probe.ttf"
    instance = output / "Allo-Kerning-Frozen-Probe.ttf"
    with TemporaryDirectory() as work:
        pairs = Path(work) / "kern.json"
        pairs.write_text(json.dumps([
            ["АТ", {"default": -180, "masters": [
                {"location": {"wght": 100}, "adjustment": -102},
                {"location": {"wght": 650}, "adjustment": -205},
                {"location": {"wght": 900}, "adjustment": -232},
                {"location": {"ROND": 100}, "adjustment": -148},
                {"location": {"wght": 900, "ROND": 100}, "adjustment": -191},
            ]}],
            ["ПА", {"default": 0, "masters": [{"location": {"wght": 900}, "adjustment": -52}]}],
            ["ТО", -66],
        ], ensure_ascii=False), encoding="utf-8")
        run("build", base, project / "masters" / "default", trial, "--masters", project / "masters.json",
            "--kerning", pairs, "--family", "Allo Native Kerning Probe")
        verified = run_json("check", base, trial, "--chars", "АОПРСТ", "--kerning", pairs)
        if verified["kerning_pairs"] != 3 or verified["possible_touches"]:
            raise ValueError("Variable kerning was not checked or introduced a contact in the chosen samples.")
    run("freeze", trial, instance, "--axis", "wght=900", "--axis", "ROND=100")
    face = hb.Font(hb.Face(instance.read_bytes()))

    def advance(text, kern):
        buffer = hb.Buffer()
        buffer.add_str(text)
        buffer.guess_segment_properties()
        hb.shape(face, buffer, {"kern": kern})
        return sum(item.x_advance for item in buffer.glyph_positions)

    for pair, amount in (("АТ", -191), ("ПА", -52), ("ТО", -66)):
        if advance(pair, True) - advance(pair, False) != amount:
            raise ValueError(f"{pair}: the static instance lost the chosen variable kerning.")


def allo_extend_partial(output):
    base = output / "Allo-Native-Kerning-Probe.ttf"
    trial = output / "Allo-Variable-Second-Pass.ttf"
    with TemporaryDirectory() as work:
        patches = Path(work) / "patches"
        pairs = Path(work) / "kern.json"
        run("copy", base, patches, "Е", "E")
        pairs.write_text(json.dumps([
            ["ТЕ", {"default": -20, "masters": [{"location": {"wght": 900}, "adjustment": -40}]}],
            ["ЕП", -25],
        ], ensure_ascii=False), encoding="utf-8")
        run("build", base, patches, trial, "--kerning", pairs, "--family", "Allo Second Pass")
        verified = run_json("check", base, trial, "--chars", "АЕОПРСТ", "--kerning", pairs,
                            "--control-text", "СТАРТ РОСТ ТРОПА")
        if verified["kerning_pairs"] != 2 or verified["added_ru"] != "Е":
            raise ValueError("The second pass did not connect the new letter to the existing letters.")
        expected = trial.read_bytes()
        pairs.write_text('[["АТ", -500]]', encoding="utf-8")
        failure = subprocess.run(
            [sys.executable, CLI, "build", base, patches, trial, "--kerning", pairs, "--family", "Allo Second Pass"],
            capture_output=True, text=True, encoding="utf-8",
        )
        if failure.returncode != 2 or "must include a newly added letter" not in failure.stderr or trial.read_bytes() != expected:
            raise ValueError("A second pass must protect pairs from the source.")


def allo_variable_spacing_agent(output):
    base = source_font()
    project = HERE / "allo-variable"
    spacing = project / "spacing"
    before = output / "Allo-Variable-Agent.ttf"
    for label, expected_contacts in (("fixed", 16), ("fixed-conservative", 0), ("variable", 0)):
        pairs = spacing / f"{label}.json"
        trial = output / f"Allo-Spacing-{label}.ttf"
        report_path = output / f"allo-variable-spacing-{label}.html"
        run("build", base, project / "masters" / "default", trial, "--masters", project / "masters.json",
            "--kerning", pairs, "--family", f"Allo Spacing {label}")
        verified = run_json("check", base, trial, "--chars", "АОПРСТ", "--kerning", pairs)
        if verified["kerning_pairs"] != 6:
            raise ValueError(f"Expected six checked pairs in {label}.")
        run("proof", trial, report_path, "--before", before, "--axis", "opsz=14", "--axis-grid",
            "wght=100,250,400,650,900", "--axis-grid", "ROND=0,25,50,75,100",
            "--text-file", spacing / "words.txt", "--size", "14", "--size", "18", "--size", "24",
            "--size", "42", "--size", "96")
        report = json.loads(report_path.with_suffix(".json").read_text(encoding="utf-8"))
        selected = {pair for pair, _ in json.loads(pairs.read_text(encoding="utf-8"))}
        metrics = [
            item for panel in report["panels"] for row in panel["pairs"] if row["pair"] in selected
            for item in row["after"]["sizes"].values()
        ]
        if report["columns"] != 5 or report["rows"] != 5 or len(metrics) != 711 or (
            sum(item["minimum_px"] <= 0 for item in metrics) != expected_contacts
        ):
            raise ValueError(f"The Allo spacing comparison changed for {label}.")


def kalam_agent(output):
    base = fixture("Kalam-Regular.ttf")
    project = HERE / "kalam"
    first = output / "Kalam-Agent-Before.ttf"
    final = output / "Kalam-Agent-Final.ttf"
    with TemporaryDirectory() as work:
        patches = Path(work) / "before"
        shutil.copytree(project / "glyphs", patches)
        bearings = json.loads((project / "bearings-before.json").read_text(encoding="utf-8"))
        for char, (left, right) in bearings.items():
            run("bearings", base, patches, char, "--left", str(left), "--right", str(right))
        run("build", base, patches, first, "--family", "Kalam Cyrillic Agent")
    run("build", base, project / "glyphs", final, "--family", "Kalam Cyrillic Agent")
    text = project / "specimen.txt"
    control = text.read_text(encoding="utf-8").splitlines()[-1]
    verified = verify_cyrillic(base, final, output / "kalam-agent-check.json", "ДЖОПЯабеёжклнорсуфх",
                               "--control-text", control)
    if "ё" not in verified["canonical_equivalents"]:
        raise ValueError("The Kalam trial did not render decomposed ё correctly.")
    for label, font in (("before", first), ("final", final)):
        run("preview", font, output / f"kalam-agent-{label}.png", "--text-file", text, "--size", "24", "--size", "52")
    run("proof", final, output / "kalam-agent.html", "--before", first, "--text-file", text, "--limit", "54")
    report = json.loads((output / "kalam-agent.json").read_text(encoding="utf-8"))
    changes = {row["pair"]: row["after"]["contact_changes"] for row in report["pairs"]}
    if {pair for pair, item in changes.items() if item["resolved"]} != {"ка", "ко", "ра", "рё"}:
        raise ValueError("Expected the four contacts fixed by the agent.")
    if {pair for pair, item in changes.items() if item["unchanged"]} != {"नम", "मस", "और", "हन", "दन", "नय"}:
        raise ValueError("Expected the original joins, including those with combining marks, to remain unchanged.")
    if any(item["introduced"] or item["persistent"] for item in changes.values()):
        raise ValueError("The chosen Kalam text shows a new or changed contact.")
    devanagari = next(row for row in report["pairs"] if row["pair"] == "नम")
    if devanagari["after"]["raster_contacts"] != devanagari["before"]["raster_contacts"] or not (
        devanagari["after"]["raster_contacts"]["48"]["overlap_px"] > 0
    ):
        raise ValueError("The original Devanagari join should have identical raster evidence.")


def kalam_slant_review(output):
    base = fixture("Kalam-Regular.ttf")
    project = HERE / "kalam"
    study = project / "slant-pass"
    before, after = output / "kalam-slant-before.ttf", output / "kalam-slant-after.ttf"
    with TemporaryDirectory() as work:
        patches = Path(work) / "glyphs"
        shutil.copytree(project / "glyphs", patches)
        run_json("build", base, patches, before, "--family", "Kalam Slant Study")
        proof = output / "kalam-slant-trial.html"
        run_json("glyph-trial", base, patches, "к", proof, "--variant", f'После={study / "U+043A.glif"}',
                 "--text-file", study / "specimen.txt", "--size", "24", "--size", "48")
        report = json.loads(proof.with_suffix(".json").read_text(encoding="utf-8"))
        first, second = [row["outline"]["slant"] for row in report["variants"]]
        if first["status"] != "review" or second["status"] != "aligned" or abs(second["difference"]) > 2:
            raise ValueError("The independent Kalam edit must remove the stem angle mismatch.")

        shutil.copyfile(study / "U+043A.glif", patches / "U+043A.glif")
        run_json("build", base, patches, after, "--family", "Kalam Slant Study")
    checked = verify_cyrillic(base, after, output / "kalam-slant-check.json", "ДЖОПЯабеёжклнорсуфх",
                             "--control-text", "नमस्ते दुनिया। हिन्दी में क्ष त्र ज्ञ और श्र।")
    if checked["original_glyphs"] != 1027:
        raise ValueError("The angle fix must preserve all original glyphs.")
    proof = output / "kalam-slant-holdout.html"
    summary = run_json("proof", after, proof, "--before", before, "--pixel-phase", "--size", "16",
                       "--size", "24", "--size", "48", "--text-file", study / "holdout.txt")
    if any(summary["missing_letters"].values()) or any(
        row["compared"] != 53 or row["introduced"] or row["increased"]
        for row in summary["phase_changes_by_location"][0].values()
    ):
        raise ValueError("All unseen words should render with no new phase overlap.")


def lobster_agent(output):
    base = fixture("LobsterTwo-Regular.ttf")
    project = HERE / "lobster"
    first = output / "AmberScriptCyrillic-Before.ttf"
    final = output / "AmberScriptCyrillic-Regular.ttf"
    pairs = project / "kerning.json"
    run("build", base, project / "glyphs", first, "--family", "Amber Script Cyrillic Draft")
    run("build", base, project / "glyphs", final, "--family", "Amber Script Cyrillic", "--kerning", pairs)
    verified = run_json("check", base, final, "--kerning", pairs, "--control-text", "Coffee, office, half, think.",
                        "--control-text", "Beautiful lettering")
    if verified["missing_ru"] or verified["source_raster_differences"]:
        raise ValueError("The Lobster trial needs complete coverage and identical original Latin rendering.")
    (output / "lobster-coverage.json").write_text(
        json.dumps(verified, ensure_ascii=False, indent=2) + "\n", encoding="utf-8",
    )
    with TemporaryDirectory() as work, TTFont(final) as font:
        without_cache = Path(work) / "without-hdmx.ttf"
        groups = font["hdmx"].hdmx
        del font["hdmx"]
        font.save(without_cache)
        mapping = font.getBestCmap()
        for size, widths in groups.items():
            face = ImageFont.truetype(without_cache, size, layout_engine=ImageFont.Layout.BASIC)
            for char in verified["added_ru"]:
                if widths[mapping[ord(char)]] != face.getlength(char):
                    raise ValueError(f"{char}: cached and rasterized advances differ at {size}ppem.")
    run("preview", final, output / "lobster-agent.png", "--text-file", project / "display.txt", "--size", "52", "--size", "24")
    run("preview", final, output / "lobster-agent.html", "--text-file", project / "display.txt", "--size", "52", "--size", "24")
    run("proof", final, output / "lobster-spacing.html", "--before", first, "--text-file", project / "specimen.txt",
        "--size", "24", "--size", "64", "--limit", "45")
    report = json.loads((output / "lobster-spacing.json").read_text(encoding="utf-8"))
    pairs = {row["pair"]: row for row in report["pairs"]}
    change = {"word": "прошла", "size_px": 24, "pair_index": 4, "before": "edge_only", "after": "overlap",
              "common_shift_px": [0.432, 0.0]}
    if change not in pairs["ла"]["after"]["raster_changes"] or pairs["ПА"]["after"]["raster_contacts"]:
        raise ValueError("Raster evidence should explain the new overlap in прошла and the resolved ПА contact.")
    if any("common_shift_px" in change for change in pairs["ПА"]["after"]["raster_changes"]):
        raise ValueError("The direct ПА spacing correction must not be attributed to a shared pixel shift.")
    contact = pairs["ПА"]["before"]["raster_contacts"]["64"]
    if contact["word"] != "ЛИСТОПАД" or contact["overlap_px"] or contact["edge_px"] != 3:
        raise ValueError("The old ЛИСТОПАД raster should show three neighboring pixels and no overlap.")
    focused = output / "lobster-focused.html"
    run("proof", final, focused, "--before", first, "--text-file", project / "specimen.txt",
        "--pair", "лё", "--pair", "оз", "--size", "24", "--size", "64", "--limit", "1")
    focused_report = json.loads(focused.with_suffix(".json").read_text(encoding="utf-8"))
    if [row["pair"] for row in focused_report["pairs"]] != ["лё", "оз"] or focused_report["unmeasured_pairs"]:
        raise ValueError("Explicitly requested pairs should be available even when limit is lower.")
    if focused_report["pairs"][0]["after"]["relative_gap_px"] != pairs["лё"]["after"]["relative_gap_px"]:
        raise ValueError("The focused report should still derive relative gaps from the full sample.")
    join = focused_report["pairs"][1]["after"]["raster_contacts"]["64"]
    if join["word"] != "Гроза" or not join["overlap_px"]:
        raise ValueError("The chosen оз adjustment should keep the connecting stroke in Гроза.")


def noto_collection(output):
    source = fixture("NotoSansCJK-Regular.ttc")
    extracted = output / "NotoSansCJK-JP-extracted.otf"
    faces = run_json("faces", source)
    (output / "noto-cjk-faces.json").write_text(json.dumps(faces, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    selected = next(row["face"] for row in faces if row["family"] == "Noto Sans CJK JP")
    run("repack", source, extracted, "--face", str(selected))
    with TTFont(source, fontNumber=selected) as before, TTFont(extracted) as after:
        if before.getBestCmap() != after.getBestCmap() or any(
            before.getTableData(tag) != after.getTableData(tag) for tag in ("GSUB", "GPOS", "CFF ", "hmtx", "vmtx")
        ):
            raise ValueError("Extracting a face changed its Unicode or outline data.")
    for text in ("春の桜が咲きました。", "Grüße, AVATAR.", "Съешь ещё этих мягких булок."):
        if any(source_text(source, size, text, index=selected) != source_text(extracted, size, text)
               for size in (18, 52)):
            raise ValueError(f"Extracting Noto changed the raster: {text!r}.")
    with TemporaryDirectory() as work:
        patches = Path(work)
        run("copy", extracted, patches, "U+E012", "H")
        rejecting = patches / "limit.otf"
        result = subprocess.run(
            [sys.executable, CLI, "build", extracted, patches, rejecting, "--family", "Limit Probe"],
            capture_output=True, text=True, encoding="utf-8",
        )
        if result.returncode != 2 or "65535" not in result.stderr or rejecting.exists():
            raise ValueError("A full Noto font must reject adding glyphs before writing any output.")


def source_han_cid(output):
    base = fixture("SourceHanSansJP-Regular.otf")
    result = output / "SourceHan-CID-Probe.otf"
    with TemporaryDirectory() as work:
        patches = Path(work)
        run("copy", base, patches, "U+E012", "H")
        (patches / "U+E013.glif").write_text(
            '<glyph name="uniE013" format="2"><advance width="800"/><unicode hex="E013"/>'
            '<outline><component base="uniE012" xOffset="20"/></outline></glyph>\n', encoding="utf-8",
        )
        run("bearings", base, patches, "U+E012", "--left", "93", "--right", "87")
        run("build", base, patches, result, "--family", "CID Addition Probe")
    verified = run_json("check", base, result, "--chars", "\uE012\uE013",
                        "--control-text", "春の桜が咲きました。", "--control-text", "Съешь ещё этих мягких булок.")
    (output / "source-han-cid-check.json").write_text(
        json.dumps(verified, indent=2, ensure_ascii=False) + "\n", encoding="utf-8",
    )
    with TTFont(base) as old, TTFont(result) as new:
        before = old["CFF "].cff.topDictIndex[0].FDSelect.gidArray
        after = new["CFF "].cff.topDictIndex[0].FDSelect.gidArray
        expected = before[old.getGlyphID(old.getBestCmap()[ord("H")])]
        first = new.getBestCmap()[0xE012]
        if after != [*before, expected, expected] or new["hmtx"][first][1] != 93:
            raise ValueError("CID component references or metrics did not survive the build.")


def shaped_proof(output):
    pacifico_path = fixture("Pacifico-Regular.ttf")
    pacifico_report = output / "pacifico-native-proof.html"
    run("proof", pacifico_path, pacifico_report, "--text-file", HERE / "lobster" / "specimen.txt",
        "--text", "fifteen official coffee affliction Tennessee street", "--size", "24", "--size", "64")
    pacifico = json.loads(pacifico_report.with_suffix(".json").read_text(encoding="utf-8"))
    if pacifico["unmeasured_adjacencies"] != 4 or pacifico["within_clusters"] != 4:
        raise ValueError("Only the four boundaries inside Pacifico ligatures should be unmeasurable.")
    rows = {row["pair"]: row["after"] for row in pacifico["pairs"]}
    with TTFont(pacifico_path) as source:
        for pair, cluster, name in (("fe", "left", "f_f"), ("ee", "right", "e.fina")):
            examples = rows[pair]["shaped_examples"]
            if not any(item["word"] == "coffee" and item[f"{cluster}_glyph_ids"] == [source.getGlyphID(name)]
                       for item in examples):
                raise ValueError(f"{pair} should measure the actual {name} glyph in coffee.")

    naskh = output / "naskh-proof.html"
    run("proof", fixture("NotoNaskhArabic.ttf"), naskh,
        "--text", "سَلَام عليكم مرحبًا الكتاب العربية أهلًا وسهلًا",
        "--size", "24", "--size", "64", "--axis-grid", "wght=400,700")
    arabic = json.loads(naskh.with_suffix(".json").read_text(encoding="utf-8"))
    if [panel["axis_locations"]["after"]["wght"] for panel in arabic["panels"]] != [400, 700]:
        raise ValueError("The Arabic proof should measure both weights.")
    for panel in arabic["panels"]:
        if panel["unmeasured_adjacencies"] or panel["missing_letters"]["after"]:
            raise ValueError("All requested Arabic boundaries should be measurable.")
        row = next(item for item in panel["pairs"] if item["pair"] == "سل")
        shape = row["after"]["shaped_examples"][0]
        if (shape["direction"], shape["left_cluster"], shape["right_cluster"]) != ("rtl", "لَ", "سَ") or (
            len(shape["left_glyph_ids"]) < 2 or len(shape["right_glyph_ids"]) < 2
        ):
            raise ValueError("The Arabic proof should retain and position the marks in both clusters.")


def color_copies(output):
    cases = (
        ("Nabla.ttf", "Nabla Color Trial", "nabla", 1, ["--axis", "EDPT=175", "--axis", "EHLT=20"]),
        ("BungeeColor-Regular.ttf", "Bungee Color Trial", "bungee-color", 0, []),
    )
    for source_name, family, label, version, axis in cases:
        source = fixture(source_name)
        candidate = output / f"{label}-trial.ttf"
        with TemporaryDirectory() as work:
            root = Path(work)
            patches = root / "patches"
            for added, donor in (("А", "A"), ("Н", "H")):
                run("copy", source, patches, added, donor)
            result = run_json("build", source, patches, candidate, "--family", family)
            if result.get("color_copies") != {"А": "A", "Н": "H"}:
                raise ValueError("Both colored copies should be included in the build.")
            run_json("check", source, candidate, "--chars", "АН", "--glyphs", patches)
            run_json("check", source, candidate, "--chars", "АН")
            without_copies = root / "without-copies.ttf"
            with TTFont(source) as original, TTFont(candidate) as changed:
                if changed["COLR"].version != version:
                    raise ValueError("The build should retain the source COLR version.")
                changed["COLR"] = original["COLR"]
                changed.save(without_copies)
            result = run("check", source, without_copies, "--chars", "АН", "--glyphs", patches, capture=True)
            if result.returncode != 1 or "requested color glyph copies" not in result.stdout:
                raise ValueError("The color check should reject monochrome copies.")
        run("preview", candidate, output / f"{label}-color.html", "--text", "AH АН", "--size", "96",
            "--palette", "1", *axis)


def svg_color_copies(output):
    for source_name, label in (("BungeeColor-SVG.ttf", "bungee-svg"), ("Nabla.ttf", "nabla-svg")):
        source = fixture(source_name)
        candidate = output / f"{label}-trial.ttf"
        with TemporaryDirectory() as work:
            root = Path(work)
            patches = root / "patches"
            for added, donor in (("А", "A"), ("Н", "H")):
                run("copy", source, patches, added, donor)
            expected = {"А": "A", "Н": "H"}
            chars = "АН"
            if label == "bungee-svg":
                glif = (patches / "U+0410.glif").read_text(encoding="utf-8")
                chain = glif.replace('name="uni0410"', 'name="uni0414"').replace('hex="0410"', 'hex="0414"')
                (patches / "U+0414.glif").write_text(chain.replace('base="A"', 'base="uni0410"'), encoding="utf-8")
                expected["Д"] = "uni0410"
                chars += "Д"
            result = run_json("build", source, patches, candidate, "--family", f"{label} Copy Trial")
            if result.get("color_copies") != expected:
                raise ValueError("SVG artwork should follow direct and chained outline copies.")
            run_json("check", source, candidate, "--chars", chars, "--glyphs", patches)
            inspected = run_json("inspect", candidate, "--chars", chars, "--color")
            if not all(glyph["svg_color"] for glyph in inspected["glyphs"]):
                raise ValueError("The new SVG records should be exposed by inspect.")
            without_copies = root / "without-svg-copies.ttf"
            altered = root / "changed-source-artwork.ttf"
            with TTFont(source) as original, TTFont(candidate, recalcBBoxes=False) as changed:
                old_records = original["SVG "].docList
                source_count = len(old_records)
                expected_count = source_count + (1 if label == "nabla-svg" else 3)
                if inspected["color"]["svg_records"] != expected_count:
                    raise ValueError("Nabla copies that use one shared document should share a range.")
                changed["SVG "].docList = old_records[:]
                changed.save(without_copies)
                first = changed["SVG "].docList[0] = copy(old_records[0])
                first.data += "<!-- changed source document -->"
                changed.save(altered)
            failure = run("check", source, without_copies, "--chars", chars, "--glyphs", patches, capture=True)
            if failure.returncode != 1 or "SVG drawings do not match the requested glyph copies" not in failure.stdout:
                raise ValueError("Missing SVG artwork should fail even when COLR copies are still present.")
            failure = run("check", source, altered, "--chars", chars, capture=True)
            if failure.returncode != 1 or "Original OpenType SVG drawings changed" not in failure.stdout:
                raise ValueError("The original SVG artwork should be preserved without a copy recipe.")
            if label == "bungee-svg":
                packed = root / "svg.woff2"
                restored = root / "svg-restored.ttf"
                run("repack", candidate, packed)
                run("repack", packed, restored)
                run_json("check", source, restored, "--chars", chars, "--glyphs", patches)
        run("preview", candidate, output / f"{label}-copies.html", "--text", "AH АН", "--size", "96")


def svg_reference_exports(output):
    nabla = fixture("Nabla.ttf")
    gallery = output / "nabla-reference-svg"
    standalone = run_json("inspect", nabla, "--chars", "AH", "--svg-out", gallery, "--svg-palette", "3")
    if set(standalone["svg_exports"]) != {"A", "H"}:
        raise ValueError("Both requested SVG references should be reported.")
    image = gallery / "U+0048.svg"
    drawing = ElementTree.fromstring(image.read_text(encoding="utf-8"))
    ns = "{http://www.w3.org/2000/svg}"
    with TTFont(nabla) as font:
        palette = {str(color) for color in font["CPAL"].palettes[3]}
    stops = {stop.attrib.get("stop-color") for stop in drawing.findall(f".//{ns}stop")}
    if image.stat().st_size >= 10_000 or not stops or not stops <= palette:
        raise ValueError("The standalone reference should retain its gradients and selected palette without unrelated glyphs.")
    with TemporaryDirectory() as work:
        root = Path(work)
        glyphs = root / "glyphs"
        drawings = root / "drawings"
        run("copy", nabla, glyphs, "А", "A")
        run("copy", nabla, glyphs, "Н", "H")
        # The original copies and this rebuild allocate the same glyph IDs.
        run_json("inspect", output / "nabla-svg-trial.ttf", "--chars", "АН", "--svg-out", drawings,
                 "--svg-font-coordinates")
        rebuilt = root / "rebuilt.ttf"
        run("build", nabla, glyphs, rebuilt, "--family", "Isolated SVG Rebuild Trial", "--svg-glyphs", drawings)
        run_json("check", nabla, rebuilt, "--chars", "АН", "--glyphs", glyphs, "--svg-glyphs", drawings)
        nonsvg = root / "external-artwork.ttf"
        nested = root / "nested-artwork.ttf"
        bungee = fixture("BungeeColor-SVG.ttf")
        with TTFont(bungee, recalcBBoxes=False) as font:
            gid = font.getGlyphID(font.getBestCmap()[ord("H")])
            doc = next(entry for entry in font["SVG "].docList if entry.startGlyphID == gid)
            original = doc.data
            start = original.index(">")
            name = f' id="glyph{gid}"'
            doc.data = (original[:start].replace(name, "") + f'><g fill="#c90900"><g{name}>'
                        + original[start + 1:].replace("</svg>", "</g></g></svg>"))
            font.save(nested)
            doc.data = original.replace("</svg>", '<image href="https://example.invalid/art.png"/></svg>')
            font.save(nonsvg)
        nested_dir = root / "nested"
        run_json("inspect", nested, "--chars", "H", "--svg-out", nested_dir, "--svg-font-coordinates")
        selected = ElementTree.fromstring((nested_dir / "U+0048.svg").read_text(encoding="utf-8")).find(f"{ns}use")
        if selected.attrib.get("fill") != "#c90900":
            raise ValueError("A nested glyph should preserve the fill inherited inside the font.")
        refused = root / "refused"
        result = run("inspect", nonsvg, "--chars", "H", "--svg-out", refused, capture=True)
        if result.returncode != 2 or refused.exists():
            raise ValueError("SVG references with external resources must not be written to disk.")


def authored_svg(output):
    assets = HERE / "bungee-svg"
    svg_dir = assets / "svg"
    glyphs = assets / "glyphs"
    candidate = output / "bungee-svg-shcha.ttf"
    source = fixture("BungeeColor-SVG.ttf")
    drawings = ["--svg-glyphs", svg_dir]
    result = run_json("build", source, glyphs, candidate, "--family", "Signage SVG Cyrillic", *drawings)
    if result.get("authored_svg_glyphs") != "Щ":
        raise ValueError("The build should report the authored SVG drawing.")
    check = ["--chars", "Щ", "--glyphs", glyphs, *drawings]
    run_json("check", source, candidate, *check)
    with TemporaryDirectory() as work:
        root = Path(work)
        invalid = root / "svg"
        invalid.mkdir()
        drawing = invalid / "U+0429.svg"
        before = candidate.read_bytes()
        drawing.write_text('<svg xmlns="http://www.w3.org/2000/svg"><path>', encoding="utf-8")
        failure = run("build", source, glyphs, candidate, "--family", "Signage SVG Cyrillic",
                      "--svg-glyphs", invalid, capture=True)
        if failure.returncode != 2 or candidate.read_bytes() != before:
            raise ValueError("Invalid SVG must leave the previous build untouched.")
        data = (svg_dir / drawing.name).read_text(encoding="utf-8")
        drawing.write_text(data.replace("#c90900", "#441188"), encoding="utf-8")
        failure = run("check", source, candidate, *check[:-2], "--svg-glyphs", invalid, capture=True)
        if failure.returncode != 1 or "SVG drawings do not match" not in failure.stdout:
            raise ValueError("The checker should detect a changed authored SVG even with the same outline.")
        dual = output / "bungee-dual-shcha.ttf"
        colr_source = fixture("BungeeColor-Regular.ttf")
        recipe = root / "color.json"
        accent = ElementTree.fromstring(data)[1].get("d")
        path = SVGPathPen(None)
        parse_path(accent, TransformPen(path, (1, 0, 0, -1, 0, 0)))
        recipe.write_text(json.dumps({"Щ": [{"palette": 0}, {"palette": 1, "path": path.getCommands()}]},
                                     ensure_ascii=False), encoding="utf-8")
        run("build", colr_source, glyphs, dual, "--family", "Signage Dual Cyrillic",
            *drawings, "--color-layers", recipe)
        run_json("check", colr_source, dual, "--chars", "Щ")
        run_json("check", colr_source, dual, *check, "--color-layers", recipe)
        info = run_json("inspect", dual, "--chars", "Щ", "--color")["glyphs"][0]
        if not info["svg_color"] or len(info["solid_color_layers"]) != 2:
            raise ValueError("The same glyph should have the authored SVG and both COLR layers.")
        packed = root / "dual.woff2"
        restored = root / "dual.ttf"
        run("repack", dual, packed)
        run("repack", packed, restored)
        run_json("check", colr_source, restored, *check, "--color-layers", recipe)
    run("preview", candidate, output / "bungee-svg-shcha.html", "--text", "HЩM", "--text", "WЩQ", "--size", "72")
    comparison = output / "bungee-comparison.html"
    run("preview", candidate, comparison, "--before", source, "--text", "HЩM", "--text", "HMX", "--size", "24")
    document = comparison.read_text(encoding="utf-8")
    if ('>Нет букв · Щ</p><p class="after sample">HЩM</p>' not in document
            or document.count(">HMX</p>") != 2):
        raise ValueError("The comparison must show fallback-free rows with explicit missing coverage.")
    image = comparison.with_suffix(".png")
    run("preview", candidate, image, "--before", source, "--text", "HMX", "--size", "24")
    with Image.open(image) as preview:
        half = preview.width // 2
        left = preview.crop((1, 35, half-1, preview.height))
        right = preview.crop((half+1, 35, preview.width-1, preview.height))
        if left.tobytes() != right.tobytes() or left.getextrema() != (0, 255):
            raise ValueError("The unchanged Latin rows must share the same PNG baseline and ink pixels.")


def authored_color(output):
    assets = HERE / "bungee"
    recipe = assets / "color-layers.json"
    for source_name, label in (("BungeeColor-Regular.ttf", "bungee"), ("BungeeSpice-Regular.ttf", "spice")):
        source = fixture(source_name)
        candidate = output / f"{label}-zhe.ttf"
        with TemporaryDirectory() as work:
            root = Path(work)
            patches = root / "patches"
            shutil.copytree(assets / "glyphs", patches)
            run("copy", source, patches, "Н", "H")
            result = run_json("build", source, patches, candidate, "--family", f"Signage {label} Trial",
                              "--color-layers", recipe)
            if result.get("authored_color_layers") != {"Ж": 2} or result.get("color_copies") != {"Н": "H"}:
                raise ValueError("The authored and copied color glyphs should coexist.")
            run_json("check", source, candidate, "--chars", "ЖН", "--glyphs", patches, "--color-layers", recipe)
            run_json("check", source, candidate, "--chars", "ЖН")
            inspected = run_json("inspect", candidate, "--chars", "Ж", "--color")
            layers = inspected["glyphs"][0]["solid_color_layers"]
            if [layer["palette"] for layer in layers] != [0, 1] or not all(layer["path_y_up"] for layer in layers):
                raise ValueError("Both authored layers should be inspectable with their original order.")
            before = candidate.read_bytes()
            invalid = root / "invalid.json"
            invalid.write_text(json.dumps({"Ж": [{"palette": 99}]}), encoding="utf-8")
            failure = run("build", source, patches, candidate, "--family", f"Signage {label} Trial",
                          "--color-layers", invalid, capture=True)
            if failure.returncode != 2 or candidate.read_bytes() != before:
                raise ValueError("An invalid palette must leave the previous build untouched.")
            invalid.write_text(json.dumps({"Ж": [{"palette": 0}, {"palette": 1, "path": "M150 80H200V500H150Z"}]}),
                               encoding="utf-8")
            failure = run("check", source, candidate, "--chars", "ЖН", "--glyphs", patches,
                          "--color-layers", invalid, capture=True)
            if failure.returncode != 1 or "outline or placement differs" not in failure.stdout:
                raise ValueError("The checker should detect a changed private layer outline.")
            if label == "bungee":
                packed = root / "authored.woff2"
                restored = root / "restored.ttf"
                run("repack", candidate, packed)
                run("repack", packed, restored)
                run_json("check", source, restored, "--chars", "ЖН", "--glyphs", patches, "--color-layers", recipe)
    run("preview", output / "bungee-zhe.ttf", output / "bungee-drawn-palette-0.html",
        "--text", "XЖX • KЖK • HЖH", "--text", "MAЖOR • ЖAZZ", "--size", "48", "--size", "96", "--palette", "0")
    run("preview", output / "bungee-zhe.ttf", output / "bungee-drawn-palette-2.html",
        "--text", "XЖX • KЖK • HЖH", "--text", "MAЖOR • ЖAZZ", "--size", "48", "--size", "96", "--palette", "2")


def authored_variable_color(output):
    source = fixture("Nabla.ttf")
    assets = HERE / "nabla"
    patches = assets / "default"
    drawings = ["--masters", assets / "masters.json", "--color-layers", assets / "color.json"]
    candidate = output / "nabla-drawn-pe.ttf"
    result = run_json("build", source, patches, candidate, "--family", "Isometric Cyrillic Trial", *drawings)
    if result.get("authored_color_layers") != {"П": 6}:
        raise ValueError("The Nabla drawing should build all six paint layers.")
    run_json("check", source, candidate, "--chars", "П")
    check = ["check", source, candidate, "--chars", "П", "--glyphs", patches, *drawings]
    run_json(*check)
    glyphs = run_json("inspect", candidate, "--chars", "П", "--color")["glyphs"]
    layers = glyphs[0]["paint_layers"]
    if len(layers) != 6 or not all(layers[1].get(key) for key in ("stops", "geometry")):
        raise ValueError("The Nabla gradient coordinates and stops should be inspectable on the new letter.")
    with TemporaryDirectory() as work:
        altered = Path(work) / "without-layer-masters.ttf"
        with TTFont(candidate, recalcBBoxes=False) as changed:
            variations = changed["gvar"].variations
            layer = layers[1]["glyph"]
            if not variations[layer]:
                raise ValueError("The new side wall should vary with EDPT.")
            variations[layer] = []
            changed.save(altered)
        run_json("check", source, altered, "--chars", "П")
        failure = run("check", source, altered, *check[3:], capture=True)
        if failure.returncode != 1 or "gvar differs from the requested masters" not in failure.stdout:
            raise ValueError("The recipe check should detect a lost master on a private color layer.")
    for depth, highlight, palette in [(0, 0, 0), (100, 12, 0), (200, 24, 3)]:
        run("preview", candidate, output / f"nabla-drawn-pe-{depth}.html", "--text", "HПH • TПO", "--size", "96",
            "--axis", f"EDPT={depth}", "--axis", f"EHLT={highlight}", "--palette", str(palette))


def color_spacing(output):
    nabla = output / "nabla-drawn-pe.ttf"
    proof = output / "nabla-color-spacing.html"
    run("proof", nabla, proof, "--text", "ПП HH HXX", "--size", "38", "--axis", "EHLT=24",
        "--axis-grid", "EDPT=0,100,200", "--palette", "3")
    report = json.loads(proof.with_suffix(".json").read_text(encoding="utf-8"))
    if report["colr_palettes"] != {"after": 3}:
        raise ValueError("The raster measurements should identify the selected palette.")
    pairs = [next(row["after"] for row in panel["pairs"] if row["pair"] == "ПП") for panel in report["panels"]]
    if any(pair["raster_contacts"] for pair in pairs[:2]) or not pairs[2]["raster_contacts"]["38"]["overlap_px"]:
        raise ValueError("Nabla ПП should overlap at maximum depth and stay separate at lower depths.")
    with TemporaryDirectory() as work:
        root = Path(work)
        candidate = root / "translucent.ttf"
        with TTFont(output / "bungee-zhe.ttf", recalcBBoxes=False) as font:
            palette = font["CPAL"].palettes[2]
            palette[0] = palette[0]._replace(alpha=72)
            font.save(candidate)
        minimums = []
        for index in (0, 2):
            proof = root / f"bungee-palette-{index}.html"
            run("proof", candidate, proof, "--text", "ЖЖ", "--size", "48", "--palette", str(index))
            report = json.loads(proof.with_suffix(".json").read_text(encoding="utf-8"))
            minimums.append(report["pairs"][0]["after"]["sizes"]["48"]["minimum_px"])
        if minimums[1] <= minimums[0]:
            raise ValueError("A translucent outer layer should leave a wider gap at the 50% coverage threshold.")


def svg_spacing(output):
    bungee = fixture("BungeeColor-SVG.ttf")
    color = fixture("BungeeColor-Regular.ttf")
    with TemporaryDirectory() as work:
        root = Path(work)
        candidate = root / "wider-svg.ttf"
        with TTFont(bungee, recalcBBoxes=False) as font, TTFont(color) as palettes:
            name = font.getBestCmap()[ord("H")]
            gid = font.getGlyphID(name)
            doc = next(entry for entry in font["SVG "].docList if entry.startGlyphID == gid)
            rect = '<rect x="650" y="-380" width="210" height="80" fill="var(--color0, rgb(201,9,0))"/>'
            original = doc.data
            doc.data = original.replace("</svg>", rect + "</svg>")
            font["CPAL"] = palettes["CPAL"]
            entries = font["CPAL"].palettes[2]
            entries[0] = entries[0]._replace(alpha=0)
            font.save(candidate)
            filtered = root / "filtered-svg.ttf"
            filter_data = ('<defs><filter id="offset" filterUnits="userSpaceOnUse" x="0" y="-1000" '
                           'width="1000" height="1000"><feOffset dx="160"/></filter></defs>')
            filtered_rect = ('<g opacity=".8"><rect x="650" y="-380" width="50" height="80" fill="#c90900" '
                             'filter="url(#offset)"/></g>')
            doc.data = original.replace("</svg>", filter_data + filtered_rect + "</svg>")
            font.save(filtered)
            opaque, blank = root / "opaque.ttf", root / "blank.ttf"
            doc.data = original.replace("</svg>", rect.replace("var(--color0, rgb(201,9,0))", "#c90900") + "</svg>")
            font.save(opaque)
            for paint in ("#c90900", "#ff9580"):
                doc.data = doc.data.replace(f'fill="{paint}"', f'fill="var(--color0, {paint})"')
            font.save(blank)
        options = ("--before", bungee, "--text", "HH", "--size", "48")
        for label, flags in (("visible", ("--palette", "0")), ("transparent", ("--palette", "2")),
                             ("outline", ("--svg", "ignore"))):
            proof = output / f"bungee-svg-spacing-{label}.html"
            run("proof", candidate, proof, *options, *flags)
            report = json.loads(proof.with_suffix(".json").read_text(encoding="utf-8"))
            after = report["pairs"][0]["after"]
            overlap = after["raster_contacts"].get("48", {}).get("overlap_px", 0)
            if (label == "visible") != bool(overlap):
                raise ValueError("Only the visible SVG extension of H should introduce raster overlap.")
            if (label != "outline") != bool(report.get("svg_rasterized")):
                raise ValueError("SVG raster evidence should be reported only when that format was measured.")
        filter_proof = root / "filter.html"
        run("proof", filtered, filter_proof, *options)
        report = json.loads(filter_proof.with_suffix(".json").read_text(encoding="utf-8"))
        if not report["pairs"][0]["after"]["raster_contacts"].get("48", {}).get("overlap_px"):
            raise ValueError("The SVG proof should preserve coverage moved by a filter beyond the original artwork.")
        faded_proof = root / "faded.html"
        run("proof", blank, faded_proof, "--before", opaque, "--text", "HH", "--pair", "HH",
            "--size", "48", "--palette", "2")
        faded = json.loads(faded_proof.with_suffix(".json").read_text(encoding="utf-8"))
        changes = faded["pairs"][0]["after"]["raster_changes"]
        if changes[0]["before"] != "overlap" or changes[0]["after"] != "no_ink" or faded["unmeasured_pairs"]:
            raise ValueError("A completely transparent glyph should be reported as a change in coverage.")

    proof = output / "nabla-svg-preferred-spacing.html"
    run("proof", fixture("Nabla.ttf"), proof, "--text", "HH", "--size", "38", "--svg", "prefer",
        "--axis-grid", "EDPT=0,200", "--axis", "EHLT=24", "--palette", "3")
    report = json.loads(proof.with_suffix(".json").read_text(encoding="utf-8"))
    panels = report["panels"]
    if report["svg_palettes"] != {"after": 3} or panels[0]["pairs"] != panels[1]["pairs"]:
        raise ValueError("Nabla SVG with the selected palette should have the same HH raster at both depths.")


def nabla_spacing_comparison(output):
    source = fixture("Nabla.ttf")
    assets = HERE / "nabla"
    spacing = assets / "spacing"
    with TemporaryDirectory() as work:
        root = Path(work)
        patches = root / "patches"
        shutil.copytree(assets / "default", patches)
        shutil.copytree(spacing / "companions", patches, dirs_exist_ok=True)
        before, after = root / "before.ttf", root / "after.ttf"
        drawings = ["--family", "Isometric Cyrillic Spacing Trial", "--masters", assets / "masters.json",
                    "--color-layers", assets / "color.json"]
        run("build", source, patches, before, *drawings)
        run("build", source, patches, after, *drawings, "--kerning", spacing / "kerning.json")
        proof = output / "nabla-spacing-causes.html"
        options = ["--before", before, "--text", "ПРОКАТКА", "--axis", "EDPT=165", "--axis", "EHLT=4",
                   "--size", "18", "--size", "24", "--palette", "3"]
        run("proof", after, proof, *options)
        changed_mask = root / "changed-mask.ttf"
        with TTFont(after, recalcBBoxes=False) as font:
            colors = font["CPAL"].palettes[3]
            colors[1] = colors[1]._replace(alpha=0)
            font.save(changed_mask)
        changed_proof = root / "changed-mask.html"
        run("proof", changed_mask, changed_proof, *options, "--pair", "АТ")
        changed_report = json.loads(changed_proof.with_suffix(".json").read_text(encoding="utf-8"))
    report = json.loads(proof.with_suffix(".json").read_text(encoding="utf-8"))
    pairs = {row["pair"]: row["after"] for row in report["pairs"]}
    change = next(change for change in pairs["АТ"]["raster_changes"] if change["size_px"] == 24)
    if change["after"] != "overlap" or change.get("common_shift_px") != [0.912, 0.0]:
        raise ValueError("АТ in ПРОКАТКА should move together without an interval change.")
    change = next(change for change in pairs["ПР"]["raster_changes"] if change["size_px"] == 18)
    if change["after"] != "separate" or "common_shift_px" in change:
        raise ValueError("The ПР in ПРОКАТКА should record a real spacing change.")
    if report["raster_position_change_counts"].get("overlap") != report["raster_change_counts"]["overlap"]:
        raise ValueError("All newly overlapping masks in this sample should come from shared shifts.")
    if changed_report["raster_change_counts"] != {"overlap": 1} or changed_report["raster_position_change_counts"]:
        raise ValueError("A changed paint mask at the same shaped positions prevents an attribution to shift alone.")


def mixed_script_proof(output):
    bungee = output / "bungee-svg-mixed-proof.html"
    run("proof", output / "bungee-svg-shcha.ttf", bungee, "--text", "HЩM", "--size", "48",
        "--pair", "HЩ", "--pair", "ЩM", "--svg", "prefer")
    report = json.loads(bungee.with_suffix(".json").read_text(encoding="utf-8"))
    if report["unmeasured_adjacencies"] or report.get("svg_rasterized") != ["after"]:
        raise ValueError("Both mixed boundaries should measure the new OpenType SVG glyph.")
    if [row["pair"] for row in report["pairs"]] != ["HЩ", "ЩM"]:
        raise ValueError("Explicit pair selection should find both sides of the new Cyrillic glyph.")

    serif = output / "source-serif-mixed-proof.html"
    run("proof", fixture("SourceSerif4-Regular.otf"), serif, "--text", "A\u030bБΩ", "--size", "48")
    report = json.loads(serif.with_suffix(".json").read_text(encoding="utf-8"))
    shapes = {row["pair"]: row["after"]["shaped_examples"][0] for row in report["pairs"]}
    if report["unmeasured_adjacencies"] or set(shapes) != {"AБ", "БΩ"}:
        raise ValueError("The proof should measure both script boundaries in Source Serif.")
    if (shapes["AБ"]["left_cluster"], shapes["AБ"]["right_cluster"], shapes["БΩ"]["pair_index"]) != ("A\u030b", "Б", 2):
        raise ValueError("The double acute should stay on A without changing subsequent character offsets.")
    if len(shapes["AБ"]["left_glyph_ids"]) != 2:
        raise ValueError("The measurement should include both the Latin base and its combining mark.")

    naskh = output / "naskh-mixed-direction-proof.html"
    run("proof", fixture("NotoNaskhArabic.ttf"), naskh, "--text", "AشA AشA", "--size", "48")
    report = json.loads(naskh.with_suffix(".json").read_text(encoding="utf-8"))
    if report["unmeasured_adjacencies"] != 4 or report.get("mixed_direction_adjacencies") != 4:
        raise ValueError("The proof should identify all four skipped boundaries in mixed-direction words.")
    if report["pairs"] or report["missing_letters"]["after"]:
        raise ValueError("Mixed direction must not be reported as a coverage gap or measured in logical order.")


def all_pairs_proof(output):
    serif = output / "source-serif-all-pairs.html"
    run("proof", fixture("SourceSerif4-Regular.otf"), serif, "--all-pairs", "--size", "24", "--pair", "АА")
    report = json.loads(serif.with_suffix(".json").read_text(encoding="utf-8"))
    scan = report["pair_scan"]
    if scan["requested_pairs"] != 4356 or scan["fonts"]["after"]["sizes"]["24"]["measured_pairs"] != 4356:
        raise ValueError("Filtering the displayed pairs must not narrow the exhaustive scan.")
    if [row["pair"] for row in report["pairs"]] != ["АА"] or report["unmeasured_adjacencies"]:
        raise ValueError("The Russian scan should measure 4356 pairs and display only the chosen pair.")

    separated = output / "source-serif-separated-phase.html"
    run("proof", fixture("SourceSerif4-Regular.otf"), separated, "--all-pairs", "ˉˌ", "--size", "24", "--pixel-phase")
    report = json.loads(separated.with_suffix(".json").read_text(encoding="utf-8"))
    if report["pair_scan"]["fonts"]["after"]["measured_pairs"] != 2 or report["unmeasured_adjacencies"] != 2:
        raise ValueError("Phase-only evidence must not inflate counts of horizontally measurable gaps.")
    if report["pixel_phase"]["after"]["24"] != {"measured_pairs": 4, "overlap_pairs": []}:
        raise ValueError("Separated vertical extents should still prove an overlap-free phase sweep.")
    if report["pixel_phase_by_side"]["after"]["24"]:
        raise ValueError("Clear glyphs should not form a repeated-overlap group.")

    bungee = output / "bungee-all-pairs.html"
    run("proof", output / "bungee-svg-shcha.ttf", bungee, "--all-pairs", "HHЩ",
        "--before", fixture("BungeeColor-SVG.ttf"), "--size", "48", "--svg", "prefer",
        "--pair-context", "{pair}", "--pair-context", "Щ{pair}", "--pixel-phase")
    report = json.loads(bungee.with_suffix(".json").read_text(encoding="utf-8"))
    scan = report["pair_scan"]
    if scan["alphabet"] != "HЩ" or scan["requested_pairs"] != 4:
        raise ValueError("A custom alphabet should deduplicate letters and include repetitions and both orders.")
    if {label: row["measured_pairs"] for label, row in scan["fonts"].items()} != {"before": 1, "after": 4}:
        raise ValueError("The scan must account for missing glyphs separately in each font.")
    if report["missing_letters"] != {"before": "Щ", "after": ""} or report.get("svg_rasterized") != ["before", "after"]:
        raise ValueError("The exhaustive scan must preserve coverage and raster-format evidence.")
    if scan["contexts"]["Щ{pair}"]["before"]["measured_pairs"] or scan["contexts"]["{pair}"]["before"]["measured_pairs"] != 1:
        raise ValueError("A missing letter in an anchor should only exclude specimens that contain it.")
    if scan["contexts"]["Щ{pair}"]["before"]["pixel_phase"]["48"]["measured_pairs"] != 0:
        raise ValueError("A missing SVG anchor must not produce a zero-risk phase measurement.")
    if report["pixel_phase"]["after"]["48"]["measured_pairs"] != 4:
        raise ValueError("OpenType SVG masks must be used by the phase sweep.")

    contextual = output / "source-serif-context-pairs.html"
    run("proof", fixture("SourceSerif4-Regular.otf"), contextual, "--all-pairs", "af", "--size", "24",
        "--pair-context", "a{pair}", "--pair-context", "{pair}a", "--pair-context", "{pair}a", "--pair", "aa")
    report = json.loads(contextual.with_suffix(".json").read_text(encoding="utf-8"))
    scan = report["pair_scan"]
    if scan["requested_pairs"] != 4 or scan["requested_adjacencies"] != 8 or report["unique_words"] != 6:
        raise ValueError("The same word must support distinct target positions without duplicating whole contexts.")
    if report["unmeasured_adjacencies"] != 2 or report["within_clusters"] != 2:
        raise ValueError("Only the two targeted ff ligatures should lack a direct measurement.")
    if any(fonts["after"]["measured_pairs"] != 3 for fonts in scan["contexts"].values()):
        raise ValueError("The scan must preserve each context summary when a single pair is displayed.")
    if report["pairs"][0]["after"]["count"] != 2:
        raise ValueError("Both eligible positions of aa in aaa must be measured exactly once.")

    pacifico = output / "pacifico-context-pairs.html"
    run("proof", fixture("Pacifico-Regular.ttf"), pacifico, "--all-pairs", "f",
        "--pair-context", "co{pair}ee", "--size", "48")
    report = json.loads(pacifico.with_suffix(".json").read_text(encoding="utf-8"))
    if report["within_clusters"] != 1 or report["unmeasured_adjacencies"] != 1 or report["pairs"]:
        raise ValueError("The ff ligature must be skipped without substituting a neighboring boundary.")

    naskh = output / "naskh-context-pairs.html"
    run("proof", fixture("NotoNaskhArabic.ttf"), naskh, "--all-pairs", "لابم",
        "--pair-context", "م{pair}ل", "--pair-context", "{pair}", "--pair", "لا", "--pair", "مب", "--size", "36", "--pixel-phase")
    report = json.loads(naskh.with_suffix(".json").read_text(encoding="utf-8"))
    shaped = report["pairs"][0]["after"]["shaped_examples"]
    if [(example["word"], example["pair_index"], example["direction"]) for example in shaped] != [
        ("ملال", 1, "rtl"), ("لا", 0, "rtl"),
    ] or shaped[0]["right_glyph_ids"] == shaped[1]["right_glyph_ids"]:
        raise ValueError("The RTL scan must measure the requested indices with their contextual glyph forms.")
    change = report["pairs"][1]["after"]["context_overlap_changes"][0]
    if change["reason"] != "glyphs_changed" or change["reference_word"] != "مب" or change["word"] != "ممبل":
        raise ValueError("The RTL overlap change should identify a substitution in the selected pair.")
    if report["pairs"][1]["after"]["pixel_phase"]["36"]["max_overlap_px"] < change["reference_overlap_px"]:
        raise ValueError("The RTL phase sweep should include the overlap in the isolated form.")
    groups = report["pixel_phase_by_side"]["after"]["36"]
    forms = {tuple(row["glyph_ids"]) for row in groups if row["letter"] == "م" and row["side"] == "left"}
    if len(forms) < 2:
        raise ValueError("Different contextual forms of the same Arabic letter should remain separate.")
    for row in groups:
        index = 1 if row["side"] == "right" else 0
        if any(pair[index] != row["letter"] for pair in row["pairs"]):
            raise ValueError("Arabic logical pairs should be attributed to their visual sides.")

    garamond = output / "eb-garamond-context-causes.html"
    run("proof", fixture("EBGaramond.ttf"), garamond, "--all-pairs", "--pair-context", "н{pair}а",
        "--pair-context", "{pair}", "--axis", "wght=800", "--size", "16", "--pixel-phase")
    report = json.loads(garamond.with_suffix(".json").read_text(encoding="utf-8"))
    scan = report["pair_scan"]
    isolated = scan["contexts"]["{pair}"]["after"]["sizes"]["16"]
    surrounded = scan["contexts"]["н{pair}а"]["after"]["sizes"]["16"]
    expected = set(isolated["overlap_pairs"]) ^ set(surrounded["overlap_pairs"])
    changes = {row["pair"]: row["after"]["context_overlap_changes"][0]
               for row in report["pairs"] if row["after"].get("context_overlap_changes")}
    if not expected or set(changes) != expected or surrounded["overlap_changes"] != {"common_shift": len(expected)}:
        raise ValueError("The EB Garamond overlap differences should preserve relative positions.")
    if scan["reference_context"] != "{pair}" or any(
        change["reason"] != "common_shift" or not any(change["common_shift_px"]) for change in changes.values()
    ):
        raise ValueError("The isolated reference and measured translations should be visible in the report.")
    phase = scan["contexts"]["{pair}"]["after"]["pixel_phase"]["16"]
    if phase["measured_pairs"] != 4356 or not set(isolated["overlap_pairs"]) < set(phase["overlap_pairs"]):
        raise ValueError("The phase sweep should include the actual overlap and additional alignments.")
    if set(phase["overlap_pairs"]) != set(scan["contexts"]["н{pair}а"]["after"]["pixel_phase"]["16"]["overlap_pairs"]):
        raise ValueError("Equal translations should preserve the full set of possible overlaps.")
    groups = report["pixel_phase_by_side"]["after"]["16"]
    if not groups or groups[0]["tested_neighbors"] != 66 or groups[0]["affected_neighbors"] < 2:
        raise ValueError("The full alphabet sweep should expose repeat overlap groups and their denominators.")
    for row in groups:
        index = 0 if row["side"] == "right" else 1
        neighbors = {pair[1-index] for pair in row["pairs"]}
        if any(pair[index] != row["letter"] for pair in row["pairs"]) or neighbors != set(row["neighbors"]):
            raise ValueError("Repeated contexts should count distinct LTR neighbors on the correct side.")
        if len(neighbors) != row["affected_neighbors"] or not set(row["pairs"]) <= set(phase["overlap_pairs"]):
            raise ValueError("The repeat-overlap group should reconcile with individual measured pairs.")

    with TemporaryDirectory() as work:
        root = Path(work)
        path = root / "contextual-positioning.otf"
        with TTFont(fixture("SourceSerif4-Regular.otf"), recalcTimestamp=False) as font:
            mapping = font.getBestCmap()
            h, x = mapping[ord("H")], mapping[ord("X")]
            addOpenTypeFeaturesFromString(font, f"languagesystem latn dflt; feature kern {{ pos {x} {h}' -250 {h}; }} kern;")
            font.save(path)
        proof = root / "contextual-positioning.html"
        run("proof", path, proof, "--all-pairs", "H", "--pair-context", "א{pair}",
            "--pair-context", "Y{pair}", "--pair-context", "X{pair}", "--size", "36")
        report = json.loads(proof.with_suffix(".json").read_text(encoding="utf-8"))
        changes = report["pairs"][0]["after"]["context_overlap_changes"]
        if len(changes) != 1 or changes[0]["reference_word"] != "YHH" or changes[0]["word"] != "XHH":
            raise ValueError("An unavailable reference must fall back to the first drawable template.")
        if changes[0]["reason"] != "relative_positions" or "common_shift_px" in changes[0]:
            raise ValueError("Contextual GPOS must be distinguished from an equal translation.")


def bearing_trials(output):
    source = output / "Fraunces-Regular.ttf"
    glyphs = HERE / "fraunces" / "glyphs"
    char = "Я"
    before_files = {file: file.read_bytes() for file in glyphs.glob("*.glif")}
    proof = output / "fraunces-bearing-trial.html"
    run_json("bearing-trial", source, glyphs, char, proof, "--side", "left", "--delta", "20",
             "--delta", "-10", "--delta", "20", "--alphabet", "ЯАО", "--size-range", "23", "25", "--size", "48",
             "--pair-context", "{pair}", "--pair-context", "О{pair}А", "--text", "ЯАЯ ОЯО")
    report = json.loads(proof.with_suffix(".json").read_text(encoding="utf-8"))
    baseline, wider, narrower = report["variants"]
    for row, delta in zip((baseline, wider, narrower), (0, 20, -10)):
        if row["delta"] != delta or row["metrics"]["left"] != baseline["metrics"]["left"] + delta:
            raise ValueError("Each rebuilt variant must use its delta from the original field.")
        if row["metrics"]["right"] != baseline["metrics"]["right"] or row["metrics"]["width"] != baseline["metrics"]["width"] + delta:
            raise ValueError("The left field trial must preserve the right field and update the advance.")
        if row["samples"]["pairs"]["sizes"]["24"]["measured_pairs"] != 9:
            raise ValueError("Each variant must cover the same requested alphabet.")
        if list(row["samples"]["pairs"]["sizes"]) != ["23", "24", "25", "48"]:
            raise ValueError("Bearing trials must combine a range with explicit sizes.")
        if not row["samples"]["text"]["sizes"]["24"]["measured_pairs"] or len(row["samples"]["pairs"]["contexts"]) != 2:
            raise ValueError("The trial should measure natural text and generated contexts separately.")
    if any(row["samples"]["text"]["word_changes"]["phase"]["sizes"]["24"]["compared"] != 4
           for row in (wider, narrower)):
        raise ValueError("The CFF trial must retain the individual word boundaries.")
    for row in (wider, narrower):
        changes = row["samples"]["text"]["word_changes"]["gaps"]
        if changes["sizes"]["48"]["compared"] != 2 or {case["pair"] for case in changes["cases"]} != {"АЯ", "ОЯ"}:
            raise ValueError("A left-side trial must measure only the two incoming boundaries.")
    if {file: file.read_bytes() for file in before_files} != before_files:
        raise ValueError("A bearing trial must leave the editable input unchanged.")
    original = proof.read_bytes(), proof.with_suffix(".json").read_bytes()
    failure = run("bearing-trial", source, glyphs, char, proof, "--side", "right",
                  "--delta", "-70000", "--alphabet", "ЯАО", capture=True)
    if failure.returncode != 2 or (proof.read_bytes(), proof.with_suffix(".json").read_bytes()) != original:
        raise ValueError("An invalid variant must preserve an earlier report.")

    proof = output / "bungee-bearing-trial.html"
    assets = HERE / "bungee-svg"
    run_json("bearing-trial", fixture("BungeeColor-SVG.ttf"), assets / "glyphs", "Щ", proof,
             "--side", "right", "--delta", "20", "--alphabet", "HЩ", "--size", "48",
             "--svg-glyphs", assets / "svg", "--svg", "prefer", "--text", "HЩH")
    report = json.loads(proof.with_suffix(".json").read_text(encoding="utf-8"))
    if any(row["samples"]["pairs"]["sizes"]["48"]["measured_pairs"] != 4 for row in report["variants"]):
        raise ValueError("Static TrueType bearing trials should use the existing OpenType SVG rendering path.")
    if report["variants"][1]["samples"]["text"]["word_changes"]["summary"]["compared"] != 2:
        raise ValueError("The OpenType SVG trial must compare both rendered word boundaries.")
    gaps = report["variants"][1]["samples"]["text"]["word_changes"]["gaps"]
    if [(row["pair"], row["change_px"]) for row in gaps["cases"]] != [("ЩH", .96)]:
        raise ValueError("The phase-averaged gap must use the OpenType SVG masks and the changed side only.")


def reference_profiles(output):
    source = fixture("Oswald.ttf")
    picture = output / "oswald-reference-sections.png"
    thin = run_json("inspect", source, "--chars", "H", "--axis", "wght=200", "--section", "y=180")
    bold = run_json("inspect", source, "--chars", "H", "--axis", "wght=700", "--section", "y=180", "--png", picture)
    thin_widths, bold_widths = [row["glyphs"][0]["sections"][0]["widths"] for row in (thin, bold)]
    if len(thin_widths) != 2 or len(bold_widths) != 2 or not all(a < b for a, b in zip(thin_widths, bold_widths)):
        raise ValueError("The two stems should get wider as the Oswald weight increases.")
    with Image.open(picture) as preview:
        if (176, 117, 75) not in preview.get_flattened_data():
            raise ValueError("The reference card should show the requested section line.")
    hint = run_json("inspect", source, "--target", "Щ", "--axis", "wght=400")["hint"]
    if len(hint["groups"]) != 2 or "Ц" not in hint["references"] or "H" not in hint["references"]:
        raise ValueError("Hints should group and select both available Cyrillic and Latin references.")

    serif = run_json("inspect", fixture("SourceSerif4-Regular.otf"), "--chars", "O",
                     "--section", "y=350", "--section", "x=300")
    sections = serif["glyphs"][0]["sections"]
    if any(len(section["widths"]) != 2 or len(section["gaps"]) != 1 for section in sections):
        raise ValueError("A horizontal and vertical section of the CFF O should each have two ink spans.")

    with TemporaryDirectory() as work:
        root = Path(work)
        base = fixture("BungeeColor-SVG.ttf")
        drawn = root / "sections.ttf"
        run("draw", root, "Ж", "--width", "600", "--path", "M100 100H200V600H100Z M300 100H450V600H300Z")
        run("build", base, root, drawn, "--family", "Reference Geometry Trial")
        report = run_json("inspect", drawn, "--chars", "Ж", "--section", "y=300", "--section", "x=150",
                          "--section", "y=-50")
        horizontal, vertical, outside = report["glyphs"][0]["sections"]
        expected = ((horizontal["widths"], [100, 150]), (horizontal["gaps"], [100]),
                    (vertical["widths"], [500]), (vertical["ink"][0], [100, 600]))
        for observed, values in expected:
            if len(observed) != len(values) or any(abs(a-b) > report["upm"] / 2048 for a, b in zip(observed, values)):
                raise ValueError("The measured sections should reproduce the known design geometry within a sample pixel.")
        if outside["ink"]:
            raise ValueError("A section outside the outline must have no ink.")


def glyph_trials(output):
    with TemporaryDirectory() as work:
        root = Path(work)
        glyphs, alternatives = root / "glyphs", root / "alternatives"
        outside = "M0 0H500V650H0Z"
        run("draw", glyphs, "Ж", "--width", "600", "--path", outside)
        run("draw", alternatives, "Ж", "--width", "600", "--path", outside + " M150 150V500H350V150Z")
        original = (glyphs / "U+0416.glif").read_bytes()
        variant = alternatives / "U+0416.glif"
        source = fixture("Fraunces72ptSoft-Regular.otf")
        proof = output / "fraunces-glyph-trial.html"
        run_json("glyph-trial", source, glyphs, "Ж", proof, "--variant", f"Open={variant}",
                 "--section", "y=300", "--text", "Щ HЖH", "--size", "24")
        report_path = proof.with_suffix(".json")
        page = proof.read_text(encoding="utf-8")
        if page.count('<span class="missing" title="Нет в шрифте">Щ</span> HЖH') != 2 or "0 из 2" not in page:
            raise ValueError("Both comparisons must show the supported word and the size of the measured sample.")
        report = json.loads(report_path.read_text(encoding="utf-8"))
        first, second = [row["outline"] for row in report["variants"]]
        if [row["closed_counters"]["24"] for row in (first, second)] != [0, 1]:
            raise ValueError("Both drawing trials must measure their own rendered counter.")
        if first["width"] != second["width"] or len(second["sections"][0]["ink"]) != 2:
            raise ValueError("Opening the counter should preserve advance and split the ink at the section.")
        if (glyphs / "U+0416.glif").read_bytes() != original:
            raise ValueError("A drawing trial must leave the editable input unchanged.")
        original_reports = proof.read_bytes(), report_path.read_bytes()
        run("draw", alternatives, "Щ", "--width", "600", "--path", outside)
        failure = run("glyph-trial", source, glyphs, "Ж", proof, "--variant",
                      f"Wrong={alternatives / 'U+0429.glif'}", capture=True)
        if failure.returncode != 2 or (proof.read_bytes(), report_path.read_bytes()) != original_reports:
            raise ValueError("A variant for a different letter must preserve the earlier report.")

    assets = HERE / "nabla"
    proof = output / "nabla-glyph-trial.html"
    run_json("glyph-trial", fixture("Nabla.ttf"), assets / "default", "П", proof,
             "--variant", f"Shallow={assets / 'depth-0' / 'U+041F.glif'}", "--masters", assets / "masters.json",
             "--color-layers", assets / "color.json", "--axis", "EDPT=150", "--text", "HПH OПO",
             "--size-range", "36", "38", "--section", "y=350", "--svg", "ignore")
    report = json.loads(proof.with_suffix(".json").read_text(encoding="utf-8"))
    baseline, shallow = report["variants"]
    if any(row["location"]["EDPT"] != 150 or row["samples"]["sizes"]["38"]["measured_pairs"] != 4
           for row in (baseline, shallow)):
        raise ValueError("The chosen instance and words must agree across both color builds.")
    if any(list(row["outline"]["closed_counters"]) != ["36", "37", "38"] for row in (baseline, shallow)):
        raise ValueError("The color glyph trial must sample every size in the range.")
    if baseline["outline"]["sections"][0]["widths"][0] <= shallow["outline"]["sections"][0]["widths"][0]:
        raise ValueError("The deeper default master should retain a thicker stem after interpolation.")


def optical_glyph_trial(output):
    base = fixture("Fraunces.ttf")
    proof = output / "optical-glyph-fraunces.html"
    with TemporaryDirectory() as work:
        root = Path(work)
        default = root / "default"
        run_json("seed", base, default, "--chars", "АЕОРТ")
        for folder, width, stem in (("default", 1600, 270), ("display", 1580, 240),
                                    ("alternative", 1700, 330), ("light", 1500, 65)):
            right = width - 150
            path = f"M150 0V1350H{right}V0H{right-stem}V{1350-stem}H{150+stem}V0Z"
            run("draw", root / folder, "П", "--width", str(width), "--path", path)
        run("draw", default, "Л", "--width", "1440", "--path", "M100 0L450 1350H1220V0H920V1050H680L430 0Z")
        run("draw", root / "display", "Л", "--width", "1510",
            "--path", "M100 0L460 1350H1300V0H960V1050H710L450 0Z")
        masters = root / "masters.json"
        variant_masters = root / "variant.json"
        masters.write_text(json.dumps([{"location": {"opsz": 144}, "glyphs": "display"}]), encoding="utf-8")
        variant_masters.write_text(json.dumps([
            {"location": {"opsz": 144}, "glyphs": "alternative"},
            {"location": {"wght": 100}, "glyphs": "light"},
        ]), encoding="utf-8")
        options = ("--variant", f"Alternative={default / 'U+041F.glif'}", "--masters", masters,
                   "--variant-masters", f"Alternative={variant_masters}", "--text", "ПАРА ПАПА ПАРАПЕТ ПЛАТА",
                   "--section", "y=600")
        summary = run_json("glyph-trial", base, default, "П", proof, *options, "--optical-size",
                           "--size", "8", "--size", "9", "--size", "24", "--size", "144", "--size", "192")
        report = json.loads(proof.with_suffix(".json").read_text(encoding="utf-8"))
        groups = [([8, 9], 9), ([24], 24), ([144, 192], 144)]
        if not summary["optical_size"] or [(p["sizes_px"], p["location"]["opsz"]) for p in report["panels"]] != groups:
            raise ValueError("The optical trial must reuse the same outlines when multiple sizes clamp to the same axis.")
        expected_widths = ((1600, 1600), (1580, 1700))
        sizes_at_limits = (report["panels"][0], report["panels"][-1])
        for panel, widths in zip(sizes_at_limits, expected_widths, strict=True):
            if tuple(row["outline"]["width"] for row in panel["variants"]) != widths:
                raise ValueError("The alternative must use its own master while sharing an unchanged default.")
        explicit = root / "explicit.html"
        run_json("glyph-trial", base, default, "П", explicit, *options, "--size", "24", "--axis", "opsz=24")
        fixed = json.loads(explicit.with_suffix(".json").read_text(encoding="utf-8"))
        changed = report["panels"][1]
        if {key: value for key, value in changed.items() if key not in {"sizes_px", "location"}} != {
            key: value for key, value in fixed.items() if key not in {"glyph", "master_coverage"}
        }:
            raise ValueError("Outline sections, Latin references and raster checks must match explicit opsz.")
        markup = proof.read_text(encoding="utf-8")
        if 'font-size:192px;font-variation-settings:&quot;opsz&quot; 144,' not in markup:
            raise ValueError("The rendered 192 px samples must use the same clamped axis as the measurements.")
        for index in range(2):
            encoded = markup.split(f"@font-face{{font-family:variant{index};src:url(data:font/ttf;base64,", 1)[1]
            embedded = hb.Font(hb.Face(base64.b64decode(encoded.partition(")")[0])))
            embedded.set_variations({"opsz": 144})
            if embedded.get_glyph_h_advance(embedded.get_nominal_glyph(ord("Л"))) != 1510:
                raise ValueError("The alternative must retain the shared optical master of every other glyph.")
        if summary["master_coverage"]["Исходный"]["authored_ranges"]["wght"] != [900, 900]:
            raise ValueError("A glyph's authored range must include the default and its own masters.")
        light = root / "light.html"
        compared = run_json("glyph-trial", base, default, "П", light, *options, "--optical-size",
                            "--axis", "wght=100", "--size", "24")
        baseline, extended = compared["panels"][0]["variants"]
        if baseline.get("outside_authored_ranges") != {"wght": 100} or "outside_authored_ranges" in extended:
            raise ValueError("Only the drawing without a light master must warn on the requested light weight.")
        if "Исходный · wght 100" not in light.read_text(encoding="utf-8"):
            raise ValueError("The HTML trial must name the variant and actual coordinate outside the authored range.")
        before = proof.read_bytes(), proof.with_suffix(".json").read_bytes()
        rejected = subprocess.run([sys.executable, CLI, "glyph-trial", base, default, "П", proof,
                                   "--variant", f"Alternative={default / 'U+041F.glif'}", "--masters", masters,
                                   "--variant-masters", f"Alternative={masters}"],
                                  capture_output=True, text=True)
        if (rejected.returncode != 2 or "must contain only" not in rejected.stderr
                or (proof.read_bytes(), proof.with_suffix(".json").read_bytes()) != before):
            raise ValueError("Overriding an unrelated glyph must fail and preserve the previous report.")


def axis_review_probes(output):
    source = fixture("Fraunces.ttf")
    target = run_json("inspect", source, "--target", "П", "--axis-review")["axis_review"]
    if target["characters"] != "HIEF" or any(
        "outline" not in target["axes"]["SOFT"]["changed"][char] for char in target["characters"]
    ) or target["axes"]["WONK"]["no_change_observed"] != "HIEF":
        raise ValueError("The reported axis effects must follow the actual available donor letters.")
    review = run_json("inspect", source, "--chars", "HnЩ", "--axis-review")["axis_review"]
    wonk = review["axes"]["WONK"]["changed"]["n"]["substitution"]
    if (wonk["other_axes"]["opsz"] <= review["anchor"]["opsz"]
            or wonk["glyph_ids"][0] == wonk["glyph_ids"][1] or wonk["glyph_names"] != [["n.alt"], ["n"]]
            or review["missing_characters"] != "Щ"):
        raise ValueError("Axis-dependent substitutions must be sampled beyond the default optical size.")
    (output / "fraunces-axis-review.json").write_text(json.dumps(review, ensure_ascii=False, indent=2) + "\n",
                                                   encoding="utf-8")
    with TemporaryDirectory() as work:
        webfont = Path(work) / "Fraunces.woff2"
        unpacked = Path(work) / "Fraunces.ttf"
        run_json("repack", source, webfont)
        run_json("repack", webfont, unpacked)
        packaged = run_json("inspect", unpacked, "--chars", "HnЩ", "--axis-review")["axis_review"]
        if packaged != review:
            raise ValueError("Packaging must preserve axis review results.")
    cff2 = run_json("inspect", fixture("SourceSerif4Variable-Roman.otf"), "--chars", "H",
                    "--axis-review")["axis_review"]
    if "outline" not in cff2["axes"]["opsz"]["changed"]["H"]:
        raise ValueError("The axis review must compare actual CFF2 contours.")
    static = run_json("inspect", fixture("SourceSerif4-Regular.otf"), "--chars", "H",
                      "--axis-review")["axis_review"]
    if static["axes"] or static["characters"] != "H":
        raise ValueError("A static source must report the selected character and zero axes.")


def axis_alternate_signature(face, char, coords, script_tag=None, language=None):
    face.set_variations(coords)
    buffer = hb.Buffer()
    buffer.add_str(char)
    buffer.guess_segment_properties()
    if script_tag:
        buffer.script = script_tag
    if language:
        buffer.language = language
    hb.shape(face, buffer)
    names, outline = [], []
    for info, position in zip(buffer.glyph_infos, buffer.glyph_positions, strict=True):
        names.append(info.codepoint)
        pen = RecordingPen()
        face.draw_glyph_with_pen(info.codepoint, pen)
        outline.append((position.x_advance, position.y_advance, position.x_offset, position.y_offset, pen.value))
    return tuple(names), outline


def axis_alternate_probes(output):
    with TemporaryDirectory() as work:
        root = Path(work)
        source_cff = root / "cff2-conditions.otf"
        with TTFont(fixture("SourceSerif4Variable-Roman.otf")) as font:
            addFeatureVariations(font, [([{"opsz": (.4, 1)}], {"v": "w"})])
            font.save(source_cff)
        cases = (
            ("fraunces", fixture("Fraunces.ttf"), "n", "п",
             [dict(opsz=size, WONK=wonk, wght=weight, SOFT=soft)
              for size, wonk, weight, soft in product((9, 12, 16, 24, 72, 144), (0, .49, .5, 1),
                                                     (100, 400, 900), (0, 100))]),
            ("literata", fixture("Literata-Italic.ttf"), "v", "ѵ",
             [dict(opsz=size, wght=weight) for size, weight in product((7, 12, 13, 16, 18, 24, 48, 72),
                                                                      (200, 400, 800, 900))]),
            ("source-serif", source_cff, "v", "ԛ", [{"opsz": size} for size in (8, 24, 48, 60)]),
        )
        for label, source, donor, char, samples in cases:
            glyphs = root / label
            candidate = output / f"{label}-axis-alternate{source.suffix}"
            flag = ("--inherit-axis-alternates", char)
            run("copy", source, glyphs, char, donor)
            summary = run_json("build", source, glyphs, candidate, "--family", "Axis Alternate Trial", *flag)
            if summary["axis_alternates"] != {char: 1}:
                raise ValueError("The exact copy should add one hidden drawing.")
            check = ("check", source, candidate, "--chars", char, "--glyphs", glyphs, *flag)
            run_json(*check)
            original, built = [hb.Font(hb.Face(path.read_bytes())) for path in (source, candidate)]
            states = [set(), set()]
            for position in samples:
                native, original_ink = axis_alternate_signature(original, donor, position)
                inherited, added_ink = axis_alternate_signature(built, char, position)
                if original_ink != added_ink or axis_alternate_signature(built, donor, position) != (native, original_ink):
                    raise ValueError(f"{label}: the inherited outline or metrics diverged at {position}.")
                states[0].add(native)
                states[1].add(inherited)
            if [len(state) for state in states] != [2, 2] or states[0] & states[1]:
                raise ValueError("The original and extended characters must each switch between their own glyphs.")
            if label == "fraunces":
                broken = root / "missing-substitution.ttf"
                with TTFont(candidate) as font:
                    name = font.getBestCmap()[ord(char)]
                    for lookup in font["GSUB"].table.LookupList.Lookup:
                        for sub in lookup.SubTable:
                            getattr(getattr(sub, "ExtSubTable", sub), "mapping", {}).pop(name, None)
                    font.save(broken)
                failure = run("check", source, broken, "--chars", char, "--glyphs", glyphs, *flag, capture=True)
                if failure.returncode == 0 or "GSUB does not match" not in failure.stdout:
                    raise ValueError("The checker must detect a missing conditional substitution.")
                original_data = candidate.read_bytes()
                unsupported = root / "unsupported"
                run("copy", source, unsupported, "а", "a")
                failed = run("build", source, unsupported, candidate, "--family", "Axis Alternate Trial",
                             "--inherit-axis-alternates", "а", capture=True)
                if failed.returncode != 2 or candidate.read_bytes() != original_data:
                    raise ValueError("A donor without an alternate must preserve the previous build.")
                webfont, restored = root / "fraunces.woff2", root / "fraunces.ttf"
                run_json("repack", candidate, webfont)
                run_json("repack", webfont, restored)
                run_json("check", source, restored, "--chars", char, "--glyphs", glyphs, *flag)
                kern = root / "spacing.json"
                kern.write_text('[["пп", -35]]', encoding="utf-8")
                spaced = output / "fraunces-axis-alternate-kerning.ttf"
                run_json("build", source, glyphs, spaced, "--family", "Axis Alternate Kerning Trial",
                         "--kerning", kern, *flag)
                run_json("check", source, spaced, "--chars", char, "--glyphs", glyphs, "--kerning", kern, *flag)
                face = hb.Font(hb.Face(spaced.read_bytes()))
                for position in samples:
                    face.set_variations(position)
                    advances = []
                    for enabled in (False, True):
                        buffer = hb.Buffer()
                        buffer.add_str("пп")
                        buffer.guess_segment_properties()
                        hb.shape(face, buffer, {"kern": enabled})
                        advances.append(sum(p.x_advance for p in buffer.glyph_positions))
                    if advances[1] - advances[0] != -35:
                        raise ValueError(f"Kerning must survive the axis substitution at {position}.")
                trial = output / "fraunces-axis-alternate-trial.html"
                run_json("glyph-trial", source, glyphs, char, trial, "--variant", f"Copy={glyphs / 'U+043F.glif'}",
                         "--axis", "WONK=0", "--optical-size", "--size", "144", "--section", "y=400", *flag)
                drawings = json.loads(trial.with_suffix(".json").read_text(encoding="utf-8"))["panels"][0]["variants"]
                if any(not row["outline"]["glyph"].endswith(".rvrn1") for row in drawings):
                    raise ValueError("The drawing trial must measure the glyph selected by the substitution.")


def drawn_axis_alternate_probe(output):
    source = fixture("Fraunces.ttf")
    candidate = output / "fraunces-drawn-axis-alternate.ttf"
    with TemporaryDirectory() as work:
        root = Path(work)
        for folder, width, left, height in (("normal", 980, 100, 850), ("light", 920, 88, 850),
                                             ("alt", 1080, 130, 830), ("display", 1150, 150, 810)):
            right = width - left
            shape = f"M{left} 0V{height}H{right}V0H{right-140}V{height-90}H{left+140}V0Z"
            run("draw", root / folder, "п", "--width", str(width), "--path", shape)
        (root / "normal.json").write_text('[{"location":{"wght":400},"glyphs":"light"}]', encoding="utf-8")
        (root / "alt.json").write_text('[{"location":{"opsz":144},"glyphs":"display"}]', encoding="utf-8")
        recipe = root / "drawings.json"
        request = {"п": {"donor": "n", "alternates": {"n.alt": {"glyphs": "alt", "masters": "alt.json"}}}}
        recipe.write_text(json.dumps(request), encoding="utf-8")
        options = ("--masters", root / "normal.json", "--axis-drawings", recipe)
        summary = run_json("build", source, root / "normal", candidate, "--family", "Drawn Axis Trial", *options)
        run_json("check", source, candidate, "--chars", "п", "--glyphs", root / "normal", *options)
        face = hb.Font(hb.Face(candidate.read_bytes()))
        drawn = next(iter(summary["axis_master_coverage"]["п"].values()))
        for wonk, width in ((0, 1150), (1, 980)):
            position = {"opsz": 144, "WONK": wonk}
            identifiers, ink = axis_alternate_signature(face, "п", position)
            if ink[0][0] != width or (identifiers == (drawn["glyph_id"],)) != (wonk == 0):
                raise ValueError("The native condition must select the authored glyph and its distinct advance.")
            trial = output / f"fraunces-drawn-axis-{wonk}.html"
            report = run_json("glyph-trial", source, root / "normal", "п", trial,
                              "--variant", f"Same={root / 'normal' / 'U+043F.glif'}",
                              "--axis", f"WONK={wonk}", "--optical-size", "--size", "144", *options)
            measured = report["panels"][0]["variants"][0]
            if measured["width"] != width or measured.get("outside_authored_ranges") != (
                {"WONK": 0} if wonk == 0 else {"opsz": 144}
            ):
                raise ValueError("Drawing metrics and coverage must refer to the current authored state.")
        expected = candidate.read_bytes()
        request["п"]["alternates"]["unknown"] = request["п"]["alternates"].pop("n.alt")
        recipe.write_text(json.dumps(request), encoding="utf-8")
        failed = run("build", source, root / "normal", candidate, "--family", "Drawn Axis Trial",
                     *options, capture=True)
        if failed.returncode != 2 or candidate.read_bytes() != expected:
            raise ValueError("Unknown drawing states must leave the previous output intact.")


def axis_script_probe(output):
    with TemporaryDirectory() as work:
        root = Path(work)
        sparse, distinct = root / "fraunces-sparse.ttf", root / "literata-distinct.ttf"
        with TTFont(fixture("Fraunces.ttf")) as font:
            table = font["GSUB"].table
            features = table.FeatureList.FeatureRecord
            rvrn = next(index for index, record in enumerate(features) if record.FeatureTag == "rvrn")
            scripts = {record.ScriptTag: record.Script for record in table.ScriptList.ScriptRecord}
            scripts["DFLT"].DefaultLangSys.FeatureIndex.remove(rvrn)
            font.save(sparse)
        with TTFont(fixture("Literata-Italic.ttf")) as font:
            table = font["GSUB"].table
            features = table.FeatureList.FeatureRecord
            native = next(index for index, row in enumerate(features) if row.FeatureTag == "rvrn")
            cyrl = next(record.Script for record in table.ScriptList.ScriptRecord if record.ScriptTag == "cyrl")
            for tag in ("BGR ", "SRB "):
                language = otTables.LangSysRecord()
                language.LangSysTag = tag
                language.LangSys = copy(cyrl.DefaultLangSys)
                language.LangSys.FeatureIndex = [index for index in cyrl.DefaultLangSys.FeatureIndex
                                                if tag == "SRB " or index != native]
                cyrl.LangSysRecord.append(language)
            cyrl.DefaultLangSys.FeatureIndex.remove(native)
            dest = len(features)
            feature = otTables.FeatureRecord()
            feature.FeatureTag = "rvrn"
            feature.Feature = otTables.Feature()
            feature.Feature.FeatureParams = None
            feature.Feature.LookupListIndex = []
            features.append(feature)
            cyrl.DefaultLangSys.FeatureIndex.append(dest)
            lookups = table.LookupList.Lookup
            index = len(lookups)
            mapping = font.getBestCmap()
            lookups.append(buildLookup([buildSingleSubstSubtable({mapping[ord("а")]: mapping[ord("о")]})],
                                       table="GSUB"))
            first = table.FeatureVariations.FeatureVariationRecord[0]
            first.FeatureTableSubstitution.SubstitutionRecord.append(buildFeatureTableSubstitutionRecord(dest, [index]))
            sortFeatureList(table)
            font.save(distinct)

        cases = (
            (sparse, "n", "п", "fi ffi", "Cyrl",
             [dict(opsz=size, WONK=w) for size, w in product((9, 24, 72, 144), (0, 1))]),
            (distinct, "v", "ѵ", "скала страна", None,
             [dict(opsz=size, wght=w) for size, w in product((7, 12, 24, 72), (200, 400, 800, 900))]),
            (fixture("Recursive.ttf"), "n", "п", "unusual nonlinearity", None,
             [dict(CASL=casl, MONO=mono, slnt=slnt, wght=wght, CRSV=crsv)
              for casl, mono, slnt, wght, crsv in product((0, 1), (0, 1), (0, -7.5, -15), (300, 650, 1000), (0, .5, 1))]),
        )
        for source, donor, char, text, script_tag, locations in cases:
            patches = root / source.stem
            result = output / f"{source.stem.lower()}-axis-script.ttf"
            flag = ("--inherit-axis-alternates", char)
            run("copy", source, patches, char, donor)
            run_json("build", source, patches, result, "--family", "Axis Script Trial", *flag)
            run_json("check", source, result, "--chars", char, "--glyphs", patches, "--control-text", text, *flag)
            before, after = [hb.Font(hb.Face(path.read_bytes())) for path in (source, result)]
            states = set()
            controlled = set()
            for point in locations:
                original = axis_alternate_signature(before, donor, point)
                chosen, contours = axis_alternate_signature(after, char, point)
                old = axis_alternate_signature(before, text, point, script_tag)
                if (contours != original[1] or axis_alternate_signature(after, donor, point) != original
                        or axis_alternate_signature(after, text, point, script_tag) != old):
                    raise ValueError(f"{source.name}: a rule was lost or original shaping changed at {point}.")
                states.add(chosen)
                controlled.add(old[0])
                if source == distinct:
                    for language in ("bg", "sr"):
                        if (axis_alternate_signature(after, char, point, language=language)[1] != original[1]
                                or axis_alternate_signature(after, text, point, language=language)
                                != axis_alternate_signature(before, text, point, language=language)):
                            raise ValueError(f"{language}: the inherited or original regional rules changed.")
            if len(states) != 2 or (source == distinct and len(controlled) != 2):
                raise ValueError("Both original and added axis states must stay reachable.")
            if source == sparse:
                with TTFont(source) as old, TTFont(result) as new:
                    old_tags, new_tags = ([x.ScriptTag for x in font["GSUB"].table.ScriptList.ScriptRecord]
                                          for font in (old, new))
                    if old_tags != new_tags:
                        raise ValueError("A fallback script must keep its original registration for shaping and hinting.")


def outline_reviews(output):
    assets = HERE / "italic-study"
    original = fixture("PTSerif-Italic.ttf")
    with TemporaryDirectory() as work:
        root = Path(work)
        base = root / "latin.ttf"
        subprocess.run([sys.executable, HERE / "blind_trial.py", "prepare", base, "--source", original,
                        "--family", "Italic Heights Check"], check=True, stdout=subprocess.DEVNULL)
        missing = run_json("inspect", base, "--target", "к", "--shape-review")["shape_review"]
        if missing["unmeasured"] != "к" or missing["follow_up"]:
            raise ValueError("An absent letter must not be reported as a height mismatch.")

        patches = root / "glyphs"
        shutil.copytree(assets / "glyphs", patches)
        shutil.copyfile(assets / "blind-pass" / "U+043A.glif", patches / "U+043A.glif")
        draft = root / "draft.ttf"
        run_json("build", base, patches, draft, "--family", "Italic Heights Check")
        reviewed = run_json("inspect", draft, "--shape-review")["shape_review"]
        draft_v = next(row["checks"][0] for row in reviewed["glyphs"] if row["char"] == "в")
        if reviewed["follow_up"] != "к" or draft_v["matched"] != ["ascender"] or draft_v["status"] != "aligned":
            raise ValueError("Flag the rhythm of к for comparison while accepting the taller loop in в.")

        proof = output / "pt-serif-italic-height-trial.html"
        run_json("glyph-trial", base, patches, "к", proof, "--variant", f'Короткая={assets / "glyphs" / "U+043A.glif"}',
                 "--text", "Вера открыла коробку и поставила кружку на стол.", "--size", "24", "--size", "48")
        report = json.loads(proof.with_suffix(".json").read_text(encoding="utf-8"))
        first, second = [row["outline"]["shape_review"][0] for row in report["variants"]]
        if (first["status"], first["value"], first["matched"]) != ("alternate", 752, ["ascender"]):
            raise ValueError("The earlier Cyrillic form should be spotted as matching the tall Latin letters.")
        if (second["status"], second["value"], second["matched"]) != ("aligned", 513, ["body"]):
            raise ValueError("The revised Cyrillic form should match the ordinary lowercase height.")
        if "Другой вариант высоты" not in proof.read_text(encoding="utf-8"):
            raise ValueError("The rendered report must invite comparing the taller form in words.")

        letter, alternate = root / "controlled", root / "matching"
        run("copy", base, letter, "А", "A")
        run("copy", base, letter, "Н", "H", "--transform", "1", "0", "-0.2126", "1", "0", "0")
        run("copy", base, alternate, "Н", "H")
        proof = output / "pt-serif-italic-slant-trial.html"
        variant = alternate / "U+041D.glif"
        run_json("glyph-trial", base, letter, "Н", proof, "--variant", f"С наклоном={variant}",
                 "--text", "АНА · НАН · НА", "--size", "24", "--size", "48")
        report = json.loads(proof.with_suffix(".json").read_text(encoding="utf-8"))
        first, second = [row["outline"]["slant"] for row in report["variants"]]
        if first["status"] != "review" or abs(first["angle"]) > 1:
            raise ValueError("The de-skewed control must be flagged as upright in an italic font.")
        if second["status"] != "aligned" or abs(second["difference"]) > 1:
            raise ValueError("The original Latin stem angle must align when copied to Cyrillic.")
        if "Сверь наклон в словах." not in proof.read_text(encoding="utf-8"):
            raise ValueError("The comparison must show the stem angle mismatch in its HTML report.")

    source = run_json("inspect", original, "--chars", "акдёжф", "--shape-review")["shape_review"]
    if source["follow_up"] or source["unmeasured"] != "ф":
        raise ValueError("The Cyrillic shapes of the original italic must match their respective guides.")
    source_d = next(row["checks"][0] for row in source["glyphs"] if row["char"] == "д")
    if source_d["matched"] != ["ascender"] or source_d["status"] != "aligned":
        raise ValueError("An ascender in italic д must be accepted as a regular alternate structure.")

    italic = fixture("EBGaramond-Italic.ttf")
    first = run_json("inspect", italic, "--axis", "wght=400", "--shape-review")["shape_review"]
    bold = run_json("inspect", italic, "--axis", "wght=800", "--shape-review")["shape_review"]
    if first["zones"]["body"] == bold["zones"]["body"] or any("к" in row["follow_up"] for row in (first, bold)):
        raise ValueError("The variable study must measure its real Latin shapes at both selected weights.")
    if first["follow_up"] != "р":
        raise ValueError("The unusual r-shaped Cyrillic р should be flagged for visual judgment.")

    handwritten = fixture("Caveat.ttf")
    regular, heavy = [
        run_json("inspect", handwritten, "--axis", setting, "--shape-review")
        for setting in ("wght=400", "wght=700")
    ]
    first, second = [row["shape_review"]["slant"]["references"] for row in (regular, heavy)]
    if regular["italic_angle"] != 0 or first == second or not all(14 < row["uppercase"]["angle"] < 21
                                                                  for row in (first, second)):
        raise ValueError("Measure the handwritten outlines at both weights even with zero metadata slant.")


def outline_thickness_reviews(output):
    with TemporaryDirectory() as work:
        root = Path(work)
        base = root / "latin.otf"
        subprocess.run([sys.executable, HERE / "blind_trial.py", "prepare", base, "--family", "Stem Thickness Check"],
                       check=True, stdout=subprocess.DEVNULL)
        widths = (195, 45, 95)
        patches = root / "original"
        run("copy", base, patches, "А", "A")
        for index, width in enumerate(widths):
            target = patches if index == 0 else root / str(index)
            right = 55 + width
            path = f"M55 0H{right}V305H510V0H605V670H510V360H{right}V670H55Z"
            run("draw", target, "Н", "--width", "660", "--path", path)
        proof = output / "source-serif-thickness-trial.html"
        run_json("glyph-trial", base, patches, "Н", proof, "--variant", f'Тоньше={root / "1" / "U+041D.glif"}',
                 "--variant", f'По образцу={root / "2" / "U+041D.glif"}', "--text", "АНА · НАН · НА",
                 "--size", "24", "--size", "48")
        report = json.loads(proof.with_suffix(".json").read_text(encoding="utf-8"))
        outlines = [row["outline"] for row in report["variants"]]
        checks = [row["thickness"] for row in outlines]
        if [row["status"] for row in checks] != ["review", "review", "aligned"]:
            raise ValueError("Mark both strokes different from the donor and accept its matching width.")
        if any(row["reference"] != "H" or abs(row["thickness"] - expected) > 3
               for row, expected in zip(checks, widths, strict=True)):
            raise ValueError("The sampled thickness must reproduce the known cross sections using the Latin H.")
        if any(row["slant"]["status"] != "aligned" or row["bounds"] != outlines[0]["bounds"] for row in outlines):
            raise ValueError("The test must change only the stroke thickness, keeping slant and bounds aligned.")
        if "Толще ориентира" not in proof.read_text(encoding="utf-8"):
            raise ValueError("The HTML comparison must show the direction of the thickness mismatch.")
        draft = root / "draft.otf"
        run_json("build", base, patches, draft, "--family", "Stem Thickness Check")
        summary = run_json("inspect", draft, "--shape-review", "--chars", "Н")["shape_review"]
        if summary["follow_up"] != "Н" or summary["thickness"]["glyphs"] != checks[:1]:
            raise ValueError("The same evidence must be available to the first-pass outline inspection.")

    vollkorn = fixture("Vollkorn.ttf")
    regular, heavy = [
        run_json("inspect", vollkorn, "--axis", setting, "--chars", "НП", "--shape-review")["shape_review"]["thickness"]
        for setting in ("wght=400", "wght=900")
    ]
    if heavy["references"]["H"]["thickness"] <= 1.8 * regular["references"]["H"]["thickness"]:
        raise ValueError("Measure the real weight of the Latin reference at each axis location.")
    if any([row["reference"] for row in result["glyphs"]] != ["H", "uppercase"] or
           any(row["status"] != "aligned" for row in result["glyphs"]) for result in (regular, heavy)):
        raise ValueError("Both existing Cyrillic letters must align at each of the selected weights.")


def dm_serif_stem_agent(output):
    base = fixture("DMSerifText-Regular.ttf")
    study = HERE / "dm-serif-study"
    before, after = output / "dm-serif-agent-before.ttf", output / "dm-serif-agent-after.ttf"
    with TemporaryDirectory() as work:
        patches = Path(work) / "glyphs"
        shutil.copytree(study / "glyphs", patches)
        for glyph in (study / "first-pass").glob("*.glif"):
            shutil.copyfile(glyph, patches / glyph.name)
        run_json("build", base, patches, before, "--family", "Cyrillic Text Experiment")
    run_json("build", base, study / "glyphs", after, "--family", "Cyrillic Text Experiment")
    checked = verify_cyrillic(base, after, output / "dm-serif-agent-check.json", "АЕМОПРТШЩ")
    if checked["original_glyphs"] != 355 or checked["source_raster_differences"]:
        raise ValueError("The autonomous drawing must preserve the Latin font and its sampled raster.")
    for path in (before, after):
        reviewed = run_json("inspect", path, "--shape-review", "--chars", "ПШЩ")["shape_review"]["thickness"]
        if [row["char"] for row in reviewed["glyphs"]] != ["П", "Ш", "Щ"] or any(
            row["status"] != "aligned" for row in reviewed["glyphs"]
        ):
            raise ValueError("Both drafts should retain the accepted left stem widths.")
    run_json("proof", after, output / "dm-serif-agent-specimen.html", "--before", before, "--pixel-phase",
             "--size", "24", "--size", "72", "--text-file", study / "specimen.txt")
    result = run_json("proof", after, output / "dm-serif-agent-holdout.html", "--before", before, "--pixel-phase",
                      "--size", "16", "--size", "24", "--size", "48", "--size", "72",
                      "--text-file", study / "holdout.txt")
    if any(result["missing_letters"].values()) or any(
        row["compared"] != 50 or row["introduced"] or row["increased"]
        for row in result["phase_changes_by_location"][0].values()
    ):
        raise ValueError("The unseen Cyrillic words must render with no new phase overlap.")


def specimen_selection(output):
    source = fixture("PoiretOne-Regular.ttf")
    text = output / "selected-test-words.txt"
    report = run_json("specimen", fixture("Fraunces72ptSoft-Regular.otf"), "--focus", "AHN", "--alphabet", "AHNЩ",
                      "--limit", "2", "--text", "AHA HAH AЩA AЩAH ЩAЩ", "--write-text", text)
    if report["words"] != ["AHA", "HAH"] or report["selected_pairs"] != ["AH", "HA"] or report["without_words"] != "N":
        raise ValueError("The chosen words must expose both directions of the readable pair.")
    if report["next_letters"] != [{"letter": "Щ", "unlocks_words": 3, "examples": ["AЩA", "AЩAH", "ЩAЩ"]}]:
        raise ValueError("Repeated occurrences of one missing letter should only need one new glyph.")
    if text.read_text(encoding="utf-8").splitlines() != report["words"]:
        raise ValueError("The preview input must contain the selected words in rank order.")
    report = run_json("specimen", source, "--focus", "ЁёЩщЪъ", "--limit", "12")
    if report["missing"] or len(report["words"]) != 12 or not all(
        letter in "".join(report["words"]) for letter in "ЁёЩщЪъ"
    ):
        raise ValueError("The Russian specimen must cover each available focused letter in both cases.")


def existing_component_name(output):
    options = subset.Options()
    options.glyph_names = True
    with TemporaryDirectory() as work:
        root = Path(work)
        base, extended = root / "latin-with-kra.ttf", root / "extended.ttf"
        with TTFont(fixture("PoiretOne-Regular.ttf"), recalcTimestamp=False) as font:
            job = subset.Subsetter(options=options)
            job.populate(unicodes=[number for number in font.getBestCmap() if script(chr(number)) != "Cyrl"])
            job.subset(font)
            font.save(base)
        with TTFont(base) as font:
            kra = font.getBestCmap()[ord("ĸ")]
            if ord("к") in font.getBestCmap() or "uni043A" not in font["glyf"][kra].getComponentNames(font["glyf"]):
                raise ValueError("The Latin input must keep the original Cyrillic component inside the kra.")
        patches = root / "glyphs"
        run("draw", patches, "к", "--width", "520", "--path", "M40 0H120V480H40Z")
        run_json("build", base, patches, extended, "--family", "Component Name Trial")
        result = run_json("check", base, extended, "--chars", "к", "--control-text", "ka ĸa")
        with TTFont(extended) as font:
            created = font.getBestCmap()[ord("к")]
            if not result["pass"] or created == "uni043A" or font["hmtx"][created][0] != 520:
                raise ValueError("A fresh outline must get its own name while the old component still renders.")


def latin_spacing_references(output):
    with TemporaryDirectory() as work:
        root = Path(work)
        specimen = HERE / "russo-spacing" / "specimen.txt"
        subprocess.run([sys.executable, HERE / "russo_spacing.py", root], check=True, stdout=subprocess.DEVNULL)
        for drawing in ("current", "reference"):
            proof = root / f"{drawing}.html"
            run_json("proof", root / f"{drawing}.ttf", proof, "--latin-reference",
                     "--size", "24", "--size", "64", "--text-file", specimen)
        trial = json.loads((root / "current.json").read_text(encoding="utf-8"))
        reference = json.loads((root / "reference.json").read_text(encoding="utf-8"))
        expected = {"ТА", "АТ", "УА"}
        if set(trial["latin_wide_pairs"]["close_edges"][:3]) != expected:
            raise ValueError("The stronger matches should surface all three withheld pairs above approximate edges.")
        if expected.intersection(reference["latin_wide_pairs"]["close_edges"]):
            raise ValueError("The known kerning should clear the same three tight shape matches.")
        pair = next(record for record in trial["pairs"] if record["pair"] == "ТА")["after"]["latin_reference"]
        if pair["size_px"] != 64 or pair["examples"][0]["pair"] != "TA" or pair["difference_px"] <= 0:
            raise ValueError("The matched Latin pair must be shaped at the chosen size with the source kerning.")
        page = (root / "current.html").read_text(encoding="utf-8")
        if "Близкие края" not in page or "Приблизительное сходство" not in page:
            raise ValueError("The visual report must distinguish close edge matches from rough comparisons.")

        proof = output / "late-latin-shape-reference.html"
        run_json("proof", fixture("NotoNaskhArabic.ttf"), proof, "--latin-reference", "--text", "السحاب", "--size", "48")
        other = json.loads(proof.with_suffix(".json").read_text(encoding="utf-8"))
        if any(other["latin_wide_pairs"].values()) or not other["pairs"]:
            raise ValueError("Running the reference mode on another script must still measure its own words.")


def kerning_trials(output):
    with TemporaryDirectory() as work:
        root = Path(work)
        specimen = HERE / "russo-spacing" / "specimen.txt"
        subprocess.run([sys.executable, HERE / "russo_spacing.py", root], check=True, stdout=subprocess.DEVNULL)
        proof = output / "russo-kerning-trial.html"
        run_json("kerning-trial", root / "base.ttf", root / "glyphs", proof, "--kerning", root / "current-pairs.json",
                 "--pair", "ТА", "--pair", "УА", "--pair", "АТ", "--delta", "-65", "--delta", "-70",
                 "--size", "24", "--size", "64", "--text-file", specimen)
        data = json.loads(proof.with_suffix(".json").read_text(encoding="utf-8"))
        original, selected, shifted = data["variants"]
        if set(selected["applied"].values()) != {-65} or set(original["applied"].values()) != {0}:
            raise ValueError("The chosen increment must be applied to all three pairs.")
        if selected["sizes"]["64"]["new_contacts"] or not any(
            row["pair"] == "АЛ" and row["word"] == "АКТУАЛЬНОЕ" and "common_shift_px" in row
            for row in shifted["sizes"]["64"]["new_contacts"]
        ):
            raise ValueError("The trial must identify a change of raster position in an unmodified pair.")
        if shifted["sizes"]["64"]["new_phase_overlaps"]:
            raise ValueError("The same relative positions must retain the same set of possible overlaps.")

        font = fixture("Fraunces72ptSoft-Regular.otf")
        patches = root / "cff"
        run("copy", font, patches, "А", "A")
        run("copy", font, patches, "Н", "H")
        rules = root / "cff-kerning.json"
        rules.write_text('[["НА", 65], ["АН", -20]]', encoding="utf-8")
        original_rules = rules.read_bytes()
        proof = output / "fraunces-kerning-trial.html"
        recipes = root / "recipes"
        args = ("kerning-trial", font, patches, proof, "--pair", "НА", "--kerning", rules, "--recipes", recipes)
        run_json(*args, "--delta", "-65", "--delta", "-540",
                 "--size", "32", "--size-range", "31", "32", "--text", "АНАН НА")
        companion = proof.with_suffix(".json")
        initial, zero, overlap = json.loads(companion.read_text(encoding="utf-8"))["variants"]
        if [row["applied"]["НА"] for row in (initial, zero)] != [65, 0] or zero["rules"] != [["АН", -20]]:
            raise ValueError("A zero adjustment should remove only the chosen rule from the build recipe.")
        if not any(row["pair"] == "НА" for row in overlap["sizes"]["32"]["new_phase_overlaps"]):
            raise ValueError("A real new overlap should be detected across horizontal phases.")
        if list(overlap["sizes"]) != ["31", "32"]:
            raise ValueError("The explicit and ranged kerning trial sizes should be deduplicated.")
        selected_recipe = recipes / "delta-minus-65.json"
        if json.loads(selected_recipe.read_text(encoding="utf-8")) != zero["rules"]:
            raise ValueError("An exported recipe must agree with the reported build.")
        selected_font = root / "selected.otf"
        run_json("build", font, patches, selected_font, "--family", "Selected Kerning Trial", "--kerning", selected_recipe)
        verified = run_json("check", font, selected_font, "--chars", "АН", "--kerning", selected_recipe)
        if not verified["pass"] or verified["kerning_pairs"] != 1:
            raise ValueError("The chosen recipe must be directly usable by build and check.")
        earlier = proof.read_bytes(), companion.read_bytes(), selected_recipe.read_bytes()
        failure = run(*args, "--delta", "40000", capture=True)
        if failure.returncode != 2 or (proof.read_bytes(), companion.read_bytes(), selected_recipe.read_bytes()) != earlier:
            raise ValueError("An invalid variant must preserve an earlier report.")
        if rules.read_bytes() != original_rules:
            raise ValueError("The trial must preserve the baseline recipe.")

    assets = HERE / "allo-variable"
    proof = output / "allo-variable-kerning-trial.html"
    run_json("kerning-trial", source_font(), assets / "masters" / "default", proof, "--pair", "ТА",
             "--masters", assets / "masters.json", "--kerning", assets / "spacing" / "variable.json", "--delta", "-20",
             "--axis", "wght=900", "--axis", "ROND=100", "--size", "32", "--text", "СТАРТ ТАРА")
    original, shifted = json.loads(proof.with_suffix(".json").read_text(encoding="utf-8"))["variants"]
    if [row["applied"]["ТА"] for row in (original, shifted)] != [-145, -165]:
        raise ValueError("The trial must measure the requested variable instance rather than the default.")
    before, after = dict(original["rules"]), dict(shifted["rules"])
    old, new = before.pop("ТА"), after.pop("ТА")
    if before != after or new["default"] != old["default"] - 20 or any(
        new_row["adjustment"] != old_row["adjustment"] - 20 or new_row["location"] != old_row["location"]
        for old_row, new_row in zip(old["masters"], new["masters"], strict=True)
    ):
        raise ValueError("Changing one variable pair must preserve the lookups and all master locations.")


def seed_glyphs(output):
    with TemporaryDirectory() as work:
        root = Path(work)
        original = fixture("PTSerif-Italic.ttf")
        base = root / "latin.ttf"
        subprocess.run([sys.executable, HERE / "blind_trial.py", "prepare", base, "--source", original,
                        "--family", "Italic Seed Check"], check=True, stdout=subprocess.DEVNULL)
        patches = root / "glyphs"
        run("copy", base, patches, "А", "A", "--width", "750")
        hand_edit = patches / "U+0410.glif"
        original_edit = hand_edit.read_bytes()
        report = run_json("seed", base, patches, "--chars", "АВЕЁеёдпту")
        copied = {row["char"]: row["donor"] for row in report["copied"]}
        hints = {row["target"]: row["references"] for row in report["hints"]}
        if copied != {"В": "B", "Е": "E", "Ё": "Ë", "е": "e", "ё": "ë"} or report["remaining"] != "дпту":
            raise ValueError("The starter should reuse direct matches and leave complex shapes for drawing.")
        if not report["italic"] or report["italic_angle"] != -12.0 or any(
            candidate not in hints[letter] for letter, candidate in (("д", "g"), ("п", "n"), ("т", "m"))
        ):
            raise ValueError("The sloped source should include relevant cursive alternatives.")
        before = {path: path.read_bytes() for path in patches.glob("*.glif")}
        repeat = run_json("seed", base, patches, "--chars", "АВЕЁеёдпту")
        if repeat["copied"] or repeat["preserved_edits"] != "АВЕЁеё" or original_edit != hand_edit.read_bytes() or any(
            path.read_bytes() != content for path, content in before.items()
        ):
            raise ValueError("Rerunning the starter must preserve the hand edit and the previous copies.")
        partial = output / "PTSerif-Italic-Seed.ttf"
        run_json("build", base, patches, partial, "--family", "Italic Seed Check")
        check = run_json("check", base, partial, "--chars", "АВЕЁеё", "--glyphs", patches)
        if not check["pass"] or check["canonical_equivalents"] != "Ёё":
            raise ValueError("The seeded accents must also render through decomposed input.")

        no_work = root / "already-supported"
        report = run_json("seed", original, no_work, "--chars", "АЁду")
        if report["present"] != "АЁду" or report["copied"] or no_work.exists():
            raise ValueError("The starter must leave already supported Cyrillic untouched.")

        letter_bases = root / "accent-bases"
        run_json("seed", base, letter_bases, "--chars", "Е")
        run("copy", base, letter_bases, "е", "e", "--width", "750")
        accents = run_json("seed", base, letter_bases, "--chars", "Ёё")
        if [row["char"] for row in accents["copied"]] != ["Ё"] or accents["remaining"] != "ё":
            raise ValueError("Seeded E remains compatible with its accent, while an edited e needs its own design.")

        color, color_glyphs = fixture("Nabla.ttf"), root / "color"
        run_json("seed", color, color_glyphs, "--chars", "АНОу")
        trial = output / "Nabla-Seed.ttf"
        built = run_json("build", color, color_glyphs, trial, "--family", "Nabla Starter")
        checked = run_json("check", color, trial, "--chars", "АНО", "--glyphs", color_glyphs)
        if built["color_copies"] != {"А": "A", "Н": "H", "О": "O"} or not checked["axis_samples"]:
            raise ValueError("The starter must preserve the donor's color artwork and variable axes.")


def source_raster_diagnostics_probe(output):
    with TemporaryDirectory() as work:
        root = Path(work)
        source = root / "shared-script-fraunces.ttf"
        with TTFont(fixture("Fraunces.ttf")) as font:
            table = font["GSUB"].table
            rvrn = next(index for index, row in enumerate(table.FeatureList.FeatureRecord) if row.FeatureTag == "rvrn")
            fallback = next(row.Script for row in table.ScriptList.ScriptRecord if row.ScriptTag == "DFLT")
            fallback.DefaultLangSys.FeatureIndex.remove(rvrn)
            for subtable in font["cmap"].tables:
                if subtable.isUnicode():
                    subtable.cmap.update({ord("ф"): "f", ord("і"): "i"})
            font.save(source)
        candidate, patches = root / "candidate.ttf", root / "glyphs"
        run("copy", source, patches, "п", "n")
        run_json("build", source, patches, candidate, "--family", "Shared Raster Trial")
        result = run("check", source, candidate, "--chars", "п", capture=True)
        diagnostics = json.loads(result.stdout)
        (output / "source-raster-shared-scripts.json").write_text(result.stdout, encoding="utf-8")
        studio = next((sample for sample in diagnostics["source_raster_diagnostics"]
                      if sample["size_px"] == 24 and "Studio" in sample["text"]), None)
        if (result.returncode != 1 or diagnostics["source_raster_differences"] or studio is None
                or studio["cause"] != "auto_hinting"
                or studio["freetype_glyphs"] != {
                    "default": ["f", "i"], "forced_auto_hint": ["f", "i"], "no_auto_hint": [], "unhinted": [],
                } or studio["shared_script_glyphs"]["i"]["characters"] != "iі"):
            raise ValueError("A cross-script auto-hint difference must identify the shared glyphs and fail the gate.")
        only_cyrillic = root / "cyrillic-controls.ttf"
        with TTFont(source) as font:
            for subtable in font["cmap"].tables:
                if subtable.isUnicode():
                    for char in "AC":
                        subtable.cmap.pop(ord(char), None)
            font.save(only_cyrillic)
        run_json("build", only_cyrillic, patches, candidate, "--family", "Cyrillic Raster Trial")
        accepted = run_json("check", only_cyrillic, candidate, "--chars", "п", "--control-text", "і ф")
        if (not accepted["source_raster_differences"]
                or any(sample["cause"] != "auto_hinting" for sample in accepted["source_raster_diagnostics"])):
            raise ValueError("Automatic hint changes confined to the extended script must remain visible as warnings.")
        mixed = run("check", only_cyrillic, candidate, "--chars", "п", "--control-text", "f і", capture=True)
        mixed_report = json.loads(mixed.stdout)
        if (mixed.returncode != 1 or mixed_report["source_raster_differences"]
                or not any(sample["cause"] == "auto_hinting" for sample in mixed_report["source_raster_diagnostics"])):
            raise ValueError("A mixed-script control must expose the raster change and fail the gate.")

        serif = fixture("PTSerif-Italic.ttf")
        for kind in ("native_hinting", "unhinted", "shaping"):
            changed = root / f"{kind}.ttf"
            with TTFont(serif) as font:
                glyph = font.getBestCmap()[ord("f")]
                if kind == "native_hinting":
                    font["glyf"][glyph].program.fromBytecode([])
                elif kind == "unhinted":
                    outline = font["glyf"][glyph]
                    x, y = outline.coordinates[0]
                    outline.coordinates[0] = (x + 128, y)
                else:
                    width, sidebearing = font["hmtx"][glyph]
                    font["hmtx"][glyph] = (width + 128, sidebearing)
                font.save(changed)
            result = run("check", serif, changed, "--chars", "f", "--control-text", "f office", capture=True)
            diagnostics = json.loads(result.stdout)["source_raster_diagnostics"]
            if result.returncode != 1 or not any(row["cause"] == kind for row in diagnostics):
                raise ValueError(f"A {kind} regression must be distinguished from an automatic hint change.")


def blind_source_raster_gate(_output):
    from blind_trial import RUSSIAN, verify_raster_differences

    with TemporaryDirectory() as work:
        root = Path(work)
        script = HERE / "blind_trial.py"
        for name, weight in (("Vollkorn.ttf", "700"), ("Unbounded.ttf", "650")):
            original = root / name
            latin = root / f"latin-{name}"
            run_json("freeze", fixture(name), original, "--axis", f"wght={weight}")
            command = [sys.executable, script, "prepare", latin, "--source", original, "--family", "Latin Raster Gate"]
            prepared = subprocess.run(command, capture_output=True, text=True)
            if prepared.returncode:
                raise ValueError(f"{name}: Latin fixture preparation failed:\n{prepared.stderr}")
            with TTFont(original) as source, TTFont(latin) as subset_font:
                mapping = source.getBestCmap()
                russian = {mapping[ord(char)] for char in RUSSIAN}
                if russian.intersection(subset_font.getGlyphOrder()):
                    raise ValueError("The test reference must keep original Russian contours out of the Latin input.")
            raster_changed = any(source_text(original, 24, line) != source_text(latin, 24, line) for line in (
                "Typography is the craft of giving language a visible form.", "AVATAR, official office, Affluent fjords.",
            ))
            if raster_changed and "auto-hinted raster" not in prepared.stderr:
                raise ValueError("An engine-dependent raster change must be disclosed.")
            previous = latin.read_bytes()
            rejected = subprocess.run([*command, "--exclude-char", "f"], capture_output=True, text=True)
            if "Latin shaping changed" not in rejected.stderr or rejected.returncode == 0 or latin.read_bytes() != previous:
                raise ValueError("Failing Latin shaping must preserve the previous accepted fixture.")
            if name == "Vollkorn.ttf":
                altered = root / "changed-outline.ttf"
                with TTFont(latin) as font:
                    glyph = font["glyf"][font.getBestCmap()[ord("f")]]
                    x, y = glyph.coordinates[0]
                    glyph.coordinates[0] = (x + 1, y)
                    font.save(altered)
                try:
                    verify_raster_differences(original, altered, {"f": [14]})
                except ValueError as exc:
                    if "Latin outline changed" not in str(exc):
                        raise
                else:
                    raise ValueError("The raster gate must reject a Latin outline change even at small sizes.")

        latin = root / "latin-Unbounded.ttf"
        patches, trial = root / "glyphs", root / "unbounded-with-cyrillic.ttf"
        copied = "АВЕКМНОРСТХ"
        run_json("seed", latin, patches, "--chars", copied)
        run_json("build", latin, patches, trial, "--family", "Latin Raster Gate Cyrillic")
        checked = run_json("check", latin, trial, "--chars", copied,
                           "--control-text", "AVATAR, official office, Affluent fjords.")
        if checked["added_ru"] != copied or checked["source_raster_differences"]:
            raise ValueError("The prepared Unbounded input must accept Cyrillic and preserve its sampled Latin raster.")

        latin_only = [sys.executable, script, "prepare", root / "already-latin.ttf", "--source",
                      fixture("DMSerifText-Regular.ttf")]
        subprocess.run(latin_only, check=True, stdout=subprocess.DEVNULL)


def vollkorn_blind_agent(output):
    study = HERE / "vollkorn-study"
    first, intermediate, after = [output / f"vollkorn-agent-{name}.ttf" for name in ("first", "intermediate", "after")]
    family = "Workshop Serif Study Cyrillic"
    with TemporaryDirectory() as work:
        root = Path(work)
        original, base = root / "original.ttf", root / "latin.ttf"
        run_json("freeze", fixture("Vollkorn.ttf"), original, "--axis", "wght=700")
        subprocess.run([sys.executable, HERE / "blind_trial.py", "prepare", base, "--source", original,
                        "--family", "Workshop Serif Study"], check=True, stdout=subprocess.DEVNULL)
        for folder, target in (("first-pass", first), ("spacing-pass", intermediate)):
            patches = root / folder
            shutil.copytree(study / "glyphs", patches)
            for path in (study / folder).glob("*.glif"):
                shutil.copyfile(path, patches / path.name)
            run_json("build", base, patches, target, "--family", family)
        trial = output / "vollkorn-agent-fields.html"
        summary = run_json("bearing-trial", base, root / "spacing-pass", "Л", trial,
                           "--side", "right", "--delta", "25", "--delta", "26", "--delta", "27", "--delta", "28",
                           "--alphabet", "ЛАЕНЁ", "--size-range", "12", "24", "--size", "48", "--size", "72",
                           "--text", (study / "specimen.txt").read_text(encoding="utf-8"),
                           "--text-file", study / "holdout.txt")
        observed = [(row["field"], row["word_changes"]["new_overlaps"], row["word_changes"]["new_shifted_overlaps"],
                     row["word_changes"]["new_phase_overlaps"], row["word_changes"]["resolved_phase_overlaps"])
                    for row in summary["variants"][1:]]
        if observed != [(65, 2, 2, 0, 24), (66, 1, 1, 0, 24), (67, 1, 1, 0, 24), (68, 0, 0, 0, 24)]:
            raise ValueError("The bearing trial must distinguish shifted overlaps from the common phase improvements.")
        details = json.loads(trial.with_suffix(".json").read_text(encoding="utf-8"))
        changes = details["variants"][1]["samples"]["text"]["word_changes"]
        row = next(item for item in changes["raster"]["21"]["new_contacts"]
                   if item["after"] == "overlap" and item["word"] == "ЛАДАН")
        if (row["pair"], row["word"], row["pair_index"], row["after_overlap_px"], row["phase_unchanged"]) != (
            "АН", "ЛАДАН", 3, 1, True
        ) or row.get("common_shift_px") != [0.525, 0.0]:
            raise ValueError("The report must identify the shifted boundary and its exact raster evidence.")
        page = trial.read_text(encoding="utf-8")
        if "Общий сдвиг · +0.525 px" not in page or '<img class="contact-map"' not in page:
            raise ValueError("The bearing report must show the shared pixels and the cause.")
        unseen = run_json("bearing-trial", base, root / "spacing-pass", "Л", output / "vollkorn-agent-fields-unseen.html",
                          "--side", "right", "--delta", "28", "--delta", "47", "--delta", "66", "--alphabet", "ЛАЕНЁ",
                          "--size-range", "12", "24", "--size", "48", "--size", "72",
                          "--text-file", study / "additional-holdout.txt")
        observed = [(row["field"], row["word_changes"]["new_shifted_overlaps"],
                     row["word_changes"]["new_phase_overlaps"], row["word_changes"]["worsened_phase_overlaps"],
                     row["word_changes"]["resolved_phase_overlaps"]) for row in unseen["variants"][1:]]
        if observed != [(68, 5, 0, 0, 27), (87, 2, 0, 0, 27), (106, 0, 0, 0, 27)]:
            raise ValueError("New words must expose the spacing tradeoff even with unchanged phase statistics.")
        spacing = output / "vollkorn-agent-gap-widths.html"
        summary = run_json("bearing-trial", base, root / "spacing-pass", "Л", spacing,
                           "--side", "right", "--delta", "28", "--delta", "47", "--delta", "66",
                           "--alphabet", "ЛАЕНЁ", "--size", "48", "--size", "72",
                           "--text", "ЛАМЕЛЛА ДОЛЛАР ЛАМАМ ЛАДАН")
        medians = [row["word_changes"]["gap_at_review_size"] for row in summary["variants"][1:]]
        if [(row["size_px"], row["compared"], row["median_change_px"]) for row in medians] != [
            (72, 7, 2.016), (72, 7, 3.384), (72, 7, 4.752)
        ]:
            raise ValueError("The summary must expose the widening cost at the nearest requested display size.")
        data = json.loads(spacing.with_suffix(".json").read_text(encoding="utf-8"))
        for variant, expected in zip(data["variants"][1:], (21.216, 22.584, 23.952), strict=True):
            gaps = variant["samples"]["text"]["word_changes"]["gaps"]
            example = next(row for row in gaps["cases"]
                           if row["word"] == "ЛАМЕЛЛА" and row["pair"] == "ЛЛ" and row["size_px"] == 72)
            if (example["pair_index"], example["before_px"], example["after_px"]) != (4, 19.2, expected):
                raise ValueError("The word comparison must identify the exact gap between the two identical letters.")
        if "Просветы на выбранной стороне в словах" not in spacing.read_text(encoding="utf-8"):
            raise ValueError("The report must show the widening cost next to contact counts.")
        run_json("build", base, study / "glyphs", after, "--family", family)
        checked = verify_cyrillic(base, after, output / "vollkorn-agent-check.json", "АДЕЁКЛМНОРСТ",
                                 "--control-text", "AVATAR, official office, Affluent fjords.")
        if checked["original_glyphs"] != 1435 or checked["source_raster_differences"]:
            raise ValueError("The autonomous Vollkorn drawing must preserve its prepared Latin input.")
        preview = output / "vollkorn-agent-native.html"
        run("preview", after, preview, "--before", original, "--size-range", "24", "25", "--size", "48",
            "--text-file", study / "specimen.txt")
        content = preview.read_text(encoding="utf-8")
        if any(f"<h2>{size} px</h2>" not in content for size in (24, 25, 48)):
            raise ValueError("The preview should contain all requested sizes.")

    sizes = ("--size-range", "12", "24", "--size", "48", "--size", "72")
    proof = output / "vollkorn-agent-intermediate.html"
    options = ("proof", intermediate, proof, "--before", first, "--pixel-phase", "--text-file", study / "holdout.txt")
    raised = run_json(*options, *sizes)
    phases = raised["phase_changes_by_location"][0]
    if phases["16"]["introduced"] != 4 or phases["12"]["introduced"] != 7:
        raise ValueError("The intermediate spacing should reproduce the small-size regressions.")
    report_file = proof.with_suffix(".json")
    expected_sizes = (*range(12, 25), 48, 72)
    if tuple(map(int, phases)) != expected_sizes:
        raise ValueError("The proof must cover every requested size exactly once.")
    report = json.loads(report_file.read_text(encoding="utf-8"))
    page = proof.read_text(encoding="utf-8")
    if "Сводка по кеглям · 15" not in page or "<summary>12, 16 px</summary>" not in page or not any(
        f"Образец {size} px" in page for size in (12, 16)
    ):
        raise ValueError("The HTML should group a repeated change and preserve the gap between its affected sizes.")
    explicit = (flag for size in expected_sizes for flag in ("--size", str(size)))
    run_json(*options, *explicit)
    if json.loads(report_file.read_text(encoding="utf-8")) != report:
        raise ValueError("Expanding a size range must preserve the exact per-size measurements.")
    saved_report, saved_page = report_file.read_bytes(), proof.read_bytes()
    for endpoints in (("20", "12"), ("7", "12"), ("190", "193")):
        failure = run(*options, "--size-range", *endpoints, capture=True)
        if failure.returncode != 2 or (report_file.read_bytes(), proof.read_bytes()) != (saved_report, saved_page):
            raise ValueError("An invalid size range must preserve both previous proof files.")

    proof = output / "vollkorn-agent-holdout.html"
    verified = run_json("proof", after, proof, "--before", intermediate, "--pixel-phase",
                         "--text-file", study / "final-holdout.txt", *sizes)
    phases = verified["phase_changes_by_location"][0]
    if any(verified["missing_letters"].values()) or any(
        row["compared"] != 69 or row["introduced"] or row["increased"] for row in phases.values()
    ) or phases["12"]["resolved"] != 15 or phases["16"]["resolved"] != 15:
        raise ValueError("The autonomous spacing edit must remove the overlaps in the unseen words.")


def specimen_from_proof(output):
    with TemporaryDirectory() as work:
        root = Path(work)
        source = fixture("Fraunces72ptSoft-Regular.otf")
        for letter, width in (("А", "300"), ("Б", "780"), ("В", "780")):
            run("draw", root, letter, "--width", width, "--path", "M0 0H500V600H0Z")
        trial = root / "source.otf"
        run_json("build", source, root, trial, "--family", "Pair Examples Trial")
        proof = output / "specimen-pair-screen.html"
        run_json("proof", trial, proof, "--all-pairs", "АБВ", "--pixel-phase", "--size", "32")
        excluded = root / "previous.txt"
        excluded.write_text("АБВ\n", encoding="utf-8")
        chosen = root / "chosen.txt"
        evidence = proof.with_suffix(".json")
        options = ("specimen", trial, "--alphabet", "АБВ", "--from-proof", evidence, "--exclude-file", excluded,
                   "--text", "АБВ ВАБ БАА БВА", "--limit", "1")
        report = run_json(*options, "--write-text", chosen)
        if report["words"] != ["ВАБ"] or chosen.read_text(encoding="utf-8") != "ВАБ\n":
            raise ValueError("The chosen sample must show a measured risk in a fresh word.")
        expected = {"requested": 3, "selected": ["АБ"], "without_examples": ["АВ"], "not_selected": ["АА"]}
        if report["proof_pairs"] != expected:
            raise ValueError("The selector should distinguish absent examples from the word limit.")
        before = evidence.read_bytes()
        failure = run(*options, "--write-text", evidence, capture=True)
        if failure.returncode != 2 or evidence.read_bytes() != before:
            raise ValueError("The selector must not overwrite its proof evidence.")


def field_or_kerning_trials(output):
    with TemporaryDirectory() as work:
        root = Path(work)
        subprocess.run([sys.executable, HERE / "exo_spacing.py", root], check=True, stdout=subprocess.DEVNULL)
        for case, letter, side, delta, targets in (("field", "Н", "right", "120", ("НА", "НО")),
                                                    ("pair", "А", "left", "115", ("ТА",))):
            folder = root / case
            glyphs, recipe = folder / "glyphs", folder / "kerning.json"
            proof = output / f"exo-{case}-strategies.html"
            inputs = {path: path.read_bytes() for path in (*glyphs.glob("*.glif"), recipe)}
            command = ("bearing-trial", root / "base.ttf", glyphs, letter, proof, "--side", side,
                       "--delta", delta, "--kerning", recipe, "--alphabet", "АВГДЕКЛМНОПРСТУХЦЧЯ",
                       "--text-file", HERE / "exo-spacing" / "specimen.txt", "--size", "54")
            run_json(*command, *(value for pair in targets for value in ("--compare-pair", pair)))
            companion = proof.with_suffix(".json")
            report = json.loads(companion.read_text(encoding="utf-8"))
            baseline, field, kerning = report["variants"]
            if [row["kind"] for row in report["variants"]] != ["baseline", "bearing", "kerning"]:
                raise ValueError("Both ways of applying the same delta must be shown beside the original.")
            if field["metrics"][side] != baseline["metrics"][side] + int(delta) or kerning["metrics"] != baseline["metrics"]:
                raise ValueError("A pair-only variant must preserve the glyph metrics.")
            field_result, pair_result = (row["samples"]["text"]["sizes"]["54"] for row in (field, kerning))
            field_effect, pair_effect = (row["side_effects"] for row in (field_result, pair_result))
            if pair_effect["widened"] or pair_effect["median_clear_change_px"] != 0:
                raise ValueError("Pair kerning must leave other separations unchanged in this sample.")
            field_words, pair_words = (row["samples"]["text"]["word_changes"]["gaps"] for row in (field, kerning))
            if {row["pair"] for row in pair_words["cases"]} != set(targets) or (
                field_words["sizes"]["54"]["widened"] <= pair_words["sizes"]["54"]["widened"]
            ):
                raise ValueError("The phase-averaged word gaps must separate global field and pair-only corrections.")
            if case == "field" and (not field_effect["other_resolved_overlaps"] or pair_effect["other_resolved_overlaps"]):
                raise ValueError("The sidebearing should fix neighbors outside the requested kerning pairs.")
            if case == "pair" and (len(field_effect["widened"]) != 10 or
                                   pair_effect["target_gaps"] != {"ТА": {"before_px": 6, "after_px": 12}}):
                raise ValueError("The target correction and the cost of widening already clear pairs must be measured.")
            if any(path.read_bytes() != content for path, content in inputs.items()):
                raise ValueError("A strategy trial must preserve both its editable inputs.")
            previous = proof.read_bytes(), companion.read_bytes()
            direction_error = run(*command, "--compare-pair", "АН" if side == "right" else "АТ", capture=True)
            if direction_error.returncode != 2 or (proof.read_bytes(), companion.read_bytes()) != previous:
                raise ValueError("A pair on the opposite side should preserve the last successful report.")


def phase_occurrence_proofs(output):
    source = fixture("SourceSerif4-Regular.otf")
    with TemporaryDirectory() as work:
        root = Path(work)
        before, after = (root / f"{name}.otf" for name in ("before", "after"))
        for path, introduce in ((before, False), (after, True)):
            with TTFont(source, recalcTimestamp=False) as font:
                del font["GPOS"]
                mapped = font.getBestCmap()
                a, o, r, t = (mapped[ord(char)] for char in "АОРТ")
                extra = f"pos {o} {t}' -146 {a};" if introduce else ""
                addOpenTypeFeaturesFromString(
                    font, f"languagesystem cyrl dflt; feature kern {{pos {r} {t}' -495 {a}; {extra}}} kern;",
                )
                font.save(path)
        proof = output / "phase-word-regression.html"
        options = ("--pixel-phase", "--size", "24", "--pair", "ТА", "--text", "КАРТА ОТАРА")
        summary = run_json("proof", after, proof, "--before", before, *options)
        report = json.loads(proof.with_suffix(".json").read_text(encoding="utf-8"))
        pair = report["pairs"][0]
        if pair["before"]["pixel_phase"] != pair["after"]["pixel_phase"]:
            raise ValueError("The pair maximum must stay unchanged in the controlled regression.")
        cases = report["phase_changes"]["cases"]
        if len(cases) != 1 or (cases[0]["word"], cases[0]["pair_index"], cases[0]["kind"]) != ("ОТАРА", 1, "introduced"):
            raise ValueError("The proof must identify the changed occurrence despite an unchanged pair maximum.")
        if not 0 < cases[0]["after"]["overlap_fraction"] < .02 or cases[0]["after"]["overlap_px"] != 1:
            raise ValueError("The fixture must exercise a rare overlap of just one pixel.")
        if report["raster_change_counts"].get("overlap") or summary["phase_changes_by_location"][0]["24"]["introduced"] != 1:
            raise ValueError("The phase-only regression must be exposed in the CLI summary.")
        html = proof.read_text(encoding="utf-8")
        if "Изменённые стыки в словах" not in html or "0,8%" not in html:
            raise ValueError("The HTML must render the affected word and the measured exposure.")
        reverse = root / "reverse.html"
        undo = run_json("proof", before, reverse, "--before", after, *options)
        if undo["phase_changes_by_location"][0]["24"]["resolved"] != 1:
            raise ValueError("Reversing the comparison must report the resolution.")


def literata_size_sweep(output):
    source = fixture("Literata-Italic.ttf")
    proof = output / "literata-italic-size-sweep.html"
    summary = run_json("proof", source, proof, "--axis-grid", "wght=400,800", "--axis-grid", "opsz=12,48",
                       "--size-range", "12", "20", "--size-range", "18", "24", "--pixel-phase",
                       "--all-pairs", "АЛКЧЕТУЯРгжио", "--pair-context", "о{pair}а")
    if summary["locations"] != 4 or summary["requested_pairs"] != 169:
        raise ValueError("The ranged proof must retain the full variable grid and pair set.")
    report = json.loads(proof.with_suffix(".json").read_text(encoding="utf-8"))
    for panel in report["panels"]:
        if tuple(map(int, panel["pixel_phase"]["after"])) != tuple(range(12, 25)):
            raise ValueError("Overlapping ranges should be merged across every variable location.")
    regular = next(panel for panel in report["panels"]
                   if panel["axis_locations"]["after"] == {"opsz": 48, "wght": 400})
    overlaps = regular["pixel_phase"]["after"]
    if any(overlaps[str(size)]["overlap_pairs"] for size in (14, 18, 24)) or any(
        overlaps[str(size)]["overlap_pairs"] != ["УЧ", "УУ"] for size in (20, 22, 23)
    ):
        raise ValueError("Sparse sizes should miss the two known overlaps in this native variable instance.")


def optical_size_proof(output):
    literata = fixture("Literata-Italic.ttf")
    source = fixture("SourceSerif4Variable-Roman.otf")
    static = fixture("SourceSerif4-Regular.otf")
    proof = output / "optical-size-literata.html"
    text = "Однажды ночью шёл дождь"
    scan = ("--all-pairs", "АЛКЧЕТУЯРгжио", "--pair-context", "о{pair}а", "--pixel-phase")
    actual = run_json("proof", literata, proof, "--optical-size", "--size", "24", *scan)
    if not actual["optical_size"] or actual["panels"][0]["axis_locations"]["after"]["opsz"] != 24:
        raise ValueError("The optical size must follow the requested raster size.")
    automatic = json.loads(proof.with_suffix(".json").read_text(encoding="utf-8"))
    if automatic["pixel_phase"]["after"]["24"]["overlap_pairs"] != ["АА", "КЛ"]:
        raise ValueError("The original Literata Italic must expose the two overlooked overlaps at 24 px.")
    with TemporaryDirectory() as work:
        root = Path(work)
        explicit = root / "explicit.html"
        run_json("proof", literata, explicit, "--axis", "opsz=24", "--size", "24", *scan)
        expected = json.loads(explicit.with_suffix(".json").read_text(encoding="utf-8"))
        if {key: value for key, value in automatic.items() if key != "optical_size"} != expected:
            raise ValueError("Automatic and explicit coordinates must produce the same proof at 24 px.")

        mixed = run_json("proof", source, root / "mixed.html", "--before", literata, "--text", text,
                         "--optical-size", "--size", "24", "--size", "96", "--axis-grid", "wght=400,800")
        locations = [(p["sizes_px"][0], p["axis_locations"]["before"]["opsz"],
                      p["axis_locations"]["after"]["opsz"], p["axis_locations"]["after"]["wght"])
                     for p in mixed["panels"]]
        if locations != [(24, 24, 24, 400), (24, 24, 24, 800), (96, 72, 60, 400), (96, 72, 60, 800)]:
            raise ValueError("The optical size must clamp independently at each font and retain the weight grid.")

        rendered = root / "automatic.png"
        fixed = root / "fixed.png"
        run("preview", source, rendered, "--optical-size", "--size", "72", "--text", text)
        run("preview", source, fixed, "--axis", "opsz=60", "--size", "72", "--text", text)
        if rendered.read_bytes() != fixed.read_bytes():
            raise ValueError("CFF2 PNG must use the same clamped optics as an explicit axis value.")
        rendered = output / "optical-size-source-serif.html"
        run("preview", source, rendered, "--before", static, "--optical-size",
            "--size", "12", "--size", "72", "--text", text)
        markup = rendered.read_text(encoding="utf-8")
        if ('&quot;opsz&quot; 12' not in markup or '&quot;opsz&quot; 60' not in markup
                or '<p class="before sample">' not in markup):
            raise ValueError("HTML must apply the optical size only to the variable side.")

        for flag, value in (("--axis", "opsz=24"), ("--axis-grid", "opsz=12,24")):
            failed = subprocess.run([sys.executable, CLI, "proof", literata, proof,
                                     "--optical-size", flag, value, "--text", text],
                                    capture_output=True, text=True)
            if failed.returncode == 0 or "--optical-size cannot be combined" not in failed.stderr:
                raise ValueError("Explicit and size-dependent optics must be rejected together.")
        if json.loads(proof.with_suffix(".json").read_text(encoding="utf-8")) != automatic:
            raise ValueError("An options conflict must preserve the previous proof.")


def optical_kerning_trial(output):
    assets = HERE / "allo-variable"
    proof = output / "optical-kerning-allo.html"
    with TemporaryDirectory() as work:
        root = Path(work)
        rules = root / "optical-kerning.json"
        rules.write_text(json.dumps([["ТА", {"default": -100, "masters": [
            {"location": {"opsz": 32}, "adjustment": -300},
        ]}]], ensure_ascii=False), encoding="utf-8")
        args = (source_font(), assets / "masters" / "default")
        options = ("--masters", assets / "masters.json", "--kerning", rules, "--pair", "ТА",
                   "--delta=-25", "--axis", "wght=900", "--axis", "ROND=100",
                   "--text", "ТАРА АТАКА КАРТА АППАРАТ")
        summary = run_json("kerning-trial", *args, proof, *options, "--optical-size", "--size", "8",
                           "--size", "24", "--size", "48")
        report = json.loads(proof.with_suffix(".json").read_text(encoding="utf-8"))
        if not summary["optical_size"] or not report["optical_size"]:
            raise ValueError("The trial must identify an optical size sweep.")
        initial, candidate = [row["sizes"] for row in summary["variants"]]
        if (initial["8"]["applied"]["ТА"], initial["48"]["applied"]["ТА"]) != (-100, -300) or any(
            candidate[size]["applied"]["ТА"] != initial[size]["applied"]["ТА"] - 25 for size in initial
        ):
            raise ValueError("The applied kerning must follow the optical interpolation at each size.")
        for size, opsz in (("8", "9"), ("24", "24"), ("48", "32")):
            explicit = root / "explicit.html"
            run_json("kerning-trial", *args, explicit, *options, "--axis", f"opsz={opsz}", "--size", size)
            expected = json.loads(explicit.with_suffix(".json").read_text(encoding="utf-8"))
            for actual, fixed in zip(report["variants"], expected["variants"], strict=True):
                row = actual["sizes"][size]
                if row["location"] != fixed["location"] or row["applied"] != fixed["applied"] or {
                    key: value for key, value in row.items() if key not in {"location", "applied"}
                } != fixed["sizes"][size]:
                    raise ValueError("Each size of the optical trial must match explicit shaping and raster measurements.")
        markup = proof.read_text(encoding="utf-8")
        for size, opsz in ((8, 9), (24, 24), (48, 32)):
            if f'font-size:{size}px;font-variation-settings:&quot;opsz&quot; {opsz},' not in markup:
                raise ValueError("The HTML specimen must render the measured optical coordinates.")


def golos_word_gaps(output):
    with TemporaryDirectory() as work:
        root = Path(work)
        original, base, patches = root / "full.ttf", root / "base.ttf", root / "glyphs"
        run_json("freeze", fixture("GolosText.ttf"), original, "--axis", "wght=500")
        subprocess.run([sys.executable, HERE / "blind_trial.py", "prepare", base, "--source", original,
                        "--family", "Text Spacing Study"], check=True, stdout=subprocess.DEVNULL)
        run_json("seed", base, patches, "--chars", "АЕКМНОРСТ")
        proof = output / "golos-gap.html"
        summary = run_json("bearing-trial", base, patches, "Н", proof, "--side", "right", "--delta", "50",
                           "--compare-pair", "НА", "--alphabet", "НАРОТСК", "--size", "48", "--size", "72",
                           "--text", "НАРОСТ НОТА КАНАТ АНАНАС")
        stats = [row["word_changes"]["gap_at_review_size"] for row in summary["variants"][1:]]
        if [(row["compared"], row["widened"], row["median_change_px"]) for row in stats] != [
            (5, 5, 3.6), (5, 4, 3.6)
        ]:
            raise ValueError("The word comparison must distinguish candidates with equal median changes.")
        data = json.loads(proof.with_suffix(".json").read_text(encoding="utf-8"))
        changes = [row["samples"]["text"]["word_changes"]["gaps"]["cases"] for row in data["variants"][1:]]
        if {row["pair"] for row in changes[0]} != {"НА", "НО"} or {row["pair"] for row in changes[1]} != {"НА"}:
            raise ValueError("The report must identify where the sidebearing also widens the untargeted pair.")


def mark_anchor_inheritance(output):
    def shape(font, text, script_tag, language, mark=True):
        buffer = hb.Buffer()
        buffer.add_str(text)
        buffer.direction = "ltr"
        buffer.script = script_tag
        buffer.language = language
        hb.shape(font, buffer, {"mark": mark})
        return [(font.glyph_to_string(glyph.codepoint), position.x_advance, position.x_offset, position.y_offset)
                for glyph, position in zip(buffer.glyph_infos, buffer.glyph_positions, strict=True)]

    with TemporaryDirectory() as work:
        root = Path(work)
        for label, file, locations in (
            ("dm-serif", "DMSerifText-Regular.ttf", [{}]),
            ("recursive", "Recursive.ttf", [{}, {"wght": 300, "CASL": 1}, {"wght": 900, "CASL": 1}]),
        ):
            source = fixture(file)
            patches, before, after = root / label, root / "before.ttf", root / "after.ttf"
            for char, donor in zip("ареос", "apeoc", strict=True):
                run("copy", source, patches, char, donor)
            kern = root / "kern.json"
            kern.write_text('[["ро", -12]]', encoding="utf-8")
            options = ["--kerning", kern] if label == "dm-serif" else []
            build = ["build", source, patches]
            config = ["--inherit-mark-anchors", "аео"]
            run_json(*build, before, "--family", "Mark Trial", *options)
            built = run_json(*build, after, "--family", "Mark Trial", *options, *config)
            controls = ["--glyphs", patches, "--chars", "ареос", "--control-text", "é ó ö"]
            check = ["check", source, after, *controls, *options, *config]
            checked = run_json(*check)
            if checked["mark_anchors"] != built["mark_anchors"] or set(built["mark_anchors"]) != set("аео"):
                raise ValueError("Build and check should report inherited mark anchors for all three vowels.")
            old, plain, marked = (hb.Font(hb.Face(p.read_bytes())) for p in (source, before, after))
            samples = []
            for location in locations:
                for font in (old, plain, marked):
                    font.set_variations(location)
                for text, native in (("а́", "a\u034f\u0301"), ("е́", "e\u034f\u0301"),
                                     ("о́", "o\u034f\u0301"), ("ӧ", "o\u034f\u0308")):
                    cyrillic = shape(marked, text, "Cyrl", "ru")
                    unchanged = shape(plain, text, "Cyrl", "ru")
                    disabled = shape(marked, text, "Cyrl", "ru", mark=False)
                    # The combining grapheme joiner keeps Latin o plus the mark as two glyphs.
                    latin = shape(old, native, "Latn", "en")
                    if (len(cyrillic) != 2 or unchanged != disabled or cyrillic[0] != disabled[0]
                            or cyrillic[1] == disabled[1] or cyrillic[1] != latin[-1]
                            or latin != shape(marked, native, "Latn", "en")):
                        raise ValueError(f"{label} {location}: Cyrillic marks should match native Latin positions.")
                    samples.append({"axes": location, "text": text,
                                    "before_offset": unchanged[1][2:], "after_offset": cyrillic[1][2:]})
            run("preview", after, output / f"{label}-mark-anchors.html", "--before", before,
                "--text", "ро́с  роса́  а́ о́ е́", "--size", "32", "--size", "72")
            (output / f"{label}-mark-anchors.json").write_text(
                json.dumps(samples, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
            )
            after.write_bytes(before.read_bytes())
            rejected = run(*check, capture=True)
            if rejected.returncode != 1 or "GPOS does not match" not in rejected.stdout:
                raise ValueError("Check accepted a build that omitted the inherited anchors.")

        no_native = fixture("Fraunces.ttf")
        patches = root / "no-native"
        run("copy", no_native, patches, "о", "o")
        previous = after.read_bytes()
        rejected = subprocess.run(
            [sys.executable, CLI, "build", no_native, patches, after, "--family", "Mark Trial",
             "--inherit-mark-anchors", "о"], capture_output=True, text=True,
        )
        if (rejected.returncode != 2 or "no usable native MarkToBase anchors" not in rejected.stderr
                or after.read_bytes() != previous):
            raise ValueError("An unsupported mark request must leave the previous output intact.")


def authored_mark_positions(output):
    with TemporaryDirectory() as work:
        root = Path(work)
        variable = fixture("Fraunces.ttf")
        for label, source, expected, mark_donor in (
            ("fraunces-variable", variable, [478, 0], None),
            ("fraunces-cff", fixture("Fraunces72ptSoft-Regular.otf"), [449, 0], None),
            ("lilita", fixture("LilitaOne-Regular.ttf"), [66, 0], "U+00B4"),
        ):
            patches = root / label
            before, after = (root / f"{label}-{state}{source.suffix}" for state in ("before", "after"))
            options = ["--mark-donor", mark_donor] if mark_donor else []
            hint = run_json("mark-hint", source, "о", "o", "U+0301", *options)
            if hint != {"о": {"U+0301": expected}}:
                raise ValueError(f"{label}: the hint must reproduce the precomposed donor's mark position.")
            run("copy", source, patches, "о", "o")
            run("copy", source, patches, "р", "p")
            if mark_donor:
                run("copy", source, patches, "U+0301", mark_donor, "--width", "0")
            recipe = root / f"{label}.json"
            build_options = []
            text = "ро́с · о́ ó" if label == "fraunces-variable" else "ро́ о́ ó"
            if source == variable:
                display = run_json("mark-hint", source, "о", "o", "U+0301", "--axis", "opsz=144")
                if display["о"]["U+0301"] != [459, 0]:
                    raise ValueError("The mark hint must use the selected source outline.")
                hint["о"]["U+0301"] = {
                    "default": expected,
                    "masters": [{"location": {"opsz": 144}, "position": display["о"]["U+0301"]},
                                {"location": {"wght": 100}, "position": [484, 30]}],
                }
                run("copy", source, patches, "с", "c")
                kern = root / f"{label}-kern.json"
                kern.write_text('[["ро",{"default":-10,"masters":[{"location":{"wght":100},"adjustment":-35}]}]]',
                                encoding="utf-8")
                build_options = ["--kerning", kern]
            recipe.write_text(json.dumps(hint, ensure_ascii=False), encoding="utf-8")
            run_json("build", source, patches, before, "--family", "Mark Trial", *build_options)
            built = run_json("build", source, patches, after, "--family", "Mark Trial",
                             *build_options, "--mark-positions", recipe)
            command = ["check", source, after, "--chars", "ор", "--glyphs", patches, "--control-text", "ó á",
                       *build_options, "--mark-positions", recipe]
            checked = run_json(*command)
            if built["mark_positions"] != {"о": 1} or checked["mark_positions"] != built["mark_positions"]:
                raise ValueError(f"{label}: build and check must report the attached mark.")
            run("preview", after, output / f"{label}-mark-positions.html", "--before", before,
                "--text", text, "--size", "32", "--size", "72")
            after.write_bytes(before.read_bytes())
            rejected = run(*command, capture=True)
            if rejected.returncode != 1 or "GPOS does not match" not in rejected.stdout:
                raise ValueError(f"{label}: check accepted a build that omitted the authored mark positions.")

        recipe.write_text('{"о":{"U+0302":[66,0]}}', encoding="utf-8")
        previous = after.read_bytes()
        rejected = subprocess.run(
            [sys.executable, CLI, "build", source, patches, after, "--family", "Mark Trial",
             "--mark-positions", recipe], capture_output=True, text=True,
        )
        if (rejected.returncode != 2 or "must be a combining mark" not in rejected.stderr
                or after.read_bytes() != previous):
            raise ValueError("A recipe with a missing combining mark must leave the previous output intact.")

        project = HERE / "fraunces"
        static, before, after = (root / f"{name}.ttf" for name in ("static", "hinted", "selected"))
        run_json("freeze", variable, static, "--axis", "opsz=36", "--axis", "wght=400",
                 "--axis", "SOFT=25", "--axis", "WONK=0")
        hint = run_json("mark-hint", static, "я", "a", "U+0301")
        hint.update(run_json("mark-hint", static, "о", "o", "U+0301"))
        if hint != {"я": {"U+0301": [429, 0]}, "о": {"U+0301": [473, 0]}}:
            raise ValueError("The fixed Fraunces hints must match the independent trial's starting values.")
        initial = root / "hint.json"
        initial.write_text(json.dumps(hint, ensure_ascii=False), encoding="utf-8")
        selected = project / "mark-positions.json"
        for path, recipe in ((before, initial), (after, selected)):
            run_json("build", static, project / "glyphs", path, "--family", "Fraunces Mark Trial",
                     "--kerning", project / "kerning.json", "--mark-positions", recipe)
        verify_cyrillic(static, after, output / "fraunces-authored-mark-check.json", "яо",
                        "--glyphs", project / "glyphs", "--kerning", project / "kerning.json",
                        "--mark-positions", selected)
        run("preview", after, output / "fraunces-authored-mark-positions.html", "--before", before,
            "--text", "я́р  боя́ре  орео́л", "--text", "á é ó", "--size", "18", "--size", "32", "--size", "72")

        for file in ("PTSerif-Italic.ttf", "SourceSerif4-Regular.otf"):
            source = fixture(file)
            patches, after = root / source.stem, root / f"extended{source.suffix}"
            run("copy", source, patches, "ԛ", "q")
            recipe = root / "extension.json"
            recipe.write_text('{"ԛ":{"U+0301":[450,30]}}', encoding="utf-8")
            run_json("build", source, patches, after, "--family", "Mark Trial", "--mark-positions", recipe)
            run_json("check", source, after, "--chars", "ԛ", "--glyphs", patches, "--mark-positions", recipe,
                     "--control-text", "о́блако ве́тер ó á")


def mark_trial_on_fixtures(output):
    with TemporaryDirectory() as work:
        root = Path(work)
        variable = fixture("Fraunces.ttf")
        static = root / "static.ttf"
        run_json("freeze", variable, static, "--axis", "opsz=36", "--axis", "wght=400",
                 "--axis", "SOFT=25", "--axis", "WONK=0")
        project = HERE / "fraunces"
        patches = project / "glyphs"
        baseline, override = root / "hint.json", root / "lower.json"
        baseline.write_text('{"я":{"U+0301":[429,0]},"о":{"U+0301":[473,0]}}', encoding="utf-8")
        override.write_text('{"я":{"U+0301":[370,-120]}}', encoding="utf-8")
        proof = output / "fraunces-mark-trial.html"
        options = ["--mark-positions", baseline, "--target", "я", "U+0301",
                   "--kerning", project / "kerning.json", "--recipes", output / "fraunces-mark-trial-recipes",
                   "--text", "я́р", "--text", "боя́ре", "--size", "18", "--size", "72"]
        command = ["mark-trial", static, patches, proof, *options, "--delta", "-29", "-20",
                   "--variant", f"Ниже={override}"]
        report = run_json(*command)
        rows = [item["sizes"]["72"]["marks"]["я́"] for item in report["variants"]]
        if [row["position"] for row in rows] != [[429, 0], [400, -20], [370, -120]]:
            raise ValueError("Both ways of supplying variants must change the positions shaped at runtime.")
        if ([row["vertical_bounds_gap_px"] for row in rows] != [4.07, 3.35, -0.25]
                or any(row["advance"] != [0, 0] for row in rows)):
            raise ValueError("Lowering an attached mark should close the outline gap without increasing advance.")
        selected = Path(report["variants"][1]["recipe"])
        if json.loads(selected.read_text(encoding="utf-8")) != json.loads(
                (project / "mark-positions.json").read_text(encoding="utf-8")):
            raise ValueError("The chosen recipe must reproduce the selected adjustment and keep the other mark.")
        rebuilt = root / "selected.ttf"
        run_json("build", static, patches, rebuilt, "--family", "Mark Trial",
                 "--kerning", project / "kerning.json", "--mark-positions", selected)
        run_json("check", static, rebuilt, "--chars", "оя", "--glyphs", patches,
                 "--kerning", project / "kerning.json", "--mark-positions", selected)

        stable_files = (proof, proof.with_suffix(".json"), selected, baseline)
        previous = [path.read_bytes() for path in stable_files]
        override.write_text('{"о":{"U+0301":[310,30]}}', encoding="utf-8")
        rejected = subprocess.run([sys.executable, CLI, *command], capture_output=True, text=True)
        if (rejected.returncode != 2 or "must be listed in --target" not in rejected.stderr
                or [path.read_bytes() for path in stable_files] != previous):
            raise ValueError("An override outside the selected marks must leave prior results and the baseline intact.")

        baseline.write_text('{"е":{"U+0308":[92,0]}}', encoding="utf-8")
        split = root / "composed.html"
        report = run_json("mark-trial", static, patches, split, "--mark-positions", baseline, "--target", "е", "U+0308",
                          "--delta", "200", "30", "--text", "ёл", "--size", "72")
        changed = report["variants"][1]["sizes"]["72"]["marks"]["ё"]
        markup = split.read_text(encoding="utf-8")
        if (changed["position"] != [292, 30] or not changed["forced_separation"]
                or "е\u034f̈</bdi>" not in markup or 'title="Нет в шрифте">\u034f' in markup):
            raise ValueError("A composed letter needs an extra specimen showing the separate movable mark.")
        data = json.loads(split.with_suffix(".json").read_text(encoding="utf-8"))
        scan = data["variants"][1]["sizes"]["72"]["word_contacts"]
        if scan["measured_marks"] or [item["reason"] for item in scan["unmeasured"]] != ["precomposed"]:
            raise ValueError("An artificial split must never count as a measurement in a naturally composed word.")

        copies = root / "variable"
        run("copy", variable, copies, "о", "o")
        baseline.write_text('{"о":{"U+0301":{"default":[478,0],'
                            '"masters":[{"location":{"opsz":144},"position":[459,32]}]}}}', encoding="utf-8")
        proof = output / "fraunces-optical-mark-trial.html"
        report = run_json("mark-trial", variable, copies, proof, "--mark-positions", baseline,
                          "--target", "о", "U+0301", "--delta", "30", "-12", "--size", "9", "--size", "144",
                          "--optical-size")
        changed = report["variants"][1]["sizes"]
        if [(changed[size]["location"]["opsz"], changed[size]["marks"]["о́"]["position"])
                for size in ("9", "144")] != [(9, [508, -12]), (144, [489, 20])]:
            raise ValueError("A delta must apply at both the default and selected optical-size master.")
        if 'font-size:144px;font-variation-settings:&quot;opsz&quot; 144,' not in proof.read_text(encoding="utf-8"):
            raise ValueError("The visual comparison and the shaping measurements must use the same optical size.")

        bodoni = fixture("BodoniModa-Italic.ttf")
        patches = root / "bodoni"
        for char, donor in zip("аорс", "aopc", strict=True):
            run("copy", bodoni, patches, char, donor)
        hints = run_json("mark-hint", bodoni, "а", "a", "U+0301")
        hints.update(run_json("mark-hint", bodoni, "о", "o", "U+0301"))
        baseline.write_text(json.dumps(hints, ensure_ascii=False), encoding="utf-8")
        override.write_text('{"а":{"U+0301":[-165,-580]}}', encoding="utf-8")
        proof = output / "bodoni-italic-mark-trial.html"
        report = run_json("mark-trial", bodoni, patches, proof, "--mark-positions", baseline,
                          "--target", "о", "U+0301", "--target", "а", "U+0301",
                          "--delta", "-65", "-20", "--delta", "100", "80", "--variant", f"Только а={override}",
                          "--text", "ро́с  ра́са", "--text", "роса́  оса́", "--size", "18", "--size", "72",
                          "--optical-size", "--recipes", output / "bodoni-italic-mark-trial-recipes")
        changed = report["variants"][1]["sizes"]["72"]["marks"]
        if [changed[cluster]["position"] for cluster in ("о́", "а́")] != [[-203, -600], [-165, -600]]:
            raise ValueError("Two selected italic letters must retain their different anchors under a shared shift.")
        final = report["variants"][3]
        changed = final["sizes"]["72"]["marks"]
        if [changed[cluster]["position"] for cluster in ("о́", "а́")] != [[-138, -580], [-165, -580]]:
            raise ValueError("An explicit variant for a single mark must keep the other target in the baseline.")
        scan = final["sizes"]["72"]["word_contacts"]
        if scan["measured_marks"] != 4 or scan["neighbor_overlaps"] or scan["unmeasured"]:
            raise ValueError("The chosen Bodoni marks should keep all four word contexts clear.")
        selected = Path(final["recipe"])
        run_json("build", bodoni, patches, rebuilt, "--family", "Mark Trial", "--mark-positions", selected)
        run_json("check", bodoni, rebuilt, "--chars", "аорс", "--glyphs", patches,
                 "--mark-positions", selected, "--control-text", "rós rása rosá osá")


def mark_contacts_in_words(output):
    with TemporaryDirectory() as work:
        root = Path(work)
        source = root / "static.ttf"
        run_json("freeze", fixture("Fraunces.ttf"), source, "--axis", "opsz=36", "--axis", "wght=400",
                 "--axis", "SOFT=25", "--axis", "WONK=0")
        baseline = root / "marks.json"
        baseline.write_text('{"о":{"U+0301":[1173,0]}}', encoding="utf-8")
        patches = HERE / "fraunces" / "glyphs"
        proof = output / "fraunces-word-mark-contacts.html"
        result = run_json("mark-trial", source, patches, proof, "--mark-positions", baseline,
                          "--target", "о", "U+0301", "--text", "ло́б бо́б ло́б",
                          "--delta", "-700", "0", "--delta", "-1650", "0", "--delta", "-700", "-180",
                          "--size", "24", "--size", "72", "--recipes", output / "fraunces-word-mark-recipes")
        report = json.loads(proof.with_suffix(".json").read_text(encoding="utf-8"))
        rows = [variant["sizes"]["72"] for variant in report["variants"]]
        scans = [row["word_contacts"] for row in rows]
        if [scan["measured_marks"] for scan in scans] != [2, 2, 2, 2]:
            raise ValueError("A repeated word must not inflate the number of measured mark contexts.")
        if [row["marks"]["о́"]["vertical_bounds_gap_px"] for row in rows[:3]] != [2.84, 2.84, 2.84]:
            raise ValueError("The first three layouts must have the same isolated vertical gap.")
        if [(scan["neighbor_overlaps"], scan["base_cluster_overlaps"], scan["new_neighbor_overlaps"],
             scan["resolved_neighbor_overlaps"]) for scan in scans] != [(2, 0, 0, 0), (0, 0, 0, 2), (1, 0, 1, 2), (0, 2, 0, 2)]:
            raise ValueError("The report must distinguish contacts on both sides and against the target's own glyph.")
        hit = scans[2]["contacts"][0]
        if ((hit["word"], hit["letter_index"], hit["other"], hit["relation"]) != ("бо́б", 1, "б", "left")
                or not hit["introduced"] or hit["max_overlap_px"] <= 0):
            raise ValueError("The new left contact must name the exact occurrence and neighbor.")
        phase = next(hit for hit in report["variants"][0]["sizes"]["24"]["word_contacts"]["contacts"]
                     if hit["word"] == "бо́б")
        if phase["overlap_px"] or not 0 < phase["overlap_fraction"] < 1:
            raise ValueError("A contact exposed by horizontal phase must be found even at zero default overlap.")
        markup = proof.read_text(encoding="utf-8")
        if 'л<b>о́</b>б' not in markup or 'class="contact-map"' not in markup:
            raise ValueError("A verified contact must have a highlighted word and a raster crop.")
        selected = Path(result["variants"][1]["recipe"])
        restored = root / "restored.ttf"
        run_json("build", source, patches, restored, "--family", "Mark Trial", "--mark-positions", selected)
        run_json("check", source, restored, "--chars", "лоб", "--glyphs", patches, "--mark-positions", selected)

        patches = root / "decomposed"
        for char, donor in zip("елка", "elka", strict=True):
            run("copy", source, patches, char, donor)
        baseline.write_text('{"е":{"U+0308":[92,0]}}', encoding="utf-8")
        proof = root / "decomposed.html"
        result = run_json("mark-trial", source, patches, proof, "--mark-positions", baseline,
                          "--target", "е", "U+0308", "--delta", "200", "30", "--text", "ёлка", "--size", "72")
        if (result["variants"][1]["sizes"]["72"]["word_contacts"]["measured_marks"] != 1
                or 'title="Нет в шрифте">ё' in proof.read_text(encoding="utf-8")):
            raise ValueError("A word shaped with a decomposed mark must be measured and shown without fallback.")


def mark_autosuggestion(output):
    with TemporaryDirectory() as work:
        root = Path(work)
        source = root / "fraunces.ttf"
        run_json("freeze", fixture("Fraunces.ttf"), source, "--axis", "opsz=36", "--axis", "wght=400",
                 "--axis", "SOFT=25", "--axis", "WONK=0")
        project = HERE / "fraunces"
        baseline = root / "marks.json"
        baseline.write_text('{"о":{"U+0301":[1173,0]},"я":{"U+0301":[400,-20]}}', encoding="utf-8")
        proof = output / "fraunces-autosuggest-marks.html"
        recipes = output / "fraunces-autosuggest-mark-recipes"
        args = ["mark-trial", source, project / "glyphs", proof, "--mark-positions", baseline,
                "--target", "о", "U+0301", "--target", "я", "U+0301", "--suggest",
                "--text", "ло́б бо́б я́р", "--holdout-text", "ро́ба о́ба", "--size", "24", "--size", "72"]
        report = run_json(*args, "--recipes", recipes)
        info = report["suggestion"]
        if (info["status"] != "improved" or info["shifts"] != {"о́": [-700, 0]}
                or info["donor_positions"]["о́"] != [473, 0]):
            raise ValueError("An exact copy should prefer its source placement when it resolves the overlaps.")
        for sample in ("training", "holdout"):
            if info[sample]["before"]["overlaps"] != 4 or info[sample]["after"]["overlaps"] != 0:
                raise ValueError("The chosen placement must remove the measured overlaps on both sets of words.")
        chosen = Path(info["recipe"])
        if json.loads(chosen.read_text(encoding="utf-8")) != json.loads(
                (project / "mark-positions.json").read_text(encoding="utf-8")):
            raise ValueError("The complete suggestion must preserve the untouched mark's position.")
        rebuilt = root / "selected.ttf"
        run_json("build", source, project / "glyphs", rebuilt, "--family", "Mark Trial", "--mark-positions", chosen)
        run_json("check", source, rebuilt, "--chars", "оя", "--glyphs", project / "glyphs", "--mark-positions", chosen)

        stable = proof.read_bytes(), proof.with_suffix(".json").read_bytes(), chosen.read_bytes()
        rejected = subprocess.run([sys.executable, CLI, *args, "--holdout-text", "я́р",
                                   "--recipes", recipes, "--suggest-radius", "-1", "3"],
                                  capture_output=True, text=True)
        if (rejected.returncode != 2 or "nonnegative horizontal and vertical radii" not in rejected.stderr
                or stable != (proof.read_bytes(), proof.with_suffix(".json").read_bytes(), chosen.read_bytes())):
            raise ValueError("An invalid search must leave the existing report and recipe intact.")

        no_change = root / "unchanged.html"
        report = run_json("mark-trial", source, project / "glyphs", no_change, "--mark-positions", chosen,
                          "--target", "о", "U+0301", "--suggest", "--text", "ло́б бо́б", "--size", "72")
        if report["suggestion"]["status"] != "unchanged" or report["suggestion"]["evaluated_variants"]:
            raise ValueError("A clean baseline should keep its original position without trying candidate shifts.")

        report = run_json("mark-trial", source, project / "glyphs", no_change, "--mark-positions", baseline,
                          "--target", "о", "U+0301", "--suggest", "--suggest-radius", "0", "1",
                          "--text", "ло́б бо́б", "--size", "72")
        if report["suggestion"]["status"] != "no_safe_shift" or len(report["variants"]) != 1:
            raise ValueError("When the allowed shifts cannot improve the layout, keep the baseline.")

        kern = root / "contact-kern.json"
        kern.write_text('[["бо",-1000]]', encoding="utf-8")
        args = ["mark-trial", source, project / "glyphs", output / "fraunces-mark-suggestion-guard.html",
                "--mark-positions", baseline, "--kerning", kern, "--target", "о", "U+0301",
                "--suggest", "--suggest-radius", "800", "0", "--text", "ло́б", "--size", "72"]
        training_only = run_json(*args)["suggestion"]
        guarded = run_json(*args, "--holdout-text", "бо́р")["suggestion"]
        if (training_only["shifts"] != {"о́": [-700, 0]} or guarded["shifts"] != {"о́": [-600, 0]}
                or guarded["holdout"]["rejected_variants"] < 1 or guarded["holdout"]["after"]["overlaps"]):
            raise ValueError("Holdout words must reject a new neighbor overlap and allow a better safe candidate.")

        source = fixture("Recursive.ttf")
        glyphs = root / "recursive"
        for char, donor in zip("оарс", "oapc", strict=True):
            run("copy", source, glyphs, char, donor)
        baseline.write_text('{"о":{"U+0301":{"default":[300,-130],'
                            '"masters":[{"location":{"wght":900},"position":[300,-110]}]}}}', encoding="utf-8")
        proof = output / "recursive-autosuggest-marks.html"
        report = run_json("mark-trial", source, glyphs, proof, "--mark-positions", baseline,
                          "--target", "о", "U+0301", "--suggest", "--suggest-radius", "0", "110",
                          "--text", "ро́с", "--holdout-text", "ро́са", "--axis", "wght=900",
                          "--size", "24", "--size", "72", "--recipes", output / "recursive-autosuggest-mark-recipes")
        info = report["suggestion"]
        if (info["status"] != "improved" or info["shifts"] != {"о́": [0, 110]}
                or {sample["location"]["wght"] for sample in info["samples"]} != {300, 900}
                or not info["training"]["before"]["overlaps"] or info["training"]["after"]["overlaps"]):
            raise ValueError("A vertical search must fix the authored variation at both sampled weights.")
        chosen = Path(info["recipe"])
        rule = json.loads(chosen.read_text(encoding="utf-8"))["о"]["U+0301"]
        if rule != {"default": [300, -20], "masters": [{"location": {"wght": 900}, "position": [300, 0]}]}:
            raise ValueError("The exported variable recipe must preserve the difference between masters.")
        run_json("build", source, glyphs, rebuilt, "--family", "Mark Trial", "--mark-positions", chosen)
        run_json("check", source, rebuilt, "--chars", "оарс", "--glyphs", glyphs, "--mark-positions", chosen)

        source = fixture("Fraunces.ttf")
        glyphs = root / "fraunces-variable"
        for char, donor in zip("орс", "opc", strict=True):
            run("copy", source, glyphs, char, donor)
        baseline.write_text('{"о":{"U+0301":[478,-180]}}', encoding="utf-8")
        report = run_json("mark-trial", source, glyphs, root / "optical.html", "--mark-positions", baseline,
                          "--target", "о", "U+0301", "--suggest", "--suggest-radius", "0", "220",
                          "--optical-size", "--text", "ро́с", "--size", "24", "--size", "72")
        info = report["suggestion"]
        samples = {(sample["size_px"], sample["location"]["opsz"]) for sample in info["samples"]}
        if samples != {(24, 9), (24, 24), (72, 9), (72, 72)} or info["training"]["after"]["overlaps"]:
            raise ValueError("Optical auto-suggestions must verify both rendered sizes and the actual default design location.")


def kerning_through_marks(output):
    def positioned(font, text, enabled):
        buffer = hb.Buffer()
        buffer.add_str(text)
        buffer.guess_segment_properties()
        hb.shape(font, buffer, {"kern": enabled})
        return [(glyph.codepoint, position.x_advance, position.x_offset, position.y_offset)
                for glyph, position in zip(buffer.glyph_infos, buffer.glyph_positions, strict=True)]

    def effect(font, text):
        return sum(row[1] for row in positioned(font, text, True)) - sum(row[1] for row in positioned(font, text, False))

    def anchor(font, text, enabled):
        base, mark, *_ = positioned(font, text, enabled)
        return base[1] + mark[2] - base[2], mark[3] - base[3]

    with TemporaryDirectory() as work:
        root = Path(work)
        frozen = root / "fraunces.ttf"
        run_json("freeze", fixture("Fraunces.ttf"), frozen, "--axis", "opsz=36", "--axis", "wght=400",
                 "--axis", "SOFT=25", "--axis", "WONK=0")
        for label, source, variable in (
            ("fraunces-ttf", frozen, False),
            ("fraunces-cff", fixture("Fraunces72ptSoft-Regular.otf"), False),
            ("recursive", fixture("Recursive.ttf"), True),
            ("lilita", fixture("LilitaOne-Regular.ttf"), False),
        ):
            patches = HERE / "fraunces" / "glyphs" if label == "fraunces-ttf" else root / label
            last = "б" if label == "fraunces-ttf" else "р"
            chars = "лобр" if label == "fraunces-ttf" else "лорс"
            if label != "fraunces-ttf":
                for char, donor in zip(chars, "lopc", strict=True):
                    run("copy", source, patches, char, donor)
            hint_options = []
            if label == "lilita":
                hint_options = ["--mark-donor", "U+00B4"]
                run("copy", source, patches, "U+0301", "U+00B4", "--width", "0")
            hint = run_json("mark-hint", source, "о", "o", "U+0301", *hint_options)
            if variable:
                hint["о"]["U+0324"] = [300, 0]
            recipe, kern = root / "marks.json", root / "kern.json"
            recipe.write_text(json.dumps(hint, ensure_ascii=False), encoding="utf-8")
            values = -100 if label == "fraunces-ttf" else -52
            locations = [({}, values)]
            if variable:
                values = {"default": -30, "masters": [{"location": {"wght": 900}, "adjustment": -80}]}
                locations = [({"wght": 300}, -30), ({"wght": 600}, -55), ({"wght": 900}, -80)]
            kern.write_text(json.dumps([["о" + last, values], ["ро", -21]], ensure_ascii=False), encoding="utf-8")
            before, after = (root / f"{label}-{state}{source.suffix}" for state in ("plain", "kern"))
            options = ["--family", "Mark Trial", "--mark-positions", recipe]
            run_json("build", source, patches, before, *options)
            run_json("build", source, patches, after, *options, "--kerning", kern)
            control = "q́o AV" if label != "lilita" else "ó AV"
            run_json("check", source, after, "--chars", chars, "--glyphs", patches,
                     "--mark-positions", recipe, "--kerning", kern, "--control-text", control)
            with TTFont(source) as source_font, TTFont(after) as result_font:
                tables = [font["GDEF"].table if "GDEF" in font else None for font in (source_font, result_font)]
                old_classes, new_classes = [getattr(getattr(table, "GlyphClassDef", None), "classDefs", {})
                                            for table in tables]
                if old_classes != new_classes:
                    raise ValueError(f"{label}: adding kerning must preserve the original GDEF glyph classes.")
            font = hb.Font(hb.Face(after.read_bytes()))
            original = hb.Font(hb.Face(source.read_bytes()))
            for coords, amount in locations:
                font.set_variations(coords)
                original.set_variations(coords)
                forms = ["о" + mark + last for mark in ("", "\u0301", "\u0301" * 2, "\u0301" * 8)]
                if variable:
                    forms += ["о\u0324\u0301" + last, "о" + "\u0301" * 12 + last]
                if any(effect(font, text) != amount for text in forms):
                    raise ValueError(f"{label} {coords}: intervening marks must preserve the pair adjustment.")
                accented = "о́" + last
                if (effect(font, "р" + accented) != amount - 21 or effect(font, "о´" + last)
                        or effect(font, "о́ " + last) or anchor(font, accented, True) != anchor(font, accented, False)):
                    raise ValueError(f"{label} {coords}: keep overlapping pairs, attachment and spacing signs intact.")
                if positioned(font, control, True) != positioned(original, control, True):
                    raise ValueError(f"{label} {coords}: original Latin shaping must remain unchanged.")
            if label == "fraunces-ttf":
                run("preview", after, output / "fraunces-accented-kerning.html", "--before", before,
                    "--text", "ло́б лоб", "--text", "о́б об", "--size", "24", "--size", "72")

        alphabet = "АБВГДЕЁЖЗИЙКЛМНОПРСТУФХЦЧШЩЪЫЬЭЮЯ"
        alphabet += alphabet.lower()
        patches = root / "dense"
        patches.mkdir()
        with TTFont(frozen) as font:
            width = font["hmtx"]["o"][0]
        for char in alphabet:
            suffix = f"{ord(char):04X}"
            (patches / f"U+{suffix}.glif").write_text(
                f'<glyph name="uni{suffix}" format="2"><advance width="{width}"/>'
                f'<unicode hex="{suffix}"/><outline><component base="o"/></outline></glyph>',
                encoding="utf-8",
            )
        pairs = [(first + last, index) for index, (first, last) in enumerate(product(alphabet, repeat=2), 1)]
        kern.write_text(json.dumps(pairs, ensure_ascii=False), encoding="utf-8")
        dense = root / "dense.ttf"
        run_json("build", frozen, patches, dense, "--family", "Dense Kerning Trial", "--kerning", kern)
        font = hb.Font(hb.Face(dense.read_bytes()))
        if any(effect(font, first + "\u0301" + last) != amount for (first, last), amount in pairs):
            raise ValueError("A dense pair list must compile and apply every marked adjustment.")


def donor_kerning_hints(output):
    def kern(face, text):
        advances = []
        for enabled in (False, True):
            buffer = hb.Buffer()
            buffer.add_str(text)
            buffer.guess_segment_properties()
            hb.shape(face, buffer, {"kern": enabled})
            advances.append(sum(position.x_advance for position in buffer.glyph_positions))
        return advances[1] - advances[0]

    with TemporaryDirectory() as work:
        root = Path(work)
        for name, letters, pairs, expectations in (
            ("DMSerifText-Regular.ttf", "АКОРТ", ("ТА", "АТ", "ОТ", "РА", "КК"),
             [({}, "ТА", "TA", -75), ({}, "АТ", "AT", -70), ({}, "ОТ", "OT", -15)]),
            ("Fraunces.ttf", "АВТ", ("ТА", "ВТ"),
             [({}, "ВТ", "BT", 0), ({"opsz": 144, "wght": 100}, "ВТ", "BT", -50),
              ({"opsz": 90, "wght": 225, "SOFT": 10}, "ТА", "TA", None)]),
            ("Fraunces72ptSoft-Regular.otf", "АТ", ("ТА",),
             [({}, "ТА", "TA", -75)]),
            ("YoungSerif-Regular.ttf", "АВЕКМНОРСТХ", (),
             [({}, "ТА", "TA", -120), ({}, "АТ", "AT", -120), ({}, "ЕТ", "ET", -110)]),
            ("Recursive.ttf", "АТ", ("ТА",),
             [({"MONO": 0.25, "wght": 620, "CASL": 0.3}, "ТА", "TA", -60),
              ({"MONO": 1.0}, "ТА", "TA", 0)]),
            ("BodoniModa-Italic.ttf", "АТ", ("ТА",),
             [({"opsz": 6}, "ТА", "TA", -80), ({"opsz": 48, "wght": 650}, "ТА", "TA", None)]),
            ("LobsterTwo-Regular.ttf", "АТх", ("ТА", "Ах"),
             [({}, "ТА", "TA", -107), ({}, "Ах", "Ax", None)]),
        ):
            source = fixture(name)
            patches = root / source.stem
            recipe = patches.with_suffix(".json")
            run("seed", source, patches, "--chars", letters)
            if name == "DMSerifText-Regular.ttf":
                run("copy", source, patches, "Х", "X", "--width", "900")
                pairs += ("ТХ",)
            report = run_json("kern-hint", source, patches, recipe,
                              *(option for pair in pairs for option in ("--pair", pair)))
            if name == "DMSerifText-Regular.ttf":
                if (report["pairs"]["ТХ"]["status"] != "no_exact_latin_copy"
                        or report["pairs"]["КК"]["status"] != "no_donor_kerning"):
                    raise ValueError(f"{name}: distinguish an edited advance from a donor with no adjustment.")
            if name == "LobsterTwo-Regular.ttf":
                if report["pairs"]["Ах"]["status"] != "donor_substitution":
                    raise ValueError(f"{name}: importing a substituted glyph's kerning would change the wrong pair.")
                empty = run_json("kern-hint", source, patches, root / "no-kerning.json", "--pair", "Ах")
                if empty["suggested"] or json.loads((root / "no-kerning.json").read_text(encoding="utf-8")):
                    raise ValueError(f"{name}: a rejected pair must yield an empty recipe.")
            baseline = root / f"baseline{source.suffix}"
            candidate = root / f"candidate{source.suffix}"
            run("build", source, patches, baseline, "--family", "Donor Kerning Baseline")
            run("build", source, patches, candidate, "--family", "Donor Kerning Trial", "--kerning", recipe)
            run("check", source, candidate, "--chars", letters, "--kerning", recipe)
            old, before, after = (hb.Font(hb.Face(path.read_bytes())) for path in (source, baseline, candidate))
            for location, target, donor, known in expectations:
                for face in (old, before, after):
                    face.set_variations(location)
                expected = kern(old, donor)
                if known is not None and expected != known:
                    raise ValueError(f"{name}: expected {known} from {donor} at {location}, got {expected}.")
                status = report["pairs"][target]["status"]
                actual = kern(after, target)
                if kern(before, target) or abs(actual - (0 if status != "suggested" else expected)) > 1:
                    raise ValueError(f"{name}: wrong applied kern for {target} at {location}: {actual} vs {expected}.")
                if target != "Ах" and status != "suggested":
                    raise ValueError(f"{name}: dropped a representable pair at {location}: {target}.")
            if name == "DMSerifText-Regular.ttf":
                proof = output / "dm-serif-donor-kerning.html"
                run("preview", candidate, proof, "--before", baseline, "--text", "АТАКА  ТАКТ",
                    "--text", "РОТА   РАК", "--text", "AT  АТ   TA  ТА", "--text", "OT  ОТ",
                    "--size", "24", "--size", "72")
                shutil.copyfile(recipe, proof.with_suffix(".json"))


def counter_form_trials(output):
    source = fixture("Onest.ttf")
    for path, first, last in (
        (source, 400, 720),
        (fixture("Comfortaa.ttf"), 400, 700),
        (fixture("SourceSerif4Variable-Roman.otf"), 400, 750),
    ):
        measurements = [
            run_json("inspect", path, "--chars", "OФЮoф", "--counter-geometry", "--axis", f"wght={weight}")
            ["counter_geometry"] for weight in (first, last)
        ]
        regular, bold = (m["glyphs"] for m in measurements)
        if not (len(regular["Ф"]) == len(bold["Ф"]) == len(regular["ф"]) == 2 and len(regular["Ю"]) == 1):
            raise ValueError(f"{path}: lost a counter on a native glyph.")
        if regular["O"][0]["rim"]["right"] >= bold["O"][0]["rim"]["right"]:
            raise ValueError(f"{path}: counter geometry does not follow the varying stroke.")
        if measurements[0]["references"] != {"Ф": "O", "Ю": "O", "ф": "o"}:
            raise ValueError(f"{path}: missing the proposed Latin comparison.")

    with TemporaryDirectory() as work:
        root = Path(work)
        original, base = root / "complete.ttf", root / "latin.ttf"
        run("freeze", source, original, "--axis", "wght=520")
        subprocess.run([sys.executable, HERE / "blind_trial.py", "prepare", base, "--source", original,
                        "--family", "Counter Geometry Trial"], check=True)
        source_row, = run_json("inspect", original, "--chars", "Ф")["glyphs"]
        run("draw", root / "drawing", "Ф", "--width", str(source_row["width"]), "--path", source_row["path_y_up"])
        base_geometry = run_json("inspect", base, "--target", "Ф", "--counter-geometry")["counter_geometry"]
        if base_geometry["missing"] != "Ф" or set(base_geometry["glyphs"]) != {"O"}:
            raise ValueError("A Latin-only font should supply the guide while the target remains unavailable.")
        run("seed", base, root / "drawing", "--chars", "АЕОР")
        generated = run_json("counter-variants", base, root / "drawing", "Ф", root / "counter-variants",
                             "--counter", "1", "--scale", "0.65,1", "--scale", "6,1")
        ready, rejected = generated["variants"]
        if ready["status"] != "ready" or rejected["status"] != "rejected" or "glif" in rejected:
            raise ValueError("A valid counter edit must survive while an exterior crossing is rejected.")
        joined = run_json("counter-variants", base, root / "drawing", "Ф", root / "both-counters",
                          "--counter", "1", "--counter", "2", "--scale", "1.1,1", "--scale", "1.7,1")
        if ([entry["status"] for entry in joined["variants"]] != ["ready", "rejected"]
                or "number of closed counters changed" not in joined["variants"][1]["reason"]):
            raise ValueError("Editing both counters must detect when they merge into one.")
        proof = output / "onest-counter-geometry.html"
        report = run_json("glyph-trial", base, root / "drawing", "Ф", proof,
                          "--variant", f"Узкий левый просвет={ready['glif']}",
                          "--text", "АФЕРА  ФОРА  ОФО", "--size", "24", "--size", "64")
        baseline, narrow = report["variants"]
        left_start, right_start = baseline["counter_geometry"]
        left_narrow, right_narrow = narrow["counter_geometry"]
        if (baseline["width"] != narrow["width"] or baseline["bounds"] != narrow["bounds"]
                or baseline["counters"] != narrow["counters"] or list(baseline["counters"].values()) != [2, 2]):
            raise ValueError("The controlled drawing changed facts that the old report could already see.")
        if (left_narrow["area"] >= 0.75 * left_start["area"] or right_start["bounds"] != right_narrow["bounds"]
                or right_start["area"] != right_narrow["area"] or right_start["rim"]["right"] != right_narrow["rim"]["right"]
                or right_narrow["rim"]["left"] <= right_start["rim"]["left"]
                or left_narrow["rim"]["right"] != right_narrow["rim"]["left"]
                or report["counter_reference"]["char"] != "O"):
            raise ValueError("The trial did not isolate the changed counter and account for the shared stroke.")
        if "Геометрия замкнутых просветов" not in proof.read_text(encoding="utf-8"):
            raise ValueError("The HTML trial is missing the new geometry.")


def aperture_form_trials(output):
    source = fixture("Onest.ttf")
    for path, first, last in (
        (source, 400, 900),
        (fixture("Exo2-Italic.ttf"), 400, 900),
        (fixture("SourceSerif4Variable-Roman.otf"), 400, 750),
        (fixture("Lora.ttf"), 400, 700),
    ):
        measurements = [
            run_json("inspect", path, "--chars", "CСЭЗзФ", "--aperture-geometry", "--axis", f"wght={weight}")
            ["aperture_geometry"] for weight in (first, last)
        ]
        regular, bold = (item["glyphs"] for item in measurements)
        if regular["C"] != regular["С"] or regular["Э"]["side"] != "left":
            raise ValueError(f"{path}: lost identical Latin and Cyrillic drawings or the expected opening side.")
        if measurements[0]["unsupported"] != "Ф" or measurements[0]["references"] != dict(zip("СЭЗз", "CCCc")):
            raise ValueError(f"{path}: incorrect reference selection for side openings.")
        for char in "ЭЗз":
            normal, heavy = (item[char]["sections"][-1]["gaps"] for item in (regular, bold))
            if len(normal) != 2 or len(heavy) != 2 or normal[0]["height"] <= heavy[0]["height"]:
                raise ValueError(f"{path}: the two apertures should follow the actual thickness.")
        if path.name == "Lora.ttf":
            top, bottom = bold["Э"]["sections"][-1]["gaps"]
            upper_entry, lower_entry = (gap["best_entry"] for gap in (top, bottom))
            if (top["straight_entries"] or top["height"] < 200 or not upper_entry or not lower_entry
                    or upper_entry["angle_degrees"] <= 0 or lower_entry["angle_degrees"] >= 0
                    or not 27 < upper_entry["width"] < 35):
                raise ValueError("Lora must show an angled upper entrance and the opposite direction below it.")
            image = output / "lora-aperture-inspect.png"
            pictured = run_json("inspect", path, "--chars", "Э", "--aperture-geometry",
                                "--axis", f"wght={last}", "--png", image)
            with Image.open(image) as card:
                colors = {color for _, color in card.getcolors(card.width * card.height)}
            if (pictured["aperture_geometry"]["glyphs"]["Э"] != bold["Э"]
                    or pictured["aperture_image"] != str(image)
                    or (181, 221, 211) not in colors):
                raise ValueError("The PNG must highlight the measured entrance at the selected weight.")

    with TemporaryDirectory() as work:
        root = Path(work)
        original, base = root / "complete.ttf", root / "latin.ttf"
        run("freeze", source, original, "--axis", "wght=520")
        subprocess.run([sys.executable, HERE / "blind_trial.py", "prepare", base, "--source", original,
                        "--family", "Aperture Trial"], check=True)
        before = run_json("inspect", base, "--target", "Э", "--aperture-geometry")["aperture_geometry"]
        if before["missing"] != "Э" or set(before["glyphs"]) != {"C"}:
            raise ValueError("An absent target should still receive a Latin guide.")
        closed = root / "closed.ttf"
        run("copy", base, root / "closed", "С", "O")
        run("build", base, root / "closed", closed, "--family", "Closed Aperture Control")
        sections = run_json("inspect", closed, "--chars", "С", "--aperture-geometry"
                            )["aperture_geometry"]["glyphs"]["С"]["sections"]
        if not sections[-1]["gaps"] or any(gap["best_entry"] for section in sections for gap in section["gaps"]):
            raise ValueError("A closed bowl must not produce an entrance at any angle.")
        words = ("ЭТО  ЭПОС  ЭРА", "ПОЭТ  ЭТАП  ЭХО")
        chars = "".join(sorted(set("".join(words)) - {" "}))
        drawing = root / "drawing"
        for row in run_json("inspect", original, "--chars", chars)["glyphs"]:
            run("draw", drawing, row["char"], "--width", str(row["width"]), "--path", row["path_y_up"])
        glif = drawing / "U+042D.glif"
        original_glif = glif.read_bytes()
        points = run_json("outline-variants", glif)
        moves = [{"at": [contour["index"], point["index"]], "from": point["position"], "by": [0, -70]}
                 for contour in points["contours"] for point in contour["points"]
                 if point["position"][0] < 170 and 490 <= point["position"][1] <= 530]
        recipe = root / "outline-edits.json"
        label = "Удлинённый верхний штрих"
        recipe.write_text(json.dumps([{"name": label, "moves": moves}]), encoding="utf-8")
        variant, = run_json("outline-variants", glif, "--recipe", recipe, "--output", root / "narrow")["variants"]
        amended = run_json("outline-variants", variant["glif"])
        for move in variant["moves"]:
            contour, point = move["at"]
            points["contours"][contour]["points"][point]["position"] = move["to"]
        if points != amended or glif.read_bytes() != original_glif:
            raise ValueError("Moving the terminal must preserve other points, segment types and advance.")
        rejected = root / "rejected"
        recipe.write_text(json.dumps([{"name": label, "moves": moves},
                                      {"name": "Stale", "moves": [{**moves[0], "from": [0, 0]}]}]),
                          encoding="utf-8")
        failure = run("outline-variants", glif, "--recipe", recipe, "--output", rejected, capture=True)
        if failure.returncode != 2 or rejected.exists():
            raise ValueError("A stale point must reject the entire recipe before writing variants.")
        proof = output / "onest-aperture-geometry.html"
        report = run_json("glyph-trial", base, drawing, "Э", proof,
                          "--variant", f"{label}={variant['glif']}",
                          "--text", words[0], "--text", words[1], "--size", "24", "--size", "72")
        native, narrowed = report["variants"]
        upper, lower = native["aperture_geometry"]["sections"][-1]["gaps"]
        tight, unchanged = narrowed["aperture_geometry"]["sections"][-1]["gaps"]
        if (any(native[key] != narrowed[key] for key in ("width", "bounds", "counters"))
                or upper["height"] != tight["height"] or lower != unchanged
                or not tight["straight_entries"][0]["height"] < upper["straight_entries"][0]["height"] / 2
                or not tight["best_entry"]["width"] < upper["best_entry"]["width"]
                or report["aperture_reference"]["char"] != "C"):
            raise ValueError("The opening measurement should isolate the narrower entry at the upper terminal.")
        page = proof.read_text(encoding="utf-8")
        if (page.count('<details class="aperture-depth"') != 4
                or page.count('src="data:image/png;base64,') != 12
                or '<details class="aperture-depth" open><summary>Глубина 50%' not in page
                or "Ширина и угол лучшего прохода" not in page):
            raise ValueError("Each outline and reference should have a diagram at all four depths.")


def counter_editing_variants(output):
    with TemporaryDirectory() as work:
        root = Path(work)
        cff_source = fixture("Fraunces72ptSoft-Regular.otf")
        patches = root / "cff"
        run("copy", cff_source, patches, "Я", "R")
        cff = run_json("counter-variants", cff_source, patches, "Я", root / "cff-variants",
                       "--counter", "1", "--scale", "1.1,1")
        candidate, = cff["variants"]
        if not cff["decomposed_components"] or candidate["status"] != "ready":
            raise ValueError("A static component with an independent counter must remain editable.")
        final = root / "final.otf"
        run("build", cff_source, Path(candidate["glif"]).parent, final, "--family", "Counter CFF Trial")
        run("check", cff_source, final, "--chars", "Я", "--glyphs", Path(candidate["glif"]).parent)

        for name, lighter, heavier in (("Onest.ttf", 150, 780), ("SourceSerif4Variable-Roman.otf", 220, 770)):
            source = fixture(name)
            char = "Ю" if source.suffix == ".otf" else "Ф"
            job = root / source.stem
            job.mkdir()
            base = job / ("latin" + source.suffix)
            subprocess.run([sys.executable, HERE / "blind_trial.py", "prepare", base, "--source", source,
                            "--family", "Counter Variant Variable Trial"], check=True)
            entries = []
            if source.suffix == ".otf":
                default, = run_json("inspect", source, "--chars", char, "--axis", "wght=400")["glyphs"]
            for directory, weight in (("drawing", 400), ("lighter", lighter), ("heavier", heavier)):
                if source.suffix == ".otf":
                    scale = {"drawing": 1, "lighter": 0.96, "heavier": 1.05}[directory]
                    pen = SVGPathPen(None)
                    parse_path(default["path_y_up"], TransformPen(pen, (scale, 0, 0, 1, 0, 0)))
                    path, width = pen.getCommands(), default["width"] * scale
                else:
                    data, = run_json("inspect", source, "--chars", char, "--axis", f"wght={weight}")["glyphs"]
                    path, width = data["path_y_up"], data["width"]
                run("draw", job / directory, char, "--width", str(round(width)), "--path", path)
                if directory != "drawing":
                    entries.append({"location": {"wght": weight}, "glyphs": directory})
            masters = job / "masters.json"
            masters.write_text(json.dumps(entries), encoding="utf-8")
            drawing = job / "drawing"
            report = run_json("counter-variants", base, drawing, char, job / "variants",
                              "--counter", "1", "--scale", "1.13,1", "--masters", masters)
            candidate, = report["variants"]
            checked = {location["wght"] for location in report["verified_locations"]}
            if candidate["status"] != "ready" or checked != {400, lighter, heavier, (400 + lighter)/2, (400 + heavier)/2}:
                raise ValueError(f"{name}: the variant must be valid at authored and intermediate locations.")
            trial = output / ("onest-counter-edit-variable.html" if name == "Onest.ttf" else
                              "source-serif-counter-edit-variable.html")
            result = run_json("glyph-trial", base, drawing, char, trial, "--masters", masters,
                              "--variant", f"Раскрыть просвет={candidate['glif']}",
                              "--variant-masters", f"Раскрыть просвет={candidate['masters']}",
                              "--axis", f"wght={(400 + heavier)/2}", "--text", f"O{char}O", "--size", "64")
            previous, amended = result["variants"]
            first, second = previous["counter_geometry"], amended["counter_geometry"]
            if (previous["width"] != amended["width"] or previous["bounds"] != amended["bounds"]
                    or not 1.10 * first[0]["width"] < second[0]["width"]
                    or [item["area"] for item in first[1:]] != [item["area"] for item in second[1:]]):
                raise ValueError(f"{name}: exported masters must reproduce the selected change in glyph-trial.")

        joined = root / "joined"
        run("draw", joined, "В", "--width", "700",
            "--path", "M100 0H620V130H100Z M100 500H620V620H100Z M100 0H240V620H100Z M480 0H620V620H480Z")
        joined_report = run_json("counter-variants", cff_source, joined, "В", root / "joined-variants",
                                 "--counter", "1", "--scale", "1.05,1", "--scale", "5,1")
        if (not joined_report["overlapping_strokes"]
                or [item["status"] for item in joined_report["variants"]] != ["ready", "rejected"]):
            raise ValueError("A counter made by overlapping contours must be editable within its exterior.")


def overlapping_counter_trials(output):
    with TemporaryDirectory() as work:
        root = Path(work)
        source_serif = fixture("SourceSerif4Variable-Roman.otf")
        for label, source, axes, char, scales in (
            ("source-serif", source_serif, ("wght=400", "opsz=20"), "Ф", ("1.12,1.04", "0.88,0.96")),
            ("commissioner", fixture("Commissioner.ttf"), ("wght=530", "FLAR=35"), "Ф", ("1.12,1.04", "0.88,0.96")),
            ("lora", fixture("Lora.ttf"), ("wght=570",), "ф", ("1.12,1.05", "0.90,0.96")),
        ):
            job = root / label
            job.mkdir()
            frozen, base = (job / f"{stem}{source.suffix}" for stem in ("frozen", "latin"))
            run("freeze", source, frozen, *(arg for axis in axes for arg in ("--axis", axis)))
            subprocess.run([sys.executable, HERE / "blind_trial.py", "prepare", base, "--source", frozen,
                            "--family", "Overlapping Counter Study"], check=True)
            data, = run_json("inspect", frozen, "--chars", char)["glyphs"]
            patches = job / "drawing"
            run("draw", patches, char, "--width", str(data["width"]), "--path", data["path_y_up"])
            report = run_json("counter-variants", base, patches, char, job / "variants",
                              "--counter", "1", "--scale", scales[0], "--scale", scales[1], "--scale", "3,1")
            options = report["variants"]
            if not report["overlapping_strokes"] or [item["status"] for item in options] != ["ready", "ready", "rejected"]:
                raise ValueError(f"{label}: expected safe enlargement and shrinking and an unsafe exterior crossing.")
            trial = output / f"{label}-overlapping-counter.html"
            word = "OФO" if char.isupper() else "oфo"
            comparison = run_json("glyph-trial", base, patches, char, trial,
                                  "--variant", f"Шире={options[0]['glif']}", "--variant", f"Уже={options[1]['glif']}",
                                  "--text", word, "--size", "24", "--size", "72")
            baseline, wide, narrow = comparison["variants"]
            if not (narrow["counter_geometry"][0]["width"] < baseline["counter_geometry"][0]["width"]
                    < wide["counter_geometry"][0]["width"]):
                raise ValueError(f"{label}: the generated drawings must change the intended counter width.")
            selected = Path(options[1]["glif"]).parent
            final = job / f"after{source.suffix}"
            run("build", base, selected, final, "--family", "Overlapping Counter Trial")
            run("check", base, final, "--glyphs", selected, "--chars", char)

        variable = root / "variable"
        variable.mkdir()
        base = variable / "latin.otf"
        subprocess.run([sys.executable, HERE / "blind_trial.py", "prepare", base, "--source", source_serif,
                        "--family", "Variable Counter Study"], check=True)
        data, = run_json("inspect", source_serif, "--chars", "Ф", "--axis", "wght=400", "--axis", "opsz=20")["glyphs"]
        rows = []
        for directory, weight, scale in (
            ("drawing", 400, 1), ("light", 250, 0.95), ("middle", 575, 1.025), ("heavy", 750, 1.05)
        ):
            pen = SVGPathPen(None)
            parse_path(data["path_y_up"], TransformPen(pen, (scale, 0, 0, 1, 0, 0)))
            run("draw", variable / directory, "Ф", "--width", str(round(data["width"] * scale)), "--path", pen.getCommands())
            if directory != "drawing":
                rows.append({"location": {"wght": weight}, "glyphs": directory})
        masters = variable / "masters.json"
        masters.write_text(json.dumps(rows), encoding="utf-8")
        report = run_json("counter-variants", base, variable / "drawing", "Ф", variable / "variants",
                          "--counter", "1", "--scale", "1.09,1.005", "--scale", "0.91,0.97", "--masters", masters)
        wide, narrow = report["variants"]
        weights = {point["wght"] for point in report["verified_locations"]}
        if (not report["overlapping_strokes"] or [wide["status"], narrow["status"]] != ["ready", "ready"]
                or weights != {250, 325, 400, 487.5, 575, 662.5, 750}):
            raise ValueError("Compatible overlay masters must pass at the authored and intermediate weights.")
        comparison = run_json("glyph-trial", base, variable / "drawing", "Ф",
                              output / "source-serif-overlapping-counter-variable.html",
                              "--masters", masters, "--variant", f"Шире={wide['glif']}",
                              "--variant-masters", f"Шире={wide['masters']}", "--variant", f"Уже={narrow['glif']}",
                              "--variant-masters", f"Уже={narrow['masters']}", "--axis", "wght=662.5", "--size", "72")
        initial, wider, narrower = (row["counter_geometry"][0]["width"] for row in comparison["variants"])
        if narrower >= 0.95 * initial or wider <= 1.05 * initial:
            raise ValueError("Re-exported overlay masters must still interpolate the intended widths.")


def subdivided_counter_masters(output):
    from types import SimpleNamespace

    from fontTools.pens.recordingPen import DecomposingRecordingPointPen
    from fontTools.ufoLib.glifLib import writeGlyphToString

    with TemporaryDirectory() as work:
        for label, char, weights, probe in (
            ("Commissioner", "Ф", (100, 400, 650), 462.5),
            ("Lora", "ф", (400, 550, 700), 587.5),
        ):
            source = fixture(f"{label}.ttf")
            job = Path(work) / label
            job.mkdir()
            base = job / "latin.ttf"
            subprocess.run([sys.executable, HERE / "blind_trial.py", "prepare", base, "--source", source,
                            "--family", "Counter Subdivision Study"], check=True)
            rows = []
            number = ord(char)
            with TTFont(source) as font:
                for index, weight in enumerate(weights):
                    glyphs = font.getGlyphSet(location={"wght": weight})
                    glyph = glyphs[font.getBestCmap()[number]]
                    recording = DecomposingRecordingPointPen(glyphs)
                    glyph.drawPoints(recording)
                    directory = job / ("drawing" if index == 0 else f"weight-{weight}")
                    directory.mkdir()
                    data = SimpleNamespace(width=otRound(glyph.width), unicodes=[number])
                    text = writeGlyphToString(f"uni{number:04X}", data, recording.replay)
                    (directory / f"U+{number:04X}.glif").write_text(text, encoding="utf-8")
                    if index:
                        rows.append({"location": {"wght": weight}, "glyphs": directory.name})
            masters = job / "masters.json"
            masters.write_text(json.dumps(rows), encoding="utf-8")
            drawing = job / "drawing"
            scales = ["--scale", "0.91,0.97", "--scale", "1.09,1.005"]
            if label == "Lora":
                scales.extend(("--scale", "1.04,0.98"))
            report = run_json("counter-variants", base, drawing, char, job / "variants",
                              "--counter", "1", *scales, "--masters", masters)
            narrow, wide, *_ = report["variants"]
            if (any(variant["status"] != "ready" for variant in report["variants"]) or not report["overlapping_strokes"]
                    or probe not in {location["wght"] for location in report["verified_locations"]}):
                raise ValueError(f"{label}: the generated overlays must interpolate through the later master interval.")
            if any(variant.get("master_subdivision") and variant["detail_ppem"] < 2048 for variant in report["variants"]):
                raise ValueError(f"{label}: a subdivided overlay must pass the detailed raster check.")
            trial = output / f"{label.lower()}-subdivided-counters.html"
            comparison = run_json("glyph-trial", base, drawing, char, trial, "--masters", masters,
                                  "--variant", f"Уже={narrow['glif']}", "--variant-masters", f"Уже={narrow['masters']}",
                                  "--variant", f"Шире={wide['glif']}", "--variant-masters", f"Шире={wide['masters']}",
                                  "--axis", f"wght={probe}", "--text", "OФO" if char.isupper() else "oфo", "--size", "72")
            original, tighter, looser = (row["counter_geometry"] for row in comparison["variants"])
            if (not tighter[0]["width"] < original[0]["width"] < looser[0]["width"]
                    or tighter[1]["area"] != original[1]["area"] or looser[1]["area"] != original[1]["area"]):
                raise ValueError(f"{label}: re-export changed the unselected counter or lost the requested scale.")
            candidate = job / "after.ttf"
            glyphs = Path(narrow["glif"]).parent
            run("build", base, glyphs, candidate, "--masters", narrow["masters"], "--family", "Counter Subdivision Trial")
            run("check", base, candidate, "--chars", char, "--glyphs", glyphs, "--masters", narrow["masters"])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--large", action="store_true", help="Also test the Noto CJK collection and Source Han Sans CID.")
    args = parser.parse_args()
    output = HERE / "output" / "matrix"
    output.mkdir(parents=True, exist_ok=True)
    fraunces_ttf(output)
    fraunces_otf(output)
    fraunces_web(output)
    work_directory_inputs(output)
    gowun_batang(output)
    first_kerning(output)
    source_serif_cff2(output)
    variable_cases(output)
    drawn_variable_ttf(output)
    drawn_variable_cff2(output)
    allo_variable_agent(output)
    allo_variable_kerning(output)
    allo_extend_partial(output)
    kalam_agent(output)
    kalam_slant_review(output)
    lobster_agent(output)
    shaped_proof(output)
    color_copies(output)
    svg_color_copies(output)
    svg_reference_exports(output)
    authored_svg(output)
    authored_color(output)
    authored_variable_color(output)
    color_spacing(output)
    svg_spacing(output)
    nabla_spacing_comparison(output)
    mixed_script_proof(output)
    all_pairs_proof(output)
    bearing_trials(output)
    reference_profiles(output)
    glyph_trials(output)
    optical_glyph_trial(output)
    axis_review_probes(output)
    axis_alternate_probes(output)
    drawn_axis_alternate_probe(output)
    axis_script_probe(output)
    outline_reviews(output)
    outline_thickness_reviews(output)
    dm_serif_stem_agent(output)
    specimen_selection(output)
    existing_component_name(output)
    latin_spacing_references(output)
    kerning_trials(output)
    seed_glyphs(output)
    source_raster_diagnostics_probe(output)
    blind_source_raster_gate(output)
    vollkorn_blind_agent(output)
    specimen_from_proof(output)
    field_or_kerning_trials(output)
    phase_occurrence_proofs(output)
    literata_size_sweep(output)
    optical_size_proof(output)
    optical_kerning_trial(output)
    golos_word_gaps(output)
    mark_anchor_inheritance(output)
    authored_mark_positions(output)
    mark_trial_on_fixtures(output)
    mark_contacts_in_words(output)
    mark_autosuggestion(output)
    kerning_through_marks(output)
    donor_kerning_hints(output)
    counter_form_trials(output)
    aperture_form_trials(output)
    counter_editing_variants(output)
    overlapping_counter_trials(output)
    subdivided_counter_masters(output)
    run("proof", fixture("SourceSerif4-Regular.otf"), output / "source-serif-proof.html",
        "--text", "Однажды ночью шёл дождь. Жёлтый фонарь.", "--text", "office AVATAR")
    if not json.loads((output / "source-serif-proof.json").read_text(encoding="utf-8"))["pairs"]:
        raise ValueError("The Source Serif CFF proof did not produce any pairs.")
    if args.large:
        allo_variable_spacing_agent(output)
        noto_collection(output)
        source_han_cid(output)
    print("All pinned typeface checks passed.")


if __name__ == "__main__":
    main()
