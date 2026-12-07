"""Reproduce the Allo Cyrillic trial from its pinned upstream release."""

import hashlib
import io
import shutil
import subprocess
import sys
import urllib.request
import zipfile
from pathlib import Path


HERE = Path(__file__).resolve().parent
CLI = HERE.parent / "font_extend_cli.py"
RELEASE = "https://github.com/joshpuckett/allo/releases/download/v1.1.1/Allo-1.1.1.zip"
FONT_MEMBER = "Allo-1.1.1/fonts/variable/AlloVariable.ttf"
FONT_SHA256 = "9ae1056c90ecf22e0b59a4f39d2f7fa767b68e605843fafcec508d0b367f279b"
SPECIMEN = (
    "ШРИФТ · СЪЁМКА · ЮЛИЯ · ЧАЩА\n"
    "Съешь ещё этих мягких французских булок,\n"
    "да выпей чаю.\n"
    "Polaroid Studio — Шрифт для вывески."
)
ALPHABET = (
    "АБВГДЕЁЖЗИЙКЛМНОП\n"
    "РСТУФХЦЧШЩЪЫЬЭЮЯ\n"
    "абвгдеёжзийклмноп\n"
    "рстуфхцчшщъыьэюя"
)


def source_font():
    path = HERE / "input" / "AlloVariable.ttf"
    if path.exists():
        data = path.read_bytes()
    else:
        with urllib.request.urlopen(RELEASE, timeout=60) as response:
            archive = response.read()
        with zipfile.ZipFile(io.BytesIO(archive)) as bundle:
            data = bundle.read(FONT_MEMBER)
    if hashlib.sha256(data).hexdigest() != FONT_SHA256:
        raise ValueError(f"{path}: does not match the Allo 1.1.1 release checksum.")
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    return path


def run(*arguments, capture=False):
    return subprocess.run(
        [sys.executable, CLI, *arguments],
        check=not capture, stdout=subprocess.PIPE if capture else None,
        text=True, encoding="utf-8",
    )


def main():
    source = source_font()
    static = HERE / "input" / "Allo-Regular.ttf"
    output = HERE / "output"
    trial = output / "Allo-Cyrillic-Trial.ttf"
    kerning = HERE / "kerning.json"
    run("freeze", source, static, "--axis", "opsz=14", "--axis", "wght=400", "--axis", "ROND=50")
    run("build", static, HERE / "glyphs", trial, "--family", "Cyrillic Trial", "--kerning", kerning)
    result = run("check", static, trial, "--kerning", kerning, capture=True)
    (output / "coverage.json").write_text(result.stdout, encoding="utf-8")
    print(result.stdout.strip(), flush=True)
    result.check_returncode()
    shutil.copyfile(HERE / "OFL.txt", trial.with_suffix(".OFL.txt"))
    run("preview", trial, output / "specimen.png", "--text", SPECIMEN, "--size", "46", "--size", "20")
    run("preview", trial, output / "specimen.html", "--text", SPECIMEN, "--text", ALPHABET,
        "--size", "18", "--size", "36", "--size", "64")


if __name__ == "__main__":
    main()
