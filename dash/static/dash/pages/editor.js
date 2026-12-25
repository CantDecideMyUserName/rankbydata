(() => {
  "use strict";
  const { $, all, api, boot, dialog, drawer, esc, num, short, pc, day, path, mid, ico, info, site, qs, set, sapi, go, seg, toast, skel, empty } = K;
  const call = (p, extra, o) => sapi(p, extra || {}, { state: false, ...o });
  const bad = (e) => toast(e.message.replace(/\.$/, ""), 1);
  const safe = (u) => (/^https?:/.test(u || "") ? u : "");
  const many = (n, one, more) => `${num(n)} ${n === 1 ? one : more || `${one}s`}`;
  const when = (s) => {
    const d = new Date(s);
    return day(d.toLocaleDateString("sv-SE"), d.getFullYear() !== new Date().getFullYear());
  };
  const clock = (s) => (s ? `${when(s)}, ${new Date(s).toTimeString().slice(0, 5)}` : "");
  let turn = 0;

  // list of drafts and pages
  let L = null;
  async function home() {
    const me = ++turn;
    if (!L) $("wrap").innerHTML = `<section class="card full"><div class="ch0"><span class="sk" style="width:120px"></span></div>${skel(8)}</section>`;
    let r;
    try {
      r = await call("editor/", { q: qs.get("q") || "", p: qs.get("p") || "" });
    } catch (e) {
      if (me === turn) fail(e, home);
      return;
    }
    if (me !== turn) return;
    L = r;
    const cta = $("cta");
    cta.hidden = !r.can_edit;
    cta.disabled = false;
    cta.innerHTML = `${ico("plus")}<span>New page</span>`;
    cta.onclick = fresh;
    const typing = document.activeElement === $("q");
    if (!typing) $("wrap").innerHTML = `${r.drafts.length ? drafts(r) : ""}${r.watched ? pages() : off(r)}`;
    if ($("turn")) $("turn").onclick = watch;
    if (r.watched) fill(r, typing);
    $("wrap")
      .querySelectorAll("[data-rm]")
      .forEach((b) => (b.onclick = () => remove(b)));
  }
  function fail(e, again) {
    $("wrap").innerHTML = `<section class="card full">${empty(esc(e.message), `<button class="pill" type="button" id="rt">${e.status === 404 ? "All pages" : "Try again"}</button>`)}</section>`;
    $("rt").onclick = () => (e.status === 404 ? (location.href = go("editor/")) : again());
  }
  const to = (k, v) => esc(go(`editor/?${k}=${encodeURIComponent(v)}`));
  const place = (u) => (path(u) === "/" ? "Home page" : mid(path(u)));
  const name = (d) => d.title || d.query || (path(d.page) === "/" ? "Home page" : path(d.page));
  function drafts(r) {
    const live = (d) => (d.change ? `<a class="lk z" style="margin:0" href="${result(d)}">Live, see the result</a>` : "");
    return `<section class="card full"><div class="ch"><h3>Your drafts</h3><span class="muted">${num(r.drafts.length)}</span></div><div class="ls1" style="--c:150px 104px 84px 84px 34px;--c1:150px 84px 34px;--c0:34px">${r.drafts
      .map(
        (d) =>
          `<div class="lr"><span class="w"><a class="u" href="${to("draft", d.id)}"><span class="t">${esc(name(d))}</span></a><small class="t">${
            d.page ? (path(d.page) === "/" ? "Home page" : esc(path(d.page))) : `New page for "${esc(d.query)}"`
          }</small></span><span class="r hs">${live(d)}</span><span class="r muted md">${many(d.words, "word")}</span><span class="r muted md">${many(d.versions, "version")}</span><span class="r muted hs">${when(d.updated)}</span><span class="r">${
            r.can_edit ? `<button class="ib z" type="button" data-rm="${d.id}" data-tip="Delete" aria-label="Delete draft">${ico("trash")}</button>` : ""
          }</span></div>`,
      )
      .join("")}</div></section>`;
  }
  const pages = () =>
    `<section class="card full" id="ls"><div class="ch lh"><h3>Pages to improve</h3>${info(
      "Pages of your site, read once a day. First the ones shown most in Google for words their text never mentions, in the last 3 months.",
    )}<span class="muted" id="ln"></span><span class="sp"></span><input class="in" id="q" type="search" placeholder="Search pages" aria-label="Search pages" maxlength="200" autocomplete="off" value="${esc(qs.get("q") || "")}"></div><div id="bd"></div><div class="cf" id="cf"></div></section>`;
  function fill(r, typing) {
    $("ln").textContent = num(r.total);
    const most = Math.max(1, ...r.rows.map((x) => (x.impressions ? x.missed / x.impressions : 0)));
    $("bd").innerHTML = r.rows.length
      ? `<div class="ls1" style="--c:84px 100px 76px 150px;--c1:84px 150px;--c0:104px"><div class="lr h"><span>Page</span><span class="r hs">Clicks</span><span class="r md">Impressions</span><span class="r md">Queries</span><span class="r">Not in the text</span></div>${r.rows
          .map(
            (x) =>
              `<div class="lr"><span class="w"><a class="u" href="${to("page", x.page)}" title="${esc(x.page)}">${place(x.page)}</a><small class="t">${esc(x.title)}</small></span><span class="r hs"><b>${short(
                x.clicks,
              )}</b></span><span class="r md">${short(x.impressions)}</span><span class="r md">${num(x.queries)}</span><span class="r mt0">${
                x.missing == null
                  ? '<span class="muted">Text not read</span>'
                  : x.missing
                  ? `<span><b>${num(x.missing)}</b> <span class="muted">of ${num(x.queries)}</span></span><i style="--w:${((100 * x.missed) / (x.impressions || 1) / most).toFixed(1)}%"></i>`
                  : `<span class="muted">${x.queries ? "None" : "-"}</span>`
              }</span></div>`,
          )
          .join("")}</div>`
      : empty(qs.get("q") ? "No matches" : "Your pages show here after the first check of your site");
    $("cf").hidden = r.pages < 2;
    $("cf").innerHTML = `<span>Page ${num(r.page)} of ${num(r.pages)}</span><button class="pill" type="button"${r.page < 2 ? " disabled" : ""}>Back</button><button class="pill" type="button"${r.page >= r.pages ? " disabled" : ""}>Next</button>`;
    $("cf")
      .querySelectorAll(".pill")
      .forEach((b, i) => (b.onclick = () => set({ p: r.page + (i ? 1 : -1) })));
    const q = $("q");
    if (!typing)
      q.oninput = () => {
        clearTimeout(q.t);
        q.t = setTimeout(() => set({ q: q.value.trim() || null, p: null }), 350);
      };
  }
  const off = (r) =>
    `<section class="card full start"><h2>Improve the pages you have</h2><p>Every page of ${esc(site)} is read once a day. Then you can change its text here, next to the queries it shows for.</p>${
      r.can_edit ? '<button class="pill" type="button" id="turn">Watch my site</button>' : ""
    }</section>`;
  async function watch() {
    $("turn").disabled = true;
    try {
      await call("competitors/", {}, { body: { own: true, check: true } });
      toast("Your site is now watched");
    } catch (e) {
      bad(e);
    }
    L = null;
    home();
  }
  // second press deletes
  function remove(b) {
    if (!b.dataset.sure) {
      b.dataset.sure = 1;
      b.className = "dk z";
      b.style.justifySelf = "end";
      b.textContent = "Delete?";
      b.closest(".lr").style.setProperty("--c", "150px 104px 84px 84px 74px");
      b.closest(".lr").style.setProperty("--c1", "150px 84px 74px");
      b.closest(".lr").style.setProperty("--c0", "74px");
      return setTimeout(() => b.isConnected && home(), 5000);
    }
    b.disabled = true;
    call(`editor/drafts/${b.dataset.rm}/`, {}, { method: "DELETE" }).then(() => (toast("Draft deleted"), home()), bad);
  }
  function fresh() {
    const d = dialog(
      "new",
      "sm",
      `<form class="fm1"><h3 style="margin:0;font-size:16px">New page</h3><label>What should people search for to find it?<input class="in" id="nq" maxlength="300" required autocomplete="off" placeholder="running shoes for wide feet"></label><div class="fin"><button class="pill" type="button" data-close>Cancel</button><button class="go">Create</button></div></form>`,
    );
    d.querySelector("form").onsubmit = (e) => {
      e.preventDefault();
      const q = $("nq").value.trim();
      if (!q) return;
      $("nq").value = "";
      d.close();
      location.href = go(`editor/?query=${encodeURIComponent(q)}`);
    };
  }
  const result = (d) => esc(go(`notes/?impact=change:${d.change.id}`));

  // draft, or page not changed
  let D = null,
    X = null,
    dirty = false,
    busy = null,
    clockId,
    tab = "queries",
    ai = { task: "rewrite", note: "", question: "" },
    part = null,
    key = null,
    stop = null,
    S1 = null;
  const text = () => $("txt");
  async function open() {
    const me = ++turn,
      ask = {};
    ["draft", "page", "query"].forEach((k) => qs.get(k) && (ask[k] = qs.get(k)));
    $("wrap").innerHTML = `<div class="ed"><section class="card">${skel(12)}</section><aside><section class="card">${skel(4)}</section><section class="card">${skel(8)}</section></aside></div>`;
    $("cta").hidden = true;
    $("act").hidden = true;
    let r;
    try {
      r = await call("editor/open/", ask);
    } catch (e) {
      if (me === turn) fail(e, open);
      return;
    }
    if (me !== turn) return;
    // open the draft there is
    if (r.other) return location.replace(go(`editor/?draft=${r.other}`));
    D = { ...r.draft, can: r.can_edit, live: r.live };
    dirty = false;
    ai.task = D.html ? "rewrite" : "outline";
    frame();
    try {
      const x = await call("editor/data/", ask);
      if (me !== turn) return;
      X = x;
      D.state = x.state;
      paint();
    } catch (e) {
      if (me === turn) $("hlp").innerHTML = `<section class="card">${empty(esc(e.message))}</section>`;
    }
  }

  function frame() {
    const what = D.page ? `<a class="o" href="${esc(safe(D.page))}" target="_blank" rel="noopener" aria-label="Open the live page">${ico("external")}</a>` : "";
    $("sub").innerHTML = `<a class="pill" id="bk" href="${esc(go("editor/"))}">All pages</a><b title="${esc(D.page || D.query)}">${D.page ? place(D.page) : `<span class="t">${esc(D.query)}</span>`}</b>${what}<span class="muted t" id="st"></span>`;
    $("bk").onclick = (e) => {
      if (!dirty) return;
      e.preventDefault();
      save().then(() => !dirty && (location.href = $("bk").href));
    };
    $("act").hidden = false;
    $("act").innerHTML = `<button class="pill" type="button" id="cmp">${ico("split")}Compare</button><button class="pill" type="button" id="vrs">${ico("layers")}Versions</button><details class="dd" id="dl"><summary class="pill">${ico(
      "download",
    )}Download${ico("chevronDown")}</summary><div class="pop r"><button class="o" type="button" data-e="copy">${ico("copy")}<span class="t">Copy the text</span></button><button class="o" type="button" data-e="doc">${ico("download")}<span class="t">For Word</span></button><button class="o" type="button" data-e="html">${ico("download")}<span class="t">HTML</span></button><button class="o" type="button" data-e="md">${ico("download")}<span class="t">Markdown</span></button></div></details>`;
    $("cmp").onclick = () => sides();
    $("vrs").onclick = past;
    $("act")
      .querySelectorAll("[data-e]")
      .forEach((b) => (b.onclick = () => (($("dl").open = false), take(b.dataset.e))));
    const cta = $("cta");
    cta.hidden = !D.can;
    cta.innerHTML = `${ico("check")}<span>Save version</span>`;
    cta.onclick = version;
    const tools = [
      ["formatBlock:h2", "H2", "Heading"],
      ["formatBlock:h3", "H3", "Smaller heading"],
      ["formatBlock:p", "Text", "Plain text"],
      0,
      ["bold", "<b>B</b>", "Bold"],
      ["italic", "<i>I</i>", "Italic"],
      ["insertUnorderedList", "List", "List"],
      ["insertOrderedList", "1. 2.", "Numbered list"],
      ["link", "Link", "Link"],
      0,
      ["undo", "Undo", "Undo"],
      ["redo", "Redo", "Redo"],
    ];
    $("wrap").innerHTML = `<div class="ed"><section class="card"><div class="gg"><label>Title<input class="in" id="ti" maxlength="300" autocomplete="off"><small id="tn"></small></label><label>Description<textarea class="in" id="de" rows="2" maxlength="600"></textarea><small id="dn"></small></label><div class="rt1" id="rate" hidden></div></div><div class="tools1" id="tb" role="toolbar" aria-label="Text">${tools
      .map((t) => (t ? `<button type="button" data-c="${t[0]}" title="${t[2]}" aria-label="${t[2]}">${t[1]}</button>` : '<i class="l"></i>'))
      .join("")}<span class="muted" id="wc"></span></div><div class="txt" id="txt" role="textbox" aria-multiline="true" aria-label="Text of the page" data-hint="Write here, or let the AI suggest an outline."></div></section><aside id="hlp"><section class="card">${skel(4)}</section><section class="card">${skel(8)}</section></aside></div>`;
    const none = D.live && D.live.moved && D.can;
    $("wn").hidden = !none;
    $("wn").textContent = none ? "A script puts the text of this page in place, so Rank by Data could not read it. Paste it here to work on it." : "";
    $("ti").value = D.title;
    $("de").value = D.description;
    // cleaned by the server
    text().innerHTML = D.html;
    if (D.can) {
      text().contentEditable = "true";
      document.execCommand("defaultParagraphSeparator", false, "p");
    } else {
      $("tb").hidden = true;
      $("ti").readOnly = $("de").readOnly = true;
    }
    [$("ti"), $("de"), text()].forEach((x) => x.addEventListener("input", changed));
    text().addEventListener("paste", paste);
    text().addEventListener("drop", (e) => e.preventDefault());
    text().addEventListener("click", (e) => e.target.closest("a") && (e.metaKey || e.ctrlKey) && safe(e.target.closest("a").href) && window.open(e.target.closest("a").href, "_blank", "noopener"));
    $("tb")
      .querySelectorAll("button")
      .forEach((b) => {
        // the selection must stay
        b.onmousedown = (e) => e.preventDefault();
        b.onclick = () => command(b.dataset.c);
      });
    counts();
    said();
  }
  function command(c) {
    const [cmd, arg] = c.split(":");
    text().focus();
    if (cmd === "link") return linkUp();
    const same = cmd === "formatBlock" && document.queryCommandValue("formatBlock").toLowerCase() === arg;
    document.execCommand(cmd, false, cmd === "formatBlock" ? `<${same ? "p" : arg}>` : null);
    changed();
  }
  function linkUp() {
    const s = getSelection();
    if (!s.rangeCount || !text().contains(s.anchorNode)) return toast("Select the words first");
    const at = s.getRangeAt(0).cloneRange(),
      old = s.anchorNode.parentElement.closest("a");
    if (s.isCollapsed && !old) return toast("Select the words first");
    const d = dialog(
      "lnk",
      "sm",
      `<form class="fm1"><h3 style="margin:0;font-size:16px">Link</h3><label>Address<input class="in" id="la" autocomplete="off" placeholder="https://" value="${esc(old ? old.getAttribute("href") : "")}"></label><div class="fin">${old ? '<button class="pill" type="button" id="lx">Take the link out</button>' : ""}<button class="pill" type="button" data-close>Cancel</button><button class="go">${old ? "Save" : "Add"}</button></div></form>`,
    );
    const back = () => {
      d.close();
      text().focus();
      s.removeAllRanges();
      s.addRange(at);
      if (old && at.collapsed) s.selectAllChildren(old);
    };
    if ($("lx")) $("lx").onclick = () => (back(), document.execCommand("unlink"), changed());
    d.querySelector("form").onsubmit = (e) => {
      e.preventDefault();
      const u = $("la").value.trim();
      if (!/^(https?:\/\/|mailto:|\/(?!\/)|#)/i.test(u)) return toast("Start the address with https://", 1);
      back();
      document.execCommand("createLink", false, u);
      changed();
    };
  }
  async function paste(e) {
    e.preventDefault();
    const html = e.clipboardData.getData("text/html"),
      plain = e.clipboardData.getData("text/plain");
    if (!html) return document.execCommand("insertText", false, plain);
    const s = getSelection(),
      at = s.rangeCount && s.getRangeAt(0).cloneRange();
    try {
      const r = await call("editor/tidy/", {}, { body: { html } });
      if (at) {
        s.removeAllRanges();
        s.addRange(at);
      }
      // single line stays inline
      const one = r.html.match(/^<p>([^\n]*)<\/p>$/);
      document.execCommand("insertHTML", false, one ? one[1] : r.html);
    } catch (x) {
      document.execCommand("insertText", false, plain);
    }
    changed();
  }

  // saving
  function said(t) {
    if (!$("st")) return;
    $("st").textContent = t || (!D.can ? "You can look, not change" : D.id ? `Saved ${clock(D.updated)}${D.saved ? `, version ${D.version}` : ""}` : D.page ? `Live text, read ${clock(D.live && D.live.read)}` : "Not saved yet");
    $("cta").disabled = !D.can || (D.saved && !dirty);
  }
  function changed() {
    if (!D || !D.can) return;
    dirty = true;
    said("Not saved yet");
    counts();
    clearTimeout(clockId);
    clockId = setTimeout(save, 1500);
  }
  const count = (id, v, s) => {
    $(id).textContent = many(v.length, "letter");
    $(id).className = s && s.long ? "over" : "";
    $(id).title = s && s.long ? "Google cuts the end off" : "";
  };
  function counts() {
    count("tn", $("ti").value, D.state && D.state.title);
    count("dn", $("de").value, D.state && D.state.description);
    const n = (text().innerText.match(/\S*[\p{L}\p{N}]\S*/gu) || []).length;
    $("wc").textContent = many(n, "word");
  }
  async function save() {
    clearTimeout(clockId);
    if (!dirty || !D || !D.can) return busy;
    if (busy) return busy.then(save);
    const d = D,
      body = { title: $("ti").value, description: $("de").value, html: text().innerHTML };
    dirty = false;
    said("Saving");
    busy = (d.id
      ? call(`editor/drafts/${d.id}/`, {}, { method: "PATCH", body: { ...body, rev: d.rev } })
      : call("editor/drafts/", {}, { body: { ...body, page: d.page || null, query: d.query } })
    ).then(
      (r) => {
        const born = !d.id;
        Object.assign(d, r.draft, { state: r.state });
        busy = null;
        if (D !== d) return;
        if (born) {
          // same draft, own address
          const u = new URL(location);
          ["page", "query"].forEach((k) => (u.searchParams.delete(k), qs.delete(k)));
          u.searchParams.set("draft", d.id);
          qs.set("draft", d.id);
          history.replaceState(history.state, "", u);
        }
        if (!dirty) said();
        counts();
        paint();
      },
      (e) => {
        busy = null;
        if (D !== d) return bad(e);
        dirty = true;
        said("Not saved");
        if (e.code === "changed") {
          $("wn").hidden = false;
          $("wn").innerHTML = `${esc(e.message)} <button class="lk" type="button" id="ag" style="margin:0">Open it again</button>`;
          $("ag").onclick = () => ((dirty = false), ($("wn").hidden = true), open());
          return;
        }
        bad(e);
        clockId = setTimeout(save, 15000);
      },
    );
    return busy;
  }
  async function kept() {
    if (!D.id) dirty = true;
    await save();
    return D && D.id && !dirty;
  }
  async function version() {
    $("cta").disabled = true;
    if (!(await kept())) return said();
    try {
      const r = await call(`editor/drafts/${D.id}/versions/`, {}, { body: {} });
      Object.assign(D, r.draft);
      toast(`Version ${D.version} saved`);
    } catch (e) {
      bad(e);
    }
    said();
  }
  async function past() {
    if (!D.id) return toast("Save a version first");
    const d = drawer("Versions", skel(6));
    try {
      const r = await call(`editor/drafts/${D.id}/versions/`);
      d.querySelector(".db").innerHTML = r.versions.length
        ? `<ul class="vl">${r.versions
            .map(
              (v) =>
                `<li><b>Version ${num(v.number)}</b><button class="pill" type="button" data-x="${v.number}">Compare</button>${
                  D.can ? `<button class="pill" type="button" data-r="${v.number}">Go back to it</button>` : ""
                }<small>${clock(v.created)}, ${many(v.words, "word")}${v.by ? `, ${esc(v.by)}` : ""}</small></li>`,
            )
            .join("")}</ul>`
        : empty("No version saved yet. Save one before a big change");
      d.querySelectorAll("[data-x]").forEach((b) => (b.onclick = () => (d.close(), sides(b.dataset.x, "draft"))));
      d.querySelectorAll("[data-r]").forEach(
        (b) =>
          (b.onclick = async () => {
            b.disabled = true;
            await save();
            try {
              const x = await call(`editor/drafts/${D.id}/restore/`, {}, { body: { version: b.dataset.r } });
              Object.assign(D, x.draft, { state: x.state });
              put();
              d.close();
              toast(`Back to version ${b.dataset.r}. The text you had is kept too`);
            } catch (e) {
              bad(e);
              b.disabled = false;
            }
          }),
      );
    } catch (e) {
      d.querySelector(".db").innerHTML = empty(esc(e.message));
    }
  }
  function put() {
    $("ti").value = D.title;
    $("de").value = D.description;
    text().innerHTML = D.html;
    dirty = false;
    counts();
    said();
    paint();
  }
  const parts = (rows) => rows.map(([m, t]) => (m === "=" ? esc(t) : m === "-" ? `<del class="x">${esc(t)}</del>` : `<ins class="x">${esc(t)}</ins>`)).join("");
  async function sides(a, b) {
    if (!(await kept())) return;
    dialog("cmpd", "big", `<div class="dw"><div class="ch"><h3>Compare</h3><span class="pair1" id="vv"></span><span class="sp"></span><button class="ib" data-close aria-label="Close">${ico("close")}</button></div><div class="db" id="cb">${skel(8)}</div></div>`);
    let list = [];
    try {
      list = (await call(`editor/drafts/${D.id}/versions/`)).versions;
    } catch (e) {}
    const opts = [...(D.page ? [["live", "Live page"]] : []), ["draft", "Draft"], ...list.map((v) => [String(v.number), `Version ${v.number}`])],
      name = Object.fromEntries(opts);
    a = a || (D.page ? "live" : list.length ? String(list[list.length - 1].number) : "draft");
    b = b || "draft";
    const pick = (id, on) => `<select class="in" id="${id}" aria-label="Side">${opts.map(([k, l]) => `<option value="${k}"${k === on ? " selected" : ""}>${l}</option>`).join("")}</select>`;
    $("vv").innerHTML = `${pick("va", a)}<span class="muted">and</span>${pick("vb", b)}`;
    const draw = async () => {
      $("cb").classList.add("old");
      try {
        const r = await call(`editor/drafts/${D.id}/compare/`, { a: $("va").value, b: $("vb").value });
        const cell = (x, same) => (x ? `<div class="${esc(x.tag)}${same ? " sm1" : ""}">${parts(x.parts)}</div>` : "<div></div>"),
          top = (l, x) => (x.a.length || x.b.length ? `<div><span class="lb1">${l}</span><br>${parts(x.a)}</div><div><span class="lb1">${l}</span><br>${parts(x.b)}</div>` : "");
        const n = r.rows.filter((x) => !x.same).length;
        $("cb").innerHTML = `<div class="sbs"><div class="hh">${name[$("va").value]}</div><div class="hh">${name[$("vb").value]}${n ? "" : ', <span class="muted">the text is the same</span>'}</div>${top("Title", r.title)}${top("Description", r.description)}${r.rows
          .map((x) => cell(x.a, x.same) + cell(x.b))
          .join("")}</div>`;
      } catch (e) {
        $("cb").innerHTML = empty(esc(e.message));
      }
      $("cb").classList.remove("old");
    };
    $("va").onchange = $("vb").onchange = draw;
    draw();
  }
  async function take(kind) {
    if (!(await kept())) return;
    try {
      const r = await call(`editor/drafts/${D.id}/export/`, { kind: kind === "copy" ? "html" : kind });
      if (D.state && D.state.facts) toast(`${many(D.state.facts, "fact")} still to fill in, look for [ADD`);
      if (kind === "copy") {
        const plain = text().innerText;
        await navigator.clipboard.write([new ClipboardItem({ "text/html": new Blob([r.html], { type: "text/html" }), "text/plain": new Blob([plain], { type: "text/plain" }) })]);
        return toast("Copied, with headings and links");
      }
      const a = document.createElement("a"),
        base = (D.page ? path(D.page) : D.query).replace(/[^\p{L}\p{N}]+/gu, "-").replace(/^-+|-+$/g, "") || "page";
      a.href = URL.createObjectURL(new Blob([r.text], { type: `${r.type};charset=utf-8` }));
      a.download = `${base}.${kind}`;
      a.click();
      setTimeout(() => URL.revokeObjectURL(a.href), 4000);
    } catch (e) {
      bad(e.code || e.status ? e : new Error("Could not copy"));
    }
  }

  // right side
  const covered = (s) => `${num(s.covered)} of ${num(s.queries)}`;
  function paint() {
    if (!X || !D || !D.state) return;
    const s = D.state,
      l = X.live,
      side = $("hlp");
    counts();
    const r = X.rate;
    $("rate").hidden = !r;
    if (r)
      $("rate").innerHTML = `<b>${pc(r.ctr)}</b> of the people who see this page in Google click it. Usual at its positions: <b>${pc(r.usual)}</b> ${info(
        `${many(r.clicks, "click")} from ${num(r.impressions)} impressions, ${when(X.start)} to ${when(X.end)}. Usual rates: ${r.source}, ${r.published}.`,
      )}`;
    if (!$("cv")) {
      side.innerHTML = `<section class="card" id="cv"></section><section class="card" id="pc"><div class="tbs"><div id="tabs" role="group" aria-label="Help"></div></div><div class="hbox" id="pn"></div></section><section class="card" id="lv"></section>`;
    }
    const bar = (n, x, c) => `<div class="bar1"><span>${n}</span><i style="--w:${x.queries ? (100 * x.covered) / x.queries : 0}%;--b:${c}"></i><b>${covered(x)}</b></div>`;
    const row = (n, k, f) => `<tr><td>${n}</td>${l ? `<td>${f ? f(l) : num(l[k])}</td>` : ""}<td>${f ? f(s) : num(s[k])}</td></tr>`;
    $("cv").innerHTML = `<div class="ch"><h3>Queries your text covers</h3>${info(
      "A query is covered when each of its words is in the title or the text, in any order. It is a check of words, not a promise about your position.",
    )}</div><div class="cv">${s.queries ? `${l ? bar("Live", l, "var(--p200)") : ""}${bar("Draft", s, "var(--p)")}` : `<span class="muted">${X.end ? "No queries found for this yet" : `<a class="lk" style="margin:0;padding:0" href="${esc(go("settings/data/"))}">Connect Search Console</a> to see your queries`}</span>`}<table>${l ? "<tr><th></th><th>Live</th><th>Draft</th></tr>" : ""}${row("Words", "words")}${row("Headings", "headings")}${row("Links", "links")}${
      s.facts ? `<tr><td>Facts you still fill in</td>${l ? "<td>-</td>" : ""}<td>${num(s.facts)}</td></tr>` : ""
    }</table></div>`;
    $("lv").innerHTML = `<div class="ch"><h3>${D.change ? "The page has changed" : "After you publish"}</h3></div><div class="hbox" style="padding-top:0"><p>${
      D.change
        ? `This page changed on ${when(D.change.at)}. Clicks before and after are measured.`
        : D.page
          ? "Put the text on your site yourself. The change is found at the next daily read, and the clicks before and after show here."
          : "When the page is live, add its address. Then clicks are measured from the first day."
    }</p>${
      D.change
        ? `<a class="pill" href="${result(D)}">See the result</a>`
        : D.page
          ? `<a class="pill" href="${esc(go("notes/"))}">Updates and effects</a>`
          : D.can
            ? '<button class="pill" type="button" id="isl">Add address</button>'
            : ""
    }</div>`;
    if ($("isl")) $("isl").onclick = isLive;
    panel();
  }
  function isLive() {
    const d = dialog(
      "islv",
      "sm",
      `<form class="fm1"><h3 style="margin:0;font-size:16px">Add address</h3><label>Address<input class="in" id="pa" required autocomplete="off" placeholder="https://${esc(site)}/new-page"></label><p class="muted" style="margin:0">New pages are found at the next daily read of your site.</p><div class="fin"><button class="pill" type="button" data-close>Cancel</button><button class="go">Add</button></div></form>`,
    );
    d.querySelector("form").onsubmit = async (e) => {
      e.preventDefault();
      if (!(await kept())) return;
      try {
        await call(`editor/drafts/${D.id}/`, {}, { method: "PATCH", body: { rev: D.rev, page: $("pa").value.trim() } });
        $("pa").value = "";
        d.close();
        open();
      } catch (x) {
        toast(x.status === 404 ? "This page is not read yet. Try again tomorrow" : x.message, 1);
      }
    };
  }
  const TABS = [
    ["queries", "Queries"],
    ["questions", "Questions"],
    ["links", "Links"],
    ["others", "Pages"],
    ["ai", "AI"],
  ];
  function panel() {
    seg($("tabs"), TABS, tab, (t) => {
      tab = t;
      panel();
    });
    const pn = $("pn");
    if (tab === "ai") return aiPanel();
    pn.innerHTML = { queries, questions, links, others }[tab]();
    wire(pn);
  }
  let every = false;
  const miss = (q) => D.state.missing[q],
    seen = (r) => many(r.impressions, "impression");
  function queries() {
    const left = X.queries.filter((r) => miss(r.query)),
      rows = every ? X.queries : left;
    if (!X.queries.length) return `<div class="top0"></div>${empty(D.page ? "Google has not shown this page for a query yet" : "Nobody searched for this on Google and saw your site yet")}`;
    return `<div class="top0"><div class="seg"><button type="button" data-ev="" aria-pressed="${!every}">Not in the text ${num(left.length)}</button><button type="button" data-ev="1" aria-pressed="${every}">All ${num(X.queries.length)}</button></div><span class="sp"></span>${
      left.length && D.can ? '<button class="lk" type="button" data-work>Ask AI</button>' : ""
    }</div>${
      rows.length
        ? `<ul>${rows
            .slice(0, 60)
            .map(
              (r) =>
                `<li><div><span class="g">${esc(r.query)}</span><span class="n">${seen(r)}</span></div><small>${miss(r.query) ? `Missing: <b>${miss(r.query).map(esc).join(", ")}</b>. ` : ""}Position ${r.position}, ${many(r.clicks, "click")}</small></li>`,
            )
            .join("")}</ul>`
        : empty("Every word of these queries is in the text")
    }`;
  }
  function questions() {
    const SAY = { heading: "Answered under a heading", text: "The words are in the text, no heading asks it", "": "Not in the text" };
    if (!X.questions.length) return `<div class="top0"></div>${empty("No questions in your Google data for this")}`;
    return `<div class="top0"><span class="muted">Asked in Google, from your own data</span></div><ul>${X.questions
      .map((r) => {
        const st = D.state.asked[r.query];
        return `<li><div><span class="g">${esc(r.query)}</span><span class="n">${seen(r)}</span></div><div><small class="g" style="font-weight:400">${SAY[st]}${r.here || !D.page ? "" : ". Another page shows for it"}</small>${
          D.can && st !== "heading" ? `<button class="lk" type="button" data-qu="${esc(r.query)}">Answer it</button>` : ""
        }</div></li>`;
      })
      .join("")}</ul>`;
  }
  const spot = (r) => `${esc(r.before)}<b>${esc(r.anchor)}</b>${esc(r.after)}`;
  function links() {
    const out = D.state.links_out;
    return `<div class="top0"><b style="font-weight:600">Link from this page</b></div>${
      out.length
        ? `<ul>${out
            .map((r, i) => `<li><div><span class="g">${place(r.page)}</span>${D.can ? `<button class="lk" type="button" data-link="${i}">Add link</button>` : ""}</div><small>${spot(r)}</small></li>`)
            .join("")}</ul>`
        : '<p class="muted">No words here that another page of yours is best for</p>'
    }<div class="top0"><b style="font-weight:600">Link to this page</b></div>${
      X.links_in.length
        ? `<ul>${X.links_in
            .map((r) => `<li><div><a class="g" href="${to("page", r.page)}">${place(r.page)}</a><span class="n">${many(r.clicks, "click")}</span></div><small>${spot(r)}</small></li>`)
            .join("")}</ul>`
        : '<p class="muted">No other page says these words without a link to this one</p>'
    }`;
  }
  function others() {
    if (!X.others.length) return `<div class="top0"></div>${empty(D.page ? "No other page of yours shows for the same queries" : "No page of yours shows for this yet")}`;
    return `<div class="top0"><span class="muted">${D.page ? "Pages of yours that show for the same queries" : "You already have pages that show for this. Improving one can be quicker than a new page"}</span></div><ul>${X.others
      .map(
        (r) =>
          `<li><div><a class="g" href="${to("page", r.page)}">${place(r.page)}</a><span class="n">${seen(r)}</span></div><small>${many(r.count, "query", "queries")}${
            D.page && r.ahead ? `, shown more often than this page for ${num(r.ahead)}` : ""
          }: ${r.queries.map(esc).join(", ")}</small></li>`,
      )
      .join("")}</ul>`;
  }
  function wire(pn) {
    pn.querySelectorAll("[data-ev]").forEach((b) => (b.onclick = () => ((every = !!b.dataset.ev), panel())));
    pn.querySelectorAll("[data-qu]").forEach((b) => (b.onclick = () => ((ai = { ...ai, task: "question", question: b.dataset.qu }), (tab = "ai"), panel())));
    pn.querySelectorAll("[data-link]").forEach((b) => (b.onclick = () => addLink(D.state.links_out[b.dataset.link])));
    const w = pn.querySelector("[data-work]");
    if (w)
      w.onclick = () => {
        const left = X.queries.filter((r) => miss(r.query)).slice(0, 5);
        ai = { ...ai, task: "rewrite", note: `Work in these queries where they fit: ${left.map((r) => r.query).join(", ")}`.slice(0, 500) };
        tab = "ai";
        panel();
      };
  }
  function addLink(r) {
    const walk = document.createTreeWalker(text(), NodeFilter.SHOW_TEXT);
    for (let n; (n = walk.nextNode()); ) {
      const at = n.data.indexOf(r.anchor);
      if (at < 0 || n.parentElement.closest("a, h1, h2, h3, h4, h5, h6")) continue;
      const g = document.createRange(),
        a = document.createElement("a");
      g.setStart(n, at);
      g.setEnd(n, at + r.anchor.length);
      a.href = r.page;
      g.surroundContents(a);
      a.scrollIntoView({ block: "center", behavior: "smooth" });
      changed();
      return save();
    }
    toast("These words are no longer in the text", 1);
  }

  // what the AI may change
  const tops = () => [...text().children];
  const level = (x) => (/^H[1-6]$/.test(x.tagName) ? +x.tagName[1] : 0);
  function choose() {
    if (!D || !D.can || !text()) return;
    const s = getSelection();
    if (!s.rangeCount || !text().contains(s.anchorNode)) return;
    const g = s.getRangeAt(0),
      kids = tops(),
      hit = kids.filter((x) => g.intersectsNode(x));
    if (!hit.length) return;
    if (!s.isCollapsed && s.toString().trim()) part = hit;
    else {
      let a = kids.indexOf(hit[0]);
      while (a > 0 && !level(kids[a])) a--;
      const l = level(kids[a]) || 7;
      let b = a + 1;
      while (b < kids.length && !(level(kids[b]) && level(kids[b]) <= l)) b++;
      part = kids.slice(a, b);
      // whole page is too much
      if (l === 1) part = kids.slice(a, kids.findIndex((x, i) => i > a && level(x)) > 0 ? kids.findIndex((x, i) => i > a && level(x)) : b);
    }
    if (tab === "ai" && ai.task === "rewrite" && $("pk")) picked();
  }
  function lit() {
    if (!D || !D.can || document.activeElement !== text()) return;
    const at = document.queryCommandValue("formatBlock").toLowerCase();
    $("tb")
      .querySelectorAll("button")
      .forEach((b) => {
        const [c, v] = b.dataset.c.split(":");
        if (!["link", "undo", "redo"].includes(c)) b.setAttribute("aria-pressed", v ? at === v : !(c === "bold" && /^h/.test(at)) && document.queryCommandState(c));
      });
  }
  document.addEventListener("selectionchange", () => {
    lit();
    clearTimeout(choose.t);
    choose.t = setTimeout(choose, 120);
  });
  const partWords = () => (part || []).map((x) => x.innerText).join(" ").split(/\s+/).filter((w) => /[\p{L}\p{N}]/u.test(w)).length;
  function picked() {
    part = part && part.every((x) => x.isConnected) ? part : null;
    const h = part && part.find(level);
    $("pk").innerHTML = part ? `<b>${esc((h || part[0]).innerText.slice(0, 80))}</b><br>${many(partWords(), "word")}. Click into another section, or select text, to change this.` : "Click into the section you want to change.";
    if (window.CSS && CSS.highlights && window.Highlight) {
      CSS.highlights.delete("part");
      if (part) {
        const g = document.createRange();
        g.setStartBefore(part[0]);
        g.setEndAfter(part[part.length - 1]);
        CSS.highlights.set("part", new Highlight(g));
      }
    }
  }
  const JOBS = [
    ["rewrite", "edit", "Rewrite a part"],
    ["titles", "tag", "Titles"],
    ["question", "help", "Answer a question"],
    ["outline", "sort", "Outline"],
  ];
  const label = (id) => ((key.providers || []).find((p) => p.id === id) || {}).label || id;
  function mode() {
    const f = key.free;
    if (key.key) return "own";
    if (!f) return "none";
    return f.left === 0 ? "used" : f.agreed ? "free" : "consent";
  }
  async function aiPanel() {
    const pn = $("pn");
    if (!key) {
      pn.innerHTML = skel(4);
      try {
        key = await api("ai-key/");
      } catch (e) {
        pn.innerHTML = empty(esc(e.message), '<button class="pill" type="button" id="rt">Try again</button>');
        $("rt").onclick = aiPanel;
        return;
      }
      if (tab !== "ai" || !$("pn")) return;
    }
    if (!D.can) return void (pn.innerHTML = `<div class="top0"></div>${empty("You can look at this site, but not change it")}`);
    const now = mode(),
      keyLink = (t, cls) => `<a class="${cls}" href="${all("account/ai/")}">${t}</a>`,
      n = key.free && key.free.left;
    const act = {
      own: `<button class="pill" type="button" id="run">Suggest</button><span class="muted t">${esc(label((key.key || {}).provider))}</span>`,
      free: `<button class="pill" type="button" id="run">Suggest</button>${n == null ? "" : `<span class="muted">${many(n, "free question")} left</span>`}`,
      consent: `<span class="muted">Your text and this site's data are sent to ${esc(label((key.free || {}).provider))} to write the suggestion.${K.policy()}</span><button class="pill" type="button" id="yes">Agree</button>`,
      used: `<span class="muted">You have used your free questions</span>${keyLink("Add your own key", "pill")}`,
      none: `<span class="muted">Add your own AI key to get suggestions</span>${keyLink("Add your own key", "pill")}`,
    }[now];
    pn.innerHTML = `<div class="ais"><div class="of">${JOBS.map(([k, i, l]) => `<button type="button" data-j="${k}" aria-pressed="${ai.task === k}">${ico(i)}${l}</button>`).join("")}</div>${
      ai.task === "rewrite" ? '<div class="pk" id="pk"></div>' : ""
    }${ai.task === "question" ? `<input class="in" id="aq" maxlength="300" placeholder="The question" aria-label="The question" value="${esc(ai.question)}">` : ""}<textarea class="in" id="an" rows="2" maxlength="500" placeholder="Your wish, if you have one" aria-label="Your wish">${esc(
      ai.note,
    )}</textarea><div class="ln" id="ln1">${act}</div><p class="muted" style="margin:0">It may use only what is in your text and your data. Where a fact is missing it writes [ADD: ...] for you to fill in.</p><div id="sg"></div></div>`;
    pn.querySelectorAll("[data-j]").forEach((b) => (b.onclick = () => ((ai.task = b.dataset.j), aiPanel())));
    $("an").oninput = () => (ai.note = $("an").value);
    if ($("aq")) $("aq").oninput = () => (ai.question = $("aq").value);
    if ($("pk")) picked();
    else if (window.CSS && CSS.highlights) CSS.highlights.delete("part");
    if ($("run")) $("run").onclick = () => (stop ? stop.abort() : suggest());
    if ($("yes"))
      $("yes").onclick = async () => {
        $("yes").disabled = true;
        try {
          key = await api("ai-key/agree/", { method: "POST" });
          aiPanel();
        } catch (e) {
          bad(e);
          $("yes").disabled = false;
        }
      };
    if (stop) working(stop.say);
    show();
  }
  function working(t) {
    if (stop) stop.say = t;
    if (!$("sg")) return;
    $("run").textContent = stop ? "Stop" : "Suggest";
    if (stop) $("sg").innerHTML = `<div class="wait" role="status">${ico("refresh")}${esc(t)}</div>`;
  }
  async function read(body, each) {
    const reader = body.getReader(),
      dec = new TextDecoder();
    let rest = "";
    for (;;) {
      const { done, value } = await reader.read();
      rest += done ? `${dec.decode()}\n` : dec.decode(value, { stream: true });
      const rows = rest.split("\n");
      rest = rows.pop();
      rows.forEach((l) => l.trim() && each(JSON.parse(l)));
      if (done) return;
    }
  }
  async function suggest() {
    if (ai.task === "rewrite" && !(part && part.every((x) => x.isConnected))) return toast("Click into the section first");
    if (ai.task === "question" && !ai.question.trim()) return $("aq").focus();
    const mine = (stop = new AbortController()),
      d = D,
      asked = { task: ai.task, note: ai.note, question: ai.question, title: $("ti").value, description: $("de").value, html: text().innerHTML, page: D.page || null, query: D.query },
      nodes = ai.task === "rewrite" ? part : null,
      was = nodes && nodes.map((x) => x.outerHTML).join("");
    if (nodes) asked.part = was;
    S1 = null;
    working("Reading your text");
    try {
      const r = await fetch(`${boot.base}api/s/${site}/editor/suggest/`, {
        method: "POST",
        signal: mine.signal,
        headers: { "Content-Type": "application/json", Accept: "application/x-ndjson", "X-CSRFToken": boot.csrf },
        body: JSON.stringify(asked),
      });
      if (!r.ok) {
        const { error = {} } = await r.json().catch(() => ({}));
        if (r.status === 401) return K.leave();
        throw Object.assign(new Error(error.message || "Could not get a suggestion"), { code: error.code });
      }
      let end = null;
      await read(r.body, (x) => {
        if (x.type === "status") working(x.text);
        if (x.type === "result") S1 = { ...x, nodes, was };
        if (x.type === "error") end = Object.assign(new Error(x.message), { code: x.code });
      });
      if (end) throw end;
      if (!S1) throw new Error("The suggestion ended early");
    } catch (e) {
      S1 = null;
      if (!mine.signal.aborted && D === d) S1 = { error: e instanceof TypeError ? "Could not reach Rank by Data" : e.message, code: e.code };
    }
    if (stop === mine) stop = null;
    if (D !== d) return (S1 = null);
    // free questions left changed
    key = null;
    if (tab !== "ai") return S1 && toast("Your suggestion is ready");
    await aiPanel();
    if ($("sg")) $("sg").scrollIntoView({ block: "nearest", behavior: "smooth" });
  }
  function show() {
    if (!$("sg") || stop) return;
    if (!S1) return void ($("sg").innerHTML = "");
    if (S1.error)
      return void ($("sg").innerHTML = `<div class="warn" style="margin:0">${esc(S1.error)}${/key/.test(S1.code || "") ? ` <a class="lk" href="${all("account/ai/")}">Check your key</a>` : ""}</div>`);
    const notes = `${S1.add.length ? `<p class="nb1"><b>You fill in:</b> ${S1.add.map((x) => esc(x.replace(/^\[ADD:\s*|\]$/g, ""))).join(", ")}</p>` : ""}${S1.check.length ? `<p class="nb1"><b>Not in your text, check it:</b> ${S1.check.map(esc).join(", ")}</p>` : ""}`;
    const box = (h, body, foot) => ($("sg").innerHTML = `<div class="sg"><div class="hd1"><span>${h}</span></div><div class="bd1">${body}</div>${notes}<div class="ft1">${foot}</div></div>`);
    if (S1.done) {
      box(S1.done, "", '<button class="pill" type="button" id="un">Undo</button>');
      return undo();
    }
    if (S1.task === "titles") {
      const row = (x, k) => `<div class="tt"><span>${esc(x.text)}</span><small>${many(x.letters, "letter")}${x.long ? ", Google cuts it" : ""}</small><button class="pill" type="button" data-use="${k}" data-t="${esc(x.text)}">Use</button></div>`;
      box("Titles and descriptions", S1.titles.map((x) => row(x, "ti")).join("") + S1.descriptions.map((x) => row(x, "de")).join(""), '<button class="pill" type="button" id="no">Refuse all</button>');
      $("sg")
        .querySelectorAll("[data-use]")
        .forEach(
          (b) =>
            (b.onclick = () => {
              const f = $(b.dataset.use),
                old = f.value;
              f.value = b.dataset.t;
              changed();
              $("sg")
                .querySelectorAll(`[data-use="${b.dataset.use}"]`)
                .forEach((x) => (x.textContent = "Use"));
              b.textContent = "In the draft";
              b.title = `Before: ${old}`;
            }),
        );
    } else if (S1.task === "rewrite") {
      const body = S1.rows
        .map((r) => {
          const cls = (x) => (/^h/.test(x.tag) ? "h3" : "p"),
            put1 = (x) => `<${cls(x)}>${x.tag === "li" ? "- " : ""}${parts(x.parts)}</${cls(x)}>`;
          return r.same ? put1(r.a) : `${r.a ? put1(r.a) : ""}${r.b ? put1(r.b) : ""}`;
        })
        .join("");
      box(`Now ${many(S1.before, "word")}, then ${many(S1.words, "word")}`, body, '<button class="go" type="button" id="ok">Accept</button><button class="pill" type="button" id="no">Refuse</button>');
    } else {
      // cleaned by the server
      box(S1.task === "outline" ? "Outline" : "Answer", S1.html, `<button class="go" type="button" id="ok">${text().innerText.trim() ? "Add to the text" : "Use it"}</button><button class="pill" type="button" id="no">Refuse</button>`);
    }
    if ($("no")) $("no").onclick = () => ((S1 = null), show());
    if ($("ok")) $("ok").onclick = accept;
  }
  function accept() {
    const t = document.createElement("template");
    t.innerHTML = S1.html;
    const fresh = [...t.content.children];
    let old = [];
    if (S1.task === "rewrite") {
      old = S1.nodes;
      if (!old.every((x) => x.isConnected) || old.map((x) => x.outerHTML).join("") !== S1.was) return toast("This part changed since. Ask again", 1);
      old[0].before(...fresh);
      old.forEach((x) => x.remove());
    } else {
      const at = part && part.length && part[part.length - 1].isConnected && S1.task === "question" ? part[part.length - 1] : null;
      at ? at.after(...fresh) : text().append(...fresh);
    }
    S1 = { ...S1, done: S1.task === "rewrite" ? "The new part is in the draft" : "Added to the draft", check: [], fresh, old };
    part = fresh;
    fresh[0].scrollIntoView({ block: "center", behavior: "smooth" });
    changed();
    show();
    if ($("pk")) picked();
  }
  function undo() {
    $("un").onclick = () => {
      const { fresh, old } = S1;
      if (!fresh.every((x) => x.isConnected)) return toast("The text changed since. Use Undo above the text", 1);
      if (old.length) fresh[0].before(...old);
      fresh.forEach((x) => x.remove());
      part = old.length ? old : null;
      S1 = null;
      changed();
      show();
      if ($("pk")) picked();
    };
  }

  window.addEventListener("beforeunload", (e) => {
    if (dirty) e.preventDefault();
  });
  document.addEventListener("keydown", (e) => {
    if ((e.metaKey || e.ctrlKey) && e.key === "s" && D) {
      e.preventDefault();
      save();
    }
  });
  K.on((ch) => {
    if (!D && ("q" in ch || "p" in ch)) home();
  });
  qs.get("draft") || qs.get("page") || qs.get("query") ? open() : home();
})();
