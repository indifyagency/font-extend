"""Build an offline Font Extend download from a committed checkout."""

import argparse
import hashlib
from io import BytesIO
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tarfile
from tempfile import TemporaryDirectory
from urllib.request import urlretrieve
import zipfile

from run import CLI, source_font


ROOT = CLI.parent
PYTHON_RELEASE = "https://github.com/astral-sh/python-build-standalone/releases/download/20260929"
PYTHON_BUILD_SOURCE = (
    "https://codeload.github.com/astral-sh/python-build-standalone/tar.gz/b498734a5791d0e6786695a226fd398a41c6f7f6",
    "15c1d82ae8c22a4d0df89404927726f3f4ebdd56ac4d4a0716979ae79566e2b3",
)
TARGETS = {
    "linux-x86_64": ("x86_64-unknown-linux-gnu", "c552deaf9ed0e678dee4ccc760d6dcd7cab33f1bd43e8037123b4a4db8508e14",
                     None),
    "windows-x86_64": ("x86_64-pc-windows-msvc", "d11d0d4b4fefa5df09e925dbd37600457f5488a9712a82f3f0dd1ff9431c2ccf",
                       "win_amd64"),
    "macos-arm64": ("aarch64-apple-darwin", "d66c67f16148c7454b1509c32747175f7669c8b8e105b97b92a0000d66af6e6e",
                    "macosx_11_0_arm64"),
    "macos-x86_64": ("x86_64-apple-darwin", "73b503a2d3f47f0601265d7936744b77dc4ee75d2a3e88a470594a014dcf6822",
                     "macosx_11_0_x86_64"),
}
FREETYPE_LICENSE = "https://raw.githubusercontent.com/freetype/freetype/VER-2-13-2/docs/FTL.TXT"
FREETYPE_LICENSE_SHA256 = "08c135755dd589039470f1fdbb400daaabaaa50d0b366d19cebff4d22986baa1"
FRIBIDI_SOURCE = (
    "https://github.com/fribidi/fribidi/releases/download/v1.0.18/fribidi-1.0.18.tar.xz",
    "1de5e8073d035388b71d0b2d452b1da1f8caeea8a7702997b401fe1b6250727f",
)
FRIBIDI_MSYS2_RECIPE = (
    "https://raw.githubusercontent.com/msys2/MINGW-packages/594c8790b1c8ce07adf6fc46c213b48d307c7d28/"
    "mingw-w64-fribidi/PKGBUILD",
    "bc0ae39061fa2fb8d82e9faafb51f21375769aa1f6630bb6a2f20ebe5550e713",
)
FRIBIDI = {
    "windows-x86_64": (
        "https://mirror.msys2.org/mingw/ucrt64/mingw-w64-ucrt-x86_64-fribidi-1.0.18-1-any.pkg.tar.zst",
        "4837d3626349c617aaa2db3d116f9b7ea208b11644f507a6a83eab36bb3ac920",
    ),
    "macos-arm64": (
        "https://conda.anaconda.org/conda-forge/osx-arm64/fribidi-1.0.18-hb001647_0.conda",
        "0eb7cf0378cfd45c4729e2eedd896bc1fab01872d1ed204d6ea8bbf853a0138d",
    ),
    "macos-x86_64": (
        "https://conda.anaconda.org/conda-forge/osx-64/fribidi-1.0.18-hd115831_0.conda",
        "68d20cc00d624e784b97a7b02fbcb640cfaa0d2ebd9a505174f1c22ae218b5f6",
    ),
}


def download(url, sha256, target):
    urlretrieve(url, target)
    with target.open("rb") as stream:
        if hashlib.file_digest(stream, "sha256").hexdigest() != sha256:
            raise ValueError(f"{target.name} does not match its pinned checksum.")


def copy_zstd_members(data, members):
    tar_bytes = subprocess.run(["zstd", "-dc"], input=data, capture_output=True, check=True).stdout
    with tarfile.open(fileobj=BytesIO(tar_bytes)) as archive:
        for name, destination in members.items():
            with archive.extractfile(name) as member:
                destination.write_bytes(member.read())


def copy_python_build_licenses(work, destination):
    # The install-only Python archive omits the licenses of some linked dependencies.
    source = work / "python-build-source.tar.gz"
    download(*PYTHON_BUILD_SOURCE, source)
    destination.mkdir()
    with tarfile.open(source) as archive:
        for member in archive.getmembers():
            path = Path(member.name)
            if len(path.parts) == 2 and path.name.startswith("LICENSE") and member.isfile():
                with archive.extractfile(member) as license_file:
                    (destination / path.name).write_bytes(license_file.read())


def install_fribidi(work, runtime, licenses, target):
    # Pillow links RAQM into its wheels but loads FriBiDi dynamically on these platforms.
    payload = work / "fribidi"
    download(*FRIBIDI[target], payload)
    sources = licenses / "FriBiDi-source"
    sources.mkdir()
    download(*FRIBIDI_SOURCE, sources / "fribidi-1.0.18.tar.xz")
    if target == "windows-x86_64":
        copy_zstd_members(payload.read_bytes(), {
            "ucrt64/bin/libfribidi-0.dll": runtime / "libfribidi-0.dll",
            "ucrt64/share/licenses/fribidi/COPYING": licenses / "FriBiDi.txt",
        })
        download(*FRIBIDI_MSYS2_RECIPE, sources / "PKGBUILD")
    else:
        with zipfile.ZipFile(payload) as package:
            library = next(name for name in package.namelist() if name.startswith("pkg-"))
            info = next(name for name in package.namelist() if name.startswith("info-"))
            # Pillow's macOS loader looks for the unversioned filename.
            copy_zstd_members(package.read(library), {"lib/libfribidi.0.dylib": runtime / "lib/libfribidi.dylib"})
            recipe = ("meta.yaml", "build.sh", "conda_build_config.yaml", "recipe-scripts-license.txt")
            copy_zstd_members(package.read(info), {
                "info/licenses/COPYING": licenses / "FriBiDi.txt",
                **{f"info/recipe/{name}": sources / name for name in recipe},
            })


def build(output, ref, target):
    if target == "linux-x86_64" and (sys.platform != "linux" or os.uname().machine != "x86_64"):
        raise ValueError("Build this Linux x86_64 distribution on Linux x86_64.")
    triple, sha256, wheel_platform = TARGETS[target]
    windows = target == "windows-x86_64"
    python_url = f"{PYTHON_RELEASE}/cpython-3.13.15%2B20260929-{triple}-install_only_stripped.tar.gz"
    output.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix="font-extend-build-", dir=output.parent) as temp:
        work = Path(temp)
        project = work / "font-extend"
        project.mkdir()
        tracked = work / "source.tar"
        with tracked.open("wb") as stream:
            subprocess.run(["git", "archive", ref], cwd=ROOT, stdout=stream, check=True)
        with tarfile.open(tracked) as archive:
            archive.extractall(project, filter="data")

        payload = work / "python.tar.gz"
        download(python_url, sha256, payload)
        with tarfile.open(payload) as archive:
            archive.extractall(work, filter="data")

        # Materialize internal links so ZIP extractors need no symlink support.
        runtime = project / "runtime"
        shutil.copytree(work / "python", runtime)
        python = runtime / ("python.exe" if windows else "bin/python3.13")
        if not python.is_file():
            raise ValueError(f"{target}: the downloaded runtime is missing {python.name}.")
        requirements = work / "runtime-requirements.txt"
        # The downloadable bundle uses the wheel that includes FreeType.
        requirements.write_text("".join(
            line for line in (project / "requirements.txt").read_text(encoding="utf-8").splitlines(keepends=True)
            if line.strip() != "--no-binary=freetype-py"
        ), encoding="utf-8")
        install = ["-m", "pip", "--disable-pip-version-check", "install", "--only-binary=:all:",
                   "--no-compile", "-r", requirements]
        if wheel_platform:
            packages = runtime / ("Lib/site-packages" if windows else "lib/python3.13/site-packages")
            subprocess.run([sys.executable, *install, "--target", packages, "--platform", wheel_platform,
                            "--implementation", "cp", "--python-version", "3.13", "--abi", "cp313"], check=True)
        else:
            subprocess.run([python, "-m", "ensurepip"], check=True)
            subprocess.run([python, *install], check=True)
        licenses = runtime / "licenses"
        licenses.mkdir(exist_ok=True)
        copy_python_build_licenses(work, licenses / "Python-Build-Standalone")
        download(FREETYPE_LICENSE, FREETYPE_LICENSE_SHA256, licenses / "FreeType.txt")
        if target in FRIBIDI:
            install_fribidi(work, runtime, licenses, target)
        demo_input = project / "demo/input"
        demo_input.mkdir()
        shutil.copyfile(source_font(), demo_input / "AlloVariable.ttf")
        shutil.copyfile(project / "demo/OFL.txt", demo_input / "OFL-Allo.txt")
        if target == "linux-x86_64":
            subprocess.run(["sh", project / "start-font-extend"], cwd=project, check=True)

        candidate = work / output.name
        with zipfile.ZipFile(candidate, "w", compression=zipfile.ZIP_DEFLATED) as bundle:
            for path in sorted(project.rglob("*")):
                # The launcher uses the versioned executable. Skip copied aliases and pip entrypoints.
                if (not windows and path.parent == python.parent and path != python
                        or path == runtime / "lib/libpython3.13.so"):
                    continue
                if path.is_file() and path.suffix != ".pyc":
                    bundle.write(path, path.relative_to(work))
        candidate.replace(output)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--ref", default="HEAD")
    parser.add_argument("--target", choices=TARGETS, default="linux-x86_64")
    args = parser.parse_args()
    build(args.output, args.ref, args.target)
