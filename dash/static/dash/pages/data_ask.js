// shared by keywords, research and backlinks
(function () {
  const { $, esc, num, ico, all, sapi, dialog, toast } = K;
  const WORDS = {
      positions: ["keyword", "keywords", "Checking Google"],
      volume: ["keyword", "keywords", "Getting search volume"],
      ideas: ["question", "questions", "Getting keyword ideas"],
      site_keywords: ["question", "questions", "Getting keywords"],
      compare: ["question", "questions", "Comparing the two sites"],
      backlinks: ["list", "lists", "Getting backlinks"],
      authority: ["question", "questions", "Getting the domain score"],
    },
    post = (path, body, method) => sapi(path, {}, { body, method, state: false }),
    size = (n, job) => `${num(n)} ${WORDS[job][n === 1 ? 0 : 1]}`,
    list = (a) => (a.length < 2 ? a.join("") : `${a.slice(0, -1).join(", ")} or ${a[a.length - 1]}`);

  // one line, one next step
  const none = (keys, brings) => {
    const names = keys.could.slice(0, 4);
    return `<div class="no1">${ico("key")}<div><b>${brings}</b><p>${
      keys.mine
        ? `Add your own key from ${esc(list(names))}. You pay that tool yourself.${keys.bing ? ` Bing is free: <a class="lk at0" href="${all("account/connections/")}">connect Bing</a>` : ""}`
        : "The owner of this site can add a key from an SEO tool."
    }</p></div>${keys.mine ? `<a class="pill" href="${all("account/data/")}">${ico("plus")}Add key</a>` : ""}</div>`;
  };

  // price first, then the job
  function ask(o) {
    let q = null,
      run = 0;
    const d = dialog(
        "dq",
        `sm${o.wide ? " w" : ""}`,
        `<form class="fm" autocomplete="off"><h3>${o.title}</h3>${o.text ? `<div class="muted">${o.text}</div>` : ""}${o.fields || ""}<div class="qz old"><div><span>Uses</span><span>Working it out</span></div></div><label class="ckl" data-again hidden><input type="checkbox" name="again">Ask again for the saved ones too</label><div class="er" role="alert"></div><div class="end"><button type="button" class="pill" data-close>Cancel</button><button class="go" disabled>${o.yes || "Start"}</button></div></form>`,
      ),
      f = d.querySelector("form"),
      go = f.querySelector(".end .go"),
      say = (h) => (f.querySelector(".er").innerHTML = h);
    const body = () => ({ job: o.job, ...o.body(f), again: f.again.checked });
    const paint = () => {
      const left = q.left_text;
      f.querySelector(".qz").innerHTML =
        `<div><span>Tool</span><span>${esc(q.name)}</span></div>` +
        `<div><span>To ask</span><span>${q.ask ? size(q.ask, o.job) : "Nothing new"}${q.saved ? `<span class="s">${size(q.saved, o.job)} saved already, free</span>` : ""}</span></div>` +
        `<div><span>Uses</span><span>${q.ask ? (q.cost ? `About ${esc(q.uses)}` : "Free") : "Nothing"}</span></div>` +
        (left != null && q.cost ? `<div><span>Left of your monthly limit</span><span>${esc(left)}</span></div>` : "") +
        (q.note ? `<div><span class="s nt">${esc(q.note)}</span></div>` : "");
      f.querySelector(".qz").classList.remove("old");
      f.querySelector("[data-again]").hidden = !q.saved && !f.again.checked;
      go.disabled = !q.enough;
      go.textContent = q.ask ? o.yes || "Start" : "Show saved results";
      say(q.enough ? "" : `This goes over your monthly limit. <a class="lk at0" href="${all("account/data/")}">Data keys</a>`);
    };
    const price = async () => {
      const n = ++run;
      go.disabled = true;
      f.querySelector(".qz").classList.add("old");
      try {
        const r = await post("data-quote/", body());
        if (n !== run) return;
        q = r;
        paint();
      } catch (e) {
        if (n === run) say(esc(e.message) + (e.code === "no_data_key" ? ` <a class="lk at0" href="${all("account/data/")}">Data keys</a>` : ""));
      }
    };
    let t;
    f.addEventListener("input", () => {
      clearTimeout(t);
      t = setTimeout(price, 250);
    });
    f.onsubmit = async (e) => {
      e.preventDefault();
      if (!q || go.disabled) return;
      go.disabled = true;
      try {
        const r = await post("data-jobs/", { ...body(), price: q.cost });
        d.close();
        o.done(r.job, r);
      } catch (x) {
        say(esc(x.message));
        if (x.code === "price") price();
        go.disabled = false;
      }
    };
    price();
    return f;
  }

  // progress strip, then the page reads again
  function watch(el, job, done) {
    let j = job,
      stop = false;
    const draw = () => {
      const w = WORDS[j.job];
      el.hidden = false;
      el.innerHTML =
        j.state === "failed"
          ? `<div class="run0 bad">${ico("info")}<span class="t0"><b>${esc(j.tool)}:</b> ${esc(j.error ? j.error.message : "This stopped halfway. Try again.")}${j.done ? ` ${num(j.done)} of ${num(j.total)} were done.` : ""}</span><span class="sp"></span><button class="ib" type="button" data-x aria-label="Hide">${ico("close")}</button></div>`
          : `<div class="run0"><span class="t0">${w[2]} with ${esc(j.tool)}${j.total > 1 ? `, ${num(j.done)} of ${num(j.total)}` : ""}</span><span class="pb"><i style="width:${j.total > 1 ? Math.max(4, (100 * j.done) / j.total) : 40}%"></i></span><span class="sp"></span><button class="pill" type="button" data-s>Stop</button></div>`;
      if (el.querySelector("[data-x]")) el.querySelector("[data-x]").onclick = () => (el.hidden = true);
      if (el.querySelector("[data-s]"))
        el.querySelector("[data-s]").onclick = async (e) => {
          e.target.disabled = true;
          try {
            j = (await sapi(`data-jobs/${j.id}/`, {}, { method: "DELETE", state: false })).job;
          } catch (x) {
            toast(x.message, 1);
          }
        };
    };
    const open = () => j.state === "waiting" || j.state === "running";
    draw();
    if (!open()) return () => {};
    let wait = 700;
    const turn = async () => {
      if (stop || !el.isConnected) return;
      const was = j.done;
      try {
        j = (await sapi(`data-jobs/${j.id}/`, {}, { state: false })).job;
      } catch (e) {
        wait = 5000;
      }
      if (stop) return;
      if (open()) {
        draw();
        wait = Math.min(4000, wait + 300);
        return setTimeout(turn, wait);
      }
      if (j.state === "failed") draw();
      else el.hidden = true;
      if (j.state === "done") toast(j.used && j.used !== "$0.00" && !/^0 /.test(j.used) ? `Done, used ${j.used}` : "Done");
      done(j, was);
    };
    setTimeout(turn, wait);
    return () => (stop = true);
  }

  const INTENT = { informational: "Info", navigational: "Brand", commercial: "Compare", transactional: "Buy" },
    INTENT_TIP = { informational: "They want to learn something", navigational: "They look for one site or brand", commercial: "They compare before buying", transactional: "They are ready to buy or act" };
  const difficulty = (v) =>
      v == null ? '<span class="z">-</span>' : `<span class="dif" style="--dw:${v}%;--dc:${v < 30 ? "var(--ic-teal)" : v < 60 ? "var(--ic-amber)" : "var(--ic-orange)"}">${v}<i></i></span>`,
    usd = (v) => (v == null ? '<span class="z">-</span>' : `$${v.toFixed(2)}`),
    intent = (a) => (a && a.length ? a.slice(0, 1).map((x) => `<span class="lb" data-tip="${INTENT_TIP[x]}">${INTENT[x]}</span>`).join("") : '<span class="z">-</span>');
  const FEATURES = {
    ai_overview: ["AI answer", "bot", "violet"], featured_snippet: ["Highlighted answer", "star", "amber"], people_also_ask: ["People also ask", "help", "blue"],
    local_pack: ["Map results", "home", "teal"], images: ["Images", "image", "pink"], video: ["Videos", "desktop", "orange"], shopping: ["Shopping", "tag", "teal"],
    ads: ["Ads", "alert", "orange"], knowledge_panel: ["Knowledge panel", "panel", "iris"], top_stories: ["News", "page", "blue"], discussions: ["Forums", "chat", "violet"],
    sitelinks: ["Site links", "link", "blue"], reviews: ["Reviews", "star", "amber"], jobs: ["Jobs", "users", "teal"], events: ["Events", "calendar", "blue"],
    recipes: ["Recipes", "note", "orange"], hotels: ["Hotels", "home", "iris"], flights: ["Flights", "country", "blue"], answer_box: ["Direct answer", "check", "violet"],
    social: ["Social posts", "share", "pink"], apps: ["Apps", "mobile", "teal"], related_searches: ["Related searches", "search", "blue"],
  };
  const features = (a, n) =>
    a && a.length
      ? `<span class="ft0">${a.slice(0, n || 4).map((x) => `<span style="--ic:var(--ic-${FEATURES[x][2]})" data-tip="${FEATURES[x][0]}" role="img" aria-label="${FEATURES[x][0]}">${ico(FEATURES[x][1])}</span>`).join("")}${a.length > (n || 4) ? `<span data-tip="${a.slice(n || 4).map((x) => FEATURES[x][0]).join("|")}">+${a.length - (n || 4)}</span>` : ""}</span>`
      : '<span class="z">-</span>';
  const places = (r, on) => ({
    country: `<select class="in" name="country" aria-label="Country">${r.countries.map(([c, n]) => `<option value="${c}" data-flag="${esc(c.toLowerCase())}"${c === on.country ? " selected" : ""}>${esc(n)}</option>`).join("")}</select>`,
    language: `<select class="in" name="language" aria-label="Language">${r.languages.map(([c, n]) => `<option value="${c}"${c === on.language ? " selected" : ""}>${esc(n)}</option>`).join("")}</select>`,
  });
  // icons exist only for their own sites
  const HUES = ["blue", "violet", "teal", "orange", "iris", "pink"],
    mark = (d) => `<span class="mk" style="--c:var(--ic-${HUES[[...d].reduce((n, c) => n + c.charCodeAt(0), 0) % HUES.length]})" aria-hidden="true">${esc((d || "?")[0])}</span>`;
  // sorts, searches and pages rows it already has
  function grid(el, o) {
    const S = o.state,
      per = o.per || 50,
      cols = o.cols.filter(Boolean),
      sel = S.sel || (S.sel = new Set()),
      by = () => cols.find((c) => c.k === S.by) || cols.find((c) => c.k === o.by) || cols[0],
      nothing = (v) => v == null || v === "";
    if (!S.by) S.by = o.by;
    if (!S.dir) S.dir = o.dir || (by().up ? 1 : -1);
    const picked = () => {
      const w = (S.q || "").toLowerCase(),
        c = by(),
        L = o.rows.filter((r) => (!w || o.words(r).toLowerCase().includes(w)) && (!o.only || o.only.f(r)));
      return c.v
        ? L.map((r, i) => [r, i]).sort((a, b) => {
            const x = c.v(a[0]),
              y = c.v(b[0]);
            if (nothing(x) || nothing(y)) return nothing(x) - nothing(y) || a[1] - b[1];
            return (x < y ? -1 : x > y ? 1 : 0) * S.dir || a[1] - b[1];
          }).map((x) => x[0])
        : L;
    };
    el.innerHTML = `<div class="ch"><h3>${o.title}</h3>${o.note ? K.info(o.note) : ""}${o.sub ? `<span class="muted hs">${o.sub}</span>` : ""}<span class="sp"></span>${o.extra || ""}${o.rows.length > 12 ? `<input class="in" type="search" data-q placeholder="${o.find || "Search"}" aria-label="${o.find || "Search"}" autocomplete="off" value="${esc(S.q || "")}">` : ""}<span class="tools"></span></div><div class="bd"></div><div class="cf" hidden><span class="ct"></span><span class="pg"></span></div>${o.act ? '<div class="act" hidden></div>' : ""}`;
    const bd = el.querySelector(".bd"),
      cf = el.querySelector(".cf"),
      act = el.querySelector(".act");
    const marks = (V) => {
      if (!act) return;
      bd.querySelectorAll("[data-c]").forEach((c) => {
        c.checked = sel.has(c.dataset.c);
        c.closest("tr").classList.toggle("on", c.checked);
      });
      const can = V.map(o.id).filter(Boolean),
        n = can.filter((i) => sel.has(i)).length,
        top = bd.querySelector("[data-ca]");
      if (top) {
        top.checked = !!n && n === can.length;
        top.indeterminate = n > 0 && n < can.length;
      }
      act.hidden = !sel.size;
      if (sel.size) o.act(act, sel, () => (sel.clear(), marks(V)));
    };
    function draw() {
      const L = picked(),
        pages = Math.max(1, Math.ceil(L.length / per)),
        page = (S.page = Math.min(pages, Math.max(1, S.page || 1))),
        V = L.slice((page - 1) * per, page * per),
        c = by();
      if (!L.length) {
        bd.innerHTML = K.empty(S.q ? "Nothing here has these words" : o.empty || "Nothing here yet", (!S.q && o.next) || "");
        cf.hidden = true;
        return marks(V);
      }
      bd.innerHTML = `<table class="gr tk0 lv0 ${o.cls || ""}"><thead><tr>${o.act ? '<th scope="col" class="w" style="width:44px"><input type="checkbox" data-ca aria-label="Tick all on this page"></th>' : ""}${cols
        .map((x) => `<th scope="col" class="${x.c || ""}"${x.w ? ` style="width:${x.w}px"` : ""}${x === c ? ` aria-sort="${S.dir > 0 ? "ascending" : "descending"}"` : ""}>${x.v ? `<button type="button" data-s="${x.k}" aria-pressed="${x === c}">${x.l}${x === c ? (S.dir > 0 ? " ↑" : " ↓") : ""}</button>` : x.l || '<span class="sr">More</span>'}${x.t ? K.info(x.t) : ""}</th>`)
        .join("")}</tr></thead><tbody>${V.map((r, i) => `<tr data-i="${i}">${o.act ? `<td class="w">${o.id(r) ? `<input type="checkbox" data-c="${esc(o.id(r))}" aria-label="Tick ${esc(o.id(r))}">` : ""}</td>` : ""}${cols.map((x) => `<td class="${x.c || ""}">${x.h(r)}</td>`).join("")}</tr>`).join("")}</tbody></table>`;
      cf.hidden = pages < 2 && !o.foot;
      el.querySelector(".ct").innerHTML = pages > 1 ? `${num((page - 1) * per + 1)} to ${num(Math.min(L.length, page * per))} of ${num(L.length)}${o.foot ? `, ${o.foot}` : ""}` : o.foot || "";
      el.querySelector(".pg").innerHTML = pages > 1 ? `<button class="pill" type="button"${page < 2 ? " disabled" : ""}>Back</button><button class="pill" type="button"${page >= pages ? " disabled" : ""}>Next</button>` : "";
      el.querySelectorAll(".pg button").forEach((b, i) => (b.onclick = () => ((S.page = page + (i ? 1 : -1)), draw(), el.scrollIntoView({ block: "start" }))));
      bd.querySelectorAll("[data-s]").forEach(
        (b) =>
          (b.onclick = () => {
            const x = cols.find((z) => z.k === b.dataset.s);
            S.dir = S.by === x.k ? -S.dir : x.up ? 1 : -1;
            S.by = x.k;
            S.page = 1;
            draw();
            bd.querySelector(`[data-s="${x.k}"]`).focus();
          }),
      );
      bd.querySelectorAll("[data-c]").forEach((x) => (x.onchange = () => (x.checked ? sel.add(x.dataset.c) : sel.delete(x.dataset.c), marks(V))));
      if (bd.querySelector("[data-ca]"))
        bd.querySelector("[data-ca]").onchange = (e) => {
          V.map(o.id).filter(Boolean).forEach((i) => (e.target.checked ? sel.add(i) : sel.delete(i)));
          marks(V);
        };
      if (o.wire) o.wire(bd, V);
      marks(V);
    }
    const q = el.querySelector("[data-q]");
    if (q)
      q.oninput = () => {
        clearTimeout(q.t);
        q.t = setTimeout(() => ((S.q = q.value.trim()), (S.page = 1), draw()), 200);
      };
    if (o.rows.length) K.tools(el, o.title, () => K.save(`${K.site}-${o.csv[0]}.csv`, [o.csv[1]].concat(picked().map(o.csv[2]))));
    draw();
    return draw;
  }
  K.data = { grid, mark, post, none, ask, watch, difficulty, usd, intent, features, FEATURES, places, list, size };
})();
