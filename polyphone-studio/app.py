import json
import logging
import re
import sqlite3
import threading
from contextlib import contextmanager
from pathlib import Path
from typing import Literal

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from generators import LABELS, generate_cosy_batch, load_qwen, readiness, write_wav
from omni_judge import JudgeClipError, JudgeError, JudgeJobExpired, settings as judge_settings, transcribe
from session_metrics import recognition_counts

ROOT = Path(__file__).resolve().parent
DATA = ROOT / 'data'
pilot_file = DATA / 'pilot_set.json'
pilot_clips = json.loads(pilot_file.read_text())['clips'] if pilot_file.is_file() else []
pilot_map = {(c['subset'], c['source_line']): c['id'] for c in pilot_clips}
catalog = {}
for subset in ('Main', 'ALLinONE'):
    lines = (DATA / (subset + '.txt')).read_text(encoding='utf-8-sig').splitlines()
    for line, raw in enumerate(lines[1:], 2):
        cols = raw.split('\t')
        marked = cols[4] if subset == 'Main' else cols[1]
        targets, removed = [], 0
        for mark in re.finditer(r'\{([^{}]+)\}', marked):
            targets.append(dict(index=mark.start()-removed-1, char=marked[mark.start()-1], pinyin=mark[1]))
            removed += len(mark[0])
        key = f'{subset}-{line}'
        catalog[key] = dict(key=key, subset=subset, line=line, pilot=pilot_map.get((subset,line)),
                            text=re.sub(r'\{[^{}]+\}', '', marked), raw=raw, targets=targets,
                            category=cols[5] if subset=='Main' else '')

@contextmanager
def database():
    connection = sqlite3.connect(DATA/'sessions.sqlite3', timeout=15)
    connection.row_factory = sqlite3.Row
    try:
        with connection:
            yield connection
    finally:
        connection.close()

with database() as db:
    db.executescript("""
    CREATE TABLE IF NOT EXISTS sessions(id INTEGER PRIMARY KEY, name TEXT, scope TEXT, active INTEGER, created TEXT DEFAULT CURRENT_TIMESTAMP);
    CREATE UNIQUE INDEX IF NOT EXISTS single_active ON sessions(active) WHERE active = 1;
    CREATE TABLE IF NOT EXISTS clips(session INTEGER, key TEXT, status TEXT, error TEXT DEFAULT '', PRIMARY KEY(session,key));
    CREATE TABLE IF NOT EXISTS scores(session INTEGER, key TEXT, position INTEGER, verdict TEXT, heard TEXT, PRIMARY KEY(session,key,position));
    CREATE TABLE IF NOT EXISTS judge_results(
        session INTEGER, key TEXT, raw_pinyin TEXT, model TEXT, revision TEXT, PRIMARY KEY(session,key)
    );
    CREATE TABLE IF NOT EXISTS judge_jobs(
        session INTEGER, key TEXT, status TEXT NOT NULL, error TEXT NOT NULL DEFAULT '',
        endpoint TEXT, remote_id TEXT, mode TEXT, PRIMARY KEY(session,key)
    );
    CREATE TABLE IF NOT EXISTS asr_results(
        session INTEGER, key TEXT, transcript TEXT, model TEXT, revision TEXT,
        substitutions INTEGER, deletions INTEGER, insertions INTEGER, reference_chars INTEGER,
        correct_targets INTEGER, target_chars INTEGER, PRIMARY KEY(session,key)
    );
    CREATE TABLE IF NOT EXISTS transcript_reviews(
        session INTEGER, key TEXT, transcript TEXT NOT NULL,
        substitutions INTEGER, deletions INTEGER, insertions INTEGER, reference_chars INTEGER,
        correct_targets INTEGER, target_chars INTEGER, PRIMARY KEY(session,key)
    );
    UPDATE clips SET status='pending' WHERE status='generating';
    UPDATE judge_jobs SET status='paused', error='The Studio restarted. Resume judging to continue.'
        WHERE status IN ('queued','judging');
    """)
    columns = {row['name'] for row in db.execute('PRAGMA table_info(sessions)')}
    if 'saved_at' not in columns:
        db.execute('ALTER TABLE sessions ADD COLUMN saved_at TEXT')
    if 'last_clip' not in columns:
        db.execute('ALTER TABLE sessions ADD COLUMN last_clip TEXT')
    if 'generator' not in columns:
        db.execute("ALTER TABLE sessions ADD COLUMN generator TEXT NOT NULL DEFAULT 'qwen3-tts'")
    if 'mode' not in {row['name'] for row in db.execute('PRAGMA table_info(judge_jobs)')}:
        db.execute("ALTER TABLE judge_jobs ADD COLUMN mode TEXT")
app = FastAPI(docs_url=None, redoc_url=None)
app.mount('/static', StaticFiles(directory=ROOT/'static'), name='static')
lock = threading.Lock()
judge_lock = threading.Lock()
logger = logging.getLogger(__name__)
running = False

def audio_path(key, generator='qwen3-tts'):
    if generator == 'cosyvoice3':
        return ROOT/'audio'/'cosyvoice3'/(key+'.wav')
    c = catalog[key]
    if c['pilot']:
        return ROOT/'audio'/c['subset']/(c['pilot']+'.wav')
    return ROOT/'audio'/'generated'/(key+'.wav')

def active(db, sid):
    if not db.execute('SELECT 1 FROM sessions WHERE id=? AND active=1',(sid,)).fetchone():
        raise HTTPException(409,'Resume this session before editing.')

class SessionInput(BaseModel):
    name: str = Field(min_length=1,max_length=100)
    scope: str
    keys: list[str]
    generator: Literal['qwen3-tts', 'cosyvoice3'] = 'qwen3-tts'

class ScoreInput(BaseModel):
    position: int
    verdict: str
    heard: str = Field(default='',max_length=50)

@app.middleware('http')
async def local_requests(request:Request, call_next):
    if request.method=='POST' and request.headers.get('origin') and request.headers['origin'] != str(request.base_url).rstrip('/'):
        from fastapi.responses import JSONResponse
        return JSONResponse({'detail':'Local requests only.'},status_code=403)
    return await call_next(request)

@app.get('/')
def home():
    return FileResponse(ROOT/'static/index.html')

@app.get('/api/catalog')
def entries():
    return [{k:v for k,v in c.items() if k!='raw'} for c in catalog.values()]

@app.get('/api/generators')
def generators():
    options = []
    for generator, label in LABELS.items():
        message = readiness(generator)
        options.append(dict(id=generator, label=label, available=not message, message=message))
    return options

@app.get('/api/sessions')
def sessions():
    with database() as db:
        return [dict(s) for s in db.execute('SELECT s.*, (SELECT count(*) FROM clips WHERE session=s.id) AS count FROM sessions s ORDER BY id DESC')]

@app.post('/api/sessions')
def create(body:SessionInput):
    keys=list(dict.fromkeys(body.keys))
    if (not keys or not body.name.strip() or body.scope not in ('Pilot','Full') or
        any(k not in catalog or (body.scope=='Pilot' and not catalog[k]['pilot']) for k in keys)):
        raise HTTPException(400,'Select a dataset, sentences and a session name.')
    with lock, database() as db:
        if running: raise HTTPException(409,'Wait for generation to finish.')
        db.execute('UPDATE sessions SET active=0 WHERE active=1')
        sid=db.execute('INSERT INTO sessions(name,scope,active,generator) VALUES(?,?,1,?)',
                       (body.name.strip(),body.scope,body.generator)).lastrowid
        db.executemany("INSERT INTO clips(session,key,status) VALUES(?,?,'pending')",[(sid,k) for k in keys])
    return {'id':sid}

@app.post('/api/sessions/{sid}/resume')
def resume(sid:int):
    with lock, database() as db:
        if running: raise HTTPException(409,'Wait for generation to finish.')
        if not db.execute('SELECT id FROM sessions WHERE id=?',(sid,)).fetchone(): raise HTTPException(404)
        db.execute('UPDATE sessions SET active=0 WHERE active=1')
        db.execute('UPDATE sessions SET active=1 WHERE id=?',(sid,))
    return {'id':sid}

@app.get('/api/sessions/{sid}')
def detail(sid:int):
    with database() as db:
        s=db.execute('SELECT * FROM sessions WHERE id=?',(sid,)).fetchone()
        if not s: raise HTTPException(404)
        clips=[dict(**catalog[c['key']],status=c['status'],error=c['error'],scores={},omni=None,asr=None,
                    transcript_review=None,judge_job=None)
               for c in db.execute('SELECT * FROM clips WHERE session=? ORDER BY rowid',(sid,))]
        lookup={c['key']:c for c in clips}
        for row in db.execute('SELECT * FROM scores WHERE session=?',(sid,)):
            lookup[row['key']]['scores'][row['position']]={'verdict':row['verdict'],'heard':row['heard']}
        for row in db.execute('SELECT key,raw_pinyin,model,revision FROM judge_results WHERE session=?',(sid,)):
            lookup[row['key']]['omni'] = {field: row[field] for field in ('raw_pinyin', 'model', 'revision')}
        for row in db.execute('SELECT key,status,error FROM judge_jobs WHERE session=?', (sid,)):
            lookup[row['key']]['judge_job'] = {'status': row['status'], 'error': row['error']}
        for row in db.execute('SELECT key,transcript,model,revision FROM asr_results WHERE session=?', (sid,)):
            lookup[row['key']]['asr'] = {field: row[field] for field in ('transcript', 'model', 'revision')}
        for row in db.execute('SELECT key,transcript FROM transcript_reviews WHERE session=?', (sid,)):
            lookup[row['key']]['transcript_review'] = row['transcript']
        asr_counts = db.execute(
            'WITH effective AS ('
            'SELECT substitutions,deletions,insertions,reference_chars,correct_targets,target_chars,1 AS reviewed '
            'FROM transcript_reviews WHERE session=? UNION ALL '
            'SELECT substitutions,deletions,insertions,reference_chars,correct_targets,target_chars,0 AS reviewed '
            'FROM asr_results AS a WHERE a.session=? AND NOT EXISTS '
            '(SELECT 1 FROM transcript_reviews AS h WHERE h.session=a.session AND h.key=a.key)) '
            'SELECT COUNT(*) AS clips, SUM(reviewed) AS reviewed_clips, '
            'SUM(substitutions) AS substitutions, SUM(deletions) AS deletions, '
            'SUM(insertions) AS insertions, SUM(reference_chars) AS reference_chars, '
            'SUM(correct_targets) AS correct_targets, SUM(target_chars) AS target_chars '
            'FROM effective', (sid, sid),
        ).fetchone()
    scores = [score['verdict'] for clip in clips for score in clip['scores'].values()]
    metrics = {
        'recognition': {field: asr_counts[field] or 0 for field in asr_counts.keys()},
        'pronunciation': {
            'correct': scores.count('Correct'),
            'classified': sum(verdict in ('Correct', 'Incorrect', 'Omitted') for verdict in scores),
            'targets': sum(len(clip['targets']) for clip in clips),
        },
    }
    return dict(**dict(s),clips=clips,metrics=metrics,generator_error=readiness(s['generator']),
                judge_configured=bool(judge_settings()))


class TranscriptReview(BaseModel):
    transcript: str | None = Field(max_length=4000)


@app.post('/api/sessions/{sid}/transcript/{key}')
def save_transcript_review(sid: int, key: str, review: TranscriptReview):
    with database() as db:
        db.execute('BEGIN IMMEDIATE')
        active(db, sid)
        row = db.execute('SELECT status FROM clips WHERE session=? AND key=?', (sid, key)).fetchone()
        if row is None or row['status'] != 'ready':
            raise HTTPException(409, 'Audio must be ready.')
        if review.transcript is None:
            db.execute('DELETE FROM transcript_reviews WHERE session=? AND key=?', (sid, key))
            return {'saved': True}
        transcript = review.transcript.strip()
        clip = catalog[key]
        counts = recognition_counts(clip['text'], transcript, clip['targets'])
        db.execute('INSERT OR REPLACE INTO transcript_reviews VALUES(?,?,?,?,?,?,?,?,?)',
                   (sid, key, transcript, *counts))
    return {'saved': True}


def judge_one(sid, key, generator, config):
    with database() as db:
        db.execute(
            "INSERT INTO judge_jobs (session,key,status) VALUES(?,?,'judging') "
            "ON CONFLICT(session,key) DO UPDATE SET status='judging',error=''", (sid, key),
        )
        job = db.execute('SELECT endpoint,remote_id,mode FROM judge_jobs WHERE session=? AND key=?',
                         (sid, key)).fetchone()
        pinyin = db.execute('SELECT raw_pinyin,model,revision FROM judge_results WHERE session=? AND key=?',
                            (sid, key)).fetchone()
        has_transcript = db.execute('SELECT 1 FROM asr_results WHERE session=? AND key=?', (sid, key)).fetchone() is not None
    endpoint = config[0]

    try:
        for mode, completed in (('pinyin', pinyin is not None), ('characters', has_transcript)):
            if completed:
                continue

            def remember_job(remote_id):
                with database() as db:
                    db.execute('UPDATE judge_jobs SET endpoint=?,remote_id=?,mode=? WHERE session=? AND key=?',
                               (endpoint, remote_id, mode, sid, key))

            remote_id = job['remote_id'] if job['endpoint'] == endpoint and job['mode'] == mode else None
            result = transcribe(audio_path(key, generator), config, mode=mode,
                                job_id=remote_id, remember_job=remember_job)
            with database() as db:
                if mode == 'pinyin':
                    db.execute('INSERT INTO judge_results VALUES(?,?,?,?,?)',
                               (sid, key, result['raw_pinyin'], result['model'], result['revision']))
                    pinyin = result
                else:
                    clip = catalog[key]
                    counts = recognition_counts(clip['text'], result['transcript'], clip['targets'])
                    db.execute('INSERT INTO asr_results VALUES(?,?,?,?,?,?,?,?,?,?,?)',
                               (sid, key, result['transcript'], result['model'], result['revision'], *counts))
                db.execute('UPDATE judge_jobs SET endpoint=NULL,remote_id=NULL,mode=NULL WHERE session=? AND key=?',
                           (sid, key))
    except JudgeError as exc:
        clip_failed = isinstance(exc, JudgeClipError)
        with database() as db:
            db.execute('UPDATE judge_jobs SET status=?,error=? WHERE session=? AND key=?',
                       ('failed' if clip_failed else 'paused', str(exc), sid, key))
            if clip_failed or isinstance(exc, JudgeJobExpired):
                db.execute('UPDATE judge_jobs SET endpoint=NULL,remote_id=NULL,mode=NULL WHERE session=? AND key=?',
                           (sid, key))
        raise

    with database() as db:
        db.execute('DELETE FROM judge_jobs WHERE session=? AND key=?', (sid, key))
    return dict(pinyin)


def pause_judge_queue(sid, message):
    with database() as db:
        db.execute(
            "UPDATE judge_jobs SET status='paused',error=? WHERE session=? AND status IN ('queued','judging')",
            (message, sid),
        )


def judge_session(sid, keys, generator, config):
    try:
        for key in keys:
            try:
                judge_one(sid, key, generator, config)
            except JudgeClipError:
                continue
            except JudgeError:
                pause_judge_queue(sid, '')
                break
    except Exception:
        logger.exception('Session judging failed for session %s', sid)
        pause_judge_queue(sid, 'The Studio could not continue judging. Retry to resume.')
    finally:
        judge_lock.release()


@app.post('/api/sessions/{sid}/judge', status_code=202)
def start_judge_session(sid: int):
    config = judge_settings()
    if config is None:
        raise HTTPException(503, 'The RunPod judge is not configured.')
    if not judge_lock.acquire(blocking=False):
        raise HTTPException(409, 'The Studio is already judging another clip or session.')
    started = False
    try:
        with database() as db:
            active(db, sid)
            generator = db.execute('SELECT generator FROM sessions WHERE id=?', (sid,)).fetchone()[0]
            if db.execute("SELECT 1 FROM clips WHERE session=? AND status!='ready' LIMIT 1", (sid,)).fetchone():
                raise HTTPException(409, 'Generate all session audio first.')
            keys = [row['key'] for row in db.execute(
                'SELECT c.key FROM clips AS c LEFT JOIN judge_results AS r ON r.session=c.session AND r.key=c.key '
                'LEFT JOIN asr_results AS a ON a.session=c.session AND a.key=c.key '
                'LEFT JOIN judge_jobs AS j ON j.session=c.session AND j.key=c.key '
                'WHERE c.session=? AND (r.key IS NULL OR a.key IS NULL) '
                'ORDER BY (j.remote_id IS NOT NULL AND j.endpoint=?) DESC, c.rowid', (sid, config[0]),
            )]
            db.executemany(
                "INSERT INTO judge_jobs (session,key,status) VALUES(?,?,'queued') "
                "ON CONFLICT(session,key) DO UPDATE SET status='queued',error=''",
                [(sid, key) for key in keys],
            )
        if keys:
            try:
                threading.Thread(target=judge_session, args=(sid, keys, generator, config), daemon=True).start()
                started = True
            except RuntimeError:
                pause_judge_queue(sid, 'The Studio could not start judging. Retry to resume.')
                raise
        return {'queued': len(keys)}
    finally:
        if not started:
            judge_lock.release()


@app.post('/api/sessions/{sid}/judge/{key}')
def judge_clip(sid: int, key: str):
    with database() as db:
        active(db, sid)
        row = db.execute(
            'SELECT clips.status, sessions.generator FROM clips JOIN sessions ON clips.session=sessions.id '
            'WHERE clips.session=? AND clips.key=?', (sid, key),
        ).fetchone()
        if row is None or row['status'] != 'ready':
            raise HTTPException(409, 'Audio must be ready.')
        path = audio_path(key, row['generator'])
    if not path.is_file():
        raise HTTPException(404, 'The generated WAV is missing.')
    config = judge_settings()
    if config is None:
        raise HTTPException(503, 'The RunPod judge is not configured.')
    if not judge_lock.acquire(blocking=False):
        raise HTTPException(409, 'The Studio is already judging another clip.')
    try:
        with database() as db:
            existing = db.execute('SELECT r.raw_pinyin,r.model,r.revision FROM judge_results AS r '
                                  'JOIN asr_results AS a ON r.session=a.session AND r.key=a.key '
                                  'WHERE r.session=? AND r.key=?', (sid, key)).fetchone()
        if existing:
            return dict(existing)
        return judge_one(sid, key, row['generator'], config)
    except JudgeError as exc:
        raise HTTPException(502, str(exc)) from exc
    except Exception:
        pause_judge_queue(sid, 'The Studio could not continue judging. Retry to resume.')
        raise
    finally:
        judge_lock.release()

def mark_ready(sid, key):
    with database() as db:
        db.execute("UPDATE clips SET status='ready',error='' WHERE session=? AND key=?", (sid, key))

def generate(sid, keys, generator):
    global running
    try:
        jobs = []
        for key in keys:
            path = audio_path(key, generator)
            if path.is_file():
                mark_ready(sid, key)
            else:
                jobs.append((key, catalog[key]['text'], path))
        if jobs and generator == 'cosyvoice3':
            generate_cosy_batch(jobs, lambda key: mark_ready(sid, key))
        elif jobs:
            synthesize = load_qwen()
            for key, text, path in jobs:
                write_wav(path, *synthesize(text))
                mark_ready(sid, key)
    except Exception as exc:
        with database() as db:
            db.execute("UPDATE clips SET status='failed',error=? WHERE session=? AND status='generating'",(str(exc),sid))
    finally:
        with lock: running=False

@app.post('/api/sessions/{sid}/generate')
def start(sid:int):
    global running
    with lock:
        with database() as db:
            active(db,sid)
            if running: raise HTTPException(409,'Generation is in progress.')
            generator=db.execute('SELECT generator FROM sessions WHERE id=?', (sid,)).fetchone()[0]
            keys=[r[0] for r in db.execute("SELECT key FROM clips WHERE session=? AND status!='ready' ORDER BY rowid",(sid,))]
            if any(not audio_path(key, generator).is_file() for key in keys):
                error = readiness(generator)
                if error: raise HTTPException(503, error)
            db.execute("UPDATE clips SET status='generating',error='' WHERE session=? AND status!='ready'",(sid,))
        if keys:
            running=True
            threading.Thread(target=generate,args=(sid,keys,generator),daemon=True).start()
    return {'queued':len(keys)}

@app.get('/api/audio/{key}')
def audio(key:str):
    return generator_audio('qwen3-tts', key)

@app.get('/api/audio/{generator}/{key}')
def generator_audio(generator: str, key: str):
    if generator not in LABELS or key not in catalog:
        raise HTTPException(404)
    path = audio_path(key, generator)
    if not path.is_file(): raise HTTPException(404)
    return FileResponse(path, media_type='audio/wav')

@app.post('/api/sessions/{sid}/score/{key}')
def score(sid:int,key:str,body:ScoreInput):
    with database() as db:
        db.execute('BEGIN IMMEDIATE')
        active(db,sid)
        row=db.execute('SELECT status FROM clips WHERE session=? AND key=?',(sid,key)).fetchone()
        if not row or row[0]!='ready': raise HTTPException(409,'Audio must be ready.')
        if not 0<=body.position<len(catalog[key]['targets']) or body.verdict not in ('Correct','Incorrect','Unclear','Omitted'):
            raise HTTPException(400,'Invalid score.')
        db.execute('INSERT OR REPLACE INTO scores VALUES(?,?,?,?,?)',(sid,key,body.position,body.verdict,body.heard.strip()))
    return {'saved':True}

class SessionEdit(ScoreInput):
    key: str

class SessionSave(BaseModel):
    last_clip: str
    edits: list[SessionEdit]

@app.post('/api/sessions/{sid}/save')
def save_session(sid:int, body:SessionSave):
    with database() as db:
        db.execute('BEGIN IMMEDIATE')
        active(db, sid)
        states = dict(db.execute('SELECT key,status FROM clips WHERE session=?', (sid,)))
        if body.last_clip not in states:
            raise HTTPException(400, 'Unknown clip.')
        for edit in body.edits:
            if (states.get(edit.key) != 'ready' or
                not 0 <= edit.position < len(catalog[edit.key]['targets']) or
                edit.verdict not in ('', 'Correct', 'Incorrect', 'Omitted', 'Unclear')):
                raise HTTPException(400, 'Invalid target score.')
            db.execute('INSERT OR REPLACE INTO scores VALUES(?,?,?,?,?)',
                       (sid, edit.key, edit.position, edit.verdict, edit.heard.strip()))
        db.execute("UPDATE sessions SET saved_at=strftime('%Y-%m-%dT%H:%M:%fZ','now'),last_clip=? WHERE id=?",
                   (body.last_clip,sid))
        return {'saved_at':db.execute('SELECT saved_at FROM sessions WHERE id=?',(sid,)).fetchone()[0]}
