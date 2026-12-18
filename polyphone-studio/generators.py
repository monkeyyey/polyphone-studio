import importlib.util
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path
from runpy import run_path


ROOT = Path(__file__).resolve().parent
RESEARCH_DIRS = (
    ROOT.parent,
    ROOT.parent / "TTS Polyphonic",
    Path.home() / "Documents" / "Work" / "TTS Polyphonic",
)
DEFAULT_RESEARCH = next((path for path in RESEARCH_DIRS if (path / "polybench-pilot").is_dir()), RESEARCH_DIRS[1])
RESEARCH = Path(os.environ.get("POLYPHONE_RESEARCH_ROOT", DEFAULT_RESEARCH)).expanduser().resolve()
QWEN_NAME = "Qwen3-TTS-12Hz-0.6B-CustomVoice"
QWEN_MODEL = ROOT / "models" / QWEN_NAME
if not QWEN_MODEL.is_dir():
    QWEN_MODEL = RESEARCH / "models" / QWEN_NAME
COSY_DIR = RESEARCH / "models" / "cosyvoice3"
COSY_PYTHON = COSY_DIR / ".venv" / "bin" / "python"
LABELS = {"qwen3-tts": "Qwen3-TTS", "cosyvoice3": "CosyVoice 3"}


def readiness(generator):
    if generator == "qwen3-tts":
        if importlib.util.find_spec("qwen_tts") is None or not (QWEN_MODEL / "model.safetensors").is_file():
            return "The Qwen3-TTS environment or checkpoint is missing."
        return ""
    if not COSY_PYTHON.is_file() or not (COSY_DIR / "generate.py").is_file():
        return "Install CosyVoice 3 in the TTS Polyphonic project to generate audio."
    config = run_path(str(COSY_DIR / "generate.py"))
    if not config["OFFICIAL_REFERENCE_WAV"].is_file() or any(
        not (config["MODEL_DIR"] / path).is_file() for path in config["MODEL_FILES"]
    ):
        return "CosyVoice 3 setup is incomplete. Finish installing its checkpoint and reference audio."
    return ""


def load_qwen():
    import torch
    from qwen_tts import Qwen3TTSModel

    torch.set_num_threads(4)
    model = Qwen3TTSModel.from_pretrained(
        str(QWEN_MODEL), device_map="cpu", dtype=torch.float32, attn_implementation="eager"
    )
    settings = json.loads((QWEN_MODEL / "generation_config.json").read_text())

    def synthesize(text):
        torch.manual_seed(42)
        with torch.inference_mode():
            waveforms, rate = model.generate_custom_voice(
                text=text, language="Chinese", speaker="Vivian", **settings
            )
        return waveforms[0], rate

    return synthesize


def write_wav(path, samples, rate):
    import numpy as np
    import soundfile

    if samples.ndim != 1 or rate <= 0 or not np.isfinite(samples).all() or not np.any(samples):
        raise ValueError("The generator produced invalid audio.")
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, suffix=".part", delete=False) as file:
        temporary = Path(file.name)
    try:
        soundfile.write(temporary, samples, rate, format="WAV", subtype="PCM_16")
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def generate_cosy_batch(jobs, on_ready):
    with tempfile.TemporaryFile(mode="w+t") as logs, tempfile.TemporaryFile(mode="w+t") as request:
        json.dump([(key, text, str(path)) for key, text, path in jobs], request)
        request.seek(0)
        process = subprocess.Popen(
            [str(COSY_PYTHON), "-u", str(Path(__file__)), "--cosy-worker"],
            stdin=request, stdout=subprocess.PIPE, stderr=logs, text=True,
        )
        try:
            expected = {key: path for key, _, path in jobs}
            for line in process.stdout:
                key = json.loads(line)
                if key in expected and expected[key].is_file():
                    on_ready(key)
                    del expected[key]
            if process.wait() or expected:
                logs.seek(0)
                last_line = logs.read().strip().splitlines()[-1:]
                reason = last_line[0] if last_line else "No audio was returned."
                raise RuntimeError(f"CosyVoice 3 stopped: {reason}")
        finally:
            process.stdout.close()
            if process.poll() is None:
                process.terminate()
                process.wait()


if __name__ == "__main__" and sys.argv[1:] == ["--cosy-worker"]:
    from contextlib import redirect_stdout

    jobs = json.load(sys.stdin)
    with redirect_stdout(sys.stderr):
        load = run_path(str(COSY_DIR / "generate.py"))["load_synthesizer"]
        synthesize, _ = load()
    for key, text, path in jobs:
        with redirect_stdout(sys.stderr):
            write_wav(Path(path), *synthesize(text))
        print(json.dumps(key), flush=True)
