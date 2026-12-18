"""Set up the pinned CosyVoice 3 CPU inference environment."""

import shlex
import subprocess
import sys
import venv

from generate import MODEL_DIR, MODEL_FILES, MODEL_ID, MODEL_REVISION, SOURCE_DIR, SOURCE_REVISION


UPSTREAM = "https://github.com/QwenAudio/CosyVoice.git"
ENV_DIR = SOURCE_DIR.parent / ".venv"


def run(*args, **kwargs):
    return subprocess.run(args, check=True, **kwargs)


def main():
    if sys.version_info[:2] not in {(3, 10), (3, 11)}:
        raise SystemExit("Use Python 3.10 or 3.11 for the pinned CosyVoice dependencies.")

    if not SOURCE_DIR.exists():
        run("git", "clone", "--no-checkout", "--filter=blob:none", UPSTREAM, SOURCE_DIR)
    if not (SOURCE_DIR / ".git").is_dir():
        raise SystemExit(f"{SOURCE_DIR} must be the CosyVoice Git checkout.")
    head = subprocess.run(
        ("git", "rev-parse", "--verify", "HEAD"), cwd=SOURCE_DIR, text=True, capture_output=True
    )
    if head.stdout.strip() != SOURCE_REVISION or not (SOURCE_DIR / "example.py").is_file():
        run("git", "fetch", "--depth=1", "origin", SOURCE_REVISION, cwd=SOURCE_DIR)
        run("git", "checkout", "--detach", SOURCE_REVISION, cwd=SOURCE_DIR)
    run("git", "submodule", "update", "--init", "--depth=1", cwd=SOURCE_DIR)

    if not (ENV_DIR / "bin" / "python").is_file():
        venv.EnvBuilder(with_pip=True).create(ENV_DIR)
    python = ENV_DIR / "bin" / "python"
    run(python, "-m", "pip", "install", "setuptools<81", "wheel")
    run(python, "-m", "pip", "install", "-r", SOURCE_DIR.parent / "requirements.txt")
    run(python, "-m", "pip", "install", "--no-build-isolation", "openai-whisper==20231117")
    run(python, "-m", "pip", "check")
    download = (
        "from huggingface_hub import snapshot_download; "
        f"snapshot_download({MODEL_ID!r}, revision={MODEL_REVISION!r}, "
        f"local_dir={str(MODEL_DIR)!r}, allow_patterns={list(MODEL_FILES)!r}, max_workers=2)"
    )
    run(python, "-c", download)
    print("CosyVoice dependencies and checkpoint are ready. Run generate.py to verify inference.")


if __name__ == "__main__":
    try:
        main()
    except subprocess.CalledProcessError as error:
        raise SystemExit(f"Setup failed at {shlex.join(map(str, error.cmd))}") from error
