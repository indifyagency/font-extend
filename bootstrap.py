"""Prepare and verify the checkout's local Python environment."""

import json
import os
from pathlib import Path
import subprocess
import sys


ROOT = Path(__file__).resolve().parent
REQUIREMENTS = ROOT / "requirements.txt"
MINIMUM_PYTHON = (3, 11)
BUNDLED_RUNTIME = ROOT / "runtime"
BUNDLED_PYTHON = BUNDLED_RUNTIME / ("python.exe" if os.name == "nt" else "bin/python3.13")


def has_dependencies(python):
    packages = [line.split("==", 1) for line in REQUIREMENTS.read_text(encoding="utf-8").splitlines()
                if "==" in line and not line.startswith(("#", "-"))]
    script = (
        "import sys; from importlib.metadata import version; "
        "sys.exit(any(version(name) != expected for name, expected in " + repr(packages) + "))"
    )
    return subprocess.run([python, "-c", script], capture_output=True).returncode == 0


def prepare_environment():
    if BUNDLED_RUNTIME.is_dir():
        python = ROOT / "start-font-extend" if sys.platform == "darwin" else BUNDLED_PYTHON
        if not BUNDLED_PYTHON.is_file() or not has_dependencies(python):
            raise ValueError("The bundled runtime is incomplete or incompatible. Use a matching release ZIP.")
        return verify_runtime(python)

    if sys.version_info < MINIMUM_PYTHON:
        raise ValueError("Font Extend requires Python 3.11 or newer. Run bootstrap.py with that interpreter.")
    environment = ROOT / ".venv"
    python = environment / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    if not python.is_file():
        # A Python alias may be outside the installation that contains its stdlib.
        interpreter = Path(sys.executable).resolve()
        subprocess.run([interpreter, "-m", "venv", "--without-pip", environment], stdout=sys.stderr, check=True)
    if subprocess.run([python, "-c", f"import sys; sys.exit(sys.version_info < {MINIMUM_PYTHON})"]).returncode:
        raise ValueError(f"{environment} needs a working Python 3.11 or newer environment.")
    if not has_dependencies(python):
        if subprocess.run([python, "-m", "pip", "--version"], capture_output=True).returncode:
            subprocess.run([python, "-m", "ensurepip"], stdout=sys.stderr, check=True)
        subprocess.run(
            [python, "-m", "pip", "--disable-pip-version-check", "install", "-r", REQUIREMENTS],
            stdout=sys.stderr, check=True,
        )
    verify_runtime(python)


def verify_runtime(python):
    probe = """
import sys
try:
    import brotli, fontTools, freetype, pathops, uharfbuzz
    from PIL import features
    freetype.version()
except (ImportError, OSError, RuntimeError) as error:
    sys.exit(f"Runtime dependency unavailable: {error}. See the FreeType setup in README.md.")
if not features.check("raqm"):
    sys.exit("Pillow with RAQM is required to render text. See README.md.")
"""
    subprocess.run([python, "-c", probe], check=True)
    print(json.dumps({"python": str(python), "cli": str(ROOT / "font_extend_cli.py")}))


if __name__ == "__main__":
    try:
        prepare_environment()
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        sys.exit(f"Font Extend setup failed: {error}")
