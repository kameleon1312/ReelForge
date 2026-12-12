/* ReelForge - edytor wideo: oś czasu, inspektor, podgląd klatek, lektor AI, napisy. */
(function () {
  'use strict';
  const boot = JSON.parse(document.getElementById('edBoot').textContent);
  const O = boot.options;
  const $ = (id) => document.getElementById(id);
  const clone = (x) => JSON.parse(JSON.stringify(x));
  const fmt = (x, d = 1) => (Math.round(x * 10 ** d) / 10 ** d).toFixed(d).replace('.', ',');
  const clamp = (v, a, b) => Math.max(a, Math.min(b, v));

  // ------------------------------------------------------------------ stan
  let spec = normalize(clone(boot.spec));
  let assets = boot.assets;
  let sel = 0;          // wybrana scena
  let head = 0;         // głowica (s, oś całego filmu)
  let pps = 80;         // pikseli na sekundę
  const L = 66;         // kolumna z nazwami ścieżek (px)
  let dirty = false;
  const undo = [], redo = [];
  let lastSnap = JSON.stringify(spec);

  function normalize(s) {
    s.format = s.format || '9:16';
    s.fps = s.fps || 30;
    s.scenes = s.scenes || [];
    s.transition = s.transition || 'fade';
    if (s.transition_duration == null) s.transition_duration = 0.35;
    s.subtitles = s.subtitles || [];
    s.subtitle_style = s.subtitle_style || 'classic';
    s.subtitle_position = s.subtitle_position || 'lower';
    s.look = s.look || 'none';
    s.scenes.forEach((sc) => {
      sc.background = Object.assign({ type: 'gradient', motion: 'zoom_in', start: 0, fit: 'cover', speed: 1, audio_volume: 0 }, sc.background || {});
      sc.texts = sc.texts || [];
      if (sc.dim == null) sc.dim = 0.25;
    });
    return s;
  }

  const assetById = (id) => assets.find((a) => a.id === id);
  // przejście WCHODZĄCE w scenę i (jak Storyboard.transition_into / cut_duration po stronie serwera)
  const DESIGNER_DUR = { cut: 0, punch: 0, whip_left: 0.24, whip_right: 0.24, whip_up: 0.24, whip_down: 0.24, flash: 0.22, glitch: 0.12, leak: 0.5, dip: 0.5 };
  const trInto = (i) => {
    if (i <= 0 || i >= spec.scenes.length) return 'cut';
    const tr = spec.scenes[i].transition || spec.transition;
    return tr === 'none' || tr === 'cut' ? 'cut' : tr;
  };
  const cutDur = (i) => {
    const tr = trInto(i);
    if (tr === 'cut' || tr === 'punch') return 0;
    const own = spec.scenes[i].transition_duration;
    if (own != null) return own;
    return tr in DESIGNER_DUR ? DESIGNER_DUR[tr] : spec.transition_duration;
  };
  const td = () => { let m = 0; for (let i = 1; i < spec.scenes.length; i++) m = Math.max(m, cutDur(i)); return m; };
  function starts() {
    const out = []; let t = 0;
    spec.scenes.forEach((sc, i) => { if (i > 0) t -= cutDur(i); out.push(t); t += sc.duration; });
    return out;
  }
  const total = () => { const st = starts(); const n = spec.scenes.length; return n ? Math.max(0, st[n - 1] + spec.scenes[n - 1].duration) : 0; };
  function locate(t) {
    const st = starts();
    let i = 0;
    for (let k = 0; k < st.length; k++) if (st[k] <= t + 1e-6) i = k;
    return { i, local: clamp(t - st[i], 0, spec.scenes[i].duration - 0.01) };
  }
  const minDur = () => Math.max(0.4, td() * 2 + 0.25);

  // ------------------------------------------------------------------ historia
  function commit() {
    const snap = JSON.stringify(spec);
    if (snap === lastSnap) return;
    undo.push(lastSnap);
    if (undo.length > 150) undo.shift();
    redo.length = 0;
    lastSnap = snap;
    setDirty(true);
  }
  function restore(snap) {
    spec = JSON.parse(snap); lastSnap = snap;
    sel = clamp(sel, 0, spec.scenes.length - 1);
    setDirty(true); renderAll();
  }
  $('edUndo').onclick = () => { if (undo.length) { redo.push(lastSnap); restore(undo.pop()); } };
  $('edRedo').onclick = () => { if (redo.length) { undo.push(lastSnap); restore(redo.pop()); } };

  function setDirty(v) {
    dirty = v;
    $('edState').textContent = v ? 'Niezapisane zmiany' : 'Zapisano';
    $('edState').className = 'ed-save-state' + (v ? ' warn' : ' ok');
  }

  // ------------------------------------------------------------------ narzędzia UI
  function h(tag, attrs, ...kids) {
    const el = document.createElement(tag);
    for (const [k, v] of Object.entries(attrs || {})) {
      if (v == null || v === false) continue;
      if (k.startsWith('on')) el.addEventListener(k.slice(2), v);
      else if (k === 'class') el.className = v;
      else if (k === 'html') el.innerHTML = v;
      else if (k === 'style') el.style.cssText = v;
      else el.setAttribute(k, v === true ? '' : v);
    }
    for (const kid of kids.flat()) if (kid != null && kid !== false) el.append(kid.nodeType ? kid : document.createTextNode(kid));
    return el;
  }
  function toast(msg, kind) {
    const t = $('edToast');
    t.textContent = msg; t.className = 'ed-toast ' + (kind || ''); t.hidden = false;
    clearTimeout(toast._t); toast._t = setTimeout(() => (t.hidden = true), kind === 'error' ? 7000 : 3200);
  }
  function field(label, input, hint) {
    return h('div', { class: 'field' }, h('label', {}, label, hint ? h('span', { class: 'hint' }, ' - ' + hint) : null), input);
  }
  function select(options, value, onchange) {
    const s = h('select', { onchange: (e) => onchange(e.target.value) });
    options.forEach(([v, l]) => s.append(h('option', { value: v, selected: String(v) === String(value) }, l)));
    return s;
  }
  function slider(min, max, step, value, onchange, unit = '') {
    const out = h('span', { class: 'ed-val' }, fmt(value, step < 0.1 ? 2 : 1) + unit);
    const r = h('input', { type: 'range', min, max, step, value });
    r.addEventListener('input', () => { out.textContent = fmt(+r.value, step < 0.1 ? 2 : 1) + unit; onchange(+r.value, false); });
    r.addEventListener('change', () => onchange(+r.value, true));
    return h('div', { class: 'ed-slider' }, r, out);
  }
  function num(value, step, min, max, onchange) {
    const i = h('input', { type: 'number', value, step, min, max });
    i.addEventListener('change', () => { const v = parseFloat(String(i.value).replace(',', '.')); if (!isNaN(v)) onchange(clamp(v, min, max)); });
    return i;
  }
  async function api(url, body, method = 'POST') {
    const r = await fetch(url, { method, headers: { 'Content-Type': 'application/json' }, body: body ? JSON.stringify(body) : undefined });
    const ct = r.headers.get('content-type') || '';
    const data = ct.includes('json') ? await r.json() : await r.blob();
    if (!r.ok) throw new Error((data && data.error) || ('Błąd ' + r.status));
    return data;
  }
  async function runJob(url, body, onMsg) {
    let job = await api(url, body);
    while (job.status === 'running') {
      onMsg && onMsg(job.message);
      await new Promise((r) => setTimeout(r, 800));
      job = await api('/api/jobs/' + job.id, null, 'GET');
    }
    if (job.status === 'error') throw new Error(job.error || 'Błąd zadania');
    return job.result;
  }

  // ------------------------------------------------------------------ zakładki
  document.querySelectorAll('.ed-tabs').forEach((tabs) => {
    tabs.addEventListener('click', (e) => {
      const b = e.target.closest('button[data-tab]'); if (!b) return;
      tabs.querySelectorAll('button').forEach((x) => x.classList.toggle('active', x === b));
      const scope = tabs.parentElement;
      scope.querySelectorAll(':scope > [data-pane]').forEach((p) => (p.hidden = p.dataset.pane !== b.dataset.tab));
      if (b.dataset.tab === 'final') loadFinal();
    });
  });
  function showInsp(tab) { document.querySelector(`.ed-tabs[data-group="insp"] button[data-tab="${tab}"]`).click(); }

  // ------------------------------------------------------------------ podgląd klatki
  let frameReq = 0, frameBusy = false, framePending = false;
  function refreshFrame() {
    if (frameBusy) { framePending = true; return; }
    frameBusy = true; framePending = false;
    const my = ++frameReq;
    const { i, local } = locate(head);
    $('edBusy').classList.add('on');
    api('/api/preview-frame', { spec, scene: i, t: local, width: 540 })
      .then((blob) => {
        if (my !== frameReq) return;
        const url = URL.createObjectURL(blob);
        const img = $('edFrame'); const old = img.src;
        img.onload = () => { if (old && old.startsWith('blob:')) URL.revokeObjectURL(old); };
        img.src = url;
      })
      .catch((e) => toast(e.message, 'error'))
      .finally(() => { frameBusy = false; $('edBusy').classList.remove('on'); if (framePending) refreshFrame(); if (playing) playStep(); });
  }
  let frameTimer;
  const frameSoon = () => { clearTimeout(frameTimer); frameTimer = setTimeout(refreshFrame, 220); };

  // odtwarzanie podglądu (klatka po klatce)
  let playing = false, playT0 = 0, playH0 = 0;
  function playStep() {
    if (!playing) return;
    const t = playH0 + (performance.now() - playT0) / 1000;
    if (t >= total()) { stop(); head = 0; drawHead(); frameSoon(); return; }
    head = t; drawHead(); refreshFrame();
  }
  function play() { if (playing) return stop(); playing = true; playT0 = performance.now(); playH0 = head >= total() - 0.05 ? 0 : head; $('edPlay').textContent = '❚❚'; playStep(); }
  function stop() { playing = false; $('edPlay').textContent = '▶'; }
  $('edPlay').onclick = play;

  // ------------------------------------------------------------------ biblioteka (bin)
  function renderBin() {
    const media = $('edMedia'); media.innerHTML = '';
    assets.filter((a) => a.kind !== 'audio').forEach((a) => {
      const el = h('div', { class: 'ed-asset', draggable: 'true', title: a.name + (a.description ? '\n' + a.description : '') },
        h('div', { class: 'th', style: `background-image:url('${a.thumb}')` }),
        a.kind === 'video' ? h('span', { class: 'ed-badge' }, '▶ ' + fmt(a.duration || 0) + ' s') : null,
        h('div', { class: 'nm' }, a.name));
      el.onclick = () => setBackground(a);
      el.addEventListener('dragstart', (e) => { e.dataTransfer.setData('text/asset', a.id); e.dataTransfer.effectAllowed = 'copy'; });
      media.append(el);
    });
    if (!media.children.length) media.append(h('p', { class: 'ed-hint' }, 'Brak zdjęć i klipów - dodaj pliki przyciskiem powyżej.'));

    const audio = $('edAudio'); audio.innerHTML = '';
    assets.filter((a) => a.kind === 'audio').forEach((a) => {
      const isMusic = spec.music && spec.music.asset_id === a.id;
      const isVo = spec.voiceover && spec.voiceover.asset_id === a.id;
      audio.append(h('div', { class: 'ed-audio' + (isMusic || isVo ? ' on' : '') },
        h('div', { class: 'grow' }, h('b', {}, a.name), h('small', { class: 'muted' }, ' ' + fmt(a.duration || 0) + ' s')),
        h('audio', { src: a.url, controls: true, preload: 'none' }),
        h('div', { class: 'row', style: 'gap:6px' },
          h('button', { class: 'btn sm' + (isMusic ? ' primary' : ''), onclick: () => { spec.music = isMusic ? null : { asset_id: a.id, volume: 1, start: 0 }; commit(); renderAll(); } }, isMusic ? '✓ Muzyka' : 'Jako muzyka'),
          h('button', { class: 'btn sm' + (isVo ? ' primary' : ''), onclick: () => { spec.voiceover = isVo ? null : { asset_id: a.id, volume: 1, start: 0 }; commit(); renderAll(); } }, isVo ? '✓ Lektor' : 'Jako lektor'))));
    });
    if (!audio.children.length) audio.append(h('p', { class: 'ed-hint' }, 'Brak plików audio. Dodaj muzykę w zakładce Media albo wygeneruj lektora AI.'));
  }

  function setBackground(a) {
    const sc = spec.scenes[sel]; if (!sc) return;
    sc.background = Object.assign(sc.background, { type: 'asset', asset_id: a.id, start: 0 });
    if (a.kind === 'video') {
      sc.background.motion = 'none';
      if (a.width && a.height && a.width > a.height) sc.background.fit = 'contain_blur';
      if (a.duration && a.duration < sc.duration) sc.duration = clamp(Math.round(a.duration * 10) / 10, minDur(), 30);
    } else if (sc.background.motion === 'none') sc.background.motion = 'zoom_in';
    commit(); renderAll();
  }

  $('edUpload').addEventListener('change', async (e) => {
    const files = [...e.target.files]; if (!files.length) return;
    const fd = new FormData(); files.forEach((f) => fd.append('files', f));
    toast('Wysyłam ' + files.length + ' plik(ów)…');
    const r = await fetch('/library/upload', { method: 'POST', body: fd, headers: { Accept: 'application/json' } });
    let d = {}; try { d = await r.json(); } catch (_) { /* */ }
    if (!r.ok) return toast('Nie udało się wysłać plików', 'error');
    assets = await api('/api/assets', null, 'GET');
    renderBin();
    toast(d.errors && d.errors.length ? 'Błędy: ' + d.errors.join('; ') : 'Dodano do biblioteki', d.errors && d.errors.length ? 'error' : 'ok');
    e.target.value = '';
  });

  // ------------------------------------------------------------------ oś czasu
  function renderTimeline() {
    const st = starts(), T = total();
    const width = Math.max(T * pps + 200, $('edTlScroll').clientWidth - 10);
    $('edTl').style.width = width + L + 'px';
    const ruler = $('edRuler'); ruler.innerHTML = '';
    const step = pps > 120 ? 0.5 : pps > 50 ? 1 : 2;
    for (let t = 0; t <= T + 3; t += step) {
      ruler.append(h('span', { class: 'tick' + (t % (step * 2) === 0 ? ' big' : ''), style: `left:${L + t * pps}px` }, t % (step * 2) === 0 ? fmt(t, 0) + 's' : ''));
    }
    // sceny
    const tv = $('edTrackV'); tv.querySelectorAll('.ed-clip').forEach((x) => x.remove());
    const tt = $('edTrackT'); tt.querySelectorAll('.ed-mark').forEach((x) => x.remove());
    spec.scenes.forEach((sc, i) => {
      const a = sc.background.type === 'asset' ? assetById(sc.background.asset_id) : null;
      const bgStyle = a && a.thumb ? `background-image:url('${a.thumb}')` : `background:linear-gradient(160deg, ${sc.background.color || boot.brand.secondary}, ${sc.background.color2 || boot.brand.dark})`;
      const clip = h('div', { class: 'ed-clip' + (i === sel ? ' sel' : ''), style: `left:${L + st[i] * pps}px;width:${sc.duration * pps}px`, draggable: 'true' },
        h('div', { class: 'bg', style: bgStyle }),
        h('div', { class: 'lbl' }, `${i + 1}. ${(sc.texts[0] && sc.texts[0].text) || (a ? a.name : 'Gradient')}`),
        h('div', { class: 'dur' }, fmt(sc.duration) + ' s'),
        h('div', { class: 'grip', title: 'Przeciągnij, aby zmienić długość' }));
      clip.addEventListener('click', (e) => { if (e.target.classList.contains('grip')) return; selectScene(i, true); });
      clip.addEventListener('dragstart', (e) => { if (resizing) { e.preventDefault(); return; } e.dataTransfer.setData('text/scene', String(i)); e.dataTransfer.effectAllowed = 'move'; });
      clip.querySelector('.grip').addEventListener('pointerdown', (e) => startResize(e, i));
      tv.append(clip);
      sc.texts.forEach((tx) => {
        const s0 = st[i] + tx.start, e0 = st[i] + (tx.end == null ? sc.duration : tx.end);
        const m = h('div', { class: 'ed-mark', style: `left:${L + s0 * pps}px;width:${Math.max(4, (e0 - s0) * pps)}px`, title: tx.text }, tx.text);
        m.onclick = () => { selectScene(i, false); showInsp('texts'); };
        tt.append(m);
      });
    });
    // napisy
    const ts = $('edTrackS'); ts.querySelectorAll('.ed-mark').forEach((x) => x.remove());
    spec.subtitles.forEach((c) => {
      const m = h('div', { class: 'ed-mark sub', style: `left:${L + c.start * pps}px;width:${Math.max(3, (c.end - c.start) * pps)}px`, title: c.text }, c.text);
      m.onclick = () => { head = c.start; drawHead(); frameSoon(); showInsp('subs'); };
      ts.append(m);
    });
    // audio
    for (const [id, key, cls] of [['edTrackVo', 'voiceover', 'vo'], ['edTrackM', 'music', 'mus']]) {
      const tr = $(id); tr.querySelectorAll('.ed-mark').forEach((x) => x.remove());
      const ref = spec[key];
      if (ref) {
        const a = assetById(ref.asset_id);
        const len = key === 'music' ? T : Math.min(T, Math.max(0.5, ((a && a.duration) || T) - (ref.start || 0)));
        const m = h('div', { class: 'ed-mark ' + cls, style: `left:${L}px;width:${len * pps}px` }, (key === 'music' ? '♪ ' : '🎙 ') + (a ? a.name : ref.asset_id));
        m.onclick = () => showInsp('project');
        tr.append(m);
      }
    }
    drawHead();
    $('edDur').textContent = fmt(T) + ' s';
  }

  function drawHead() {
    $('edPlayhead').style.left = L + head * pps + 'px';
    $('edTime').textContent = fmt(head) + ' / ' + fmt(total()) + ' s';
  }

  // przewijanie głowicy kliknięciem w linijkę / pustą ścieżkę
  $('edTl').addEventListener('pointerdown', (e) => {
    if (e.target.closest('.ed-clip, .ed-mark, .ed-track-l')) return;
    const rect = $('edTl').getBoundingClientRect();
    const move = (ev) => { head = clamp((ev.clientX - rect.left - L) / pps, 0, total()); drawHead(); frameSoon(); };
    move(e);
    const up = () => { window.removeEventListener('pointermove', move); window.removeEventListener('pointerup', up); const { i } = locate(head); if (i !== sel) selectScene(i, false); };
    window.addEventListener('pointermove', move); window.addEventListener('pointerup', up);
  });

  // zmiana kolejności scen i upuszczanie mediów
  const tv = $('edTrackV');
  tv.addEventListener('dragover', (e) => { e.preventDefault(); tv.classList.add('drop'); });
  tv.addEventListener('dragleave', () => tv.classList.remove('drop'));
  tv.addEventListener('drop', (e) => {
    e.preventDefault(); tv.classList.remove('drop');
    const rect = $('edTl').getBoundingClientRect();
    const t = (e.clientX - rect.left - L) / pps;
    const st = starts();
    let idx = spec.scenes.length;
    for (let k = 0; k < st.length; k++) if (t < st[k] + spec.scenes[k].duration / 2) { idx = k; break; }
    const sceneIdx = e.dataTransfer.getData('text/scene');
    const assetId = e.dataTransfer.getData('text/asset');
    if (sceneIdx !== '') {
      const from = +sceneIdx; if (from === idx || from + 1 === idx) return;
      const [sc] = spec.scenes.splice(from, 1);
      const to = idx > from ? idx - 1 : idx;
      spec.scenes.splice(to, 0, sc); sel = to;
    } else if (assetId) {
      const a = assetById(assetId); if (!a) return;
      spec.scenes.splice(idx, 0, newScene()); sel = idx;
      setBackground(a); return;
    }
    commit(); renderAll();
  });

  let resizing = false;
  function startResize(e, i) {
    e.preventDefault(); e.stopPropagation(); resizing = true;
    const x0 = e.clientX, d0 = spec.scenes[i].duration;
    selectScene(i, false);
    const move = (ev) => {
      spec.scenes[i].duration = clamp(Math.round((d0 + (ev.clientX - x0) / pps) * 10) / 10, minDur(), 30);
      renderTimeline();
    };
    const up = () => { resizing = false; window.removeEventListener('pointermove', move); window.removeEventListener('pointerup', up); fixTexts(spec.scenes[i]); commit(); renderAll(); };
    window.addEventListener('pointermove', move); window.addEventListener('pointerup', up);
  }
  function fixTexts(sc) {
    sc.texts.forEach((t) => {
      if (t.start >= sc.duration - 0.2) t.start = Math.max(0, Math.round((sc.duration - 0.8) * 10) / 10);
      if (t.end != null && (t.end > sc.duration || t.end <= t.start)) t.end = null;
    });
  }

  function newScene() {
    return { duration: 2.5, background: { type: 'gradient', motion: 'zoom_in', start: 0, fit: 'cover', speed: 1, audio_volume: 0 }, texts: [], dim: 0.25 };
  }
  $('edAddScene').onclick = () => { spec.scenes.splice(sel + 1, 0, newScene()); sel = sel + 1; commit(); selectScene(sel, true); renderAll(); };
  $('edDupScene').onclick = () => { if (spec.scenes.length >= 40) return; spec.scenes.splice(sel + 1, 0, clone(spec.scenes[sel])); sel++; commit(); renderAll(); };
  $('edDelScene').onclick = () => {
    if (spec.scenes.length <= 1) return toast('Film musi mieć co najmniej jedną scenę', 'error');
    spec.scenes.splice(sel, 1); sel = clamp(sel, 0, spec.scenes.length - 1); commit(); renderAll();
  };
  $('edSplitScene').onclick = () => {
    const { i, local } = locate(head); const sc = spec.scenes[i];
    if (local < minDur() || sc.duration - local < minDur()) return toast('Za blisko krawędzi sceny, aby ją podzielić', 'error');
    const b = clone(sc);
    const cut = Math.round(local * 10) / 10;
    sc.duration = cut; b.duration = Math.round((b.duration - cut) * 10) / 10;
    if (b.background.type === 'asset') b.background.start = Math.round((b.background.start + cut * (b.background.speed || 1)) * 100) / 100;
    sc.texts = sc.texts.filter((t) => t.start < cut);
    b.texts = b.texts.filter((t) => t.end == null || t.end > cut).map((t) => Object.assign(t, { start: Math.max(0, Math.round((t.start - cut) * 10) / 10), end: t.end == null ? null : Math.round((t.end - cut) * 10) / 10 }));
    fixTexts(sc); fixTexts(b);
    spec.scenes.splice(i + 1, 0, b); sel = i + 1; commit(); renderAll();
  };
  $('edZoom').addEventListener('input', (e) => { pps = +e.target.value; renderTimeline(); });

  function selectScene(i, moveHead) {
    sel = clamp(i, 0, spec.scenes.length - 1);
    if (moveHead) { head = starts()[sel] + Math.min(0.6, spec.scenes[sel].duration / 2); }
    renderTimeline(); renderInspector(); frameSoon();
  }

  // ------------------------------------------------------------------ inspektor: scena
  const changed = (final = true) => { if (final) commit(); renderTimeline(); frameSoon(); };

  function renderScene() {
    const box = $('edScene'); box.innerHTML = '';
    const sc = spec.scenes[sel]; if (!sc) return;
    const bg = sc.background;
    const a = bg.type === 'asset' ? assetById(bg.asset_id) : null;
    box.append(h('h3', {}, `Scena ${sel + 1} z ${spec.scenes.length}`));
    box.append(field('Długość', slider(minDur(), 15, 0.1, sc.duration, (v, fin) => { sc.duration = v; fixTexts(sc); changed(fin); }, ' s')));
    box.append(field('Tło', select([['asset', 'Zdjęcie / klip'], ['gradient', 'Gradient marki'], ['color', 'Jednolity kolor']], bg.type, (v) => {
      bg.type = v; if (v === 'asset' && !bg.asset_id) { toast('Wybierz zdjęcie lub klip z panelu Media'); bg.type = 'gradient'; }
      commit(); renderAll();
    })));
    if (bg.type === 'asset' && a) {
      box.append(h('div', { class: 'ed-current' }, h('div', { class: 'th', style: `background-image:url('${a.thumb}')` }), h('div', {}, h('b', {}, a.name), h('br'), h('small', { class: 'muted' }, a.kind === 'video' ? 'Klip ' + fmt(a.duration || 0) + ' s' : 'Zdjęcie'))));
      box.append(field('Kadrowanie', select(O.fits, bg.fit, (v) => { bg.fit = v; changed(); })));
      if (a.kind === 'image') box.append(field('Ruch kamery', select(O.motions, bg.motion, (v) => { bg.motion = v; changed(); })));
      if (a.kind === 'video') {
        const maxStart = Math.max(0, (a.duration || 0) - 0.5);
        box.append(field('Początek fragmentu', slider(0, maxStart || 0.1, 0.1, bg.start, (v, fin) => { bg.start = v; changed(fin); }, ' s')));
        box.append(field('Prędkość', select([[0.25, '0,25× (mocne zwolnienie)'], [0.5, '0,5× (zwolnienie)'], [0.75, '0,75×'], [1, '1× (normalnie)'], [1.25, '1,25×'], [1.5, '1,5×'], [2, '2× (przyspieszenie)'], [3, '3×'], [4, '4×']], bg.speed, (v) => { bg.speed = +v; changed(); })));
        box.append(field('Oryginalny dźwięk klipu', slider(0, 2, 0.05, bg.audio_volume || 0, (v, fin) => { bg.audio_volume = v; if (fin) commit(); }), 'np. mowa do kamery'));
        box.append(h('button', { class: 'btn sm', onclick: () => silenceCut(a) }, '✂ Wytnij pauzy z tego klipu'));
      }
    } else if (bg.type !== 'asset') {
      const c1 = h('input', { type: 'color', value: bg.color || boot.brand.secondary });
      const c2 = h('input', { type: 'color', value: bg.color2 || boot.brand.dark });
      c1.addEventListener('input', () => { bg.color = c1.value; changed(false); }); c1.addEventListener('change', () => commit());
      c2.addEventListener('input', () => { bg.color2 = c2.value; changed(false); }); c2.addEventListener('change', () => commit());
      box.append(field('Kolory', h('div', { class: 'row' }, c1, bg.type === 'gradient' ? c2 : null, h('button', { class: 'btn sm ghost', onclick: () => { delete bg.color; delete bg.color2; commit(); renderAll(); } }, 'Kolory marki'))));
    }
    if (bg.type === 'asset' && a && a.kind === 'video') {
      box.append(field('Rampa prędkości', select(O.ramps, bg.ramp || 'none', (v) => { bg.ramp = v; changed(); }), 'zwolnienie w kulminacji ujęcia'));
    }
    if (sel > 0) {
      box.append(h('h3', { style: 'margin-top:14px' }, 'Wejście w scenę'));
      box.append(field('Przejście', select([['', 'Jak w projekcie'], ...O.transitions], sc.transition || '', (v) => {
        sc.transition = v || null; sc.transition_duration = null; changed(); renderScene();
      })));
      const tr = trInto(sel);
      if (tr !== 'cut' && tr !== 'punch') box.append(field('Długość przejścia', slider(0.08, 1.2, 0.02, cutDur(sel), (v, fin) => { sc.transition_duration = v; changed(fin); }, ' s')));
    }
    sc.effects = sc.effects || [];
    box.append(field('Efekty sceny', h('div', { class: 'row', style: 'gap:6px' }, ...O.effects.map(([k, l]) => {
      const cb = h('input', { type: 'checkbox', checked: sc.effects.includes(k) });
      cb.onchange = () => { sc.effects = cb.checked ? [...sc.effects, k] : sc.effects.filter((x) => x !== k); changed(); };
      return h('label', { class: 'check', style: 'font-size:12.5px' }, cb, ' ' + l);
    }))));
    box.append(field('Filtr', select([['', 'Jak w projekcie'], ...O.looks], bg.look || '', (v) => { bg.look = v || null; changed(); })));
    box.append(field('Przyciemnienie pod tekst', slider(0, 0.85, 0.05, sc.dim, (v, fin) => { sc.dim = v; changed(fin); })));
  }

  async function silenceCut(a) {
    toast('Wycinam pauzy…');
    try {
      const res = await runJob('/api/assets/' + a.id + '/remove-silence', {}, (m) => toast(m));
      assets = await api('/api/assets', null, 'GET');
      const sc = spec.scenes[sel];
      sc.background.asset_id = res.asset.id; sc.background.start = 0;
      if (res.asset.duration) sc.duration = clamp(Math.round(res.asset.duration * 10) / 10, minDur(), 30);
      sc.background.audio_volume = sc.background.audio_volume || 1;
      commit(); renderAll(); toast(res.message, 'ok');
    } catch (e) { toast(e.message, 'error'); }
  }

  // ------------------------------------------------------------------ inspektor: teksty
  function renderTexts() {
    const box = $('edTexts'); box.innerHTML = '';
    const sc = spec.scenes[sel]; if (!sc) return;
    box.append(h('h3', {}, `Teksty w scenie ${sel + 1}`));
    sc.texts.forEach((tx, k) => {
      const ta = h('textarea', { rows: 2, maxlength: 400 }, tx.text);
      ta.addEventListener('input', () => { tx.text = ta.value || ' '; changed(false); });
      ta.addEventListener('change', () => { if (!ta.value.trim()) { ta.value = 'Tekst'; tx.text = 'Tekst'; } commit(); });
      box.append(h('div', { class: 'ed-text' },
        h('div', { class: 'row', style: 'justify-content:space-between' }, h('b', {}, 'Tekst ' + (k + 1)),
          h('div', { class: 'row', style: 'gap:4px' },
            k > 0 ? h('button', { class: 'btn sm ghost', title: 'W górę', onclick: () => { sc.texts.splice(k - 1, 0, sc.texts.splice(k, 1)[0]); commit(); renderAll(); } }, '↑') : null,
            h('button', { class: 'btn sm ghost', title: 'Usuń', onclick: () => { sc.texts.splice(k, 1); commit(); renderAll(); } }, '✕'))),
        ta,
        h('div', { class: 'grid g2' },
          field('Styl', select(O.styles, tx.style || 'title', (v) => { tx.style = v; changed(); })),
          field('Pozycja', select(O.positions, tx.position || 'center', (v) => { tx.position = v; changed(); })),
          field('Animacja', select(O.animations, tx.animation || 'fade', (v) => { tx.animation = v; changed(); })),
          field('Od / do (s)', h('div', { class: 'row', style: 'gap:4px' },
            num(tx.start || 0, 0.1, 0, sc.duration - 0.1, (v) => { tx.start = v; fixTexts(sc); changed(); }),
            num(tx.end == null ? '' : tx.end, 0.1, 0.1, sc.duration, (v) => { tx.end = v >= sc.duration - 0.01 ? null : v; fixTexts(sc); changed(); }))))));
    });
    if (sc.texts.length < 6) {
      box.append(h('div', { class: 'row', style: 'gap:6px;flex-wrap:wrap' },
        ...[['hook', 'Haczyk', 'pop'], ['title', 'Tytuł', 'slide_up'], ['body', 'Akapit', 'fade'], ['price', 'Cena', 'pop'], ['cta', 'CTA', 'pop'], ['badge', 'Etykieta', 'fade']].map(([st, l, an]) =>
          h('button', { class: 'btn sm', onclick: () => {
            const pos = { hook: 'upper', title: 'center', body: 'center', price: 'center', cta: 'lower', badge: 'top' }[st];
            sc.texts.push({ text: { hook: 'MOCNY HACZYK', price: '199 zł|129 zł', cta: 'Link w bio' }[st] || l, style: st, position: pos, animation: an, start: 0, end: null });
            commit(); renderAll();
          } }, '+ ' + l))));
    }
    box.append(h('p', { class: 'ed-hint' }, 'Cena z przekreśleniem: „199 zł|129 zł”. Tekst nie wejdzie w strefę przycisków aplikacji - system pilnuje bezpiecznych marginesów.'));
  }

  // ------------------------------------------------------------------ inspektor: projekt
  function renderProject() {
    const box = $('edProject'); box.innerHTML = '';
    box.append(h('h3', {}, 'Projekt'));
    box.append(field('Przejścia między scenami', select(O.transitions, spec.transition, (v) => { spec.transition = v; changed(); }), 'domyślne - każda scena może mieć własne'));
    if (spec.transition !== 'none' && spec.transition !== 'cut') box.append(field('Długość przejścia', slider(0.1, 1, 0.05, spec.transition_duration, (v, fin) => { spec.transition_duration = v; changed(fin); }, ' s')));
    const sfx = h('input', { type: 'checkbox', checked: spec.auto_sfx !== false });
    sfx.onchange = () => { spec.auto_sfx = sfx.checked; changed(); };
    box.append(h('label', { class: 'check' }, sfx, ' Sound design przejść (whoosh, uderzenia)'));
    const lb = h('input', { type: 'checkbox', checked: !!spec.letterbox });
    lb.onchange = () => { spec.letterbox = lb.checked; changed(); };
    box.append(h('label', { class: 'check' }, lb, ' Kinowe pasy'));
    box.append(field('Ziarno filmowe', slider(0, 1, 0.05, spec.grain || 0, (v, fin) => { spec.grain = v; changed(fin); })));
    box.append(field('Filtr całego filmu', select(O.looks, spec.look, (v) => { spec.look = v; changed(); })));
    const pb = h('input', { type: 'checkbox', checked: !!spec.progress_bar });
    pb.onchange = () => { spec.progress_bar = pb.checked; changed(); };
    box.append(h('label', { class: 'check' }, pb, ' Pasek postępu u góry'));
    box.append(field('Logo (znak wodny)', select([['', 'Wg profilu marki'], ['1', 'Pokaż'], ['0', 'Ukryj']], spec.watermark == null ? '' : spec.watermark ? '1' : '0', (v) => { spec.watermark = v === '' ? null : v === '1'; changed(); })));

    box.append(h('h3', { style: 'margin-top:14px' }, '♪ Muzyka'));
    const audios = assets.filter((x) => x.kind === 'audio');
    box.append(field('Utwór', select([['', 'Bez muzyki'], ...audios.map((x) => [x.id, x.name])], spec.music ? spec.music.asset_id : '', (v) => { spec.music = v ? Object.assign({ volume: 1, start: 0 }, spec.music || {}, { asset_id: v }) : null; commit(); renderAll(); })));
    if (spec.music) {
      const m = spec.music;
      box.append(field('Głośność', slider(0, 2, 0.05, m.volume, (v, fin) => { m.volume = v; if (fin) commit(); })));
      box.append(field('Start utworu od', slider(0, Math.max(1, ((assetById(m.asset_id) || {}).duration || 60) - 3), 0.5, m.start || 0, (v, fin) => { m.start = v; if (fin) commit(); }, ' s')));
      const bs = h('input', { type: 'checkbox', checked: !!spec.beat_sync });
      bs.onchange = () => { spec.beat_sync = bs.checked; commit(); };
      box.append(h('label', { class: 'check' }, bs, ' Cięcia na beat muzyki'));
      const bpm = h('small', { class: 'muted' });
      box.append(h('div', { class: 'row' }, h('button', { class: 'btn sm', onclick: async () => {
        bpm.textContent = 'Analizuję…';
        try {
          const r = await api(`/api/assets/${m.asset_id}/beats?start=${m.start || 0}`, null, 'GET');
          const beat = 60 / r.bpm;
          bpm.textContent = `${fmt(r.bpm, 0)} BPM · beat ${fmt(beat, 2)} s · scena na 4 beaty = ${fmt(beat * 4, 2)} s`;
          bpm.dataset.beat = beat;
        } catch (e) { bpm.textContent = e.message; }
      } }, 'Zbadaj tempo'), bpm));
    }
    box.append(h('h3', { style: 'margin-top:14px' }, '🎙 Lektor'));
    box.append(field('Nagranie', select([['', 'Bez lektora'], ...audios.map((x) => [x.id, x.name])], spec.voiceover ? spec.voiceover.asset_id : '', (v) => { spec.voiceover = v ? Object.assign({ volume: 1, start: 0 }, spec.voiceover || {}, { asset_id: v }) : null; commit(); renderAll(); })));
    if (spec.voiceover) box.append(field('Głośność', slider(0, 2, 0.05, spec.voiceover.volume, (v, fin) => { spec.voiceover.volume = v; if (fin) commit(); })));
    box.append(h('p', { class: 'ed-hint' }, 'Muzyka automatycznie cichnie pod lektorem i mową z klipów.'));
  }

  // ------------------------------------------------------------------ inspektor: napisy
  function renderSubs() {
    const box = $('edSubs'); box.innerHTML = '';
    box.append(h('h3', {}, 'Napisy'));
    box.append(h('div', { class: 'grid g2' },
      field('Styl', select(O.subStyles, spec.subtitle_style, (v) => { spec.subtitle_style = v; changed(); })),
      field('Pozycja', select([['upper', 'Wyżej'], ['center', 'Środek'], ['lower', 'Niżej']], spec.subtitle_position, (v) => { spec.subtitle_position = v; changed(); }))));
    const btn = h('button', { class: 'btn primary', style: 'width:100%', disabled: !boot.features.speech }, '✨ Automatyczne napisy z mowy');
    btn.onclick = async () => {
      btn.disabled = true;
      try {
        const res = await runJob('/api/subtitles', { spec }, (m) => (btn.textContent = m));
        spec.subtitles = res.subtitles;
        if (spec.subtitle_style === 'classic') spec.subtitle_style = 'karaoke';
        commit(); renderAll(); toast(res.message, 'ok');
      } catch (e) { toast(e.message, 'error'); }
      btn.disabled = false; btn.textContent = '✨ Automatyczne napisy z mowy';
    };
    box.append(btn);
    if (!boot.features.speech) box.append(h('p', { class: 'ed-hint' }, 'Rozpoznawanie mowy wymaga pakietu faster-whisper.'));
    else box.append(h('p', { class: 'ed-hint' }, 'Rozpoznaje mowę z lektora i z klipów z włączonym dźwiękiem. Pierwsze użycie pobiera model mowy.'));

    const list = h('div', { class: 'ed-subs' });
    spec.subtitles.forEach((c, k) => {
      const inp = h('input', { type: 'text', value: c.text, maxlength: 120 });
      inp.addEventListener('input', () => { c.text = inp.value || ' '; c.words = []; changed(false); });
      inp.addEventListener('change', () => commit());
      list.append(h('div', { class: 'ed-sub' + (head >= c.start && head < c.end ? ' cur' : '') },
        h('button', { class: 'btn sm ghost', title: 'Przejdź', onclick: () => { head = c.start + 0.01; drawHead(); frameSoon(); } }, fmt(c.start)),
        inp,
        num(c.end, 0.1, c.start + 0.1, 180, (v) => { c.end = v; changed(); }),
        h('button', { class: 'btn sm ghost', title: 'Usuń', onclick: () => { spec.subtitles.splice(k, 1); commit(); renderAll(); } }, '✕')));
    });
    box.append(list);
    box.append(h('div', { class: 'row', style: 'gap:6px;margin-top:8px' },
      h('button', { class: 'btn sm', onclick: () => {
        const st = Math.round(head * 10) / 10;
        spec.subtitles.push({ text: 'Nowy napis', start: st, end: Math.min(total(), st + 1.5), words: [] });
        spec.subtitles.sort((a, b) => a.start - b.start); commit(); renderAll();
      } }, '+ Napis w miejscu głowicy'),
      spec.subtitles.length ? h('button', { class: 'btn sm ghost', onclick: () => { spec.subtitles = []; commit(); renderAll(); } }, 'Usuń wszystkie') : null));
  }

  function renderInspector() { renderScene(); renderTexts(); renderProject(); renderSubs(); }
  function renderAll() { renderBin(); renderTimeline(); renderInspector(); frameSoon(); }

  // ------------------------------------------------------------------ lektor AI
  const voiceSel = $('edTtsVoice');
  O.voices.forEach(([v, l]) => voiceSel.append(h('option', { value: v, selected: v === O.defaultVoice }, l)));
  const rate = $('edTtsRate');
  rate.addEventListener('input', () => ($('edTtsRateV').textContent = (rate.value > 0 ? '+' : '') + rate.value + '%'));
  rate.dispatchEvent(new Event('input'));
  $('edTtsText').addEventListener('input', (e) => {
    const words = e.target.value.trim().split(/\s+/).filter(Boolean).length;
    $('edTtsInfo').textContent = words ? `${words} słów · ok. ${fmt(words / (2.5 * (1 + rate.value / 100)))} s` : '';
  });
  if (!boot.features.tts) { $('edTtsGo').disabled = true; $('edTtsInfo').textContent = 'Lektor AI wymaga pakietu edge-tts.'; }
  $('edTtsGo').onclick = async () => {
    const text = $('edTtsText').value.trim();
    if (!text) return toast('Wpisz tekst lektora', 'error');
    const b = $('edTtsGo'); b.disabled = true;
    try {
      const res = await runJob('/api/tts', { text, voice: voiceSel.value, rate: +rate.value }, (m) => (b.textContent = m));
      assets = await api('/api/assets', null, 'GET');
      spec.voiceover = { asset_id: res.asset.id, volume: 1, start: 0 };
      if ($('edTtsFit').checked && res.asset.duration) fitToLength(res.asset.duration + 0.5);
      commit(); renderAll(); toast(res.message, 'ok');
      if ($('edTtsSubs').checked) {
        b.textContent = 'Dodaję napisy…';
        try {
          const subs = await runJob('/api/subtitles', { spec }, (m) => (b.textContent = m));
          spec.subtitles = subs.subtitles; spec.subtitle_style = spec.subtitle_style === 'classic' ? 'karaoke' : spec.subtitle_style;
          commit(); renderAll();
        } catch (e) { toast('Lektor gotowy, ale napisy: ' + e.message, 'error'); }
      }
    } catch (e) { toast(e.message, 'error'); }
    b.disabled = false; b.textContent = '✨ Generuj lektora';
  };
  function fitToLength(target) {
    const cur = total(); if (cur <= 0) return;
    let overlap = 0; for (let i = 1; i < spec.scenes.length; i++) overlap += cutDur(i);
    const sum = spec.scenes.reduce((a, s) => a + s.duration, 0);
    const k = (target + overlap) / sum;
    spec.scenes.forEach((s) => { s.duration = clamp(Math.round(s.duration * k * 10) / 10, minDur(), 30); fixTexts(s); });
  }

  // ------------------------------------------------------------------ zapis i render
  async function save(renderToo) {
    const body = { spec, title: $('edTitle').value, render: !!renderToo };
    try {
      await api(`/api/content/${boot.id}/spec`, body);
      setDirty(false);
      if (renderToo) { toast('Renderuję film…'); pollRender(); } else toast('Zapisano', 'ok');
    } catch (e) { toast(e.message, 'error'); }
  }
  $('edSave').onclick = () => save(false);
  $('edRender').onclick = () => save(true);
  $('edTitle').addEventListener('change', () => setDirty(true));

  async function pollRender() {
    $('edRender').disabled = true;
    for (;;) {
      await new Promise((r) => setTimeout(r, 1500));
      let st;
      try { st = await api(`/api/content/${boot.id}/status`, null, 'GET'); } catch (e) { continue; }
      if (st.status === 'rendering') { $('edState').textContent = 'Renderowanie…'; continue; }
      $('edRender').disabled = false;
      if (st.status === 'ready') {
        boot.video = st.video; setDirty(false);
        toast('Film gotowy (' + fmt(st.duration || 0) + ' s)', 'ok');
        document.querySelector('.ed-tabs[data-group="stage"] button[data-tab="final"]').click();
      } else { toast('Błąd renderu: ' + (st.error || ''), 'error'); setDirty(true); }
      return;
    }
  }
  function loadFinal() {
    const v = $('edVideo');
    $('edFinalEmpty').hidden = !!boot.video;
    v.hidden = !boot.video;
    if (boot.video && v.getAttribute('src') !== boot.video) v.src = boot.video + '?t=' + Date.now();
  }

  // ------------------------------------------------------------------ skróty
  document.addEventListener('keydown', (e) => {
    const typing = /INPUT|TEXTAREA|SELECT/.test(document.activeElement.tagName);
    const mod = e.ctrlKey || e.metaKey;
    if (mod && e.key.toLowerCase() === 's') { e.preventDefault(); save(false); return; }
    if (typing) return;
    if (mod && e.key.toLowerCase() === 'z') { e.preventDefault(); (e.shiftKey ? $('edRedo') : $('edUndo')).click(); }
    else if (mod && e.key.toLowerCase() === 'y') { e.preventDefault(); $('edRedo').click(); }
    else if (mod && e.key.toLowerCase() === 'd') { e.preventDefault(); $('edDupScene').click(); }
    else if (e.key === 'Delete' || e.key === 'Backspace') { e.preventDefault(); $('edDelScene').click(); }
    else if (e.key === ' ') { e.preventDefault(); play(); }
    else if (e.key.toLowerCase() === 's') { $('edSplitScene').click(); }
    else if (e.key === 'ArrowRight' || e.key === 'ArrowLeft') {
      e.preventDefault(); head = clamp(head + (e.key === 'ArrowRight' ? 1 : -1) * (e.shiftKey ? 1 : 0.1), 0, total()); drawHead(); frameSoon();
    }
  });
  window.addEventListener('beforeunload', (e) => { if (dirty) { e.preventDefault(); e.returnValue = ''; } });
  window.addEventListener('resize', renderTimeline);

  // start
  if (boot.status === 'rendering') pollRender();
  setDirty(false);
  selectScene(0, true);
  renderAll();
})();
