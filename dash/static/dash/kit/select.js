// own list for every select
(function () {
  const { esc, ico } = K,
    SHORT = { uk: "gb", usa: "us", uae: "ae" },
    LONG = 10;
  let made = 0,
    open = null;
  const mark = (o) =>
    "flag" in o.dataset
      ? K.flag({ iso2: o.dataset.flag })
      : o.dataset.logo && K.mark
        ? K.mark(o.dataset.logo)
        : o.dataset.icon
          ? ico(o.dataset.icon)
          : "";
  const face = (o) => `${mark(o)}<span class="t">${esc(o.text)}</span>`;
  const named = (sel) => {
    if (sel.getAttribute("aria-label")) return sel.getAttribute("aria-label");
    const l = sel.labels && sel.labels[0];
    if (!l) return "Choose";
    const c = l.cloneNode(true);
    c.querySelectorAll("select, input, textarea, button, [role]").forEach((x) => x.remove());
    return c.textContent.trim() || "Choose";
  };

  // from = the field shown
  K.drop = (sel, from, first) => {
    if (open) open();
    const label = named(sel),
      id = `dl${++made}`,
      long = sel.options.length > LONG,
      touch = matchMedia("(pointer: coarse)").matches,
      pop = document.createElement("div");
    pop.className = "pop lst";
    pop.popover = "auto";
    pop.innerHTML = `${
      long
        ? `<div class="fnd">${ico("search")}<input type="search" role="combobox" aria-expanded="true" aria-autocomplete="list" aria-controls="${id}" aria-label="Find in ${esc(
            label,
          )}" placeholder="Find" autocomplete="off" spellcheck="false"></div>`
        : ""
    }<div class="ops" role="listbox" id="${id}" tabindex="-1" aria-label="${esc(label)}"></div>`;
    // must sit inside the dialog
    (sel.closest("dialog, .dd") || document.body).append(pop);
    const ops = pop.querySelector(".ops"),
      q = pop.querySelector("input"),
      host = q || ops;
    let list = [],
      at = -1,
      typed = "",
      timer;
    const go = (i, mid) => {
      at = i;
      const all = ops.querySelectorAll(".o");
      all.forEach((x, n) => x.classList.toggle("on", n === i));
      if (!all[i]) return host.removeAttribute("aria-activedescendant");
      host.setAttribute("aria-activedescendant", all[i].id);
      all[i].scrollIntoView({ block: mid ? "center" : "nearest" });
    };
    const step = (by) => {
      const n = list.length;
      for (let k = 1, i = at; k <= n; k++) {
        i = (i + by + n) % n;
        if (!list[i].disabled) return go(i);
      }
    };
    const fill = () => {
      const w = q ? q.value.trim().toLowerCase() : "",
        same = (o) => (SHORT[w] || w) === o.dataset.flag,
        starts = (o) => o.text.toLowerCase().startsWith(w) || same(o),
        hit = (o) =>
          !o.hidden && (!w || starts(o) || `${o.text} ${o.dataset.note || ""} ${o.parentNode.label || ""}`.toLowerCase().includes(w)),
        some = (all) => {
          const L = all.filter(hit);
          const rank = (o) => (same(o) ? 0 : starts(o) ? 1 : 2);
          return (w ? L.sort((a, b) => rank(a) - rank(b)) : L).map(row).join("");
        },
        row = (o) =>
          `<div class="o" role="option" id="${id}-${list.push(o) - 1}" data-n="${list.length - 1}" aria-selected="${o.selected}"${
            o.disabled ? ' aria-disabled="true"' : ""
          }>${face(o)}${o.dataset.note ? `<span class="nt">${esc(o.dataset.note)}</span>` : ""}${o.selected ? ico("check") : ""}</div>`;
      list = [];
      let html = "",
        run = [];
      const flush = () => ((html += some(run)), (run = []));
      [...sel.children].forEach((c) => {
        if (c.tagName !== "OPTGROUP") return c.dataset.last || run.push(c);
        flush();
        const in0 = some([...c.children]);
        if (in0)
          html += `<div role="group" aria-label="${esc(c.label)}"><div class="ng" aria-hidden="true">${esc(c.label)}</div>${in0}</div>`;
      });
      flush();
      if (!list.length) html = '<div class="none">No matches</div>';
      const last = [...sel.children].filter((c) => c.dataset.last);
      if (last.length) html += `<hr>${last.map(row).join("")}`;
      ops.innerHTML = html;
      const now = w ? list.findIndex((o) => !o.disabled) : list.findIndex((o) => o.selected);
      go(Math.max(0, now));
    };
    const place = () => {
      if (!from.isConnected) return shut();
      const r = from.getBoundingClientRect(),
        dock = sel.closest("dialog") || !K.$("dock") ? 0 : K.$("dock").offsetHeight,
        under = innerHeight - dock - r.bottom - 14,
        over = r.top - 14,
        up = under < Math.min(pop.scrollHeight, 300) && over > under;
      pop.style.minWidth = `${Math.min(Math.max(r.width, long ? 240 : 0), innerWidth - 16)}px`;
      pop.style.maxHeight = `${Math.min(up ? over : under, 400)}px`;
      pop.style.top = up ? "auto" : `${r.bottom + 6}px`;
      pop.style.bottom = up ? `${innerHeight - r.top + 6}px` : "auto";
      pop.style.left = `${Math.max(8, Math.min(r.left, innerWidth - pop.offsetWidth - 8))}px`;
    };
    const moved = (e) => (e.target.nodeType === 1 && pop.contains(e.target)) || place();
    const gone = new MutationObserver((all) => {
      if (!from.isConnected) return shut();
      // options that load late
      if (all.some((m) => sel.contains(m.target))) fill(), place();
    });
    const shut = () => {
      if (open !== shut) return;
      open = null;
      gone.disconnect();
      ["scroll", "resize"].forEach((n) => removeEventListener(n, moved, true));
      const back = pop.contains(document.activeElement);
      from.setAttribute("aria-expanded", "false");
      if (from === sel) from.removeAttribute("aria-expanded");
      pop.remove();
      if (back && from.isConnected) from.focus();
    };
    const take = (i) => {
      const o = list[i];
      if (o && o.disabled) return;
      shut();
      if (from.isConnected) from.focus();
      if (!o || o.selected) return;
      sel.selectedIndex = o.index;
      ["input", "change"].forEach((n) => sel.dispatchEvent(new Event(n, { bubbles: true })));
    };
    const jump = (k) => {
      clearTimeout(timer);
      timer = setTimeout(() => (typed = ""), 600);
      typed += k.toLowerCase();
      const start = typed.length > 1 ? at : at + 1,
        i = list.map((_, n) => (n + start) % list.length).find((n) => !list[n].disabled && list[n].text.toLowerCase().startsWith(typed));
      if (i !== undefined) go(i);
    };
    pop.addEventListener("keydown", (e) => {
      const k = e.key;
      e.stopPropagation();
      if (e.isComposing) return;
      if (k === "Tab") return shut();
      if (k === "ArrowDown") step(1);
      else if (k === "ArrowUp") step(-1);
      else if (k === "Home" && !q) (at = -1), step(1);
      else if (k === "End" && !q) (at = 0), step(-1);
      else if (k === "Enter" || (k === " " && !q && !typed)) take(at);
      else if (k === "Escape") shut();
      else {
        if (!q && k.length === 1 && !e.ctrlKey && !e.metaKey && !e.altKey) jump(k);
        return;
      }
      e.preventDefault();
    });
    pop.addEventListener("input", (e) => {
      e.stopPropagation();
      fill();
      place();
    });
    pop.addEventListener("change", (e) => e.stopPropagation());
    pop.addEventListener("toggle", (e) => e.newState === "closed" && shut());
    ops.addEventListener("pointerdown", (e) => e.pointerType === "mouse" && e.preventDefault());
    ops.addEventListener("pointermove", (e) => {
      const o = e.target.closest(".o");
      if (o && +o.dataset.n !== at && !list[+o.dataset.n].disabled) go(+o.dataset.n);
    });
    pop.addEventListener("click", (e) => {
      const o = e.target.closest(".o");
      e.stopPropagation();
      if (e.target !== q) e.preventDefault();
      if (o) take(+o.dataset.n);
    });
    open = shut;
    pop.showPopover();
    if (q && first) q.value = first;
    fill();
    pop.style.width = `${Math.ceil(pop.getBoundingClientRect().width)}px`;
    place();
    go(at, 1);
    from.setAttribute("aria-expanded", "true");
    if (!q || !touch) host.focus({ preventScroll: true });
    ["scroll", "resize"].forEach((n) => addEventListener(n, moved, true));
    gone.observe(document, { childList: true, subtree: true });
  };
  K.drop.face = face;
  K.drop.isOpen = () => !!open;

  // phones keep their own picker
  if (!HTMLElement.prototype.showPopover || matchMedia("(pointer: coarse)").matches) return;
  const ours = (e) => {
    const s = e.target.closest && e.target.closest("select.in");
    return s && !s.multiple && s.size < 2 && !s.disabled ? s : null;
  };
  let was = false,
    down = null;
  document.addEventListener(
    "pointerdown",
    (e) => {
      was = !!open && !e.target.closest(".lst");
      down = e.target;
    },
    true,
  );
  // keeps the window open
  document.addEventListener(
    "click",
    (e) => {
      if (was && e.target.tagName === "DIALOG") e.stopPropagation();
    },
    true,
  );
  document.addEventListener("mousedown", (e) => {
    if (e.button || !ours(e)) return;
    e.preventDefault();
    ours(e).focus();
  });
  document.addEventListener("click", (e) => {
    const s = ours(e);
    // a label only moves focus
    if (s && s === down && !was) K.drop(s, s);
    was = false;
    down = null;
  });
  document.addEventListener("keydown", (e) => {
    const s = ours(e),
      letter = e.key.length === 1 && e.key !== " " && !e.ctrlKey && !e.metaKey && !e.altKey;
    if (!s || !(["ArrowDown", "ArrowUp", " "].includes(e.key) || (letter && s.options.length > LONG))) return;
    e.preventDefault();
    K.drop(s, s, letter ? e.key : "");
  });
})();
