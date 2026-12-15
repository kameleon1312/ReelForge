/* ReelForge - galeria wyboru z animowanymi miniaturami (przejścia, efekty, filtry, style tekstu, czcionki). */
(function () {
  'use strict';
  const el = (tag, cls, text) => { const e = document.createElement(tag); if (cls) e.className = cls; if (text != null) e.textContent = text; return e; };
  const thumb = (kind, key) => `/api/showcase/${kind}/${encodeURIComponent(key)}`;
  const fontImg = (key, label) => `/api/font-sample?key=${encodeURIComponent(key)}&text=${encodeURIComponent(label)}`;

  /**
   * items: [{key, label, group?, hint?, color?}], groups: [[key, label]], kind: rodzaj miniatury ('font' / 'tone' bez animacji)
   * multi: wybór wielu (zwraca tablicę), wide: szerokie miniatury (napisy), extra: element nad siatką
   */
  function open(opt) {
    const dlg = el('dialog', 'gal');
    const picked = new Set(opt.multi ? opt.value || [] : [opt.value]);
    let group = '', query = '';

    const head = el('div', 'gal-head');
    const search = el('input'); search.type = 'search'; search.placeholder = 'Szukaj…';
    const close = el('button', 'btn sm ghost', '✕'); close.title = 'Zamknij (Esc)';
    head.append(el('h3', '', opt.title), search, close);

    const groups = el('div', 'gal-groups');
    const used = new Set(opt.items.map((i) => i.group));
    const tabs = (opt.groups || []).filter(([k]) => used.has(k));
    const drawGroups = () => {
      groups.textContent = '';
      if (tabs.length < 2) return;
      [['', 'Wszystkie'], ...tabs].forEach(([k, l]) => {
        const b = el('button', group === k ? 'on' : '', l);
        b.onclick = () => { group = k; drawGroups(); draw(); };
        groups.append(b);
      });
    };

    const body = el('div', 'gal-body');
    if (opt.extra) body.append(opt.extra);
    const grid = el('div', 'gal-grid' + (opt.wide || opt.kind === 'font' || opt.kind === 'tone' ? ' wide' : ''));
    const none = el('p', 'ed-hint', 'Nic nie pasuje do wyszukiwania.');
    body.append(grid, none);

    function draw() {
      grid.textContent = '';
      const q = query.toLowerCase();
      const list = opt.items.filter((i) => (!group || i.group === group) && (!q || (i.label + ' ' + i.key + ' ' + (i.hint || '')).toLowerCase().includes(q)));
      none.hidden = list.length > 0;
      list.forEach((i) => {
        const b = el('button', 'gal-item' + (opt.kind === 'font' ? ' font' : opt.kind === 'tone' ? ' tone' : '') + (picked.has(i.key) ? ' on' : ''));
        b.type = 'button';
        if (opt.kind === 'tone') {
          b.style.setProperty('--c', i.color);
          b.append(el('b', '', i.label), el('span', '', i.hint));
        } else {
          if (i.key === '') b.append(el('div', 'blank'));
          else {
            const im = el('img'); im.loading = 'lazy'; im.alt = '';
            im.src = opt.kind === 'font' ? fontImg(i.key, i.label) : thumb(opt.kind, i.key);
            im.onerror = () => { im.style.visibility = 'hidden'; };
            b.append(im);
          }
          b.append(el('span', '', i.label));
        }
        b.onclick = () => {
          if (!opt.multi) { finish(i.key); return; }
          if (picked.has(i.key)) picked.delete(i.key);
          else if (opt.max && picked.size >= opt.max) return;
          else picked.add(i.key);
          b.classList.toggle('on', picked.has(i.key));
          count.textContent = `Wybrane: ${picked.size}${opt.max ? ' z ' + opt.max : ''}`;
        };
        grid.append(b);
      });
    }

    const count = el('span', 'muted');
    dlg.append(head, groups, body);
    if (opt.multi) {
      const foot = el('div', 'gal-foot');
      const clear = el('button', 'btn sm ghost', 'Wyczyść'); clear.onclick = () => { picked.clear(); count.textContent = 'Wybrane: 0'; draw(); };
      const ok = el('button', 'btn primary', 'Zastosuj'); ok.onclick = () => finish([...picked]);
      count.textContent = `Wybrane: ${picked.size}${opt.max ? ' z ' + opt.max : ''}`;
      foot.append(count, clear, ok);
      dlg.append(foot);
    }

    let resolve;
    const result = new Promise((r) => (resolve = r));
    function finish(v) { resolve(v); dlg.close(); }
    dlg.addEventListener('close', () => { resolve(undefined); dlg.remove(); });
    dlg.addEventListener('click', (e) => { if (e.target === dlg) dlg.close(); });
    dlg.addEventListener('keydown', (e) => e.stopPropagation());
    close.onclick = () => dlg.close();
    search.oninput = () => { query = search.value.trim(); draw(); };

    drawGroups(); draw();
    document.body.append(dlg);
    dlg.showModal();
    search.focus();
    const on = grid.querySelector('.on');
    if (on) on.scrollIntoView({ block: 'center' });
    return result;
  }

  window.RFGallery = { open, thumb, fontImg };
})();
