/* Reżyser - kreator montażu ze zbioru ujęć */
(() => {
  const $ = (s, r = document) => r.querySelector(s);
  const $$ = (s, r = document) => [...r.querySelectorAll(s)];
  const esc = (s) => String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]);
  const boot = JSON.parse($("#boot").textContent);
  const O = boot.options;

  const state = {
    step: 0,
    shots: boot.shots.slice(),
    selected: [],
    analysis: null,
    brief: {
      goal: "zasieg", feeling: "energia", edit_style: "auto", story: "auto", pace: "rytmiczne", format: "9:16", variants: 2,
      text_amount: "minimum", music: "generate", music_style: "", length: 15,
    },
  };

  /* ---------------------------------------------------------------- opcje (kafelki wyboru) */
  const OPTION_SETS = {
    goal: O.goals.map(([k, l, d]) => [k, l, d]),
    story: O.stories.map(([k, l, d]) => [k, l, d]),
    feeling: O.feelings.map(([k, l, c]) => [k, l, "", c]),
    edit_style: O.editStyles.map(([k, l, d, c]) => [k, l, "", c, d]),
    pace: O.paces.map(([k, l, d]) => [k, l, d]),
    format: [["9:16", "9:16", "Reels, TikTok"], ["4:5", "4:5", "feed"], ["1:1", "1:1", "kwadrat"], ["16:9", "16:9", "YouTube"]],
    variants: [[1, "1", "jeden"], [2, "2", "A + odważniej"], [3, "3", "A, B i filmowo"]],
    text_amount: [["brak", "Bez tekstu", "sam obraz i muzyka"], ["minimum", "Minimum", "haczyk + CTA"], ["narracja", "Narracja", "krótkie hasła w scenach"]],
    music: [["generate", "Skomponuj", "oryginalna, bez licencji"], ["library", "Z biblioteki", "Twój utwór"], ["none", "Bez muzyki", "dźwięk z ujęć"]],
    music_style: [["", "Dobierz do emocji", "", "", "Reżyser wybierze styl do emocji"], ...O.music.map(([k, l, d]) => [k, l, "", "", d])],
  };

  function renderOpts() {
    $$(".opts[data-name]").forEach((box) => {
      const name = box.dataset.name, set = OPTION_SETS[name];
      if (!set) return;
      box.innerHTML = set.map(([v, l, d, c, t]) => `<label class="opt${set.length > 4 || !d ? " sm" : ""}"${c ? ` style="--c:${c}"` : ""}${t ? ` title="${esc(t)}"` : ""}>
        <input type="radio" name="${name}" value="${esc(v)}" ${String(state.brief[name]) === String(v) ? "checked" : ""}>
        <span>${c ? `<i style="display:inline-block;width:10px;height:10px;border-radius:50%;background:${c};margin-right:6px;box-shadow:0 0 10px ${c}"></i>` : ""}${esc(l)}${d ? `<small>${esc(d)}</small>` : ""}</span></label>`).join("");
      box.addEventListener("change", (e) => {
        const v = e.target.value;
        state.brief[name] = name === "variants" ? +v : v;
        if (name === "music") musicFields();
        summary();
      });
    });
  }

  function musicFields() {
    $("#style-field").hidden = state.brief.music !== "generate";
    $("#lib-field").hidden = state.brief.music !== "library";
  }

  /* ---------------------------------------------------------------- krok 1: ujęcia */
  function renderShots() {
    const box = $("#shots");
    $("#shots-empty").hidden = state.shots.length > 0;
    box.innerHTML = state.shots.map((a) => {
      const n = state.selected.indexOf(a.id);
      const clip = state.analysis && state.analysis.clips.find((c) => c.id === a.id);
      return `<div class="shot${n >= 0 ? " sel" : ""}" data-id="${a.id}" title="${esc(a.name)}">
        <img src="${a.thumb}" alt="" loading="lazy">
        <span class="k">${a.kind === "video" ? (a.duration ? a.duration.toFixed(1) + " s" : "wideo") : "foto"}</span>
        <span class="n">${n + 1}</span>
        ${clip ? `<span class="e"><i style="width:${Math.round(clip.energy * 100)}%"></i></span>` : ""}
      </div>`;
    }).join("");
    $("#sel-count").textContent = state.selected.length ? `Wybrano ${state.selected.length}` : "Nic nie wybrano";
    summary();
  }

  $("#shots").addEventListener("click", (e) => {
    const el = e.target.closest(".shot");
    if (!el) return;
    const id = el.dataset.id, i = state.selected.indexOf(id);
    if (i >= 0) state.selected.splice(i, 1); else state.selected.push(id);
    state.analysis = null;
    renderShots();
  });
  $("#sel-all").addEventListener("click", () => { state.selected = state.shots.map((a) => a.id).slice(0, 60); state.analysis = null; renderShots(); });
  $("#sel-none").addEventListener("click", () => { state.selected = []; state.analysis = null; renderShots(); });

  const drop = $("#d-drop"), file = $("#d-file");
  drop.addEventListener("click", () => file.click());
  ["dragenter", "dragover"].forEach((t) => drop.addEventListener(t, (e) => { e.preventDefault(); drop.classList.add("over"); }));
  ["dragleave", "drop"].forEach((t) => drop.addEventListener(t, (e) => { e.preventDefault(); drop.classList.remove("over"); }));
  drop.addEventListener("drop", (e) => upload(e.dataTransfer.files));
  file.addEventListener("change", () => upload(file.files));

  function upload(files) {
    if (!files || !files.length) return;
    const st = $("#d-up"), fd = new FormData();
    [...files].forEach((f) => fd.append("files", f));
    const xhr = new XMLHttpRequest();
    xhr.open("POST", "/api/director/upload");
    xhr.upload.onprogress = (e) => {
      if (e.lengthComputable) {
        const p = Math.round((e.loaded / e.total) * 100);
        st.innerHTML = p < 100 ? `<span class="spin"></span> Wysyłanie ${p}%` : `<span class="spin"></span> Przetwarzanie plików…`;
      }
    };
    xhr.onload = () => {
      let d = {};
      try { d = JSON.parse(xhr.responseText); } catch { /* */ }
      if (xhr.status >= 400 || !d.assets) { st.textContent = "Nie udało się wysłać plików"; return; }
      d.assets.forEach((a) => { state.shots.unshift(a); state.selected.push(a.id); });
      state.analysis = null;
      st.textContent = `Dodano ${d.assets.length} ${d.assets.length === 1 ? "plik" : "plików"}` + (d.errors.length ? ` · błędy: ${d.errors.join("; ")}` : "");
      renderShots();
    };
    xhr.onerror = () => (st.textContent = "Błąd połączenia");
    xhr.send(fd);
  }

  /* ---------------------------------------------------------------- zadania w tle */
  async function job(url, body, onMsg) {
    const post = await fetch(url, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body || {}) });
    let j = await post.json();
    if (!post.ok) throw new Error(j.error || "Błąd");
    let last = "";
    while (j.status === "running") {
      if (j.message !== last) { onMsg(j.message); last = j.message; }
      await new Promise((r) => setTimeout(r, 700));
      const r = await fetch("/api/jobs/" + j.id);
      if (!r.ok) throw new Error("Zadanie przerwane (restart serwera?)");
      j = await r.json();
    }
    if (j.status === "error") throw new Error(j.error || "Błąd");
    return j.result;
  }

  /* ---------------------------------------------------------------- krok 2: analiza + pytania */
  const assetById = (id) => state.shots.find((a) => a.id === id) || {};

  async function analyze() {
    const next = $("#next");
    next.disabled = true;
    const label = next.textContent;
    try {
      state.analysis = await job("/api/director/analyze", { asset_ids: state.selected }, (m) => (next.innerHTML = `<span class="spin"></span> ${esc(m)}`));
    } catch (e) {
      alert(e.message);
      next.textContent = label; next.disabled = false;
      return false;
    }
    next.textContent = label; next.disabled = false;
    renderAnalysis();
    return true;
  }

  function renderAnalysis() {
    const a = state.analysis;
    $("#palette").innerHTML = a.palette.map((c) => `<i style="background:${c}" title="${c}"></i>`).join("");
    $("#analysis").innerHTML = a.clips.map((c) => `<div class="clip-card"><img src="${assetById(c.id).thumb || ""}" alt="">
      <div style="min-width:0"><div class="truncate"><b>${esc(c.name)}</b></div><div class="muted truncate">${esc(c.label)}</div>
      <div class="meters"><div class="meter en">energia<i><b style="width:${Math.round(c.energy * 100)}%"></b></i></div>
      <div class="meter q">jakość<i><b style="width:${Math.round(c.quality * 100)}%"></b></i></div></div></div></div>`).join("");
    const box = $("#footage-q");
    box.innerHTML = a.questions.map((q, i) => {
      let body = "";
      if (q.kind === "asset") {
        state.brief[q.id] = state.brief[q.id] && q.options.includes(state.brief[q.id]) ? state.brief[q.id] : q.default;
        body = `<div class="shots" data-q="${q.id}">${q.options.map((id) => `<div class="shot${state.brief[q.id] === id ? " sel" : ""}" data-id="${id}"><img src="${assetById(id).thumb || ""}" alt=""><span class="n">✓</span></div>`).join("")}</div>`;
      } else if (q.kind === "choice") {
        if (state.brief[q.id] === undefined) state.brief[q.id] = q.default;
        body = `<div class="opts" data-q="${q.id}">${q.options.map(([v, l, d]) => `<label class="opt"><input type="radio" name="q-${q.id}" value='${JSON.stringify(v)}' ${JSON.stringify(state.brief[q.id]) === JSON.stringify(v) ? "checked" : ""}><span>${esc(l)}${d ? `<small>${esc(d)}</small>` : ""}</span></label>`).join("")}</div>`;
      }
      return `<div class="q-block"><h3><span class="q-num">PYTANIE ${i + 1}</span> ${esc(q.question)}</h3><p class="muted" style="margin:-2px 0 10px">${esc(q.why)}</p>${body}</div>`;
    }).join("");
    $$(".shots[data-q]", box).forEach((g) => g.addEventListener("click", (e) => {
      const el = e.target.closest(".shot");
      if (!el) return;
      state.brief[g.dataset.q] = el.dataset.id;
      $$(".shot", g).forEach((s) => s.classList.toggle("sel", s === el));
    }));
    $$(".opts[data-q]", box).forEach((g) => g.addEventListener("change", (e) => {
      state.brief[g.dataset.q] = JSON.parse(e.target.value);
      if (g.dataset.q === "look") $("#look").value = state.brief.look;
    }));
    const len = $("#len"), max = Math.max(6, Math.min(60, a.suggested_max_length));
    len.max = Math.max(max, 6);
    if (+len.value > max) { len.value = Math.min(15, max); state.brief.length = +len.value; $("#len-v").textContent = len.value + " s"; }
    $("#len-hint").textContent = `Materiału starczy na ok. ${a.suggested_max_length} s bez powtórzeń`;
  }

  const len = $("#len");
  len.addEventListener("input", () => { state.brief.length = +len.value; $("#len-v").textContent = len.value + " s"; summary(); });

  /* ---------------------------------------------------------------- krok 3 */
  $("#look").innerHTML = O.looks.map(([k, l]) => `<option value="${k}">${esc(l)}</option>`).join("");
  $("#music_asset_id").innerHTML = boot.audio.length
    ? boot.audio.map((a) => `<option value="${a.id}">${esc(a.name)}${a.duration ? ` · ${Math.round(a.duration)} s` : ""}</option>`).join("")
    : `<option value="">Brak utworów w bibliotece</option>`;

  $("#hooks-go").addEventListener("click", async () => {
    const st = $("#hooks-st"), b = $("#hooks-go");
    b.disabled = true; st.innerHTML = `<span class="spin"></span> Szukam lepszego otwarcia…`;
    try {
      const r = await fetch("/api/director/hooks", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ brief: collect() }) });
      const d = await r.json();
      if (!r.ok) throw new Error(d.error || "Błąd");
      st.textContent = "Kliknij, aby użyć";
      $("#hooks").innerHTML = d.hooks.map((h) => `<button type="button">${esc(h)}</button>`).join("");
    } catch (e) { st.textContent = e.message; }
    b.disabled = false;
  });
  $("#hooks").addEventListener("click", (e) => { if (e.target.tagName === "BUTTON") $("#hook").value = e.target.textContent; });

  function collect() {
    const b = { ...state.brief, asset_ids: state.selected };
    ["hook", "message", "cta", "avoid", "title"].forEach((k) => (b[k] = $("#" + k).value.trim()));
    b.use_ai = $("#use_ai").checked;
    b.cinematic_bars = $("#cinematic_bars").checked;
    const look = $("#look").value;
    b.look = look === "auto" ? null : look;
    if (b.music === "library") b.music_asset_id = $("#music_asset_id").value || null;
    if (!b.music_style) delete b.music_style;
    Object.keys(b).forEach((k) => (b[k] === "" || b[k] === undefined) && delete b[k]);
    return b;
  }

  /* ---------------------------------------------------------------- krok 4: montaż */
  async function run() {
    const brief = collect();
    $("#progress").hidden = false; $("#results").hidden = true;
    const log = $("#progress-log");
    log.innerHTML = "";
    try {
      const r = await job("/api/director/run", { brief }, (m) => {
        $("#progress-msg").textContent = m;
        log.insertAdjacentHTML("beforeend", `<div>${esc(m)}</div>`);
        log.scrollTop = log.scrollHeight;
      });
      showResults(r);
    } catch (e) {
      $("#progress-msg").textContent = "Nie udało się: " + e.message;
      $(".progress-orb").style.animation = "none";
      $("#back").hidden = false;
    }
  }

  function strip(os) {
    const total = os.reduce((a, s) => a + s.s, 0) || 1;
    return `<div class="timeline-strip">${os.map((s) => {
      const [label, color] = O.roles[s.rola] || [s.rola, "#555"];
      return `<i style="flex:${s.s / total};background:${color}" title="${esc(label)} · ${s.s.toFixed(1)} s · ${esc(s.przejscie)}${s.efekty.length ? " · " + esc(s.efekty.join(", ")) : ""}"></i>`;
    }).join("")}</div>`;
  }

  function showResults(r) {
    $("#progress").hidden = true; $("#results").hidden = false;
    $("#res-title").textContent = r.message;
    const legend = `<div class="legend">${Object.values(O.roles).map(([l, c]) => `<span><i style="background:${c}"></i>${esc(l)}</span>`).join("")}</div>`;
    $("#variants").innerHTML = r.variants.map((v) => `<div class="variant">
      <div class="vh"><span class="tag">${esc(v.wariant[0])}</span><div style="min-width:0"><b>${esc(v.wariant.slice(4))}</b><div class="muted truncate" style="font-size:12.5px">${esc(v.title)}</div></div></div>
      ${v.video ? `<video src="${v.video}" controls playsinline preload="metadata"></video>` : `<div class="render-wait" style="border-radius:0">${esc(v.error || "Render nie powiódł się")}</div>`}
      <div class="vb">
        ${strip(v.os_czasu || [])}
        ${legend}
        <div class="row" style="gap:6px">
          <span class="badge info">${v.dlugosc_s} s</span><span class="badge ok">${esc(v.styl)}</span><span class="badge">${v.tempo_bpm} BPM</span><span class="badge">${v.ujecia} ujęć</span>
          <span class="badge">${v.ciecia_twarde} cięć twardych</span><span class="badge ok">${esc(v.muzyka)}</span>
        </div>
        ${v.przejscia.length ? `<div class="muted">Akcenty: ${v.przejscia.map(esc).join(", ")}</div>` : ""}
        ${v.decyzje.length ? `<details><summary class="muted">Decyzje reżyserskie (${v.decyzje.length})</summary><ul class="notes">${v.decyzje.map((d) => `<li>${esc(d)}</li>`).join("")}</ul></details>` : ""}
        <div class="row" style="margin-top:4px"><a class="btn sm primary" href="${v.url}">Opisy i publikacja</a><a class="btn sm" href="${v.editor}">Dopracuj w edytorze</a></div>
      </div></div>`).join("");
    markSteps(true);
  }

  $("#again").addEventListener("click", () => go(1));

  /* ---------------------------------------------------------------- nawigacja */
  function markSteps(done) {
    $$("#steps span").forEach((s) => {
      const i = +s.dataset.step;
      s.classList.toggle("on", i === state.step);
      s.classList.toggle("done", i < state.step || (done && i === 3));
    });
  }

  function go(step) {
    state.step = step;
    $$(".dir-section").forEach((s) => s.classList.toggle("on", +s.dataset.sec === step));
    markSteps(false);
    $("#back").hidden = step === 0 || step === 3;
    $("#next").hidden = step === 3;
    $("#bar").hidden = step === 3;
    $("#next").textContent = step === 0 ? "Analizuj materiał →" : step === 1 ? "Dalej: słowa i muzyka →" : "🎬 Montuj";
    summary();
    window.scrollTo({ top: 0, behavior: "smooth" });
    if (step === 3) run();
  }

  $("#next").addEventListener("click", async () => {
    if (state.step === 0) {
      if (!state.analysis && !(await analyze())) return;
      go(1);
    } else go(state.step + 1);
  });
  $("#back").addEventListener("click", () => { $("#bar").hidden = false; go(Math.max(0, state.step === 3 ? 2 : state.step - 1)); });

  function summary() {
    const b = state.brief, lbl = (set, v) => (OPTION_SETS[set].find((o) => String(o[0]) === String(v)) || [, v])[1];
    const parts = [`<b>${state.selected.length}</b> ujęć`];
    if (state.step > 0) parts.push(`<b>${esc(lbl("goal", b.goal))}</b>`, `<b>${esc(lbl("feeling", b.feeling))}</b>`, `<b>${b.length} s</b>`, `${b.variants} wariant${b.variants > 1 ? "y" : ""}`);
    $("#sum").innerHTML = parts.join(" · ");
    $("#next").disabled = state.selected.length === 0;
  }

  renderOpts();
  musicFields();
  renderShots();
  go(0);
})();
