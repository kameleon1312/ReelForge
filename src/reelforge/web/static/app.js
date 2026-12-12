/* ReelForge - interfejs panelu (bez zależności) */
(() => {
  "use strict";
  const $ = (s, r = document) => r.querySelector(s);
  const $$ = (s, r = document) => Array.from(r.querySelectorAll(s));
  const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

  const ICONS = {
    check: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round"><path d="M20 6 9 17l-5-5"/></svg>',
    alert: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M10.3 3.9 1.8 18a2 2 0 0 0 1.7 3h17a2 2 0 0 0 1.7-3L13.7 3.9a2 2 0 0 0-3.4 0z"/><path d="M12 9v4M12 17h.01"/></svg>',
  };

  /* ---------- prosty, bezpieczny markdown */
  function md(src) {
    const lines = esc(src).split("\n");
    let html = "", list = null, para = [];
    const inline = (t) => t
      .replace(/`([^`]+)`/g, "<code>$1</code>")
      .replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>")
      .replace(/(^|[^*])\*([^*\s][^*]*)\*/g, "$1<em>$2</em>")
      .replace(/\[([^\]]+)\]\((https?:\/\/[^)\s]+|\/[^)\s]*)\)/g, '<a class="link" href="$2" target="_blank" rel="noopener">$1</a>');
    const flushP = () => { if (para.length) { html += "<p>" + inline(para.join("<br>")) + "</p>"; para = []; } };
    const flushL = () => { if (list) { html += `<${list.t}>` + list.items.map((i) => "<li>" + inline(i) + "</li>").join("") + `</${list.t}>`; list = null; } };
    for (const raw of lines) {
      const l = raw.trimEnd();
      let m;
      if (!l.trim()) { flushP(); flushL(); continue; }
      if ((m = l.match(/^#{1,4}\s+(.*)/))) { flushP(); flushL(); html += "<h4>" + inline(m[1]) + "</h4>"; continue; }
      if ((m = l.match(/^\s*[-*•]\s+(.*)/))) { flushP(); if (!list || list.t !== "ul") { flushL(); list = { t: "ul", items: [] }; } list.items.push(m[1]); continue; }
      if ((m = l.match(/^\s*\d+[.)]\s+(.*)/))) { flushP(); if (!list || list.t !== "ol") { flushL(); list = { t: "ol", items: [] }; } list.items.push(m[1]); continue; }
      if (/^---+$/.test(l.trim())) { flushP(); flushL(); html += "<hr>"; continue; }
      flushL(); para.push(l);
    }
    flushP(); flushL();
    return html;
  }

  /* ---------- wspólne */
  function initCommon() {
    // zakładki
    $$("[data-tabs]").forEach((bar) => {
      const btns = $$("button[data-tab]", bar);
      const show = (id) => {
        btns.forEach((b) => b.classList.toggle("active", b.dataset.tab === id));
        btns.forEach((b) => { const p = document.getElementById(b.dataset.tab); if (p) p.classList.toggle("active", b.dataset.tab === id); });
      };
      btns.forEach((b) => b.addEventListener("click", () => { show(b.dataset.tab); history.replaceState(null, "", "#" + b.dataset.tab); }));
      const h = location.hash.slice(1);
      if (h && btns.some((b) => b.dataset.tab === h)) show(h);
    });
    // liczniki znaków
    $$("textarea[data-count]").forEach((ta) => {
      const max = +ta.dataset.count;
      const c = document.createElement("div");
      c.className = "counter";
      ta.after(c);
      const upd = () => { const n = ta.value.length; c.textContent = `${n} / ${max}`; c.classList.toggle("over", n > max); };
      ta.addEventListener("input", upd); upd();
    });
    // kopiowanie
    $$("[data-copy]").forEach((el) => el.addEventListener("click", () => {
      navigator.clipboard?.writeText(el.textContent.trim());
      const t = el.textContent; el.textContent = "Skopiowano ✓"; setTimeout(() => (el.textContent = t), 1200);
    }));
    // wybór materiałów w kolejności kliknięć
    $$(".pick[data-order]").forEach((pick) => {
      const order = [];
      const inputs = $$("input", pick);
      const redraw = () => inputs.forEach((i) => { const o = i.parentElement.querySelector(".ord"); if (o) o.textContent = i.type === "checkbox" && order.includes(i) ? order.indexOf(i) + 1 : ""; });
      inputs.forEach((i) => i.addEventListener("change", () => {
        if (i.type !== "checkbox") return;
        const k = order.indexOf(i);
        if (i.checked && k < 0) order.push(i); else if (!i.checked && k >= 0) order.splice(k, 1);
        redraw();
      }));
      const form = pick.closest("form");
      form?.addEventListener("submit", () => {
        if (!inputs.length || inputs[0].type !== "checkbox") return;
        const name = inputs[0].name;
        inputs.forEach((i) => i.removeAttribute("name"));
        order.forEach((i) => { const h = document.createElement("input"); h.type = "hidden"; h.name = name; h.value = i.value; form.appendChild(h); });
      });
    });
    // blokada podwójnego wysłania formularzy
    $$("form").forEach((f) => f.addEventListener("submit", (e) => {
      setTimeout(() => {
        if (e.defaultPrevented || f.id === "composer") return;
        $$("button[type=submit], button:not([type])", f).forEach((b) => (b.disabled = true));
      }, 0);
    }));
  }

  /* ---------- studio */
  function studio() {
    const root = $("#studio");
    const log = $("#log"), input = $("#input"), sendBtn = $("#send"), stopBtn = $("#stop");
    let sid = root.dataset.session || "";
    let runId = "";
    let bubble = null, bubbleText = "";
    let pending = null;
    const tools = new Map();

    const scroll = () => { log.scrollTop = log.scrollHeight; };
    $$("[data-md]", log).forEach((el) => (el.innerHTML = md(el.textContent)));
    $$("[data-card]", log).forEach(loadCard);
    scroll();

    function add(cls, html) {
      $("#welcome")?.remove();
      const d = document.createElement("div");
      d.className = cls;
      d.innerHTML = html;
      log.appendChild(d);
      scroll();
      return d;
    }

    async function loadCard(el) {
      const id = el.dataset.card;
      try {
        const r = await fetch(`/api/content/${id}/card`);
        if (!r.ok) { el.remove(); return; }
        const c = await r.json();
        let pv = "";
        if (c.video) pv = `<video src="${c.video}" poster="${c.cover}" controls playsinline preload="metadata"></video>`;
        else if (c.images.length) pv = `<img src="${c.images[0]}" alt="">`;
        else if (c.status === "rendering") pv = `<div style="aspect-ratio:9/16;display:grid;place-items:center"><span class="spin"></span></div>`;
        el.innerHTML = `<div class="pv">${pv}</div><div class="info">
          <div><span class="badge">${esc(c.kind_label)}</span> <span class="badge ${c.status}">${esc(c.status_label)}</span></div>
          <b>${esc(c.title)}</b>
          <small class="muted">${c.duration ? c.duration + " s" : c.images.length > 1 ? c.images.length + " slajdów" : ""}</small>
          <div class="row"><a class="btn sm primary" href="${c.url}">Otwórz, edytuj, publikuj</a></div></div>`;
        scroll();
      } catch { /* ignoruj */ }
    }

    function setBusy(b) {
      sendBtn.hidden = b; stopBtn.hidden = !b; input.disabled = b;
      if (!b) input.focus();
    }

    function ensureBubble() {
      if (!bubble) { bubble = add("msg assistant cursor", ""); bubbleText = ""; }
      return bubble;
    }
    function closeBubble() {
      if (bubble) { bubble.classList.remove("cursor"); if (!bubbleText.trim()) bubble.remove(); }
      bubble = null; bubbleText = "";
    }

    function handle(ev) {
      switch (ev.type) {
        case "text":
          pending?.remove(); pending = null;
          ensureBubble();
          bubbleText += ev.delta;
          bubble.innerHTML = md(bubbleText);
          scroll();
          break;
        case "tool_pending":
          closeBubble();
          if (!pending) pending = add("tool", `<span class="spin"></span> Przygotowuję…`);
          break;
        case "tool_start": {
          closeBubble();
          pending?.remove(); pending = null;
          const el = add("tool", `<span class="spin"></span> <span class="t">${esc(ev.summary)}</span> <small class="p muted"></small>`);
          tools.set(ev.name, el);
          break;
        }
        case "progress": {
          const el = tools.get("create_video") || tools.get("update_content") || tools.get("create_graphics");
          if (el) $(".p", el).textContent = "· " + ev.message;
          break;
        }
        case "tool_done": {
          const el = tools.get(ev.name);
          if (el) {
            el.classList.toggle("err", !!ev.error);
            el.innerHTML = (ev.error ? ICONS.alert : `<span class="ok-ic">${ICONS.check}</span>`) + " " + esc(ev.summary) + (ev.error ? " - błąd, agent poprawia" : "");
            tools.delete(ev.name);
          }
          if (ev.content_id) { const card = add("content-card", ""); card.dataset.card = ev.content_id; loadCard(card); }
          break;
        }
        case "error":
          closeBubble(); pending?.remove(); pending = null;
          add("msg error flash error", ICONS.alert + "<div>" + esc(ev.message) + "</div>");
          break;
        case "done":
          closeBubble(); pending?.remove(); pending = null;
          break;
      }
    }

    function listen(id) {
      runId = id;
      setBusy(true);
      const es = new EventSource(`/api/runs/${id}/events`);
      es.onmessage = (m) => {
        const ev = JSON.parse(m.data);
        if (ev.type === "closed") { es.close(); finish(); return; }
        handle(ev);
      };
      es.addEventListener("closed", () => { es.close(); finish(); });
      es.onerror = () => { es.close(); setTimeout(finish, 300); };
    }
    function finish() {
      closeBubble(); pending?.remove(); pending = null;
      $$(".tool .spin", log).forEach((s) => s.replaceWith(Object.assign(document.createElement("span"), { textContent: "·" })));
      runId = ""; setBusy(false);
    }

    async function send(text) {
      text = text.trim();
      if (!text || runId) return;
      add("msg user", esc(text));
      input.value = ""; autosize();
      setBusy(true);
      try {
        const r = await fetch(`/api/chat/${sid || "new"}/send`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ text }) });
        const data = await r.json();
        if (!r.ok) { handle({ type: "error", message: data.error || "Błąd" }); setBusy(false); return; }
        if (!sid) { sid = data.session_id; root.dataset.session = sid; history.replaceState(null, "", "/studio?s=" + sid); }
        listen(data.run_id);
      } catch (e) { handle({ type: "error", message: "Brak połączenia z serwerem" }); setBusy(false); }
    }

    function autosize() { input.style.height = "auto"; input.style.height = Math.min(220, input.scrollHeight + 2) + "px"; }
    input?.addEventListener("input", autosize);
    input?.addEventListener("keydown", (e) => { if (e.key === "Enter" && !e.shiftKey && !e.isComposing) { e.preventDefault(); send(input.value); } });
    $("#composer").addEventListener("submit", (e) => { e.preventDefault(); send(input.value); });
    stopBtn.addEventListener("click", () => { if (runId) fetch(`/api/runs/${runId}/cancel`, { method: "POST" }); });
    $$(".suggestions button").forEach((b) => b.addEventListener("click", () => send(b.dataset.prompt)));

    const pre = sessionStorage.getItem("rf_prompt");
    if (pre && input && !input.disabled) { sessionStorage.removeItem("rf_prompt"); input.value = pre; autosize(); input.focus(); }
    if (root.dataset.run) listen(root.dataset.run);
  }

  /* ---------- szczegóły treści */
  function contentDetail() {
    const pv = $("#preview");
    if (pv && pv.dataset.status === "rendering") {
      const poll = async () => {
        try {
          const r = await fetch(`/api/content/${pv.dataset.id}/status`);
          const c = await r.json();
          if (c.status !== "rendering") { location.reload(); return; }
        } catch { /* ignoruj */ }
        setTimeout(poll, 2500);
      };
      setTimeout(poll, 2500);
    }
    const form = $("#schedule-form");
    if (!form) return;
    const boxes = $$("input[name=account_ids]", form);
    const btn = $("button[type=submit]", form);
    const loaded = new Set();
    const update = () => {
      for (const pl of ["tiktok", "instagram"]) {
        const any = boxes.some((b) => b.checked && b.dataset.platform === pl);
        const box = $(`.platform-opts[data-for=${pl}]`, form);
        if (box) box.hidden = !any;
      }
      boxes.filter((b) => b.checked && b.dataset.platform === "tiktok").forEach(async (b) => {
        if (loaded.has(b.value)) return;
        loaded.add(b.value);
        const info = $("#tt-info");
        info.textContent = "Sprawdzam ustawienia konta TikTok…";
        try {
          const r = await fetch(`/api/accounts/${b.value}/tiktok-options`);
          const d = await r.json();
          if (d.error) { info.textContent = d.error; return; }
          if (d.mode === "inbox") { info.textContent = "Tryb szkicu: wideo trafi do skrzynki w aplikacji TikTok - tam wybierzesz ustawienia i opublikujesz."; return; }
          info.innerHTML = `Publikujesz jako <b>@${esc(d.creator_username || "")}</b>` + (d.max_video_post_duration_sec ? ` · maks. długość ${d.max_video_post_duration_sec} s` : "");
          const sel = $("#tt-privacy");
          const opts = d.privacy_level_options || [];
          $$("option", sel).forEach((o) => { o.disabled = opts.length && !opts.includes(o.value); });
          if (opts.length && !opts.includes(sel.value)) sel.value = opts[0];
          if (d.comment_disabled) form.tiktok_disable_comment.checked = form.tiktok_disable_comment.disabled = true;
          if (d.duet_disabled) form.tiktok_disable_duet.checked = form.tiktok_disable_duet.disabled = true;
          if (d.stitch_disabled) form.tiktok_disable_stitch.checked = form.tiktok_disable_stitch.disabled = true;
        } catch { info.textContent = "Nie udało się pobrać ustawień konta TikTok."; }
      });
    };
    boxes.forEach((b) => b.addEventListener("change", update));
    $$("input[name=mode]", form).forEach((r) => r.addEventListener("change", () => {
      btn.innerHTML = btn.innerHTML.replace(/Zaplanuj publikację|Opublikuj teraz/, form.mode.value === "now" ? "Opublikuj teraz" : "Zaplanuj publikację");
    }));
    form.addEventListener("submit", (e) => {
      if (!boxes.some((b) => b.checked)) { e.preventDefault(); alert("Wybierz co najmniej jedno konto."); setTimeout(() => (btn.disabled = false), 10); return; }
      if (form.mode.value === "now" && !confirm("Opublikować teraz na wybranych kontach?")) { e.preventDefault(); setTimeout(() => (btn.disabled = false), 10); return; }
      btn.innerHTML = '<span class="spin"></span> Wysyłam…';
    });
  }

  /* ---------- biblioteka */
  function library() {
    const drop = $("#drop"), input = $("#file-input"), form = $("#upload-form"), status = $("#upload-status");
    const upload = (files) => {
      if (!files.length) return;
      const fd = new FormData();
      [...files].forEach((f) => fd.append("files", f));
      fd.append("description", form.description.value);
      const xhr = new XMLHttpRequest();
      xhr.open("POST", "/library/upload");
      xhr.setRequestHeader("Accept", "application/json");
      xhr.upload.onprogress = (e) => { if (e.lengthComputable) status.innerHTML = `<span class="spin"></span> Wysyłanie ${Math.round((e.loaded / e.total) * 100)}%`; };
      xhr.onload = () => {
        let d = {};
        try { d = JSON.parse(xhr.responseText); } catch { /* */ }
        if (xhr.status >= 400) { status.textContent = "Błąd wysyłania"; return; }
        status.textContent = `Dodano ${d.ok || 0} plików` + (d.errors?.length ? ` · błędy: ${d.errors.join("; ")}` : "");
        if (!d.errors?.length) setTimeout(() => location.reload(), 500);
      };
      xhr.onerror = () => (status.textContent = "Błąd połączenia");
      status.innerHTML = '<span class="spin"></span> Przetwarzanie…';
      xhr.send(fd);
    };
    drop.addEventListener("click", () => input.click());
    input.addEventListener("change", () => upload(input.files));
    ["dragenter", "dragover"].forEach((t) => drop.addEventListener(t, (e) => { e.preventDefault(); drop.classList.add("over"); }));
    ["dragleave", "drop"].forEach((t) => drop.addEventListener(t, (e) => { e.preventDefault(); drop.classList.remove("over"); }));
    drop.addEventListener("drop", (e) => upload(e.dataTransfer.files));
    form.addEventListener("submit", (e) => e.preventDefault());

    // zadania AI w tle (lektor, wycinanie pauz)
    const job = async (url, body, onMsg) => {
      const post = await fetch(url, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body || {}) });
      let j = await post.json();
      if (!post.ok) throw new Error(j.error || "Błąd");
      while (j.status === "running") {
        onMsg(j.message);
        await new Promise((r) => setTimeout(r, 800));
        j = await (await fetch("/api/jobs/" + j.id)).json();
      }
      if (j.status === "error") throw new Error(j.error);
      return j.result;
    };
    const ttsGo = $("#tts-go");
    if (ttsGo) ttsGo.addEventListener("click", async () => {
      const st = $("#tts-status"), text = $("#tts-text").value.trim();
      if (!text) { st.textContent = "Wpisz tekst"; return; }
      ttsGo.disabled = true;
      try {
        const r = await job("/api/tts", { text, voice: $("#tts-voice").value, rate: +$("#tts-rate").value }, (m) => (st.innerHTML = `<span class="spin"></span> ${m}`));
        st.textContent = r.message; setTimeout(() => location.reload(), 700);
      } catch (e) { st.textContent = e.message; }
      ttsGo.disabled = false;
    });
    const mg = $("#mg-go");
    if (mg) {
      const dur = $("#mg-dur"), en = $("#mg-en");
      dur.addEventListener("input", () => ($("#mg-dur-v").textContent = dur.value + " s"));
      en.addEventListener("input", () => ($("#mg-en-v").textContent = en.value + "%"));
      mg.addEventListener("click", async () => {
        const out = $("#mg-out");
        mg.disabled = true;
        try {
          const style = document.querySelector("input[name=mg-style]:checked").value;
          const r = await job("/api/music/generate", { style, duration: +dur.value, energy: +en.value / 100, bpm: $("#mg-bpm").value || null },
            (m) => (out.innerHTML = `<span class="spin"></span> ${m}`));
          out.innerHTML = `<div class="row"><b>✓ ${r.message}</b><span class="muted">dodano do biblioteki</span></div><audio controls autoplay src="${r.asset.url}"></audio>`;
        } catch (e) { out.textContent = e.message; }
        mg.disabled = false;
      });
    }
    document.querySelectorAll("[data-silence]").forEach((b) => b.addEventListener("click", async () => {
      const label = b.textContent; b.disabled = true;
      try {
        const r = await job(`/api/assets/${b.dataset.silence}/remove-silence`, {}, (m) => (b.textContent = m));
        b.textContent = "✓ " + r.message; setTimeout(() => location.reload(), 1200);
      } catch (e) { b.textContent = label; b.disabled = false; alert(e.message); }
    }));
  }

  /* ---------- marka */
  function brand() {
    $$("input[type=color][data-sync]").forEach((c) => {
      const t = document.querySelector(`input[name=${c.dataset.sync}]`);
      c.addEventListener("input", () => (t.value = c.value.toUpperCase()));
      t.addEventListener("input", () => { if (/^#?[0-9a-f]{6}$/i.test(t.value)) c.value = (t.value.startsWith("#") ? "" : "#") + t.value; });
    });
  }

  window.RF = { studio, contentDetail, library, brand, md };
  document.addEventListener("DOMContentLoaded", initCommon);
})();
