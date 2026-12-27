(function () {
  const { $, esc, num, day, ico, fav, info, qs, api, go, all, toast, empty, skel, dialog, boot } = K;
  const STEPS = [
      ["google", "Google"],
      ["sites", "Sites"],
      ["more", "Bing and Clarity"],
      ["sync", "Get data"],
      ["topics", "Brand and topics"],
    ],
    PART = [
      ["brand", "Brand words"],
      ["clusters", "Topics"],
      ["groups", "Sections"],
    ],
    NOTE = {
      link: "Already here. Tick to read it with this Google account.",
      analytics: "Already here. Tick to add its Analytics.",
      removed: "Removed earlier. The person who runs this server can bring it back.",
      taken: "In another account. If it is yours, ask the person who runs this server.",
    },
    SHORT = {
      link: "Already here",
      analytics: "Already here",
      added: "Added",
      removed: "Removed earlier",
      taken: "In another account",
    },
    mineToo = (x) => /link|analytics|added/.test(x.state),
    plural = (n, a) => `${num(n)} ${a}${n === 1 ? "" : "s"}`,
    // order and names of sources
    SRC = { gsc: "Search Console", bing: "Bing", ga4: "Analytics" },
    from = (s) =>
      Object.keys(SRC).flatMap((k) => s.sources.filter((x) => x.source === k).map((x) => ({ ...x, label: SRC[k] }))),
    // no icon before it is added
    tile = (d) => `<span class="fav">${esc(d[0])}</span>`,
    logo = (id) => $(id).innerHTML,
    card = (html) => `<section class="card full">${html}</section>`,
    bar = (left, right) =>
      `<div class="act"><span class="muted">${left || ""}</span><span class="sp"></span>${right}</div>`;
  let S = null,
    C = null,
    step = "",
    timer = 0,
    // seen running, so Today may open
    watched = false,
    leaving = false;

  const index = (k) => STEPS.findIndex((x) => x[0] === k),
    connected = () => C.google.filter((g) => g.state === "connected"),
    // no Google app: key files instead
    accounts = () => C.google.filter((g) => g.kind === "oauth" || !C.can_connect_google),
    busy = () => S.sites.some((s) => /waiting|running/.test(s.state)),
    fresh = () => S.sites.filter((s) => s.state === "done" && !s.through),
    google_in = (s) => s.sources.some((x) => x.source === "gsc"),
    start = (id) => (C.can_connect_google ? `${C.connect_google_url}?from=setup${id ? `&account=${id}` : ""}` : all("account/connections/")),
    home = () => {
      const s = S.sites.filter((x) => x.ready && x.through);
      // Today reads Google
      if (!s.some(google_in)) return go("bing/", s[0].domain);
      return s.length === 1 && S.sites.length === 1 ? go("today/", s[0].domain) : all("today/");
    };

  function to(k, how) {
    step = k;
    qs.set("step", k);
    if (k !== "sites") qs.delete("account");
    K.address(`?${qs}`, how !== "replaceState");
    draw();
    scrollTo({ top: 0 });
  }
  K.onBack(() => {
    const now = new URLSearchParams(location.search);
    [...qs.keys()].forEach((k) => qs.delete(k));
    now.forEach((v, k) => qs.set(k, v));
    step = index(now.get("step")) < 0 ? "google" : now.get("step");
    if (S && C) draw();
  });

  function steps() {
    const n = S ? S.sites.length : 0,
      on = C ? connected().length : 0,
      gone = C && accounts().some((g) => g.state !== "connected"),
      side = C ? [C.bing && !C.bing.error && "Bing", C.clarity.some((x) => !x.error) && "Clarity"].filter(Boolean) : [],
      text = S
        ? {
            google: gone ? "Connect again" : on ? plural(on, "account") : S.sites.some(google_in) ? (S.is_admin ? "Connected" : "Shared with you") : "Not connected",
            sites: n ? plural(n, "site") : "None yet",
            more: side.length ? side.join(", ") : "Optional",
            sync: busy()
              ? `${S.pct}%`
              : !n
                ? "Not started"
                : S.sites.some((s) => s.state === "problem")
                  ? "Needs a look"
                  : fresh().length
                    ? `${plural(fresh().length, "site")} without data`
                    : "Done",
            topics: "Optional",
          }
        : {},
      ok = S
        ? {
            google: (on || (S.is_admin && S.sites.some(google_in))) && !gone,
            sites: n,
            more: side.length,
            sync: n && !busy() && S.sites.every((s) => s.state === "done" && s.through),
          }
        : {};
    $("stp").innerHTML = STEPS.map(
      ([k, l], i) =>
        `<button type="button" data-step="${k}" aria-label="${l}${ok[k] ? ", done" : ""}"${step === k ? ' aria-current="step"' : ""}${ok[k] ? ' class="dn"' : ""}><i>${ok[k] ? ico("check") : i + 1}</i><b class="t">${l}</b><span class="muted t">${text[k] || "&nbsp;"}</span></button>`,
    ).join("");
  }
  const DRAW = { google, sites, more, sync, topics };
  function draw() {
    steps();
    if (S && C) DRAW[step]();
  }

  // 1. one button
  function google() {
    const A = accounts(),
      can = C.can_connect_google,
      n = S.sites.length,
      ended = A.find((g) => g.state !== "connected"),
      bot = !can && S.is_admin,
      // read with the server key
      works = bot && S.sites.some(google_in),
      ask = `<div class="hero">${logo("logo-google")}<h2>${works ? "Google is connected" : bot ? "Add your Google bot" : "Connect Google"}</h2><p>${works ? "Your sites are read with the Google key on this server. You can also add your own key." : bot ? "Upload the key file of a Google bot that can see your sites in Search Console." : "Use the Google account that can see your sites in Search Console."}</p>${
        can || bot
          ? `<a class="${works ? "pill" : "go"}" href="${esc(start())}">${bot ? "Upload key" : "Connect Google"}</a>`
          : '<p class="off">Connecting Google is not set up on this server.</p>'
      }${can && C.google_warns ? `<p class="off">Google has not checked this app yet, so it may show a warning. To continue, press Advanced, then the link that starts with "Go to".</p>` : ""}</div>`,
      reads = `<ul class="rd">${[
        ["search", "Search Console", "Clicks, impressions, CTR and position for every query and page"],
        ["analytics", "Analytics", C.asks_analytics ? "Sessions, users, key events and visits from AI assistants" : "Analytics is switched off on this server."],
        ["impressions", "Read only", "Rank by Data cannot change anything in your Google account"],
      ]
        .map(([i, a, b]) => `<li>${ico(i)}<div><b>${a}</b><span>${b}</span></div></li>`)
        .join("")}</ul>`;
    $("page").innerHTML = A.length
      ? card(
          `<div class="ch"><h3>Google accounts</h3><span class="muted">${num(A.length)}</span><span class="sp"></span>${can ? `<a class="pill" href="${esc(start())}">${ico("plus")}Add another account</a>` : ""}</div>${A.map(
            (g) =>
              `<div class="ac0">${logo("logo-google")}<div class="w"><b class="t">${esc(g.email)}</b><span class="muted">${
                g.state === "connected"
                  ? `${plural(g.sites.length, "site")}, connected ${day(g.connected.slice(0, 10))}`
                  : g.state === "ended"
                    ? "Google ended this connection"
                    : "Not connected"
              }</span></div>${
                g.state !== "connected"
                  ? `<a class="${can && g === ended ? "go" : "pill"}" href="${esc(start(g.id))}">Connect again</a>`
                  : `${g.analytics || !C.asks_analytics ? "" : `<a class="pill" href="${esc(start(g.id))}" data-tip="Analytics was not approved for this account">Approve Analytics</a>`}<button class="${!ended && g === connected()[0] ? "go" : "pill"}" data-open="${g.id}">Choose sites</button>`
              }</div>`,
          ).join("")}`,
        ) + card(`<div class="ch"><h3>What is read</h3></div>${reads}`)
      : card(
          `<div class="two">${ask}${reads}</div>${n ? bar(`${plural(n, "site")} already here`, `<button class="${works ? "go" : "pill"}" data-go="sites">See sites</button>`) : ""}`,
        );
  }

  // 2. sites by name
  const L = { id: 0, rows: null, errors: [], tick: new Set(), q: "", bad: "", teams: [], team: "" };
  async function rowsOf(id) {
    Object.assign(L, { id, rows: null, errors: [], bad: "", q: "" });
    L.tick.clear();
    sites();
    try {
      const r = await api(`account/connections/google/${id}/sites/`);
      if (L.id !== id) return;
      L.rows = r.sites;
      L.errors = r.errors;
      Object.assign(L, { teams: r.teams, team: "" });
      const free = r.sites.filter((x) => x.pickable);
      if (free.length === 1) L.tick.add(free[0].domain);
    } catch (e) {
      if (L.id === id) L.bad = e.message;
    }
    if (step === "sites") sites();
  }
  let shown = null;
  function sites() {
    const A = accounts().filter((g) => g.state === "connected"),
      want = +qs.get("account"),
      pick = A.find((g) => g.id === (want || L.id)) || A[0];
    if (pick && L.id !== pick.id) return rowsOf(pick.id);
    $("page").innerHTML = (pick ? choose(A, pick) : "") + '<section class="card full" id="mine"></section>';
    if (!pick && !S.sites.length)
      $("page").innerHTML = card(
        empty("<b>No sites yet</b>Connect Google to see your sites.", '<button class="go" data-go="google">Connect Google</button>'),
      );
    if (pick) marks();
    if ($("mine")) mine();
  }
  const whom = () =>
    L.teams.length
      ? `<select class="in" id="whom" aria-label="Who are these sites for"><option value="">Just me</option>${L.teams.map((t) => `<option value="${t.id}"${String(t.id) === L.team ? " selected" : ""}>${esc(t.name)}</option>`).join("")}</select>`
      : "";
  function choose(A, g) {
    const R = L.rows,
      free = R ? R.filter((x) => x.pickable) : [],
      rest = R ? R.filter((x) => !x.pickable) : [],
      row = (x) =>
        `<label class="ck" data-n="${esc(x.domain)}" data-q="${esc((x.name || x.domain).toLowerCase())}"><input type="checkbox" value="${esc(x.domain)}"${x.pickable ? "" : " disabled"}${L.tick.has(x.domain) ? " checked" : ""}>${x.platform ? K.plat(x.platform) : mineToo(x) ? fav(x.domain) : tile(x.domain)}<span class="t">${esc(K.nm(x.domain, x.name))}${SHORT[x.state] ? `<small>${SHORT[x.state]}</small>` : ""}</span>${x.analytics ? '<span class="lb">Analytics</span>' : ""}${NOTE[x.state] ? info(NOTE[x.state]) : ""}</label>`,
      // profiles come after websites
      web = free.filter((x) => !x.platform),
      soc = free.filter((x) => x.platform),
      who =
        A.length > 1
          ? `<select class="in" id="who" aria-label="Google account">${A.map((a) => `<option value="${a.id}"${a === g ? " selected" : ""}>${esc(a.email)}</option>`).join("")}</select>`
          : `<span class="muted t">${esc(g.email)}</span>`,
      head = `<div class="ch"><h3>Choose your sites</h3>${who}<span class="sp"></span>${free.length > 5 ? '<input class="in" type="search" id="q" placeholder="Find a site" aria-label="Find a site" autocomplete="off">' : ""}${free.length > 1 ? '<button class="pill" id="every">Select all</button>' : ""}</div>${L.errors.map((e) => `<p class="warn">${esc(e)}</p>`).join("")}`;
    if (L.bad) return card(head + empty(esc(L.bad), '<button class="pill" id="rows-again">Try again</button>'));
    if (!R) return card(head + skel(5));
    if (!R.length)
      return card(
        head +
          (L.errors.length
            ? '<div class="more"><button class="pill" id="rows-again">Try again</button></div>'
            : empty(
                "<b>No sites here</b>This Google account has no sites in Search Console.",
                `<a class="pill" href="${esc(start())}">Use another account</a>`,
              )),
      );
    return card(
      `${head}${free.length ? `<div id="free">${web.length ? `<div class="gs">${web.map(row).join("")}</div>` : ""}${soc.length ? `<div class="gs soc"><h4>Social profiles${info("How your posts do on Google.")}</h4>${soc.map(row).join("")}</div>` : ""}</div><p class="muted" id="miss" hidden>No site matches</p>` : ""}${rest.length ? `<div class="gs rest"><h4>${free.length ? "Already here or not available" : "All sites of this account"}</h4>${rest.map(row).join("")}</div>` : ""}${
        free.length
          ? bar(`<span id="cn"></span>${whom()}`, '<button class="go" id="add">Add sites</button>')
          : bar(free.length ? whom() : "Every site of this account is here", '<button class="go" data-go="more">Continue</button>')
      }`,
    );
  }
  // ticks without a redraw
  function marks() {
    if (!$("free")) return;
    const n = L.tick.size,
      q = L.q.toLowerCase(),
      rows = [...$("free").querySelectorAll(".ck")],
      see = rows.filter((r) => ((r.hidden = !r.dataset.q.includes(q)), !r.hidden));
    const soc = $("free").querySelector(".soc");
    if (soc) soc.hidden = !soc.querySelector(".ck:not([hidden])");
    $("miss").hidden = !!see.length;
    if (!$("add")) return;
    $("cn").textContent = `${num(n)} of ${num(rows.length)} ticked`;
    $("add").textContent = n ? `Add ${plural(n, "site")}` : "Add sites";
    $("add").disabled = !n;
    if ($("every"))
      $("every").textContent = see.length && see.every((r) => L.tick.has(r.dataset.n)) ? "Select none" : "Select all";
  }
  async function add() {
    const b = $("add");
    b.disabled = true;
    b.textContent = "Adding";
    try {
      const r = await api(`account/connections/google/${L.id}/sites/`, { body: { sites: [...L.tick], ...(L.team ? { team: +L.team } : {}) } }),
        n = r.added.length + r.linked.length + r.analytics.length;
      toast(
        r.refused.length
          ? `${plural(n, "site")} added, ${num(r.refused.length)} not available`
          : `${plural(n, "site")} added`,
        !n,
      );
      L.id = 0;
      shown = null;
      await look();
      if (!n) return draw();
      watched = watched || busy();
      to("more");
    } catch (e) {
      toast(e.message, 1);
      marks();
    }
  }
  // which sites are on the Sites page
  async function mine() {
    if (!S.sites.length) return $("mine").remove();
    if (!shown) {
      $("mine").innerHTML = `<div class="ch"><h3>Your sites</h3></div>${skel(4)}`;
      try {
        const r = await api("overview/cards/?range=7d&hidden=1");
        shown = r.cards.map((c) => ({ d: c.domain, name: c.name, on: !c.hidden })).sort((a, b) => a.d.localeCompare(b.d));
      } catch (e) {
        if ($("mine")) $("mine").innerHTML = `<div class="ch"><h3>Your sites</h3></div>${empty(esc(e.message))}`;
        return;
      }
      if (!$("mine")) return;
    }
    const count = () =>
      ($("mine").querySelector(".ch .muted").textContent =
        `${num(shown.filter((x) => x.on).length)} of ${num(shown.length)} shown`);
    $("mine").innerHTML =
      `<div class="ch"><h3>Your sites</h3><span class="muted"></span>${info("Unticked sites are hidden in lists and totals. Their data stays.")}<span class="sp"></span>${shown.length > 8 ? '<input class="in" type="search" id="mq" placeholder="Find a site" aria-label="Find one of your sites" autocomplete="off">' : ""}</div><div class="gs">${shown.map((x) => `<label class="ck" data-n="${esc(K.nm(x.d, x.name).toLowerCase())}"><input type="checkbox" value="${esc(x.d)}"${x.on ? " checked" : ""}>${fav(x.d)}<span class="t">${esc(K.nm(x.d, x.name))}</span></label>`).join("")}</div>${accounts().length ? "" : bar("", '<button class="go" data-go="more">Continue</button>')}`;
    count();
    if ($("mq"))
      $("mq").oninput = (e) =>
        $("mine")
          .querySelectorAll(".ck")
          .forEach((r) => (r.hidden = !r.dataset.n.includes(e.target.value.trim().toLowerCase())));
    $("mine").onchange = async (e) => {
      const x = shown.find((s) => s.d === e.target.value);
      if (!x) return;
      try {
        await api(`prefs/${encodeURIComponent(x.d)}/`, { method: "PUT", body: { hidden: !e.target.checked } });
        x.on = e.target.checked;
      } catch (err) {
        e.target.checked = x.on;
        toast(err.message, 1);
      }
      count();
    };
  }

  // 3. may be skipped
  let typed = false;
  function more() {
    const b = C.bing,
      own = S.sites.map((s) => s.domain).filter((d) => !K.isSocial(d));
    $("page").innerHTML =
      `<section class="card cn"><div class="a">${logo("logo-bing")}<h3>Bing</h3><span class="lb s${b ? (b.error ? " w" : " p") : ""}">${b ? (b.error ? "Problem" : "Connected") : "Optional"}</span></div><p class="muted">${b ? (b.error ? esc(b.error) : plural(b.sites.length, "site")) : "Clicks, queries and pages from Bing Webmaster Tools."}</p>${C.can_connect_bing ? `<div><a class="pill" href="${esc(C.connect_bing_url)}?from=setup">${b ? "Connect again" : "Connect Bing"}</a></div><details${typed ? " open" : ""}><summary class="tx">Use an API key instead</summary>` : ""}<form id="bing" autocomplete="off" novalidate><ol><li>Open <a class="tx" href="https://www.bing.com/webmasters/" target="_blank" rel="noopener">Bing Webmaster Tools</a>.</li><li>Go to Settings, API access, then API key.</li><li>Copy the key and paste it here.</li></ol><label>Key<input class="in" name="key" type="password" autocomplete="off" spellcheck="false"></label><p class="er" hidden></p><button class="pill">${b && b.kind === "key" ? "Replace Bing key" : "Add Bing key"}</button></form>${C.can_connect_bing ? "</details>" : ""}</section><section class="card cn"><div class="a">${ico("clarity")}<h3>Clarity</h3><span class="lb s${C.clarity.length ? " p" : ""}">${C.clarity.length ? plural(C.clarity.length, "site") : "Optional"}</span></div><p class="muted">Scroll depth, dead clicks and rage clicks from Microsoft Clarity, one site at a time.</p>${
        own.length
          ? `<form id="clarity" autocomplete="off" novalidate><ol><li>In <a class="tx" href="https://clarity.microsoft.com/projects" target="_blank" rel="noopener">Clarity</a>, open this site, then Settings, Data export.</li><li>Make a token and paste it here with the project ID from the address bar.</li></ol><label>Site<select class="in" name="site">${own.map((d) => `<option${C.clarity.some((c) => c.site === d) ? ` value="${esc(d)}">${esc(d)}, connected` : `>${esc(d)}`}</option>`).join("")}</select></label><div class="pair"><label>Project ID<input class="in" name="project" autocomplete="off" spellcheck="false"></label><label>Token<input class="in" name="token" type="password" autocomplete="off" spellcheck="false"></label></div><p class="er" hidden></p><button class="pill">Connect Clarity</button></form>`
          : '<p class="muted">Add a site first.</p>'
      }</section>${card(bar(busy() ? `Getting data, ${S.pct}%` : "Both can be added later on Connections", '<button class="go" data-go="sync">Continue</button>'))}`;
    form("bing", async (f) => {
      const key = f.key.value.trim();
      if (!key) throw new Error("Paste the key");
      typed = true;
      const r = await api("account/connections/bing/", { body: { key } });
      f.key.value = "";
      if (!r.works) {
        await look();
        throw new Error(`Bing did not connect. ${r.message}`);
      }
      const n = r.added.length + r.linked.length;
      toast(r.errors[0] || (n ? `Bing connected, ${plural(n, "site")}` : "Bing connected"), !!r.errors.length);
      return r;
    });
    form("clarity", async (f) => {
      if (!f.project.value.trim() || !f.token.value.trim()) throw new Error("Fill in the project ID and the token");
      const r = await api(`s/${encodeURIComponent(f.site.value)}/clarity/connection/`, {
        body: { project_id: f.project.value.trim(), token: f.token.value.trim() },
      });
      toast("Clarity connected");
      return r;
    });
  }
  // saves, shows its own error
  function form(id, fn) {
    const f = $(id);
    if (!f) return;
    f.onsubmit = async (e) => {
      e.preventDefault();
      const b = f.querySelector("button"),
        er = f.querySelector(".er"),
        was = b.textContent;
      er.hidden = true;
      b.disabled = true;
      b.textContent = "Checking";
      try {
        await fn(f.elements);
        await look();
        if (step === "more") draw();
      } catch (x) {
        er.textContent = x.message;
        er.hidden = false;
        b.disabled = false;
        b.textContent = was;
      }
    };
  }

  // 4. real progress
  const LABEL = { waiting: "Waiting", running: "Getting data", problem: "Stopped" };
  let every = false;
  function sync() {
    const all0 = S.sites,
      n = all0.length,
      now = busy(),
      F = fresh(),
      bad = all0.filter((s) => s.state === "problem"),
      ready = all0.filter((s) => s.through),
      order = { running: 0, problem: 1, waiting: 2, done: 3 },
      rows = all0
        .slice()
        .sort(
          (a, b) => order[a.state] - order[b.state] || !!b.through - !!a.through || a.domain.localeCompare(b.domain),
        ),
      see = every ? rows : rows.slice(0, 12),
      state = S.steps.find((x) => x.key === "sync");
    if (!n)
      return ($("page").innerHTML = card(
        empty(
          "<b>No sites yet</b>Add one to get its data.",
          `<button class="go" data-go="${accounts().length ? "sites" : "google"}">${accounts().length ? "Choose sites" : "Connect Google"}</button>`,
        ),
      ));
    if (now) watched = true;
    const row = (s) => {
      const end = s.state === "done",
        note = end
          ? s.through
            ? `Data to ${day(s.through)}`
            : "No data yet"
          : s.text;
      return `<div class="sy"><span class="cell">${fav(s.domain)}${s.through ? `<a class="t" href="${esc(go(google_in(s) ? "today/" : "bing/", s.domain))}">${esc(K.nm(s.domain, s.name))}</a>` : `<span class="t">${esc(K.nm(s.domain, s.name))}</span>`}</span><span class="so">${from(s)
        .map(
          (x) =>
            `<span class="lb${x.state === "done" && (s.through || !end) ? " p" : ""}"${x.rows ? ` data-tip="${num(x.rows)} rows"` : ""}>${x.state === "done" && (s.through || !end) ? ico("check") : ""}${esc(x.label)}${x.state === "running" ? ` ${x.pct}%` : ""}</span>`,
        )
        .join(
          "",
        )}</span><span class="pg${s.state === "running" ? " on" : s.state === "problem" ? " no" : ""}" role="progressbar" aria-label="${esc(K.nm(s.domain, s.name))}" aria-valuemin="0" aria-valuemax="100" aria-valuenow="${end && !s.through ? 0 : s.pct}"><i style="width:${end && !s.through ? 0 : s.pct}%"></i></span><span class="muted sn t" title="${esc(note)}">${end ? note : `${s.state === "problem" && note ? esc(note) : LABEL[s.state]}${s.state === "running" ? `, ${s.pct}%` : ""}`}</span></div>`;
    };
    const done = !now && !bad.length;
    $("page").innerHTML =
      `<section class="card full"><div class="big"><div><strong id="pc">${now ? `${S.pct}%` : done && !F.length ? "Done" : `${num(ready.length)} of ${num(n)}`}</strong><span class="muted">${
        leaving
          ? `Opening ${ready.some(google_in) ? "Today" : "Bing"}`
          : now
            ? "Up to 16 months of data. You can close this page."
            : bad.length
              ? esc(state.text || bad[0].text)
              : F.length
                ? `${plural(F.length, "site")} without data`
                : `${plural(n, "site")} with data`
      }</span></div><span class="sp"></span>${
        bad.length && state.action
          ? `<button class="pill" id="retry" data-url="${esc(state.action.url)}" data-post="${state.action.method === "POST" ? 1 : ""}">${esc(state.action.label)}</button>`
          : ""
      }${!now && F.length ? `<button class="pill" id="first">${ico("refresh")}Get data for ${plural(F.length, "site")}</button>` : ""}${ready.length ? `<a class="go" href="${esc(home())}">Open ${ready.some(google_in) ? "Today" : "Bing"}</a>` : ""}</div><div class="pg w${now ? " on" : ""}" role="progressbar" aria-label="Getting data" aria-valuemin="0" aria-valuemax="100" aria-valuenow="${now ? S.pct : Math.round((100 * ready.length) / n)}"><i style="width:${now ? S.pct : (100 * ready.length) / n}%"></i></div>${see.map(row).join("")}${n > 12 ? `<div class="cf"><button class="lk" id="ev">${every ? "Show less" : `Show all ${num(n)}`}</button></div>` : ""}</section>`;
    if ($("ev"))
      $("ev").onclick = () => {
        every = !every;
        sync();
      };
    if ($("first"))
      $("first").onclick = async (e) => {
        e.target.disabled = true;
        try {
          const r = await api("setup/first-sync/", { body: { source: F.some(google_in) ? "google" : "bing" } });
          toast(r.sites.length ? `Getting data for ${plural(r.sites.length, "site")}` : "Every site has its data");
          await look();
          if (step === "sync") draw();
        } catch (x) {
          toast(x.message, 1);
          e.target.disabled = false;
        }
      };
    if ($("retry"))
      $("retry").onclick = async (e) => {
        const b = e.target;
        if (!b.dataset.post) return (location.href = start((accounts().find((g) => g.state !== "connected") || {}).id));
        b.disabled = true;
        try {
          await api("setup/retry/", { body: {} });
          await look();
          if (step === "sync") draw();
        } catch (x) {
          toast(x.message, 1);
          b.disabled = false;
        }
      };
    if (watched && done && ready.length && !leaving) {
      leaving = true;
      sync();
      setTimeout(() => step === "sync" && (location.href = home()), 1500);
    }
  }
  async function look() {
    [S, C] = await Promise.all([api("setup/status/"), api("account/connections/")]);
    poll();
    steps();
  }
  function poll() {
    clearTimeout(timer);
    if (S.poll) timer = setTimeout(tick, S.poll * 1000);
  }
  async function tick() {
    try {
      S = await api("setup/status/");
    } catch (e) {
      timer = setTimeout(tick, 10000);
      return;
    }
    poll();
    steps();
    if (step === "sync") sync();
  }

  // 5. suggestions, after the data
  const T = { list: null, open: {}, bad: "" };
  const items = (s, k) => {
      const o = s.out || {};
      return k === "brand"
        ? ((o.brand || {}).keywords || []).map((w, i) => ({
            name: w,
            off: (o.brand.have || []).includes(w),
            n: (o.brand.counts || [])[i],
          }))
        : (o[k] || []).map((x) => ({ name: x.name, off: x.exists, n: x.matches, rules: x.rules }));
    },
    free = (s, k) => items(s, k).filter((x) => !x.off),
    ticked = (s) => (s.sel ? PART.reduce((n, [k]) => n + s.sel[k].size, 0) : 0),
    room = (s) => PART.reduce((n, [k]) => n + free(s, k).length, 0),
    redraw = () => step === "topics" && topics();
  async function ideas(s) {
    try {
      s.out = (await api(`s/${encodeURIComponent(s.d)}/ai/quick/`)).output;
      s.sel = {};
      PART.forEach(
        ([k]) =>
          (s.sel[k] = new Set(
            free(s, k)
              .filter((x) => k === "brand" || x.n > 0)
              .map((x) => x.name),
          )),
      );
      s.err = "";
    } catch (e) {
      s.err = e.message;
    }
    redraw();
  }
  async function find() {
    T.bad = "";
    try {
      const r = await api("setup/sites/");
      T.privacy = r.privacy;
      T.ai = r.setup.ready;
      T.wait = r.empty.length;
      T.list = r.sites.map((x) => ({ d: x.domain, out: null, sel: null, err: "" }));
      T.list.forEach(ideas);
    } catch (e) {
      T.bad = e.message;
    }
    redraw();
  }
  const rule = (R) =>
    (R || [])
      .map(
        (r) =>
          `${{ page: "Page", query: "Query" }[r.field] || r.field} ${{ contains: "contains", any: "contains any of", equals: "is", regex: "matches" }[r.op] || r.op} ${[].concat(r.value).join(", ")}`,
      )
      .join(" and ");
  function topics() {
    if (T.bad)
      return ($("page").innerHTML = card(empty(esc(T.bad), '<button class="pill" id="t-again">Try again</button>')));
    if (!T.list) {
      $("page").innerHTML = card(`<div class="ch"><h3>Suggestions</h3></div>${skel(4)}`);
      if (!T.busy) {
        T.busy = 1;
        find().finally(() => (T.busy = 0));
      }
      return;
    }
    const act = document.activeElement,
      was = act && act.dataset && act.dataset.id ? `[data-id="${CSS.escape(act.dataset.id)}"]` : "",
      n = T.list.reduce((a, s) => a + ticked(s), 0),
      site = (s) => {
        const head = (mid) =>
          `<summary><input type="checkbox" data-id="s:${esc(s.d)}" data-all aria-label="All suggestions for ${esc(K.nm(s.d))}"${s.sel && room(s) ? "" : " disabled"}>${fav(s.d)}<span class="t b">${esc(K.nm(s.d))}</span>${mid}${ico("chevronDown")}</summary>`;
        if (!s.out)
          return `<details class="sg" data-d="${esc(s.d)}">${head(`<span class="bw muted">${esc(s.err || "Finding suggestions")}</span><span></span><span class="gn"></span>`)}</details>`;
        const w = items(s, "brand");
        return `<details class="sg" data-d="${esc(s.d)}"${T.open[s.d] ? " open" : ""}>${head(
          `<span class="bw">${
            w.length
              ? w
                  .slice(0, 5)
                  .map((x) => `<span class="lb">${esc(x.name)}</span>`)
                  .join("")
              : '<span class="muted">No brand found</span>'
          }</span><span class="muted">${plural(items(s, "clusters").length, "topic")}</span><span class="muted gn">${plural(items(s, "groups").length, "section")}</span>`,
        )}<div class="bl">${PART.map(([k, l]) => {
          const I = items(s, k),
            F = free(s, k),
            full = F.length && F.every((x) => s.sel[k].has(x.name));
          return `<div><h4>${l}${F.length ? `<button class="lk" data-id="${esc(s.d + k)}" data-block="${k}">${full ? "Select none" : "Select all"}</button>` : ""}</h4>${
            I.length
              ? I.map(
                  (x) =>
                    `<label class="ck"><input type="checkbox" data-id="${esc(s.d + k + x.name)}" data-item="${k}" value="${esc(x.name)}"${x.off ? " disabled" : s.sel[k].has(x.name) ? " checked" : ""}><span class="t" title="${esc(x.name)}">${esc(x.name)}${x.rules ? ` <span class="ru">${esc(rule(x.rules))}</span>` : ""}</span><span class="muted">${x.off ? "Set up" : x.n == null ? "" : num(x.n)}</span></label>`,
                ).join("")
              : '<div class="ck muted">Nothing found</div>'
          }</div>`;
        }).join("")}</div></details>`;
      };
    $("page").innerHTML = card(
      T.list.length
        ? `<div class="ch"><h3>Suggestions</h3><span class="muted">${n ? `${num(n)} ticked on ${plural(T.list.filter(ticked).length, "site")}` : "Nothing ticked"}</span>${info("Found in your own queries and pages.|Brand words split branded and other queries. Topics are groups of queries, sections are groups of pages.")}<span class="sp"></span>${T.ai ? `<button class="pill" id="ai"${n ? "" : " disabled"}>${ico("chat")}Improve with AI</button>` : ""}</div>${T.list.map(site).join("")}${bar(T.wait ? `${plural(T.wait, "more site")} once the data is here` : "", `<button class="go" id="ap"${n ? "" : " disabled"}>Add to sites</button>`)}`
        : empty(
            "<b>No data yet</b>Suggestions show once the data is here.",
            '<button class="pill" data-go="sync">See how far it is</button>',
          ),
    );
    wire();
    const f = was && document.querySelector(was);
    if (f && f !== document.activeElement) f.focus({ preventScroll: true });
  }
  function wire() {
    const p = $("page"),
      of = (b) => T.list.find((s) => s.d === b.closest(".sg").dataset.d);
    p.querySelectorAll(".sg").forEach((d) => {
      const s = of(d),
        b = d.querySelector("[data-all]"),
        n = ticked(s),
        r = room(s);
      d.ontoggle = () => (T.open[s.d] = d.open);
      b.checked = r > 0 && n === r;
      b.indeterminate = n > 0 && n < r;
      b.onclick = (e) => e.stopPropagation();
      b.onchange = () => {
        PART.forEach(([k]) => (s.sel[k] = new Set(b.checked ? free(s, k).map((x) => x.name) : [])));
        topics();
      };
    });
    p.querySelectorAll("[data-item]").forEach(
      (b) =>
        (b.onchange = () => {
          of(b).sel[b.dataset.item][b.checked ? "add" : "delete"](b.value);
          topics();
        }),
    );
    p.querySelectorAll("[data-block]").forEach(
      (b) =>
        (b.onclick = () => {
          const s = of(b),
            k = b.dataset.block,
            F = free(s, k).map((x) => x.name);
          s.sel[k] = new Set(F.every((x) => s.sel[k].has(x)) ? [] : F);
          topics();
        }),
    );
    const on = () => T.list.filter(ticked);
    if ($("ap"))
      $("ap").onclick = async (e) => {
        const o = {};
        on().forEach((s) => (o[s.d] = Object.fromEntries(PART.map(([k]) => [k, [...s.sel[k]]]))));
        e.target.disabled = true;
        try {
          const r = await api("setup/apply/", { body: { sites: o } }),
            bad = Object.values(r.results).find((x) => !x.ok);
          toast(bad ? bad.error : "Added", !!bad);
          await Promise.all(on().map(ideas));
        } catch (x) {
          toast(x.message, 1);
          e.target.disabled = false;
        }
      };
    if ($("ai"))
      $("ai").onclick = () => {
        const D = on().map((s) => s.d),
          d = dialog(
            "aid",
            "sm",
            `<form class="fm"><h3>Improve ${plural(D.length, "site")} with AI?</h3><span class="muted">${esc(T.privacy)}</span><div class="end"><button type="button" class="pill" data-close>Cancel</button><button class="go">Start</button></div></form>`,
          );
        d.querySelector("form").onsubmit = async (e) => {
          e.preventDefault();
          try {
            const r = await api("setup/ai/", { body: { domains: D } }),
              bad = Object.values(r.results).filter((x) => !x.ok);
            toast(bad.length ? bad[0].error : "Started. Find the results in Topics, under Suggested", !!bad.length);
          } catch (x) {
            toast(x.message, 1);
          }
          d.close();
        };
      };
  }

  $("stp").onclick = (e) => {
    const b = e.target.closest("[data-step]");
    if (b && S) to(b.dataset.step);
  };
  $("page").addEventListener("click", (e) => {
    const t = (s) => e.target.closest(s);
    let b;
    if ((b = t("[data-go]"))) return to(b.dataset.go);
    if ((b = t("[data-open]"))) {
      qs.set("account", b.dataset.open);
      return to("sites");
    }
    if (t("#rows-again")) return rowsOf(L.id);
    if (t("#t-again")) return find();
    if (t("#again")) return load();
    if (t("#add")) return add();
    if (t("#every")) {
      const see = [...$("free").querySelectorAll(".ck")].filter((r) => !r.hidden),
        off = see.every((r) => L.tick.has(r.dataset.n));
      see.forEach((r) => {
        L.tick[off ? "delete" : "add"](r.dataset.n);
        r.querySelector("input").checked = !off;
      });
      marks();
    }
  });
  $("page").addEventListener("change", (e) => {
    if (e.target.id === "whom") {
      L.team = e.target.value;
      return sites();
    }
    if (e.target.id === "who") {
      qs.set("account", e.target.value);
      return to("sites", "replaceState");
    }
    if (e.target.closest("#free")) {
      L.tick[e.target.checked ? "add" : "delete"](e.target.value);
      marks();
    }
  });
  $("page").addEventListener("input", (e) => {
    if (e.target.id !== "q") return;
    L.q = e.target.value.trim();
    marks();
  });
  async function load() {
    $("page").innerHTML = card(`<div class="two">${skel(220, "chart")}${skel(4)}</div>`);
    steps();
    try {
      await look();
    } catch (e) {
      $("page").innerHTML = card(empty(esc(e.message), '<button class="pill" id="again">Try again</button>'));
      return;
    }
    const keep = boot.messages.filter((m) => m.keep).map((m) => m.text);
    if (keep.length) K.note({ notice: keep.join(" ") });
    const k = { connect: "google", done: accounts().length ? "sites" : "google" }[S.step] || S.step;
    if (index(step) < 0) to(k, "replaceState");
    else draw();
  }
  step = qs.get("step") || "";
  load();
})();
