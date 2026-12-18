import os
import random
import sys
from importlib.metadata import version
from pathlib import Path


MODEL_SCRIPTS_DIR = Path(__file__).resolve().parent
PROJECT = MODEL_SCRIPTS_DIR.parents[1]
sys.path.insert(0, str(PROJECT / "polybench-pilot"))

from pilot_audio import CPU_THREADS, SEED, pilot_parser, select_pilot, sha256_file, write_pilot


MODEL_ID = "FunAudioLLM/Fun-CosyVoice3-0.5B-2512"
MODEL_REVISION = "29e01c4e8d000f4bcd70751be16fa94bf3d85a18"
SOURCE_REVISION = "074ca6dc9e80a2f424f1f74b48bdd7d3fea531cc"
SOURCE_DIR = MODEL_SCRIPTS_DIR / "upstream"
MODEL_DIR = PROJECT / "models" / "Fun-CosyVoice3-0.5B-2512"
MODEL_FILES = (
    "cosyvoice3.yaml",
    "llm.pt",
    "flow.pt",
    "hift.pt",
    "campplus.onnx",
    "speech_tokenizer_v3.onnx",
    "CosyVoice-BlankEN/config.json",
    "CosyVoice-BlankEN/generation_config.json",
    "CosyVoice-BlankEN/merges.txt",
    "CosyVoice-BlankEN/model.safetensors",
    "CosyVoice-BlankEN/tokenizer_config.json",
    "CosyVoice-BlankEN/vocab.json",
)
PROMPT_PREFIX = "You are a helpful assistant.<|endofprompt|>"
OFFICIAL_REFERENCE_TEXT = "希望你以后能够做的比我还好呦。"
OFFICIAL_REFERENCE_WAV = SOURCE_DIR / "asset" / "zero_shot_prompt.wav"


def load_synthesizer(reference_wav=OFFICIAL_REFERENCE_WAV, reference_text=OFFICIAL_REFERENCE_TEXT):
    if not reference_wav.is_file() or not reference_text:
        raise ValueError("A readable reference WAV and a non-empty transcript are required. Run setup.py first.")
    missing = [path for path in MODEL_FILES if not (MODEL_DIR / path).is_file()]
    if missing:
        raise FileNotFoundError(f"Run setup.py first. Missing checkpoint files: {', '.join(missing)}")
    matcha_dir = SOURCE_DIR / "third_party" / "Matcha-TTS"
    if not (matcha_dir / "matcha").is_dir():
        raise FileNotFoundError("The Matcha-TTS source is missing. Run setup.py first.")

    os.environ["CUDA_VISIBLE_DEVICES"] = ""
    sys.path[:0] = [str(SOURCE_DIR), str(matcha_dir)]
    import numpy as np
    import torch
    from cosyvoice.cli.cosyvoice import AutoModel

    torch.set_num_threads(CPU_THREADS)
    print(f"Loading {MODEL_ID} on CPU", flush=True)
    model = AutoModel(model_dir=str(MODEL_DIR), load_trt=False, load_vllm=False, fp16=False)
    frontend = model.frontend.text_frontend or "builtin"
    prompt = PROMPT_PREFIX + reference_text

    def synthesize(text):
        random.seed(SEED)
        np.random.seed(SEED)
        torch.manual_seed(SEED)
        with torch.inference_mode():
            chunks = [
                result["tts_speech"].squeeze(0).cpu().numpy()
                for result in model.inference_zero_shot(
                    text, prompt, str(reference_wav.resolve()), stream=False, speed=1.0
                )
            ]
        if not chunks:
            raise RuntimeError("CosyVoice returned no audio.")
        return np.concatenate(chunks), model.sample_rate

    return synthesize, {
        "model_id": MODEL_ID,
        "model_revision": MODEL_REVISION,
        "upstream_revision": SOURCE_REVISION,
        "device": "cpu",
        "dtype": "float32",
        "cpu_threads": CPU_THREADS,
        "language": "Chinese",
        "seed_per_clip": SEED,
        "generation_settings": {
            "mode": "zero_shot",
            "speed": 1.0,
            "stream": False,
            "text_frontend": frontend,
            "prompt_prefix": PROMPT_PREFIX,
            "reference_file": reference_wav.name,
            "reference_sha256": sha256_file(reference_wav),
            "reference_text": reference_text,
        },
        "software_versions": {
            package: version(package)
            for package in ("torch", "torchaudio", "transformers", "soundfile", "onnxruntime", "wetext")
        },
    }


def main():
    parser = pilot_parser("cosyvoice3", "Generate the PolyBench pilot with CosyVoice 3.")
    parser.add_argument("--reference-wav", type=Path, help="Override the bundled Mandarin reference.")
    parser.add_argument("--reference-text", help="Transcript of the custom reference WAV.")
    args = parser.parse_args()
    clips, output_dir, source_commit = select_pilot(parser, args)
    if (args.reference_wav is None) != (args.reference_text is None):
        parser.error("--reference-wav and --reference-text must be supplied together.")
    reference_wav = args.reference_wav or OFFICIAL_REFERENCE_WAV
    reference_text = OFFICIAL_REFERENCE_TEXT if args.reference_text is None else args.reference_text.strip()
    try:
        synthesize, metadata = load_synthesizer(reference_wav, reference_text)
    except (FileNotFoundError, ValueError) as error:
        parser.error(str(error))
    metadata["polybench_commit"] = source_commit
    write_pilot(output_dir, clips, args.all, synthesize, metadata)


if __name__ == "__main__":
    main()
