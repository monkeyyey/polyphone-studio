# Polyphone Studio

A local Mandarin TTS evaluation app for listening to generated clips, checking polyphonic pronunciations and recording session metrics. The public [listening demo](https://monkeyyey.github.io/polyphone-studio/) runs on GitHub Pages.

## Run the local Studio

This branch contains source code. The PolyBench dataset and model checkpoints are obtained from their upstream sources. Local sessions, audio and judge credentials live in ignored directories.

```sh
git clone --branch local-studio --single-branch https://github.com/monkeyyey/polyphone-studio.git polyphone-studio-source
cd polyphone-studio-source
git clone https://github.com/Chunhui-Lu/PolyBench.git PolyBench
git -C PolyBench checkout --detach 90110d9a0c2f7a8a90bdd0c8d881218de10342be
mkdir -p polyphone-studio/data
cp PolyBench/Dataset/Main.txt PolyBench/Dataset/ALLinONE.txt polyphone-studio/data/
python3.12 -m venv polyphone-studio/.venv
polyphone-studio/.venv/bin/python -m pip install 'qwen-tts==0.1.1' fastapi uvicorn
polyphone-studio/.venv/bin/hf download Qwen/Qwen3-TTS-12Hz-0.6B-CustomVoice --revision 85e237c12c027371202489a0ec509ded67b5e4b5 --local-dir models/Qwen3-TTS-12Hz-0.6B-CustomVoice
```

To enable CosyVoice 3 as a second generator, run `python3.11 models/cosyvoice3/setup.py` from the repository root. An existing pilot manifest can be copied to `polyphone-studio/data/pilot_set.json`. The full dataset is available without a pilot manifest.

On macOS, double-click `polyphone-studio/Open Studio.command`. To launch with the virtual environment directly, run the following and open [the local Studio](http://127.0.0.1:8875/).

```sh
cd polyphone-studio
.venv/bin/python -m uvicorn app:app --host 127.0.0.1 --port 8875
```

## Connect the automatic judge

On a CUDA machine, check out this branch and put the upstream PolyBench checkout beside `polybench-pilot`. Install CUDA-compatible PyTorch, then install `transformers==5.2.0`, `accelerate`, `librosa`, `soundfile`, `fastapi` and `uvicorn` in the judge environment. Set `OMNI_JUDGE_TOKEN` to a random secret of at least 32 characters and start the service.

```sh
python -m uvicorn omni_judge_api:app --app-dir polybench-pilot --host 0.0.0.0 --port 8877
```

Expose the judge through HTTPS and set `OMNI_JUDGE_URL` and the matching `OMNI_JUDGE_TOKEN` in the Studio environment. See [the Studio guide](polyphone-studio/README.md) for the session workflow, metric definitions and local configuration file format.
