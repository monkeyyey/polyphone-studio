import json
import os
import time
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import Request, urlopen


CONFIG = Path(__file__).resolve().parent / "data" / "omni-judge.local.json"
MAX_WAV_BYTES = 5 * 1024 * 1024


class JudgeError(Exception):
    pass


class JudgeClipError(JudgeError):
    pass


class JudgeJobExpired(JudgeError):
    pass


def settings():
    saved = {}
    if CONFIG.exists():
        try:
            saved = json.loads(CONFIG.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
    if not isinstance(saved, dict):
        return None
    url = os.environ.get("OMNI_JUDGE_URL", saved.get("url", ""))
    token = os.environ.get("OMNI_JUDGE_TOKEN", saved.get("token", ""))
    if not isinstance(url, str) or not isinstance(token, str) or not token:
        return None
    try:
        endpoint = urlsplit(url)
    except ValueError:
        return None
    if not endpoint.hostname or endpoint.username or endpoint.password:
        return None
    if endpoint.scheme != "https" and (endpoint.scheme != "http" or endpoint.hostname != "127.0.0.1"):
        return None
    return url.rstrip("/"), token


def transcribe(path, config, *, mode="pinyin", job_id=None, remember_job=None):
    url, token = config
    input_route = "/judge/characters" if mode == "characters" else "/judge"
    output_field = "transcript" if mode == "characters" else "raw_pinyin"

    def request(route, data=None):
        headers = {
            "Authorization": "Bearer " + token,
            "Accept": "application/json",
            "User-Agent": "PolyphoneStudio/1.0",
        }
        if data is not None:
            headers["Content-Type"] = "audio/wav"
        try:
            with urlopen(Request(url + route, data, headers), timeout=20) as response:
                return json.load(response)
        except HTTPError as exc:
            messages = {
                400: "RunPod could not read this WAV.",
                401: "The Omni judge token was rejected.",
                404: "The judge endpoint or job is unavailable. Check whether the Pod is running.",
                409: "Omni is already judging another clip.",
                413: "This WAV is too large for the judge.",
                502: "RunPod cannot reach the judge yet. Check that the Pod is running and Omni has loaded.",
            }
            message = messages.get(exc.code, f"The Omni judge returned HTTP {exc.code}.")
            if exc.code == 404 and data is None:
                raise JudgeJobExpired(message) from exc
            if exc.code in (400, 413) and data is not None:
                raise JudgeClipError(message) from exc
            if exc.code in (404, 405) and route == "/judge/characters":
                raise JudgeError("The RunPod judge needs the Chinese transcription update.") from exc
            raise JudgeError(message) from exc
        except (TimeoutError, URLError) as exc:
            raise JudgeError("The Studio could not reach Omni. Check whether the Pod is running.") from exc
        except (OSError, ValueError) as exc:
            raise JudgeError("The Omni judge returned an invalid response.") from exc

    if job_id is None:
        try:
            with path.open("rb") as wav:
                data = wav.read(MAX_WAV_BYTES + 1)
        except OSError as exc:
            raise JudgeClipError("The generated WAV could not be opened.") from exc
        if len(data) > MAX_WAV_BYTES:
            raise JudgeClipError("The judge accepts WAVs up to 5 MiB.")
        submitted = request(input_route, data)
        job_id = submitted.get("id", "") if isinstance(submitted, dict) else ""
        if not isinstance(job_id, str) or not job_id or not job_id.replace("_", "").replace("-", "").isalnum():
            raise JudgeError("The Omni judge did not return a job ID.")
        if remember_job is not None:
            remember_job(job_id)
    deadline = time.monotonic() + 900
    while time.monotonic() < deadline:
        time.sleep(3)
        result = request("/judge/" + job_id)
        if not isinstance(result, dict):
            break
        if result.get("status") == "completed" and all(
            isinstance(result.get(key), str) and result[key].strip()
            for key in (output_field, "model", "revision")
        ):
            return {key: result[key] for key in (output_field, "model", "revision")}
        if result.get("status") == "failed":
            raise JudgeClipError("Omni could not transcribe the WAV. Check the Pod log.")
        if result.get("status") != "running":
            break
    else:
        raise JudgeError("Omni took too long to judge this clip.")
    raise JudgeError("The Omni judge returned an invalid response.")
