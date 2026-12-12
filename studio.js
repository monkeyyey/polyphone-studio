const element = id => document.getElementById(id);
const models = new Set(['qwen3-tts', 'cosyvoice3']);
const key = 'polyphone-studio-demo-readings-v1';
const drafts = new Map();
let entries = [];
let selected = 0;
let model = 'qwen3-tts';
let saved = {};

try {
  const previous = JSON.parse(localStorage.getItem(key));
  if (previous && typeof previous === 'object' && !Array.isArray(previous)) saved = previous;
} catch {
  // Playback and scoring can still be used when browser storage is unavailable.
}

function currentKey() {
  return model + ':' + entries[selected].id;
}

function updateStatus() {
  const record = currentKey();
  const changed = drafts.has(record);
  element('save').disabled = !changed;
  element('status').textContent = changed ? 'Unsaved readings' : saved[record] ? 'Readings saved on this device' : '';
}

function render() {
  const example = entries[selected];
  const record = currentKey();
  [...element('examples').children].forEach((li, index) => {
    const button = li.firstElementChild;
    button.setAttribute('aria-current', String(index === selected));
  });
  element('clip-number').textContent = 'Example ' + example.id;
  const highlighted = new Set(example.targets.map(target => target.index));
  const sentence = [...example.text].map((character, index) => {
    if (!highlighted.has(index)) return document.createTextNode(character);
    const mark = document.createElement('mark');
    mark.textContent = character;
    return mark;
  });
  element('sentence').replaceChildren(...sentence);
  element('audio').src = './audio/' + model + '/' + example.id + '.wav';
  const readings = drafts.get(record) || saved[record] || [];
  const fields = example.targets.map((target, index) => {
    const card = document.createElement('article');
    card.className = 'target';
    const label = document.createElement('label');
    label.append('Heard Pinyin for');
    const word = document.createElement('span');
    word.lang = 'zh-Hans';
    word.className = 'target-word';
    word.textContent = target.word;
    label.append(word);
    const input = document.createElement('input');
    input.maxLength = 32;
    input.placeholder = 'e.g. hang2';
    input.autocomplete = 'off';
    input.value = readings[index] || '';
    label.append(input);
    input.addEventListener('input', () => {
      const values = [...(drafts.get(record) || readings)];
      values[index] = input.value;
      drafts.set(record, values);
      updateStatus();
    });
    const details = document.createElement('details');
    const summary = document.createElement('summary');
    summary.textContent = 'Reveal expected reading';
    const expected = document.createElement('p');
    expected.textContent = target.pinyin + ' (' + target.numbered + ')';
    details.append(summary, expected);
    card.append(label, details);
    return card;
  });
  element('targets').replaceChildren(...fields);
  updateStatus();
}

element('models').addEventListener('change', event => {
  if (!entries.length || !models.has(event.target.value)) return;
  model = event.target.value;
  render();
});
element('audio').addEventListener('error', () => {
  element('status').textContent = 'Audio could not load. Try reloading this page.';
});
element('save').addEventListener('click', () => {
  const record = currentKey();
  if (!drafts.has(record)) return;
  const updated = {...saved, [record]: drafts.get(record)};
  try {
    localStorage.setItem(key, JSON.stringify(updated));
    saved = updated;
    drafts.delete(record);
    updateStatus();
  } catch {
    element('status').textContent = 'Browser storage is unavailable. The readings are still on this page.';
  }
});

async function start() {
  const response = await fetch('./examples.json');
  if (!response.ok) throw Error('Examples could not load');
  entries = await response.json();
  if (!entries.length) throw Error('No examples are available');
  const checked = document.querySelector('input[name=model]:checked');
  if (checked && models.has(checked.value)) model = checked.value;
  const list = entries.map((entry, index) => {
    const li = document.createElement('li');
    const button = document.createElement('button');
    button.type = 'button';
    button.className = 'example';
    const id = document.createElement('span');
    id.className = 'chip';
    id.textContent = entry.id;
    const sentence = document.createElement('span');
    sentence.lang = 'zh-Hans';
    sentence.textContent = entry.text;
    button.append(id, sentence);
    button.addEventListener('click', () => { selected = index; render(); });
    li.append(button);
    return li;
  });
  element('examples').replaceChildren(...list);
  render();
}
start().catch(error => { element('status').textContent = error.message + '. Reload the page to retry.'; });
