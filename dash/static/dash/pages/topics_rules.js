(function () {
  const { $, esc, num, path, ico, sapi, dialog, skel, empty, toast } = K;
  const KINDS = {
    topics: {
      set: "clusters",
      kind: "cluster",
      one: "topic",
      many: "topics",
      f: "query",
      u: ["query", "queries"],
      ex: "running shoes",
      exs: "running shoes\nblue shoes",
    },
    sections: {
      set: "groups",
      kind: "group",
      one: "section",
      many: "sections",
      f: "page",
      u: ["page", "pages"],
      ex: "/blog/",
      exs: "/blog/\n/guides/",
    },
  };
  const OPL = {
      contains: "contains",
      any: "contains any of",
      word: "has the whole word",
      equals: "is",
      not_contains: "does not contain",
      not_any: "contains none of",
      not_equals: "is not",
      regex: "matches regex",
      not_regex: "does not match regex",
    },
    WORDS = /^\\b\(((?:[\w '-]+)(?:\|[\w '-]+)*)\)s\?\\b$/,
    many = (o) => o === "any" || o === "not_any" || o === "word",
    rex = (o) => o === "regex" || o === "not_regex",
    cap = (s) => s[0].toUpperCase() + s.slice(1),
    rxs = (s) => s.replace(/[.*+?^${}()|[\]\\]/g, "\\$&"),
    lines = (s) =>
      s
        .split(/[\n,|]/)
        .map((x) => x.trim())
        .filter(Boolean),
    vals = (r) => (Array.isArray(r.value) ? r.value : many(r.op) ? lines(r.value) : [r.value]);
  // whole words are saved as regex
  const shown = (r) => {
      const m = r.op === "regex" && WORDS.exec(r.value);
      return m ? { field: r.field, op: "word", value: m[1].split("|") } : r;
    },
    // Google saves queries in small letters
    small = (r) => (s) => (r.field === "query" ? s.toLowerCase() : s),
    stored = (r) =>
      r.op === "word"
        ? { field: r.field, op: "regex", value: `\\b(${vals(r).map(small(r)).map(rxs).join("|")})s?\\b` }
        : { field: r.field, op: r.op, value: many(r.op) ? vals(r) : r.value };
  const say = (rules, f) =>
    rules
      .map(shown)
      .map((r) => `${r.field === f ? "" : `${r.field} `}${OPL[r.op]} ${vals(r).map((v) => `"${v}"`).join(", ")}`)
      .join(" and ");
  const send = (p, method, body) => sapi(p, {}, { method, body, state: false }),
    base = (P) => `settings/${P.set}/`,
    bad = (e) => toast(e.message, 1);

  const undoToast = (text, fn) => {
    document.querySelectorAll(".toast.un").forEach((x) => x.remove());
    const e = document.createElement("div");
    e.className = "toast un";
    e.setAttribute("role", "status");
    e.innerHTML = `<span>${esc(text)}</span><button type="button">Undo</button>`;
    document.body.append(e);
    const t = setTimeout(() => e.remove(), 9000);
    e.querySelector("button").onclick = () => {
      clearTimeout(t);
      e.remove();
      fn().catch(bad);
    };
  };
  const sure = (title, text, yes, act) => {
    const d = dialog(
      "ok",
      "sm",
      `<form class="fm"><h3>${title}</h3>${text ? `<div class="muted">${text}</div>` : ""}<div class="end"><button type="button" class="pill" data-close>Cancel</button><button class="dk">${yes}</button></div></form>`,
    );
    d.querySelector("form").onsubmit = (e) => {
      e.preventDefault();
      act(d).catch(bad);
    };
  };

  // matched words are marked
  const words = (rules, field) => {
    const a = rules
      .map(shown)
      .filter((r) => r.field === field && ["contains", "equals", "any", "word", "regex"].includes(r.op))
      .flatMap((r) =>
        r.op === "regex"
          ? [r.value]
          : vals(r)
              .map((v) => v.trim())
              .filter(Boolean)
              .sort((x, y) => y.length - x.length)
              .map(rxs)
              .map((v) => (r.op === "word" ? `\\b${v}` : v)),
      )
      .filter(Boolean);
    try {
      return a.length ? new RegExp(a.join("|"), "gi") : null;
    } catch (e) {
      return null;
    }
  };
  const lit = (s, w) => {
    let o = "",
      at = 0;
    if (w)
      for (const m of s.matchAll(w))
        if (m[0]) {
          o += `${esc(s.slice(at, m.index))}<mark>${esc(m[0])}</mark>`;
          at = m.index + m[0].length;
        }
    return o + esc(s.slice(at));
  };
  function matcher(box, none) {
    let n = 0,
      tm;
    const idle = () => {
      box.classList.remove("old");
      box.innerHTML = empty(none);
    };
    idle();
    return (body, w) => {
      const me = ++n;
      clearTimeout(tm);
      if (!body) return idle();
      if (!box.querySelector(".mt")) box.innerHTML = skel(4);
      else box.classList.add("old");
      tm = setTimeout(async () => {
        let h;
        try {
          const r = await send("settings/preview/", "POST", body),
            pg = r.unit === "pages";
          h = `<div class="mt"><strong>${num(r.matches)}</strong><span>${r.matches === 1 ? (pg ? "page" : "query") : r.unit} match, last 16 months</span></div>${r.sample.length ? `<ol class="smp">${r.sample.map((s) => `<li class="t" title="${esc(s)}">${lit(pg ? path(s) : s, w)}</li>`).join("")}</ol>` : ""}`;
        } catch (e) {
          h = empty(esc(e.message));
        }
        if (me === n) {
          box.innerHTML = h;
          box.classList.remove("old");
        }
      }, 300);
    };
  }

  // o: item, from, use(body), saved(item, was), drop(item)
  function edit(P, o) {
    const blank = () => ({ field: P.f, op: "contains", value: "" }),
      x = o.item,
      src = x || o.from,
      D = src
        ? {
            name: src.name,
            star: !!src.priority,
            R: src.rules.map(shown).map((r) => ({ field: r.field, op: r.op, value: [].concat(r.value).join("\n") })),
          }
        : { name: "", star: false, R: [blank()] };
    const d = dialog(
      "ed",
      "big eb",
      `<form class="fw" novalidate><div class="fb"><h3>${x ? "Edit" : o.use ? "Suggested" : "New"} ${P.one}</h3><span class="sp"></span><button type="button" class="ib" data-close aria-label="Close">${ico("close")}</button></div><div class="ed"><div class="fm ef"><label for="e-n">Name</label><div class="two"><input class="in" id="e-n" maxlength="120" autocomplete="off" value="${esc(D.name)}">${o.use ? "" : `<button type="button" class="pill str" id="e-s" aria-pressed="${D.star}" data-tip="Starred ones count more in Opportunities">${ico("star")}Star</button>`}</div><div class="rl">${cap(P.u[1])} belong here when</div><div id="e-r"></div><div><button type="button" class="pill" id="e-a">${ico("plus")}Add rule</button></div></div><div class="pv" id="e-p" aria-live="polite"></div></div><div class="cf">${x ? '<button type="button" class="pill" id="e-d">Delete</button>' : ""}<span class="sp"></span><button type="button" class="pill" data-close>Cancel</button><button class="go">${o.use ? "Use this" : x ? "Save" : "Create"}</button></div></form>`,
    );
    d.setAttribute("data-stay", "");
    const rules = () => D.R.map(stored),
      full = () => D.R.every((r) => vals(r).join("").trim()),
      show = matcher($("e-p"), `Type a word to see the ${P.u[1]}`),
      look = () => show(full() ? { kind: P.kind, rules: rules() } : null, words(D.R, P.f)),
      hint = (r) =>
        rex(r.op) && /\(\?(=|!|<=|<!)/.test(r.value)
          ? "Lookarounds do not work on live Google data"
          : many(r.op)
            ? "One per line"
            : "";
    const paint = (at) => {
      $("e-r").innerHTML = D.R.map(
        (r, i) =>
          `${i ? '<div class="an">and</div>' : ""}<div class="ru" data-r="${i}"><select class="in" aria-label="Look in"><option value="query">Query</option><option value="page"${r.field === "page" ? " selected" : ""}>Page</option></select><select class="in" aria-label="Condition">${Object.entries(
            OPL,
          )
            .map(([k, l]) => `<option value="${k}"${k === r.op ? " selected" : ""}>${l}</option>`)
            .join(
              "",
            )}</select>${many(r.op) ? `<textarea class="in" rows="4" aria-label="Values" spellcheck="false" placeholder="${esc(P.exs)}">${esc(r.value)}</textarea>` : `<input class="in" aria-label="Value" spellcheck="false" autocomplete="off" placeholder="${P.ex}" value="${esc(r.value)}">`}<button type="button" class="ib" aria-label="Remove rule" data-tip="Remove rule"${D.R.length > 1 ? "" : " disabled"}>${ico("close")}</button><span class="hn">${hint(r)}</span></div>`,
      ).join("");
      $("e-r")
        .querySelectorAll("[data-r]")
        .forEach((el) => {
          const i = +el.dataset.r,
            r = D.R[i],
            [a, b, v, c, h] = el.children;
          a.onchange = () => {
            r.field = a.value;
            look();
          };
          b.onchange = () => {
            const m = many(r.op);
            r.op = b.value;
            if (m !== many(r.op)) {
              if (m) r.value = r.value.split("\n")[0];
              paint();
              $("e-r").querySelectorAll("[data-r]")[i].children[1].focus();
            } else h.textContent = hint(r);
            look();
          };
          v.oninput = () => {
            r.value = v.value;
            h.textContent = hint(r);
            look();
          };
          c.onclick = () => {
            D.R.splice(i, 1);
            paint();
            look();
          };
          if (i === at) v.focus();
        });
    };
    paint();
    look();
    $("e-n").focus();
    $("e-n").oninput = (e) => (D.name = e.target.value);
    $("e-a").onclick = () => {
      D.R.push(blank());
      paint(D.R.length - 1);
      look();
    };
    if ($("e-s"))
      $("e-s").onclick = () => {
        D.star = !D.star;
        $("e-s").setAttribute("aria-pressed", D.star);
      };
    if (x) $("e-d").onclick = () => o.drop(x, () => d.close());
    d.querySelector("form").onsubmit = async (e) => {
      e.preventDefault();
      if (!D.name.trim()) return toast("Give it a name", 1), $("e-n").focus();
      if (!full()) return toast("Each rule needs a word", 1);
      const b = d.querySelector(".go"),
        body = { name: D.name.trim(), rules: rules() };
      if (o.use) return d.close(), o.use(body);
      body.priority = D.star;
      b.disabled = true;
      try {
        const r = await send(x ? `${base(P) + x.id}/` : base(P), x ? "PATCH" : "POST", body);
        d.close();
        o.saved(r.item, x);
      } catch (z) {
        bad(z);
        b.disabled = false;
      }
    };
  }

  // add to rules that are one list
  const HOME = "^https?://[^/]+/?$";
  const merge = (P, x, v) => {
    const r = shown(x.rules[0]),
      a = vals(r),
      home = P.f === "page" && v.includes("/"),
      alt = v.map((z) => (P.f === "page" && z === "/" ? HOME : rxs(z))).join("|");
    if (x.rules.length !== 1 || r.field !== P.f) return null;
    const flat = r.op === "contains" || r.op === "any";
    if (flat && !home) return [{ field: P.f, op: "any", value: [...new Set(a.concat(v))] }];
    if (!flat && r.op !== "regex" && r.op !== "word") return null;
    const s = `${flat ? a.map(rxs).join("|") : stored(r).value}|${alt}`;
    return s.length > 500 ? null : [{ field: P.f, op: "regex", value: s }];
  };
  const SMALL = new Set(
    "a an and are as at be by can do does for from how i in is it me my near of on or the to uk us vs what when where which who why will with you your".split(
      " ",
    ),
  );
  // shorter words the picked ones share
  function phrases(P, v, pool) {
    if (P.f === "page") return [...new Set(v.map((u) => (/^\/[^/]+\//.exec(path(u)) || [])[0]).filter(Boolean))];
    const seen = {};
    v.forEach((s) => {
      const w = s.toLowerCase().split(/\s+/);
      for (const n of [2, 3])
        for (let i = 0; i + n <= w.length; i++) {
          const g = w.slice(i, i + n);
          if (SMALL.has(g[0]) || SMALL.has(g[n - 1])) continue;
          const t = g.join(" ");
          if (!v.includes(t)) seen[t] = pool.filter((x) => x.includes(t)).length + n / 10;
        }
    });
    const L = Object.entries(seen)
      .filter(([, c]) => c >= 2)
      .sort((a, b) => b[1] - a[1]);
    return L.filter(([t, c]) => !L.some(([u, k]) => u !== t && u.includes(t) && k >= 0.8 * c))
      .slice(0, 4)
      .map(([t]) => t);
  }
  // o: picked keys, items, pool of queries, saved(text, undo)
  function assign(P, o) {
    const pg = P.f === "page",
      ph = phrases(P, o.picked, o.pool),
      start = pg ? o.picked.map(path) : o.picked,
      nice = (s) =>
        cap(
          s
            .replace(/^\/|\/$/g, "")
            .replace(/[-_/]/g, " ")
            .trim() || "Home page",
        ),
      L = o.items.slice().sort((a, b) => a.name.localeCompare(b.name));
    const d = dialog(
      "as",
      "sm",
      `<form class="fm"><h3>Add to a ${P.one}</h3><label>${cap(P.one)}<select class="in" id="a-t"><option value="">New ${P.one}</option>${L.map((x) => `<option value="${x.id}"${merge(P, x, ["x"]) ? "" : " disabled"}>${esc(x.name)}${merge(P, x, ["x"]) ? "" : " (edit its rules)"}</option>`).join("")}</select></label><label id="a-w">Name<input class="in" id="a-n" maxlength="120" autocomplete="off" value="${esc(nice(ph[0] || start[0]))}"></label><label>${cap(P.u[1])} that contain<textarea class="in" id="a-v" rows="${Math.min(5, start.length)}" spellcheck="false">${esc(start.join("\n"))}</textarea></label>${ph.length ? `<div class="phr" role="group" aria-label="Shorter">${ph.map((t) => `<button type="button" class="pill" data-p="${esc(t)}">${esc(t)}</button>`).join("")}</div>` : ""}<div class="as" id="a-p" aria-live="polite"></div><div class="end"><button type="button" class="pill" data-close>Cancel</button><button class="go">Add</button></div></form>`,
    );
    const show = matcher($("a-p"), `Type a word to see the ${P.u[1]}`),
      get = () =>
        $("a-v")
          .value.split("\n")
          .map((x) => x.trim())
          .filter(Boolean),
      rule = (x) =>
        pg && x.includes("/")
          ? x.length > 1
            ? { field: P.f, op: "regex", value: x.map((z) => (z === "/" ? HOME : rxs(z))).join("|") }
            : { field: P.f, op: "equals", value: "/" }
          : x.length > 1
            ? { field: P.f, op: "any", value: x }
            : { field: P.f, op: "contains", value: x[0] || "" };
    let own = false;
    const look = () => {
      const x = get();
      d.querySelectorAll("[data-p]").forEach((b) =>
        b.setAttribute("aria-pressed", x.length === 1 && x[0] === b.dataset.p),
      );
      show(x.length ? { kind: P.kind, rules: [rule(x)] } : null, words([rule(x)], P.f));
      if (!own) $("a-n").value = x.length ? nice(x.length === 1 ? x[0] : ph[0] || x[0]) : "";
    };
    $("a-t").onchange = () => ($("a-w").hidden = !!$("a-t").value);
    $("a-n").oninput = () => (own = true);
    $("a-v").oninput = look;
    d.querySelectorAll("[data-p]").forEach(
      (b) =>
        (b.onclick = () => {
          $("a-v").value = b.dataset.p;
          look();
        }),
    );
    look();
    d.querySelector("form").onsubmit = async (e) => {
      e.preventDefault();
      const x = get(),
        to = o.items.find((y) => String(y.id) === $("a-t").value),
        b = d.querySelector(".go");
      if (!x.length) return toast("Type a word first", 1);
      b.disabled = true;
      try {
        if (to) {
          const was = to.rules,
            n = merge(P, to, x);
          if (!n) throw new Error("The rules are too long to add to");
          await send(`${base(P) + to.id}/`, "PATCH", { rules: n });
          d.close();
          o.saved(`Added to ${to.name}`, () => send(`${base(P) + to.id}/`, "PATCH", { rules: was }));
        } else {
          const r = await send(base(P), "POST", { name: $("a-n").value.trim(), priority: false, rules: [rule(x)] });
          d.close();
          o.saved(`${r.item.name} added`, () => send(`${base(P) + r.item.id}/`, "DELETE"));
        }
      } catch (z) {
        bad(z);
        b.disabled = false;
      }
    };
  }
  window.TRULES = { KINDS, say, send, base, undoToast, sure, edit, assign, bad };
})();
