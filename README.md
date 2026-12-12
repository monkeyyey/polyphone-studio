# Polyphone Studio

A browser demo for listening to Mandarin polyphones with Qwen3-TTS and CosyVoice 3. Six original sentences illustrate context-dependent readings. The demo plays pre-generated WAVs, reveals the expected readings on demand, and saves each visitor’s annotations in their browser.

The recordings use Qwen3-TTS CustomVoice and CosyVoice 3 conditioned on a synthetic Mandarin reference. These examples are separate from the PolyBench evaluation dataset.

All site files are in the repository root. To preview locally, run `python3 -m http.server 8000` from this folder and open `http://127.0.0.1:8000`. GitHub Pages can deploy the root of the main branch.
