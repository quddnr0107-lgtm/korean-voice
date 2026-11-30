// The reading view follows real audio events; no estimated word timing is used.
let radioAudioPlaying = false, radioRenderedKey = '', radioListDay = 0;

function radioSetPlayback(playing) {
  radioAudioPlaying = Boolean(playing && running);
  document.body.dataset.playing = String(radioAudioPlaying);
  document.body.dataset.phase = phase === 1 ? 'ko' : target;
}

function radioBuildList() {
  if (radioListDay === day) return;
  radioListDay = day;
  const ko = meanings(day);
  el('list').replaceChildren(...set.lines.map((text, index) => {
    const item = document.createElement('li');
    const button = document.createElement('button');
    button.type = 'button';
    button.dataset.step = String(index);
    const source = document.createElement('span');
    source.textContent = text;
    const gloss = document.createElement('span');
    gloss.className = 'radio-list-gloss';
    gloss.lang = 'ko';
    gloss.textContent = ko[index];
    button.append(source, gloss);
    button.onclick = () => radioJumpTo(index);
    item.appendChild(button);
    return item;
  }));
}

function show() {
  document.body.dataset.running = String(running);
  radioSetPlayback(radioAudioPlaying);
  el('day').textContent = 'DAY ' + String(day).padStart(3, '0') + ' / 365';
  el('topic').textContent = set.topic;
  el('age').textContent = (step + 1) + '단계, ' + round + '번째 반복';
  el('stepLabel').textContent = (step + 1) + ' / 12 단계';
  el('roundLabel').textContent = round + '번째 반복';
  el('progress').value = step + 1;
  el('progress').textContent = (step + 1) + ' / 12';
  el('progress').setAttribute('aria-valuetext', '12단계 중 ' + (step + 1) + '단계');
  const key = day + ':' + step;
  if (key !== radioRenderedKey) {
    radioRenderedKey = key;
    const chunks = isJa ? radioJapaneseChunks(day, step) : radioEnglishChunks(day, step);
    const line = el('line');
    line.dataset.long = String(chunks.length > 4 || set.lines[step].length > (isJa ? 30 : 65));
    line.replaceChildren(...chunks.map(([sourceText, glossText]) => {
      const unit = document.createElement('span');
      unit.className = 'radio-unit';
      unit.dataset.wide = String(sourceText.length >= (isJa ? 10 : 21));
      const source = document.createElement('span');
      source.className = 'radio-source';
      source.textContent = sourceText;
      const gloss = document.createElement('span');
      gloss.className = 'radio-gloss';
      gloss.lang = 'ko';
      gloss.textContent = glossText;
      unit.append(source, gloss);
      return unit;
    }));
    el('meaning').textContent = meanings(day)[step];
    el('radioMain').scrollTop = 0;
  }
  radioBuildList();
  Array.from(el('list').children).forEach((item, index) => {
    if (index === step) item.setAttribute('aria-current', 'step');
    else item.removeAttribute('aria-current');
  });
  el('playLabel').textContent = running ? '잠시 멈추기' : (step || round > 1 || phase ? '계속 듣기' : '오늘 문장 듣기');
  el('play').setAttribute('aria-pressed', String(running));
}

function radioJumpTo(index) {
  if (!Number.isInteger(index) || index < 0 || index > 11) return;
  const resume = running;
  stop();
  refresh();
  step = index;
  phase = 0;
  show();
  el('stepsDialog').close();
  el('status').textContent = (step + 1) + '단계입니다.';
  if (resume) start();
}

function radioInit() {
  el('languageSelect').value = target;
  document.body.dataset.language = target;
  el('languageSelect').onchange = () => {
    stop();
    location.href = el('languageSelect').value === 'ja' ? '/ja' : '/';
  };
  for (const name of ['settings', 'steps']) {
    const dialog = el(name + 'Dialog'), open = el(name + 'Open');
    open.onclick = () => dialog.showModal();
    el(name + 'Close').onclick = event => { event.preventDefault(); dialog.close(); };
    dialog.addEventListener('close', () => open.focus());
  }
  el('speed').onchange = () => {
    const rate = Number(el('speed').value);
    if ([0.75, 0.9, 1.1].includes(rate) && running && !boraAudio.loop) boraAudio.playbackRate = rate;
  };
  // Buffering and pauses stop the motion immediately, including native interruptions.
  boraAudio.addEventListener('waiting', () => radioSetPlayback(false));
  boraAudio.addEventListener('pause', () => radioSetPlayback(false));
}
