#!/bin/zsh
cd "${0:A:h}"
studio_port=${POLYPHONE_STUDIO_PORT:-8875}
studio_url="http://127.0.0.1:$studio_port"
runtime="$HOME/.cache/polybench-qwen3-tts/venv/bin/python"
if [[ ! -x "$runtime" ]]; then
    runtime="$PWD/.venv/bin/python"
    if [[ ! -x "$runtime" ]]; then
        /opt/homebrew/bin/python3.12 -m venv .venv || exit 1
        "$runtime" -m pip install 'qwen-tts==0.1.1' fastapi uvicorn || exit 1
    fi
fi
export NUMBA_CACHE_DIR="${NUMBA_CACHE_DIR:-$PWD/.cache/numba}"
if curl -fsS "$studio_url/api/generators" >/dev/null 2>&1; then
    open "$studio_url"
else
    (for i in {1..40}; do
        if curl -fsS "$studio_url/api/generators" >/dev/null 2>&1; then
            open "$studio_url"
            break
        fi
        sleep .5
    done) &
    exec "$runtime" -m uvicorn app:app --host 127.0.0.1 --port "$studio_port"
fi
