import argparse
import hashlib
import json
import re
import wave
from importlib.metadata import version
from pathlib import Path


PROJECT = Path(__file__).resolve().parent.parent
MODEL_ID = "Qwen/Qwen3-Omni-30B-A3B-Instruct"
MODEL_REVISION = "26291f793822fb6be9555850f06dfe95f2d7e695"


def read_judge_config():
    readme = (PROJECT / "PolyBench" / "README.md").read_text(encoding="utf-8")
    section = readme.split("## Pronunciation labeling", 1)[1].split("\n## ", 1)[0]
    prompt = re.search(r'^\s*`?Prompt = "([^"\n]+)"', section, re.MULTILINE).group(1)
    parameters = re.search(r"SamplingParams\((.*?)\)", section, re.DOTALL).group(1)
    settings = {
        "temperature": float(re.search(r"temperature\s*=\s*([\d.]+)", parameters).group(1)),
        "top_p": float(re.search(r"top_p\s*=\s*([\d.]+)", parameters).group(1)),
        "top_k": int(re.search(r"top_k\s*=\s*(\d+)", parameters).group(1)),
        "max_tokens": int(re.search(r"max_tokens\s*=\s*(\d+)", parameters).group(1)),
    }
    return prompt, settings


def verify_wavs(audio_dir):
    generation = json.loads((audio_dir / "generation.json").read_text(encoding="utf-8"))
    prepared = []
    for clip in generation["clips"]:
        path = audio_dir / clip["wav"]
        checksum = hashlib.sha256(path.read_bytes()).hexdigest()
        if checksum != clip["sha256"]:
            raise ValueError(f"WAV checksum changed for {path}")
        with wave.open(str(path)) as wav:
            if (wav.getnchannels(), wav.getsampwidth(), wav.getframerate(), wav.getnframes()) != (
                1, 2, clip["sample_rate_hz"], clip["frames"]
            ) or wav.getnframes() == 0:
                raise ValueError(f"WAV header does not match generation record for {path}")
            duration = wav.getnframes() / wav.getframerate()
        prepared.append({"id": clip["id"], "wav": clip["wav"], "sha256": checksum, "seconds": duration})
    if not prepared:
        raise ValueError(f"No generated clips found in {audio_dir}")
    generator = {key: generation[key] for key in ("model_id", "model_revision") if key in generation}
    return prepared, generator


def prepare_model_inputs(processor, wav_path, prompt):
    import librosa

    sample_rate = processor.feature_extractor.sampling_rate
    audio, _ = librosa.load(wav_path, sr=sample_rate, mono=True)
    messages = [{"role": "user", "content": [
        {"type": "audio", "audio": str(wav_path)},
        {"type": "text", "text": prompt},
    ]}]
    rendered = processor.apply_chat_template(messages, add_generation_prompt=True, tokenize=False)
    return processor(
        text=[rendered], audio=[audio], sampling_rate=sample_rate, return_tensors="pt", padding=True
    )


def load_judge(max_memory=None):
    import torch

    if not torch.cuda.is_available():
        raise SystemExit("The full judge needs a CUDA GPU host. Use --prepare-only to verify WAVs on this Mac.")

    from transformers import Qwen3OmniMoeForConditionalGeneration, Qwen3OmniMoeProcessor

    processor = Qwen3OmniMoeProcessor.from_pretrained(MODEL_ID, revision=MODEL_REVISION)
    model = Qwen3OmniMoeForConditionalGeneration.from_pretrained(
        MODEL_ID,
        revision=MODEL_REVISION,
        device_map="auto",
        dtype=torch.bfloat16,
        attn_implementation="sdpa",
        enable_audio_output=False,
        max_memory=max_memory,
    ).eval()

    def transcribe(wav_path, prompt, settings):
        inputs = prepare_model_inputs(processor, wav_path, prompt)
        inputs = inputs.to(model.device).to(model.dtype)
        with torch.inference_mode():
            output = model.generate(
                **inputs,
                return_audio=False,
                thinker_do_sample=True,
                thinker_temperature=settings["temperature"],
                thinker_top_p=settings["top_p"],
                thinker_top_k=settings["top_k"],
                thinker_max_new_tokens=settings["max_tokens"],
                thinker_return_dict_in_generate=True,
            )
        if isinstance(output, tuple):
            output = output[0]
        sequences = getattr(output, "sequences", output)
        return processor.batch_decode(
            sequences[:, inputs.input_ids.shape[1]:],
            skip_special_tokens=True,
            clean_up_tokenization_spaces=False,
        )[0].strip()

    print(f"Omni judge loaded on {model.hf_device_map}", flush=True)
    return transcribe


def judge_audio(audio_dir, clips, prompt, settings):
    transcribe = load_judge()
    for clip in clips:
        answer = transcribe(audio_dir / clip["wav"], prompt, settings)
        if not answer:
            raise RuntimeError(f"The judge returned an empty response for {clip['id']}")
        clip["raw_pinyin"] = answer
        print(f"{clip['id']}  {answer}", flush=True)


def main():
    parser = argparse.ArgumentParser(description="Validate pilot WAVs or transcribe them with Qwen3-Omni.")
    parser.add_argument("--audio-dir", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--prepare-only", action="store_true", help="Check the WAVs without loading Omni.")
    args = parser.parse_args()
    if args.output.exists():
        parser.error(f"Choose a new output path. {args.output} already exists.")

    prompt, settings = read_judge_config()
    clips, generator = verify_wavs(args.audio_dir)
    result = {
        "status": "prepared" if args.prepare_only else "judged",
        "generator": generator,
        "judge_model": MODEL_ID,
        "judge_revision": MODEL_REVISION,
        "prompt_source": "PolyBench/README.md#pronunciation-labeling",
        "prompt": prompt,
        "settings": settings,
        "clips": clips,
    }
    if not args.prepare_only:
        judge_audio(args.audio_dir, clips, prompt, settings)
        result["runtime"] = {package: version(package) for package in ("torch", "transformers", "librosa")}

    with args.output.open("x", encoding="utf-8") as output:
        json.dump(result, output, ensure_ascii=False, indent=2)
        output.write("\n")
    print(f"{result['status'].capitalize()} {len(clips)} clips. Saved {args.output}.")


if __name__ == "__main__":
    main()
