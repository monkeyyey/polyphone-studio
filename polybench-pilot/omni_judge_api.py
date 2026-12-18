import io
import logging
import os
import secrets
import wave
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Lock

from fastapi import Depends, FastAPI, Header, HTTPException, Request

from judge_pilot_audio import MODEL_ID, MODEL_REVISION, load_judge, read_judge_config


MAX_WAV_BYTES = 5 * 1024 * 1024
MAX_WAV_SECONDS = 60
RECENT_JOBS = 16
CHINESE_PROMPT = (
    "请逐字转写这段普通话音频，只输出简体中文转写。"
    "保留实际听到的内容和重复，不要补全、改写或解释。不要输出拼音。"
)
jobs = OrderedDict()
jobs_lock = Lock()
logger = logging.getLogger("uvicorn.error")


@asynccontextmanager
async def lifespan(app):
    token = os.environ.get("OMNI_JUDGE_TOKEN", "")
    if len(token) < 32 or not token.isascii():
        raise RuntimeError("Set OMNI_JUDGE_TOKEN to a random ASCII token of at least 32 characters.")
    app.state.token = token.encode()
    app.state.prompt, app.state.settings = read_judge_config()
    gpu_memory = os.environ.get("OMNI_GPU_MEMORY")
    max_memory = {0: gpu_memory, "cpu": "34GiB"} if gpu_memory else None
    app.state.transcribe = load_judge(max_memory=max_memory)
    with ThreadPoolExecutor(max_workers=1) as worker:
        app.state.worker = worker
        yield


app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)


def authorise(request: Request, authorization: str = Header(default="")):
    expected = b"Bearer " + request.app.state.token
    if not secrets.compare_digest(authorization.encode(), expected):
        raise HTTPException(401, "Invalid judge token.")


@app.get("/health", dependencies=[Depends(authorise)])
def health():
    return {"status": "ready", "model": MODEL_ID, "revision": MODEL_REVISION, "modes": ["pinyin", "characters"]}


def judge(state, job_id, data, mode):
    result = {"status": "failed", "error": "Omni could not transcribe the WAV. Check the Pod log."}
    try:
        prompt = CHINESE_PROMPT if mode == "characters" else state.prompt
        field = "transcript" if mode == "characters" else "raw_pinyin"
        with TemporaryDirectory() as directory:
            path = Path(directory) / "clip.wav"
            path.write_bytes(data)
            reading = state.transcribe(path, prompt, state.settings)
        if not reading:
            raise ValueError("The judge returned an empty response.")
        result = {"status": "completed", field: reading, "model": MODEL_ID, "revision": MODEL_REVISION}
    except Exception:
        logger.exception("Omni judgement failed for %s", job_id)
    finally:
        with jobs_lock:
            jobs[job_id] = result


async def submit(request, mode):
    data = bytearray()
    async for chunk in request.stream():
        if len(data) + len(chunk) > MAX_WAV_BYTES:
            raise HTTPException(413, "The judge accepts WAVs up to 5 MiB.")
        data.extend(chunk)
    try:
        with wave.open(io.BytesIO(data)) as wav:
            frames = wav.getnframes()
            if not frames or frames / wav.getframerate() > MAX_WAV_SECONDS:
                raise ValueError("Clip duration must be between zero and 60 seconds.")
            if len(wav.readframes(frames)) != frames * wav.getnchannels() * wav.getsampwidth():
                raise ValueError("Incomplete WAV.")
    except (wave.Error, EOFError, ValueError, ZeroDivisionError) as exc:
        raise HTTPException(400, "Provide a complete PCM WAV of up to 60 seconds.") from exc
    with jobs_lock:
        if any(job["status"] == "running" for job in jobs.values()):
            raise HTTPException(409, "Omni is already judging another clip.")
        while len(jobs) >= RECENT_JOBS:
            jobs.popitem(last=False)
        job_id = secrets.token_urlsafe(16)
        jobs[job_id] = {"status": "running"}
        request.app.state.worker.submit(judge, request.app.state, job_id, data, mode)
    return {"id": job_id, "status": "running"}


@app.post("/judge", status_code=202, dependencies=[Depends(authorise)])
async def submit_pinyin(request: Request):
    return await submit(request, "pinyin")


@app.post("/judge/characters", status_code=202, dependencies=[Depends(authorise)])
async def submit_characters(request: Request):
    return await submit(request, "characters")


@app.get("/judge/{job_id}", dependencies=[Depends(authorise)])
def status(job_id: str):
    with jobs_lock:
        job = jobs.get(job_id)
        if job is None:
            raise HTTPException(404, "The judge job has expired or the Pod restarted.")
        return job
