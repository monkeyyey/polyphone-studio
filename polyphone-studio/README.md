# Polyphone Studio

Double-click **Open Studio.command** in Finder and keep its Terminal window open. This copy opens at [127.0.0.1:8875](http://127.0.0.1:8875). Its database and WAVs live in `data/` and `audio/`. The model settings and annotation status are stored per session.

## Create and review a session

1. Choose the 30-sentence pilot or the full sentence library. Select sentences from Main or ALLinONE.
2. Enter a session name and choose **Qwen3-TTS** or **CosyVoice 3**. The session uses that generator for its audio. To synthesise the same sentence with the other model, create a second session.
3. Select **Generate audio** in the session audio bar. The Studio reuses local WAVs from the same generator when available.
4. Open a ready clip. Select **Correct** or **Incorrect** for each highlighted pronunciation. The verdict saves immediately. You can also record the Pinyin you heard.
5. Select **Judge entire session** once all audio is ready. Omni processes clips sequentially and saves each result as it arrives. **Resume session judging** continues a paused queue and checks any saved RunPod job ID before submitting more audio.
6. Use **Review Chinese transcript** only when checking the recognition. Confirm Omni’s text if it matches what the clip says, or enter the words you actually heard. The metrics update immediately.

## Generator setup

- **Qwen3-TTS** uses the existing Qwen Python environment, the 0.6B CustomVoice checkpoint, Vivian, Mandarin and seed 42. Studio checks its own `models/` folder first and then the TTS Polyphonic project's `models/` directory. The existing Qwen audio paths remain readable, including earlier sessions.
- **CosyVoice 3** uses the isolated environment and official Mandarin reference in the TTS Polyphonic project. From that project's root, run `/opt/homebrew/bin/python3.11 models/cosyvoice3/setup.py` once. A session can be prepared before setup completes. Refresh the Studio after setup to see the updated availability. CosyVoice WAVs are stored in `audio/cosyvoice3/`.
- If you move the Studio, set `POLYPHONE_RESEARCH_ROOT` to the full path of the TTS Polyphonic project, or place both folders side by side. The Studio requires the updated `models/cosyvoice3/generate.py` adapter supplied in this workspace.

## Automatic pronunciation judging

- Run `polybench-pilot/omni_judge_api.py` on a CUDA machine with the pinned Qwen3-Omni-Instruct model. The API reads the PolyBench pronunciation prompt from `PolyBench/README.md`.
- Set `OMNI_JUDGE_URL` and `OMNI_JUDGE_TOKEN` for the local Studio, or set the `url` and `token` keys in `data/omni-judge.local.json`. Keep the token in the backend configuration and the file private. The URL is the HTTPS address of the judge, without the `/judge` path.
- Under **Automatic Judging**, the Chinese sentence is visible before judging. **Run automatic judge** submits one clip. When Omni returns Pinyin, each aligned syllable appears above its source character and the targets stay highlighted.
- The updated RunPod API makes separate audio-only requests for Pinyin and Chinese text. Both results are saved with their model revision.

## Session metrics

- **CER** is the sum of character substitutions, deletions, and insertions divided by the number of reference characters in transcribed clips. Reference and recognised text are Unicode-normalised and only letters and numbers are counted.
- **Poly-CharAcc** is the percentage of reference target characters whose aligned recognised character matches. The Studio shows how many targets have transcripts.
- **Poly-PyAcc** uses your saved pronunciation classifications. Correct is the numerator. Correct, Incorrect, and Omitted count in the denominator. Unclear and unscored targets remain outside the denominator. The Studio shows coverage until you classify the entire session.

The character metrics use each clip’s saved human transcript review when available, and Omni’s transcript otherwise. The session shows how many clips are human-checked so you can distinguish partially reviewed scores.

To use the configured RunPod judge after the Pod has been stopped, start `polyphone-omni-judge` in the RunPod console, then open the Pod's Jupyter terminal and run:

```sh
nohup bash /workspace/polyphone-omni/start.sh >>/workspace/polyphone-omni/judge.log 2>&1 </dev/null &
tail -f /workspace/polyphone-omni/judge.log
```

Wait for `Application startup complete` before submitting a clip. Press Ctrl+C to exit the log view. Stop the Pod in the RunPod console after judging to end GPU charges. RunPod retains the model cache on the volume disk and bills for the disk while the Pod is stopped.

The source records come from [PolyBench](https://github.com/Chunhui-Lu/PolyBench/tree/90110d9a0c2f7a8a90bdd0c8d881218de10342be).
