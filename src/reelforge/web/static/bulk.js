/* ReelForge - usuwanie i zaznaczanie wielu pozycji (biblioteka, treści). */
(function () {
  "use strict";
  const $ = (s) => document.querySelector(s);

  function plural(n) {
    if (n === 1) return "zaznaczona pozycja";
    const few = n % 10 >= 2 && n % 10 <= 4 && (n % 100 < 12 || n % 100 > 14);
    return few ? "zaznaczone pozycje" : "zaznaczonych pozycji";
  }

  async function post(url, body) {
    const r = await fetch(url, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
    if (!r.ok) throw new Error("serwer odrzucił żądanie (" + r.status + ")");
    return r.json();
  }

  function bulk(kind) {
    const lib = kind === "library";
    const items = [...document.querySelectorAll(lib ? ".asset[data-id]" : ".tile-wrap[data-id]")];
    const bar = $("#bulk"), btn = $("#lib-select");
    const picked = new Set();
    let mode = false, last = null;
    const find = (id) => items.find((x) => x.dataset.id === id);
    const visible = () => items.filter((el) => !el.hidden);

    function draw() {
      items.forEach((el) => el.classList.toggle("picked", picked.has(el.dataset.id)));
      document.body.classList.toggle("picking", mode);
      if (!bar) return;
      bar.hidden = !mode;
      $("#bulk-n").textContent = picked.size + " " + plural(picked.size);
      $("#bulk-del").disabled = !picked.size;
    }
    function setMode(on) { mode = on; if (!on) picked.clear(); draw(); }
    function toggle(el, range) {
      const list = visible(), a = list.indexOf(last), b = list.indexOf(el);
      if (range && a >= 0) list.slice(Math.min(a, b), Math.max(a, b) + 1).forEach((x) => picked.add(x.dataset.id));
      else if (picked.has(el.dataset.id)) picked.delete(el.dataset.id);
      else picked.add(el.dataset.id);
      last = el;
      draw();
    }

    async function question(ids) {
      let msg = ids.length === 1 ? "Usunąć „" + find(ids[0]).dataset.name + "”?" : "Usunąć zaznaczone pozycje: " + ids.length + "?";
      if (lib) {
        const used = await post("/api/library/usage", { ids });
        const titles = [...new Set(Object.values(used).flat())];
        if (titles.length) {
          msg += "\n\nUżywane w: " + titles.slice(0, 6).join(", ") + (titles.length > 6 ? " i " + (titles.length - 6) + " innych" : "") + ".";
          msg += "\nGotowe filmy zostaną, ale przed kolejnym renderem trzeba będzie wybrać tam inny plik.";
        }
      } else {
        msg += "\n\nZniknie też gotowy plik i zaplanowane publikacje.";
      }
      return msg + "\n\nTej operacji nie można cofnąć.";
    }

    async function removeItems(ids) {
      if (!ids.length) return;
      try {
        if (!confirm(await question(ids))) return;
        // odtwarzany plik jest zablokowany przez system - najpierw go zwalniamy
        ids.forEach((id) => find(id).querySelectorAll("audio,video").forEach((m) => { m.pause(); m.removeAttribute("src"); m.load(); }));
        const r = await post(lib ? "/api/library/delete" : "/api/content/delete", { ids });
        if (r.errors.length) alert("Nie wszystko udało się usunąć:\n" + r.errors.join("\n"));
        location.reload();
      } catch (e) {
        alert("Nie udało się usunąć: " + e.message);
      }
    }

    items.forEach((el) => {
      el.querySelector("[data-del]").addEventListener("click", (e) => { e.preventDefault(); e.stopPropagation(); removeItems([el.dataset.id]); });
      el.querySelector(".mark-it").addEventListener("click", (e) => { e.preventDefault(); e.stopPropagation(); mode = true; toggle(el, e.shiftKey); });
      el.addEventListener("click", (e) => {
        if (!mode || e.target.closest("details, audio, .del, .mark-it")) return;
        e.preventDefault();
        toggle(el, e.shiftKey);
      }, true);
    });
    if (btn) btn.addEventListener("click", () => setMode(!mode));
    if (bar) {
      $("#bulk-all").addEventListener("click", () => { visible().forEach((el) => picked.add(el.dataset.id)); draw(); });
      $("#bulk-none").addEventListener("click", () => setMode(false));
      $("#bulk-del").addEventListener("click", () => removeItems([...picked]));
    }
    document.addEventListener("keydown", (e) => {
      if (!mode || /INPUT|TEXTAREA|SELECT/.test(document.activeElement.tagName)) return;
      if (e.key === "Escape") setMode(false);
      if (e.key === "Delete") removeItems([...picked]);
    });
    const q = $("#lib-q");
    if (q) q.addEventListener("input", () => {
      const v = q.value.trim().toLowerCase();
      items.forEach((el) => { el.hidden = !!v && !el.dataset.find.includes(v); });
    });
  }

  window.RFBulk = bulk;
})();
