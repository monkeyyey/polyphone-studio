import argparse
import hashlib
import json
import tempfile
from pathlib import Path


PILOT_DIR = Path(__file__).resolve().parent
SEED = 42
CPU_THREADS = 4


def sha256_file(path):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def pilot_parser(generator, description):
    parser = argparse.ArgumentParser(description=description)
    parser.add_argument("clip_ids", nargs="*")
    parser.add_argument("--all", action="store_true", help="Generate both pilot subsets.")
    parser.add_argument("--output-dir", type=Path)
    parser.set_defaults(generator=generator)
    return parser


def select_pilot(parser, args):
    if args.all and args.clip_ids:
        parser.error("--all cannot be combined with individual clip IDs.")
    manifest = json.loads((PILOT_DIR / "pilot_set.json").read_text(encoding="utf-8"))
    clips_by_id = {clip["id"]: clip for clip in manifest["clips"]}
    clip_ids = list(clips_by_id) if args.all else args.clip_ids or ["M01", "M02", "A01"]
    if set(clip_ids) - clips_by_id.keys() or len(set(clip_ids)) != len(clip_ids):
        parser.error("Choose distinct clip IDs from pilot_set.json.")
    run_name = "full-pilot" if args.all else "first-three"
    output_dir = (args.output_dir or PILOT_DIR / f"{args.generator}-{run_name}").resolve()
    if output_dir.exists():
        parser.error(f"Choose a new output directory. {output_dir} already exists.")
    return [clips_by_id[clip_id] for clip_id in clip_ids], output_dir, manifest["source_commit"]


def write_pilot(output_dir, clips, split_by_subset, synthesize, metadata):
    import numpy as np
    import soundfile as sf

    output_dir.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=output_dir.parent) as temp:
        staging = Path(temp) / "audio"
        generated = []
        for clip in clips:
            clip_id = clip["id"]
            print(f"Generating {clip_id}", flush=True)
            samples, sample_rate = synthesize(clip["text"])
            if (
                samples.ndim != 1
                or sample_rate <= 0
                or not np.isfinite(samples).all()
                or not np.any(samples)
            ):
                raise ValueError(f"Invalid waveform for {clip_id}")
            folder = staging / clip["subset"] if split_by_subset else staging
            folder.mkdir(parents=True, exist_ok=True)
            wav = folder / f"{clip_id}.wav"
            sf.write(wav, samples, sample_rate, subtype="PCM_16")
            generated.append({
                "id": clip_id,
                "text": clip["text"],
                "wav": wav.relative_to(staging).as_posix(),
                "sample_rate_hz": sample_rate,
                "frames": len(samples),
                "sha256": sha256_file(wav),
            })
            print(f"{clip_id} generated ({len(samples) / sample_rate:.2f} s)", flush=True)
        (staging / "generation.json").write_text(
            json.dumps({**metadata, "clips": generated}, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        if output_dir.exists():
            raise FileExistsError(f"Output directory appeared during generation: {output_dir}")
        staging.rename(output_dir)
    print(f"Saved {len(generated)} clips in {output_dir}")
