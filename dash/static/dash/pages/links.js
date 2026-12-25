(() => {
  "use strict";
  const { $, esc, num, day, path, mid, ico, site, qs, set, sapi, go, seg, tools, save, drawer, toast, skel, empty } = K;
  const call = (p, extra, o) => sapi(p, extra || {}, { state: false, ...o });
  const bad = (e) => toast(e.message.replace(/\.$/, ""), 1);
  const safe = (u) => (/^https?:/.test(u || "") ? u : "");
  const many = (n, one, more) => `${num(n)} ${n === 1 ? one : more || `${one}s`}`;
  const LISTS = {
    broken: ["Broken", "Broken links", "Checked again every day. Links that work are checked every 3 days."],
    redirect: ["Redirects", "Redirects", "These links work, but go through another address. Link to the last one instead."],
    unsure: ["Could not check", "Could not check", "These websites refused the visit or gave no clear answer. Open them yourself to see if they work."],
    lonely: ["No links to them", "Pages nobody links to", "No other page of your site links to them."],
    ignored: ["Ignored", "Ignored", "Not counted anywhere."],
  };
  const WHAT = {
    removed: ["close", "Page removed"],
    moved: ["arrowUpRight", "Page moved"],
    error: ["alert", "Server error"],
    status: ["refresh", "Status changed"],
    edited: ["edit", "Page edited"],
    new: ["plus", "New page"],
  };
  const TODO = {
    broken: ["Link to another page, or redirect this address to one that works.", "Link to a page that works, or take the link out."],
    redirect: ["Link straight to the last address.", "Link straight to the last address."],
    unsure: ["Open it. If it works for you, ignore it here.", "Open it. If it works for you, ignore it here."],
  };
  let S = null,
    turn = 0,
    polls = 0,
    timer;

  // stamps shown in local time
  const when = (s) => {
    if (!s) return "-";
    const d = new Date(s);
    return day(d.toLocaleDateString("sv-SE"), d.getFullYear() !== new Date().getFullYear());
  };
  const clock = (s) => (s ? `${when(s)}, ${new Date(s).toTimeString().slice(0, 5)}` : "");
  const host = (u) => {
    try {
      return new URL(u).host;
    } catch (e) {
      return "";
    }
  };
  // phones cut the website off
  const small = (r, end) => (r.internal ? "" : `<span class="ph">${esc(host(r.url).replace(/^www\./, ""))}${end}</span>`);
  const change = () => qs.get("change") || "",
    list = () => {
      const k = qs.get("list");
      if (change()) return k === "redirect" || (!k && S.change && !S.change.links.broken && S.change.links.redirect) ? "redirect" : "broken";
      return LISTS[k] ? k : "broken";
    };
  const asked = (more) => {
    const o = { list: list(), ...more };
    ["where", "q", "p", "change"].forEach((k) => qs.get(k) && (o[k] = qs.get(k)));
    if (o.start) delete o.p;
    return o;
  };
  const home = (u) => (path(u) === "/" ? "Home page" : path(u)),
    shown = (r) => (r.internal ? home(r.url) : r.url);
  const by = (b) => {
    const [i, l] = WHAT[b.what] || WHAT.status;
    return `<a class="by" href="${go(`competitors/?change=${b.id}`)}" title="${esc(path(b.url))}">${ico(i)}<span class="t">${l}</span></a>`;
  };

  // top numbers
  function numbers() {
    const c = S.counts,
      inside = (k) => (c[k] ? `${num(S.inside[k])} inside your site` : ""),
      sub = {
        broken: inside("broken"),
        redirect: inside("redirect"),
        unsure: S.inside.unsure ? inside("unsure") : "",
        lonely: S.lonely == null ? "after all pages are read" : S.pages.total ? `of ${many(S.pages.total, "page")}` : "",
      };
    $("kp").hidden = !!change();
    $("kp").innerHTML = ["broken", "redirect", "unsure", "lonely"]
      .map(
        (k) =>
          `<button class="k" type="button" data-l="${k}" aria-pressed="${k === list()}"><div class="l">${K.named(LISTS[k][k === "lonely" ? 1 : 0])}</div><div class="v"><strong>${
            k === "lonely" ? num(S.lonely) : num(c[k])
          }</strong><span class="muted">${sub[k]}</span></div></button>`,
      )
      .join("");
    $("kp")
      .querySelectorAll("button")
      .forEach((b) => (b.onclick = () => set({ list: b.dataset.l === "broken" ? null : b.dataset.l, where: null, q: null, p: null })));
  }

  // the one update asked for
  function band() {
    const c = S.change,
      [i, l] = WHAT[c.what] || WHAT.status,
      n = c.links,
      page = c.group > 1 ? `Same edit on ${num(c.group)} pages` : "";
    const said = [];
    const added = c.what === "edited" || c.what === "new";
    if (n.broken) said.push(added ? `It added ${many(n.broken, "dead link")}` : `${many(c.pages.broken, "page")} still ${c.pages.broken === 1 ? "links" : "link"} to it`);
    if (n.redirect) said.push(`${many(n.redirect, "link")} now ${n.redirect === 1 ? "redirects" : "redirect"}`);
    return `<section class="card full one"><div class="x"><div><span class="lb">${ico(i)}${l}</span><b title="${esc(c.url)}">${mid(home(c.url))}</b></div><p>${[
      page,
      said.join(", ") || "No broken links from this update",
      when(c.at),
    ]
      .filter(Boolean)
      .map(esc)
      .join(" · ")}</p></div><div class="y"><a class="pill" href="${go(`competitors/?change=${c.id}`)}">See the update</a><button class="pill" type="button" id="all">All broken links</button></div></section>`;
  }

  // [heading, width, cell, class]
  const PAGES = ["Linked from", "92px", (r) => `<b>${many(r.pages, "page")}</b>`, "r"];
  const cause = (r) => (r.by ? by(r.by) : r.mixed ? '<span class="muted">Differs by page</span>' : "");
  const COLS = {
    broken: [
      ["Broken by", "150px", cause, "hs"],
      ["Since", "76px", (r) => when(r.since), "r muted md"],
      PAGES,
    ],
    redirect: [
      ["Caused by", "150px", cause, "hs"],
      ["Steps", "76px", (r) => (r.hops > 1 ? `<span class="lb p">${num(r.hops)} steps</span>` : "1 step"), "r muted md"],
      PAGES,
    ],
    unsure: [["Last tried", "86px", (r) => when(r.checked), "r muted hs"], PAGES],
    ignored: [PAGES],
    lonely: [
      ["In your sitemap", "110px", (r) => (r.listed == null ? "-" : r.listed ? "Yes" : "No"), "r muted hs"],
      ["First seen", "86px", (r) => when(r.since), "r muted"],
    ],
  };
  const under = (r, k) => {
    if (k === "lonely") return esc(r.title || "");
    if (r.state === "redirect") {
      const near = host(r.to) === host(r.url) && path(r.to) !== path(r.url);
      return `${small(r, ", ")}now ${esc(near ? home(r.to) : r.to)}`;
    }
    return small(r, " · ") + esc(r.why);
  };
  function table(rows, k) {
    // no empty column
    const cols = COLS[k].filter((c) => !/by$/.test(c[0]) || (!change() && rows.some((r) => r.by || r.mixed))),
      width = (off) => cols.filter((c) => !off.test(c[3])).map((c) => c[1]).join(" ");
    const cell = (c, html) => `<span class="${c[3]}">${html}</span>`;
    return `<div class="ls1" style="--c:${width(/x/)};--c1:${width(/md/)};--c0:${width(/md|hs/)}"><div class="lr h"><span>${
      k === "lonely" ? "Page" : "Address"
    }</span>${cols.map((c) => cell(c, c[0])).join("")}</div>${rows
      .map(
        (r, i) =>
          `<div class="lr"><span class="w">${ico(k === "lonely" || r.internal ? "page" : "external")}${
            k === "lonely"
              ? `<a class="u" href="${esc(safe(r.url))}" target="_blank" rel="noopener" title="${esc(r.url)}">${mid(home(r.url))}</a>`
              : `<button class="u" type="button" data-i="${i}" title="${esc(r.url)}">${mid(shown(r)).replace("https://", "")}</button>`
          }<small class="t">${under(r, k)}</small></span>${cols.map((c) => cell(c, c[2](r))).join("")}</div>`,
      )
      .join("")}</div>`;
  }

  function none(k) {
    if (qs.get("q") || qs.get("where")) return empty("<b>No matches</b>Try other words.", '<button class="lk" id="clr" type="button" style="margin:0">Clear filters</button>');
    if (change()) return empty(k === "redirect" ? "<b>No redirects from this update</b>" : "<b>No broken links from this update</b>");
    return empty(
      {
        broken: S.running
          ? `<b>None found so far</b>${many(S.addresses - S.waiting, "address", "addresses")} checked.`
          : `<b>No broken links</b>${many(S.addresses - S.waiting, "address", "addresses")} checked.`,
        redirect: "<b>No link redirects</b>",
        unsure: "<b>Every website answered</b>",
        lonely:
          S.lonely == null
            ? `<b>No data yet</b>Links read on ${num(S.pages.read)} of ${num(S.pages.total)} pages so far. This list shows when all are read.`
            : "<b>Every page has a link to it</b>",
        ignored: "<b>Nothing is ignored</b>",
      }[k],
    );
  }

  function frame() {
    $("wrap").innerHTML = `${S.change ? band() : ""}<section class="card full" id="ls"><div class="ch lh"><h3 id="lt"></h3><span class="muted" id="ln"></span><span class="sp"></span><button class="pill" type="button" id="ig" hidden></button><div id="wh" role="group" aria-label="Where the address is"></div><input class="in" id="q" type="search" placeholder="Search addresses" aria-label="Search addresses" maxlength="200" autocomplete="off"></div><p class="hint" id="hi" hidden></p><div class="bd" id="bd">${skel(6)}</div><div class="cf" id="cf"><span class="ct"></span></div></section>`;
    if ($("all")) $("all").onclick = () => (location.href = go("links/"));
    const q = $("q");
    q.value = qs.get("q") || "";
    q.oninput = () => {
      clearTimeout(q.t);
      q.t = setTimeout(() => set({ q: q.value.trim() || null, p: null }), 350);
    };
  }
  function head() {
    const k = list(),
      c = S.change;
    const some = k === "lonely" ? S.lonely : S.counts[k];
    $("lt").textContent = LISTS[k][1];
    $("hi").textContent = LISTS[k][2];
    $("hi").hidden = !!c || !some;
    if (S.sections && k === "lonely" && S.lonely) $("hi").textContent += " Only the sections you watch are read.";
    $("q").hidden = (c ? c.addresses[k] < 10 : !some) && !qs.get("q");
    $("wh").hidden = c ? !(c.links.broken && c.links.redirect) : k === "lonely" || (!some && !qs.get("where"));
    if (c)
      seg(
        $("wh"),
        [
          ["broken", `Broken ${num(c.addresses.broken)}`],
          ["redirect", `Redirects ${num(c.addresses.redirect)}`],
        ],
        k,
        (x) => set({ list: x, p: null }),
      );
    else
      seg(
        $("wh"),
        [
          ["", "All"],
          ["in", "Your site"],
          ["out", "Other sites"],
        ],
        qs.get("where") || "",
        (x) => set({ where: x || null, p: null }),
      );
    const ig = $("ig");
    ig.hidden = !!c || !(S.counts.ignored || k === "ignored");
    ig.textContent = `Ignored ${num(S.counts.ignored)}`;
    ig.setAttribute("aria-pressed", k === "ignored");
    ig.onclick = () => set({ list: k === "ignored" ? null : "ignored", where: null, q: null, p: null });
  }
  async function csv() {
    const k = list();
    let all = [],
      start = 0;
    try {
      while (start != null) {
        const r = await call("links/export/", asked({ start }));
        all = all.concat(r.rows);
        if (r.next != null && !start) toast("Making the file");
        start = r.next;
      }
    } catch (e) {
      return bad(e);
    }
    save(
      `${site}-${LISTS[k][1].toLowerCase().replace(/ /g, "-")}.csv`,
      k === "lonely"
        ? [["page", "in your sitemap", "first seen"]].concat(
            all.map((x) => [x.url, x.listed == null ? "" : x.listed ? "yes" : "no", x.since.slice(0, 10)]),
          )
        : [["address", "where", "result", "goes to", "steps", "since", "update", "page with the link", "link text", "place"]].concat(
            all.map((x) => [
              x.url,
              x.internal ? "your site" : "other site",
              x.why || LISTS[x.state][1],
              x.to,
              x.hops || "",
              (x.since || "").slice(0, 10),
              x.by ? `${(WHAT[x.by.what] || WHAT.status)[1]}: ${x.by.url}` : "",
              x.page,
              x.text,
              x.place === "main" ? "content" : "menu or footer",
            ]),
          ),
    );
  }
  async function rows() {
    const me = ++turn,
      k = list(),
      bd = $("bd");
    head();
    numbers();
    bd.classList.add("old");
    let r;
    try {
      r = k === "lonely" && S.lonely == null ? { rows: [], total: 0, pages: 1 } : await call("links/rows/", asked());
    } catch (e) {
      if (me !== turn) return;
      bd.classList.remove("old");
      bd.innerHTML = empty(esc(e.message), '<button class="pill" type="button" id="rt">Try again</button>');
      $("rt").onclick = rows;
      return;
    }
    if (me !== turn) return;
    bd.classList.remove("old");
    $("ln").textContent = r.total ? num(r.total) : "";
    bd.innerHTML = r.rows.length ? table(r.rows, k) : none(k);
    if ($("clr"))
      $("clr").onclick = () => {
        $("q").value = "";
        set({ q: null, where: null, p: null });
      };
    bd.querySelectorAll("[data-i]").forEach((b) => (b.onclick = () => panel(r.rows[b.dataset.i])));
    const cf = $("cf");
    cf.hidden = !r.rows.length;
    cf.innerHTML =
      r.pages > 1
        ? `<span>Page ${num(r.page)} of ${num(r.pages)}</span><button class="pill" type="button"${r.page < 2 ? " disabled" : ""}>Back</button><button class="pill" type="button"${
            r.page >= r.pages ? " disabled" : ""
          }>Next</button>`
        : `<span class="ct">${many(r.total, k === "lonely" ? "page" : "address", k === "lonely" ? "pages" : "addresses")}</span>`;
    cf.querySelectorAll(".pill").forEach(
      (b, i) => (b.onclick = () => set({ p: r.page + (i ? 1 : -1) }).then(() => $("ls").scrollIntoView({ block: "start" }))),
    );
    if (r.rows.length) tools($("ls"), LISTS[k][1], csv);
  }

  // one address, every page with it
  async function panel(row) {
    const d = drawer(LISTS[row.ignored ? "ignored" : row.state][1].replace(/s$/, ""), skel(7)),
      body = d.querySelector(".db"),
      tag = (d._u = row.id + Date.now());
    let r;
    try {
      r = await call(`links/${row.id}/`);
    } catch (e) {
      body.innerHTML = empty(esc(e.message));
      return;
    }
    if (d._u !== tag) return;
    const link = (u, text, icon) =>
        safe(u) ? `<a href="${esc(u)}" target="_blank" rel="noopener noreferrer nofollow">${text}${icon ? ico("external") : ""}</a>` : text,
      facts = [];
    if (r.to) facts.push(["Goes to", link(r.to, esc(r.to)) + (r.hops > 1 ? `<span class="muted">after ${num(r.hops)} steps</span>` : "")]);
    if (r.by) facts.push([r.state === "broken" ? "Broken by" : "Caused by", `${by(r.by)}<span class="muted">${r.by.url === r.url ? "" : `${esc(home(r.by.url))}, `}${when(r.by.at)}</span>`]);
    if (r.state !== "unsure") facts.push(["Since", when(r.since)]);
    facts.push(["Checked", clock(r.checked)]);
    const text = (x) => x.texts.map((t) => `"${esc(t)}"`).join(", ") || "No text, maybe an image",
      since = (x) => (x.by ? x.by.what : "") + when(x.since),
      differ = r.state !== "unsure" && r.on.some((x) => since(x) !== since(r.on[0])),
      why = (x) => (differ ? `<small class="y">${x.by ? by(x.by) : `${r.state === "broken" ? "Broken" : "Redirects"} since`} ${when(x.since)}</small>` : ""),
      menus = r.menu > 3 && !differ ? r.on.filter((x) => x.place === "nav") : [],
      item = (x) =>
        `<li>${link(x.url, mid(home(x.url)))}<small class="t">${text(x)}</small>${why(x)}<span class="lb o">${x.place === "main" ? "Content" : "Menu or footer"}</span></li>`,
      paint = (all) => {
        const on = all ? r.on : r.on.filter((x) => !menus.includes(x));
        $("on").innerHTML = `${
          menus.length
            ? `<p class="menu">In the menu or footer of ${many(r.menu, "page")}, as ${text(menus[0])}. Change it there once.${
                all ? "" : ' <button class="lk" type="button" id="mn" style="margin:0">Show pages</button>'
              }</p>`
            : ""
        }<ul>${on.map(item).join("")}</ul>${r.pages > r.on.length && (all || !menus.length) ? `<p class="muted" style="margin:10px 0 0">First ${num(r.on.length)} pages shown. The download has all.</p>` : ""}`;
        if ($("mn")) $("mn").onclick = () => paint(1);
      };
    body.innerHTML = `<div class="kt"><div class="a">${link(r.url, esc(shown(r)), 1)}</div><div class="g">${
      r.why ? `<span class="lb">${esc(r.why)}</span>` : ""
    }<span class="lb o">${r.internal ? "Your site" : "Other site"}</span></div><dl>${facts
      .map(([a, b]) => `<dt>${a}</dt><dd>${b}</dd>`)
      .join("")}</dl><div class="todo">${TODO[r.state][r.internal ? 0 : 1]}</div></div><div class="kf"><h4>Linked from ${many(
      r.pages,
      "page",
    )}</h4><div id="on"></div></div>`;
    paint();
    d.querySelector(".dw").insertAdjacentHTML(
      "beforeend",
      `<div class="ft"><button class="pill" type="button" id="ign">${r.ignored ? "Stop ignoring" : "Ignore"}</button>${["viewer", ""].includes(K.boot.role) || r.ignored ? "" : `<button class="pill" type="button" id="mt0">${ico("users")}New task</button>`}<span class="muted">${
        r.ignored ? "It is counted again" : "A changed link leaves the list when the page is next read"
      }</span></div>`,
    );
    if ($("mt0"))
      $("mt0").onclick = () => {
        d.close();
        K.task.box({ site, title: `Fix the link to ${shown(r)}`.slice(0, 200), about: r.on.length ? `On ${home(r.on[0].url)}${r.pages > 1 ? ` and ${many(r.pages - 1, "more page")}` : ""}` : "", from: { link: r.id } });
      };
    $("ign").onclick = () => {
      $("ign").disabled = true;
      call(`links/${r.id}/`, {}, { method: "PATCH", body: { ignored: !r.ignored } }).then(
        () => {
          toast(r.ignored ? "Counted again" : "Ignored");
          d.close();
          load();
        },
        (e) => {
          $("ign").disabled = false;
          bad(e);
        },
      );
    };
  }

  // while a check runs
  function status(r) {
    const cta = $("cta");
    cta.disabled = r.running;
    cta.lastChild.textContent = r.running ? "Checking" : "Check now";
    const c = r.checking,
      p = r.reading;
    let t = "";
    if (p) t = p.found ? `Reading your pages, ${num(p.checked)} of ${num(p.found)}` : "Starting to read your pages";
    else if (c) t = c.total ? `Checking links, ${num(c.done)} of ${num(c.total)}` : "Starting the check";
    $("sub").innerHTML = t
      ? `<span class="wait">${ico("refresh")}${t}</span>`
      : S.links_checked
        ? `Pages read ${when(S.pages_read)}, last link check ${clock(S.links_checked)}`
        : S.state === "empty"
          ? `Pages read ${when(S.pages_read)}`
          : "Links on your pages";
    const m = $("mt");
    if (m) m.style.width = `${p && p.found ? (100 * p.checked) / p.found : 0}%`;
    if ($("ms") && t) $("ms").textContent = t;
  }
  // new finds show while it runs
  async function fresh() {
    const old = JSON.stringify(S.counts),
      r = await call("links/", change() ? { change: change() } : {});
    if (r.state !== "ready") return;
    S = r;
    if (JSON.stringify(S.counts) !== old && !document.querySelector("dialog[open]")) await rows();
  }
  function poll(on) {
    clearTimeout(timer);
    if (!on) return;
    timer = setTimeout(async () => {
      try {
        const r = await call("links/check/");
        if (!r.running) return load();
        status(r);
        if (S.state === "ready" && !(++polls % 3)) await fresh();
      } catch (e) {}
      poll(1);
    }, 4000);
  }
  async function check() {
    $("cta").disabled = true;
    try {
      const r = await call("links/check/", {}, { body: {} });
      status(r);
      $("wn").hidden = true;
      toast("Check started");
      poll(1);
    } catch (e) {
      bad(e);
      load();
    }
  }
  $("cta").onclick = check;

  function start(title, text, act) {
    $("kp").hidden = true;
    $("wn").hidden = true;
    $("wrap").innerHTML = `<section class="card full start"><div><h2>${title}</h2><p id="ms">${text}</p>${act}</div><div><ul>${[
      ["close", "Links to pages that are gone"],
      ["external", "Dead links to other websites"],
      ["arrowUpRight", "Links that redirect"],
      ["page", "Pages nobody links to"],
    ]
      .map(([i, t]) => `<li>${ico(i)}${t}</li>`)
      .join("")}</ul></div></section>`;
  }
  function off() {
    const can = ["member", "admin", "owner"].includes(K.boot.role);
    start(
      "Find broken links on your site",
      `The pages of ${esc(site)} are read once a day. Links that work are checked every 3 days, broken ones every day.`,
      can ? '<button class="go" type="button" id="turn">Watch my site</button>' : '<p>Someone who can change this site turns this on.</p>',
    );
    $("cta").hidden = true;
    if (!can) return;
    $("turn").onclick = async () => {
      $("turn").disabled = true;
      try {
        await call("competitors/", {}, { body: { own: true, check: true } });
        toast("Your site is now watched");
      } catch (e) {
        bad(e);
      }
      load();
    };
  }
  function waiting() {
    start(
      S.running ? "The first check is running" : "Waiting for the first check",
      "The links show after the next check of your pages.",
      S.running ? '<div class="meter"><i id="mt" style="width:0"></i></div>' : "",
    );
    $("cta").hidden = false;
    status(S);
  }

  // menus built by a script
  function nothing() {
    start(
      "No links were found in your pages",
      `${many(S.pages.read, "page was", "pages were")} read. A menu that a script builds in the browser cannot be seen here.`,
      "",
    );
    $("cta").hidden = true;
    status(S);
  }
  function warn() {
    const t = [];
    if (!S.running) {
      if (S.offline) t.push(`The check of ${clock(S.offline)} could not reach the internet or your site. No link was checked.`);
      if (S.waiting) t.push(`${many(S.waiting, "address is", "addresses are")} still waiting for a first check.`);
      if (S.late) t.push(`${many(S.late, "working link was", "working links were")} last checked more than 4 days ago. The next check starts with the oldest.`);
    }
    $("wn").hidden = !t.length;
    $("wn").textContent = t.join(" ");
  }

  async function load() {
    const me = ++turn;
    let r;
    try {
      r = await call("links/", change() ? { change: change() } : {});
    } catch (e) {
      if (me !== turn) return;
      $("kp").hidden = true;
      $("wrap").innerHTML = `<section class="card full">${empty(
        e.code === "not_found" && change() ? "This update is no longer here" : esc(e.message),
        change()
          ? `<a class="lk" style="margin:0" href="${go("links/")}">All broken links</a>`
          : '<button class="pill" type="button" id="rt">Try again</button>',
      )}</section>`;
      if ($("rt")) $("rt").onclick = load;
      return;
    }
    if (me !== turn) return;
    S = r;
    poll(S.running);
    if (S.state === "off") return off();
    if (S.state === "waiting") return waiting();
    if (S.state === "empty") return nothing();
    $("cta").hidden = false;
    status(S);
    warn();
    frame();
    return rows();
  }
  $("kp").innerHTML = skel(4, "kpi");
  $("wrap").innerHTML = `<section class="card full"><div class="ch0"><span class="sk" style="width:120px"></span></div>${skel(8)}</section>`;
  K.on((ch) => {
    if (!S || S.state !== "ready") return;
    if ("change" in ch) return load();
    if (!["list", "where", "q", "p"].some((k) => k in ch)) return;
    const q = $("q");
    if (q.value.trim() !== (qs.get("q") || "")) q.value = qs.get("q") || "";
    return rows();
  });
  load();
})();
