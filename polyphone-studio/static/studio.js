const $ = id => document.getElementById(id);
const esc = value => String(value ?? '').replace(/[&<>"']/g, character => ({
  '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;',
})[character]);

const verdicts = ['Correct', 'Incorrect', 'Omitted', 'Unclear'];
const pageSize = 40;
const selected = new Set();
const drafts = new Map();
let catalog, byKey, generators, sessions;
let scope = 'Pilot', subset = 'Main', generator = 'qwen3-tts';
let query = '', page = 0, name = '', screen = '', viewVersion = 0;
let session, index = 0, timer, messageTimer, saving, starting, judging, startingJudge;

async function api(path, body) {
  const options = body === undefined ? {} : {
    method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(body),
  };
  const response = await fetch('/api/' + path, options);
  const data = await response.json();
  if (!response.ok) throw Error(typeof data.detail === 'string' ? data.detail : 'Request failed. Please retry.');
  return data;
}

function notice(text) {
  $('notice').textContent = text;
  clearTimeout(messageTimer);
  messageTimer = setTimeout(() => { $('notice').textContent = ''; }, 5500);
}

window.addEventListener('unhandledrejection', event => {
  notice(event.reason?.message || 'The request failed.');
});

function enter(mode, title) {
  clearTimeout(timer);
  screen = mode;
  $('crumb').textContent = title;
  if (mode === 'new') $('new').setAttribute('aria-current', 'page');
  else $('new').removeAttribute('aria-current');
  if (mode === 'history') $('history').setAttribute('aria-current', 'page');
  else $('history').removeAttribute('aria-current');
  return ++viewVersion;
}

function modelName(id) {
  return generators.find(option => option.id === id)?.label || id;
}

function label(clip) {
  return clip.pilot || (clip.subset === 'Main' ? 'M' : 'A') + ' · ' + clip.line;
}

function selector() {
  enter('new', 'New session');
  const pilotCount = catalog.filter(clip => clip.pilot).length;
  $('view').innerHTML = `
    <div class="headline">
      <h1>New session</h1>
      <p>Pick sentences, choose a voice model, then listen and score.</p>
    </div>
    <div class="layout">
      <section class="panel library-panel" aria-labelledby="library-title">
        <div class="pad library-tools">
          <h2 id="library-title">Sentence library</h2>
          <div class="scope" aria-label="Dataset size">
            <button id="pilot" ${pilotCount ? '' : 'disabled'}>Pilot set<small>${pilotCount} sentences</small></button>
            <button id="full">Full dataset<small>${catalog.length.toLocaleString()} sentences</small></button>
          </div>
          <div class="library-controls">
            <div class="segments" aria-label="Dataset section">
              <button id="mainSet">Main</button><button id="allSet">ALLinONE</button>
            </div>
            <label class="search-field"><span class="sr-only">Search sentences</span>
              <input id="search" type="search" placeholder="Search text, clip ID or line">
            </label>
          </div>
        </div>
        <div class="line list-bar"><span id="matches" aria-live="polite"></span><button class="text-button" id="selectPage">Select page</button></div>
        <div class="rows" id="list"></div>
        <div class="line pad pager" id="pages"></div>
      </section>
      <section class="panel setup pad" aria-labelledby="setup-title">
        <h2 id="setup-title">Session setup</h2>
        <label class="field" for="name">Session name</label>
        <input id="name" type="text" maxlength="100" autocomplete="off">
        <fieldset class="generator">
          <legend>Audio generator</legend>
          ${generators.map(option => `
            <label class="model-option">
              <input type="radio" name="generator" value="${esc(option.id)}" ${option.id === generator ? 'checked' : ''}>
              <span><strong>${esc(option.label)}</strong><small>${option.id === 'qwen3-tts' ? 'Vivian voice' : 'Mandarin reference voice'}</small></span>
              ${option.available ? '' : '<span class="badge waiting">Setup required</span>'}
            </label>`).join('')}
          <p id="generatorNote" class="field-note"></p>
        </fieldset>
        <div class="metrics"><div><strong id="nclips">0</strong><small>Selected clips</small></div>
        <div><strong id="ntargets">0</strong><small>Target readings</small></div></div>
        <button class="primary wide" id="create">Create session</button>
      </section>
    </div>`;
  $('name').value = name || 'Session ' + (sessions.length + 1);
  $('name').oninput = event => { name = event.target.value; counts(); };
  $('search').value = query;
  $('search').oninput = event => { query = event.target.value.trim(); page = 0; library(); };
  for (const [id, value] of [['pilot', 'Pilot'], ['full', 'Full']]) {
    $(id).setAttribute('aria-pressed', scope === value);
    $(id).onclick = () => {
      if (scope === value) return;
      scope = value;
      if (value === 'Pilot') for (const key of selected) if (!byKey.get(key).pilot) selected.delete(key);
      page = 0;
      selector();
      $(id).focus();
    };
  }
  for (const [id, value] of [['mainSet', 'Main'], ['allSet', 'ALLinONE']]) {
    $(id).setAttribute('aria-pressed', subset === value);
    $(id).onclick = () => {
      subset = value;
      page = 0;
      $('mainSet').setAttribute('aria-pressed', subset === 'Main');
      $('allSet').setAttribute('aria-pressed', subset === 'ALLinONE');
      library();
    };
  }
  const updateGeneratorNote = () => {
    const option = generators.find(item => item.id === generator);
    $('generatorNote').textContent = option?.available ? '' : option?.message || '';
  };
  $('view').querySelectorAll('[name=generator]').forEach(radio => {
    radio.onchange = () => { generator = radio.value; updateGeneratorNote(); };
  });
  updateGeneratorNote();
  $('create').onclick = async () => {
    const button = $('create');
    button.disabled = true;
    try {
      const response = await api('sessions', {name: $('name').value.trim(), scope, generator, keys: [...selected]});
      selected.clear();
      name = '';
      sessions = await api('sessions');
      await openSession(response.id);
    } finally {
      if (button.isConnected) counts();
    }
  };
  library();
}

function counts() {
  $('nclips').textContent = selected.size;
  $('ntargets').textContent = [...selected].reduce((total, key) => total + byKey.get(key).targets.length, 0);
  $('create').disabled = !selected.size || !$('name').value.trim();
}

function library() {
  const lower = query.toLowerCase();
  const found = catalog.filter(clip => clip.subset === subset && (scope === 'Full' || clip.pilot) &&
    (!query || clip.text.includes(query) || String(clip.line) === query || clip.pilot?.toLowerCase() === lower));
  if (scope === 'Pilot') found.sort((a, b) => a.pilot.localeCompare(b.pilot));
  const rows = found.slice(page * pageSize, (page + 1) * pageSize);
  $('matches').textContent = found.length.toLocaleString() + (found.length === 1 ? ' sentence' : ' sentences');
  $('list').innerHTML = rows.map(clip => `
    <label class="row sentence-row">
      <input type="checkbox" value="${esc(clip.key)}" ${selected.has(clip.key) ? 'checked' : ''}>
      <span class="id">${esc(label(clip))}</span>
      <span><span class="zh" lang="zh-Hans">${esc(clip.text)}</span>
      <small class="meta">${esc(clip.subset)} · Line ${clip.line}${clip.category ? ' · ' + esc(clip.category) : ''}</small></span>
    </label>`).join('') || '<p class="empty">No matching sentences.</p>';
  const pageButton = () => {
    $('selectPage').textContent = rows.length && rows.every(clip => selected.has(clip.key)) ? 'Deselect page' : 'Select page';
    $('selectPage').disabled = !rows.length;
  };
  $('list').onchange = event => {
    if (event.target.checked) selected.add(event.target.value);
    else selected.delete(event.target.value);
    counts();
    pageButton();
  };
  $('selectPage').onclick = () => {
    const remove = rows.every(clip => selected.has(clip.key));
    rows.forEach(clip => remove ? selected.delete(clip.key) : selected.add(clip.key));
    library();
  };
  const pages = Math.max(1, Math.ceil(found.length / pageSize));
  $('pages').innerHTML = `<small>Page ${page + 1} of ${pages}</small><div class="pager-buttons">
    <button id="prev" ${page ? '' : 'disabled'}>Previous</button>
    <button id="next" ${page + 1 >= pages ? 'disabled' : ''}>Next</button></div>`;
  $('prev').onclick = () => { page--; library(); $('list').scrollTop = 0; };
  $('next').onclick = () => { page++; library(); $('list').scrollTop = 0; };
  counts();
  pageButton();
}

function savedText(stamp) {
  return stamp ? 'Saved ' + new Date(stamp).toLocaleString() : 'No saved progress yet';
}

async function history() {
  const version = enter('history', 'Session history');
  sessions = await api('sessions');
  if (version !== viewVersion) return;
  $('view').innerHTML = `<div class="headline"><h1>Session history</h1><p>Pick up where you left off.</p></div>
    <div class="history-list">${sessions.map(item => `<article class="line panel pad historyrow">
      <div><h2>${esc(item.name)}</h2><small>${esc(modelName(item.generator))} · ${esc(item.scope)} · ${item.count} clips</small>
      <small class="meta">${esc(item.saved_at ? savedText(item.saved_at) : 'Created ' + item.created + ' UTC')}</small></div>
      <button class="secondary" data-sid="${item.id}">${item.active ? 'Open session' : 'Resume session'}</button>
    </article>`).join('') || '<p class="empty">Your sessions will appear here.</p>'}</div>`;
  $('view').querySelectorAll('[data-sid]').forEach(button => {
    button.onclick = async () => {
      await api('sessions/' + button.dataset.sid + '/resume', {});
      await openSession(Number(button.dataset.sid));
    };
  });
}

async function openSession(id) {
  const version = enter('review', 'Session');
  const result = await api('sessions/' + id);
  if (version !== viewVersion) return;
  session = result;
  drafts.clear();
  for (const [key, value] of JSON.parse(sessionStorage.getItem('drafts-' + id) || '[]')) drafts.set(key, value);
  index = Math.max(0, result.clips.findIndex(clip => clip.key === result.last_clip));
  renderReview();
  if (needsReviewUpdates()) pollQueue(id, version);
}

function trackEdit(clip, form) {
  const position = Number(form.dataset.position);
  const key = clip.key + '/' + position;
  const heard = form.elements.heard.value;
  const verdict = form.elements.verdict.value;
  const saved = clip.scores[position] || {};
  if (!saving && heard === (saved.heard || '') && verdict === (saved.verdict || '')) drafts.delete(key);
  else drafts.set(key, {key: clip.key, position, heard, verdict});
  sessionStorage.setItem('drafts-' + session.id, JSON.stringify([...drafts]));
  form.querySelector('.verdict').textContent = verdict || 'Unscored';
  form.querySelectorAll('[data-verdict]').forEach(button => {
    button.setAttribute('aria-pressed', button.dataset.verdict === verdict);
  });
  form.querySelector('[data-clear-verdict]').hidden = !verdict;
  updateSaveStatus();
}

function updateSaveStatus() {
  const status = $('saveStatus');
  if (!status) return;
  status.textContent = saving ? 'Saving…' : drafts.size ? 'Unsaved changes' : savedText(session.saved_at);
  status.classList.toggle('unsaved', Boolean(drafts.size && !saving));
  $('saveSession').disabled = Boolean(saving);
}

async function flushEdits() {
  const current = session;
  do {
    const snapshot = new Map(drafts);
    const lastClip = current.clips[index].key;
    const result = await api('sessions/' + current.id + '/save', {
      last_clip: lastClip, edits: [...snapshot.values()],
    });
    const live = session.id === current.id ? session : current;
    live.saved_at = result.saved_at;
    live.last_clip = lastClip;
    for (const [key, edit] of snapshot) {
      const clip = live.clips.find(item => item.key === edit.key);
      clip.scores[edit.position] = {heard: edit.heard.trim(), verdict: edit.verdict};
      if (drafts.get(key) === edit) drafts.delete(key);
    }
    sessionStorage.setItem('drafts-' + current.id, JSON.stringify([...drafts]));
  } while (drafts.size);
}

async function saveSession() {
  if (saving) return saving;
  saving = flushEdits();
  updateSaveStatus();
  try { await saving; }
  finally { saving = null; updateSaveStatus(); }
}

async function navigate(action) {
  if (screen === 'review' && session) await saveSession();
  await action();
}

function renderReview() {
  const current = session;
  $('crumb').textContent = current.name;
  $('view').innerHTML = `
    <div class="headline review-head">
      <div><h1>${esc(current.name)}</h1><div class="session-meta"><span class="badge model-badge">${esc(modelName(current.generator))}</span><span>${esc(current.scope)} dataset · ${current.clips.length} clips</span></div></div>
      <div class="session-save">
        <button class="save-button" id="saveSession"><span class="save-icon" aria-hidden="true"></span>Save progress</button>
        <small role="status" id="saveStatus"></small>
      </div>
    </div>
    <section class="generation-bar" aria-labelledby="generation-title">
      <div><h2 id="generation-title">Session audio</h2><p id="audioStatus" role="status"></p></div>
      <button class="primary" id="gen">Generate audio</button>
    </section>
    ${current.judge_configured ? `<section class="generation-bar session-judge" aria-labelledby="session-judge-title">
      <div><h2 id="session-judge-title">Session judging</h2><p id="sessionJudgeStatus" role="status"></p></div>
      <button class="secondary" id="judgeSession">Judge entire session</button>
    </section>` : ''}
    <section class="panel pad session-metrics" aria-labelledby="metrics-title">
      <h2 id="metrics-title">Session metrics</h2>
      <div class="metric-grid" id="sessionMetrics"></div>
    </section>
    <div class="layout review">
      <section class="panel queue" aria-labelledby="queue-title">
        <div class="pad queue-head"><h2 id="queue-title">Clip queue</h2><small id="queueProgress"></small><progress id="clipProgress" aria-label="Audio files ready"></progress></div>
        <div class="rows" id="clipQueue"></div>
        <div class="pad queue-summary" id="scoreSummary"></div>
      </section>
      <section id="clipReview" class="panel" aria-label="Selected clip"></section>
    </div>`;
  $('saveSession').onclick = async () => {
    await saveSession();
    showScores();
    notice('Progress saved');
  };
  $('gen').onclick = async () => {
    if (starting) return;
    starting = true;
    const id = current.id, version = viewVersion;
    updateReviewStatus();
    try {
      await api('sessions/' + id + '/generate', {});
      await refreshReview(id, version);
    } finally {
      starting = false;
      if (version === viewVersion) updateReviewStatus();
    }
  };
  const batchButton = $('judgeSession');
  if (batchButton) batchButton.onclick = async () => {
    const id = current.id, version = viewVersion;
    startingJudge = true;
    updateJudgeStatus();
    renderAutomaticJudging();
    try {
      await api('sessions/' + id + '/judge', {});
    } finally {
      startingJudge = false;
      if (version === viewVersion) {
        renderAutomaticJudging();
        updateJudgeStatus();
        await refreshReview(id, version);
      }
    }
  };
  renderQueue();
  renderClip();
  showScores();
  updateReviewStatus();
  updateJudgeStatus();
  updateSaveStatus();
}

function showScores() {
  const clipScores = session.clips.flatMap(clip => Object.values(clip.scores)).filter(score => score.verdict);
  const total = session.clips.reduce((count, clip) => count + clip.targets.length, 0);
  $('scoreSummary').innerHTML = `<strong>${clipScores.length} of ${total} readings saved</strong>
    <small class="meta">${verdicts.map(verdict => clipScores.filter(score => score.verdict === verdict).length + ' ' + verdict.toLowerCase()).join(' · ')}</small>`;
  showMetrics(clipScores, total);
}

function showMetrics(scores, totalTargets) {
  const recorded = session.metrics?.recognition || {};
  const {
    clips = 0, reviewed_clips = 0, substitutions = 0, deletions = 0, insertions = 0, reference_chars = 0,
    correct_targets = 0, target_chars = 0,
  } = recorded;
  const classified = scores.filter(score => ['Correct', 'Incorrect', 'Omitted'].includes(score.verdict)).length;
  const correct = scores.filter(score => score.verdict === 'Correct').length;
  const metric = (name, numerator, denominator, detail) => `<article class="metric">
    <h3>${name}</h3>
    <strong>${denominator ? (100 * numerator / denominator).toFixed(1) + '%' : 'Pending'}</strong>
    <p>${detail}</p>
  </article>`;
  $('sessionMetrics').innerHTML = [
    metric('CER', substitutions + deletions + insertions, reference_chars,
      `${clips}/${session.clips.length} clips transcribed · ${reviewed_clips} human-checked · ${substitutions} substitutions, ${deletions} deletions, ${insertions} insertions`),
    metric('Poly-CharAcc', correct_targets, target_chars,
      `${correct_targets}/${target_chars} recognised correctly · ${target_chars}/${totalTargets} targets transcribed`),
    metric('Poly-PyAcc', correct, classified,
      `${correct}/${classified} correct · ${classified}/${totalTargets} targets manually classified`),
  ].join('');
}

function phaseName(status) {
  return {ready: 'Ready', pending: 'Pending', generating: 'Generating', failed: 'Failed'}[status] || status;
}

function renderQueue(focus = false) {
  $('clipQueue').innerHTML = session.clips.map((clip, i) => `
    <button class="row queue-row" data-index="${i}" ${i === index ? 'aria-current="true"' : ''}>
      <span class="id">${esc(label(clip))}</span><span class="queue-label">${esc(clip.subset)}<small class="meta">Line ${clip.line}</small></span>
      <span class="badge phase ${esc(clip.status)}">${esc(phaseName(clip.status))}</span>
    </button>`).join('');
  $('clipQueue').querySelectorAll('[data-index]').forEach(button => {
    button.onclick = () => {
      index = Number(button.dataset.index);
      renderQueue(true);
      renderClip();
    };
  });
  if (focus) $('clipQueue').querySelector('[aria-current=true]')?.focus();
}

function updateReviewStatus() {
  const ready = session.clips.filter(clip => clip.status === 'ready').length;
  const busy = session.clips.some(clip => clip.status === 'generating');
  const failed = session.clips.some(clip => clip.status === 'failed');
  const complete = ready === session.clips.length;
  const issue = !complete && session.generator_error;
  $('queueProgress').textContent = ready + ' of ' + session.clips.length + ' clips ready';
  $('clipProgress').max = session.clips.length;
  $('clipProgress').value = ready;
  $('audioStatus').textContent = issue ||
    (complete ? 'All clips are ready to review.' : busy ? 'Audio is being generated. Ready clips can be reviewed.' :
     failed ? 'Some clips failed. Check the clip details or retry.' : 'Generate the selected clips to start listening.');
  $('gen').disabled = starting || busy || complete || Boolean(issue);
  $('gen').hidden = complete;
  $('gen').textContent = starting || busy ? 'Generating…' : issue ? 'Setup required' : failed ? 'Retry generation' : ready ? 'Generate remaining' : 'Generate audio';
}

function judgeBusy(clips = session.clips) {
  return clips.some(clip => ['queued', 'judging'].includes(clip.judge_job?.status));
}

function needsReviewUpdates() {
  return judgeBusy() || session.clips.some(clip => clip.status === 'generating');
}

function updateJudgeStatus() {
  const button = $('judgeSession');
  if (!button) return;
  const { clips } = session;
  const completed = clips.filter(clip => clip.omni && clip.asr).length;
  const allReady = clips.every(clip => clip.status === 'ready');
  const busy = startingJudge || judgeBusy();
  const current = clips.find(clip => clip.judge_job?.status === 'judging');
  const interrupted = clips.find(clip => clip.judge_job?.status === 'paused');
  const issue = clips.find(clip => clip.judge_job?.error)?.judge_job.error;
  const progress = `${completed} of ${clips.length} clips judged.`;
  const status = busy ? (current ? `Judging ${label(current)}.` : 'Starting Omni…') :
    interrupted ? interrupted.judge_job.error || issue || 'Resume judging to finish the session.' :
    !allReady ? 'Generate all session audio first.' : issue || '';
  $('sessionJudgeStatus').textContent = [progress, status].filter(Boolean).join(' ');
  button.disabled = !allReady || busy || judging || completed === clips.length;
  button.textContent = busy ? 'Judging session…' : interrupted ? 'Resume session judging' :
    completed === clips.length ? 'Session judged' : 'Judge entire session';
}

function renderSentence(clip, readings = []) {
  const targets = new Set(clip.targets.map(target => target.index));
  return Array.from(clip.text).map((character, position) => {
    const isTarget = targets.has(position);
    const base = isTarget ? '<mark>' + esc(character) + '</mark>' : esc(character);
    const reading = readings[position];
    if (!reading) return base;
    const targetClass = isTarget ? ' class="omni-target"' : '';
    return `<ruby${targetClass}>${base}<rt lang="zh-Latn">${esc(reading)}</rt></ruby>`;
  }).join('');
}

function renderOmni(clip) {
  const han = /\p{Script=Han}/u;
  const separator = /[\s\p{P}]/u;
  const pinyin = /^(?:\p{Script=Latin}\p{M}*)+[0-5]?$/u;
  const characters = Array.from(clip.text);
  const transcription = clip.omni.raw_pinyin;
  const syllables = transcription.normalize('NFC').split(/[\s\p{P}]+/u).filter(Boolean);
  const canAlign = syllables.length > 0 && syllables.length === characters.filter(character => han.test(character)).length &&
    characters.every(character => han.test(character) || separator.test(character)) &&
    syllables.every(syllable => pinyin.test(syllable));
  let nextReading = 0;
  const readings = canAlign ? characters.map(character => han.test(character) ? syllables[nextReading++] : '') : [];
  return `<p class="omni-sentence zh" lang="zh-Hans">${renderSentence(clip, readings)}</p>
    ${canAlign ? '' : `<p class="omni-caption">Omni’s Pinyin could not be aligned one syllable per character.</p>
      <p class="omni-raw" lang="zh-Latn">${esc(transcription)}</p>`}`;
}

function renderClip() {
  const clip = session.clips[index];
  const source = '/api/audio/' + encodeURIComponent(session.generator) + '/' + encodeURIComponent(clip.key);
  $('clipReview').innerHTML = `
    <div class="pad clip-listen">
      <div class="line"><h2>${esc(label(clip))}</h2><span class="badge">${esc(clip.subset)} · Line ${clip.line}</span></div>
      <p class="sentence zh" lang="zh-Hans">${renderSentence(clip)}</p>
      ${clip.status === 'ready' ? `<audio controls preload="metadata" aria-label="Clip audio" src="${source}"></audio>` :
        `<p class="clip-state ${clip.error ? 'error' : ''}">${esc(clip.error || (clip.status === 'generating' ?
          'This clip is being prepared…' : session.generator_error || 'Generate audio to listen to this clip.'))}</p>`}
      <details class="source"><summary>Show annotated source</summary><div class="raw">${esc(clip.raw)}</div></details>
    </div>
    <div class="pad scoring"><h2>Manual scoring</h2>
      <p class="scoring-help">Record what you hear before revealing the expected reading.</p>
      ${clip.targets.map((target, i) => targetForm(clip, target, i)).join('')}
      <div id="transcriptReview"></div>
    </div>
    <section id="automaticJudging" class="pad automatic-judging" aria-labelledby="automatic-judging-title"></section>`;
  $('clipReview').querySelectorAll('form.target').forEach(form => {
    form.oninput = () => trackEdit(clip, form);
    form.onchange = () => trackEdit(clip, form);
    form.onsubmit = event => event.preventDefault();
    const classify = async verdict => {
      form.elements.verdict.value = verdict;
      trackEdit(clip, form);
      await saveSession();
      showScores();
    };
    form.querySelectorAll('[data-verdict]').forEach(button => {
      button.onclick = () => classify(button.dataset.verdict);
    });
    form.querySelector('[data-clear-verdict]').onclick = () => classify('');
  });
  renderTranscriptReview();
  renderAutomaticJudging();
}

function renderTranscriptReview(keepOpen = false) {
  const clip = session.clips[index];
  const container = $('transcriptReview');
  if (clip.status !== 'ready') {
    container.replaceChildren();
    return;
  }
  const reviewed = clip.transcript_review != null;
  const source = clip.asr?.transcript;
  const initial = clip.transcript_review ?? source ?? '';
  const draftKey = `transcript-${session.id}-${clip.key}`;
  const attribution = reviewed ? 'Human-checked' : source ? 'Omni transcript available' : 'Optional';
  container.innerHTML = `<details class="transcript-review" ${keepOpen ? 'open' : ''}>
    <summary>Review Chinese transcript <small>${attribution}</small></summary>
    <form>
      <label class="field" for="heardChinese">Chinese characters heard</label>
      <textarea id="heardChinese" name="transcript" rows="2" maxlength="4000" lang="zh-Hans"></textarea>
      <div class="transcript-actions">
        <button type="submit" class="secondary" id="confirmChinese"></button>
        <button type="button" class="text-button" id="markSilent">No speech</button>
        ${reviewed ? `<button type="button" class="text-button" id="clearChinese">${source ? 'Use Omni transcript' : 'Clear review'}</button>` : ''}
      </div>
    </form>
  </details>`;
  const form = container.querySelector('form');
  const input = form.elements.transcript;
  input.value = sessionStorage.getItem(draftKey) ?? initial;
  const update = () => {
    const heard = input.value.trim();
    const confirm = $('confirmChinese');
    confirm.disabled = !heard;
    confirm.textContent = heard === source ? 'Confirm transcript' : 'Save transcript';
  };
  input.oninput = () => {
    sessionStorage.setItem(draftKey, input.value);
    update();
  };
  const save = async transcript => {
    const id = session.id, version = viewVersion;
    form.querySelectorAll('button').forEach(button => { button.disabled = true; });
    try {
      await api(`sessions/${id}/transcript/${encodeURIComponent(clip.key)}`, {transcript});
      sessionStorage.removeItem(draftKey);
      await refreshReview(id, version);
      if (version === viewVersion && session.clips[index].key === clip.key) renderTranscriptReview(true);
    } finally {
      if (form.isConnected) {
        form.querySelectorAll('button').forEach(button => { button.disabled = false; });
        update();
      }
    }
  };
  form.onsubmit = event => {
    event.preventDefault();
    if (input.value.trim()) return save(input.value.trim());
  };
  $('markSilent').onclick = () => save('');
  if (reviewed) $('clearChinese').onclick = () => save(null);
  update();
}

function renderAutomaticJudging() {
  const clip = session.clips[index];
  const busy = judging || startingJudge || judgeBusy();
  const job = clip.judge_job;
  const buttonLabel = job?.status === 'paused' ? 'Resume automatic judge' :
    clip.omni ? 'Get Chinese transcript' : 'Run automatic judge';
  const status = job?.status === 'judging' ? 'Omni is listening to this clip…' :
    job?.status === 'queued' ? 'Queued for Omni.' : job?.error || '';
  const canJudge = (!clip.omni || !clip.asr) && session.judge_configured && clip.status === 'ready';
  $('automaticJudging').innerHTML = `
    <div class="line automatic-judging-head">
      <h2 id="automatic-judging-title">Automatic Judging</h2>
      ${canJudge ? `<button class="secondary" id="judgeClip" ${busy ? 'disabled' : ''}>${buttonLabel}</button>` : ''}
    </div>
    ${clip.omni ? renderOmni(clip) : `<p class="omni-sentence zh" lang="zh-Hans">${renderSentence(clip)}</p>`}
    ${status ? `<p class="omni-caption" role="status">${esc(status)}</p>` : ''}`;
  const judgeButton = $('judgeClip');
  if (judgeButton) judgeButton.onclick = async () => {
    const sessionId = session.id, version = viewVersion;
    judging = true;
    judgeButton.disabled = true;
    judgeButton.textContent = 'Judging…';
    updateJudgeStatus();
    try {
      await api('sessions/' + sessionId + '/judge/' + encodeURIComponent(clip.key), {});
    } finally {
      judging = false;
      if (version === viewVersion) {
        renderAutomaticJudging();
        updateJudgeStatus();
        await refreshReview(sessionId, version);
      }
    }
  };
}

function targetForm(clip, target, position) {
  const saved = drafts.get(clip.key + '/' + position) || clip.scores[position] || {};
  return `<form class="target" data-position="${position}">
    <div class="line target-head"><div><span class="target-char" lang="zh-Hans">${esc(target.char)}</span><strong>Target ${position + 1}</strong></div>
      <span class="badge verdict">${esc(saved.verdict || 'Unscored')}</span></div>
    <div class="target-fields">
      <div class="classification" role="group" aria-label="Pronunciation verdict">
        <input type="hidden" name="verdict" value="${esc(saved.verdict || '')}">
        ${['Correct','Incorrect'].map(verdict => `<button type="button" data-verdict="${verdict}" aria-pressed="${saved.verdict === verdict}" ${clip.status === 'ready' ? '' : 'disabled'}>${verdict}</button>`).join('')}
        <button type="button" class="text-button" data-clear-verdict ${saved.verdict ? '' : 'hidden'}>Clear</button>
      </div>
      <label>Heard Pinyin <small>(optional)</small><input name="heard" type="text" maxlength="50" placeholder="e.g. háng" value="${esc(saved.heard || '')}" ${clip.status === 'ready' ? '' : 'disabled'}></label>
    </div>
    <details class="expected"><summary>Show expected reading</summary><strong>${esc(target.pinyin)}</strong></details>
  </form>`;
}

async function refreshReview(id, version) {
  const next = await api('sessions/' + id);
  if (viewVersion !== version || screen !== 'review') return;
  const old = session.clips[index];
  const updated = next.clips[index];
  const transcriptChanged = old.asr?.transcript !== updated.asr?.transcript ||
    old.transcript_review !== updated.transcript_review;
  const judgeChanged = judgeBusy() !== judgeBusy(next.clips) ||
    old.omni?.raw_pinyin !== updated.omni?.raw_pinyin ||
    old.asr?.transcript !== updated.asr?.transcript ||
    old.judge_job?.status !== updated.judge_job?.status || old.judge_job?.error !== updated.judge_job?.error;
  const changed = session.clips.some((clip, i) => clip.status !== next.clips[i].status);
  if (session.saved_at && (!next.saved_at || session.saved_at > next.saved_at)) {
    next.saved_at = session.saved_at;
    next.last_clip = session.last_clip;
    next.clips.forEach((clip, i) => { clip.scores = session.clips[i].scores; });
  }
  session = next;
  if (changed) renderQueue();
  if (old.status !== updated.status || old.error !== updated.error) renderClip();
  else {
    if (judgeChanged) renderAutomaticJudging();
    if (transcriptChanged) renderTranscriptReview($('transcriptReview').querySelector('details')?.open);
  }
  showScores();
  updateReviewStatus();
  updateJudgeStatus();
  if (needsReviewUpdates()) pollQueue(id, version);
}

function pollQueue(id, version) {
  clearTimeout(timer);
  timer = setTimeout(async () => {
    try {
      await refreshReview(id, version);
    } catch {
      if (version === viewVersion && needsReviewUpdates()) pollQueue(id, version);
    }
  }, 1500);
}

$('new').onclick = () => navigate(selector);
$('history').onclick = () => navigate(history);

(async () => {
  try {
    [catalog, sessions, generators] = await Promise.all([api('catalog'), api('sessions'), api('generators')]);
    byKey = new Map(catalog.map(clip => [clip.key, clip]));
    if (!catalog.some(clip => clip.pilot)) scope = 'Full';
    const current = sessions.find(item => item.active);
    if (current) await openSession(current.id);
    else selector();
  } catch (error) {
    $('view').innerHTML = '<div class="panel pad"><h1>Studio could not load</h1><p>Check that the local server is running, then reload.</p></div>';
    notice(error.message);
  }
})();
